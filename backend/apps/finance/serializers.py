from decimal import Decimal

from rest_framework import serializers
from apps.academics.models import SchoolClass
from apps.finance.models import FeeHead, FeeStructure, StudentInvoice, PaymentTransaction


class FeeHeadSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeeHead
        fields = ['id', 'name', 'code', 'description']


class FeeStructureSerializer(serializers.ModelSerializer):
    fee_head_name = serializers.ReadOnlyField(source='fee_head.name')

    class Meta:
        model = FeeStructure
        fields = [
            'id', 'academic_year', 'class_name', 'fee_head', 'fee_head_name', 'amount',
            'frequency', 'uses_transport_fare',
        ]
        extra_kwargs = {
            'amount': {'min_value': Decimal('0.00')},
            'class_name': {'trim_whitespace': False},
        }

    def validate_class_name(self, value):
        if self.instance is not None and value == self.instance.class_name:
            return value
        try:
            return SchoolClass.objects.get(name=value.strip()).name
        except SchoolClass.DoesNotExist as exc:
            raise serializers.ValidationError('Select an existing school class.') from exc


class PaymentTransactionSerializer(serializers.ModelSerializer):
    collected_by_name = serializers.ReadOnlyField(source='collected_by.get_full_name')

    class Meta:
        model = PaymentTransaction
        fields = [
            'id', 'receipt_number', 'invoice', 'amount_paid', 'payment_mode',
            'reference_number', 'collected_by', 'collected_by_name',
            'is_reversed', 'reversal_reason', 'created_at'
        ]
        read_only_fields = ['id', 'receipt_number', 'is_reversed', 'created_at']


class StudentInvoiceSerializer(serializers.ModelSerializer):
    invoice_identity_fields = {'invoice_number', 'student', 'academic_year', 'total_amount'}
    payments = serializers.SerializerMethodField()
    student_name = serializers.ReadOnlyField(source='student.full_name')
    admission_number = serializers.ReadOnlyField(source='student.admission_number')
    balance_due = serializers.ReadOnlyField()

    class Meta:
        model = StudentInvoice
        fields = [
            'id', 'invoice_number', 'student', 'student_name', 'admission_number',
            'academic_year', 'title', 'total_amount', 'concession_amount',
            'fine_amount', 'paid_amount', 'balance_due', 'due_date', 'status',
            'payments', 'created_at'
        ]
        read_only_fields = [
            'id', 'concession_amount', 'fine_amount', 'paid_amount', 'status', 'created_at',
        ]
        extra_kwargs = {'total_amount': {'min_value': Decimal('0.01')}}

    def get_fields(self):
        fields = super().get_fields()
        if isinstance(self.instance, StudentInvoice):
            for name in self.invoice_identity_fields:
                fields[name].required = False
        return fields

    def get_payments(self, invoice):
        return PaymentTransactionSerializer(getattr(invoice, 'visible_payments', []), many=True).data

    def validate(self, attrs):
        ledger_fields = {'concession_amount', 'fine_amount', 'paid_amount', 'status'}
        if self.instance is not None:
            ledger_fields.update(self.invoice_identity_fields)
        if ledger_fields.intersection(self.initial_data):
            raise serializers.ValidationError(
                'Invoice identity, amounts, and status are controlled by the billing workflow.'
            )
        return attrs
