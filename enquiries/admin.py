from django.contrib import admin
from core.admin import UnscopedTenantModelAdmin
from enquiries.models import (
    EnquiryForm,
    EnquiryFormField,
    EnquirySubmission,
    EnquirySubmissionResponse,
)


@admin.register(EnquiryForm)
class EnquiryFormAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "name",
        "slug",
        "status",
        "is_active",
        "published_version",
        "submission_count",
        "updated_at",
    )
    list_filter = ("status", "is_active")
    search_fields = ("name", "slug", "title", "tenant__name")
    readonly_fields = ("id", "published_version", "published_at", "submission_count", "created_at", "updated_at")

    def get_queryset(self, request):
        return EnquiryForm.unscoped_objects.select_related("tenant", "published_by", "target_workflow")


@admin.register(EnquiryFormField)
class EnquiryFormFieldAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "form",
        "field_key",
        "label",
        "field_type",
        "is_required",
        "is_visible",
        "allow_other",
        "order",
    )
    list_filter = ("field_type", "is_required", "is_visible", "allow_other")
    search_fields = ("field_key", "label", "form__name", "tenant__name")
    readonly_fields = ("id", "created_at", "updated_at")

    def get_queryset(self, request):
        return EnquiryFormField.unscoped_objects.select_related("tenant", "form")


@admin.register(EnquirySubmission)
class EnquirySubmissionAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "form_slug_snapshot",
        "form_version",
        "contact",
        "status",
        "source",
        "submitted_at",
    )
    list_filter = ("status", "source", "submitted_at")
    search_fields = ("form_name_snapshot", "form_slug_snapshot", "contact__email", "contact__full_name")
    readonly_fields = ("id", "submitted_at", "created_at", "updated_at")

    def get_queryset(self, request):
        return EnquirySubmission.unscoped_objects.select_related("tenant", "form", "contact")


@admin.register(EnquirySubmissionResponse)
class EnquirySubmissionResponseAdmin(UnscopedTenantModelAdmin):
    list_display = (
        "id",
        "tenant",
        "submission",
        "field_key",
        "field_type",
        "display_value",
        "other_text",
    )
    list_filter = ("field_type",)
    search_fields = ("field_key", "field_label", "display_value", "other_text")
    readonly_fields = ("id", "created_at", "updated_at")

    def get_queryset(self, request):
        return EnquirySubmissionResponse.unscoped_objects.select_related("tenant", "submission", "field")
