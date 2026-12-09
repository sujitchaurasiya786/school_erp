import csv
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import SchoolClass, Section
from apps.audit.models import AuditAction, AuditLog
from apps.finance.adjustments import request_adjustment, review_adjustment
from apps.finance.models import AdjustmentKind, ConcessionCategory, PaymentMode, StudentInvoice
from apps.finance.services import FinanceService
from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student


def posting_time(day):
    return timezone.make_aware(datetime.combine(day, time(10)))


class FeeReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='report-admin', email='report-admin@example.test')
        cls.clerk = User.objects.create_user(username='report-clerk', email='report-clerk@example.test')
        cls.reviewer = User.objects.create_user(username='reviewer', email='reviewer@example.test')
        cls.year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True,
        )
        cls.prior_year = AcademicYear.objects.create(
            name='2025-2026', start_date=date(2025, 4, 1), end_date=date(2026, 3, 31),
        )
        cls.school_class = SchoolClass.objects.create(name='Class 5', code='CL-5')
        cls.section_a = Section.objects.create(school_class=cls.school_class, name='A')
        cls.section_b = Section.objects.create(school_class=cls.school_class, name='B')
        cls.guardian = Guardian.objects.create(first_name='Guardian', phone='9800000000')
        cls.invoice = cls.create_invoice('INV-REPORT-A', cls.section_a, cls.year, first_name='=1+1')
        cls.other_invoice = cls.create_invoice('INV-REPORT-B', cls.section_b, cls.year)
        cls.old_invoice = cls.create_invoice('INV-REPORT-OLD', cls.section_a, cls.prior_year)
        cls.grant(cls.reviewer, 'finance.refund.approve')
        cls.grant(cls.reviewer, 'finance.concession.approve')

    @classmethod
    def create_invoice(cls, number, section, year, first_name='Student'):
        student = Student.objects.create(
            admission_number=number.replace('INV', 'ADM'), first_name=first_name, last_name='Example', gender='F',
            date_of_birth=date(2013, 8, 20), admission_date=year.start_date, primary_guardian=cls.guardian,
        )
        ClassEnrollment.objects.create(
            student=student, academic_year=year, class_name=section.school_class.name, section_name=section.name,
        )
        return StudentInvoice.objects.create(
            student=student, academic_year=year, invoice_number=number, title='Tuition',
            total_amount=Decimal('100.00'), due_date=date(year.start_date.year, 4, 17),
        )

    @staticmethod
    def grant(user, codename, section=None):
        permission, _ = Permission.objects.get_or_create(
            codename=codename, defaults={'module': 'finance', 'action': codename.split('.')[-1], 'name': codename},
        )
        role, _ = Role.objects.get_or_create(code=codename.replace('.', '-'), defaults={'name': codename})
        role.permissions.add(permission)
        UserRoleAssignment.objects.create(
            user=user, role=role, scope_type=ScopeType.SECTION if section else ScopeType.GLOBAL,
            scope_id=str(section.pk) if section else '',
        )

    def record_payment(self, invoice, amount, day):
        with patch('django.utils.timezone.now', return_value=posting_time(day)):
            return FinanceService.record_payment(invoice.pk, amount, PaymentMode.CASH, '', self.admin)

    def assert_csv(self, response):
        self.assertEqual(response.status_code, 200)
        return list(csv.DictReader(StringIO(b''.join(response.streaming_content).decode('utf-8-sig'))))

    def test_period_cash_matches_receipts_reversals_and_approved_refunds(self):
        self.client.force_login(self.admin)
        original = self.record_payment(self.invoice, '60.00', date(2026, 4, 15))
        voided = self.record_payment(self.invoice, '20.00', date(2026, 4, 16))
        self.record_payment(self.other_invoice, '99.00', date(2026, 4, 16))
        claims = (
            (AdjustmentKind.REFUND, {'payment_id': original.pk, 'amount': '10.00'}),
            (AdjustmentKind.CONCESSION, {'category': ConcessionCategory.MERIT, 'amount': '5.00'}),
        )
        with patch('django.utils.timezone.now', return_value=posting_time(date(2026, 4, 17))):
            FinanceService.reverse_payment(voided.pk, 'Duplicate collection', self.admin)
            for kind, details in claims:
                claim = request_adjustment(
                    kind=kind, invoice_id=self.invoice.pk, reason='School approved adjustment',
                    user=self.admin, submission_id=kind, **details,
                )
                review_adjustment(claim.pk, approve=True, user=self.reviewer)

        filters = {
            'year': self.year.pk, 'class': self.school_class.name, 'section': self.section_a.name,
            'from_date': '2026-04-16', 'to_date': '2026-04-17',
        }
        response = self.client.get(reverse('finance-reports'), filters)
        self.assertContains(response, self.invoice.invoice_number)
        self.assertNotContains(response, self.other_invoice.invoice_number)
        self.assertEqual(response.context['totals']['billed'], Decimal('95.00'))
        self.assertEqual(response.context['totals']['outstanding'], Decimal('45.00'))
        self.assertEqual(response.context['activity'], {
            'collected': Decimal('20.00'), 'reversed': Decimal('20.00'), 'refunded': Decimal('10.00'),
            'net': Decimal('-10.00'), 'undated': Decimal('0.00'),
        })
        self.assertEqual(response.context['reconciliation'], {
            'stored_paid': Decimal('50.00'), 'ledger_paid': Decimal('50.00'),
            'mismatches': 0, 'difference': Decimal('0.00'),
        })
        rows = self.assert_csv(self.client.get(reverse('finance-report-export', args=['csv']), {
            **filters, 'dataset': 'activity',
        }))
        self.assertEqual([(row['Posting date'], row['Entry'], Decimal(row['Signed cash amount (INR)'])) for row in rows], [
            ('2026-04-16', 'Collection', Decimal('20.00')),
            ('2026-04-17', 'Reversal', Decimal('-20.00')),
            ('2026-04-17', 'Refund', Decimal('-10.00')),
        ])
        self.assertEqual(rows[-1]['Receipt number'], original.receipt_number)
        self.assertTrue(rows[-1]['Adjustment request'])
        self.assertEqual(AuditLog.objects.filter(action=AuditAction.EXPORT, entity_type='FinanceReport').count(), 1)

    def test_exports_intersect_receipt_invoice_and_export_scopes(self):
        self.client.force_login(self.clerk)
        export = reverse('finance-report-export', args=['csv'])
        self.grant(self.clerk, 'finance.invoice.view')
        self.assertEqual(self.client.get(export).status_code, 403)
        self.grant(self.clerk, 'finance.report.export', self.section_a)
        self.assertEqual(self.client.get(export, {'dataset': 'activity'}).status_code, 403)
        self.grant(self.clerk, 'finance.payment.view', self.section_b)
        self.record_payment(self.other_invoice, '55.00', date(2026, 4, 16))

        response = self.client.get(reverse('finance-reports'), {'year': self.year.pk})
        self.assertContains(response, self.other_invoice.invoice_number)
        self.assertEqual(response.context['activity']['collected'], Decimal('55.00'))
        rows = self.assert_csv(self.client.get(export, {'year': self.year.pk}))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['Invoice number'], self.invoice.invoice_number)
        self.assertEqual(rows[0]['Student'], "'=1+1 Example")
        self.assertEqual(self.assert_csv(self.client.get(export, {'dataset': 'activity'})), [])

        workbook_response = self.client.get(reverse('finance-report-export', args=['xlsx']), {'year': self.year.pk})
        self.assertEqual(workbook_response.status_code, 200)
        with ZipFile(BytesIO(b''.join(workbook_response.streaming_content))) as book:
            self.assertIsNone(book.testzip())
            sheet = ElementTree.fromstring(book.read('xl/worksheets/sheet1.xml'))
        ns = {'ss': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        texts = [node.text for node in sheet.findall('.//ss:t', ns)]
        self.assertIn('=1+1 Example', texts)
        self.assertIn(self.invoice.invoice_number, texts)
        self.assertNotIn(self.other_invoice.invoice_number, texts)
        self.assertEqual(sheet.findall('.//ss:f', ns), [])
        self.assertIn('100.00', [node.text for node in sheet.findall('.//ss:v', ns)])

    def test_reconciliation_counts_offsetting_legacy_invoice_differences(self):
        self.client.force_login(self.admin)
        self.record_payment(self.invoice, '50.00', date(2026, 4, 16))
        self.record_payment(self.other_invoice, '50.00', date(2026, 4, 16))
        StudentInvoice.objects.filter(pk=self.invoice.pk).update(paid_amount=Decimal('45.00'))
        StudentInvoice.objects.filter(pk=self.other_invoice.pk).update(paid_amount=Decimal('55.00'))

        response = self.client.get(reverse('finance-reports'), {'year': self.year.pk})
        self.assertContains(response, '2 invoices to reconcile')
        self.assertEqual(response.context['reconciliation']['difference'], Decimal('0.00'))
        self.assertEqual(response.context['reconciliation']['ledger_paid'], Decimal('100.00'))

    def test_date_filters_reject_inverted_range_and_keep_current_snapshot(self):
        self.client.force_login(self.admin)
        report = reverse('finance-reports')
        dates = {'from_date': '2026-04-18', 'to_date': '2026-04-16'}
        self.assertContains(self.client.get(report, dates), 'Choose an end date on or after the start date.')
        self.assertEqual(self.client.get(reverse('finance-report-export', args=['csv']), dates).status_code, 400)
        self.assertEqual(self.client.get(report, {'to_date': '2026-04-16'}).context['page'].paginator.count, 1)
        with patch('apps.finance.reports.timezone.localdate', return_value=date(2026, 4, 20)):
            result = self.client.get(report, {'status': 'overdue'})
        self.assertEqual(result.context['page'].paginator.count, 3)

        self.record_payment(self.other_invoice, '100.00', date(2026, 4, 16))
        outstanding = {'year': self.year.pk, 'status': 'outstanding'}
        result = self.client.get(report, outstanding)
        rows = self.assert_csv(self.client.get(reverse('finance-report-export', args=['csv']), outstanding))
        self.assertEqual([row['Invoice number'] for row in rows], [self.invoice.invoice_number])
        self.assertEqual(result.context['totals']['billed'], sum(Decimal(row['Net billed (INR)']) for row in rows))
        self.assertEqual(result.context['reconciliation']['ledger_paid'], Decimal('0.00'))

    def test_undated_legacy_reversal_stays_in_unfiltered_ledger_only(self):
        self.client.force_login(self.admin)
        receipt = self.record_payment(self.invoice, '25.00', date(2026, 4, 16))
        FinanceService.reverse_payment(receipt.pk, 'Legacy reversal', self.admin)
        AuditLog.objects.filter(action=AuditAction.PAYMENT_REVERSAL, entity_id=str(receipt.pk)).delete()

        report = reverse('finance-reports')
        all_dates = self.client.get(report)
        self.assertEqual(all_dates.context['activity']['net'], Decimal('0.00'))
        self.assertEqual(all_dates.context['activity']['reversed'], Decimal('25.00'))
        dated = self.client.get(report, {'from_date': '2026-04-16', 'to_date': '2026-04-17'})
        self.assertEqual(dated.context['activity']['net'], Decimal('25.00'))
        self.assertEqual(dated.context['activity']['reversed'], Decimal('0.00'))
        self.assertEqual(dated.context['activity']['undated'], Decimal('25.00'))
        self.assertContains(dated, 'without a recorded date')
