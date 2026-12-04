from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import SchoolClass, Section, Stream
from apps.audit.models import AuditAction, AuditLog
from apps.finance.models import FeeFrequency, FeeHead, FeeStructure, InvoiceStatus, StudentInvoice
from apps.finance.serializers import FeeStructureSerializer
from apps.finance.services import FinanceService
from apps.identity.models import User, UserType
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student


class FinanceTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='admin_fin_test',
            email='admin_fin@test.com',
            password='Password123!',
            user_type=UserType.ADMIN
        )
        self.year = AcademicYear.objects.create(
            name='2026-2027',
            start_date=date(2026, 4, 1),
            end_date=date(2027, 3, 31),
            is_current=True
        )
        self.guardian = Guardian.objects.create(
            first_name='Sunil',
            last_name='Sharma',
            relationship='Father',
            phone='9812345678'
        )
        self.student = Student.objects.create(
            admission_number='ADM-FIN-001',
            first_name='Kavya',
            last_name='Sharma',
            date_of_birth=date(2014, 8, 20),
            gender='F',
            address='Model Town',
            primary_guardian=self.guardian,
            admission_date=date(2026, 4, 1)
        )
        self.invoice = StudentInvoice.objects.create(
            invoice_number='INV-2026-001',
            student=self.student,
            academic_year=self.year,
            title='April 2026 Tuition Fee',
            total_amount=Decimal('5000.00'),
            due_date=date(2026, 4, 15)
        )
        self.api = APIClient()

    def grant(self, user, codename, *, scope=ScopeType.GLOBAL, scope_id='', action='view'):
        module = codename.split('.')[0]
        permission = Permission.objects.create(
            module=module, action=action, codename=codename, name=codename,
        )
        role = Role.objects.create(code=codename.replace('.', '-'), name=codename)
        role.permissions.add(permission)
        UserRoleAssignment.objects.create(user=user, role=role, scope_type=scope, scope_id=scope_id)

    def test_payment_and_reversal(self):
        # 1. Record partial payment
        payment = FinanceService.record_payment(
            invoice_id=self.invoice.id,
            amount=2000,
            payment_mode='UPI',
            reference_number='UPI123456',
            user=self.admin
        )
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, Decimal('2000.00'))
        self.assertEqual(self.invoice.status, InvoiceStatus.PARTIALLY_PAID)

        # 2. Reverse payment
        FinanceService.reverse_payment(
            payment_id=payment.id,
            reason='Duplicate transaction',
            user=self.admin
        )
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, Decimal('0.00'))
        self.assertEqual(self.invoice.status, InvoiceStatus.UNPAID)

    def test_section_collection_scope_is_checked_for_invoice_year(self):
        clerk = User.objects.create_user(username='clerk', email='clerk@example.com', is_staff=True)
        school_class = SchoolClass.objects.create(name='Class 11', code='CL-11')
        section = Section.objects.create(school_class=school_class, name='A', stream=Stream.COMMERCE)
        older_year = AcademicYear.objects.create(
            name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
        )
        ClassEnrollment.objects.create(
            student=self.student, academic_year=older_year, class_name=school_class.name, section_name='A',
        )
        self.grant(clerk, 'finance.payment.record', scope=ScopeType.SECTION, scope_id=section.pk, action='add')
        self.grant(clerk, 'finance.invoice.view')
        self.api.force_authenticate(clerk)
        pay_url = reverse('student-invoice-pay', args=[self.invoice.pk])
        self.assertEqual(self.api.post(pay_url, {'amount': '10.00'}).status_code, 404)

        ClassEnrollment.objects.create(
            student=self.student, academic_year=self.year, class_name=school_class.name, section_name='A',
        )
        response = self.api.post(pay_url, {'amount': '10.00'})
        self.assertEqual(response.status_code, 201, response.data)
        invoice_url = reverse('student-invoice-detail', args=[self.invoice.pk])
        self.assertEqual(self.api.get(invoice_url).data['payments'], [])
        receipt_url = reverse('payment-transaction-detail', args=[response.data['id']])
        self.assertEqual(self.api.get(receipt_url).status_code, 403)
        reverse_url = reverse('payment-transaction-reverse', args=[response.data['id']])
        self.assertEqual(self.api.post(reverse_url, {'reason': 'Duplicate'}).status_code, 403)

        self.grant(clerk, 'finance.payment.view', scope=ScopeType.SECTION, scope_id=section.pk)
        self.assertEqual(self.api.get(receipt_url).status_code, 200)
        self.assertEqual(len(self.api.get(invoice_url).data['payments']), 1)

        Section.objects.create(school_class=school_class, name='A', stream=Stream.SCIENCE)
        self.assertEqual(self.api.get(receipt_url).status_code, 404)
        self.assertEqual(self.api.post(pay_url, {'amount': '10.00'}).status_code, 404)

    def test_parent_global_role_exposes_only_linked_student_invoices(self):
        parent = User.objects.create_user(
            username='parent', email='parent@example.com', user_type=UserType.PARENT,
        )
        self.guardian.user_account = parent
        self.guardian.save(update_fields=['user_account'])
        other_guardian = Guardian.objects.create(first_name='Other', last_name='Parent', phone='9876543210')
        other_student = Student.objects.create(
            admission_number='ADM-FIN-002', first_name='Other', last_name='Student',
            date_of_birth=self.student.date_of_birth, gender='F', address='Model Town',
            primary_guardian=other_guardian, admission_date=self.student.admission_date,
        )
        other_invoice = StudentInvoice.objects.create(
            invoice_number='INV-2026-002', student=other_student, academic_year=self.year,
            due_date=self.invoice.due_date, title='Tuition', total_amount=Decimal('9000.00'),
        )
        self.grant(parent, 'finance.invoice.view')
        self.grant(parent, 'analytics.reports.view')
        self.api.force_authenticate(parent)
        response = self.api.get(reverse('student-invoice-list'))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row['id'] for row in response.data['data']], [self.invoice.pk])
        self.assertEqual(self.api.get(reverse('student-invoice-detail', args=[other_invoice.pk])).status_code, 404)
        overview = self.api.get(reverse('dashboard-overview'))
        self.assertEqual(overview.status_code, 200, overview.data)
        self.assertEqual(overview.data['data']['total_fees_invoiced'], 5000)

        self.client.force_login(parent)
        dashboard = self.client.get(reverse('finance-overview'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.context['totals']['outstanding'], Decimal('5000.00'))
        self.assertEqual(dashboard.context['class_rows'][0]['students'], 1)
        self.assertNotContains(dashboard, reverse('finance-receipts'))
        invoices = self.client.get(reverse('finance-invoices'))
        self.assertContains(invoices, self.invoice.invoice_number)
        self.assertNotContains(invoices, other_invoice.invoice_number)
        self.assertEqual(self.client.get(reverse('finance-receipts')).status_code, 403)

    def test_finance_dashboard_pages_are_private_and_render_submitted_filters(self):
        overview_url = reverse('finance-overview')
        self.assertRedirects(self.client.get(overview_url), f"{reverse('login')}?next={overview_url}")
        staff = User.objects.create_user(username='staff', email='staff@example.com', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(overview_url).status_code, 403)

        payment = FinanceService.record_payment(self.invoice.pk, '25', 'CASH', '', self.admin)
        self.client.force_login(self.admin)
        overview = self.client.get(overview_url)
        self.assertContains(overview, 'Fee Overview')
        self.assertIn('no-store', overview['Cache-Control'])
        self.assertEqual(overview.context['totals']['collected'], Decimal('25.00'))
        self.assertEqual(overview.context['totals']['outstanding'], Decimal('4975.00'))

        invoices_url = reverse('finance-invoices')
        self.assertContains(self.client.get(invoices_url, {'filter': 'PARTIALLY_PAID'}), self.invoice.invoice_number)
        self.assertContains(self.client.get(invoices_url, {'filter': 'PAID'}), 'No invoices found.')
        receipts_url = reverse('finance-receipts')
        self.assertContains(self.client.get(receipts_url, {'filter': 'CASH'}), payment.receipt_number)
        self.assertContains(self.client.get(receipts_url, {'filter': 'UPI'}), 'No payment receipts found.')

        head = FeeHead.objects.create(name='Tuition', code='TUITION')
        FeeStructure.objects.create(
            academic_year=self.year, fee_head=head, class_name='Class 7', amount=Decimal('45.00'),
        )
        FeeHead.objects.bulk_create([
            FeeHead(name=f'Other fee {index:02}', code=f'OTHER-{index:02}') for index in range(26)
        ])
        heads = self.client.get(reverse('finance-fee-heads'), {'q': 'Other'})
        self.assertContains(heads, '?q=Other&amp;page=2')
        structures = self.client.get(reverse('finance-fee-structures'), {'q': 'Class 7'})
        self.assertContains(structures, 'Tuition')
        self.assertContains(structures, 'Monthly')

    def test_invoice_api_blocks_ledger_edits_and_audits_metadata(self):
        self.api.force_authenticate(self.admin)
        url = reverse('student-invoice-detail', args=[self.invoice.pk])
        for field, value in {'total_amount': '0.01', 'status': 'PAID', 'paid_amount': '5000.00'}.items():
            with self.subTest(field=field):
                self.assertEqual(self.api.patch(url, {field: value}).status_code, 400)
        self.assertEqual(self.api.delete(url).status_code, 405)
        response = self.api.put(url, {'title': 'Tuition due', 'due_date': '2026-04-30'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin, module='finance', entity_id=str(self.invoice.pk),
            entity_type='StudentInvoice', action=AuditAction.UPDATE,
        ).exists())

    def test_fee_configuration_requires_global_management_and_valid_class(self):
        clerk = User.objects.create_user(username='clerk', email='clerk@example.com', is_staff=True)
        school_class = SchoolClass.objects.create(name='Class 7', code='CL-7')
        self.grant(
            clerk, 'finance.fee_structure.manage', scope=ScopeType.CLASS, scope_id=school_class.pk,
            action='change',
        )
        self.api.force_authenticate(clerk)
        heads_url = reverse('fee-head-list')
        self.assertEqual(self.api.post(heads_url, {'name': 'Tuition', 'code': 'TUITION'}).status_code, 403)

        self.api.force_authenticate(self.admin)
        head = self.api.post(heads_url, {'name': 'Tuition', 'code': 'TUITION'})
        self.assertEqual(head.status_code, 201, head.data)
        structures_url = reverse('fee-structure-list')
        payload = {
            'academic_year': self.year.pk, 'class_name': school_class.name, 'fee_head': head.data['id'],
            'amount': '125.00', 'frequency': 'MONTHLY',
        }
        self.assertEqual(self.api.post(structures_url, {**payload, 'class_name': 'Unknown'}).status_code, 400)
        self.assertEqual(self.api.post(structures_url, {**payload, 'amount': '-1.00'}).status_code, 400)
        self.assertEqual(self.api.post(structures_url, payload).status_code, 201)
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin, module='finance', entity_type='FeeStructure', action=AuditAction.CREATE,
        ).exists())
        self.assertEqual(self.api.post(structures_url, payload).status_code, 400)
        with patch.object(FeeStructureSerializer, 'get_validators', return_value=[]):
            response = self.api.post(structures_url, payload)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(FeeStructure.objects.count(), 1)

    def test_dashboard_class_eight_tuition_workflow(self):
        accountant = User.objects.create_user(username='accountant', email='accountant@example.com')
        viewer = User.objects.create_user(username='fee_viewer', email='fee_viewer@example.com')
        self.grant(accountant, 'finance.fee_structure.view')
        self.grant(accountant, 'finance.fee_structure.manage', action='change')
        UserRoleAssignment.objects.create(
            user=viewer, role=Role.objects.get(code='finance-fee_structure-view'),
            scope_type=ScopeType.CLASS, scope_id=SchoolClass.objects.create(name='Class 8', code='CL-8').pk,
        )
        SchoolClass.objects.create(name='Class 9', code='CL-9')
        tuition = FeeHead.objects.create(name='Tuition', code='TUITION')
        exam = FeeHead.objects.create(name='Exam', code='EXAM')
        previous_year = AcademicYear.objects.create(
            name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
        )
        list_url = reverse('finance-fee-structures')
        create_url = reverse('finance-fee-structure-create')
        filters = {
            'academic_year': self.year.pk, 'class_name': 'Class 8', 'fee_head': tuition.pk,
            'frequency': FeeFrequency.MONTHLY,
        }
        payload = {**filters, 'amount': '1500.00'}
        self.client.force_login(accountant)
        form = self.client.get(create_url).context['form']
        self.assertIn(('Class 8', 'Class 8'), form.fields['class_name'].choices)
        self.assertEqual(set(value for value, _ in form.fields['frequency'].choices), set(FeeFrequency.values))
        for amount in ('-1.00', '1.001', '100000000.00', 'NaN'):
            with self.subTest(amount=amount):
                response = self.client.post(create_url, {**payload, 'amount': amount})
                self.assertTrue(response.context['form'].has_error('amount'))
        self.assertRedirects(self.client.post(create_url, payload), list_url)
        structure = FeeStructure.objects.get()

        for year, class_name, head in (
            (previous_year, 'Class 8', tuition), (self.year, 'Class 9', tuition), (self.year, 'Class 8', exam),
        ):
            FeeStructure.objects.create(academic_year=year, class_name=class_name, fee_head=head, amount=2000)
        response = self.client.get(list_url, filters)
        self.assertContains(response, '₹1,500.00')
        self.assertEqual(list(response.context['page']), [structure])
        self.assertContains(self.client.get(list_url, {**filters, 'frequency': FeeFrequency.ANNUAL}),
                            'No fee structures found.')

        duplicate = self.client.post(create_url, {**payload, 'frequency': FeeFrequency.QUARTERLY})
        self.assertTrue(duplicate.context['form'].has_error('__all__', 'unique_together'))
        edit_url = reverse('finance-fee-structure-edit', args=[structure.pk])
        self.assertContains(self.client.get(edit_url), '1500.00')
        duplicate_edit = self.client.post(edit_url, {**payload, 'fee_head': exam.pk})
        self.assertTrue(duplicate_edit.context['form'].has_error('__all__', 'unique_together'))
        self.assertRedirects(self.client.post(edit_url, {**payload, 'amount': '1600.00'}), list_url)

        self.client.force_login(viewer)
        response = self.client.get(list_url)
        self.assertContains(response, '₹1,600.00')
        self.assertNotContains(response, 'Class 9')
        self.assertNotContains(response, 'Add fee structure')
        self.assertNotContains(response, edit_url)
        self.assertEqual(self.client.post(create_url, payload).status_code, 403)
        self.assertEqual(self.client.post(edit_url, payload).status_code, 403)
        self.api.force_authenticate(viewer)
        self.assertEqual(self.api.post(reverse('fee-structure-list'), payload).status_code, 403)
        self.assertEqual(self.api.patch(reverse('fee-structure-detail', args=[structure.pk]), payload).status_code, 403)
        self.assertEqual(FeeStructure.objects.count(), 4)
        structure.refresh_from_db()
        self.assertEqual(structure.amount, Decimal('1600.00'))
        logs = AuditLog.objects.filter(actor=accountant, entity_type='FeeStructure', entity_id=str(structure.pk))
        self.assertEqual(logs.count(), 2)
        self.assertEqual(logs.get(action=AuditAction.CREATE).changes['amount'], {'before': None, 'after': '1500.00'})
        self.assertEqual(logs.get(action=AuditAction.UPDATE).changes['amount'], {'before': '1500.00', 'after': '1600.00'})

    def test_legacy_class_name_remains_filterable_and_editable(self):
        self.client.force_login(self.admin)
        self.api.force_authenticate(self.admin)
        head = FeeHead.objects.create(name='Tuition', code='TUITION')
        legacy_name = 'Standard VIII (old)'
        structure = FeeStructure.objects.create(
            academic_year=self.year, fee_head=head, class_name=legacy_name, amount=1500,
        )
        list_url = reverse('finance-fee-structures')
        self.assertEqual(list(self.client.get(list_url, {'class_name': legacy_name}).context['page']), [structure])
        payload = {
            'academic_year': self.year.pk, 'class_name': legacy_name, 'fee_head': head.pk,
            'amount': '1600.00', 'frequency': FeeFrequency.MONTHLY,
        }
        create_url = reverse('finance-fee-structure-create')
        self.assertTrue(self.client.post(create_url, payload).context['form'].has_error('class_name'))
        edit_url = reverse('finance-fee-structure-edit', args=[structure.pk])
        self.assertRedirects(self.client.post(edit_url, payload), list_url)

        api_url = reverse('fee-structure-detail', args=[structure.pk])
        response = self.api.put(api_url, {**payload, 'amount': '1700.00'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['class_name'], legacy_name)
        self.assertEqual(response.data['fee_head_name'], head.name)
        self.assertEqual(self.api.patch(api_url, {'class_name': 'Unknown'}).status_code, 400)
        structure.refresh_from_db()
        self.assertEqual(structure.class_name, legacy_name)
        self.assertEqual(structure.amount, Decimal('1700.00'))

    def test_invalid_payments_and_repeat_reversal_preserve_balance(self):
        self.api.force_authenticate(self.admin)
        pay_url = reverse('student-invoice-pay', args=[self.invoice.pk])
        for data in (
            {'amount': 'NaN'}, {'amount': '1.001'}, {'amount': '5000.01'},
            {'amount': '10', 'payment_mode': 'UPI'}, {'amount': '10', 'payment_mode': 'CARD'},
        ):
            with self.subTest(data=data):
                self.assertEqual(self.api.post(pay_url, data).status_code, 400)
        self.assertFalse(self.invoice.payments.exists())
        self.invoice.status = InvoiceStatus.CANCELLED
        self.invoice.save(update_fields=['status'])
        self.assertEqual(self.api.post(pay_url, {'amount': '10'}).status_code, 400)
        self.invoice.status = InvoiceStatus.UNPAID
        self.invoice.save(update_fields=['status'])

        receipt = self.api.post(pay_url, {'amount': '5000.00'})
        self.assertEqual(receipt.status_code, 201, receipt.data)
        reverse_url = reverse('payment-transaction-reverse', args=[receipt.data['id']])
        self.assertEqual(self.api.post(reverse_url, {'reason': '   '}).status_code, 400)
        self.assertEqual(self.api.post(reverse_url, {'reason': 'Duplicate'}).status_code, 200)
        self.assertEqual(self.api.post(reverse_url, {'reason': 'Duplicate'}).status_code, 400)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, Decimal('0.00'))
        self.assertEqual(self.invoice.status, InvoiceStatus.UNPAID)
        self.assertEqual(AuditLog.objects.filter(
            actor=self.admin, module='finance', entity_type='PaymentTransaction',
            action=AuditAction.PAYMENT_REVERSAL, entity_id=str(receipt.data['id']),
        ).count(), 1)

    def test_dashboard_billing_previews_and_skips_an_existing_period(self):
        self.client.force_login(self.admin)
        school_class = SchoolClass.objects.create(name='Class 7', code='CL-7')
        ClassEnrollment.objects.create(
            student=self.student, academic_year=self.year, class_name=school_class.name, section_name='A',
        )
        head_url = reverse('finance-fee-head-create')
        self.assertContains(self.client.get(head_url), 'Add Fee Head')
        self.assertRedirects(
            self.client.post(head_url, {'name': 'Tuition', 'code': 'TUITION'}), reverse('finance-fee-heads'),
        )
        self.assertRedirects(self.client.post(reverse('finance-fee-structure-create'), {
            'academic_year': self.year.pk, 'class_name': school_class.name, 'fee_head': FeeHead.objects.get().pk,
            'amount': '650.00', 'frequency': 'QUARTERLY',
        }), reverse('finance-fee-structures'))
        structure = FeeStructure.objects.get()
        url = reverse('finance-billing')
        data = {'structure': structure.pk, 'billing_date': '2026-05-03', 'due_date': '2026-05-12'}
        self.assertContains(self.client.post(url, {**data, 'action': 'generate'}), 'Preview the invoices again')
        preview = self.client.post(url, data)
        self.assertEqual(preview.context['period'], date(2026, 4, 1))
        self.assertContains(preview, 'Generate 1 invoice')
        submission = {**data, 'action': 'generate', 'preview': preview.context['preview']}

        structure.amount = Decimal('700.00')
        structure.save(update_fields=['amount'])
        self.assertContains(self.client.post(url, submission), 'The billing details changed')
        submission['preview'] = self.client.post(url, data).context['preview']
        for _ in range(2):
            self.assertRedirects(self.client.post(url, submission), reverse('finance-invoices'))
        invoice = StudentInvoice.objects.get(invoice_number__startswith='BILL-')
        self.assertEqual(invoice.student, self.student)
        self.assertEqual(invoice.total_amount, Decimal('700.00'))
        self.assertEqual(invoice.due_date, date(2026, 5, 12))
        next_preview = self.client.post(url, {**data, 'billing_date': '2026-05-17', 'due_date': '2026-05-20'})
        self.assertEqual(next_preview.context['new_count'], 0)
        self.assertEqual(AuditLog.objects.filter(
            module='finance', entity_type='StudentInvoice', action=AuditAction.CREATE, entity_id=str(invoice.pk),
        ).count(), 1)

    def test_dashboard_collects_prints_adjusts_and_reverses(self):
        self.client.force_login(self.admin)
        invoice_url = reverse('finance-invoice-detail', args=[self.invoice.pk])
        dues_url = reverse('finance-dues')
        self.assertContains(self.client.get(dues_url), self.invoice.invoice_number)
        fine_url = reverse('finance-invoice-fine', args=[self.invoice.pk])
        concession_url = reverse('finance-invoice-concession', args=[self.invoice.pk])
        self.assertContains(self.client.get(fine_url), 'Set Fine')
        self.assertRedirects(self.client.post(fine_url, {'amount': '50', 'reason': 'Late payment'}), invoice_url)
        self.assertRedirects(
            self.client.post(concession_url, {'amount': '100', 'reason': 'Sibling concession'}), invoice_url,
        )
        invoice_response = self.client.get(invoice_url)
        self.assertContains(invoice_response, 'Collect Payment')
        identifier = invoice_response.context['form'].initial['submission_id']
        collection = {'amount': '4950.00', 'payment_mode': 'CASH', 'submission_id': identifier}
        receipt_url = self.client.post(invoice_url, collection).url
        self.assertRedirects(self.client.post(invoice_url, collection), receipt_url)
        payment = self.invoice.payments.get()
        receipt = self.client.get(receipt_url)
        self.assertContains(receipt, 'Print receipt')
        self.assertContains(receipt, payment.receipt_number)
        self.assertNotContains(self.client.get(dues_url), self.invoice.invoice_number)
        self.assertContains(
            self.client.post(concession_url, {'amount': '200', 'reason': 'Adjustment'}),
            'cannot be less than the amount already paid',
        )
        self.assertRedirects(self.client.post(receipt_url, {'reason': 'Duplicate receipt'}), receipt_url)
        self.assertContains(self.client.get(receipt_url), 'Reversed payment')
        self.assertContains(self.client.get(dues_url), self.invoice.invoice_number)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_amount, Decimal('0.00'))
        self.assertEqual(self.invoice.balance_due, Decimal('4950.00'))

    def test_dashboard_separates_read_and_write_permissions(self):
        viewer = User.objects.create_user(username='viewer', email='viewer@example.com', is_staff=True)
        self.grant(viewer, 'finance.invoice.view')
        self.client.force_login(viewer)
        invoice_url = reverse('finance-invoice-detail', args=[self.invoice.pk])
        self.assertNotContains(self.client.get(invoice_url), 'Collect Payment')
        self.assertEqual(self.client.post(invoice_url, {}).status_code, 403)
        self.assertEqual(self.client.get(reverse('finance-billing')).status_code, 403)
        self.assertEqual(self.client.post(reverse('finance-invoice-fine', args=[self.invoice.pk]), {}).status_code, 403)

    def test_fee_overview_totals_by_enrollment_class_and_links_to_defaulters(self):
        self.client.force_login(self.admin)
        today = timezone.localdate()
        class_name = 'Class 7 & A'
        ClassEnrollment.objects.create(
            student=self.student, academic_year=self.year, class_name=class_name, section_name='A',
        )
        self.invoice.due_date = today - timedelta(days=1)
        self.invoice.concession_amount = Decimal('100.00')
        self.invoice.fine_amount = Decimal('25.00')
        self.invoice.save(update_fields=['due_date', 'concession_amount', 'fine_amount'])
        FinanceService.record_payment(self.invoice.pk, '1000.00', 'CASH', '', self.admin)
        StudentInvoice.objects.create(
            invoice_number='INV-FUTURE', student=self.student, academic_year=self.year, title='Activity fee',
            total_amount=Decimal('500.00'), due_date=today + timedelta(days=1),
        )
        StudentInvoice.objects.create(
            invoice_number='INV-CANCELLED', student=self.student, academic_year=self.year, title='Cancelled fee',
            total_amount=Decimal('900.00'), due_date=self.invoice.due_date, status=InvoiceStatus.CANCELLED,
        )
        older_year = AcademicYear.objects.create(name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31))
        ClassEnrollment.objects.create(
            student=self.student, academic_year=older_year, class_name='Class 6', section_name='A',
        )
        StudentInvoice.objects.create(
            invoice_number='INV-OTHER-YEAR', student=self.student, academic_year=older_year, title='Earlier tuition',
            total_amount=Decimal('2000.00'), due_date=self.invoice.due_date,
        )

        overview = self.client.get(reverse('finance-overview'))
        self.assertContains(overview, 'By class')
        self.assertNotContains(overview, 'Fee management')
        self.assertContains(overview, '18.4%')
        self.assertEqual(len(overview.context['class_rows']), 1)
        row = overview.context['class_rows'][0]
        self.assertEqual(row['billing_class'], class_name)
        self.assertEqual(row['students'], 1)
        self.assertEqual(row['billed'], Decimal('5425.00'))
        self.assertEqual(row['collected'], Decimal('1000.00'))
        self.assertEqual(row['overdue'], Decimal('3925.00'))

        url = reverse('finance-defaulters', query={'year': self.year.pk, 'class': class_name})
        self.assertContains(overview, url.replace('&', '&amp;').replace('+', '%20'))
        defaulters = self.client.get(url)
        self.assertEqual([invoice.pk for invoice in defaulters.context['page']], [self.invoice.pk])
        self.assertContains(defaulters, 'name="class" value="Class 7 &amp; A"')
        self.assertContains(self.client.get(reverse('finance-concessions')), self.invoice.invoice_number)
        self.assertContains(self.client.get(reverse('finance-fines')), self.invoice.invoice_number)
        self.assertContains(self.client.get(reverse('finance-reports')), 'Fee Reports')

    def test_cheques_and_day_book_preserve_receipt_filters(self):
        self.client.force_login(self.admin)
        cheque = FinanceService.record_payment(self.invoice.pk, '25.00', 'CHEQUE', 'CHEQUE-28', self.admin)
        cash = FinanceService.record_payment(self.invoice.pk, '30.00', 'CASH', '', self.admin)
        cheques = self.client.get(reverse('finance-cheques'), {'filter': 'CASH'})
        self.assertContains(cheques, cheque.receipt_number)
        self.assertNotContains(cheques, cash.receipt_number)
        today = timezone.localdate()
        day_book = self.client.get(reverse('finance-day-book'), {'date': today.isoformat(), 'filter': 'CASH'})
        self.assertContains(day_book, cash.receipt_number)
        self.assertNotContains(day_book, cheque.receipt_number)
        prior_day = self.client.get(reverse('finance-day-book'), {'date': (today - timedelta(days=1)).isoformat()})
        self.assertContains(prior_day, 'No payment receipts found.')
