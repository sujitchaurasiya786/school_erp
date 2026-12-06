from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.rbac.models import ADMIN_ROLE_CODE, Permission, Role, ScopeType, UserRoleAssignment
from apps.rbac.services import RBACService


class RBACSecurityTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        User = get_user_model()
        self.manager = User.objects.create_user(username="manager", email="manager@school.test")
        self.target = User.objects.create_user(username="target", email="target@school.test")
        self.membership = self.permission("users.membership.manage")
        self.role_change = self.permission("rbac.role.change")
        self.user_add = self.permission("identity.users.add", module="identity", action="add")
        self.user_view = self.permission("identity.users.view", module="identity", action="view")
        self.finance = self.permission("finance.invoice.view", module="finance", action="view")
        self.manager_role = Role.objects.create(code="manager", name="Manager")
        self.manager_role.permissions.add(self.membership, self.role_change, self.user_add, self.user_view)
        self.assignment = UserRoleAssignment.objects.create(user=self.manager, role=self.manager_role)
        self.finance_role = Role.objects.create(code="finance", name="Finance")
        self.finance_role.permissions.add(self.finance)
        self.api.force_authenticate(self.manager)

    def permission(self, code, module="rbac", action="change"):
        return Permission.objects.create(codename=code, module=module, action=action, name=code)

    def test_omitted_scope_and_other_sections_exclude_scoped_grants(self):
        UserRoleAssignment.objects.create(
            user=self.manager, role=self.finance_role, scope_type=ScopeType.SECTION, scope_id="A",
        )
        self.assertFalse(RBACService.has_permission(self.manager, self.finance.codename))
        self.assertFalse(RBACService.has_permission(self.manager, self.finance.codename, ScopeType.SECTION, "B"))
        self.assertTrue(RBACService.has_permission(self.manager, self.finance.codename, ScopeType.SECTION, "A"))
        url = reverse("user-role-assignment-list")
        payload = {"user": self.target.pk, "role": self.finance_role.pk}
        self.assertEqual(self.api.post(url, payload, format="json").status_code, 403)
        self.assertEqual(self.api.post(url, {**payload, "scope_type": "SECTION", "scope_id": "B"}, format="json").status_code, 403)
        self.assertEqual(self.api.post(url, {**payload, "scope_type": "SECTION", "scope_id": "A"}, format="json").status_code, 201)

    def test_assignment_and_role_updates_preserve_final_manager(self):
        assignment_url = reverse("user-role-assignment-detail", args=[self.assignment.pk])
        role_url = reverse("role-detail", args=[self.manager_role.pk])
        self.assertEqual(self.api.patch(assignment_url, {"scope_type": "SECTION", "scope_id": "A"}).status_code, 403)
        self.assertEqual(self.api.patch(role_url, {"is_active": False}).status_code, 403)
        self.assignment.refresh_from_db()
        self.manager_role.refresh_from_db()
        self.assertEqual(self.assignment.scope_type, ScopeType.GLOBAL)
        self.assertTrue(self.manager_role.is_active)

    def test_user_creation_cannot_bypass_delegation(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse("identity-users-list"), {
            "create_user": "1", "username": "new-user", "email": "new-user@school.test",
            "role_id": self.finance_role.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username="new-user").exists())

    def test_legacy_admin_role_assignment_does_not_authorize_normal_user(self):
        role = Role.objects.create(code=ADMIN_ROLE_CODE, name="System Administrator", is_system_role=True)
        role.permissions.add(self.finance)
        UserRoleAssignment.objects.create(user=self.target, role=role)
        self.assertFalse(RBACService.has_permission(self.target, self.finance.codename))

    def test_audit_history_requires_permission(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("rbac-role-history")).status_code, 403)
        self.manager_role.permissions.add(self.permission("audit.logs.view", module="audit", action="view"))
        self.assertContains(self.client.get(reverse("rbac-role-history")), "RBAC Audit History")

    def test_bootstrap_password_is_not_printed(self):
        password = "Long-Unique-Admin-Password-987!"
        output = StringIO()
        with patch("sys.stdin", StringIO(password + "\n")):
            call_command(
                "bootstrap_system_admin", username="sysadmin", email="sysadmin@school.test",
                password_stdin=True, stdout=output,
            )
        admin = get_user_model().objects.get(username="sysadmin")
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.check_password(password))
        self.assertNotIn(password, output.getvalue())
