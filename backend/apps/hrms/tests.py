from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment


class PayrollPermissionTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.payroll_url = reverse('payroll-run-list')
        self.payslips_url = reverse('payslip-list')

    def assign_role(self, user, codename, *, role_code=None):
        permission, _ = Permission.objects.get_or_create(
            codename=codename, defaults={'module': 'hrms', 'action': 'view', 'name': codename},
        )
        role = Role.objects.create(code=role_code or codename.replace('.', '-'), name=role_code or codename)
        role.permissions.add(permission)
        return UserRoleAssignment.objects.create(user=user, role=role, scope_type=ScopeType.GLOBAL)

    def test_staff_directory_permission_does_not_grant_payroll_access(self):
        staff = User.objects.create_user(username='staff', email='staff@example.com')
        self.assign_role(staff, 'hrms.staff.view')
        self.api.force_authenticate(staff)

        self.assertEqual(self.api.get(reverse('staff-list')).status_code, 200)
        self.assertEqual(self.api.get(self.payroll_url).status_code, 403)
        self.assertEqual(self.api.get(self.payslips_url).status_code, 403)

    def test_payroll_requires_an_explicit_active_assignment_even_for_admins(self):
        admin = User.objects.create_superuser(username='admin', email='admin@example.com')
        self.api.force_authenticate(admin)
        self.assign_role(admin, 'hrms.payroll.view', role_code='system_admin')
        self.assertEqual(self.api.get(self.payslips_url).status_code, 403)

        assignment = self.assign_role(admin, 'hrms.payroll.view')
        self.assertEqual(self.api.get(self.payroll_url).status_code, 200)
        self.assertEqual(self.api.get(self.payslips_url).status_code, 200)
        self.assertEqual(self.api.post(self.payroll_url).status_code, 403)

        assignment.is_active = False
        assignment.save(update_fields=['is_active'])
        self.assertEqual(self.api.get(self.payroll_url).status_code, 403)
