from rest_framework import serializers
from accounts.models import Membership, TenantAPIKey, TenantInvitation, User
from core.models import Tenant


class TenantSummarySerializer(serializers.ModelSerializer):
    brand_colors = serializers.DictField(required=False)
    logo_url = serializers.CharField(required=False, allow_blank=True)
    icon_url = serializers.CharField(required=False, allow_blank=True)
    primary_color = serializers.CharField(required=False, allow_blank=True)
    gym_id = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Tenant
        fields = [
            "id",
            "name",
            "slug",
            "timezone",
            "is_active",
            "deactivated_at",
            "grace_period_ends_at",
            "deactivation_reason",
            "marketer_can_view_all_contacts",
            "notify_admins_on_new_lead",
            "assignment_mode",
            "assignment_strategy",
            "handoff_add_interested_tag",
            "settings",
            "brand_colors",
            "logo_url",
            "icon_url",
            "primary_color",
            "gym_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "created_at", "updated_at", "deactivated_at", "grace_period_ends_at", "deactivation_reason"]

    def to_representation(self, instance: Tenant) -> dict:
        data = super().to_representation(instance)
        settings_dict = instance.settings or {}
        if not isinstance(settings_dict, dict):
            settings_dict = {}

        raw_branding = settings_dict.get("branding")
        raw_colors = settings_dict.get("brand_colors")
        source_brand = raw_colors if isinstance(raw_colors, dict) else (
            raw_branding if isinstance(raw_branding, dict) else {}
        )
        color_keys = (
            "primary",
            "primary_color",
            "secondary",
            "secondary_color",
            "accent",
            "accent_color",
            "background",
            "background_color",
            "text",
            "text_color",
        )
        merged_brand: dict = {}
        if isinstance(source_brand.get("branding"), dict):
            merged_brand.update(source_brand["branding"])
        if isinstance(source_brand.get("colors"), dict):
            merged_brand.update(source_brand["colors"])
        merged_brand.update(source_brand)
        branding = {
            k: v.strip()
            for k, v in merged_brand.items()
            if k in color_keys and isinstance(v, str) and v.strip()
        }

        data["brand_colors"] = branding
        data["logo_url"] = (
            settings_dict.get("logo_url")
            or settings_dict.get("logo")
            or source_brand.get("logo_url")
            or source_brand.get("logo")
            or ""
        )
        data["icon_url"] = (
            settings_dict.get("icon_url")
            or settings_dict.get("icon")
            or source_brand.get("icon_url")
            or source_brand.get("icon")
            or ""
        )
        data["primary_color"] = (
            branding.get("primary")
            or branding.get("primary_color")
            or settings_dict.get("primary_color")
            or ""
        )
        branding_tenant_id = raw_branding.get("tenant_id") if isinstance(raw_branding, dict) else ""
        data["gym_id"] = (
            settings_dict.get("gym_id")
            or settings_dict.get("external_gym_id")
            or settings_dict.get("fitverx_gym_id")
            or branding_tenant_id
            or ""
        )
        return data

    def to_internal_value(self, data: dict) -> dict:
        validated = super().to_internal_value(data)
        settings_dict = dict(validated.get("settings") or {})

        brand_colors = data.get("brand_colors")
        if brand_colors is not None and isinstance(brand_colors, dict):
            settings_dict["brand_colors"] = brand_colors

        logo_url = data.get("logo_url")
        if logo_url is not None:
            settings_dict["logo_url"] = str(logo_url).strip()

        icon_url = data.get("icon_url")
        if icon_url is not None:
            settings_dict["icon_url"] = str(icon_url).strip()

        primary_color = data.get("primary_color")
        if primary_color is not None:
            settings_dict["primary_color"] = str(primary_color).strip()

        gym_id = data.get("gym_id")
        if gym_id is not None:
            settings_dict["gym_id"] = str(gym_id).strip()

        if settings_dict:
            validated["settings"] = settings_dict

        return validated


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone",
            "is_active",
            "email_verified",
            "email_verified_at",
            "email_notifications_enabled",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "email", "full_name", "is_active", "email_verified", "email_verified_at", "created_at", "updated_at"]


class MembershipSummarySerializer(serializers.ModelSerializer):
    tenant = TenantSummarySerializer(read_only=True)

    class Meta:
        model = Membership
        fields = [
            "id",
            "tenant",
            "role",
            "is_active",
            "is_available",
            "email_notifications_enabled",
            "last_assigned_at",
            "created_at",
        ]
        read_only_fields = fields


class TeamMemberSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)

    class Meta:
        model = Membership
        fields = [
            "id",
            "tenant_id",
            "user",
            "email",
            "first_name",
            "last_name",
            "phone",
            "role",
            "is_active",
            "is_available",
            "email_notifications_enabled",
            "notification_preferences",
            "last_assigned_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "tenant_id",
            "user",
            "email",
            "first_name",
            "last_name",
            "phone",
            "last_assigned_at",
            "created_at",
            "updated_at",
        ]


class RegisterTenantOwnerSerializer(serializers.Serializer):
    tenant_name = serializers.CharField(max_length=255)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    timezone = serializers.CharField(max_length=64, required=False, default="UTC")


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)


class AddTeamMemberSerializer(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Membership.Role.choices, default=Membership.Role.MARKETER)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, min_length=8)
    is_available = serializers.BooleanField(required=False, default=True)
    email_notifications_enabled = serializers.BooleanField(required=False, default=True)


class UpdateTeamMemberSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Membership.Role.choices, required=False)
    is_active = serializers.BooleanField(required=False)
    is_available = serializers.BooleanField(required=False)
    email_notifications_enabled = serializers.BooleanField(required=False)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True)


class RoleChangeSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Membership.Role.choices)


class AvailabilityToggleSerializer(serializers.Serializer):
    is_available = serializers.BooleanField()


class TenantAPIKeySerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantAPIKey
        fields = [
            "id",
            "name",
            "key_id",
            "scopes",
            "is_active",
            "last_used_at",
            "revoked_at",
            "created_at",
        ]
        read_only_fields = ["id", "key_id", "last_used_at", "revoked_at", "created_at"]


class CreateTenantAPIKeySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=TenantAPIKey.Scope.choices),
        required=False,
        allow_empty=False,
    )


class RotateTenantAPIKeySerializer(serializers.Serializer):
    grace_period_seconds = serializers.IntegerField(min_value=0, max_value=604800, required=False, default=0)
    grace_period_minutes = serializers.IntegerField(min_value=0, max_value=10080, required=False, default=0)
    name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=TenantAPIKey.Scope.choices),
        required=False,
        allow_empty=False,
    )


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class ResendVerificationSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True)


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class ResetPasswordSerializer(serializers.Serializer):
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, min_length=8)


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class TenantInvitationSerializer(serializers.ModelSerializer):
    tenant_id = serializers.UUIDField(source="tenant.id", read_only=True)
    invited_by_email = serializers.EmailField(source="invited_by.email", read_only=True, default=None)

    class Meta:
        model = TenantInvitation
        fields = [
            "id",
            "tenant_id",
            "email",
            "role",
            "status",
            "expires_at",
            "accepted_at",
            "invited_by_email",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class CreateTenantInvitationSerializer(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Membership.Role.choices, default=Membership.Role.MARKETER)


class AcceptInvitationSerializer(serializers.Serializer):
    token = serializers.CharField()
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, min_length=8)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")


class OnboardingItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    description = serializers.CharField()
    status = serializers.CharField()
    completed = serializers.BooleanField()
    frontend_route = serializers.CharField()
    details = serializers.DictField(required=False)


class OnboardingStatusSerializer(serializers.Serializer):
    progress_percentage = serializers.IntegerField()
    completed_count = serializers.IntegerField()
    total_count = serializers.IntegerField()
    items = OnboardingItemSerializer(many=True)


class ChangeEmailRequestSerializer(serializers.Serializer):
    new_email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class VerifyChangeEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class SwitchTenantSerializer(serializers.Serializer):
    tenant_id = serializers.UUIDField()


class UserTenantMembershipSerializer(serializers.Serializer):
    tenant_id = serializers.UUIDField()
    tenant_name = serializers.CharField()
    slug = serializers.CharField()
    role = serializers.CharField()
    is_active = serializers.BooleanField()
    is_available = serializers.BooleanField()
    deactivated_at = serializers.DateTimeField(allow_null=True)
    grace_period_ends_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()


class TransferOwnershipSerializer(serializers.Serializer):
    target_membership_id = serializers.UUIDField()


class DeactivateTenantSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    grace_period_days = serializers.IntegerField(default=14, min_value=1, max_value=60)
