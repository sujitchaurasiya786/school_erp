from collections.abc import Mapping

from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ParseError, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.settings import api_settings

from apps.audit.models import AuditAction
from apps.finance.access import (
    filter_fee_structures, filter_student_finance, finance_scopes, has_global_scope,
)
from apps.finance.models import FeeHead, FeeStructure, PaymentTransaction, StudentInvoice
from apps.finance.serializers import (
    FeeHeadSerializer, FeeStructureSerializer, PaymentTransactionSerializer, StudentInvoiceSerializer,
)
from apps.finance.services import FinanceService, audit_configuration
from apps.rbac.permissions import HasDynamicPermission


class FinanceViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    global_write = False

    def get_permissions(self):
        self.required_permission = self.action_permissions.get(self.action)
        return super().get_permissions()

    def check_permissions(self, request):
        super().check_permissions(request)
        self.scopes = finance_scopes(request.user, self.required_permission)
        if self.required_permission and not self.scopes:
            raise PermissionDenied()
        if self.global_write and self.action in ('create', 'update', 'partial_update'):
            if not has_global_scope(self.scopes):
                raise PermissionDenied('This operation requires a school-wide assignment.')


class FinanceConfigurationViewSet(
    mixins.CreateModelMixin, mixins.UpdateModelMixin,
    mixins.ListModelMixin, mixins.RetrieveModelMixin, FinanceViewSet,
):
    global_write = True
    action_permissions = dict.fromkeys(
        ('list', 'retrieve', 'metadata'), 'finance.fee_structure.view',
    ) | dict.fromkeys(('create', 'update', 'partial_update'), 'finance.fee_structure.manage')

    @transaction.atomic
    def perform_create(self, serializer):
        self.save_with_audit(serializer, AuditAction.CREATE)

    @transaction.atomic
    def perform_update(self, serializer):
        model = type(serializer.instance)
        serializer.instance = get_object_or_404(
            model.objects.select_for_update(), pk=serializer.instance.pk,
        )
        self.save_with_audit(serializer, AuditAction.UPDATE)

    def save_with_audit(self, serializer, action):
        fields = [serializer.Meta.model._meta.get_field(name) for name in serializer.validated_data]
        before = {
            field.name: None if serializer.instance is None else str(field.value_from_object(serializer.instance))
            for field in fields
        }
        instance = serializer.save()
        audit_configuration(instance, before, self.request.user, action)


class FeeHeadViewSet(FinanceConfigurationViewSet):
    queryset = FeeHead.objects.all()
    serializer_class = FeeHeadSerializer


class FeeStructureViewSet(FinanceConfigurationViewSet):
    queryset = FeeStructure.objects.select_related('fee_head', 'academic_year')
    serializer_class = FeeStructureSerializer
    filterset_fields = ['academic_year', 'class_name', 'fee_head']

    def get_queryset(self):
        return filter_fee_structures(super().get_queryset(), self.scopes)

    def save_with_audit(self, serializer, action):
        try:
            with transaction.atomic():
                super().save_with_audit(serializer, action)
        except IntegrityError as exc:
            # A concurrent write can claim the same key after serializer validation.
            instance = serializer.instance
            data = serializer.validated_data
            key = {
                field: data[field] if field in data else getattr(instance, field)
                for field in ('academic_year', 'class_name', 'fee_head')
            }
            if FeeStructure.objects.filter(**key).exclude(pk=getattr(instance, 'pk', None)).exists():
                raise ValidationError({api_settings.NON_FIELD_ERRORS_KEY: [
                    'A fee structure already exists for this academic year, class, and fee head.',
                ]}) from exc
            raise


class StudentInvoiceViewSet(FinanceConfigurationViewSet):
    queryset = StudentInvoice.objects.select_related('student', 'academic_year')
    serializer_class = StudentInvoiceSerializer
    action_permissions = dict.fromkeys(
        ('list', 'retrieve', 'metadata'), 'finance.invoice.view',
    ) | dict.fromkeys(('create', 'update', 'partial_update'), 'finance.invoice.manage') | {
        'pay': 'finance.payment.record',
    }
    filterset_fields = ['status', 'academic_year']
    search_fields = ['invoice_number', 'student__admission_number', 'student__first_name']

    def get_queryset(self):
        user = self.request.user
        queryset = filter_student_finance(
            super().get_queryset(), self.scopes, user=user,
            student_field='student_id', year_field='academic_year_id',
        )
        if self.action in ('list', 'retrieve'):
            payments = filter_student_finance(
                PaymentTransaction.objects.select_related('collected_by'),
                finance_scopes(user, 'finance.payment.view'),
                user=user, student_field='invoice__student_id', year_field='invoice__academic_year_id',
            )
            queryset = queryset.prefetch_related(
                Prefetch('payments', queryset=payments, to_attr='visible_payments')
            )
        return queryset

    @action(detail=True, methods=['post'])
    def pay(self, request, pk=None):
        invoice = self.get_object()
        if not isinstance(request.data, Mapping):
            raise ParseError('Expected payment details as an object.')
        submission_id = request.headers.get('Idempotency-Key', request.data.get('submission_id'))
        if not isinstance(submission_id, str) or len(submission_id) > 128 or not submission_id.strip():
            raise ParseError('Send an Idempotency-Key or submission_id of 1 to 128 characters for this payment.')
        payment = FinanceService.record_payment(
            invoice.pk, request.data.get('amount'), request.data.get('payment_mode', 'CASH'),
            request.data.get('reference_number', ''), request.user, submission_id=submission_id.strip(),
        )
        return Response(PaymentTransactionSerializer(payment).data, status=status.HTTP_201_CREATED)


class PaymentTransactionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, FinanceViewSet):
    queryset = PaymentTransaction.objects.select_related('invoice', 'collected_by')
    serializer_class = PaymentTransactionSerializer
    action_permissions = dict.fromkeys(
        ('list', 'retrieve', 'metadata'), 'finance.payment.view',
    ) | {'reverse': 'finance.payment.reverse'}
    filterset_fields = ['payment_mode', 'is_reversed']
    search_fields = ['receipt_number', 'reference_number']

    def get_queryset(self):
        return filter_student_finance(
            super().get_queryset(), self.scopes, user=self.request.user,
            student_field='invoice__student_id', year_field='invoice__academic_year_id',
        )

    @action(detail=True, methods=['post'])
    def reverse(self, request, pk=None):
        payment = self.get_object()
        if not isinstance(request.data, Mapping):
            raise ParseError('Expected reversal details as an object.')
        reversed_payment = FinanceService.reverse_payment(
            payment.pk, request.data.get('reason'), request.user,
        )
        return Response(PaymentTransactionSerializer(reversed_payment).data)
