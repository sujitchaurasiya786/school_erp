from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.helpdesk.models import Ticket, TicketCategory
from apps.identity.models import User, UserType
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment


class ConfidentialTicketTests(TestCase):
    def test_confidential_tickets_require_a_school_wide_permission_or_ownership(self):
        author = User.objects.create_user(username='author', email='author@example.com')
        principal = User.objects.create_user(
            username='principal', email='principal@example.com', user_type=UserType.PRINCIPAL,
        )
        admin = User.objects.create_superuser(username='admin', email='admin@example.com')
        ticket_role = Role.objects.create(code='ticket-view', name='View tickets')
        ticket_role.permissions.add(Permission.objects.create(
            codename='helpdesk.ticket.view', module='helpdesk', action='view', name='View tickets',
        ))
        for user in (author, principal):
            UserRoleAssignment.objects.create(user=user, role=ticket_role)

        ticket = Ticket.objects.create(
            creator=author, category=TicketCategory.objects.create(name='Grievances', is_confidential=True),
            ticket_number='TKT-001', title='Test ticket', description='Private test record',
        )
        api = APIClient()
        detail_url = reverse('ticket-detail', args=[ticket.pk])
        for user, expected in [(author, 200), (principal, 404), (admin, 404)]:
            api.force_authenticate(user)
            self.assertEqual(api.get(detail_url).status_code, expected)

        role = Role.objects.create(code='grievance-view', name='View grievances')
        role.permissions.add(Permission.objects.create(
            codename='helpdesk.grievance.view', module='helpdesk', action='view', name='View grievances',
        ))
        grant = UserRoleAssignment.objects.create(user=principal, role=role, scope_type=ScopeType.CLASS)
        api.force_authenticate(principal)
        self.assertEqual(api.get(detail_url).status_code, 404)
        grant.scope_type = ScopeType.GLOBAL
        grant.save(update_fields=['scope_type'])
        self.assertEqual(api.get(detail_url).status_code, 200)
