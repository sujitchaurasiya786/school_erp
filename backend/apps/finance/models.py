from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.finance.policy_models import LateFinePosting, LateFineRule, TransportBillingSnapshot
from common.models import TimeStampedModel


class FeeFrequency(models.TextChoices):
    ONE_TIME = 'ONE_TIME', _('One Time')
    MONTHLY = 'MONTHLY', _('Monthly')
    QUARTERLY = 'QUARTERLY', _('Quarterly')
    HALF_YEARLY = 'HALF_YEARLY', _('Half-Yearly')
    ANNUAL = 'ANNUAL', _('Annual')


class PaymentMode(models.TextChoices):
    CASH = 'CASH', _('Cash')
    CHEQUE = 'CHEQUE', _('Cheque')
    UPI = 'UPI', _('UPI / Net Banking')
    DEMAND_DRAFT = 'DEMAND_DRAFT', _('Demand Draft')


class InvoiceStatus(models.TextChoices):
    UNPAID = 'UNPAID', _('Unpaid')
    PARTIALLY_PAID = 'PARTIALLY_PAID', _('Partially Paid')
    PAID = 'PAID', _('Paid')
    CANCELLED = 'CANCELLED', _('Cancelled')


class FeeHead(TimeStampedModel):
    """
    Fee categories (e.g. Tuition Fee, Admission Fee, Annual Charges, Exam Fee, Transport Fee).
    """
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, unique=True)
    description = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'finance_fee_heads'

    def __str__(self):
        return self.name


class FeeStructure(TimeStampedModel):
    """
    Class-wise fee structure per academic year.
    """
    academic_year = models.ForeignKey('school_config.AcademicYear', on_delete=models.CASCADE)
    class_name = models.CharField(max_length=50, help_text=_("e.g. Class 10"))
    fee_head = models.ForeignKey(FeeHead, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    frequency = models.CharField(max_length=20, choices=FeeFrequency.choices, default=FeeFrequency.MONTHLY)
    uses_transport_fare = models.BooleanField(
        default=False, help_text=_('Use the student’s verified route stop fare instead of the fixed amount.'),
    )

    class Meta:
        db_table = 'finance_fee_structures'
        unique_together = ('academic_year', 'class_name', 'fee_head')

    def __str__(self):
        charge = _('Route stop fare') if self.uses_transport_fare else f'₹{self.amount}'
        return f'{self.class_name} - {self.fee_head.name}: {charge} ({self.frequency})'


class StudentInvoice(TimeStampedModel):
    """
    Invoice generated for a student.
    """
    invoice_number = models.CharField(max_length=50, unique=True, db_index=True)
    student = models.ForeignKey('students.Student', on_delete=models.PROTECT, related_name='invoices')
    academic_year = models.ForeignKey('school_config.AcademicYear', on_delete=models.PROTECT)
    title = models.CharField(max_length=150)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    concession_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    fine_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    due_date = models.DateField()
    status = models.CharField(max_length=20, choices=InvoiceStatus.choices, default=InvoiceStatus.UNPAID)

    class Meta:
        db_table = 'finance_invoices'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.invoice_number} - {self.student.admission_number}: ₹{self.total_amount}"

    @staticmethod
    def calculate_balance(total, fine, paid, concession):
        return (total + fine) - (paid + concession)

    @property
    def balance_due(self):
        return self.calculate_balance(self.total_amount, self.fine_amount, self.paid_amount, self.concession_amount)


class PaymentTransaction(TimeStampedModel):
    """
    Payment receipts. Never deleted; only reversed with an audit record.
    """
    receipt_number = models.CharField(max_length=50, unique=True, db_index=True)
    invoice = models.ForeignKey(StudentInvoice, on_delete=models.PROTECT, related_name='payments')
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2)
    payment_mode = models.CharField(max_length=20, choices=PaymentMode.choices, default=PaymentMode.CASH)
    reference_number = models.CharField(max_length=100, blank=True, default='', help_text=_("Cheque/UPI ref"))
    collected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    is_reversed = models.BooleanField(default=False)
    reversal_reason = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'finance_payments'

    def __str__(self):
        return f"Receipt #{self.receipt_number} - ₹{self.amount_paid}"


class AdjustmentKind(models.TextChoices):
    REFUND = 'REFUND', _('Refund')
    CONCESSION = 'CONCESSION', _('Concession')


class AdjustmentStatus(models.TextChoices):
    PENDING = 'PENDING', _('Pending review')
    APPROVED = 'APPROVED', _('Approved')
    REJECTED = 'REJECTED', _('Rejected')


class ConcessionCategory(models.TextChoices):
    SIBLING = 'SIBLING', _('Sibling')
    STAFF_CHILD = 'STAFF_CHILD', _('Staff child')
    RTE = 'RTE', _('RTE')
    MERIT = 'MERIT', _('Merit')
    OTHER = 'OTHER', _('Other')


class FeeAdjustmentRequest(TimeStampedModel):
    kind = models.CharField(max_length=12, choices=AdjustmentKind.choices)
    status = models.CharField(max_length=10, choices=AdjustmentStatus.choices, default=AdjustmentStatus.PENDING)
    invoice = models.ForeignKey(StudentInvoice, on_delete=models.PROTECT, related_name='adjustment_requests')
    payment = models.ForeignKey(
        PaymentTransaction, on_delete=models.PROTECT, null=True, blank=True, related_name='refund_requests',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    category = models.CharField(max_length=12, choices=ConcessionCategory.choices, blank=True, default='')
    reason = models.TextField()
    submission_id = models.CharField(max_length=100)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default='')
    disbursement_reference = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        db_table = 'finance_adjustment_requests'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['kind', 'status', 'created_at'], name='finance_adjustment_queue_idx')]
        constraints = [
            models.UniqueConstraint(
                fields=['invoice', 'requested_by', 'submission_id'], name='finance_adjustment_submission_uniq',
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='finance_adjustment_positive'),
            models.CheckConstraint(
                condition=(models.Q(kind=AdjustmentKind.REFUND, payment__isnull=False, category='')
                           | (models.Q(kind=AdjustmentKind.CONCESSION, payment__isnull=True)
                              & models.Q(category__in=ConcessionCategory.values))),
                name='finance_adjustment_source_valid',
            ),
            models.CheckConstraint(
                condition=(models.Q(status=AdjustmentStatus.PENDING, reviewed_at__isnull=True, reviewed_by__isnull=True)
                           | (models.Q(status__in=[AdjustmentStatus.APPROVED, AdjustmentStatus.REJECTED],
                                       reviewed_at__isnull=False, reviewed_by__isnull=False)
                              & ~models.Q(reviewed_by=models.F('requested_by')))),
                name='finance_adjustment_review_valid',
            ),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} #{self.pk}'


class FeeAdjustmentLedgerEntry(models.Model):
    """Permanent posting created when an adjustment is approved."""

    request = models.OneToOneField(FeeAdjustmentRequest, on_delete=models.PROTECT, related_name='ledger_entry')
    invoice = models.ForeignKey(StudentInvoice, on_delete=models.PROTECT, related_name='adjustment_entries')
    payment = models.ForeignKey(
        PaymentTransaction, on_delete=models.PROTECT, null=True, blank=True, related_name='refund_entries',
    )
    kind = models.CharField(max_length=12, choices=AdjustmentKind.choices)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    disbursement_reference = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        db_table = 'finance_adjustment_entries'
        ordering = ['-created_at', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='finance_posting_positive'),
            models.CheckConstraint(
                condition=(models.Q(kind=AdjustmentKind.REFUND, payment__isnull=False)
                           | models.Q(kind=AdjustmentKind.CONCESSION, payment__isnull=True)),
                name='finance_posting_source_valid',
            ),
        ]
