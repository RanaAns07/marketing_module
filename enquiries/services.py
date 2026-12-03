from decimal import Decimal, InvalidOperation
import re
from typing import Any
import uuid
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from rest_framework import status as status_codes
from accounts.models import Membership
from contacts.models import Contact, Tag
from contacts.services import (
    ContactService,
    normalize_email,
    normalize_phone_e164,
)
from core.context import require_tenant, require_tenant_id, tenant_context
from core.events import EventName, publish
from core.exceptions import ApplicationError
from enquiries.models import (
    EnquiryForm,
    EnquiryFormField,
    EnquirySubmission,
    EnquirySubmissionResponse,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FIELD_KEY_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,99}$")
_CHOICE_TYPES = {
    EnquiryFormField.FieldType.DROPDOWN,
    EnquiryFormField.FieldType.RADIO,
    EnquiryFormField.FieldType.CHECKBOX,
}


def _is_valid_email(val: Any) -> bool:
    if not val:
        return False
    return bool(_EMAIL_RE.match(str(val).strip()))


def _normalize_options(raw_options: Any) -> list[dict[str, str]]:
    if not raw_options:
        return []
    if not isinstance(raw_options, list):
        raise ApplicationError(
            detail="Field options must be a list.",
            code="invalid_field_options",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_options:
        if isinstance(item, dict):
            val = str(item.get("value") or item.get("label") or "").strip()
            lbl = str(item.get("label") or item.get("value") or "").strip()
        else:
            val = str(item).strip()
            lbl = val
        if not val or val.lower() in seen:
            continue
        seen.add(val.lower())
        normalized.append({"value": val, "label": lbl})
    return normalized


def _generate_unique_form_slug(name: str, tenant_id: uuid.UUID, exclude_id: uuid.UUID | None = None) -> str:
    base = slugify(name or "enquiry-form")[:120] or "enquiry-form"
    candidate = base
    counter = 1
    while True:
        qs = EnquiryForm.unscoped_objects.filter(tenant_id=tenant_id, slug=candidate)
        if exclude_id is not None:
            qs = qs.exclude(pk=exclude_id)
        if not qs.exists():
            return candidate
        candidate = f"{base}-{counter}"
        counter += 1


def _serialize_field_for_snapshot(field: EnquiryFormField) -> dict[str, Any]:
    options = _normalize_options(field.options)
    allow_other = bool(field.allow_other or field.field_type == EnquiryFormField.FieldType.OTHER)
    return {
        "id": str(field.id),
        "field_key": field.field_key,
        "label": field.label,
        "field_type": field.field_type,
        "placeholder": field.placeholder or "",
        "help_text": field.help_text or "",
        "is_required": bool(field.is_required),
        "order": field.order,
        "options": options,
        "allow_other": allow_other,
        "other_label": field.other_label or "Other",
        "other_placeholder": field.other_placeholder or "Please specify",
        "validation_rules": dict(field.validation_rules or {}),
        "contact_field_mapping": field.contact_field_mapping or "",
    }


def build_public_form_config(form: EnquiryForm) -> dict[str, Any]:
    snapshot = dict(form.published_snapshot or {})
    public_fields = []
    for f in snapshot.get("fields") or []:
        public_fields.append(
            {
                "field_key": f["field_key"],
                "label": f["label"],
                "field_type": f["field_type"],
                "placeholder": f.get("placeholder", ""),
                "help_text": f.get("help_text", ""),
                "is_required": bool(f.get("is_required", False)),
                "order": f.get("order", 0),
                "options": f.get("options") or [],
                "allow_other": bool(f.get("allow_other", False)),
                "other_label": f.get("other_label", "Other"),
                "other_placeholder": f.get("other_placeholder", "Please specify"),
                "validation_rules": f.get("validation_rules") or {},
            }
        )
    return {
        "slug": form.slug,
        "version": form.published_version,
        "title": snapshot.get("title", form.title),
        "description": snapshot.get("description", form.description),
        "submit_button_text": snapshot.get("submit_button_text", form.submit_button_text),
        "confirmation_message": snapshot.get("confirmation_message", form.confirmation_message),
        "fields": public_fields,
    }


def _validate_field_definition(
    *,
    field_key: str,
    field_type: str,
    options: list[dict[str, str]],
    allow_other: bool,
) -> None:
    if not _FIELD_KEY_RE.match(field_key):
        raise ApplicationError(
            detail=f"Invalid field_key '{field_key}'. Must start with a letter and contain only letters, digits, and underscores.",
            code="invalid_field_key",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )
    if field_type in _CHOICE_TYPES and not options and not allow_other:
        raise ApplicationError(
            detail=f"Field '{field_key}' of type '{field_type}' requires at least one option.",
            code="missing_field_options",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )


@transaction.atomic
def create_enquiry_form(
    *,
    name: str,
    title: str = "",
    slug: str | None = None,
    description: str = "",
    submit_button_text: str = "Submit",
    confirmation_message: str = "Thank you for your enquiry. We will get back to you shortly.",
    is_active: bool = True,
    default_tag_ids: list[Any] | None = None,
    target_workflow_id: Any = None,
    assignee_id: Any = None,
    fields_data: list[dict[str, Any]] | None = None,
    publish_immediately: bool = False,
    published_by: Membership | None = None,
) -> EnquiryForm:
    tenant = require_tenant()
    clean_name = (name or "").strip()
    if not clean_name:
        raise ApplicationError(
            detail="Form name is required.",
            code="missing_form_name",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    if slug and str(slug).strip():
        final_slug = slugify(str(slug).strip())
        if EnquiryForm.unscoped_objects.filter(tenant_id=tenant.id, slug=final_slug).exists():
            raise ApplicationError(
                detail=f"An enquiry form with slug '{final_slug}' already exists in this tenant.",
                code="duplicate_form_slug",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
    else:
        final_slug = _generate_unique_form_slug(clean_name, tenant.id)

    target_wf = None
    if target_workflow_id:
        from automation.models import Workflow
        target_wf = Workflow.objects.filter(pk=target_workflow_id).first()

    assignee = None
    if assignee_id:
        assignee = Membership.objects.filter(pk=assignee_id, is_active=True).first()

    form = EnquiryForm.objects.create(
        tenant=tenant,
        name=clean_name,
        slug=final_slug,
        title=(title or clean_name).strip(),
        description=description or "",
        submit_button_text=submit_button_text or "Submit",
        confirmation_message=confirmation_message or "",
        is_active=is_active,
        status=EnquiryForm.Status.DRAFT,
        target_workflow=target_wf,
        assignee=assignee,
    )

    if default_tag_ids:
        tags = Tag.objects.filter(pk__in=default_tag_ids)
        form.default_tags.set(tags)

    if fields_data:
        for idx, f_data in enumerate(fields_data):
            add_enquiry_form_field(
                form=form,
                label=f_data.get("label") or f_data.get("field_key") or f"Field {idx + 1}",
                field_key=f_data.get("field_key") or slugify(str(f_data.get("label") or f"field_{idx + 1}")).replace("-", "_"),
                field_type=f_data.get("field_type") or EnquiryFormField.FieldType.TEXT,
                placeholder=f_data.get("placeholder", ""),
                help_text=f_data.get("help_text", ""),
                is_required=bool(f_data.get("is_required", False)),
                is_visible=bool(f_data.get("is_visible", True)),
                order=f_data.get("order", idx),
                options=f_data.get("options") or [],
                allow_other=bool(f_data.get("allow_other", False)),
                other_label=f_data.get("other_label", "Other"),
                other_placeholder=f_data.get("other_placeholder", "Please specify"),
                validation_rules=f_data.get("validation_rules") or {},
                contact_field_mapping=f_data.get("contact_field_mapping", ""),
            )

    if publish_immediately:
        form = publish_enquiry_form(form=form, published_by=published_by)

    return form


@transaction.atomic
def update_enquiry_form(
    *,
    form: EnquiryForm,
    name: str | None = None,
    slug: str | None = None,
    title: str | None = None,
    description: str | None = None,
    submit_button_text: str | None = None,
    confirmation_message: str | None = None,
    is_active: bool | None = None,
    status: str | None = None,
    default_tag_ids: list[Any] | None = None,
    target_workflow_id: Any = ...,
    assignee_id: Any = ...,
) -> EnquiryForm:
    tenant_id = require_tenant_id()
    update_fields = ["updated_at"]

    if name is not None:
        clean_name = name.strip()
        if not clean_name:
            raise ApplicationError(
                detail="Form name cannot be empty.",
                code="invalid_form_name",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        form.name = clean_name
        update_fields.append("name")

    if slug is not None:
        clean_slug = slugify(slug.strip())
        if not clean_slug:
            raise ApplicationError(
                detail="Form slug cannot be empty.",
                code="invalid_form_slug",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if EnquiryForm.unscoped_objects.filter(tenant_id=tenant_id, slug=clean_slug).exclude(pk=form.pk).exists():
            raise ApplicationError(
                detail=f"An enquiry form with slug '{clean_slug}' already exists.",
                code="duplicate_form_slug",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        form.slug = clean_slug
        update_fields.append("slug")

    if title is not None:
        form.title = title.strip()
        update_fields.append("title")
    if description is not None:
        form.description = description
        update_fields.append("description")
    if submit_button_text is not None:
        form.submit_button_text = submit_button_text.strip() or "Submit"
        update_fields.append("submit_button_text")
    if confirmation_message is not None:
        form.confirmation_message = confirmation_message
        update_fields.append("confirmation_message")
    if is_active is not None:
        form.is_active = bool(is_active)
        update_fields.append("is_active")
    if status is not None and status in EnquiryForm.Status.values:
        form.status = status
        update_fields.append("status")

    if target_workflow_id is not ...:
        if target_workflow_id is None:
            form.target_workflow = None
        else:
            from automation.models import Workflow
            form.target_workflow = Workflow.objects.filter(pk=target_workflow_id).first()
        update_fields.append("target_workflow")

    if assignee_id is not ...:
        if assignee_id is None:
            form.assignee = None
        else:
            form.assignee = Membership.objects.filter(pk=assignee_id, is_active=True).first()
        update_fields.append("assignee")

    form.save(update_fields=list(dict.fromkeys(update_fields)))

    if default_tag_ids is not None:
        tags = Tag.objects.filter(pk__in=default_tag_ids)
        form.default_tags.set(tags)

    return form


@transaction.atomic
def publish_enquiry_form(
    *,
    form: EnquiryForm,
    published_by: Membership | None = None,
) -> EnquiryForm:
    visible_fields = list(
        form.fields.filter(is_visible=True).order_by("order", "created_at", "id")
    )
    if not visible_fields:
        raise ApplicationError(
            detail="Cannot publish an enquiry form without at least one visible field.",
            code="no_visible_fields",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    next_version = (form.published_version or 0) + 1
    snapshot = {
        "version": next_version,
        "title": form.title,
        "description": form.description,
        "submit_button_text": form.submit_button_text,
        "confirmation_message": form.confirmation_message,
        "fields": [_serialize_field_for_snapshot(f) for f in visible_fields],
    }

    form.status = EnquiryForm.Status.PUBLISHED
    form.published_version = next_version
    form.published_snapshot = snapshot
    form.published_at = timezone.now()
    if published_by is not None:
        form.published_by = published_by
    form.save(
        update_fields=[
            "status",
            "published_version",
            "published_snapshot",
            "published_at",
            "published_by",
            "updated_at",
        ]
    )
    return form


@transaction.atomic
def add_enquiry_form_field(
    *,
    form: EnquiryForm,
    label: str,
    field_key: str,
    field_type: str = EnquiryFormField.FieldType.TEXT,
    placeholder: str = "",
    help_text: str = "",
    is_required: bool = False,
    is_visible: bool = True,
    order: int | None = None,
    options: list[Any] | None = None,
    allow_other: bool = False,
    other_label: str = "Other",
    other_placeholder: str = "Please specify",
    validation_rules: dict[str, Any] | None = None,
    contact_field_mapping: str = "",
) -> EnquiryFormField:
    clean_key = str(field_key or "").strip()
    norm_options = _normalize_options(options)
    eff_allow_other = bool(allow_other or field_type == EnquiryFormField.FieldType.OTHER)
    _validate_field_definition(
        field_key=clean_key,
        field_type=field_type,
        options=norm_options,
        allow_other=eff_allow_other,
    )

    if order is None:
        max_order = form.fields.count()
        order = max_order

    try:
        return EnquiryFormField.objects.create(
            tenant_id=form.tenant_id,
            form=form,
            label=str(label).strip(),
            field_key=clean_key,
            field_type=field_type,
            placeholder=placeholder or "",
            help_text=help_text or "",
            is_required=bool(is_required),
            is_visible=bool(is_visible),
            order=int(order),
            options=norm_options,
            allow_other=eff_allow_other,
            other_label=other_label or "Other",
            other_placeholder=other_placeholder or "Please specify",
            validation_rules=dict(validation_rules or {}),
            contact_field_mapping=contact_field_mapping or "",
        )
    except IntegrityError as exc:
        raise ApplicationError(
            detail=f"A field with key '{clean_key}' already exists on this form.",
            code="duplicate_field_key",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        ) from exc


@transaction.atomic
def update_enquiry_form_field(
    *,
    field: EnquiryFormField,
    **changes: Any,
) -> EnquiryFormField:
    if "field_key" in changes and changes["field_key"] is not None:
        field.field_key = str(changes["field_key"]).strip()
    if "label" in changes and changes["label"] is not None:
        field.label = str(changes["label"]).strip()
    if "field_type" in changes and changes["field_type"] is not None:
        field.field_type = changes["field_type"]
    if "placeholder" in changes and changes["placeholder"] is not None:
        field.placeholder = changes["placeholder"]
    if "help_text" in changes and changes["help_text"] is not None:
        field.help_text = changes["help_text"]
    if "is_required" in changes and changes["is_required"] is not None:
        field.is_required = bool(changes["is_required"])
    if "is_visible" in changes and changes["is_visible"] is not None:
        field.is_visible = bool(changes["is_visible"])
    if "order" in changes and changes["order"] is not None:
        field.order = int(changes["order"])
    if "options" in changes and changes["options"] is not None:
        field.options = _normalize_options(changes["options"])
    if "allow_other" in changes and changes["allow_other"] is not None:
        field.allow_other = bool(changes["allow_other"])
    if "other_label" in changes and changes["other_label"] is not None:
        field.other_label = changes["other_label"]
    if "other_placeholder" in changes and changes["other_placeholder"] is not None:
        field.other_placeholder = changes["other_placeholder"]
    if "validation_rules" in changes and changes["validation_rules"] is not None:
        field.validation_rules = dict(changes["validation_rules"])
    if "contact_field_mapping" in changes and changes["contact_field_mapping"] is not None:
        field.contact_field_mapping = changes["contact_field_mapping"]

    eff_allow_other = bool(field.allow_other or field.field_type == EnquiryFormField.FieldType.OTHER)
    field.allow_other = eff_allow_other
    _validate_field_definition(
        field_key=field.field_key,
        field_type=field.field_type,
        options=field.options or [],
        allow_other=eff_allow_other,
    )

    try:
        field.save()
    except IntegrityError as exc:
        raise ApplicationError(
            detail=f"A field with key '{field.field_key}' already exists on this form.",
            code="duplicate_field_key",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        ) from exc
    return field


@transaction.atomic
def reorder_enquiry_form_fields(*, form: EnquiryForm, field_order: list[dict[str, Any]]) -> None:
    for item in field_order:
        fid = item.get("id")
        new_order = item.get("order")
        if fid and new_order is not None:
            EnquiryFormField.objects.filter(form=form, pk=fid).update(order=int(new_order))


def _extract_other_value(
    field_key: str,
    raw_val: Any,
    responses_dict: dict[str, Any],
    other_responses: dict[str, Any],
) -> tuple[Any, str]:
    other_text = ""
    val = raw_val
    if isinstance(raw_val, dict) and ("value" in raw_val or "other_text" in raw_val):
        val = raw_val.get("value")
        other_text = str(raw_val.get("other_text") or "").strip()
    if not other_text and field_key in other_responses and other_responses[field_key] is not None:
        other_text = str(other_responses[field_key]).strip()
    alt_key = f"{field_key}_other"
    if not other_text and alt_key in responses_dict and responses_dict[alt_key] is not None:
        other_text = str(responses_dict[alt_key]).strip()
    return val, other_text


def _validate_single_field_response(
    field_def: dict[str, Any],
    raw_val: Any,
    other_text: str,
) -> tuple[Any, str, str]:
    key = field_def["field_key"]
    label = field_def.get("label") or key
    ftype = field_def["field_type"]
    required = bool(field_def.get("is_required", False))
    allow_other = bool(field_def.get("allow_other", False) or ftype == EnquiryFormField.FieldType.OTHER)
    rules = field_def.get("validation_rules") or {}
    options = field_def.get("options") or []
    allowed_option_values = {str(o["value"]).lower(): str(o["value"]) for o in options if isinstance(o, dict) and o.get("value")}

    is_empty = (
        raw_val is None
        or (isinstance(raw_val, str) and raw_val.strip() == "")
        or (isinstance(raw_val, list) and len(raw_val) == 0)
    )

    if is_empty and not (ftype == EnquiryFormField.FieldType.OTHER and other_text):
        if required:
            raise ApplicationError(
                detail=f"Field '{label}' ({key}) is required.",
                code="missing_required_field",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        return None, "", ""

    if ftype in (EnquiryFormField.FieldType.TEXT, EnquiryFormField.FieldType.TEXTAREA):
        if not isinstance(raw_val, (str, int, float)):
            raise ApplicationError(
                detail=f"Field '{label}' must be text.",
                code="invalid_field_type",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        text_val = str(raw_val).strip()
        min_len = rules.get("min_length")
        max_len = rules.get("max_length")
        pattern = rules.get("pattern")
        if min_len is not None and len(text_val) < int(min_len):
            raise ApplicationError(
                detail=f"Field '{label}' must be at least {min_len} characters.",
                code="validation_min_length",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if max_len is not None and len(text_val) > int(max_len):
            raise ApplicationError(
                detail=f"Field '{label}' must be at most {max_len} characters.",
                code="validation_max_length",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if pattern:
            if not re.match(str(pattern), text_val):
                raise ApplicationError(
                    detail=f"Field '{label}' does not match the required format.",
                    code="validation_pattern",
                    status_code=status_codes.HTTP_400_BAD_REQUEST,
                )
        return text_val, "", text_val

    if ftype == EnquiryFormField.FieldType.EMAIL:
        text_val = str(raw_val).strip().lower()
        if not _is_valid_email(text_val):
            raise ApplicationError(
                detail=f"Field '{label}' must be a valid email address.",
                code="invalid_email_format",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        return text_val, "", text_val

    if ftype == EnquiryFormField.FieldType.PHONE:
        norm_phone = normalize_phone_e164(str(raw_val))
        return norm_phone, "", norm_phone or ""

    if ftype == EnquiryFormField.FieldType.NUMBER:
        if isinstance(raw_val, bool):
            raise ApplicationError(
                detail=f"Field '{label}' must be a valid number.",
                code="invalid_number_format",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        try:
            num = Decimal(str(raw_val).strip())
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ApplicationError(
                detail=f"Field '{label}' must be a valid number.",
                code="invalid_number_format",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            ) from exc
        min_val = rules.get("min_value")
        max_val = rules.get("max_value")
        if min_val is not None and num < Decimal(str(min_val)):
            raise ApplicationError(
                detail=f"Field '{label}' must be at least {min_val}.",
                code="validation_min_value",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if max_val is not None and num > Decimal(str(max_val)):
            raise ApplicationError(
                detail=f"Field '{label}' must be at most {max_val}.",
                code="validation_max_value",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        num_out = int(num) if num == int(num) else float(num)
        return num_out, "", str(num_out)

    if ftype == EnquiryFormField.FieldType.DATE:
        parsed_d = parse_date(str(raw_val).strip())
        if parsed_d is None:
            raise ApplicationError(
                detail=f"Field '{label}' must be a valid date in YYYY-MM-DD format.",
                code="invalid_date_format",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        min_d = parse_date(str(rules.get("min_date") or "")) if rules.get("min_date") else None
        max_d = parse_date(str(rules.get("max_date") or "")) if rules.get("max_date") else None
        if min_d and parsed_d < min_d:
            raise ApplicationError(
                detail=f"Field '{label}' must be on or after {min_d.isoformat()}.",
                code="validation_min_date",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if max_d and parsed_d > max_d:
            raise ApplicationError(
                detail=f"Field '{label}' must be on or before {max_d.isoformat()}.",
                code="validation_max_date",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        iso_str = parsed_d.isoformat()
        return iso_str, "", iso_str

    if ftype == EnquiryFormField.FieldType.YES_NO:
        if isinstance(raw_val, bool):
            bool_val = raw_val
        elif str(raw_val).strip().lower() in ("true", "yes", "1", "y"):
            bool_val = True
        elif str(raw_val).strip().lower() in ("false", "no", "0", "n"):
            bool_val = False
        else:
            raise ApplicationError(
                detail=f"Field '{label}' must be yes or no.",
                code="invalid_boolean_format",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        return bool_val, "", ("Yes" if bool_val else "No")

    if ftype in (EnquiryFormField.FieldType.DROPDOWN, EnquiryFormField.FieldType.RADIO):
        if isinstance(raw_val, list):
            raise ApplicationError(
                detail=f"Field '{label}' only accepts a single selection.",
                code="invalid_field_type",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        choice_str = str(raw_val).strip()
        choice_lower = choice_str.lower()
        if choice_lower == "other" and allow_other:
            if not other_text:
                raise ApplicationError(
                    detail=f"Please specify a custom response for '{label}'.",
                    code="missing_other_text",
                    status_code=status_codes.HTTP_400_BAD_REQUEST,
                )
            return "other", other_text, f"Other: {other_text}"
        if allowed_option_values and choice_lower not in allowed_option_values:
            raise ApplicationError(
                detail=f"Invalid option '{choice_str}' for field '{label}'.",
                code="invalid_option",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        canonical = allowed_option_values.get(choice_lower, choice_str)
        return canonical, "", canonical

    if ftype == EnquiryFormField.FieldType.CHECKBOX:
        if not isinstance(raw_val, list):
            raise ApplicationError(
                detail=f"Field '{label}' must be a list of selected options.",
                code="invalid_field_type",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        cleaned_list: list[str] = []
        has_other = False
        for item in raw_val:
            c_str = str(item).strip()
            c_lower = c_str.lower()
            if c_lower == "other" and allow_other:
                has_other = True
                if "other" not in cleaned_list:
                    cleaned_list.append("other")
            elif not allowed_option_values or c_lower in allowed_option_values:
                canonical = allowed_option_values.get(c_lower, c_str)
                if canonical not in cleaned_list:
                    cleaned_list.append(canonical)
            else:
                raise ApplicationError(
                    detail=f"Invalid option '{c_str}' for field '{label}'.",
                    code="invalid_option",
                    status_code=status_codes.HTTP_400_BAD_REQUEST,
                )
        if has_other and not other_text:
            raise ApplicationError(
                detail=f"Please specify a custom response for '{label}'.",
                code="missing_other_text",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        min_sel = rules.get("min_selections")
        max_sel = rules.get("max_selections")
        if min_sel is not None and len(cleaned_list) < int(min_sel):
            raise ApplicationError(
                detail=f"Field '{label}' requires at least {min_sel} selections.",
                code="validation_min_selections",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        if max_sel is not None and len(cleaned_list) > int(max_sel):
            raise ApplicationError(
                detail=f"Field '{label}' allows at most {max_sel} selections.",
                code="validation_max_selections",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        display_parts = [f"Other: {other_text}" if x == "other" else x for x in cleaned_list]
        return cleaned_list, (other_text if has_other else ""), ", ".join(display_parts)

    if ftype == EnquiryFormField.FieldType.OTHER:
        if options and raw_val is not None:
            choice_str = str(raw_val).strip()
            choice_lower = choice_str.lower()
            if choice_lower == "other":
                if not other_text:
                    raise ApplicationError(
                        detail=f"Please specify a custom response for '{label}'.",
                        code="missing_other_text",
                        status_code=status_codes.HTTP_400_BAD_REQUEST,
                    )
                return "other", other_text, f"Other: {other_text}"
            if choice_lower in allowed_option_values:
                canonical = allowed_option_values[choice_lower]
                return canonical, "", canonical
            raise ApplicationError(
                detail=f"Invalid option '{choice_str}' for field '{label}'.",
                code="invalid_option",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        final_text = other_text or str(raw_val or "").strip()
        if not final_text and required:
            raise ApplicationError(
                detail=f"Field '{label}' ({key}) is required.",
                code="missing_required_field",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        return "other", final_text, final_text

    str_val = str(raw_val).strip()
    return str_val, other_text, str_val


def _infer_contact_mapping(field_def: dict[str, Any]) -> str:
    explicit = str(field_def.get("contact_field_mapping") or "").strip().lower()
    if explicit:
        return explicit
    key = str(field_def.get("field_key") or "").strip().lower()
    ftype = str(field_def.get("field_type") or "").strip().lower()
    if ftype == EnquiryFormField.FieldType.EMAIL or key in ("email", "email_address"):
        return EnquiryFormField.ContactMapping.EMAIL
    if ftype == EnquiryFormField.FieldType.PHONE or key in ("phone", "phone_number", "mobile"):
        return EnquiryFormField.ContactMapping.PHONE
    if key in ("first_name", "firstname"):
        return EnquiryFormField.ContactMapping.FIRST_NAME
    if key in ("last_name", "lastname"):
        return EnquiryFormField.ContactMapping.LAST_NAME
    if key in ("full_name", "fullname", "name"):
        return EnquiryFormField.ContactMapping.FULL_NAME
    if key == "city":
        return EnquiryFormField.ContactMapping.CITY
    if key == "country":
        return EnquiryFormField.ContactMapping.COUNTRY
    return ""


@transaction.atomic
def process_public_enquiry_submission(
    *,
    form: EnquiryForm,
    responses: dict[str, Any],
    other_responses: dict[str, Any] | None = None,
    source: str = "website",
    source_url: str = "",
    utm_data: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    honeypot: str = "",
) -> dict[str, Any]:
    if honeypot and str(honeypot).strip():
        return {
            "status": "success",
            "submission_id": str(uuid.uuid4()),
            "contact_id": None,
            "confirmation_message": form.confirmation_message or "Thank you for your enquiry.",
        }

    if not isinstance(responses, dict):
        raise ApplicationError(
            detail="responses must be a JSON object mapping field_key to submitted value.",
            code="invalid_payload",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    other_map = dict(other_responses or {})
    if not isinstance(other_map, dict):
        raise ApplicationError(
            detail="other_responses must be a JSON object.",
            code="invalid_payload",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    snapshot = dict(form.published_snapshot or {})
    snapshot_fields = list(snapshot.get("fields") or [])
    if not snapshot_fields:
        raise ApplicationError(
            detail="This enquiry form has no published fields.",
            code="form_not_published",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    field_by_key = {f["field_key"]: f for f in snapshot_fields}
    allowed_other_keys = {
        f"{f['field_key']}_other"
        for f in snapshot_fields
        if f.get("allow_other") or f.get("field_type") == EnquiryFormField.FieldType.OTHER
    }

    unknown_keys = [
        k for k in responses.keys()
        if k not in field_by_key and k not in allowed_other_keys
    ]
    if unknown_keys:
        raise ApplicationError(
            detail=f"Unexpected field keys in submission: {', '.join(sorted(unknown_keys))}.",
            code="unexpected_field_keys",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    unknown_other = [
        k for k in other_map.keys()
        if k not in field_by_key
    ]
    if unknown_other:
        raise ApplicationError(
            detail=f"Unexpected keys in other_responses: {', '.join(sorted(unknown_other))}.",
            code="unexpected_other_keys",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    validated_rows: list[dict[str, Any]] = []
    contact_fields: dict[str, Any] = {
        "email": None,
        "phone": None,
        "first_name": "",
        "last_name": "",
        "full_name": "",
        "city": "",
        "country": "",
    }
    custom_field_values: dict[str, Any] = {}

    for f_def in snapshot_fields:
        key = f_def["field_key"]
        raw_val, other_text = _extract_other_value(key, responses.get(key), responses, other_map)
        val, clean_other, display_val = _validate_single_field_response(f_def, raw_val, other_text)

        validated_rows.append(
            {
                "field_id": f_def.get("id"),
                "field_key": key,
                "field_label": f_def.get("label") or key,
                "field_type": f_def["field_type"],
                "value": val,
                "other_text": clean_other,
                "display_value": display_val,
            }
        )

        if val is not None or clean_other:
            mapping = _infer_contact_mapping(f_def)
            if mapping in contact_fields and not contact_fields[mapping]:
                contact_fields[mapping] = display_val if mapping not in ("email", "phone") else val
            elif mapping == EnquiryFormField.ContactMapping.CUSTOM_FIELD or not mapping:
                custom_field_values[key] = clean_other if (val == "other" and clean_other) else (display_val or val)

    with tenant_context(form.tenant_id):
        contact: Contact | None = None
        norm_email = normalize_email(contact_fields["email"])
        norm_phone = contact_fields["phone"]

        if norm_email or norm_phone:
            utm = dict(utm_data or {})
            default_tags = list(form.default_tags.all())
            contact, _ = ContactService.upsert_from_source(
                first_name=contact_fields["first_name"],
                last_name=contact_fields["last_name"],
                full_name=contact_fields["full_name"],
                email=norm_email,
                phone=norm_phone,
                city=contact_fields["city"],
                country=contact_fields["country"],
                source_channel=(source or "enquiry_form").strip(),
                source_page=form.slug,
                source_form=form.name,
                campaign=str(utm.get("utm_campaign") or ""),
                ad_set=str(utm.get("utm_content") or ""),
                ad=str(utm.get("utm_term") or ""),
                custom_fields=custom_field_values,
                tags=default_tags,
                assigned_to=form.assignee,
                raw_answers={r["field_key"]: r["display_value"] for r in validated_rows if r["display_value"]},
                is_form_submission=True,
            )

        live_field_ids = set(
            str(fid) for fid in EnquiryFormField.objects.filter(form=form).values_list("id", flat=True)
        )

        submission = EnquirySubmission.objects.create(
            tenant_id=form.tenant_id,
            form=form,
            form_name_snapshot=form.name,
            form_slug_snapshot=form.slug,
            form_version=form.published_version,
            contact=contact,
            status=EnquirySubmission.Status.NEW,
            source=(source or "website").strip(),
            source_url=source_url or "",
            ip_address=ip_address,
            user_agent=user_agent or "",
            utm_data=dict(utm_data or {}),
            raw_payload={
                "responses": responses,
                "other_responses": other_map,
            },
        )

        response_objs = [
            EnquirySubmissionResponse(
                tenant_id=form.tenant_id,
                submission=submission,
                field_id=row["field_id"] if row["field_id"] in live_field_ids else None,
                field_key=row["field_key"],
                field_label=row["field_label"],
                field_type=row["field_type"],
                value=row["value"],
                other_text=row["other_text"],
                display_value=row["display_value"],
            )
            for row in validated_rows
        ]
        EnquirySubmissionResponse.objects.bulk_create(response_objs)

        EnquiryForm.unscoped_objects.filter(pk=form.pk).update(
            submission_count=F("submission_count") + 1
        )

        if contact is not None:
            publish(
                EventName.FORM_SUBMITTED,
                tenant_id=form.tenant_id,
                contact_id=contact.id,
                payload={
                    "enquiry_form_id": str(form.id),
                    "form_id": str(form.id),
                    "form_slug": form.slug,
                    "source_form": form.name,
                    "source_channel": source or "enquiry_form",
                    "submission_id": str(submission.id),
                },
            )
            if form.target_workflow_id:
                try:
                    from automation.models import Workflow
                    from automation.services import enroll_contact_in_workflow
                    wf = Workflow.objects.filter(pk=form.target_workflow_id, status=Workflow.Status.ACTIVE).first()
                    if wf is not None:
                        enroll_contact_in_workflow(
                            workflow=wf,
                            contact=contact,
                            trigger_event="enquiry_form_submitted",
                        )
                except Exception:
                    pass

        return {
            "status": "success",
            "submission_id": str(submission.id),
            "contact_id": str(contact.id) if contact else None,
            "confirmation_message": snapshot.get("confirmation_message", form.confirmation_message),
        }
