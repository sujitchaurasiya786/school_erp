"""
Django Admin registration for the rbac app.
"""
from django.contrib import admin

from apps.rbac.models import Permission, Role, UserRoleAssignment


class ReadOnlyRBACAdmin(admin.ModelAdmin):
    """RBAC changes go through the audited ERP management workflow."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Permission)
class PermissionAdmin(ReadOnlyRBACAdmin):
    list_display = ("codename", "module", "action", "name", "is_active")
    list_filter = ("module", "action", "is_active")
    search_fields = ("codename", "name", "description")
    ordering = ("module", "action", "name")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Role)
class RoleAdmin(ReadOnlyRBACAdmin):
    list_display = ("name", "code", "is_system_role", "is_active", "created_at")
    list_filter = ("is_system_role", "is_active")
    search_fields = ("name", "code", "description")
    readonly_fields = ("created_at", "updated_at")
    filter_horizontal = ("permissions",)


@admin.register(UserRoleAssignment)
class UserRoleAssignmentAdmin(ReadOnlyRBACAdmin):
    list_display = ("user", "role", "scope_type", "scope_id", "is_active", "created_at")
    list_filter = ("scope_type", "is_active", "role")
    search_fields = ("user__username", "user__email", "role__name")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("user", "role")

