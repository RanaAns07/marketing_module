from django.db import models
from django.utils import timezone
from core.models import TenantOwnedModel


class EnquiryForm(TenantOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=150)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    submit_button_text = models.CharField(max_length=100, default="Submit")
    confirmation_message = models.TextField(
        blank=True,
        default="Thank you for your enquiry. We will get back to you shortly.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    is_active = models.BooleanField(default=True)
    published_version = models.PositiveIntegerField(default=0)
    published_snapshot = models.JSONField(default=dict, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        "accounts.Membership",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_enquiry_forms",
    )
    default_tags = models.ManyToManyField(
        "contacts.Tag",
        blank=True,
        related_name="enquiry_forms",
    )
    target_workflow = models.ForeignKey(
        "automation.Workflow",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="enquiry_forms",
    )
    assignee = models.ForeignKey(
        "accounts.Membership",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_enquiry_forms",
    )
    submission_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "slug"],
                name="uniq_enquiryform_tenant_slug",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "is_active", "status"],
                name="idx_enqform_t_act_st",
            ),
            models.Index(
                fields=["slug"],
                name="idx_enqform_slug",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class EnquiryFormField(TenantOwnedModel):
    class FieldType(models.TextChoices):
        TEXT = "text", "Text"
        TEXTAREA = "textarea", "Textarea"
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"
        NUMBER = "number", "Number"
        DROPDOWN = "dropdown", "Dropdown"
        RADIO = "radio", "Radio Buttons"
        CHECKBOX = "checkbox", "Checkboxes"
        DATE = "date", "Date"
        YES_NO = "yes_no", "Yes / No"
        OTHER = "other", "Other with Custom Input"

    class ContactMapping(models.TextChoices):
        NONE = "", "None"
        FIRST_NAME = "first_name", "First Name"
        LAST_NAME = "last_name", "Last Name"
        FULL_NAME = "full_name", "Full Name"
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"
        CITY = "city", "City"
        COUNTRY = "country", "Country"
        CUSTOM_FIELD = "custom_field", "Custom Field"

    form = models.ForeignKey(
        "enquiries.EnquiryForm",
        on_delete=models.CASCADE,
        related_name="fields",
    )
    label = models.CharField(max_length=255)
    field_key = models.CharField(max_length=100)
    field_type = models.CharField(
        max_length=32,
        choices=FieldType.choices,
        default=FieldType.TEXT,
    )
    placeholder = models.CharField(max_length=255, blank=True)
    help_text = models.CharField(max_length=500, blank=True)
    is_required = models.BooleanField(default=False)
    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    options = models.JSONField(default=list, blank=True)
    allow_other = models.BooleanField(default=False)
    other_label = models.CharField(max_length=100, default="Other", blank=True)
    other_placeholder = models.CharField(max_length=255, default="Please specify", blank=True)
    validation_rules = models.JSONField(default=dict, blank=True)
    contact_field_mapping = models.CharField(
        max_length=32,
        choices=ContactMapping.choices,
        default=ContactMapping.NONE,
        blank=True,
    )

    class Meta:
        ordering = ["order", "created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["form", "field_key"],
                name="uniq_enqfield_form_key",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "form", "order"],
                name="idx_enqfield_t_f_order",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.form.slug}.{self.field_key} ({self.field_type})"


class EnquirySubmission(TenantOwnedModel):
    class Status(models.TextChoices):
        NEW = "new", "New"
        REVIEWED = "reviewed", "Reviewed"
        CONTACTED = "contacted", "Contacted"
        ARCHIVED = "archived", "Archived"
        SPAM = "spam", "Spam"

    form = models.ForeignKey(
        "enquiries.EnquiryForm",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submissions",
    )
    form_name_snapshot = models.CharField(max_length=255, blank=True)
    form_slug_snapshot = models.CharField(max_length=150, blank=True)
    form_version = models.PositiveIntegerField(default=1)
    contact = models.ForeignKey(
        "contacts.Contact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="enquiry_submissions",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    source = models.CharField(max_length=100, default="website", blank=True)
    source_url = models.URLField(max_length=1000, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    utm_data = models.JSONField(default=dict, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-submitted_at", "-id"]
        indexes = [
            models.Index(
                fields=["tenant", "form", "-submitted_at"],
                name="idx_enqsub_t_f_sub",
            ),
            models.Index(
                fields=["tenant", "contact", "-submitted_at"],
                name="idx_enqsub_t_c_sub",
            ),
            models.Index(
                fields=["tenant", "status", "-submitted_at"],
                name="idx_enqsub_t_st_sub",
            ),
        ]

    def __str__(self) -> str:
        return f"Enquiry {self.id} ({self.form_slug_snapshot})"


class EnquirySubmissionResponse(TenantOwnedModel):
    submission = models.ForeignKey(
        "enquiries.EnquirySubmission",
        on_delete=models.CASCADE,
        related_name="responses",
    )
    field = models.ForeignKey(
        "enquiries.EnquiryFormField",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="responses",
    )
    field_key = models.CharField(max_length=100)
    field_label = models.CharField(max_length=255)
    field_type = models.CharField(max_length=32)
    value = models.JSONField(null=True, blank=True)
    other_text = models.TextField(blank=True)
    display_value = models.TextField(blank=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(
                fields=["tenant", "submission", "field_key"],
                name="idx_enqresp_t_s_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.field_key}: {self.display_value[:50]}"
