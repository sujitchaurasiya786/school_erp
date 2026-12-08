from django.urls import path

from apps.finance import web_actions, web_views
from apps.finance.forms import FeeHeadForm, FeeStructureForm

urlpatterns = [
    path('', web_views.overview, name='finance-overview'),
    path('fee-heads/', web_views.fee_heads, name='finance-fee-heads'),
    path('fee-structures/', web_views.fee_structures, name='finance-fee-structures'),
    path('invoices/', web_views.invoices, name='finance-invoices'),
    path('receipts/', web_views.receipts, name='finance-receipts'),
    path('dues/', web_views.dues, name='finance-dues'),
    path('defaulters/', web_views.dues, {'defaulters': True}, name='finance-defaulters'),
    path('concessions/', web_views.invoices, {'adjustment': 'concession_amount'}, name='finance-concessions'),
    path('fines/', web_views.invoices, {'adjustment': 'fine_amount'}, name='finance-fines'),
    path('cheques/', web_views.receipts, {'cheques': True}, name='finance-cheques'),
    path('fee-templates/', web_views.fee_structures, {'templates': True}, name='finance-fee-templates'),
    path('day-book/', web_views.receipts, {'day_book': True}, name='finance-day-book'),
    path('reports/', web_views.overview, {'reports': True}, name='finance-reports'),
    path('billing/', web_actions.billing, name='finance-billing'),
    path('billing/students/', web_actions.billing_students, name='finance-billing-students'),
    path('invoices/<int:pk>/', web_actions.invoice_detail, name='finance-invoice-detail'),
    path(
        'invoices/<int:pk>/concession/', web_actions.invoice_adjustment, {'kind': 'concession'},
        name='finance-invoice-concession',
    ),
    path(
        'invoices/<int:pk>/fine/', web_actions.invoice_adjustment, {'kind': 'fine'},
        name='finance-invoice-fine',
    ),
    path('receipts/<int:pk>/', web_actions.receipt_detail, name='finance-receipt-detail'),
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
