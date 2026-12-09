from datetime import date
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, F, OuterRef
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.finance.access import finance_scopes, has_global_scope
from apps.finance.models import InvoiceStatus, LateFinePosting, LateFineRule, StudentInvoice
from apps.finance.services import FinanceService
from common.exceptions import SchoolERPException


LATE_FINE_MANAGE = 'finance.late_fine.manage'
MAX_INVOICE_AMOUNT = Decimal('99999999.99')


def late_fine_candidates(rule, *, as_of=None):
    as_of = as_of or timezone.localdate()
    if not rule.is_active:
        return StudentInvoice.objects.none()
    cutoff = date.fromordinal(max(1, as_of.toordinal() - rule.grace_days))
    posting = LateFinePosting.objects.filter(invoice_id=OuterRef('pk'))
    return StudentInvoice.objects.filter(
        academic_year_id=rule.academic_year_id,
        is_active=True,
        due_date__lt=cutoff,
        fine_amount=0,
    ).exclude(status=InvoiceStatus.CANCELLED).filter(~Exists(posting)).alias(
        unpaid_balance=F('total_amount') - F('concession_amount') - F('paid_amount'),
    ).filter(unpaid_balance__gt=0)


@transaction.atomic
def apply_late_fines(rule, user, *, as_of=None):
    """Post the flat charge once per outstanding invoice after the grace period."""
    if not has_global_scope(finance_scopes(user, LATE_FINE_MANAGE)):
        raise PermissionDenied
    today = timezone.localdate()
    as_of = as_of or today
    if as_of > today:
        raise SchoolERPException('Choose an as-of date on or before today.')

    rule = get_object_or_404(LateFineRule.objects.select_for_update(), pk=rule.pk)
    if not rule.is_active:
        raise SchoolERPException('Enable this late fine rule before posting charges.')

    count = 0
    invoices = late_fine_candidates(rule, as_of=as_of).select_for_update().order_by('pk')
    for invoice in invoices:
        if invoice.balance_due + invoice.paid_amount + rule.amount > MAX_INVOICE_AMOUNT:
            raise SchoolERPException(f'The late fine for {invoice.invoice_number} exceeds the supported invoice amount.')
        invoice.fine_amount = rule.amount
        FinanceService.save_invoice_balance(invoice, 'fine_amount')
        posting = LateFinePosting.objects.create(
            invoice=invoice, rule=rule, amount=rule.amount, grace_days=rule.grace_days, posted_on=as_of,
        )
        AuditService.log(
            action=AuditAction.CREATE, module='finance', entity_type='LateFinePosting', entity_id=posting.pk,
            actor=user, reason='Configured late fine posted', changes={
                'invoice_id': invoice.pk,
                'rule_id': rule.pk,
                'amount': str(posting.amount),
                'grace_days': posting.grace_days,
                'posted_on': posting.posted_on.isoformat(),
            },
        )
        count += 1
    return count
