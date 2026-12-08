from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import Subject
from apps.audit.models import AuditLog
from apps.examinations.models import Assessment, ExamTerm, ExamType, ResultStatus
from apps.identity.models import User
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import Guardian, Student


class ExamResultsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
        )
        cls.term = ExamTerm.objects.create(
            academic_year=cls.year, title='First term', exam_type=ExamType.UNIT_TEST,
            start_date=date(2026, 7, 1), end_date=date(2026, 7, 10),
        )
        cls.admin = User.objects.create_superuser(username='exam-admin', email='exam-admin@example.com')

    def setUp(self):
        self.api = APIClient()

    def sign_in_with_permission(self, codename, action, scope=ScopeType.GLOBAL):
        user = User.objects.create_user(username=codename, email=f'{codename}@example.com')
        role = Role.objects.create(code=codename, name=codename)
        role.permissions.add(Permission.objects.create(
            codename=codename, module='examinations', action=action, name=codename,
        ))
        assignment = UserRoleAssignment.objects.create(user=user, role=role, scope_type=scope)
        self.api.force_authenticate(user)
        return assignment

    def test_result_actions_require_separate_permissions_and_run_in_order(self):
        approve = reverse('exam-term-approve', args=[self.term.pk])
        publish = reverse('exam-term-publish', args=[self.term.pk])

        self.sign_in_with_permission('exams.marks.enter', 'add')
        self.assertEqual(self.api.post(approve).status_code, 403)
        self.assertEqual(self.api.post(publish).status_code, 403)

        self.sign_in_with_permission('exams.results.publish', 'approve')
        self.assertEqual(self.api.post(approve).status_code, 403)
        self.assertEqual(self.api.post(publish).status_code, 409)

        approval = self.sign_in_with_permission('exams.results.approve', 'approve', ScopeType.CLASS)
        self.assertEqual(self.api.post(approve).status_code, 403)
        approval.scope_type = ScopeType.GLOBAL
        approval.save(update_fields=['scope_type'])
        self.assertEqual(self.api.post(approve).data['term_status'], ResultStatus.APPROVED)
        self.assertEqual(self.api.post(publish).status_code, 403)

        self.api.force_authenticate(User.objects.get(username='exams.results.publish'))
        self.assertEqual(self.api.post(publish).data['term_status'], ResultStatus.PUBLISHED)
        self.assertEqual(self.api.post(publish).status_code, 200)
        self.api.force_authenticate(self.admin)
        self.assertEqual(self.api.post(approve).status_code, 409)
        self.term.refresh_from_db()
        self.assertEqual(self.term.status, ResultStatus.PUBLISHED)
        self.assertEqual(AuditLog.objects.filter(module='examinations', entity_id=str(self.term.pk)).count(), 2)

    def test_term_crud_cannot_set_result_status(self):
        self.api.force_authenticate(self.admin)
        response = self.api.post(reverse('exam-term-list'), {
            'academic_year': self.year.pk, 'title': 'Second term', 'exam_type': ExamType.ANNUAL,
            'start_date': '2027-03-01', 'end_date': '2027-03-05', 'status': ResultStatus.PUBLISHED,
        })
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['status'], ResultStatus.DRAFT)
        response = self.api.patch(reverse('exam-term-detail', args=[self.term.pk]), {
            'title': 'Revised first term', 'status': ResultStatus.PUBLISHED,
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], ResultStatus.DRAFT)
        self.assertEqual(response.data['title'], 'Revised first term')

    def test_mark_limits_and_absence_on_create_and_partial_update(self):
        self.api.force_authenticate(self.admin)
        assessment = Assessment.objects.create(
            term=self.term, class_name='Class 8', maximum_marks=Decimal('25.00'),
            subject=Subject.objects.create(code='MATH', name='Math'),
        )
        student = Student.objects.create(
            admission_number='EXAM-001', first_name='Test', last_name='Student',
            date_of_birth=date(2013, 1, 1), admission_date=self.year.start_date, gender='F',
            primary_guardian=Guardian.objects.create(first_name='Test', phone='9000000000'),
        )
        url = reverse('exam-mark-list')
        payload = {'assessment': assessment.pk, 'student': student.pk}
        for invalid_fields in (
            {'marks_obtained': '-0.01'}, {'marks_obtained': '25.01'},
            {'is_absent': True, 'is_exempt': True}, {'is_exempt': True, 'marks_obtained': '0.00'},
        ):
            with self.subTest(invalid_fields=invalid_fields):
                response = self.api.post(url, {**payload, **invalid_fields})
                self.assertEqual(response.status_code, 400, response.data)

        response = self.api.post(url, {**payload, 'marks_obtained': '25.00'})
        self.assertEqual(response.status_code, 201, response.data)
        detail = reverse('exam-mark-detail', args=[response.data['id']])
        self.assertEqual(self.api.patch(detail, {'is_absent': True}).status_code, 400)
        response = self.api.patch(detail, {'is_absent': True, 'marks_obtained': None}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['is_absent'])
        self.assertIsNone(response.data['marks_obtained'])
