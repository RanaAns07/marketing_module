from django.contrib import admin
from core.admin import UnscopedTenantModelAdmin
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)


@admin.register(Waitlist)
class WaitlistAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "name",
        "slug",
        "modality_id",
        "modality_availability",
        "status",
        "is_active",
        "launch_date",
        "created_at",
    )
    list_filter = ("status", "modality_availability", "is_active")
    search_fields = ("name", "slug", "modality_id", "modality_name", "tenant__name")
    readonly_fields = ("id", "created_at", "updated_at")

    def get_queryset(self, request):
        return Waitlist.unscoped_objects.select_related("tenant")


@admin.register(WaitlistRegistration)
class WaitlistRegistrationAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "waitlist",
        "email",
        "name",
        "modality_id",
        "status",
        "marketing_consent",
        "registered_at",
    )
    list_filter = ("status", "marketing_consent", "source")
    search_fields = ("email", "name", "phone", "modality_id", "waitlist__name")
    readonly_fields = (
        "id",
        "unsubscribe_token",
        "registered_at",
        "notified_at",
        "converted_at",
        "unsubscribed_at",
        "created_at",
        "updated_at",
    )

    def get_queryset(self, request):
        return WaitlistRegistration.unscoped_objects.select_related("tenant", "waitlist", "contact")


@admin.register(WaitlistNotificationSchedule)
class WaitlistNotificationScheduleAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "waitlist",
        "notification_type",
        "status",
        "scheduled_for",
        "total_recipients",
        "sent_count",
        "failed_count",
        "skipped_count",
    )
    list_filter = ("notification_type", "status")
    search_fields = ("waitlist__name", "subject")
    readonly_fields = ("id", "locked_at", "started_at", "completed_at", "created_at", "updated_at")

    def get_queryset(self, request):
        return WaitlistNotificationSchedule.unscoped_objects.select_related("tenant", "waitlist", "template")


@admin.register(WaitlistNotificationHistory)
class WaitlistNotificationHistoryAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "waitlist",
        "recipient_email",
        "notification_type",
        "status",
        "attempts",
        "sent_at",
    )
    list_filter = ("notification_type", "status")
    search_fields = ("recipient_email", "subject", "idempotency_key")
    readonly_fields = ("id", "sent_at", "created_at", "updated_at")

    def get_queryset(self, request):
        return WaitlistNotificationHistory.unscoped_objects.select_related(
            "tenant",
            "waitlist",
            "registration",
            "schedule",
            "message",
        )
