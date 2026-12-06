"""
Django Admin registration for the identity app.
"""
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from apps.identity.models import User
from apps.rbac.mutations import rbac_write, validate_account_change


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """
    Extends Django's built-in UserAdmin to include School ERP custom fields.
    """

    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "user_type",
        "is_active",
        "is_staff",
        "date_joined",
    )
    list_filter = ("user_type", "is_active", "is_staff", "is_superuser", "date_joined")
    search_fields = ("username", "email", "first_name", "last_name", "phone_number")
    ordering = ("-date_joined",)
    readonly_fields = ("date_joined", "last_login", "created_at", "updated_at")

    # Add custom fields to the user edit form fieldsets
    fieldsets = DjangoUserAdmin.fieldsets + (
        (
            "School ERP Profile",
            {
                "fields": (
                    "user_type",
                    "phone_number",
                    "avatar",
                    "must_change_password",
                )
            },
        ),
        (
            "Timestamps",
            {"fields": ("created_at", "updated_at"), "classes": ("collapse",)},
        ),
    )

    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        (
            "School ERP Profile",
            {
                "classes": ("wide",),
                "fields": ("email", "user_type", "phone_number", "must_change_password"),
            },
        ),
    )


    def has_change_permission(self, request, obj=None):
        if obj and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if not request.user.is_superuser:
            return (*fields, "is_superuser", "is_staff", "groups", "user_permissions")
        return fields

    @rbac_write()
    def save_model(self, request, obj, form, change):
        if change:
            previous = User.objects.get(pk=obj.pk)
            validate_account_change(
                request.user, previous, active=obj.is_active,
                password_change_required=obj.must_change_password, superuser=obj.is_superuser,
            )
        super().save_model(request, obj, form, change)

    @rbac_write()
    def delete_model(self, request, obj):
        validate_account_change(request.user, obj, active=False)
        super().delete_model(request, obj)

    @rbac_write()
    def delete_queryset(self, request, queryset):
        for user in queryset.order_by("pk"):
            self.delete_model(request, user)
