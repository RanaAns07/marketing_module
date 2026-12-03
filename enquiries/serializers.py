from rest_framework import serializers
from core.serializers import TenantScopedSerializer
from enquiries.models import (
    EnquiryForm,
    EnquiryFormField,
    EnquirySubmission,
    EnquirySubmissionResponse,
)


class EnquiryFormFieldSerializer(TenantScopedSerializer):
    class Meta:
        model = EnquiryFormField
        fields = [
            "id",
            "form",
            "label",
            "field_key",
            "field_type",
            "placeholder",
            "help_text",
            "is_required",
            "is_visible",
            "order",
            "options",
            "allow_other",
            "other_label",
            "other_placeholder",
            "validation_rules",
            "contact_field_mapping",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "form", "created_at", "updated_at"]


class EnquiryFormFieldInputSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=255)
    field_key = serializers.CharField(max_length=100)
    field_type = serializers.ChoiceField(
        choices=EnquiryFormField.FieldType.choices,
        default=EnquiryFormField.FieldType.TEXT,
    )
    placeholder = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    help_text = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    is_required = serializers.BooleanField(required=False, default=False)
    is_visible = serializers.BooleanField(required=False, default=True)
    order = serializers.IntegerField(min_value=0, required=False)
    options = serializers.ListField(required=False, default=list)
    allow_other = serializers.BooleanField(required=False, default=False)
    other_label = serializers.CharField(max_length=100, required=False, allow_blank=True, default="Other")
    other_placeholder = serializers.CharField(max_length=255, required=False, allow_blank=True, default="Please specify")
    validation_rules = serializers.DictField(required=False, default=dict)
    contact_field_mapping = serializers.ChoiceField(
        choices=EnquiryFormField.ContactMapping.choices,
        required=False,
        allow_blank=True,
        default="",
    )


class EnquiryFormFieldUpdateSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=255, required=False)
    field_key = serializers.CharField(max_length=100, required=False)
    field_type = serializers.ChoiceField(choices=EnquiryFormField.FieldType.choices, required=False)
    placeholder = serializers.CharField(max_length=255, required=False, allow_blank=True)
    help_text = serializers.CharField(max_length=500, required=False, allow_blank=True)
    is_required = serializers.BooleanField(required=False)
    is_visible = serializers.BooleanField(required=False)
    order = serializers.IntegerField(min_value=0, required=False)
    options = serializers.ListField(required=False)
    allow_other = serializers.BooleanField(required=False)
    other_label = serializers.CharField(max_length=100, required=False, allow_blank=True)
    other_placeholder = serializers.CharField(max_length=255, required=False, allow_blank=True)
    validation_rules = serializers.DictField(required=False)
    contact_field_mapping = serializers.ChoiceField(
        choices=EnquiryFormField.ContactMapping.choices,
        required=False,
        allow_blank=True,
    )


class EnquiryFormFieldReorderItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    order = serializers.IntegerField(min_value=0)


class EnquiryFormFieldReorderSerializer(serializers.Serializer):
    fields = EnquiryFormFieldReorderItemSerializer(many=True)


class EnquiryFormListSerializer(TenantScopedSerializer):
    fields_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = EnquiryForm
        fields = [
            "id",
            "name",
            "slug",
            "title",
            "status",
            "is_active",
            "published_version",
            "published_at",
            "fields_count",
            "submission_count",
            "created_at",
            "updated_at",
        ]


class EnquiryFormDetailSerializer(TenantScopedSerializer):
    fields = EnquiryFormFieldSerializer(many=True, read_only=True)
    default_tag_ids = serializers.PrimaryKeyRelatedField(
        source="default_tags",
        many=True,
        read_only=True,
    )

    class Meta:
        model = EnquiryForm
        fields = [
            "id",
            "name",
            "slug",
            "title",
            "description",
            "submit_button_text",
            "confirmation_message",
            "status",
            "is_active",
            "published_version",
            "published_snapshot",
            "published_at",
            "published_by",
            "default_tag_ids",
            "target_workflow",
            "assignee",
            "submission_count",
            "fields",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "published_version",
            "published_snapshot",
            "published_at",
            "published_by",
            "submission_count",
            "created_at",
            "updated_at",
        ]


class EnquiryFormCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField(max_length=150, required=False, allow_blank=True)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    submit_button_text = serializers.CharField(max_length=100, required=False, default="Submit")
    confirmation_message = serializers.CharField(
        required=False,
        allow_blank=True,
        default="Thank you for your enquiry. We will get back to you shortly.",
    )
    is_active = serializers.BooleanField(required=False, default=True)
    default_tag_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    target_workflow_id = serializers.UUIDField(required=False, allow_null=True)
    assignee_id = serializers.UUIDField(required=False, allow_null=True)
    fields = EnquiryFormFieldInputSerializer(many=True, required=False, default=list)
    publish_immediately = serializers.BooleanField(required=False, default=False)


class EnquiryFormUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    slug = serializers.SlugField(max_length=150, required=False)
    title = serializers.CharField(max_length=255, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    submit_button_text = serializers.CharField(max_length=100, required=False)
    confirmation_message = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=EnquiryForm.Status.choices, required=False)
    default_tag_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    target_workflow_id = serializers.UUIDField(required=False, allow_null=True)
    assignee_id = serializers.UUIDField(required=False, allow_null=True)


class EnquirySubmissionResponseSerializer(TenantScopedSerializer):
    class Meta:
        model = EnquirySubmissionResponse
        fields = [
            "id",
            "field",
            "field_key",
            "field_label",
            "field_type",
            "value",
            "other_text",
            "display_value",
        ]


class EnquirySubmissionSerializer(TenantScopedSerializer):
    responses = EnquirySubmissionResponseSerializer(many=True, read_only=True)
    contact_email = serializers.CharField(source="contact.email", read_only=True, default=None)
    contact_name = serializers.CharField(source="contact.full_name", read_only=True, default=None)

    class Meta:
        model = EnquirySubmission
        fields = [
            "id",
            "form",
            "form_name_snapshot",
            "form_slug_snapshot",
            "form_version",
            "contact",
            "contact_email",
            "contact_name",
            "status",
            "source",
            "source_url",
            "utm_data",
            "raw_payload",
            "responses",
            "submitted_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "form",
            "form_name_snapshot",
            "form_slug_snapshot",
            "form_version",
            "contact",
            "source",
            "source_url",
            "utm_data",
            "raw_payload",
            "submitted_at",
            "created_at",
            "updated_at",
        ]


class PublicEnquiryFieldSerializer(serializers.Serializer):
    field_key = serializers.CharField()
    label = serializers.CharField()
    field_type = serializers.CharField()
    placeholder = serializers.CharField(allow_blank=True)
    help_text = serializers.CharField(allow_blank=True)
    is_required = serializers.BooleanField()
    order = serializers.IntegerField()
    options = serializers.ListField(child=serializers.DictField())
    allow_other = serializers.BooleanField()
    other_label = serializers.CharField(allow_blank=True)
    other_placeholder = serializers.CharField(allow_blank=True)
    validation_rules = serializers.DictField()


class PublicEnquiryFormConfigSerializer(serializers.Serializer):
    slug = serializers.CharField()
    version = serializers.IntegerField()
    title = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    submit_button_text = serializers.CharField()
    confirmation_message = serializers.CharField(allow_blank=True)
    fields = PublicEnquiryFieldSerializer(many=True)


class PublicEnquirySubmitSerializer(serializers.Serializer):
    responses = serializers.DictField()
    other_responses = serializers.DictField(required=False, default=dict)
    source = serializers.CharField(max_length=100, required=False, allow_blank=True, default="website")
    source_url = serializers.URLField(max_length=1000, required=False, allow_blank=True, default="")
    utm_data = serializers.DictField(required=False, default=dict)
    _hp = serializers.CharField(required=False, allow_blank=True, default="")


class PublicEnquirySubmitResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    submission_id = serializers.UUIDField(allow_null=True)
    contact_id = serializers.UUIDField(allow_null=True)
    confirmation_message = serializers.CharField(allow_blank=True)
