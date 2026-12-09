from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256

from django.db import transaction
from django.shortcuts import get_object_or_404

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.finance.models import FeeFrequency, FeeStructure, StudentInvoice, TransportBillingSnapshot
from apps.students.models import ClassEnrollment, StudentStatus
from apps.transport.models import StudentTransportAllocation
from common.exceptions import SchoolERPException


PERIOD_MONTHS = {
    FeeFrequency.MONTHLY: 1,
    FeeFrequency.QUARTERLY: 3,
    FeeFrequency.HALF_YEARLY: 6,
}


@dataclass(frozen=True)
class TransportCharge:
    allocation_id: int
    route_stop_id: int
    route_name: str
    stop_name: str
    monthly_fare: Decimal
    cycle_months: int

    @property
    def amount(self):
        return self.monthly_fare * self.cycle_months


def billing_period(structure, billing_date):
    """Return the first day of the fee cycle's starting month.

    Recurring cycles are grouped from the academic year's starting month.
    Annual and one-time fees use one cycle for the whole academic year.
    """
    start = structure.academic_year.start_date
    if not start <= billing_date <= structure.academic_year.end_date:
        raise SchoolERPException('Choose a billing date inside the academic year of the fee structure.')
    if structure.frequency in (FeeFrequency.ANNUAL, FeeFrequency.ONE_TIME):
        return start.replace(day=1)
    width = PERIOD_MONTHS.get(structure.frequency)
    if width is None:
        raise SchoolERPException('Select a fee structure with a supported billing frequency.')
    months = (billing_date.year - start.year) * 12 + billing_date.month - start.month
    year, month = divmod(start.year * 12 + start.month - 1 + (months // width) * width, 12)
    return date(year, month + 1, 1)


def billable_enrollments(structure):
    enrollments = ClassEnrollment.objects.filter(
        academic_year_id=structure.academic_year_id, class_name=structure.class_name,
        student__status=StudentStatus.ACTIVE,
    )
    if structure.uses_transport_fare:
        enrollments = enrollments.filter(
            is_active=True, student__is_active=True,
            student_id__in=_billable_transport_allocations(structure).values('student_id'),
        )
    return enrollments


def _billable_transport_allocations(structure):
    return StudentTransportAllocation.objects.filter(
        academic_year_id=structure.academic_year_id, is_active=True,
        route_stop__is_active=True, route_stop__route__is_active=True, route_stop__monthly_fare__gt=0,
    )


def _transport_charges(structure, period, numbers, *, lock_allocations=False):
    if not structure.uses_transport_fare:
        return {}
    end = structure.academic_year.end_date
    remaining_months = (end.year - period.year) * 12 + end.month - period.month + 1
    if structure.frequency == FeeFrequency.ANNUAL:
        months = remaining_months
    else:
        months = min(PERIOD_MONTHS.get(structure.frequency, 1), remaining_months)
    allocations = _billable_transport_allocations(structure).filter(student_id__in=numbers).select_related(
        'route_stop__route',
    ).order_by('student_id')
    if lock_allocations:
        allocations = allocations.select_for_update()

    charges = {}
    for allocation in allocations:
        stop = allocation.route_stop
        charges[allocation.student_id] = TransportCharge(
            allocation.pk, stop.pk, stop.route.name, stop.stop_name, stop.monthly_fare, months,
        )
    if charges.keys() != numbers.keys():
        raise SchoolERPException('The transport allocations changed. Preview invoices again before generating them.')
    if any(charge.amount > Decimal('99999999.99') for charge in charges.values()):
        raise SchoolERPException('A calculated transport charge exceeds the supported invoice amount.')
    return charges


def billing_amounts(structure, period, numbers, *, transport_charges=None):
    if not structure.uses_transport_fare:
        return dict.fromkeys(numbers, structure.amount)
    charges = transport_charges if transport_charges is not None else _transport_charges(structure, period, numbers)
    return {student_id: charge.amount for student_id, charge in charges.items()}


def billing_candidates(structure, billing_date, admission_number, *, lock_enrollments=False):
    if not structure.uses_transport_fare and structure.amount <= 0:
        raise SchoolERPException('Select a fee structure with a positive amount.')
    period = billing_period(structure, billing_date)
    enrollments = billable_enrollments(structure).order_by('student_id')
    if admission_number:
        enrollments = enrollments.filter(student__admission_number__iexact=admission_number)
    if lock_enrollments:
        enrollments = enrollments.select_for_update()

    numbers = {}
    for student_id in enrollments.values_list('student_id', flat=True):
        # Keep the existing numbering rule so previously billed periods still collide.
        key = f'{structure.academic_year_id}:{structure.fee_head_id}:{student_id}:{period}'
        numbers[student_id] = 'BILL-' + sha256(key.encode()).hexdigest()[:40].upper()
    if not numbers:
        if structure.uses_transport_fare:
            raise SchoolERPException('No active enrolled students have a verified, billable transport allocation for this year.')
        raise SchoolERPException('No active enrolled students match this fee structure and admission number.')
    return period, numbers


def billing_snapshot(structure, period, due_date, numbers, *, transport_charges=None):
    values = (structure.pk, structure.fee_head.name, str(structure.amount), str(period), str(due_date), *numbers.values())
    if structure.uses_transport_fare:
        charges = transport_charges if transport_charges is not None else _transport_charges(structure, period, numbers)
        values += tuple((student_id, charges[student_id]) for student_id in numbers)
    return sha256(repr(values).encode()).hexdigest()


def billing_preview(structure, period, due_date, numbers):
    charges = _transport_charges(structure, period, numbers)
    return (
        billing_amounts(structure, period, numbers, transport_charges=charges),
        billing_snapshot(structure, period, due_date, numbers, transport_charges=charges),
    )


@transaction.atomic
def generate_invoices(structure, billing_date, due_date, admission_number, user, *, snapshot):
    if due_date < billing_date:
        raise SchoolERPException('Choose a due date on or after the billing date.')
    structure = get_object_or_404(
        FeeStructure.objects.select_for_update().select_related('academic_year', 'fee_head'), pk=structure.pk,
    )
    period, numbers = billing_candidates(structure, billing_date, admission_number, lock_enrollments=True)
    transport_charges = _transport_charges(structure, period, numbers, lock_allocations=True)
    if billing_snapshot(structure, period, due_date, numbers, transport_charges=transport_charges) != snapshot:
        raise SchoolERPException('The billing details changed. Preview the invoices again before generating them.')
    created_count = 0
    for student_id, number in numbers.items():
        charge = transport_charges.get(student_id)
        invoice, created = StudentInvoice.objects.get_or_create(
            invoice_number=number,
            defaults={
                'student_id': student_id,
                'academic_year': structure.academic_year,
                'title': f'{structure.fee_head.name} · {period:%b %Y}',
                'total_amount': charge.amount if charge else structure.amount,
                'due_date': due_date,
            },
        )
        if created:
            if charge:
                TransportBillingSnapshot.objects.create(invoice=invoice, **asdict(charge))
            created_count += 1
            AuditService.log(
                action=AuditAction.CREATE, module='finance', entity_type='StudentInvoice',
                entity_id=invoice.pk, actor=user,
                changes={
                    'fee_structure': structure.pk, 'billing_period': period.isoformat(),
                    'amount': str(invoice.total_amount), 'due_date': due_date.isoformat(),
                    **({'transport_allocation': charge.allocation_id} if charge else {}),
                },
            )
    return created_count, len(numbers) - created_count
