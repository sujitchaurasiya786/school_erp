from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from apps.identity.models import User


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.ReadOnlyField()
    password = serializers.CharField(write_only=True, required=False)
    role_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    scope_type = serializers.CharField(write_only=True, required=False, default="GLOBAL")
    scope_id = serializers.CharField(write_only=True, required=False, default="", allow_blank=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "password",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "user_type",
            "is_active",
            "must_change_password",
            "date_joined",
            "avatar",
            "role_id",
            "scope_type",
            "scope_id",
        ]
        read_only_fields = ["id", "date_joined"]
        extra_kwargs = {
            "password": {"write_only": True},
        }

    def to_internal_value(self, data):
        if self.instance is None and "is_active" not in data:
            data = data.copy()
            data["is_active"] = True
        return super().to_internal_value(data)

    def create(self, validated_data):
        from apps.identity.services import IdentityService

        role_id = validated_data.pop("role_id", None)
        scope_type = validated_data.pop("scope_type", "GLOBAL")
        scope_id = validated_data.pop("scope_id", "")
        password = validated_data.pop("password", None)

        request = self.context.get("request")
        actor = getattr(request, "user", None) if request else None

        user = IdentityService.create_user(
            username=validated_data.pop("username"),
            email=validated_data.pop("email"),
            actor=actor,
            password=password,
            role=role_id,
            scope_type=scope_type,
            scope_id=scope_id,
            request=request,
            **validated_data,
        )
        return user

    def update(self, instance, validated_data):
        # Editing user profile must not inadvertently reset password or change must_change_password
        validated_data.pop("role_id", None)
        validated_data.pop("scope_type", None)
        validated_data.pop("scope_id", None)
        password = validated_data.pop("password", None)

        user = super().update(instance, validated_data)
        if password:
            user.set_password(password)
            user.save(update_fields=["password", "updated_at"])
        return user


class UserProfileSerializer(serializers.ModelSerializer):
    """
    Serializer for the authenticated user's own profile view/edit.
    Username and email are read-only to prevent accidental changes.
    """

    full_name = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone_number",
            "user_type",
            "must_change_password",
            "avatar",
        ]
        read_only_fields = ["id", "username", "email", "user_type", "must_change_password"]


class PasswordChangeSerializer(serializers.Serializer):
    """
    Validates a password-change request.
    Verifies the current password before accepting the new one.
    """

    current_password = serializers.CharField(write_only=True, required=True)
    new_password = serializers.CharField(write_only=True, required=True)
    confirm_password = serializers.CharField(write_only=True, required=False)

    def validate_current_password(self, value):
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        user = self.context["request"].user
        # Run Django's full password validator suite (min length, common, etc.)
        validate_password(value, user=user)
        return value

    def validate(self, data):
        if data.get("current_password") == data.get("new_password"):
            raise serializers.ValidationError(
                {"new_password": "New password must differ from the current password."}
            )
        if "confirm_password" in data and data.get("new_password") != data.get("confirm_password"):
            raise serializers.ValidationError(
                {"confirm_password": "New password and confirmation password do not match."}
            )
        return data
