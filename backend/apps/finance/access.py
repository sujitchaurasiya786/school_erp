from django.db.models import Exists, OuterRef, Q

from apps.academics.models import SchoolClass, Section
from apps.identity.models import UserType
from apps.rbac.models import ScopeType, UserRoleAssignment
from apps.students.models import ClassEnrollment, Student


def finance_scopes(user, permission):
    if not user.is_authenticated or not user.is_active or user.must_change_password:
        return set()
    if user.is_superuser:
        return {(ScopeType.GLOBAL, '')}
    scopes = set(UserRoleAssignment.objects.filter(
        user=user, is_active=True, role__is_active=True,
        role__permissions__codename=permission, role__permissions__is_active=True,
    ).values_list('scope_type', 'scope_id'))
    if user.user_type in (UserType.PARENT, UserType.STUDENT):
        if scopes and permission in ('finance.invoice.view', 'finance.payment.view'):
            return {(ScopeType.OWN_ONLY, '')}
        return set()
    return scopes


def has_global_scope(scopes):
    return any(scope_type == ScopeType.GLOBAL for scope_type, _ in scopes)


def scope_ids(scopes, scope_type):
    return [
        int(scope_id) for kind, scope_id in scopes
        if kind == scope_type and scope_id and scope_id.isascii()
        and scope_id.isdecimal() and len(scope_id) <= 19
        and 0 < int(scope_id) <= 2**63 - 1
    ]


def filter_fee_structures(queryset, scopes):
    if has_global_scope(scopes):
        return queryset
    classes = SchoolClass.objects.filter(pk__in=scope_ids(scopes, ScopeType.CLASS))
    sections = Section.objects.filter(pk__in=scope_ids(scopes, ScopeType.SECTION))
    return queryset.filter(
        Q(class_name__in=classes.values('name'))
        | Q(class_name__in=sections.values('school_class__name'))
    )


def own_finance_students(user):
    if user.user_type == UserType.STUDENT:
        return Student.objects.filter(user_account=user)
    if user.user_type == UserType.PARENT:
        return Student.objects.filter(
            Q(primary_guardian__user_account=user, primary_guardian__is_active=True)
            | Q(secondary_guardian__user_account=user, secondary_guardian__is_active=True)
            | Q(guardian_links__guardian__user_account=user, guardian_links__guardian__is_active=True,
                guardian_links__is_active=True)
        )
    return Student.objects.none()


def filter_student_finance(queryset, scopes, *, user, student_field, year_field):
    if has_global_scope(scopes):
        return queryset
    if not scopes:
        return queryset.none()
    classes = SchoolClass.objects.filter(pk__in=scope_ids(scopes, ScopeType.CLASS))
    # Enrollment stores names only. A shared section name across streams cannot
    # identify which section a student belongs to.
    other_sections = Section.objects.filter(
        school_class_id=OuterRef('school_class_id'), name=OuterRef('name'),
    ).exclude(pk=OuterRef('pk'))
    sections = Section.objects.filter(
        pk__in=scope_ids(scopes, ScopeType.SECTION),
    ).filter(~Exists(other_sections))
    matching_sections = sections.filter(
        school_class__name=OuterRef('class_name'), name=OuterRef('section_name'),
    )
    enrollments = ClassEnrollment.objects.filter(
        student_id=OuterRef(student_field), academic_year_id=OuterRef(year_field),
    ).filter(Q(class_name__in=classes.values('name')) | Exists(matching_sections))
    allowed = Q(Exists(enrollments))
    if any(scope_type == ScopeType.OWN_ONLY for scope_type, _ in scopes):
        allowed |= Q(**{f'{student_field}__in': own_finance_students(user).values('pk')})
    return queryset.filter(allowed)
