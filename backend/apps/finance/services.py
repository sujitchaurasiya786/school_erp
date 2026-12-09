import uuid
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from django.core.exceptions import ValidationError
from django.core.validators import DecimalValidator
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from apps.finance.models import AdjustmentStatus, InvoiceStatus, LateFinePosting, PaymentMode, PaymentTransaction, StudentInvoice
from apps.audit.services import AuditService
from apps.audit.models import AuditAction
from common.exceptions import SchoolERPException


def audit_configuration(instance, previous, user, action):
    AuditService.log(
        action=action,
        module='finance', entity_type=type(instance).__name__, entity_id=instance.pk,
        actor=user, changes={
            name: {'before': value, 'after': str(instance._meta.get_field(name).value_from_object(instance))}
            for name, value in previous.items()
        },
    )


class FinanceService:
    """
    Handles payment recording, invoice reconciliation, and reversals with audit trails.
    """

    @classmethod
    @transaction.atomic
    def adjust_invoice(cls, invoice_id, *, kind, amount, reason, user):
        invoice = get_object_or_404(StudentInvoice.objects.select_for_update(), pk=invoice_id)
        if invoice.status == InvoiceStatus.CANCELLED:
            raise SchoolERPException('A cancelled invoice cannot be adjusted.')
        if kind == 'concession':
            raise SchoolERPException('Concessions must go through the request and approval workflow.')
        if kind != 'fine':
            raise ValueError('Unknown invoice adjustment')
        policy_posting = LateFinePosting.objects.filter(invoice=invoice).first()
        if policy_posting and amount < policy_posting.amount:
            raise SchoolERPException('The fine cannot be reduced below the amount posted by the late-fine rule.')
        previous = invoice.fine_amount
        invoice.fine_amount = amount
        if invoice.balance_due < 0:
            raise SchoolERPException('The adjusted total cannot be less than the amount already paid.')
        if invoice.balance_due + invoice.paid_amount > Decimal('99999999.99'):
            raise SchoolERPException('The adjusted invoice total exceeds the supported amount.')
        if previous != amount:
            cls.save_invoice_balance(invoice, 'fine_amount')
            AuditService.log(
                action=AuditAction.UPDATE, module='finance', entity_type='StudentInvoice',
                entity_id=invoice.pk, actor=user, reason=reason,
                changes={'fine_amount': {'before': str(previous), 'after': str(amount)}},
            )

    @classmethod
    @transaction.atomic
    def record_payment(cls, invoice_id, amount, payment_mode, reference_number, user, *, submission_id=None):
        try:
            amount = Decimal(str(amount))
        except InvalidOperation as exc:
            raise SchoolERPException("Enter a valid payment amount.") from exc
        if not amount.is_finite() or amount <= 0:
            raise SchoolERPException("Payment amount must be greater than zero.")
        try:
            DecimalValidator(10, 2)(amount)
        except ValidationError as exc:
            raise SchoolERPException(exc.messages[0]) from exc
        if payment_mode not in PaymentMode.values:
            raise SchoolERPException("Select a valid offline payment mode.")
        if not isinstance(reference_number, str) or len(reference_number) > 100:
            raise SchoolERPException("Enter a payment reference of at most 100 characters.")
        reference_number = reference_number.strip()
        if payment_mode != PaymentMode.CASH and not reference_number:
            raise SchoolERPException("A reference is required for non-cash payments.")

        invoice = get_object_or_404(StudentInvoice.objects.select_for_update(), pk=invoice_id)
        receipt_num = f"REC-{timezone.localdate().year}-{uuid.uuid4().hex.upper()}"
        if submission_id is not None:
            digest = sha256(f'{invoice.pk}:{submission_id}'.encode()).hexdigest()[:40].upper()
            receipt_num = f'REC-{digest}'
            existing = invoice.payments.select_for_update().filter(receipt_number=receipt_num).first()
            if existing:
                if (existing.amount_paid, existing.payment_mode, existing.reference_number, existing.collected_by_id) != (
                    amount, payment_mode, reference_number, user.pk,
                ):
                    raise SchoolERPException('This submission was already used. Reopen the invoice to record another payment.')
                return existing
        if invoice.status == InvoiceStatus.CANCELLED:
            raise SchoolERPException("A cancelled invoice cannot accept payments.")
        if amount > invoice.balance_due:
            raise SchoolERPException(f"Amount ₹{amount} exceeds remaining balance ₹{invoice.balance_due}.")

        payment = PaymentTransaction.objects.create(
            receipt_number=receipt_num,
            invoice=invoice,
            amount_paid=amount,
            payment_mode=payment_mode,
            reference_number=reference_number,
            collected_by=user
        )

        invoice.paid_amount += amount
        cls.save_invoice_balance(invoice)

        AuditService.log(
            action=AuditAction.CREATE,
            module='finance',
            entity_type='PaymentTransaction',
            entity_id=payment.id,
            actor=user,
            reason=f"Payment recorded: ₹{amount} for invoice {invoice.invoice_number}"
        )
        return payment

    @classmethod
    @transaction.atomic
    def reverse_payment(cls, payment_id, reason, user):
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise SchoolERPException("Enter a reversal reason of at most 1,000 characters.")
        reason = reason.strip()
        invoice_id = get_object_or_404(
            PaymentTransaction.objects.values_list('invoice_id', flat=True), pk=payment_id,
        )
        # Collection and reversal both lock the invoice before changing its balance.
        invoice = get_object_or_404(StudentInvoice.objects.select_for_update(), pk=invoice_id)
        payment = get_object_or_404(
            PaymentTransaction.objects.select_for_update(), pk=payment_id, invoice_id=invoice.pk,
        )
        if payment.is_reversed:
            raise SchoolERPException("Payment has already been reversed.")
        if payment.refund_requests.select_for_update().filter(
            status__in=[AdjustmentStatus.PENDING, AdjustmentStatus.APPROVED],
        ).exists():
            raise SchoolERPException('A payment with a pending or approved refund cannot be reversed.')
        if invoice.paid_amount < payment.amount_paid:
            raise SchoolERPException("The invoice balance must be reconciled before reversing this payment.")

        payment.is_reversed = True
        payment.reversal_reason = reason
        payment.save(update_fields=['is_reversed', 'reversal_reason', 'updated_at'])

        invoice.paid_amount -= payment.amount_paid
        cls.save_invoice_balance(invoice)

        AuditService.log(
            action=AuditAction.PAYMENT_REVERSAL,
            module='finance',
            entity_type='PaymentTransaction',
            entity_id=payment.id,
            actor=user,
            reason=reason,
            changes={'receipt_number': payment.receipt_number, 'amount': str(payment.amount_paid)},
        )
        return payment

    @staticmethod
    def save_invoice_balance(invoice, *updated_fields):
        if invoice.status != InvoiceStatus.CANCELLED:
            if invoice.balance_due <= 0:
                invoice.status = InvoiceStatus.PAID
            elif invoice.paid_amount > 0:
                invoice.status = InvoiceStatus.PARTIALLY_PAID
            else:
                invoice.status = InvoiceStatus.UNPAID
        invoice.save(update_fields=['paid_amount', 'status', 'updated_at', *updated_fields])
