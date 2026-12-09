from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.http import Http404
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import SchoolClass
from apps.audit.models import AuditAction, AuditLog
from apps.finance.adjustments import refundable_amount, request_adjustment, review_adjustment, scoped_adjustments
from apps.finance.models import (
    AdjustmentKind, AdjustmentStatus, ConcessionCategory, FeeAdjustmentLedgerEntry,
    FeeAdjustmentRequest, InvoiceStatus, PaymentMode, StudentInvoice,
)
from apps.finance.services import FinanceService
from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student
from common.exceptions import BusinessConflictError, PermissionDeniedError, SchoolERPException


def make_invoice():
    year = AcademicYear.objects.create(name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31))
    guardian = Guardian.objects.create(first_name='Reena', phone='9800000001')
    student = Student.objects.create(
        admission_number='ADM-101', first_name='Test', last_name='Student', date_of_birth=date(2015, 2, 12),
        admission_date=year.start_date, gender='F', primary_guardian=guardian,
    )
    return StudentInvoice.objects.create(
        invoice_number='INV-101', student=student, academic_year=year, total_amount=Decimal('100.00'),
        title='Tuition', due_date=date(2026, 4, 15),
    )


def grant(user, codename, *, scope_type=ScopeType.GLOBAL, scope_id=''):
    action = {'approve': 'approve', 'request': 'add', 'view': 'view'}[codename.rsplit('.', 1)[-1]]
    permission, _ = Permission.objects.get_or_create(codename=codename, defaults={
        'name': codename, 'module': 'finance', 'action': action,
    })
    role, _ = Role.objects.get_or_create(code=codename.replace('.', '-'), defaults={'name': codename})
    role.permissions.add(permission)
    UserRoleAssignment.objects.create(user=user, role=role, scope_type=scope_type, scope_id=scope_id)


class FeeAdjustmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.invoice = make_invoice()
        cls.requester = User.objects.create_user(username='cashier', email='cashier@example.test')
        cls.reviewer = User.objects.create_user(username='reviewer', email='reviewer@example.test')
        grant(cls.requester, 'finance.refund.request')
        grant(cls.requester, 'finance.concession.request')
        grant(cls.reviewer, 'finance.refund.approve')
        grant(cls.reviewer, 'finance.concession.approve')

    def pay(self, amount, mode=PaymentMode.CASH, reference=''):
        return FinanceService.record_payment(self.invoice.pk, amount, mode, reference, self.requester)

    def refund(self, payment, amount='40.00', submission_id='refund-1'):
        return request_adjustment(
            kind=AdjustmentKind.REFUND, invoice_id=self.invoice.pk, payment_id=payment.pk,
            amount=amount, reason='Duplicate fee', user=self.requester, submission_id=submission_id,
        )

    def test_refund_posts_once_against_receipt_and_updates_paid_amount(self):
        payment = self.pay('100.00')
        adjustment = self.refund(payment)
        self.assertEqual(self.refund(payment).pk, adjustment.pk)
        self.assertEqual(refundable_amount(payment), Decimal('60.00'))
        self.assertFalse(FeeAdjustmentLedgerEntry.objects.exists())

        reviewed = review_adjustment(adjustment.pk, approve=True, user=self.reviewer)
        self.assertEqual(review_adjustment(adjustment.pk, approve=True, user=self.reviewer).pk, reviewed.pk)
        with self.assertRaisesMessage(BusinessConflictError, 'already has a decision'):
            review_adjustment(adjustment.pk, approve=False, user=self.reviewer, decision_note='Changed my mind')

        ledger = FeeAdjustmentLedgerEntry.objects.get()
        self.assertEqual((ledger.request_id, ledger.invoice_id, ledger.payment_id), (reviewed.pk, self.invoice.pk, payment.pk))
        self.assertEqual((ledger.amount, ledger.posted_by_id), (Decimal('40.00'), self.reviewer.pk))
        self.invoice.refresh_from_db()
        self.assertEqual((self.invoice.paid_amount, self.invoice.balance_due), (Decimal('60.00'), Decimal('40.00')))
        self.assertEqual(self.invoice.status, InvoiceStatus.PARTIALLY_PAID)
        payment.refresh_from_db()
        self.assertEqual(payment.amount_paid, Decimal('100.00'))
        self.assertFalse(payment.is_reversed)
        with self.assertRaisesMessage(SchoolERPException, 'pending or approved refund'):
            FinanceService.reverse_payment(payment.pk, 'Attempt to reverse', self.reviewer)
        audit_actions = AuditLog.objects.filter(entity_type='FeeAdjustmentRequest', entity_id=str(reviewed.pk))
        self.assertCountEqual(audit_actions.values_list('action', flat=True), [AuditAction.CREATE, AuditAction.APPROVE])

    def test_pending_requests_reserve_refundable_amount_and_rejection_releases_it(self):
        payment = self.pay('60.00')
        adjustment = self.refund(payment)
        with self.assertRaisesMessage(BusinessConflictError, 'available amount of ₹20.00'):
            self.refund(payment, amount='21.00', submission_id='refund-2')
        with self.assertRaisesMessage(BusinessConflictError, 'submission was already used'):
            self.refund(payment, amount='20.00')
        with self.assertRaisesMessage(SchoolERPException, 'pending or approved refund'):
            FinanceService.reverse_payment(payment.pk, 'Try reversal', self.reviewer)
        with self.assertRaisesMessage(SchoolERPException, 'decision note'):
            review_adjustment(adjustment.pk, approve=False, user=self.reviewer)
        review_adjustment(adjustment.pk, approve=False, user=self.reviewer, decision_note='Payment verified')
        self.assertEqual(refundable_amount(payment), Decimal('60.00'))
        self.assertFalse(FeeAdjustmentLedgerEntry.objects.exists())
        FinanceService.reverse_payment(payment.pk, 'Duplicate payment', self.reviewer)
        payment.refresh_from_db()
        self.assertEqual(refundable_amount(payment), Decimal('0.00'))

    def test_requester_cannot_review_and_exact_scope_is_enforced(self):
        right_class = SchoolClass.objects.create(name='Class 5', code='CL-5')
        other_class = SchoolClass.objects.create(name='Class 6', code='CL-6')
        ClassEnrollment.objects.create(
            student=self.invoice.student, academic_year=self.invoice.academic_year, class_name=right_class.name, section_name='A',
        )
        payment = self.pay('60.00')
        adjustment = self.refund(payment)
        with self.assertRaises(PermissionDeniedError):
            review_adjustment(adjustment.pk, approve=True, user=self.requester)
        grant(self.requester, 'finance.refund.approve')
        with self.assertRaisesMessage(PermissionDeniedError, 'different staff member'):
            review_adjustment(adjustment.pk, approve=True, user=self.requester)

        scoped = User.objects.create_user(username='scoped', email='scoped@example.test')
        grant(scoped, 'finance.refund.approve', scope_type=ScopeType.CLASS, scope_id=str(other_class.pk))
        self.assertFalse(scoped_adjustments(scoped, 'finance.refund.approve').exists())
        with self.assertRaises(Http404):
            review_adjustment(adjustment.pk, approve=True, user=scoped)
        assignment = scoped.role_assignments.get()
        assignment.scope_id = str(right_class.pk)
        assignment.save(update_fields=['scope_id'])
        self.assertTrue(scoped_adjustments(scoped, 'finance.refund.approve').filter(pk=adjustment.pk).exists())
        self.assertEqual(review_adjustment(adjustment.pk, approve=True, user=scoped).status, AdjustmentStatus.APPROVED)

    def test_approved_concession_is_categorized_and_cannot_over_credit(self):
        self.pay('70.00')
        params = dict(kind=AdjustmentKind.CONCESSION, invoice_id=self.invoice.pk, reason='Sibling enrolled',
                      user=self.requester, category=ConcessionCategory.SIBLING)
        adjustment = request_adjustment(amount='30.00', submission_id='concession-1', **params)
        competing = request_adjustment(amount='10.00', submission_id='concession-2', **params)
        review_adjustment(adjustment.pk, approve=True, user=self.reviewer)
        self.assertEqual(adjustment.ledger_entry.request.category, ConcessionCategory.SIBLING)
        self.assertIsNone(adjustment.ledger_entry.payment)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.concession_amount, Decimal('30.00'))
        self.assertEqual(self.invoice.status, InvoiceStatus.PAID)
        with self.assertRaisesMessage(BusinessConflictError, 'outstanding invoice balance'):
            review_adjustment(competing.pk, approve=True, user=self.reviewer)
        with self.assertRaisesMessage(SchoolERPException, 'request and approval workflow'):
            FinanceService.adjust_invoice(self.invoice.pk, kind='concession', amount=10, reason='Bypass', user=self.reviewer)

    def test_non_cash_refund_requires_disbursement_reference(self):
        payment = self.pay('100.00', mode=PaymentMode.UPI, reference='RECEIVED-394')
        adjustment = self.refund(payment)
        with self.assertRaisesMessage(SchoolERPException, 'offline disbursement reference'):
            review_adjustment(adjustment.pk, approve=True, user=self.reviewer)
        review_adjustment(adjustment.pk, approve=True, user=self.reviewer, disbursement_reference='REFUNDED-442')
        self.assertEqual(FeeAdjustmentLedgerEntry.objects.get().disbursement_reference, 'REFUNDED-442')

    def test_approval_rolls_back_balance_and_posting_if_audit_fails(self):
        payment = self.pay('60.00')
        adjustment = self.refund(payment)
        with patch('apps.finance.adjustments.AuditService.log', side_effect=RuntimeError('audit failure')):
            with self.assertRaisesMessage(RuntimeError, 'audit failure'):
                review_adjustment(adjustment.pk, approve=True, user=self.reviewer)
        adjustment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(adjustment.status, AdjustmentStatus.PENDING)
        self.assertEqual(self.invoice.paid_amount, Decimal('60.00'))
        self.assertFalse(FeeAdjustmentLedgerEntry.objects.exists())

    def test_day_book_includes_posted_refunds_on_the_local_day(self):
        today = timezone.localdate()
        yesterday = today - timedelta(days=1)
        old_time = timezone.make_aware(datetime.combine(yesterday, time(23, 55)))
        posted_time = timezone.make_aware(datetime.combine(today, time(0, 5)))
        with patch('django.utils.timezone.now', return_value=old_time):
            payment = self.pay('100.00')
        adjustment = self.refund(payment)
        second = self.refund(payment, amount='12.00', submission_id='second')
        day_book = reverse('finance-day-book')
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(day_book).status_code, 403)
        grant(self.reviewer, 'finance.payment.view')
        self.assertNotContains(self.client.get(day_book, {'date': today.isoformat()}), payment.receipt_number)

        with patch('django.utils.timezone.now', return_value=posted_time):
            review_adjustment(adjustment.pk, approve=True, user=self.reviewer)
            review_adjustment(second.pk, approve=True, user=self.reviewer)
        collection_day = self.client.get(day_book, {'date': yesterday.isoformat()})
        self.assertContains(collection_day, '>₹100.00<')
        self.assertNotContains(collection_day, '>Refunded<')

        refund_day = self.client.get(day_book, {'date': today.isoformat(), 'q': payment.receipt_number, 'filter': 'CASH'})
        self.assertContains(refund_day, payment.receipt_number)
        self.assertContains(refund_day, '>Refunded<', count=2)
        self.assertContains(refund_day, '−₹40.00')
        self.assertContains(refund_day, '−₹12.00')
        self.assertNotContains(refund_day, '>₹100.00<')
        self.assertNotContains(
            self.client.get(day_book, {'date': today.isoformat(), 'filter': 'CHEQUE'}), payment.receipt_number,
        )


class ConcurrentFeeAdjustmentTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_refund_requests_cannot_over_reserve_receipt(self):
        invoice = make_invoice()
        requester = User.objects.create_user(username='cashier', email='cashier@example.test')
        grant(requester, 'finance.refund.request')
        payment = FinanceService.record_payment(invoice.pk, '60.00', PaymentMode.CASH, '', requester)
        ready = Barrier(2, timeout=10)

        def submit(submission_id):
            try:
                ready.wait()
                request_adjustment(
                    kind=AdjustmentKind.REFUND, invoice_id=invoice.pk, payment_id=payment.pk,
                    amount='40.00', reason='Duplicate fee', user=requester, submission_id=submission_id,
                )
                return True
            except BusinessConflictError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(submit, ('first', 'second'))), [True, False])
        self.assertEqual(FeeAdjustmentRequest.objects.count(), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_approval_retries_post_one_refund(self):
        invoice = make_invoice()
        requester = User.objects.create_user(username='cashier', email='cashier@example.test')
        reviewer = User.objects.create_user(username='reviewer', email='reviewer@example.test')
        grant(requester, 'finance.refund.request')
        grant(reviewer, 'finance.refund.approve')
        payment = FinanceService.record_payment(invoice.pk, '60.00', PaymentMode.CASH, '', requester)
        adjustment = request_adjustment(
            kind=AdjustmentKind.REFUND, invoice_id=invoice.pk, payment_id=payment.pk,
            amount='40.00', reason='Duplicate fee', user=requester, submission_id='first',
        )
        ready = Barrier(2, timeout=10)

        def approve():
            try:
                ready.wait()
                return review_adjustment(adjustment.pk, approve=True, user=reviewer).status
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(approve)
            second = pool.submit(approve)
            self.assertEqual([first.result(), second.result()], [AdjustmentStatus.APPROVED, AdjustmentStatus.APPROVED])
        self.assertEqual(FeeAdjustmentLedgerEntry.objects.count(), 1)
        invoice.refresh_from_db()
        self.assertEqual(invoice.paid_amount, Decimal('20.00'))
