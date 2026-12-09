from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from heapq import merge

from django.db import connection
from django.db.models import CharField, Count, DecimalField, F, OuterRef, Q, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Cast, Coalesce, Collate, NullIf, Round
from django.utils import timezone

from apps.audit.models import AuditAction, AuditLog
from apps.finance.access import filter_student_finance
from apps.finance.models import AdjustmentKind, FeeAdjustmentLedgerEntry, InvoiceStatus, PaymentTransaction
from apps.finance.web_views import BALANCE, NET_BILLED, scoped_invoices, with_invoice_class
from apps.students.models import ClassEnrollment


def report_invoices(user, scopes):
    invoices = scoped_invoices(user, scopes).exclude(status=InvoiceStatus.CANCELLED)
    enrollment = ClassEnrollment.objects.filter(
        student_id=OuterRef('student_id'), academic_year_id=OuterRef('academic_year_id'),
    ).order_by()
    return with_invoice_class(invoices).annotate(
        billing_section=NullIf(Subquery(enrollment.values('section_name')[:1]), Value('')),
    )


def restrict_invoices(invoices, user, scopes):
    return filter_student_finance(
        invoices, scopes, user=user, student_field='student_id', year_field='academic_year_id',
    )


def filter_invoice_cohort(invoices, selection):
    filters = {
        field: selection[key] for field, key in (
            ('academic_year', 'year'), ('billing_class', 'class'), ('billing_section', 'section'),
        ) if selection.get(key)
    }
    return invoices.filter(**filters)


def invoice_balances(invoices, selection):
    invoices = invoices.annotate(net_billed=NET_BILLED, balance=BALANCE)
    if selection.get('from_date'):
        invoices = invoices.filter(due_date__gte=selection['from_date'])
    if selection.get('to_date'):
        invoices = invoices.filter(due_date__lte=selection['to_date'])
    return invoices


def invoice_rows(invoices, status):
    if status in ('outstanding', 'overdue'):
        invoices = invoices.filter(balance__gt=0)
    if status == 'overdue':
        invoices = invoices.filter(due_date__lt=timezone.localdate())
    return invoices.select_related('academic_year', 'student').order_by('due_date', 'pk')


def balance_totals(invoices):
    overdue = Q(balance__gt=0, due_date__lt=timezone.localdate())
    return invoices.aggregate(
        invoiced=Sum('total_amount', default=0),
        concessions=Sum('concession_amount', default=0),
        fines=Sum('fine_amount', default=0),
        billed=Sum('net_billed', default=0),
        paid=Sum('paid_amount', default=0),
        outstanding=Sum('balance', filter=Q(balance__gt=0), default=0),
        overdue=Sum('balance', filter=overdue, default=0),
        overdue_count=Count('pk', filter=overdue),
    )


def _refunds():
    return FeeAdjustmentLedgerEntry.objects.filter(kind=AdjustmentKind.REFUND)


def payment_reconciliation(invoices):
    """Compare posted net receipts and refunds with each invoice's stored paid balance."""
    money = DecimalField(max_digits=16, decimal_places=2)
    receipts = PaymentTransaction.objects.filter(invoice_id=OuterRef('pk'), is_reversed=False).order_by()
    refunds = _refunds().filter(invoice_id=OuterRef('pk')).order_by()
    ledger_net = Coalesce(Subquery(receipts.values('invoice_id').annotate(
        total=Sum('amount_paid'),
    ).values('total'), output_field=money), Value(Decimal('0.00'), output_field=money))
    refunded = Coalesce(Subquery(refunds.values('invoice_id').annotate(
        total=Sum('amount'),
    ).values('total'), output_field=money), Value(Decimal('0.00'), output_field=money))
    return invoices.annotate(ledger_payment=ledger_net - refunded).annotate(
        payment_variance=Round(F('paid_amount') - F('ledger_payment'), precision=2),
    ).aggregate(
        stored_paid=Sum('paid_amount', default=0),
        ledger_paid=Sum('ledger_payment', default=0),
        mismatches=Count('pk', filter=~Q(payment_variance=0)),
        difference=Sum('payment_variance', default=0),
    )


def _reversal_posting_date():
    receipt_key = Cast(OuterRef('pk'), CharField(max_length=100))
    if connection.vendor == 'mysql':
        # Use an explicit collation when text casts inherit a different connection collation.
        receipt_key = Collate(receipt_key, 'utf8mb4_bin')
    audit = AuditLog.objects.filter(
        module='finance', entity_type='PaymentTransaction', action=AuditAction.PAYMENT_REVERSAL,
        entity_id=receipt_key,
    ).order_by('created_at', 'pk')
    return Subquery(audit.values('created_at')[:1])


def _in_date_range(queryset, field, selection):
    if selection.get('from_date'):
        start = timezone.make_aware(datetime.combine(selection['from_date'], time.min))
        queryset = queryset.filter(**{f'{field}__gte': start})
    if selection.get('to_date'):
        end = timezone.make_aware(datetime.combine(selection['to_date'], time.max))
        queryset = queryset.filter(**{f'{field}__lte': end})
    return queryset


@dataclass
class CashActivity:
    collections: QuerySet
    reversals: QuerySet
    refunds: QuerySet
    undated_reversals: QuerySet

    def totals(self):
        collected = self.collections.aggregate(amount=Sum('amount_paid', default=0))['amount']
        reversed_ = self.reversals.aggregate(amount=Sum('amount_paid', default=0))['amount']
        refunded = self.refunds.aggregate(amount=Sum('amount', default=0))['amount']
        undated = self.undated_reversals.aggregate(amount=Sum('amount_paid', default=0))['amount']
        return {
            'collected': collected, 'reversed': reversed_, 'refunded': refunded,
            'net': collected - reversed_ - refunded, 'undated': undated,
        }

    def export_rows(self):
        # Ordered queries can be merged as iterators, keeping CSV memory use bounded.
        collections = (
            (row.created_at, 'Collection', row.invoice, row, row.amount_paid, None, row.reference_number)
            for row in self.collections.select_related('invoice__academic_year', 'invoice__student')
            .order_by('created_at', 'pk').iterator(chunk_size=500)
        )
        reversals = self.reversals.select_related('invoice__academic_year', 'invoice__student')
        dated_reversals = (
            (row.reversal_at, 'Reversal', row.invoice, row, -row.amount_paid, None, row.reference_number)
            for row in reversals.filter(reversal_at__isnull=False).order_by('reversal_at', 'pk').iterator(chunk_size=500)
        )
        refunds = (
            (row.created_at, 'Refund', row.invoice, row.payment, -row.amount, row.request_id, row.disbursement_reference)
            for row in self.refunds.select_related('invoice__academic_year', 'invoice__student', 'payment')
            .order_by('created_at', 'pk').iterator(chunk_size=500)
        )
        yield from merge(collections, dated_reversals, refunds, key=lambda row: row[0])
        for row in reversals.filter(reversal_at__isnull=True).order_by('pk').iterator(chunk_size=500):
            yield None, 'Reversal', row.invoice, row, -row.amount_paid, None, row.reference_number


def cash_activity(invoices, selection):
    ids = invoices.order_by().values('pk')
    payments = PaymentTransaction.objects.filter(invoice_id__in=ids)
    reversals = payments.filter(is_reversed=True).annotate(reversal_at=_reversal_posting_date())
    return CashActivity(
        collections=_in_date_range(payments, 'created_at', selection),
        reversals=_in_date_range(reversals, 'reversal_at', selection),
        refunds=_in_date_range(_refunds().filter(invoice_id__in=ids), 'created_at', selection),
        undated_reversals=reversals.filter(reversal_at__isnull=True),
    )
