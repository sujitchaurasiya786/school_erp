from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.academics.models import SchoolClass, Section, Stream
from apps.admissions.models import AdmissionApplication, ApplicationDocument
from apps.identity.models import User, UserType
from apps.rbac.models import ActionCode, Permission, Role, ScopeType, UserRoleAssignment
from apps.school_config.models import AcademicYear
from apps.students.models import ClassEnrollment, Guardian, Student, StudentDocument, StudentGuardian


class PrivateMediaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.year = AcademicYear.objects.create(
            name='2026-2027', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True
        )
        cls.class_one = SchoolClass.objects.create(name='Class 11', code='CL-11')
        cls.class_two = SchoolClass.objects.create(name='Class 2', code='CL-2')
        cls.section = Section.objects.create(school_class=cls.class_one, name='A', stream=Stream.SCIENCE)
        cls.staff = User.objects.create_user(username='staff', email='staff@example.test')
        cls.parent = User.objects.create_user(
            username='parent', email='parent@example.test', user_type=UserType.PARENT
        )
        cls.guardian = Guardian.objects.create(first_name='Mira', user_account=cls.parent)
        primary = Guardian.objects.create(first_name='Asha')
        cls.ward = cls.create_student('1', primary, cls.class_one)
        cls.other_student = cls.create_student('2', primary, cls.class_two)
        cls.application = AdmissionApplication.objects.create(
            application_number='APP-2026-0001', academic_year=cls.year, applying_class=cls.class_one.name,
            first_name='Anaya', last_name='Rao', date_of_birth=date(2020, 3, 10), gender='F',
            student_photo='admission_photos/2026/anaya.png',
        )
        cls.application_document = ApplicationDocument.objects.create(
            application=cls.application, doc_type='Birth Certificate',
            document_file='admission_documents/2026/anaya.pdf',
        )

    @classmethod
    def create_student(cls, number, primary, school_class):
        student = Student.objects.create(
            admission_number=f'ADM-2026-{number}', first_name='Student', last_name=number,
            date_of_birth=date(2020, 1, 1), admission_date=date(2026, 4, 1),
            gender='F', primary_guardian=primary, photo=f'student_photos/2026/{number}.png',
        )
        StudentDocument.objects.create(
            student=student, doc_type='Birth Certificate', document_file=f'student_documents/2026/{number}.pdf'
        )
        ClassEnrollment.objects.create(
            student=student, academic_year=cls.year, class_name=school_class.name, section_name='A'
        )
        return student

    def setUp(self):
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.media_root = Path(temporary_directory.name)
        settings_override = override_settings(MEDIA_ROOT=self.media_root)
        settings_override.enable()
        self.addCleanup(settings_override.disable)

    def grant_view(self, user, codename, scope_type=ScopeType.GLOBAL, scope_id=''):
        permission, _ = Permission.objects.get_or_create(codename=codename, defaults={
            'name': codename, 'module': codename.split('.')[0], 'action': ActionCode.VIEW,
        })
        role = Role.objects.create(code=f'media-{permission.pk}', name=f'Media {codename}')
        role.permissions.add(permission)
        return UserRoleAssignment.objects.create(user=user, role=role, scope_type=scope_type, scope_id=scope_id)

    def request_file(self, name):
        file_path = self.media_root / name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b'test media')
        response = self.client.get(reverse('private-media', kwargs={'file_path': name}))
        if response.streaming:
            self.assertEqual(b''.join(response.streaming_content), b'test media')
        return response

    def test_guardian_secondary_and_active_link_access(self):
        self.ward.secondary_guardian = self.guardian
        self.ward.save(update_fields=['secondary_guardian'])
        self.grant_view(self.parent, 'students.profile.view')
        self.client.force_login(self.parent)
        self.assertEqual(self.request_file(self.ward.photo.name).status_code, 200)
        self.assertEqual(self.request_file(self.other_student.photo.name).status_code, 403)

        self.ward.secondary_guardian = None
        self.ward.save(update_fields=['secondary_guardian'])
        link = StudentGuardian.objects.create(guardian=self.guardian, student=self.ward)
        document = self.ward.documents.get().document_file.name
        self.assertEqual(self.request_file(document).status_code, 200)
        link.is_active = False
        link.save(update_fields=['is_active'])
        self.assertEqual(self.request_file(document).status_code, 403)

    def test_section_student_permission_is_limited_to_matching_enrollment(self):
        self.grant_view(self.staff, 'students.profile.view', ScopeType.SECTION, str(self.section.pk))
        self.client.force_login(self.staff)
        self.assertEqual(self.request_file(self.ward.documents.get().document_file.name).status_code, 200)
        self.assertEqual(self.request_file(self.other_student.documents.get().document_file.name).status_code, 403)

    def test_attendance_role_can_view_scoped_photo_and_cannot_view_student_document(self):
        self.grant_view(self.staff, 'attendance.record.view', ScopeType.SECTION, str(self.section.pk))
        self.client.force_login(self.staff)
        self.assertEqual(self.request_file(self.ward.photo.name).status_code, 200)
        self.assertEqual(self.request_file(self.other_student.photo.name).status_code, 403)
        self.assertEqual(self.request_file(self.ward.documents.get().document_file.name).status_code, 403)

        Section.objects.create(school_class=self.class_one, name='A', stream=Stream.COMMERCE)
        self.assertEqual(self.request_file(self.ward.photo.name).status_code, 403)

    def test_admission_class_grant_and_converted_student_photo(self):
        grant = self.grant_view(self.staff, 'admissions.application.view', ScopeType.CLASS, str(self.class_two.pk))
        self.client.force_login(self.staff)
        document = self.application_document.document_file.name
        self.assertEqual(self.request_file(document).status_code, 403)

        grant.scope_id = str(self.class_one.pk)
        grant.save(update_fields=['scope_id'])
        self.assertEqual(self.request_file(document).status_code, 200)
        grant.scope_type = ScopeType.SECTION
        grant.scope_id = str(self.section.pk)
        grant.save(update_fields=['scope_type', 'scope_id'])
        self.assertEqual(self.request_file(document).status_code, 403)

        self.ward.primary_guardian = self.guardian
        self.ward.photo = self.application.student_photo.name
        self.ward.save(update_fields=['primary_guardian', 'photo'])
        self.client.force_login(self.parent)
        self.assertEqual(self.request_file(self.ward.photo.name).status_code, 200)
        self.assertEqual(self.request_file(document).status_code, 403)

    def test_private_files_require_completed_password_change(self):
        self.grant_view(self.staff, 'students.profile.view')
        self.staff.must_change_password = True
        self.staff.save(update_fields=['must_change_password'])
        self.client.force_login(self.staff)
        self.assertEqual(self.request_file(self.ward.photo.name).status_code, 403)
        self.assertEqual(self.request_file('school_assets/logo.png').status_code, 200)
