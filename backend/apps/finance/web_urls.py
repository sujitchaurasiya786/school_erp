from django.urls import path

from apps.finance import approval_views, policy_views, report_views, transport_web, web_actions, web_views
from apps.finance.forms import FeeHeadForm, FeeStructureForm, LateFineRuleForm
from apps.finance.models import AdjustmentKind
from apps.finance.policies import LATE_FINE_MANAGE

urlpatterns = [
    path('', web_views.overview, name='finance-overview'),
    path('fee-heads/', web_views.fee_heads, name='finance-fee-heads'),
    path('fee-structures/', web_views.fee_structures, name='finance-fee-structures'),
    path('invoices/', web_views.invoices, name='finance-invoices'),
    path('receipts/', web_views.receipts, name='finance-receipts'),
    path('dues/', web_views.dues, name='finance-dues'),
    path('defaulters/', web_views.dues, {'defaulters': True}, name='finance-defaulters'),
    path('concessions/', approval_views.adjustment_queue, {'kind': AdjustmentKind.CONCESSION}, name='finance-concessions'),
    path('concessions/applied/', web_views.invoices, {'adjustment': 'concession_amount'}, name='finance-applied-concessions'),
    path('refunds/', approval_views.adjustment_queue, {'kind': AdjustmentKind.REFUND}, name='finance-refunds'),
    path('adjustments/<str:kind>/<int:pk>/', approval_views.adjustment_detail, name='finance-adjustment-detail'),
    path('fines/', web_views.invoices, {'adjustment': 'fine_amount'}, name='finance-fines'),
    path('fines/rules/', policy_views.late_fine_rules, name='finance-late-fines'),
    path('fines/rules/new/', web_actions.edit_setup, {
        'form_class': LateFineRuleForm, 'heading': 'Add Late Fine Rule', 'back_url': 'finance-late-fines',
        'permission': LATE_FINE_MANAGE,
    }, name='finance-late-fine-create'),
    path('fines/rules/<int:pk>/edit/', web_actions.edit_setup, {
        'form_class': LateFineRuleForm, 'heading': 'Edit Late Fine Rule', 'back_url': 'finance-late-fines',
        'permission': LATE_FINE_MANAGE,
    }, name='finance-late-fine-edit'),
    path('fines/rules/<int:pk>/post/', policy_views.post_late_fines, name='finance-late-fine-post'),
    path('cheques/', web_views.receipts, {'cheques': True}, name='finance-cheques'),
    path('fee-templates/', web_views.fee_structures, {'templates': True}, name='finance-fee-templates'),
    path('day-book/', web_views.receipts, {'day_book': True}, name='finance-day-book'),
    path('reports/', report_views.finance_report, name='finance-reports'),
    path('reports/export/<str:file_format>/', report_views.finance_report_export, name='finance-report-export'),
    path('billing/', web_actions.billing, name='finance-billing'),
    path('billing/students/', web_actions.billing_students, name='finance-billing-students'),
    path('billing/transport/', transport_web.allocations, name='finance-transport-billing'),
    path('invoices/<int:pk>/', web_actions.invoice_detail, name='finance-invoice-detail'),
    path(
        'invoices/<int:pk>/concession/', approval_views.submit_adjustment, {'kind': AdjustmentKind.CONCESSION},
        name='finance-invoice-concession',
    ),
    path(
        'invoices/<int:pk>/fine/', web_actions.invoice_adjustment, {'kind': 'fine'},
        name='finance-invoice-fine',
    ),
    path('receipts/<int:pk>/', web_actions.receipt_detail, name='finance-receipt-detail'),
    path('receipts/<int:pk>/refund/', approval_views.submit_adjustment, {'kind': AdjustmentKind.REFUND}, name='finance-receipt-refund'),
    path('fee-heads/new/', web_actions.edit_setup, {
        'form_class': FeeHeadForm, 'heading': 'Add Fee Head', 'back_url': 'finance-fee-heads',
    }, name='finance-fee-head-create'),
    path('fee-heads/<int:pk>/edit/', web_actions.edit_setup, {
        'form_class': FeeHeadForm, 'heading': 'Edit Fee Head', 'back_url': 'finance-fee-heads',
    }, name='finance-fee-head-edit'),
    path('fee-structures/new/', web_actions.edit_setup, {
        'form_class': FeeStructureForm, 'heading': 'Add Fee Structure', 'back_url': 'finance-fee-structures',
    }, name='finance-fee-structure-create'),
    path('fee-structures/<int:pk>/edit/', web_actions.edit_setup, {
        'form_class': FeeStructureForm, 'heading': 'Edit Fee Structure', 'back_url': 'finance-fee-structures',
    }, name='finance-fee-structure-edit'),
]
