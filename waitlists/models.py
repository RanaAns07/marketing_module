import secrets
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from core.models import TenantOwnedModel


def generate_waitlist_unsubscribe_token() -> str:
    return secrets.token_urlsafe(32)


class Waitlist(TenantOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        LAUNCHING_SOON = "launching_soon", "Launching Soon"
        LAUNCHED = "launched", "Launched"
        CLOSED = "closed", "Closed"

    class ModalityAvailability(models.TextChoices):
        COMING_SOON = "coming_soon", "Coming Soon"
        AVAILABLE = "available", "Available"
        PAUSED = "paused", "Paused"
        RETIRED = "retired", "Retired"

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=150)
    description = models.TextField(blank=True)
    modality_id = models.CharField(max_length=150, db_index=True)
    modality_name = models.CharField(max_length=255, blank=True)
    modality_availability = models.CharField(
        max_length=32,
        choices=ModalityAvailability.choices,
        default=ModalityAvailability.COMING_SOON,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.OPEN,
    )
    launch_date = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    extra_fields_schema = models.JSONField(default=list, blank=True)
    email_settings = models.JSONField(default=dict, blank=True)
    default_tags = models.ManyToManyField(
        "contacts.Tag",
        blank=True,
        related_name="waitlists",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "slug"],
                name="uniq_waitlist_tenant_slug",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "modality_id"],
                name="idx_wl_tenant_modality",
            ),
            models.Index(
                fields=["tenant", "is_active", "status"],
                name="idx_wl_tenant_act_st",
            ),
            models.Index(
                fields=["slug"],
                name="idx_wl_slug",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.modality_id})"


class WaitlistRegistration(TenantOwnedModel):
    class Status(models.TextChoices):
        SUBSCRIBED = "subscribed", "Subscribed"
        NOTIFIED = "notified", "Notified"
        CONVERTED = "converted", "Converted"
        UNSUBSCRIBED = "unsubscribed", "Unsubscribed"

    waitlist = models.ForeignKey(
        "waitlists.Waitlist",
        on_delete=models.CASCADE,
        related_name="registrations",
    )
    contact = models.ForeignKey(
        "contacts.Contact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_registrations",
    )
    email = models.EmailField(max_length=254, db_index=True)
    name = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    modality_id = models.CharField(max_length=150, db_index=True)
    additional_data = models.JSONField(default=dict, blank=True)
    marketing_consent = models.BooleanField(default=True)
    consent_recorded_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.SUBSCRIBED,
    )
    source = models.CharField(max_length=100, default="website", blank=True)
    source_url = models.URLField(max_length=1000, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    utm_data = models.JSONField(default=dict, blank=True)
    unsubscribe_token = models.CharField(
        max_length=128,
        unique=True,
        default=generate_waitlist_unsubscribe_token,
    )
    registered_at = models.DateTimeField(default=timezone.now, db_index=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    converted_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-registered_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "waitlist", "email"],
                condition=~Q(status="unsubscribed"),
                name="uniq_wlreg_active_t_wl_email",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "waitlist", "status"],
                name="idx_wlreg_t_wl_st",
            ),
            models.Index(
                fields=["tenant", "contact"],
                name="idx_wlreg_t_contact",
            ),
            models.Index(
                fields=["tenant", "modality_id", "status"],
                name="idx_wlreg_t_mod_st",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.email} -> {self.waitlist.slug} ({self.status})"


class WaitlistNotificationSchedule(TenantOwnedModel):
    class NotificationType(models.TextChoices):
        CONFIRMATION = "confirmation", "Registration Confirmation"
        LAUNCH_APPROACHING = "launch_approaching", "Launch Approaching"
        SCHEDULED_UPDATE = "scheduled_update", "Scheduled Availability Update"
        LAUNCH_ANNOUNCEMENT = "launch_announcement", "Launch Announcement"

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    waitlist = models.ForeignKey(
        "waitlists.Waitlist",
        on_delete=models.CASCADE,
        related_name="notification_schedules",
    )
    notification_type = models.CharField(
        max_length=32,
        choices=NotificationType.choices,
        default=NotificationType.SCHEDULED_UPDATE,
    )
    template = models.ForeignKey(
        "messaging.MessageTemplate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_schedules",
    )
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField(blank=True)
    scheduled_for = models.DateTimeField(default=timezone.now, db_index=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.SCHEDULED,
    )
    require_marketing_consent = models.BooleanField(default=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_waitlist_schedules",
    )
    total_recipients = models.PositiveIntegerField(default=0)
    sent_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-scheduled_for", "-id"]
        indexes = [
            models.Index(
                fields=["tenant", "status", "scheduled_for"],
                name="idx_wlsched_t_st_dt",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.waitlist.slug} - {self.notification_type} ({self.status})"


class WaitlistNotificationHistory(TenantOwnedModel):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    waitlist = models.ForeignKey(
        "waitlists.Waitlist",
        on_delete=models.CASCADE,
        related_name="notification_history",
    )
    registration = models.ForeignKey(
        "waitlists.WaitlistRegistration",
        on_delete=models.CASCADE,
        related_name="notification_history",
    )
    schedule = models.ForeignKey(
        "waitlists.WaitlistNotificationSchedule",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="history_entries",
    )
    notification_type = models.CharField(
        max_length=32,
        choices=WaitlistNotificationSchedule.NotificationType.choices,
    )
    recipient_email = models.EmailField(max_length=254)
    subject = models.CharField(max_length=255, blank=True)
    message = models.ForeignKey(
        "messaging.Message",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waitlist_notifications",
    )
    idempotency_key = models.CharField(max_length=255)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    error = models.TextField(blank=True)
    attempts = models.PositiveIntegerField(default=1)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idempotency_key"],
                name="uniq_wlnotif_tenant_idemp",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "waitlist", "-created_at"],
                name="idx_wlnotif_t_wl_dt",
            ),
            models.Index(
                fields=["tenant", "registration", "-created_at"],
                name="idx_wlnotif_t_reg_dt",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.notification_type} -> {self.recipient_email} ({self.status})"
