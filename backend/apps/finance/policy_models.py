from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from common.models import TimeStampedModel


class LateFineRule(TimeStampedModel):
    academic_year = models.OneToOneField('school_config.AcademicYear', on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    grace_days = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(366)])

    class Meta:
        db_table = 'finance_late_fine_rules'
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='finance_late_fine_positive'),
            models.CheckConstraint(condition=Q(grace_days__lte=366), name='finance_late_fine_grace_max'),
        ]

    def __str__(self):
        return f'Late fine for {self.academic_year}'


class LateFinePosting(models.Model):
    invoice = models.OneToOneField('finance.StudentInvoice', on_delete=models.PROTECT, related_name='late_fine_posting')
    rule = models.ForeignKey(LateFineRule, on_delete=models.PROTECT, related_name='postings')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    grace_days = models.PositiveSmallIntegerField()
    posted_on = models.DateField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'finance_late_fine_postings'


class TransportBillingSnapshot(models.Model):
    invoice = models.OneToOneField('finance.StudentInvoice', on_delete=models.PROTECT, related_name='transport_billing')
    allocation = models.ForeignKey('transport.StudentTransportAllocation', on_delete=models.PROTECT)
    route_stop_id = models.PositiveBigIntegerField()
    route_name = models.CharField(max_length=100)
    stop_name = models.CharField(max_length=100)
    monthly_fare = models.DecimalField(max_digits=8, decimal_places=2)
    cycle_months = models.PositiveSmallIntegerField()

    class Meta:
        db_table = 'finance_transport_billing_snapshots'
