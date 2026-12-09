from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.audit.models import AuditAction
from apps.finance.services import audit_configuration
from apps.rbac.services import RBACService
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Student, StudentStatus
from apps.transport.models import RouteStop, StudentTransportAllocation
from apps.transport.serializers import StudentTransportAllocationSerializer


TRANSPORT_MANAGE = 'transport.routes.manage'


def can_manage_transport(user):
    return user.is_active and not user.must_change_password and (
        user.is_superuser or RBACService.has_global_role_permission(user, TRANSPORT_MANAGE)
    )


class TransportAllocationForm(forms.Form):
    admission_number = forms.CharField(
        max_length=30, label='Student admission number', widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    academic_year = forms.ModelChoiceField(
        queryset=AcademicYear.objects.order_by('-start_date'), widget=forms.Select(attrs={'class': 'form-select'}),
    )
    route_stop = forms.ModelChoiceField(
        label='Route stop', queryset=RouteStop.objects.none(), widget=forms.Select(attrs={'class': 'form-select'}),
    )
    is_active = forms.BooleanField(required=False, label='Include in billing', initial=True)

    def __init__(self, *args, allocation=None, **kwargs):
        super().__init__(*args, **kwargs)
        available_stops = Q(is_active=True, route__is_active=True, monthly_fare__gt=0)
        if allocation is not None:
            available_stops |= Q(pk=allocation.route_stop_id)
            self.fields['admission_number'].disabled = True
            self.initial.update({
                'admission_number': allocation.student.admission_number, 'route_stop': allocation.route_stop_id,
                'academic_year': allocation.academic_year_id or self.initial.get('academic_year'),
                'is_active': allocation.is_active,
            })
        self.fields['route_stop'].queryset = RouteStop.objects.filter(available_stops).select_related('route').order_by(
            'route__name', 'stop_order', 'stop_name', 'pk',
        )
        self.fields['route_stop'].label_from_instance = (
            lambda stop: f'{stop.route.name} · {stop.stop_name} · ₹{stop.monthly_fare:,.2f}/month'
        )

    def clean(self):
        data = super().clean()
        stop = data.get('route_stop')
        if data.get('is_active') and stop and not (stop.is_active and stop.route.is_active and stop.monthly_fare > 0):
            self.add_error('route_stop', 'Choose an active stop with a positive monthly fare.')
        return data


def _save_allocation(form, user):
    data = form.cleaned_data
    with transaction.atomic():
        student = Student.objects.select_for_update().filter(
            admission_number__iexact=data['admission_number'],
        ).first()
        if student is None or (data['is_active'] and (not student.is_active or student.status != StudentStatus.ACTIVE)):
            form.add_error('admission_number', 'Enter the admission number of an active student.')
            return False

        instance = StudentTransportAllocation.objects.select_for_update().filter(student=student).first()
        serializer = StudentTransportAllocationSerializer(instance, data={
            'student': student.pk, 'academic_year': data['academic_year'].pk,
            'route_stop': data['route_stop'].pk, 'is_active': data['is_active'],
        })
        if not serializer.is_valid():
            for name, errors in serializer.errors.items():
                for error in errors:
                    form.add_error(name if name in form.fields else None, error)
            return False
        previous = {
            name: str(StudentTransportAllocation._meta.get_field(name).value_from_object(instance)) if instance else None
            for name in ('student', 'route_stop', 'academic_year', 'is_active')
        }
        saved = serializer.save()
        audit_configuration(saved, previous, user, AuditAction.UPDATE if instance else AuditAction.CREATE)
    return True


@never_cache
@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def allocations(request):
    if not can_manage_transport(request.user):
        raise PermissionDenied
    queryset = StudentTransportAllocation.objects.select_related('student', 'academic_year', 'route_stop__route')
    editing = None
    edit_id = request.GET.get('edit', '')
    if edit_id:
        if not (edit_id.isascii() and edit_id.isdecimal() and len(edit_id) <= 19 and int(edit_id) <= 2**63 - 1):
            raise Http404
        editing = get_object_or_404(queryset, pk=edit_id)

    form = TransportAllocationForm(
        request.POST if request.method == 'POST' else None, allocation=editing,
        initial={'academic_year': AcademicYear.objects.filter(is_current=True).first()},
    )
    if request.method == 'POST' and form.is_valid() and _save_allocation(form, request.user):
        messages.success(request, 'Transport allocation saved.')
        return redirect('finance-transport-billing')

    search = request.GET.get('q', '').strip()[:100]
    if search:
        queryset = queryset.filter(
            Q(student__admission_number__icontains=search) | Q(student__first_name__icontains=search)
            | Q(student__last_name__icontains=search) | Q(route_stop__stop_name__icontains=search)
            | Q(route_stop__route__name__icontains=search),
        )
    enrollment = ClassEnrollment.objects.filter(
        student_id=OuterRef('student_id'), academic_year_id=OuterRef('academic_year_id'), is_active=True,
    )
    page = Paginator(queryset.annotate(verified=Exists(enrollment)).order_by('student__admission_number'), 25).get_page(
        request.GET.get('page'),
    )
    return render(request, 'dashboard/finance/transport_billing.html', {
        'form': form, 'editing': editing, 'page': page, 'search': search,
        'can_bill': request.user.is_superuser or RBACService.has_global_role_permission(request.user, 'finance.invoice.manage'),
    })
