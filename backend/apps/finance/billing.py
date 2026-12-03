from datetime import date
from hashlib import sha256

from django.db import transaction
from django.shortcuts import get_object_or_404

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.finance.models import FeeFrequency, FeeStructure, StudentInvoice
from apps.students.models import ClassEnrollment, StudentStatus
from common.exceptions import SchoolERPException


PERIOD_MONTHS = {
    FeeFrequency.MONTHLY: 1,
    FeeFrequency.QUARTERLY: 3,
    FeeFrequency.HALF_YEARLY: 6,
}


def billing_period(structure, billing_date):
    start = structure.academic_year.start_date
    if not start <= billing_date <= structure.academic_year.end_date:
        raise SchoolERPException('Choose a billing date inside the academic year of the fee structure.')
    width = PERIOD_MONTHS.get(structure.frequency)
    if width is None:
        return start.replace(day=1)
    months = (billing_date.year - start.year) * 12 + billing_date.month - start.month
    year, month = divmod(start.year * 12 + start.month - 1 + (months // width) * width, 12)
    return date(year, month + 1, 1)


def billing_candidates(structure, billing_date, admission_number):
    if structure.amount <= 0:
        raise SchoolERPException('Select a fee structure with a positive amount.')
    period = billing_period(structure, billing_date)
    enrollments = ClassEnrollment.objects.filter(
        academic_year=structure.academic_year, class_name=structure.class_name,
        student__status=StudentStatus.ACTIVE,
    ).order_by('student_id')
    if admission_number:
        enrollments = enrollments.filter(student__admission_number__iexact=admission_number)

    numbers = {}
    for student_id in enrollments.values_list('student_id', flat=True):
        key = f'{structure.academic_year_id}:{structure.fee_head_id}:{student_id}:{period}'
        numbers[student_id] = 'BILL-' + sha256(key.encode()).hexdigest()[:40].upper()
    if not numbers:
        raise SchoolERPException('No active enrolled students match this fee structure and admission number.')
    return period, numbers


def billing_snapshot(structure, period, due_date, numbers):
    values = (structure.pk, structure.fee_head.name, str(structure.amount), str(period), str(due_date), *numbers.values())
    return sha256(repr(values).encode()).hexdigest()


@transaction.atomic
def generate_invoices(structure, billing_date, due_date, admission_number, user, *, snapshot):
    structure = get_object_or_404(
        FeeStructure.objects.select_for_update().select_related('academic_year', 'fee_head'), pk=structure.pk,
    )
    period, numbers = billing_candidates(structure, billing_date, admission_number)
    if billing_snapshot(structure, period, due_date, numbers) != snapshot:
        raise SchoolERPException('The billing details changed. Preview the invoices again before generating them.')
    created_count = 0
    for student_id, number in numbers.items():
        invoice, created = StudentInvoice.objects.get_or_create(
            invoice_number=number,
            defaults={
                'student_id': student_id,
                'academic_year': structure.academic_year,
                'title': f'{structure.fee_head.name} · {period:%b %Y}',
                'total_amount': structure.amount,
                'due_date': due_date,
            },
        )
        if created:
            created_count += 1
            AuditService.log(
                action=AuditAction.CREATE, module='finance', entity_type='StudentInvoice',
                entity_id=invoice.pk, actor=user,
                changes={
                    'fee_structure': structure.pk, 'billing_period': period.isoformat(),
                    'amount': str(invoice.total_amount), 'due_date': due_date.isoformat(),
                },
            )
    return created_count, len(numbers) - created_count
