from concurrent.futures import ThreadPoolExecutor
from datetime import date, time, timedelta
from decimal import Decimal
from threading import Barrier

from django.core.exceptions import PermissionDenied
from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import SchoolClass
from apps.audit.models import AuditLog
from apps.finance.billing import billing_amounts, billing_candidates, billing_snapshot, generate_invoices
from apps.finance.models import (
    FeeFrequency, FeeHead, FeeStructure, InvoiceStatus, LateFinePosting, LateFineRule, StudentInvoice,
)
from apps.finance.policies import LATE_FINE_MANAGE, apply_late_fines, late_fine_candidates
from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student
from apps.transport.models import Route, RouteStop, StudentTransportAllocation
from common.exceptions import SchoolERPException


class FeePolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user(username='policy-manager', email='policy-manager@example.test')
        cls.admin = User.objects.create_superuser(username='policy-admin', email='policy-admin@example.test')
        cls.school_class = SchoolClass.objects.create(name='Class 7', code='CL-7')
        cls.year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True,
        )
        cls.other_year = AcademicYear.objects.create(
            name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
        )
        guardian = Guardian.objects.create(first_name='Guardian')
        cls.ward = cls.create_student('POLICY-01', guardian)
        cls.peer = cls.create_student('POLICY-02', guardian)
        cls.structure = FeeStructure.objects.create(
            academic_year=cls.year, fee_head=FeeHead.objects.create(name='Transport', code='TRP'),
            class_name=cls.school_class.name, amount=Decimal('0.00'), frequency=FeeFrequency.MONTHLY,
            uses_transport_fare=True,
        )
        cls.route = Route.objects.create(name='North route')
        cls.stop = RouteStop.objects.create(
            route=cls.route, stop_name='Market', pickup_time=time(7), drop_time=time(15),
            monthly_fare=Decimal('500.00'),
        )

    @classmethod
    def create_student(cls, number, guardian):
        student = Student.objects.create(
            admission_number=number, first_name='Test', last_name=number, date_of_birth=date(2014, 1, 1),
            admission_date=cls.year.start_date, gender='F', primary_guardian=guardian,
        )
        ClassEnrollment.objects.create(
            student=student, academic_year=cls.year, class_name=cls.school_class.name, section_name='A',
        )
        return student

    def grant(self, codename, module, *, scope=ScopeType.GLOBAL):
        role = Role.objects.create(code=codename.replace('.', '-'), name=codename)
        role.permissions.add(Permission.objects.create(
            codename=codename, name=codename, module=module, action='change',
        ))
        return UserRoleAssignment.objects.create(user=self.manager, role=role, scope_type=scope)

    def invoice(self, suffix, due_date, **fields):
        return StudentInvoice.objects.create(
            invoice_number=f'POLICY-{suffix}', title='Tuition', student=self.ward,
            academic_year=fields.pop('academic_year', self.year), due_date=due_date,
            total_amount=Decimal('200.00'), **fields,
        )

    def test_late_fine_posting_uses_grace_scope_and_outstanding_balance(self):
        rule = LateFineRule.objects.create(academic_year=self.year, amount=Decimal('25.00'), grace_days=5)
        today = date(2026, 6, 15)
        older = today - timedelta(days=6)
        overdue = self.invoice('OVERDUE', older, paid_amount=Decimal('50.00'), status=InvoiceStatus.PARTIALLY_PAID)
        self.invoice('GRACE', today - timedelta(days=5))
        self.invoice('MANUAL', older, fine_amount=Decimal('5.00'))
        self.invoice('CANCELLED', older, status=InvoiceStatus.CANCELLED)
        self.invoice('PAID', older, paid_amount=Decimal('200.00'), status=InvoiceStatus.PAID)
        self.invoice('OLD-YEAR', older, academic_year=self.other_year)
        self.invoice('INACTIVE', older, is_active=False)
        self.assertEqual(list(late_fine_candidates(rule, as_of=today)), [overdue])

        assignment = self.grant(LATE_FINE_MANAGE, 'finance', scope=ScopeType.CLASS)
        with self.assertRaises(PermissionDenied):
            apply_late_fines(rule, self.manager, as_of=today)
        assignment.scope_type = ScopeType.GLOBAL
        assignment.save(update_fields=['scope_type'])
        self.assertEqual(apply_late_fines(rule, self.manager, as_of=today), 1)
        overdue.refresh_from_db()
        self.assertEqual(overdue.fine_amount, Decimal('25.00'))
        self.assertEqual(overdue.balance_due, Decimal('175.00'))
        self.assertEqual(overdue.status, InvoiceStatus.PARTIALLY_PAID)
        posting = overdue.late_fine_posting
        self.assertEqual(posting.posted_on, today)
        self.assertEqual(posting.grace_days, 5)
        audit = AuditLog.objects.get(module='finance', entity_type='LateFinePosting', entity_id=str(posting.pk))
        self.assertEqual(audit.actor, self.manager)

        rule.amount = Decimal('60.00')
        rule.save(update_fields=['amount'])
        self.assertEqual(apply_late_fines(rule, self.manager, as_of=today), 0)
        posting.refresh_from_db()
        self.assertEqual(posting.amount, Decimal('25.00'))

    def test_transport_billing_snapshots_route_fare_and_rejects_stale_preview(self):
        allocation = StudentTransportAllocation.objects.create(
            student=self.ward, route_stop=self.stop, academic_year=self.year,
        )
        StudentTransportAllocation.objects.create(student=self.peer, route_stop=self.stop, academic_year=self.other_year)
        bill_date, due_date = date(2026, 6, 10), date(2026, 6, 25)
        period, numbers = billing_candidates(self.structure, bill_date, '')
        self.assertEqual(set(numbers), {self.ward.pk})
        self.assertEqual(billing_amounts(self.structure, period, numbers), {self.ward.pk: Decimal('500.00')})
        stale_token = billing_snapshot(self.structure, period, due_date, numbers)

        self.stop.monthly_fare = Decimal('560.00')
        self.stop.save(update_fields=['monthly_fare'])
        with self.assertRaisesRegex(SchoolERPException, 'billing details changed'):
            generate_invoices(self.structure, bill_date, due_date, '', self.manager, snapshot=stale_token)
        self.assertFalse(StudentInvoice.objects.filter(invoice_number=numbers[self.ward.pk]).exists())

        token = billing_snapshot(self.structure, period, due_date, numbers)
        self.assertEqual(generate_invoices(self.structure, bill_date, due_date, '', self.manager, snapshot=token), (1, 0))
        self.assertEqual(generate_invoices(self.structure, bill_date, due_date, '', self.manager, snapshot=token), (0, 1))
        invoice = StudentInvoice.objects.get(invoice_number=numbers[self.ward.pk])
        snapshot = invoice.transport_billing
        self.assertEqual(invoice.total_amount, Decimal('560.00'))
        self.assertEqual(snapshot.allocation_id, allocation.pk)
        self.assertEqual(snapshot.route_stop_id, self.stop.pk)
        self.assertEqual(snapshot.monthly_fare, Decimal('560.00'))
        self.assertEqual(snapshot.stop_name, 'Market')
        self.assertEqual(snapshot.route_name, 'North route')

        api = APIClient()
        api.force_authenticate(self.admin)
        delete_url = reverse('student-transport-allocation-detail', args=[allocation.pk])
        self.assertEqual(api.delete(delete_url).status_code, 409)
        self.assertEqual(api.patch(delete_url, {'is_active': False}, format='json').status_code, 200)
        with self.assertRaisesRegex(SchoolERPException, 'verified, billable transport allocation'):
            billing_candidates(self.structure, date(2026, 7, 1), '')
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_amount, Decimal('560.00'))

    def test_transport_allocation_api_requires_scope_and_verifies_enrollment_year(self):
        assignment = self.grant('transport.routes.manage', 'transport', scope=ScopeType.CLASS)
        api = APIClient()
        api.force_authenticate(self.manager)
        url = reverse('student-transport-allocation-list')
        payload = {'student': self.ward.pk, 'route_stop': self.stop.pk}
        self.assertEqual(api.post(url, payload, format='json').status_code, 403)
        assignment.scope_type = ScopeType.GLOBAL
        assignment.save(update_fields=['scope_type'])
        self.assertEqual(api.post(url, {**payload, 'academic_year': self.other_year.pk}, format='json').status_code, 400)
        response = api.post(url, payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['academic_year'], self.year.pk)

    def test_transport_quarterly_charge_covers_only_months_within_year(self):
        StudentTransportAllocation.objects.create(student=self.ward, route_stop=self.stop, academic_year=self.year)
        self.structure.frequency = FeeFrequency.QUARTERLY
        self.year.end_date = date(2027, 2, 28)
        period, numbers = billing_candidates(self.structure, date(2027, 2, 28), '')
        self.assertEqual(period, date(2027, 1, 1))
        self.assertEqual(billing_amounts(self.structure, period, numbers), {self.ward.pk: Decimal('1000.00')})


class LateFineConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_simultaneous_posting_creates_one_fine(self):
        user = User.objects.create_superuser(username='fine-manager', email='fine-manager@example.test')
        year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
        )
        student = Student.objects.create(
            admission_number='FINE-CONCURRENT', first_name='Test', last_name='Student',
            date_of_birth=date(2014, 1, 1), admission_date=year.start_date, gender='F',
            primary_guardian=Guardian.objects.create(first_name='Test'),
        )
        invoice = StudentInvoice.objects.create(
            student=student, invoice_number='FINE-CONCURRENT', title='Tuition', academic_year=year,
            due_date=date(2026, 4, 15), total_amount=Decimal('200.00'),
        )
        rule = LateFineRule.objects.create(academic_year=year, amount=Decimal('20.00'))
        start = Barrier(2, timeout=10)

        def post_fines():
            try:
                start.wait()
                return apply_late_fines(rule, user, as_of=date(2026, 6, 20))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(post_fines)
            second = pool.submit(post_fines)
            self.assertCountEqual([first.result(), second.result()], [1, 0])
        invoice.refresh_from_db()
        self.assertEqual(invoice.fine_amount, Decimal('20.00'))
        self.assertEqual(LateFinePosting.objects.filter(invoice=invoice).count(), 1)
