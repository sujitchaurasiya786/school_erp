"""Shared authorization for RBAC changes from the dashboard, API, and identity service."""
from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

from apps.rbac.models import ADMIN_ROLE_CODE, Permission, Role, ScopeType, UserRoleAssignment
from apps.rbac.services import RBACService

MEMBERSHIP_MANAGE = "users.membership.manage"
REQUIRED_ADMIN_PERMISSIONS = {
    "rbac.role.view", "rbac.role.manage", "rbac.role.change", "rbac.role.delete", MEMBERSHIP_MANAGE,
}
GLOBAL_ASSIGNMENT = Q(scope_type=ScopeType.GLOBAL) & (Q(scope_id="") | Q(scope_id__isnull=True))


@contextmanager
def rbac_write():
    """Serialize role and assignment changes using the membership permission row."""
    with transaction.atomic():
        list(Permission.objects.select_for_update().filter(
            codename=MEMBERSHIP_MANAGE,
        ).values_list("pk", flat=True))
        yield


def _check_actor(actor):
    if not actor or not actor.is_authenticated or not actor.is_active or actor.must_change_password:
        raise PermissionDenied("An active account with a changed password is required.")


def _check_manager_remaining(*, exclude_role=None, exclude_assignment=None, exclude_user=None):
    superusers = get_user_model().objects.filter(
        is_active=True, is_superuser=True, must_change_password=False,
    )
    if exclude_user is not None:
        superusers = superusers.exclude(pk=exclude_user.pk)
    if superusers.exists():
        return

    assignments = UserRoleAssignment.objects.filter(
        GLOBAL_ASSIGNMENT,
        is_active=True,
        user__is_active=True,
        user__must_change_password=False,
        role__is_active=True,
        role__permissions__codename=MEMBERSHIP_MANAGE,
        role__permissions__is_active=True,
    ).exclude(role__code=ADMIN_ROLE_CODE)
    if exclude_role is not None:
        assignments = assignments.exclude(role=exclude_role)
    if exclude_assignment is not None:
        assignments = assignments.exclude(pk=exclude_assignment.pk)
    if exclude_user is not None:
        assignments = assignments.exclude(user=exclude_user)
    if not assignments.exists():
        raise PermissionDenied("This change would remove the last active role manager.")


def validate_role_change(actor, action, *, role=None, code=None, permissions=None, active=True):
    _check_actor(actor)
    if not actor.is_superuser and not RBACService.has_permission(actor, f"rbac.role.{action}"):
        raise PermissionDenied("School-wide role management permission is required.")
    if role and role.is_system_role:
        if not actor.is_superuser:
            raise PermissionDenied("Only a System Administrator can edit protected roles.")
        if not active or action == "delete":
            raise PermissionDenied("Protected roles cannot be deactivated or deleted.")
    if code is not None:
        if code in {ADMIN_ROLE_CODE, "system-administrator"} and (not role or code != role.code):
            raise PermissionDenied("This role code is reserved for the administrator.")
        if role and role.is_system_role and code != role.code:
            raise PermissionDenied("A protected role's code cannot change.")

    current = set(role.permissions.filter(is_active=True).values_list("codename", flat=True)) if role else set()
    selected = current if permissions is None else {permission.codename for permission in permissions}
    if role and role.code == ADMIN_ROLE_CODE and (current & REQUIRED_ADMIN_PERMISSIONS) - selected:
        raise PermissionDenied("The System Administrator role must retain its role-management permissions.")
    if active and not actor.is_superuser:
        grants = selected if role is None or not role.is_active else selected - current
        if grants - RBACService.get_user_permissions(actor):
            raise PermissionDenied("You can only grant permissions you hold school-wide.")
    if role and role.is_active and MEMBERSHIP_MANAGE in current and (
        not active or action == "delete" or MEMBERSHIP_MANAGE not in selected
    ):
        if role.user_assignments.filter(
            GLOBAL_ASSIGNMENT, is_active=True, user__is_active=True, user__must_change_password=False,
        ).exists():
            _check_manager_remaining(exclude_role=role)


def normalize_scope(scope_type, scope_id):
    scope_id = str(scope_id or "").strip()
    if scope_type not in ScopeType.values:
        raise PermissionDenied("Choose a valid assignment scope.")
    if scope_type in {ScopeType.CLASS, ScopeType.SECTION, ScopeType.DEPARTMENT} and not scope_id:
        raise PermissionDenied("A class, section, or department scope requires an ID.")
    if scope_type == ScopeType.GLOBAL and scope_id:
        raise PermissionDenied("A school-wide assignment cannot have a scope ID.")
    return scope_id


def _check_delegation(actor, role, scope_type, scope_id):
    if actor.is_superuser:
        return
    if role.is_system_role:
        raise PermissionDenied("Only a System Administrator can change protected role assignments.")
    # An own-only assignment cannot authorize changes to anyone else's roles.
    held = RBACService.get_user_permissions(
        actor, scope_type=scope_type if scope_type != ScopeType.OWN_ONLY else ScopeType.GLOBAL,
        scope_id=scope_id,
    )
    required = set(role.permissions.filter(is_active=True).values_list("codename", flat=True))
    if MEMBERSHIP_MANAGE not in held or required - held:
        raise PermissionDenied("You can only delegate permissions you hold in the requested scope.")


def validate_assignment_change(actor, *, user, role, scope_type, scope_id, active=True, previous=None):
    _check_actor(actor)
    scope_id = normalize_scope(scope_type, scope_id)
    try:
        user.refresh_from_db()
        role.refresh_from_db()
    except (get_user_model().DoesNotExist, Role.DoesNotExist) as exc:
        raise PermissionDenied("The selected user or role no longer exists.") from exc
    if scope_type == ScopeType.OWN_ONLY and scope_id not in {"", str(user.pk)}:
        raise PermissionDenied("An own-only scope must belong to the assigned user.")
    _check_delegation(actor, role, scope_type, scope_id)
    if active and (not user.is_active or not role.is_active):
        raise PermissionDenied("The user and role must be active.")
    if active and role.code == ADMIN_ROLE_CODE and not user.is_superuser:
        raise PermissionDenied("The System Administrator role requires a superuser account.")

    if previous:
        _check_delegation(actor, previous.role, previous.scope_type, previous.scope_id)
        was_manager = (
            previous.is_active and previous.scope_type == ScopeType.GLOBAL and not previous.scope_id
            and previous.user.is_active and not previous.user.must_change_password
            and previous.role.is_active and previous.role.code != ADMIN_ROLE_CODE
            and previous.role.has_permission(MEMBERSHIP_MANAGE)
        )
        remains_manager = (
            active and scope_type == ScopeType.GLOBAL and user.is_active
            and not user.must_change_password and role.code != ADMIN_ROLE_CODE
            and role.has_permission(MEMBERSHIP_MANAGE)
        )
        if was_manager and not remains_manager:
            _check_manager_remaining(exclude_assignment=previous)
    return scope_id


def validate_account_change(actor, user, *, active=True, password_change_required=False, superuser=None):
    """Protect administrator accounts and preserve a usable RBAC manager on account changes."""
    _check_actor(actor)
    superuser = user.is_superuser if superuser is None else superuser
    if (user.is_superuser or superuser) and not actor.is_superuser:
        raise PermissionDenied("Only a System Administrator can change administrator accounts.")
    if not user.is_active or user.must_change_password:
        return

    manages_roles = user.role_assignments.filter(
        GLOBAL_ASSIGNMENT, is_active=True, role__is_active=True,
        role__permissions__codename=MEMBERSHIP_MANAGE, role__permissions__is_active=True,
    ).exclude(role__code=ADMIN_ROLE_CODE).exists()
    was_manager = user.is_superuser or manages_roles
    remains_manager = active and not password_change_required and (superuser or manages_roles)
    if was_manager and not remains_manager:
        _check_manager_remaining(exclude_user=user)
