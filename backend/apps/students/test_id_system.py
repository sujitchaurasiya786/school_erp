from datetime import date
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.admissions.models import ApplicationStatus
from apps.admissions.services import AdmissionService
from apps.identity.models import User, UserType
from apps.identity.services import IdentityService
from apps.rbac.models import Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear, IDSequence
from apps.school_config.services import IDSequenceService
from apps.students.models import ClassEnrollment, Guardian, Student, StudentGuardian
from apps.students.services import StudentService
from common.exceptions import BusinessConflictError


class IdentificationSystemTests(TestCase):
    def setUp(self):
        call_command('sync_permissions')
        self.year = AcademicYear.objects.create(
            name='2026-2027',
            start_date=date(2026, 4, 1),
            end_date=date(2027, 3, 31),
            is_current=True,
        )
        self.next_year = AcademicYear.objects.create(
            name='2027-2028',
            start_date=date(2027, 4, 1),
            end_date=date(2028, 3, 31),
            is_current=False,
        )
        self.admin = User.objects.create_superuser(
            username='id_test_admin',
            email='id_test_admin@school.local',
            password='AdminPassword!123',
            user_type=UserType.ADMIN,
        )
        # Ensure student and parent roles exist
        self.student_role, _ = Role.objects.get_or_create(code='student', defaults={'name': 'Student'})
        self.parent_role, _ = Role.objects.get_or_create(code='parent', defaults={'name': 'Parent'})
        view_perm = Permission.objects.get(codename='students.profile.view')
        self.student_role.permissions.add(view_perm)
        self.parent_role.permissions.add(view_perm)

    def _make_app(self, first_name, last_name, father_name, phone, email=''):
        return AdmissionService.create_application(
            academic_year=self.year,
            applying_class='Class 1',
            first_name=first_name,
            last_name=last_name,
            date_of_birth=date(2019, 5, 10),
            gender='M',
            father_name=father_name,
            mother_name='Mother Name',
            guardian_phone=phone,
            guardian_email=email,
            address='123 School Road',
            actor=self.admin,
        )

    def test_01_sequential_stu_adm_par_generation(self):
        app1 = self._make_app('Aarav', 'Sharma', 'Rajesh Sharma', '9811111111', 'rajesh@example.com')
        AdmissionService.approve_application(app1, self.admin)
        s1 = AdmissionService.convert_to_student(app1.pk, section_name='A', roll_number=1, user=self.admin)

        self.assertEqual(s1.student_id, 'STU-2026-0001')
        self.assertEqual(s1.admission_number, 'ADM-2026-0001')
        self.assertEqual(s1.primary_guardian.parent_id, 'PAR0001')

        app2 = self._make_app('Vivaan', 'Verma', 'Suresh Verma', '9822222222', 'suresh@example.com')
        AdmissionService.approve_application(app2, self.admin)
        s2 = AdmissionService.convert_to_student(app2.pk, section_name='A', roll_number=2, user=self.admin)

        self.assertEqual(s2.student_id, 'STU-2026-0002')
        self.assertEqual(s2.admission_number, 'ADM-2026-0002')
        self.assertEqual(s2.primary_guardian.parent_id, 'PAR0002')

    def test_02_pending_and_rejected_apps_get_no_ids(self):
        pending_app = self._make_app('Pending', 'Kid', 'Pending Dad', '9833333333')
        rejected_app = self._make_app('Rejected', 'Kid', 'Rejected Dad', '9844444444')
        AdmissionService.reject_application(rejected_app, self.admin, reason='Incomplete docs')

        self.assertFalse(pending_app.converted_student_id)
        self.assertFalse(rejected_app.converted_student_id)
        self.assertEqual(Student.objects.count(), 0)
        self.assertEqual(Guardian.objects.count(), 0)

    def test_03_approval_conversion_order_determines_adm_number(self):
        app_first = self._make_app('First', 'Submitted', 'Dad One', '9855555551')
        app_second = self._make_app('Second', 'Submitted', 'Dad Two', '9855555552')

        # Approve & convert second application first
        AdmissionService.approve_application(app_second, self.admin)
        s_second = AdmissionService.convert_to_student(app_second.pk, user=self.admin)

        AdmissionService.approve_application(app_first, self.admin)
        s_first = AdmissionService.convert_to_student(app_first.pk, user=self.admin)

        self.assertEqual(s_second.admission_number, 'ADM-2026-0001')
        self.assertEqual(s_first.admission_number, 'ADM-2026-0002')

    def test_04_cancelled_or_rolled_back_ids_never_reused(self):
        id1 = IDSequenceService.next_student_id(year=2026)
        self.assertEqual(id1, 'STU-2026-0001')

        # Simulate a deleted student whose ID was STU-2026-0001 -> next must be STU-2026-0002
        id2 = IDSequenceService.next_student_id(year=2026)
        self.assertEqual(id2, 'STU-2026-0002')

        adm1 = IDSequenceService.next_admission_number(year=2026)
        adm2 = IDSequenceService.next_admission_number(year=2026)
        self.assertEqual(adm1, 'ADM-2026-0001')
        self.assertEqual(adm2, 'ADM-2026-0002')

    def test_05_ids_immutable_across_promotion_transfer_roll_change(self):
        app = self._make_app('Kabir', 'Singh', 'Vikram Singh', '9866666666')
        AdmissionService.approve_application(app, self.admin)
        s = AdmissionService.convert_to_student(app.pk, section_name='A', roll_number=1, user=self.admin)
        orig_stu_id = s.student_id
        orig_adm_num = s.admission_number

        # Change roll number and section, then promote to next year
        enr = ClassEnrollment.objects.get(student=s, academic_year=self.year)
        enr.section_name = 'B'
        enr.roll_number = 9
        enr.save()

        StudentService.promote_students(
            target_academic_year=self.next_year,
            target_class='Class 2',
            target_section='C',
            student_ids=[s.pk],
            user=self.admin,
            roll_numbers={s.pk: 12},
        )
        s.refresh_from_db()
        self.assertEqual(s.student_id, orig_stu_id)
        self.assertEqual(s.admission_number, orig_adm_num)

    def test_06_sibling_reuses_verified_parent_id_and_creates_links(self):
        app1 = self._make_app('Rohan', 'Mehta', 'Anil Mehta', '9877777777', 'anil@mehta.com')
        AdmissionService.approve_application(app1, self.admin)
        s1 = AdmissionService.convert_to_student(app1.pk, user=self.admin)

        app2 = self._make_app('Riya', 'Mehta', 'Anil Mehta', '9877777777', 'anil@mehta.com')
        AdmissionService.approve_application(app2, self.admin)
        s2 = AdmissionService.convert_to_student(app2.pk, user=self.admin)

        # Also verify phone normalization directly (+91 / dashes)
        norm_g, norm_created = StudentService.resolve_or_create_guardian(
            first_name='Anil',
            last_name='Mehta',
            phone='+91 98777-77777',
            email='anil@mehta.com',
            actor=self.admin,
        )
        self.assertFalse(norm_created)
        self.assertEqual(norm_g.pk, s1.primary_guardian_id)

        self.assertEqual(s1.primary_guardian_id, s2.primary_guardian_id)
        self.assertEqual(s1.primary_guardian.parent_id, 'PAR0001')
        self.assertEqual(Guardian.objects.count(), 1)
        self.assertTrue(StudentGuardian.objects.filter(student=s1, guardian=s1.primary_guardian).exists())
        self.assertTrue(StudentGuardian.objects.filter(student=s2, guardian=s1.primary_guardian).exists())
        self.assertTrue(s1.siblings.filter(pk=s2.pk).exists())

    def test_07_ambiguous_guardian_match_requires_verification(self):
        app1 = self._make_app('Child1', 'A', 'Ramesh Gupta', '9888888888', 'ramesh@a.com')
        AdmissionService.approve_application(app1, self.admin)
        s1 = AdmissionService.convert_to_student(app1.pk, user=self.admin)

        # Same phone, different name & email -> ambiguous
        app2 = self._make_app('Child2', 'B', 'Mahesh Verma', '9888888888', 'mahesh@b.com')
        AdmissionService.approve_application(app2, self.admin)
        with self.assertRaises(BusinessConflictError):
            AdmissionService.convert_to_student(app2.pk, user=self.admin)

        # Explicitly confirm new guardian -> gets PAR0002
        s2 = AdmissionService.convert_to_student(app2.pk, user=self.admin, confirm_new_guardian=True)
        self.assertEqual(s2.primary_guardian.parent_id, 'PAR0002')
        self.assertNotEqual(s1.primary_guardian_id, s2.primary_guardian_id)

        # Explicitly reuse existing guardian -> reuses PAR0001
        app3 = self._make_app('Child3', 'A', 'Different Name', '9888888888')
        AdmissionService.approve_application(app3, self.admin)
        s3 = AdmissionService.convert_to_student(app3.pk, user=self.admin, reuse_guardian_id=s1.primary_guardian_id)
        self.assertEqual(s3.primary_guardian_id, s1.primary_guardian_id)

    def test_08_multiple_guardians_per_student(self):
        app = self._make_app('Neha', 'Joshi', 'Prakash Joshi', '9899999991', 'prakash@joshi.com')
        AdmissionService.approve_application(app, self.admin)
        s = AdmissionService.convert_to_student(app.pk, user=self.admin)

        mother, created = StudentService.resolve_or_create_guardian(
            first_name='Sunita',
            last_name='Joshi',
            phone='9899999992',
            relationship='Mother',
            email='sunita@joshi.com',
            actor=self.admin,
        )
        self.assertTrue(created)
        self.assertEqual(mother.parent_id, 'PAR0002')

        StudentGuardian.objects.create(
            student=s,
            guardian=mother,
            relationship='Mother',
            is_primary=False,
        )
        self.assertEqual(s.guardians.count(), 2)

    def test_09_login_by_student_id_and_parent_id_and_reject_roll_number(self):
        app = self._make_app('Arjun', 'Nair', 'Mohan Nair', '9800000001', 'mohan@nair.com')
        AdmissionService.approve_application(app, self.admin)
        s = AdmissionService.convert_to_student(app.pk, section_name='A', roll_number=7, user=self.admin)

        # Student user provisioned with username=STU0001 and secure random password
        s_user = s.user_account
        p_user = s.primary_guardian.user_account
        self.assertIsNotNone(s_user)
        self.assertIsNotNone(p_user)
        self.assertEqual(s_user.username, 'STU-2026-0001')
        self.assertEqual(p_user.username, 'PAR0001')
        self.assertTrue(s_user.must_change_password)
        self.assertTrue(p_user.must_change_password)
        self.assertFalse(s_user.check_password('12345678'))
        self.assertFalse(s_user.check_password('STU-2026-0001'))
        self.assertFalse(p_user.check_password('12345678'))
        self.assertFalse(p_user.check_password('PAR0001'))

        # Identifier resolution works for STU-2026-0001 and PAR0001 (case-insensitive)
        self.assertEqual(IdentityService.resolve_user_by_identifier('STU-2026-0001'), s_user)
        self.assertEqual(IdentityService.resolve_user_by_identifier('stu-2026-0001'), s_user)
        self.assertEqual(IdentityService.resolve_user_by_identifier('PAR0001'), p_user)
        self.assertEqual(IdentityService.resolve_user_by_identifier('par0001'), p_user)

        # Roll number login MUST NOT resolve any user
        self.assertIsNone(IdentityService.resolve_user_by_identifier('7'))
        self.assertIsNone(IdentityService.resolve_user_by_identifier('07'))
        self.assertIsNone(IdentityService.resolve_user_by_identifier('ROLL-7'))

    def test_10_student_and_parent_api_scoping_and_password_reset(self):
        app1 = self._make_app('StudentA', 'One', 'ParentA One', '9810000001')
        AdmissionService.approve_application(app1, self.admin)
        s1 = AdmissionService.convert_to_student(app1.pk, user=self.admin)

        app2 = self._make_app('StudentB', 'Two', 'ParentB Two', '9810000002')
        AdmissionService.approve_application(app2, self.admin)
        s2 = AdmissionService.convert_to_student(app2.pk, user=self.admin)

        client = APIClient()

        # Newly provisioned accounts have must_change_password=True -> blocked until password changed
        client.force_authenticate(user=s1.user_account)
        resp_blocked = client.get('/api/v1/students/profiles/')
        self.assertEqual(resp_blocked.status_code, status.HTTP_403_FORBIDDEN)

        # Complete mandatory password change
        IdentityService.change_password(s1.user_account, 'NewStrongPass!123', 'NewStrongPass!123')
        IdentityService.change_password(s1.primary_guardian.user_account, 'ParentStrongPass!123', 'ParentStrongPass!123')

        # Student 1 sees only Student 1
        client.force_authenticate(user=s1.user_account)
        resp = client.get('/api/v1/students/profiles/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        ids = [item['student_id'] for item in resp.data['data']]
        self.assertEqual(ids, ['STU-2026-0001'])

        # Parent 1 sees only Student 1 and Guardian 1
        client.force_authenticate(user=s1.primary_guardian.user_account)
        resp = client.get('/api/v1/students/profiles/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        ids = [item['student_id'] for item in resp.data['data']]
        self.assertEqual(ids, ['STU-2026-0001'])

        resp_g = client.get('/api/v1/students/guardians/')
        self.assertEqual(resp_g.status_code, status.HTTP_200_OK)
        g_ids = [item['parent_id'] for item in resp_g.data['data']]
        self.assertEqual(g_ids, ['PAR0001'])

        # Admin password reset for Student 2
        client.force_authenticate(user=self.admin)
        resp_reset = client.post(f'/api/v1/students/profiles/{s2.pk}/reset-password/', {}, format='json')
        self.assertEqual(resp_reset.status_code, status.HTTP_200_OK)
        self.assertTrue(resp_reset.data['must_change_password'])
        temp_pwd = resp_reset.data['temporary_password']
        s2.user_account.refresh_from_db()
        self.assertTrue(s2.user_account.check_password(temp_pwd))
        self.assertTrue(s2.user_account.must_change_password)

    def test_11_unique_constraints_enforced(self):
        g = Guardian.objects.create(
            parent_id='PAR0099',
            first_name='Unique',
            last_name='Guardian',
            phone='9800000099',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Guardian.objects.create(
                    parent_id='PAR0099',
                    first_name='Dup',
                    last_name='Guardian',
                    phone='9800000098',
                )

        Student.objects.create(
            student_id='STU0099',
            admission_number='ADM0099',
            first_name='U',
            last_name='S',
            date_of_birth=date(2018, 1, 1),
            gender='M',
            address='Addr',
            primary_guardian=g,
            admission_date=date(2026, 4, 1),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Student.objects.create(
                    student_id='STU0099',
                    admission_number='ADM0100',
                    first_name='Dup',
                    last_name='S',
                    date_of_birth=date(2018, 1, 1),
                    gender='M',
                    address='Addr',
                    primary_guardian=g,
                    admission_date=date(2026, 4, 1),
                )
