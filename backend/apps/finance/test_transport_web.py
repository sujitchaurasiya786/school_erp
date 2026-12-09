from datetime import date, time
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student
from apps.transport.models import Route, RouteStop, StudentTransportAllocation


class TransportBillingDashboardTests(TestCase):
    def test_school_wide_manager_can_verify_legacy_allocation(self):
        manager = User.objects.create_user(username='transport-manager', email='transport-manager@example.test')
        permission = Permission.objects.create(
            codename='transport.routes.manage', module='transport', name='Manage Transport', action='change',
        )
        role = Role.objects.create(code='transport-manager', name='Transport Manager')
        role.permissions.add(permission)
        assignment = UserRoleAssignment.objects.create(user=manager, role=role, scope_type=ScopeType.CLASS)
        year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True,
        )
        wrong_year = AcademicYear.objects.create(
            name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
        )
        student = Student.objects.create(
            admission_number='TRANSPORT-01', first_name='Test', last_name='Student', date_of_birth=date(2014, 1, 1),
            gender='F', primary_guardian=Guardian.objects.create(first_name='Guardian'), admission_date=year.start_date,
        )
        ClassEnrollment.objects.create(student=student, academic_year=year, class_name='Class 7', section_name='A')
        stop = RouteStop.objects.create(
            route=Route.objects.create(name='West route'), stop_name='Park', pickup_time=time(7), drop_time=time(15),
            monthly_fare=Decimal('625.00'),
        )
        allocation = StudentTransportAllocation.objects.create(student=student, route_stop=stop)
        url = reverse('finance-transport-billing')
        self.client.force_login(manager)
        self.assertEqual(self.client.get(url).status_code, 403)

        assignment.scope_type = ScopeType.GLOBAL
        assignment.save(update_fields=['scope_type'])
        self.assertContains(self.client.get(url), 'Verify year')
        edit_url = f'{url}?edit={allocation.pk}'
        details = {'academic_year': year.pk, 'route_stop': stop.pk, 'is_active': 'on'}
        invalid = self.client.post(edit_url, {**details, 'academic_year': wrong_year.pk})
        self.assertContains(invalid, 'Select an enrollment year for this student.')
        self.assertRedirects(self.client.post(edit_url, details), url)
        allocation.refresh_from_db()
        self.assertEqual(allocation.academic_year_id, year.pk)
        self.assertTrue(allocation.is_active)
        self.assertContains(self.client.get(url), 'Linked')
        audit = AuditLog.objects.get(module='finance', entity_type='StudentTransportAllocation', entity_id=str(allocation.pk))
        self.assertEqual(audit.actor, manager)
