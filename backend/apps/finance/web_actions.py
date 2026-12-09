from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from apps.audit.models import AuditAction
from apps.finance.access import finance_scopes, has_global_scope
from apps.finance.adjustments import refundable_amount
from apps.finance.billing import billable_enrollments, billing_candidates, billing_preview, generate_invoices
from apps.finance.forms import AdjustmentForm, BillingForm, PaymentForm, ReversalForm
from apps.finance.models import AdjustmentStatus, InvoiceStatus, StudentInvoice
from apps.finance.services import FinanceService, audit_configuration
from apps.finance.web_views import (
    INVOICE_MANAGE, INVOICE_VIEW, RECEIPT_VIEW, require_finance_scopes, scoped_invoices, scoped_receipts,
)
from apps.school_config.models import SchoolProfile
from apps.students.models import Student
from common.exceptions import SchoolERPException


BILLING_PREVIEW_SALT = 'finance.billing-preview'
INVOICE_ADJUSTMENTS = {'fine': ('finance.invoice.manage', 'fine_amount', 'Set Fine')}


def require_global_management(request, permission):
    if not has_global_scope(require_finance_scopes(request, permission)):
        raise PermissionDenied


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def edit_setup(request, form_class, heading, back_url, pk=None, permission='finance.fee_structure.manage'):
    require_global_management(request, permission)
    model = form_class._meta.model
    is_post = request.method == 'POST'
    with transaction.atomic():
        queryset = model.objects.select_for_update() if is_post else model.objects.all()
        instance = get_object_or_404(queryset, pk=pk) if pk is not None else None
        previous = {
            name: str(model._meta.get_field(name).value_from_object(instance)) if instance else None
            for name in form_class._meta.fields
        }
        form = form_class(request.POST if is_post else None, instance=instance)
        if is_post and form.is_valid():
            try:
                with transaction.atomic():
                    saved = form.save()
                    audit_configuration(saved, previous, request.user, AuditAction.UPDATE if pk else AuditAction.CREATE)
            except IntegrityError:
                form.add_error(None, 'A fee setup record with these details already exists.')
            else:
                messages.success(request, 'Fee setup saved.')
                return redirect(back_url)
    return render(request, 'dashboard/finance/form.html', {'title': heading, 'form': form, 'back_url': back_url})


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def billing(request):
    require_global_management(request, INVOICE_MANAGE)
    is_post = request.method == 'POST'
    form = BillingForm(request.POST if is_post else None, initial={'billing_date': timezone.localdate()})
    back_url = 'finance-invoices' if finance_scopes(request.user, INVOICE_VIEW) else 'home-dashboard'
    context = {'form': form, 'back_url': back_url}
    if is_post and form.is_valid():
        details = form.cleaned_data
        try:
            if request.POST.get('action') == 'generate':
                snapshot = signing.loads(request.POST.get('preview', ''), salt=BILLING_PREVIEW_SALT, max_age=1800)
                created, skipped = generate_invoices(**details, user=request.user, snapshot=snapshot)
                messages.success(request, f'Created {created} invoices. Skipped {skipped} already billed.')
                return redirect(back_url)
            structure, due_date = details['structure'], details['due_date']
            period, numbers = billing_candidates(structure, details['billing_date'], details['admission_number'])
            existing = set(StudentInvoice.objects.filter(invoice_number__in=numbers.values()).values_list('invoice_number', flat=True))
            amounts, snapshot = billing_preview(structure, period, due_date, numbers)
            transport = structure.uses_transport_fare
            context.update(
                period=period, new_count=len(numbers) - len(existing), existing_count=len(existing),
                transport=transport, fee=structure.amount if not transport else None,
                subtotal=sum(amounts[student_id] for student_id, number in numbers.items() if number not in existing),
                preview=signing.dumps(snapshot, salt=BILLING_PREVIEW_SALT),
            )
            if details['admission_number']:
                student_id = next(iter(numbers))
                context['billing_student'] = Student.objects.filter(pk=student_id).first()
                context['fee'] = amounts[student_id]
        except signing.BadSignature:
            form.add_error(None, 'Preview the invoices again before generating them.')
        except SchoolERPException as exc:
            form.add_error(None, str(exc.detail))
    return render(request, 'dashboard/finance/billing.html', context)


@never_cache
@login_required(login_url='login')
@require_safe
def billing_students(request):
    require_global_management(request, INVOICE_MANAGE)
    try:
        structure = BillingForm().fields['structure'].clean(request.GET.get('structure'))
    except ValidationError as exc:
        raise Http404 from exc
    enrollments = billable_enrollments(structure).select_related('student').only(
        'student', 'student__first_name', 'student__last_name', 'student__admission_number',
    ).order_by('student__first_name', 'student__last_name', 'student__admission_number')
    return JsonResponse({'students': [
        {'admission_number': enrollment.student.admission_number, 'name': enrollment.student.full_name}
        for enrollment in enrollments
    ]})


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def invoice_detail(request, pk):
    user = request.user
    view_scopes = require_finance_scopes(request, INVOICE_VIEW)
    invoice = get_object_or_404(scoped_invoices(user, view_scopes).select_related(
        'student', 'academic_year', 'transport_billing', 'late_fine_posting',
    ), pk=pk)
    receipt_scopes = finance_scopes(user, RECEIPT_VIEW)
    payments = scoped_receipts(user, receipt_scopes).filter(invoice=invoice).order_by('-created_at', '-pk')
    record_scopes = finance_scopes(user, 'finance.payment.record')
    is_post = request.method == 'POST'
    can_record = False
    if record_scopes and (is_post or (invoice.status != InvoiceStatus.CANCELLED and invoice.balance_due > 0)):
        can_record = scoped_invoices(user, record_scopes).filter(pk=pk).exists()
    if is_post and not can_record:
        raise PermissionDenied
    form = None
    if can_record:
        form = PaymentForm(
            request.POST if is_post else None,
            initial={'amount': invoice.balance_due, 'submission_id': uuid4()},
        )
    if is_post and form.is_valid():
        try:
            payment = FinanceService.record_payment(invoice.pk, user=user, **form.cleaned_data)
        except SchoolERPException as exc:
            form.add_error(None, str(exc.detail))
        else:
            messages.success(request, f'Payment recorded. Receipt {payment.receipt_number}.')
            if payments.filter(pk=payment.pk).exists():
                return redirect('finance-receipt-detail', pk=payment.pk)
            return redirect('finance-invoice-detail', pk=invoice.pk)
    return render(request, 'dashboard/finance/invoice_detail.html', {
        'invoice': invoice, 'form': form, 'payments': payments, 'can_view_payments': bool(receipt_scopes),
        'can_request_concession': (
            invoice.status != InvoiceStatus.CANCELLED and invoice.balance_due > 0
            and scoped_invoices(user, finance_scopes(user, 'finance.concession.request')).filter(pk=pk).exists()
        ),
        'adjustments': [
            (kind, title) for kind, (permission, _, title) in INVOICE_ADJUSTMENTS.items()
            if invoice.status != InvoiceStatus.CANCELLED and has_global_scope(finance_scopes(user, permission))
        ],
    })


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def invoice_adjustment(request, pk, kind):
    permission, field, title = INVOICE_ADJUSTMENTS[kind]
    require_global_management(request, permission)
    view_scopes = require_finance_scopes(request, INVOICE_VIEW)
    invoice = get_object_or_404(scoped_invoices(request.user, view_scopes), pk=pk)
    form = AdjustmentForm(
        request.POST if request.method == 'POST' else None, initial={'amount': getattr(invoice, field)},
    )
    if request.method == 'POST' and form.is_valid():
        try:
            FinanceService.adjust_invoice(invoice.pk, kind=kind, user=request.user, **form.cleaned_data)
        except SchoolERPException as exc:
            form.add_error(None, str(exc.detail))
        else:
            messages.success(request, 'Invoice adjustment saved.')
            return redirect('finance-invoice-detail', pk=pk)
    return render(request, 'dashboard/finance/form.html', {
        'title': title, 'form': form, 'back_url': 'finance-invoice-detail', 'back_pk': pk,
    })


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def receipt_detail(request, pk):
    user = request.user
    payment = get_object_or_404(scoped_receipts(user, require_finance_scopes(request, RECEIPT_VIEW)), pk=pk)
    reverse_scopes = finance_scopes(user, 'finance.payment.reverse')
    can_reverse = reverse_scopes and scoped_receipts(user, reverse_scopes).filter(pk=pk).exists()
    has_refund = payment.refund_requests.filter(status__in=[AdjustmentStatus.PENDING, AdjustmentStatus.APPROVED]).exists()
    is_post = request.method == 'POST'
    if is_post and not can_reverse:
        raise PermissionDenied
    form = ReversalForm(request.POST if is_post else None) if can_reverse and (
        is_post or (not payment.is_reversed and not has_refund)
    ) else None
    if is_post and form.is_valid():
        try:
            FinanceService.reverse_payment(payment.pk, form.cleaned_data['reason'], user)
        except SchoolERPException as exc:
            form.add_error(None, str(exc.detail))
        else:
            messages.success(request, 'Payment reversed and invoice balance updated.')
            return redirect('finance-receipt-detail', pk=pk)
    profile = SchoolProfile.objects.first()
    available_to_refund = refundable_amount(payment)
    return render(request, 'dashboard/finance/receipt_detail.html', {
        'payment': payment, 'form': form, 'school_name': profile.school_name if profile else '',
        'can_view_invoice': scoped_invoices(user, finance_scopes(user, INVOICE_VIEW)).filter(pk=payment.invoice_id).exists(),
        'can_request_refund': available_to_refund > 0 and scoped_receipts(
            user, finance_scopes(user, 'finance.refund.request'),
        ).filter(pk=pk).exists(),
        'refunded_amount': payment.refund_entries.aggregate(total=Sum('amount'))['total'],
    })
