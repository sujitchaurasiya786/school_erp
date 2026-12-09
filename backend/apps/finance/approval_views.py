from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from apps.finance.access import finance_scopes
from apps.finance.adjustments import (
    adjustment_permission, refundable_amount, request_adjustment, review_adjustment, scoped_adjustments,
)
from apps.finance.approval_forms import AdjustmentRequestForm, AdjustmentReviewForm
from apps.finance.models import AdjustmentKind, AdjustmentStatus, FeeAdjustmentRequest, InvoiceStatus
from apps.finance.web_views import (
    INVOICE_VIEW, RECEIPT_VIEW, require_finance_scopes, scoped_invoices, scoped_receipts,
)
from common.exceptions import SchoolERPException


QUEUE_ROUTES = {AdjustmentKind.CONCESSION: 'finance-concessions', AdjustmentKind.REFUND: 'finance-refunds'}


def visible_adjustments(user, kind):
    request_permission = adjustment_permission(kind)
    review_permission = adjustment_permission(kind, review=True)
    if not (finance_scopes(user, request_permission) or finance_scopes(user, review_permission)):
        raise PermissionDenied
    own = scoped_adjustments(user, request_permission).filter(requested_by=user).order_by()
    reviewable = scoped_adjustments(user, review_permission).order_by()
    return FeeAdjustmentRequest.objects.filter(kind=kind).filter(
        Q(pk__in=own.values('pk')) | Q(pk__in=reviewable.values('pk')),
    ).select_related('invoice__student', 'payment', 'requested_by', 'reviewed_by')


@never_cache
@login_required(login_url='login')
@require_safe
def adjustment_queue(request, kind):
    queryset = visible_adjustments(request.user, kind)
    counts = {row['status']: row['count'] for row in queryset.order_by().values('status').annotate(count=Count('pk'))}
    selected_status = request.GET.get('status', '')
    if selected_status in AdjustmentStatus.values:
        queryset = queryset.filter(status=selected_status)
    search = request.GET.get('q', '').strip()[:100]
    if search:
        queryset = queryset.filter(
            Q(invoice__invoice_number__icontains=search) | Q(payment__receipt_number__icontains=search)
            | Q(invoice__student__admission_number__icontains=search)
            | Q(invoice__student__first_name__icontains=search) | Q(invoice__student__last_name__icontains=search),
        )
    source_route = 'finance-receipts' if kind == AdjustmentKind.REFUND else 'finance-invoices'
    source_permission = RECEIPT_VIEW if kind == AdjustmentKind.REFUND else INVOICE_VIEW
    return render(request, 'dashboard/finance/approval_queue.html', {
        'kind': kind, 'title': f'{AdjustmentKind(kind).label}s', 'queue_route': QUEUE_ROUTES[kind],
        'source_route': source_route,
        'can_request': bool(finance_scopes(request.user, adjustment_permission(kind))
                            and finance_scopes(request.user, source_permission)),
        'can_view_applied': kind == AdjustmentKind.CONCESSION and bool(finance_scopes(request.user, INVOICE_VIEW)),
        'selected_status': selected_status, 'statuses': AdjustmentStatus.choices, 'search': search,
        'pending_count': counts.get(AdjustmentStatus.PENDING, 0),
        'approved_count': counts.get(AdjustmentStatus.APPROVED, 0),
        'rejected_count': counts.get(AdjustmentStatus.REJECTED, 0),
        'page': Paginator(queryset.order_by('-created_at', '-pk'), 25).get_page(request.GET.get('page')),
    })


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def submit_adjustment(request, pk, kind):
    user = request.user
    request_scopes = require_finance_scopes(request, adjustment_permission(kind))
    payment = None
    if kind == AdjustmentKind.REFUND:
        visible_receipts = scoped_receipts(user, require_finance_scopes(request, RECEIPT_VIEW)).order_by()
        payment = get_object_or_404(scoped_receipts(user, request_scopes).filter(pk__in=visible_receipts.values('pk')), pk=pk)
        invoice = payment.invoice
        available = refundable_amount(payment)
        back_route = 'finance-receipt-detail'
    else:
        visible_invoices = scoped_invoices(user, require_finance_scopes(request, INVOICE_VIEW)).order_by()
        invoice = get_object_or_404(
            scoped_invoices(user, request_scopes).filter(pk__in=visible_invoices.values('pk')).select_related('student'), pk=pk,
        )
        available = max(0, invoice.balance_due) if invoice.status != InvoiceStatus.CANCELLED else 0
        back_route = 'finance-invoice-detail'

    is_post = request.method == 'POST'
    form = AdjustmentRequestForm(
        request.POST if is_post else None, kind=kind, initial={'submission_id': uuid4()},
    )
    if is_post and form.is_valid():
        try:
            adjustment = request_adjustment(
                kind=kind, invoice_id=invoice.pk, payment_id=payment.pk if payment else None,
                amount=form.cleaned_data['amount'], reason=form.cleaned_data['reason'],
                category=form.cleaned_data.get('category', ''), user=user,
                submission_id=str(form.cleaned_data['submission_id']),
            )
        except SchoolERPException as exc:
            form.add_error(None, str(exc.detail))
        else:
            messages.success(request, f'{AdjustmentKind(kind).label} request submitted for review.')
            return redirect('finance-adjustment-detail', kind=kind.lower(), pk=adjustment.pk)
    return render(request, 'dashboard/finance/approval_request.html', {
        'form': form, 'kind': kind, 'kind_label': AdjustmentKind(kind).label, 'invoice': invoice,
        'payment': payment, 'available': available, 'back_route': back_route, 'back_pk': pk,
    })


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def adjustment_detail(request, kind, pk):
    try:
        adjustment_kind = AdjustmentKind(kind.upper())
    except ValueError:
        raise Http404 from None
    user = request.user
    adjustment = get_object_or_404(visible_adjustments(user, adjustment_kind), pk=pk)
    can_review = adjustment.requested_by_id != user.pk and scoped_adjustments(
        user, adjustment_permission(adjustment_kind, review=True),
    ).filter(pk=pk).exists()
    is_post = request.method == 'POST'
    if is_post and not can_review:
        raise PermissionDenied
    form = None
    if can_review and (is_post or adjustment.status == AdjustmentStatus.PENDING):
        form = AdjustmentReviewForm(request.POST if is_post else None, payment=adjustment.payment)
        if is_post and form.is_valid():
            values = form.cleaned_data
            try:
                review_adjustment(
                    pk, approve=values['decision'] == 'approve', user=user,
                    decision_note=values['decision_note'],
                    disbursement_reference=values.get('disbursement_reference', '') if values['decision'] == 'approve' else '',
                )
            except SchoolERPException as exc:
                form.add_error(None, str(exc.detail))
            else:
                messages.success(request, 'Decision recorded.')
                return redirect('finance-adjustment-detail', kind=kind, pk=pk)
    return render(request, 'dashboard/finance/approval_detail.html', {
        'adjustment': adjustment, 'form': form, 'queue_route': QUEUE_ROUTES[adjustment_kind],
        'can_view_invoice': scoped_invoices(user, finance_scopes(user, INVOICE_VIEW)).filter(pk=adjustment.invoice_id).exists(),
        'can_view_receipt': bool(adjustment.payment_id and scoped_receipts(
            user, finance_scopes(user, RECEIPT_VIEW),
        ).filter(pk=adjustment.payment_id).exists()),
    })
