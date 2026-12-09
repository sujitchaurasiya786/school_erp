from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import DecimalValidator
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.finance.access import filter_student_finance, finance_scopes
from apps.finance.models import (
    AdjustmentKind, AdjustmentStatus, ConcessionCategory, FeeAdjustmentLedgerEntry,
    FeeAdjustmentRequest, InvoiceStatus, PaymentMode, PaymentTransaction, StudentInvoice,
)
from apps.finance.services import FinanceService
from common.exceptions import BusinessConflictError, PermissionDeniedError, SchoolERPException


_PERMISSIONS = {
    AdjustmentKind.REFUND: ('finance.refund.request', 'finance.refund.approve'),
    AdjustmentKind.CONCESSION: ('finance.concession.request', 'finance.concession.approve'),
}
_ZERO = Decimal('0.00')


def adjustment_permission(kind, *, review=False):
    if kind not in _PERMISSIONS:
        raise SchoolERPException('Choose a valid adjustment type.')
    request_permission, approve_permission = _PERMISSIONS[kind]
    return approve_permission if review else request_permission


def scoped_adjustments(user, permission):
    """Use the exact adjustment action and its assigned class or section."""
    kind = next((kind for kind, permissions in _PERMISSIONS.items() if permission in permissions), None)
    if kind is None:
        return FeeAdjustmentRequest.objects.none()
    return filter_student_finance(
        FeeAdjustmentRequest.objects.filter(kind=kind), finance_scopes(user, permission), user=user,
        student_field='invoice__student_id', year_field='invoice__academic_year_id',
    )


def refundable_amount(payment, *, reserve=True, lock=False):
    invoice = payment.invoice
    if payment.is_reversed or invoice.status == InvoiceStatus.CANCELLED:
        return _ZERO
    entries = payment.refund_entries.all()
    pending_requests = invoice.adjustment_requests.filter(
        kind=AdjustmentKind.REFUND, status=AdjustmentStatus.PENDING,
    )
    if lock:
        entries = entries.select_for_update()
        pending_requests = pending_requests.select_for_update()
    collected = payment.amount_paid - sum(entries.values_list('amount', flat=True), _ZERO)
    paid = invoice.paid_amount
    if reserve:
        for payment_id, amount in pending_requests.values_list('payment_id', 'amount'):
            paid -= amount
            if payment_id == payment.pk:
                collected -= amount
    return max(_ZERO, min(collected, paid))


def _clean_amount(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0:
            raise SchoolERPException('Enter an amount greater than zero.')
        DecimalValidator(10, 2)(amount)
    except InvalidOperation as exc:
        raise SchoolERPException('Enter a valid amount.') from exc
    except ValidationError as exc:
        raise SchoolERPException(exc.messages[0]) from exc
    return amount


def _clean_text(value, label, limit, *, required):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        if required:
            raise SchoolERPException(f'Enter {label} of at most {limit:,} characters.')
        raise SchoolERPException(f'{label.capitalize()} must be at most {limit:,} characters.')
    return value.strip()


def _validate_available(kind, amount, invoice, payment, *, reserve=False):
    if invoice.status == InvoiceStatus.CANCELLED:
        raise BusinessConflictError('A cancelled invoice cannot be adjusted.')
    if kind == AdjustmentKind.REFUND:
        maximum = refundable_amount(payment, reserve=reserve, lock=True)
        if amount > maximum:
            raise BusinessConflictError(f'Refund exceeds the available amount of ₹{maximum:.2f} for this receipt.')
    elif amount > invoice.balance_due:
        raise BusinessConflictError('The concession exceeds the outstanding invoice balance.')


def _log_adjustment(adjustment, action, actor, reason, **changes):
    AuditService.log(
        action=action, module='finance', entity_type='FeeAdjustmentRequest', entity_id=adjustment.pk,
        actor=actor, reason=reason, changes={
            'kind': adjustment.kind, 'invoice_id': adjustment.invoice_id, 'payment_id': adjustment.payment_id,
            'amount': str(adjustment.amount), 'category': adjustment.category, **changes,
        },
    )


@transaction.atomic
def request_adjustment(*, kind, invoice_id, amount, reason, user, submission_id, payment_id=None, category=''):
    scopes = finance_scopes(user, adjustment_permission(kind))
    if not scopes:
        raise PermissionDeniedError()
    amount = _clean_amount(amount)
    reason = _clean_text(reason, 'a reason', 1000, required=True)
    submission_id = _clean_text(submission_id, 'a submission ID', 100, required=True)
    if kind == AdjustmentKind.REFUND:
        if not payment_id or category:
            raise SchoolERPException('Select the receipt to refund.')
    elif payment_id or category not in ConcessionCategory.values:
        raise SchoolERPException('Select a valid concession category.')

    invoices = filter_student_finance(
        StudentInvoice.objects.all(), scopes, user=user, student_field='student_id', year_field='academic_year_id',
    )
    invoice = get_object_or_404(invoices.select_for_update(), pk=invoice_id)
    payment = None
    if payment_id:
        payment = get_object_or_404(PaymentTransaction.objects.select_for_update(), pk=payment_id, invoice=invoice)
        payment.invoice = invoice
    existing = invoice.adjustment_requests.select_for_update().filter(
        requested_by=user, submission_id=submission_id,
    ).first()
    if existing:
        if (existing.kind, existing.payment_id, existing.amount, existing.category, existing.reason) != (
            kind, payment.pk if payment else None, amount, category, reason,
        ):
            raise BusinessConflictError('This submission was already used. Reopen the form to make a new request.')
        return existing

    _validate_available(kind, amount, invoice, payment, reserve=True)
    adjustment = FeeAdjustmentRequest.objects.create(
        kind=kind, invoice=invoice, payment=payment, amount=amount, category=category, reason=reason,
        submission_id=submission_id, requested_by=user,
    )
    _log_adjustment(adjustment, AuditAction.CREATE, user, reason)
    return adjustment


@transaction.atomic
def review_adjustment(adjustment_id, *, approve, user, decision_note='', disbursement_reference=''):
    permissions = [adjustment_permission(kind, review=True) for kind in _PERMISSIONS]
    if not any(finance_scopes(user, permission) for permission in permissions):
        raise PermissionDeniedError()
    if not isinstance(approve, bool):
        raise SchoolERPException('Choose whether to approve or reject the request.')
    decision_note = _clean_text(decision_note, 'a decision note', 1000, required=not approve)
    disbursement_reference = _clean_text(disbursement_reference, 'disbursement reference', 100, required=False)

    reviewable = scoped_adjustments(user, permissions[0]) | scoped_adjustments(user, permissions[1])
    target = get_object_or_404(reviewable.only('invoice_id', 'payment_id'), pk=adjustment_id)
    invoice = get_object_or_404(StudentInvoice.objects.select_for_update(), pk=target.invoice_id)
    payment = None
    if target.payment_id:
        payment = get_object_or_404(
            PaymentTransaction.objects.select_for_update(), pk=target.payment_id, invoice=invoice,
        )
        payment.invoice = invoice
    adjustment = get_object_or_404(FeeAdjustmentRequest.objects.select_for_update(), pk=target.pk)
    if adjustment.requested_by_id == user.pk:
        raise PermissionDeniedError('A different staff member must review this request.')
    new_status = AdjustmentStatus.APPROVED if approve else AdjustmentStatus.REJECTED
    if adjustment.status != AdjustmentStatus.PENDING:
        if (adjustment.status, adjustment.reviewed_by_id, adjustment.decision_note, adjustment.disbursement_reference) == (
            new_status, user.pk, decision_note, disbursement_reference,
        ):
            return adjustment
        raise BusinessConflictError('This request already has a decision.')

    if disbursement_reference and (not approve or not payment):
        raise SchoolERPException('A disbursement reference applies only to refund approvals.')
    if approve and payment and payment.payment_mode != PaymentMode.CASH and not disbursement_reference:
        raise SchoolERPException('Enter the offline disbursement reference for this refund.')

    ledger_entry = None
    if approve:
        _validate_available(adjustment.kind, adjustment.amount, invoice, payment)
        if adjustment.kind == AdjustmentKind.REFUND:
            invoice.paid_amount -= adjustment.amount
            FinanceService.save_invoice_balance(invoice)
        else:
            invoice.concession_amount += adjustment.amount
            FinanceService.save_invoice_balance(invoice, 'concession_amount')
        ledger_entry = FeeAdjustmentLedgerEntry.objects.create(
            request=adjustment, invoice=invoice, payment=payment, amount=adjustment.amount,
            kind=adjustment.kind, posted_by=user, disbursement_reference=disbursement_reference,
        )

    adjustment.status = new_status
    adjustment.reviewed_by = user
    adjustment.reviewed_at = timezone.now()
    adjustment.decision_note = decision_note
    adjustment.disbursement_reference = disbursement_reference
    adjustment.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'decision_note', 'disbursement_reference', 'updated_at'])
    _log_adjustment(
        adjustment, AuditAction.APPROVE if approve else AuditAction.REJECT, user, decision_note,
        ledger_entry_id=ledger_entry.pk if ledger_entry else None,
    )
    return adjustment
