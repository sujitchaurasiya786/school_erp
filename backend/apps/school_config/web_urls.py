from django.urls import path

from apps.school_config import document_views


urlpatterns = [
    path('', document_views.document_templates, name='document-templates'),
    path('header/', document_views.document_header, name='document-template-header'),
    path('<slug:key>/', document_views.document_template_edit, name='document-template-edit'),
    path('<slug:key>/preview/', document_views.document_template_preview, name='document-template-preview'),
]
