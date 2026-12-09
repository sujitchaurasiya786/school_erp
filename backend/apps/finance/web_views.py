from datetime import datetime, time

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import CharField, Count, F, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Cast, Coalesce, Collate, Concat, NullIf, Round
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.academics.models import SchoolClass
from apps.audit.models import AuditAction, AuditLog
from apps.finance.access import filter_fee_structures, filter_student_finance, finance_scopes, has_global_scope
from apps.finance.forms import DuesFilterForm, FeeStructureFilterForm
from apps.finance.models import FeeAdjustmentLedgerEntry, FeeHead, FeeStructure, InvoiceStatus, PaymentMode, PaymentTransaction, StudentInvoice
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment


FEE_SETUP_VIEW = 'finance.fee_structure.view'
INVOICE_VIEW = 'finance.invoice.view'
RECEIPT_VIEW = 'finance.payment.view'
FEE_SETUP_MANAGE = 'finance.fee_structure.manage'
INVOICE_MANAGE = 'finance.invoice.manage'
INVOICE_SEARCH = ('invoice_number', 'student__admission_number', 'student__first_name', 'student__last_name')
NET_BILLED = F('total_amount') + F('fine_amount') - F('concession_amount')
BALANCE = Round(StudentInvoice.calculate_balance(
    F('total_amount'), F('fine_amount'), F('paid_amount'), F('concession_amount'),
), precision=2)
ADJUSTMENTS = {
    'concession_amount': 'Concessions',
    'fine_amount': 'Charges & fines',
}


def require_finance_scopes(request, permission):
    scopes = finance_scopes(request.user, permission)
    if not scopes:
        raise PermissionDenied
    return scopes


def scoped_invoices(user, scopes):
    return filter_student_finance(
        StudentInvoice.objects.all(), scopes, user=user,
        student_field='student_id', year_field='academic_year_id',
    )


def scoped_receipts(user, scopes):
    return filter_student_finance(
        PaymentTransaction.objects.select_related('invoice__student', 'invoice__academic_year'),
        scopes, user=user, student_field='invoice__student_id', year_field='invoice__academic_year_id',
    )


def with_invoice_class(queryset):
    enrollment = ClassEnrollment.objects.filter(
        student_id=OuterRef('student_id'), academic_year_id=OuterRef('academic_year_id'),
    ).order_by()
    return queryset.annotate(billing_class=NullIf(Subquery(enrollment.values('class_name')[:1]), Value('')))


def class_totals(queryset, today):
    rows = list(with_invoice_class(queryset).order_by().values('billing_class').annotate(
        students=Count('student_id', distinct=True),
        billed=Sum(NET_BILLED, default=0),
        collected=Sum('paid_amount', default=0),
        overdue=Sum('balance', filter=Q(balance__gt=0, due_date__lt=today), default=0),
    ))
    if not rows:
        return rows

    order = dict(SchoolClass.objects.values_list('name', 'order'))
    rows.sort(key=lambda row: (
        row['billing_class'] is None, order.get(row['billing_class'], float('inf')), row['billing_class'] or '',
    ))
    for row in rows:
        row['percentage'] = 100 * row['collected'] / row['billed'] if row['billed'] > 0 else None
    return rows


def render_list(request, template, queryset, search_fields, *, search_label, **context):
    search = request.GET.get('q', '').strip()[:100]
    if search:
        matches = Q()
        for field in search_fields:
            matches |= Q(**{f'{field}__icontains': search})
        queryset = queryset.filter(matches)

    return render(request, f'dashboard/finance/{template}.html', {
        'page': Paginator(queryset, 25).get_page(request.GET.get('page')),
        'search': search,
        'search_label': search_label,
        **context,
    })


@never_cache
@login_required(login_url='login')
@require_safe
def overview(request, reports=False):
    user = request.user
    invoice_scopes = finance_scopes(user, INVOICE_VIEW)
    can_view_setup = bool(finance_scopes(user, FEE_SETUP_VIEW))
    can_view_receipts = bool(finance_scopes(user, RECEIPT_VIEW))
    if not (invoice_scopes or can_view_setup or can_view_receipts) or (reports and not invoice_scopes):
        raise PermissionDenied

    current_year = None
    totals = None
    class_rows = []
    if invoice_scopes:
        queryset = scoped_invoices(user, invoice_scopes).exclude(status=InvoiceStatus.CANCELLED)
        current_year = AcademicYear.objects.filter(is_current=True).first()
        if current_year:
            queryset = queryset.filter(academic_year=current_year)
        queryset = queryset.annotate(balance=BALANCE)
        today = timezone.localdate()
        totals = queryset.aggregate(
            invoice_count=Count('pk'),
            collected=Sum('paid_amount', default=0),
            outstanding=Sum('balance', filter=Q(balance__gt=0), default=0),
            overdue_count=Count('pk', filter=Q(balance__gt=0, due_date__lt=today)),
        )
        class_rows = class_totals(queryset, today)

    return render(request, 'dashboard/finance/overview.html', {
        'can_view_setup': can_view_setup,
        'can_view_invoices': bool(invoice_scopes),
        'can_view_receipts': can_view_receipts,
        'can_generate': has_global_scope(finance_scopes(user, INVOICE_MANAGE)),
        'current_year': current_year,
        'totals': totals,
        'class_rows': class_rows,
        'reports': reports,
    })


@never_cache
@login_required(login_url='login')
@require_safe
def fee_heads(request):
    require_finance_scopes(request, FEE_SETUP_VIEW)
    queryset = FeeHead.objects.order_by('name', 'pk')
    return render_list(
        request, 'fee_heads', queryset, ('name', 'code'), search_label='Name or code',
        can_manage=has_global_scope(finance_scopes(request.user, FEE_SETUP_MANAGE)),
    )


@never_cache
@login_required(login_url='login')
@require_safe
def fee_structures(request, templates=False):
    scopes = require_finance_scopes(request, FEE_SETUP_VIEW)
    queryset = filter_fee_structures(
        FeeStructure.objects.select_related('academic_year', 'fee_head'), scopes,
    ).order_by('-academic_year__start_date', 'class_name', 'fee_head__name', 'pk')
    filter_form = FeeStructureFilterForm(request.GET, queryset=queryset)
    if filter_form.is_valid():
        queryset = queryset.filter(**{name: value for name, value in filter_form.cleaned_data.items() if value})
    else:
        queryset = queryset.none()
    return render_list(
        request, 'fee_structures', queryset, ('academic_year__name', 'class_name', 'fee_head__name'),
        search_label='Academic year, class, or fee head',
        filter_form=filter_form,
        can_manage=has_global_scope(finance_scopes(request.user, FEE_SETUP_MANAGE)),
        can_generate=templates and has_global_scope(finance_scopes(request.user, INVOICE_MANAGE)),
        title='Fee templates' if templates else None,
    )


@never_cache
@login_required(login_url='login')
@require_safe
def invoices(request, adjustment=None):
    scopes = require_finance_scopes(request, INVOICE_VIEW)
    queryset = scoped_invoices(request.user, scopes).select_related(
        'student', 'academic_year',
    ).order_by('-created_at', '-pk')
    status = request.GET.get('filter', '')
    if status in InvoiceStatus.values:
        queryset = queryset.filter(status=status)
    if adjustment:
        queryset = queryset.exclude(status=InvoiceStatus.CANCELLED).filter(**{f'{adjustment}__gt': 0})

    return render_list(
        request, 'invoices', queryset,
        INVOICE_SEARCH,
        search_label='Invoice number, name, or admission number',
        filter_label='Status', filter_choices=InvoiceStatus.choices, selected_filter=status,
        can_generate=has_global_scope(finance_scopes(request.user, INVOICE_MANAGE)),
        title=ADJUSTMENTS.get(adjustment),
        adjustment=adjustment,
    )


@never_cache
@login_required(login_url='login')
@require_safe
def receipts(request, cheques=False, day_book=False):
    scopes = require_finance_scopes(request, RECEIPT_VIEW)
    queryset = scoped_receipts(request.user, scopes).order_by('-created_at', '-pk')
    mode = PaymentMode.CHEQUE if cheques else request.GET.get('filter', '')
    if mode in PaymentMode.values:
        queryset = queryset.filter(payment_mode=mode)
    selected_date = None
    if day_book:
        selected_date = timezone.localdate()
        raw_date = request.GET.get('date', '')
        if len(raw_date) == 10:
            try:
                selected_date = parse_date(raw_date) or selected_date
            except ValueError:
                pass
        # Datetime bounds avoid database-side time zone conversion on local MySQL installs.
        start = timezone.make_aware(datetime.combine(selected_date, time.min))
        end = timezone.make_aware(datetime.combine(selected_date, time.max))
        recorded_on_day = Q(created_at__range=(start, end))
        # The audit entry records when the reversal was posted for this receipt.
        payment_id = Cast(OuterRef('pk'), CharField(max_length=100))
        if connection.vendor == 'mysql':
            # The text cast inherits the connection collation, which can differ from the audit table.
            payment_id = Collate(payment_id, 'utf8mb4_bin')
        reversals = AuditLog.objects.filter(
            module='finance', action=AuditAction.PAYMENT_REVERSAL, entity_type='PaymentTransaction',
            entity_id=payment_id, created_at__range=(start, end),
        ).order_by('-created_at', '-pk')
        refunds = FeeAdjustmentLedgerEntry.objects.filter(created_at__range=(start, end))
        queryset = queryset.annotate(
            recorded_on_day=recorded_on_day,
            reversal_at=Subquery(reversals.values('created_at')[:1]),
            refund_at=Subquery(refunds.filter(payment_id=OuterRef('pk')).values('created_at')[:1]),
        ).filter(recorded_on_day | Q(reversal_at__isnull=False) | Q(refund_at__isnull=False)).order_by(
            Coalesce('refund_at', 'reversal_at', 'created_at').desc(), '-pk',
        ).prefetch_related(
            Prefetch('refund_entries', queryset=refunds.only('payment_id', 'amount'), to_attr='day_refunds'),
        )

    return render_list(
        request, 'receipts', queryset,
        ('receipt_number', 'invoice__invoice_number', 'reference_number', 'invoice__student__admission_number',
         'invoice__student__first_name', 'invoice__student__last_name'),
        search_label='Receipt, invoice, reference, or student',
        filter_label='Payment method', filter_choices=None if cheques else PaymentMode.choices,
        selected_filter='' if cheques else mode,
        date_filter=selected_date,
        title='Cheques' if cheques else 'Day book' if day_book else None,
    )


@never_cache
@login_required(login_url='login')
@require_safe
def dues(request, defaulters=False):
    scopes = require_finance_scopes(request, INVOICE_VIEW)
    invoices = with_invoice_class(scoped_invoices(request.user, scopes))
    class_names = invoices.order_by('billing_class').values_list('billing_class', flat=True).distinct()
    unassigned = not request.GET.get('class') and request.GET.get('unassigned') == '1'
    filter_form = DuesFilterForm(request.GET, class_names=class_names, unassigned=unassigned)
    queryset = invoices.select_related('student', 'academic_year').exclude(
        status=InvoiceStatus.CANCELLED,
    ).annotate(balance=BALANCE).filter(balance__gt=0).order_by('due_date', 'pk')
    today = timezone.localdate()
    status = 'overdue' if defaulters else request.GET.get('filter', '')
    if status == 'overdue':
        queryset = queryset.filter(due_date__lt=today)
    elif status == 'upcoming':
        queryset = queryset.filter(due_date__gte=today)

    selected_class = ''
    if filter_form.is_valid():
        year = filter_form.cleaned_data['year']
        selected_class = filter_form.cleaned_data['class']
        if year:
            queryset = queryset.filter(academic_year=year)
        if selected_class:
            queryset = queryset.filter(billing_class=selected_class)
        elif unassigned:
            queryset = queryset.filter(billing_class__isnull=True)
            selected_class = 'Unassigned class'
    else:
        queryset = queryset.none()

    queryset = queryset.annotate(student_name=Concat('student__first_name', Value(' '), 'student__last_name'))
    return render_list(
        request, 'invoices', queryset, ('student_name', 'student__admission_number', 'invoice_number'),
        title='Defaulters' if defaulters else 'Outstanding Dues',
        search_label='Student name, admission number, or invoice number', filter_label='Due date',
        filter_choices=None if defaulters else (('overdue', 'Overdue'), ('upcoming', 'Due today or later')),
        selected_filter='' if defaulters else status,
        filter_form=filter_form, fixed_filters={'unassigned': '1'} if unassigned else {},
        selected_class=selected_class,
        empty_message='No overdue invoices found.' if defaulters else 'No outstanding dues found.',
    )
