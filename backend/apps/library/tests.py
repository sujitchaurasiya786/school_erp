from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.identity.models import User
from apps.library.models import BookCatalog, BookCopy, BookCopyStatus, BookIssueRecord
from apps.library.services import issue_book
from apps.rbac.models import Permission, Role, UserRoleAssignment
from common.exceptions import SchoolERPException


class LibraryCirculationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.librarian = User.objects.create(username='librarian', email='librarian@example.com')
        cls.borrower = User.objects.create(username='borrower', email='borrower@example.com')
        cls.catalog_manager = User.objects.create(username='catalog-manager', email='catalog@example.com')
        for user, codename, action in (
            (cls.librarian, 'library.circulation.manage', 'change'),
            (cls.catalog_manager, 'library.catalog.manage', 'add'),
        ):
            permission = Permission.objects.create(module='library', action=action, codename=codename, name=codename)
            role = Role.objects.create(code=user.username, name=user.username)
            role.permissions.add(permission)
            UserRoleAssignment.objects.create(user=user, role=role)

        catalog = BookCatalog.objects.create(title='Growing Things', author='Author')
        cls.copy = BookCopy.objects.create(catalog=catalog, accession_number='BOOK-001')
        cls.due_date = timezone.localdate() + timedelta(days=14)

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(self.librarian)
        self.issue_url = reverse('book-issue-issue-book')
        self.issue_data = {
            'book_copy_id': self.copy.pk, 'borrower_id': self.borrower.pk, 'due_date': self.due_date.isoformat(),
        }

    def test_checkout_validates_relations_and_due_date_before_changing_status(self):
        for invalid in (
            {'borrower_id': 999999}, {'book_copy_id': 'invalid'}, {'due_date': 'invalid'},
            {'due_date': (timezone.localdate() - timedelta(days=1)).isoformat()},
        ):
            with self.subTest(invalid=invalid):
                response = self.api.post(self.issue_url, {**self.issue_data, **invalid}, format='json')
                self.assertEqual(response.status_code, 400, response.data)
                self.copy.refresh_from_db()
                self.assertEqual(self.copy.status, BookCopyStatus.AVAILABLE)
                self.assertFalse(BookIssueRecord.objects.exists())

    def test_named_and_standard_issue_routes_share_checkout_and_return_rules(self):
        list_url = reverse('book-issue-list')
        data = {'book_copy': self.copy.pk, 'borrower': self.borrower.pk, 'due_date': self.due_date.isoformat()}
        response = self.api.post(list_url, data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        record = BookIssueRecord.objects.get(pk=response.data['id'])
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, BookCopyStatus.ISSUED)
        self.assertEqual(self.api.post(self.issue_url, self.issue_data, format='json').status_code, 400)
        self.assertEqual(self.api.post(list_url, data, format='json').status_code, 400)

        detail_url = reverse('book-issue-detail', args=[record.pk])
        response = self.api.patch(detail_url, {'return_date': self.due_date.isoformat()}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        record.refresh_from_db()
        self.assertIsNone(record.return_date)

        return_url = reverse('book-issue-return-book', args=[record.pk])
        self.assertEqual(self.api.post(return_url).status_code, 200)
        self.assertEqual(self.api.post(return_url).status_code, 400)
        record.refresh_from_db()
        self.copy.refresh_from_db()
        self.assertEqual(record.return_date, timezone.localdate())
        self.assertEqual(self.copy.status, BookCopyStatus.AVAILABLE)
        self.assertEqual(self.api.post(self.issue_url, self.issue_data, format='json').status_code, 201)

    def test_checkout_and_return_rollback_on_copy_save_failure(self):
        with patch.object(BookCopy, 'save', side_effect=SchoolERPException('Update failed.')):
            response = self.api.post(self.issue_url, self.issue_data, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BookIssueRecord.objects.exists())

        response = self.api.post(self.issue_url, self.issue_data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return_url = reverse('book-issue-return-book', args=[response.data['id']])
        with patch.object(BookCopy, 'save', side_effect=SchoolERPException('Update failed.')):
            self.assertEqual(self.api.post(return_url).status_code, 400)
        self.assertIsNone(BookIssueRecord.objects.get().return_date)
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, BookCopyStatus.ISSUED)

    def test_copy_edit_cannot_make_an_open_loan_available(self):
        response = self.api.post(self.issue_url, self.issue_data, format='json')
        self.assertEqual(response.status_code, 201, response.data)

        copy_url = reverse('book-copy-detail', args=[self.copy.pk])
        response = self.api.patch(copy_url, {'status': BookCopyStatus.AVAILABLE}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, BookCopyStatus.ISSUED)

    def test_return_preserves_unavailable_copy_state(self):
        response = self.api.post(self.issue_url, self.issue_data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return_url = reverse('book-issue-return-book', args=[response.data['id']])
        copy_url = reverse('book-copy-detail', args=[self.copy.pk])

        response = self.api.patch(copy_url, {'status': BookCopyStatus.LOST}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.api.post(return_url).status_code, 200)
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.status, BookCopyStatus.LOST)
        self.assertFalse(self.copy.issue_history.filter(return_date__isnull=True).exists())

    def test_catalog_permission_cannot_issue_books(self):
        self.api.force_authenticate(self.catalog_manager)
        response = self.api.post(self.issue_url, self.issue_data, format='json')
        self.assertEqual(response.status_code, 403, response.data)


class ConcurrentLibraryCirculationTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_checkouts_leave_one_open_loan(self):
        catalog = BookCatalog.objects.create(title='Growing Things', author='Author')
        copy = BookCopy.objects.create(catalog=catalog, accession_number='BOOK-001')
        borrowers = [
            User.objects.create(username=f'reader-{index}', email=f'reader-{index}@example.com')
            for index in range(2)
        ]
        due_date = timezone.localdate() + timedelta(days=14)
        simultaneous_start = Barrier(2)

        def checkout(borrower):
            try:
                simultaneous_start.wait(timeout=10)
                issue_book(book_copy=copy, borrower=borrower, due_date=due_date)
                return True
            except SchoolERPException:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertCountEqual(executor.map(checkout, borrowers), [True, False])
        self.assertEqual(copy.issue_history.filter(return_date__isnull=True).count(), 1)
        copy.refresh_from_db()
        self.assertEqual(copy.status, BookCopyStatus.ISSUED)
