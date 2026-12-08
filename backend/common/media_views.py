from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, Http404

from apps.academics.models import SchoolClass, Section
from apps.admissions.models import AdmissionApplication
from apps.identity.models import UserType
from apps.rbac.models import ScopeType, UserRoleAssignment
from apps.students.models import Student


STUDENT_VIEW = 'students.profile.view'
ATTENDANCE_VIEW = 'attendance.record.view'
ADMISSION_VIEW = 'admissions.application.view'


def _has_media_permission(user, permissions, class_name=None, section_name=None):
    scope = Q(scope_type=ScopeType.GLOBAL)
    if class_name:
        school_class = SchoolClass.objects.filter(name__iexact=class_name).first()
        class_ids = [class_name]
        if school_class:
            class_ids.append(str(school_class.pk))
        scope |= Q(scope_type=ScopeType.CLASS, scope_id__in=class_ids)

        if section_name and school_class:
            # Enrollments store names only. A name shared by streams cannot identify a section.
            sections = list(Section.objects.filter(
                school_class=school_class, name__iexact=section_name
            ).values_list('pk', 'class_teacher_id')[:2])
            if len(sections) == 1:
                section_id, class_teacher_id = sections[0]
                scope |= Q(
                    scope_type=ScopeType.SECTION,
                    scope_id__in=[str(section_id), f'{class_name}-{section_name}'],
                )
                if user.pk == class_teacher_id and ATTENDANCE_VIEW in permissions:
                    scope |= Q(scope_type=ScopeType.OWN_ONLY, role__permissions__codename=ATTENDANCE_VIEW)

    return UserRoleAssignment.objects.filter(
        scope, user=user, is_active=True, role__is_active=True,
        role__permissions__is_active=True, role__permissions__codename__in=permissions,
    ).exists()


def _can_view_student_file(user, path, is_photo):
    if is_photo:
        students = Student.objects.filter(photo=path)
    else:
        students = Student.objects.filter(documents__document_file=path)

    if user.user_type == UserType.STUDENT:
        return students.filter(user_account=user).exists()
    if user.user_type == UserType.PARENT:
        return students.filter(
            Q(primary_guardian__user_account=user, primary_guardian__is_active=True)
            | Q(secondary_guardian__user_account=user, secondary_guardian__is_active=True)
            | Q(guardian_links__guardian__user_account=user, guardian_links__guardian__is_active=True,
                guardian_links__is_active=True)
        ).exists()

    permissions = [STUDENT_VIEW, ATTENDANCE_VIEW] if is_photo else [STUDENT_VIEW]
    for student in students:
        enrollment = student.current_enrollment
        if _has_media_permission(
            user, permissions,
            enrollment.class_name if enrollment else None,
            enrollment.section_name if enrollment else None,
        ):
            return True
    return False


def _can_view_admission_file(user, path, is_photo):
    if user.user_type in (UserType.STUDENT, UserType.PARENT):
        return False

    lookup = 'student_photo' if is_photo else 'documents__document_file'
    class_names = AdmissionApplication.objects.filter(**{lookup: path}).values_list('applying_class', flat=True)
    return any(_has_media_permission(user, [ADMISSION_VIEW], class_name) for class_name in class_names)


@login_required(login_url='login')
def serve_private_media(request, file_path):
    """Serve uploaded media only when the user can view the associated record."""
    try:
        media_root = Path(settings.MEDIA_ROOT).resolve()
        full_path = (media_root / file_path).resolve()
        path = full_path.relative_to(media_root).as_posix()
    except (OSError, RuntimeError, ValueError) as exc:
        raise Http404("Invalid media path.") from exc

    directory = path.split('/', 1)[0]
    user = request.user
    if directory not in ('avatars', 'school_assets'):
        if not user.is_active or user.must_change_password:
            raise PermissionDenied("You do not have permission to access this file.")
        if not user.is_superuser:
            can_view = False
            if directory in ('student_documents', 'student_photos', 'admission_photos'):
                can_view = _can_view_student_file(user, path, directory != 'student_documents')
            if not can_view and directory in ('admission_documents', 'admission_photos'):
                can_view = _can_view_admission_file(user, path, directory == 'admission_photos')
            if not can_view:
                raise PermissionDenied("You do not have permission to access this file.")

    try:
        return FileResponse(full_path.open('rb'))
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as exc:
        raise Http404("File not found.") from exc
