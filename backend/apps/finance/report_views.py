from datetime import date

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.core.validators import MaxValueValidator, MinValueValidator
from django.http import Http404, HttpResponseBadRequest, QueryDict
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.finance.access import finance_scopes
from apps.finance.report_exports import csv_download, xlsx_download
from apps.finance.reports import (
    balance_totals, cash_activity, filter_invoice_cohort, invoice_balances, invoice_rows,
    payment_reconciliation, report_invoices, restrict_invoices,
)
from apps.finance.web_views import INVOICE_VIEW, RECEIPT_VIEW, require_finance_scopes
from apps.school_config.models import AcademicYear


REPORT_EXPORT = 'finance.report.export'
SUPPORTED_DATES = (MinValueValidator(date(1001, 1, 1)), MaxValueValidator(date(9998, 12, 31)))
INVOICE_COLUMNS = (
    'Invoice number', 'Admission number', 'Student', 'Academic year', 'Class', 'Section', 'Due date',
    'Original fee (INR)', 'Concessions (INR)', 'Fines (INR)', 'Net billed (INR)', 'Net paid (INR)',
    'Balance (INR)', 'Status',
)
ACTIVITY_COLUMNS = (
    'Posting date', 'Entry', 'Academic year', 'Invoice number', 'Admission number', 'Student',
    'Receipt number', 'Original payment method', 'Signed cash amount (INR)', 'Adjustment request', 'Payment reference',
)


class FinanceReportFilter(forms.Form):
    year = forms.ModelChoiceField(
        label='Academic year', queryset=AcademicYear.objects.none(), required=False, empty_label='All years',
    )
    section = forms.ChoiceField(label='Section', required=False)
    from_date = forms.DateField(
        label='From date', required=False, widget=forms.DateInput(attrs={'type': 'date'}), validators=SUPPORTED_DATES,
    )
    to_date = forms.DateField(
        label='To date', required=False, widget=forms.DateInput(attrs={'type': 'date'}), validators=SUPPORTED_DATES,
    )
    status = forms.ChoiceField(label='Invoice status', required=False, choices=(
        ('', 'All invoices'), ('outstanding', 'Outstanding only'), ('overdue', 'Overdue only'),
    ))

    def __init__(self, data, invoices):
        super().__init__(data)
        self.fields['year'].queryset = AcademicYear.objects.filter(
            pk__in=invoices.order_by().values('academic_year_id'),
        ).order_by('-start_date', 'pk')
        for name, label, empty_label in (('class', 'Class', 'All classes'), ('section', 'Section', 'All sections')):
            field = f'billing_{name}'
            options = invoices.order_by(field).values_list(field, flat=True).distinct()
            self.fields[name] = forms.ChoiceField(
                label=label, required=False,
                choices=[('', empty_label), *((value, value) for value in options if value)],
            )
        self.order_fields(['year', 'class', 'section', 'from_date', 'to_date', 'status'])
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'

    def clean(self):
        cleaned = super().clean()
        from_date, to_date = cleaned.get('from_date'), cleaned.get('to_date')
        if from_date and to_date and from_date > to_date:
            self.add_error('to_date', 'Choose an end date on or after the start date.')
        return cleaned


@never_cache
@login_required(login_url='login')
@require_safe
def finance_report(request):
    user = request.user
    source = report_invoices(user, require_finance_scopes(request, INVOICE_VIEW))
    filters = FinanceReportFilter(request.GET, source)
    context = {'filters': filters, 'today': timezone.localdate()}
    if filters.is_valid():
        selection = filters.cleaned_data
        download_query = QueryDict(mutable=True)
        download_query.update({name: request.GET[name] for name in filters.fields if request.GET.get(name)})
        cohort = filter_invoice_cohort(source, selection)
        balances = invoice_rows(invoice_balances(cohort, selection), selection['status'])
        payment_scopes = finance_scopes(user, RECEIPT_VIEW)
        context.update(
            totals=balance_totals(balances),
            page=Paginator(balances, 25).get_page(request.GET.get('page')),
            can_export=bool(finance_scopes(user, REPORT_EXPORT)),
            download_query='&' + download_query.urlencode() if download_query else '',
        )
        if payment_scopes:
            payment_cohort = restrict_invoices(cohort, user, payment_scopes)
            context.update(
                activity=cash_activity(payment_cohort, selection).totals(),
                reconciliation=payment_reconciliation(invoice_rows(
                    invoice_balances(payment_cohort, selection), selection['status'],
                )),
                has_posting_dates=bool(selection['from_date'] or selection['to_date']),
            )
    return render(request, 'dashboard/finance/reports.html', context)


def _invoice_records(invoices):
    for invoice in invoices.iterator(chunk_size=500):
        yield (
            invoice.invoice_number, invoice.student.admission_number, invoice.student.full_name,
            invoice.academic_year.name, invoice.billing_class, invoice.billing_section, invoice.due_date,
            invoice.total_amount, invoice.concession_amount, invoice.fine_amount, invoice.net_billed,
            invoice.paid_amount, invoice.balance, invoice.get_status_display(),
        )


def _cash_records(activity):
    for timestamp, entry, invoice, payment, amount, adjustment_id, reference in activity.export_rows():
        yield (
            timezone.localdate(timestamp) if timestamp else None, entry, invoice.academic_year.name,
            invoice.invoice_number, invoice.student.admission_number, invoice.student.full_name,
            payment.receipt_number if payment else '', payment.get_payment_mode_display() if payment else '', amount,
            adjustment_id, reference,
        )


@never_cache
@login_required(login_url='login')
@require_safe
def finance_report_export(request, file_format):
    user = request.user
    source = report_invoices(user, require_finance_scopes(request, INVOICE_VIEW))
    export_scopes = require_finance_scopes(request, REPORT_EXPORT)
    dataset = request.GET.get('dataset', 'invoices')
    if dataset not in ('invoices', 'activity') or file_format not in ('csv', 'xlsx'):
        raise Http404
    receipt_scopes = finance_scopes(user, RECEIPT_VIEW)
    if dataset == 'activity' and not receipt_scopes:
        raise PermissionDenied
    filters = FinanceReportFilter(request.GET, source)
    if not filters.is_valid():
        return HttpResponseBadRequest('Choose valid report filters before downloading.')
    selection = filters.cleaned_data
    cohort = filter_invoice_cohort(restrict_invoices(source, user, export_scopes), selection)

    if dataset == 'invoices':
        headers, label = INVOICE_COLUMNS, 'Invoice balances'
        rows = _invoice_records(invoice_rows(invoice_balances(cohort, selection), selection['status']))
    else:
        headers, label = ACTIVITY_COLUMNS, 'Cash activity'
        rows = _cash_records(cash_activity(restrict_invoices(cohort, user, receipt_scopes), selection))

    filename = f'fee-{dataset}-{timezone.localdate().isoformat()}'
    if request.method == 'HEAD':
        rows = iter(())
    elif request.method == 'GET':
        AuditService.log(AuditAction.EXPORT, 'finance', 'FinanceReport', dataset, actor=user,
                         reason=f'Downloaded {label.lower()} as {file_format.upper()}')
    if file_format == 'csv':
        return csv_download(headers, rows, filename)
    return xlsx_download(headers, rows, filename, sheet_name=label)
