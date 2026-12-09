from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from apps.audit.models import AuditAction
from apps.audit.services import AuditService
from apps.rbac.services import RBACService
from apps.school_config.document_forms import DocumentTemplateForm, SchoolDocumentHeaderForm
from apps.school_config.models import DocumentTemplate, SchoolProfile
from apps.school_config.print_documents import DOCUMENT_TYPES, document_context


VIEW_DOCUMENTS = 'school_config.document_template.view'
CHANGE_DOCUMENTS = 'school_config.document_template.change'


def _can_change(user):
    return user.is_active and (user.is_superuser or RBACService.has_global_role_permission(user, CHANGE_DOCUMENTS))


def _check_access(user, *, change=False):
    can_edit = _can_change(user)
    if not can_edit and (change or not RBACService.has_global_role_permission(user, VIEW_DOCUMENTS)):
        raise PermissionDenied
    return can_edit


def _get_definition(key):
    try:
        return DOCUMENT_TYPES[key]
    except KeyError:
        raise Http404('Document template not found.') from None


def _template_settings(key, definition):
    settings = DocumentTemplate.objects.filter(key=key).first()
    return settings or DocumentTemplate(
        key=key, title=definition.title, intro=definition.intro, footer=definition.footer,
        signatory=definition.signatory,
    )


def _audit_changes(instance, before, after, user, *, created=False):
    changes = {
        field: {'old': before.get(field), 'new': value}
        for field, value in after.items() if created or before.get(field) != value
    }
    if changes:
        AuditService.log(
            action=AuditAction.CREATE if created else AuditAction.UPDATE,
            module='school_config', entity_type=type(instance).__name__, entity_id=instance.pk,
            actor=user, changes=changes,
        )


@never_cache
@login_required
@require_safe
def document_templates(request):
    can_edit = _check_access(request.user)
    customized = set(DocumentTemplate.objects.values_list('key', flat=True))
    templates = [
        {
            'key': key, 'label': definition.label, 'description': definition.description,
            'category': definition.category, 'live': definition.live, 'customized': key in customized,
        }
        for key, definition in DOCUMENT_TYPES.items()
    ]
    return render(request, 'dashboard/documents/catalog.html', {
        'templates': templates, 'can_edit': can_edit, 'profile': SchoolProfile.objects.first(),
    })


def _header_values(profile):
    values = {name: getattr(profile, name) for name in SchoolDocumentHeaderForm.Meta.fields}
    values['logo'] = str(profile.logo)
    return values


@never_cache
@login_required
@require_http_methods(['GET', 'POST', 'HEAD'])
def document_header(request):
    can_edit = _check_access(request.user, change=request.method == 'POST')
    if request.method == 'POST':
        with transaction.atomic():
            existing = SchoolProfile.objects.select_for_update().first()
            profile = existing or SchoolProfile()
            before = _header_values(profile)
            form = SchoolDocumentHeaderForm(request.POST, request.FILES, instance=profile)
            if form.is_valid():
                edits = form.save(commit=False)
                if existing:
                    saved = edits
                else:
                    # A concurrent configuration action may have initialized the school profile.
                    saved = SchoolProfile.acquire_lock()
                    before = _header_values(saved)
                    for name in SchoolDocumentHeaderForm.Meta.fields:
                        setattr(saved, name, getattr(edits, name))
                saved.save(update_fields=[*SchoolDocumentHeaderForm.Meta.fields, 'updated_at'])
                _audit_changes(saved, before, _header_values(saved), request.user)
                messages.success(request, 'School document header saved.')
                return redirect('document-template-header')
            profile = existing
    else:
        profile = SchoolProfile.objects.first()
        form = SchoolDocumentHeaderForm(instance=profile)
    if not can_edit:
        for field in form.fields.values():
            field.disabled = True
    return render(request, 'dashboard/documents/header.html', {
        'form': form, 'profile': profile, 'can_edit': can_edit,
    })


def _save_template(configured, user):
    field_names = (*DocumentTemplateForm.Meta.fields, 'field_labels')
    after = {name: getattr(configured, name) for name in field_names}
    with transaction.atomic():
        setting, created = DocumentTemplate.objects.select_for_update().get_or_create(key=configured.key, defaults=after)
        before = {name: getattr(setting, name) for name in field_names}
        if not created and before != after:
            for name, value in after.items():
                setattr(setting, name, value)
            setting.save(update_fields=field_names)
        _audit_changes(setting, before, after, user, created=created)


@never_cache
@login_required
@require_http_methods(['GET', 'POST', 'HEAD'])
def document_template_edit(request, key):
    is_post = request.method == 'POST'
    can_edit = _check_access(request.user, change=is_post)
    definition = _get_definition(key)
    settings = _template_settings(key, definition)
    profile = SchoolProfile.objects.first()
    context = {**document_context(key, settings=settings, profile=profile),
               'definition': definition, 'key': key, 'can_edit': can_edit}
    form = DocumentTemplateForm(request.POST if is_post else None, instance=settings, definition=definition)
    if is_post and form.is_valid():
        configured = form.configured_template()
        if request.POST.get('action') == 'preview':
            return render(request, 'dashboard/documents/preview.html', {
                **context, **document_context(key, settings=configured, profile=profile), 'unsaved_preview': True,
            })
        _save_template(configured, request.user)
        messages.success(request, 'Document template saved.')
        return redirect('document-template-edit', key=key)

    if not can_edit:
        for field in form.fields.values():
            field.disabled = True
    return render(request, 'dashboard/documents/edit.html', {**context, 'form': form})


@never_cache
@login_required
@require_safe
def document_template_preview(request, key):
    can_edit = _check_access(request.user)
    definition = _get_definition(key)
    return render(request, 'dashboard/documents/preview.html', {
        **document_context(key), 'definition': definition, 'key': key, 'can_edit': can_edit,
    })
