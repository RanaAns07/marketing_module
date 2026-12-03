from rest_framework import serializers
from core.serializers import TenantScopedSerializer
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)


class WaitlistSerializer(TenantScopedSerializer):
    registrations_count = serializers.IntegerField(read_only=True, default=0)
    active_subscribers_count = serializers.IntegerField(read_only=True, default=0)
    default_tag_ids = serializers.PrimaryKeyRelatedField(
        source="default_tags",
        many=True,
        read_only=True,
    )

    class Meta:
        model = Waitlist
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "modality_id",
            "modality_name",
            "modality_availability",
            "status",
            "launch_date",
            "is_active",
            "extra_fields_schema",
            "email_settings",
            "default_tag_ids",
            "registrations_count",
            "active_subscribers_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class WaitlistCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField(max_length=150, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    modality_id = serializers.CharField(max_length=150)
    modality_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    modality_availability = serializers.ChoiceField(
        choices=Waitlist.ModalityAvailability.choices,
        required=False,
        default=Waitlist.ModalityAvailability.COMING_SOON,
    )
    status = serializers.ChoiceField(
        choices=Waitlist.Status.choices,
        required=False,
        default=Waitlist.Status.OPEN,
    )
    launch_date = serializers.DateTimeField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False, default=True)
    extra_fields_schema = serializers.ListField(required=False, default=list)
    email_settings = serializers.DictField(required=False, default=dict)
    default_tag_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class WaitlistUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    slug = serializers.SlugField(max_length=150, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    modality_id = serializers.CharField(max_length=150, required=False)
    modality_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    modality_availability = serializers.ChoiceField(
        choices=Waitlist.ModalityAvailability.choices,
        required=False,
    )
    status = serializers.ChoiceField(choices=Waitlist.Status.choices, required=False)
    launch_date = serializers.DateTimeField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)
    extra_fields_schema = serializers.ListField(required=False)
    email_settings = serializers.DictField(required=False)
    default_tag_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class WaitlistRegistrationSerializer(TenantScopedSerializer):
    waitlist_name = serializers.CharField(source="waitlist.name", read_only=True)
    waitlist_slug = serializers.CharField(source="waitlist.slug", read_only=True)

    class Meta:
        model = WaitlistRegistration
        fields = [
            "id",
            "waitlist",
            "waitlist_name",
            "waitlist_slug",
            "contact",
            "email",
            "name",
            "phone",
            "modality_id",
            "additional_data",
            "marketing_consent",
            "consent_recorded_at",
            "status",
            "source",
            "source_url",
            "utm_data",
            "registered_at",
            "notified_at",
            "converted_at",
            "unsubscribed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "waitlist",
            "contact",
            "email",
            "modality_id",
            "registered_at",
            "notified_at",
            "converted_at",
            "unsubscribed_at",
            "created_at",
            "updated_at",
        ]


class WaitlistRegistrationStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=WaitlistRegistration.Status.choices)


class WaitlistNotificationScheduleSerializer(TenantScopedSerializer):
    class Meta:
        model = WaitlistNotificationSchedule
        fields = [
            "id",
            "waitlist",
            "notification_type",
            "template",
            "subject",
            "body",
            "scheduled_for",
            "status",
            "require_marketing_consent",
            "total_recipients",
            "sent_count",
            "failed_count",
            "skipped_count",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "waitlist",
            "status",
            "total_recipients",
            "sent_count",
            "failed_count",
            "skipped_count",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        ]


class WaitlistNotificationScheduleCreateSerializer(serializers.Serializer):
    notification_type = serializers.ChoiceField(
        choices=WaitlistNotificationSchedule.NotificationType.choices,
        required=False,
        default=WaitlistNotificationSchedule.NotificationType.SCHEDULED_UPDATE,
    )
    template_id = serializers.UUIDField(required=False, allow_null=True)
    subject = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    body = serializers.CharField(required=False, allow_blank=True, default="")
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)
    require_marketing_consent = serializers.BooleanField(required=False, default=True)


class WaitlistLaunchAnnounceSerializer(serializers.Serializer):
    template_id = serializers.UUIDField(required=False, allow_null=True)
    subject = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    body = serializers.CharField(required=False, allow_blank=True, default="")
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)
    require_marketing_consent = serializers.BooleanField(required=False, default=True)
    dispatch_now = serializers.BooleanField(required=False, default=True)


class WaitlistNotificationHistorySerializer(TenantScopedSerializer):
    class Meta:
        model = WaitlistNotificationHistory
        fields = [
            "id",
            "waitlist",
            "registration",
            "schedule",
            "notification_type",
            "recipient_email",
            "subject",
            "message",
            "idempotency_key",
            "status",
            "error",
            "attempts",
            "sent_at",
            "created_at",
        ]


class PublicWaitlistSerializer(serializers.Serializer):
    slug = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    modality_id = serializers.CharField()
    modality_name = serializers.CharField(allow_blank=True)
    modality_availability = serializers.CharField()
    status = serializers.CharField()
    launch_date = serializers.CharField(allow_null=True)
    extra_fields_schema = serializers.ListField()


class PublicWaitlistRegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    modality_id = serializers.CharField(max_length=150, required=False, allow_blank=True)
    additional_data = serializers.DictField(required=False, default=dict)
    marketing_consent = serializers.BooleanField(required=False, default=True)
    source = serializers.CharField(max_length=100, required=False, allow_blank=True, default="website")
    source_url = serializers.URLField(max_length=1000, required=False, allow_blank=True, default="")
    utm_data = serializers.DictField(required=False, default=dict)
    _hp = serializers.CharField(required=False, allow_blank=True, default="")


class PublicWaitlistRegisterResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    registration_id = serializers.UUIDField()
    waitlist_slug = serializers.CharField()
    modality_id = serializers.CharField()
    confirmation_sent = serializers.BooleanField()
