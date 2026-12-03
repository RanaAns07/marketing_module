import csv
import io
import json
import re
from typing import Any
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify
from rest_framework import status
from accounts.models import User
from contacts.models import Tag
from contacts.services import (
    ContactService,
    normalize_email,
    normalize_phone_e164,
)
from core.context import require_tenant_id
from core.exceptions import ApplicationError

MAX_CSV_FILE_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 5000

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_META_PREFIX_RE = re.compile(r"^(?:p|l|f|c|as|ag):", re.IGNORECASE)

EXACT_COLUMN_MAP: dict[str, str] = {
    "id": "external_id",
    "lead_id": "external_id",
    "leadgen_id": "external_id",
    "created_time": "acquired_at",
    "created_at": "acquired_at",
    "date_created": "acquired_at",
    "submitted_at": "acquired_at",
    "full_name": "full_name",
    "fullname": "full_name",
    "name": "full_name",
    "contact_name": "full_name",
    "your_name": "full_name",
    "first_name": "first_name",
    "firstname": "first_name",
    "fname": "first_name",
    "given_name": "first_name",
    "last_name": "last_name",
    "lastname": "last_name",
    "lname": "last_name",
    "surname": "last_name",
    "family_name": "last_name",
    "email": "email",
    "email_address": "email",
    "e_mail": "email",
    "work_email": "email",
    "your_email": "email",
    "phone_number": "phone",
    "phone": "phone",
    "mobile_phone": "phone",
    "mobile": "phone",
    "mobile_number": "phone",
    "work_phone_number": "phone",
    "telephone": "phone",
    "whatsapp_number": "phone",
    "whatsapp": "phone",
    "city": "city",
    "town": "city",
    "country": "country",
    "timezone": "timezone",
    "campaign_name": "campaign",
    "campaign": "campaign",
    "adset_name": "ad_set",
    "ad_set_name": "ad_set",
    "ad_set": "ad_set",
    "ad_name": "ad",
    "ad": "ad",
    "form_name": "source_form",
    "form": "source_form",
    "page_name": "source_page",
    "platform": "platform",
    "ad_id": "ignore",
    "adset_id": "ignore",
    "campaign_id": "ignore",
    "form_id": "ignore",
    "is_organic": "ignore",
    "retailer_item_id": "ignore",
}

AVAILABLE_MAPPING_TARGETS: list[str] = [
    "external_id",
    "acquired_at",
    "full_name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "city",
    "country",
    "timezone",
    "campaign",
    "ad_set",
    "ad",
    "source_form",
    "source_page",
    "platform",
    "ignore",
]


def _normalize_header(raw: str) -> str:
    cleaned = str(raw or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned


def _decode_csv_bytes(raw_bytes: bytes) -> str:
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw_bytes.decode("utf-16")
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes.decode("utf-8-sig")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1")


def _detect_delimiter(sample_text: str) -> str:
    first_line = sample_text.splitlines()[0] if sample_text.splitlines() else ""
    if "\t" in first_line and first_line.count("\t") >= first_line.count(","):
        return "\t"
    try:
        dialect = csv.Sniffer().sniff(sample_text[:4096], delimiters=",\t;|")
        return dialect.delimiter
    except csv.Error:
        if ";" in first_line and first_line.count(";") > first_line.count(","):
            return ";"
        return ","


def parse_csv_upload(raw_bytes: bytes) -> tuple[list[str], list[dict[str, str]]]:
    if not raw_bytes:
        raise ApplicationError(
            detail="Uploaded CSV file is empty.",
            code="empty_csv_file",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if len(raw_bytes) > MAX_CSV_FILE_BYTES:
        raise ApplicationError(
            detail="CSV file exceeds maximum allowed size of 10 MB.",
            code="csv_too_large",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

    text = _decode_csv_bytes(raw_bytes)
    text = text.replace("\x00", "")
    if not text.strip():
        raise ApplicationError(
            detail="Uploaded CSV file contains no readable rows.",
            code="empty_csv_file",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    delimiter = _detect_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise ApplicationError(
            detail="CSV file must contain a header row.",
            code="missing_csv_headers",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    headers = [str(h).strip() for h in reader.fieldnames if h is not None and str(h).strip()]
    if not headers:
        raise ApplicationError(
            detail="CSV file must contain at least one non-empty header column.",
            code="missing_csv_headers",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    rows: list[dict[str, str]] = []
    for raw_row in reader:
        cleaned_row = {
            str(k).strip(): ("" if v is None else str(v).strip())
            for k, v in raw_row.items()
            if k is not None and str(k).strip()
        }
        if any(cleaned_row.values()):
            rows.append(cleaned_row)
        if len(rows) > MAX_CSV_ROWS:
            raise ApplicationError(
                detail=f"CSV file exceeds maximum of {MAX_CSV_ROWS} rows per upload.",
                code="too_many_csv_rows",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

    return headers, rows


def infer_column_mapping(
    headers: list[str],
    override_mapping: dict[str, str] | None = None,
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    used_single_targets: set[str] = set()
    overrides = dict(override_mapping or {})

    for header in headers:
        if header in overrides and overrides[header] is not None:
            target = str(overrides[header]).strip()
            mapping[header] = target
            used_single_targets.add(target)
            continue

        norm = _normalize_header(header)
        if norm in EXACT_COLUMN_MAP:
            target = EXACT_COLUMN_MAP[norm]
            if target != "ignore" and target in used_single_targets:
                mapping[header] = f"custom_field:{norm}"
            else:
                mapping[header] = target
                used_single_targets.add(target)
            continue

        if "email" in norm and "email" not in used_single_targets:
            mapping[header] = "email"
            used_single_targets.add("email")
        elif any(tok in norm for tok in ("phone", "mobile", "whatsapp", "tel")) and "phone" not in used_single_targets:
            mapping[header] = "phone"
            used_single_targets.add("phone")
        elif "first_name" in norm and "first_name" not in used_single_targets:
            mapping[header] = "first_name"
            used_single_targets.add("first_name")
        elif "last_name" in norm and "last_name" not in used_single_targets:
            mapping[header] = "last_name"
            used_single_targets.add("last_name")
        elif ("full_name" in norm or norm == "name") and "full_name" not in used_single_targets:
            mapping[header] = "full_name"
            used_single_targets.add("full_name")
        else:
            cf_key = slugify(norm).replace("-", "_")[:80] or "field"
            mapping[header] = f"custom_field:{cf_key}"

    return mapping


def _clean_meta_value(raw: str) -> str:
    val = str(raw or "").strip()
    if _META_PREFIX_RE.match(val):
        return _META_PREFIX_RE.sub("", val, count=1).strip()
    return val


def _normalize_csv_phone(raw_phone: str, default_country_code: str = "") -> str | None:
    cleaned = _clean_meta_value(raw_phone)
    if not cleaned:
        return None
    digits_only = re.sub(r"[\s\-\(\)\.]", "", cleaned)
    if default_country_code and not digits_only.startswith("+") and not digits_only.startswith("00"):
        cc = default_country_code.strip()
        if not cc.startswith("+"):
            cc = f"+{cc}"
        if digits_only.startswith("0"):
            digits_only = digits_only.lstrip("0")
        digits_only = f"{cc}{digits_only}"
    try:
        return normalize_phone_e164(digits_only)
    except ApplicationError:
        return None


def _parse_tags_input(raw_tags: Any) -> list[Any]:
    if not raw_tags:
        return []
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()]
    raw_str = str(raw_tags).strip()
    if not raw_str:
        return []
    if raw_str.startswith("["):
        try:
            parsed = json.loads(raw_str)
            if isinstance(parsed, list):
                return [str(t).strip() for t in parsed if str(t).strip()]
        except json.JSONDecodeError:
            pass
    return [part.strip() for part in raw_str.split(",") if part.strip()]


def _resolve_or_create_tags(tag_inputs: list[Any]) -> list[Tag]:
    tenant_id = require_tenant_id()
    resolved: list[Tag] = []
    for item in tag_inputs:
        name_or_id = str(item).strip()
        if not name_or_id:
            continue
        existing = Tag.objects.filter(name__iexact=name_or_id).first()
        if existing is None:
            try:
                existing = Tag.objects.filter(pk=name_or_id).first()
            except Exception:
                existing = None
        if existing is None:
            existing = Tag.objects.create(tenant_id=tenant_id, name=name_or_id)
        resolved.append(existing)
    return resolved


def preview_meta_leads_csv(
    *,
    raw_bytes: bytes,
    override_mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers, rows = parse_csv_upload(raw_bytes)
    suggested = infer_column_mapping(headers, override_mapping=override_mapping)
    return {
        "total_rows": len(rows),
        "detected_headers": headers,
        "suggested_mapping": suggested,
        "available_targets": AVAILABLE_MAPPING_TARGETS,
        "sample_rows": rows[:5],
    }


def import_meta_leads_csv(
    *,
    raw_bytes: bytes,
    actor: User | None = None,
    column_mapping: dict[str, str] | None = None,
    tags: Any = None,
    source_channel: str = "",
    source_form: str = "",
    default_country_code: str = "",
    trigger_workflows: bool = True,
    workflow_id: Any = None,
) -> dict[str, Any]:
    require_tenant_id()
    headers, rows = parse_csv_upload(raw_bytes)
    applied_mapping = infer_column_mapping(headers, override_mapping=column_mapping)
    tag_objs = _resolve_or_create_tags(_parse_tags_input(tags))

    explicit_workflow = None
    if workflow_id:
        from automation.models import Workflow
        explicit_workflow = Workflow.objects.filter(pk=workflow_id, status=Workflow.Status.ACTIVE).first()
        if explicit_workflow is None:
            raise ApplicationError(
                detail="Specified active workflow was not found.",
                code="workflow_not_found",
                status_code=status.HTTP_404_NOT_FOUND,
            )

    created_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0
    enrolled_count = 0
    errors: list[dict[str, Any]] = []

    for idx, row in enumerate(rows, start=2):
        extracted: dict[str, Any] = {}
        custom_fields: dict[str, Any] = {}
        raw_answers: dict[str, Any] = {}

        for header, target in applied_mapping.items():
            val = row.get(header, "").strip()
            if not val or target == "ignore":
                continue
            raw_answers[header] = val
            if target.startswith("custom_field:"):
                cf_key = target.split(":", 1)[1].strip()
                if cf_key:
                    custom_fields[cf_key] = val
            elif target in AVAILABLE_MAPPING_TARGETS:
                extracted[target] = val

        raw_email = str(extracted.get("email") or "").strip()
        norm_email = normalize_email(raw_email) if (raw_email and _EMAIL_RE.match(raw_email)) else None
        norm_phone = _normalize_csv_phone(
            str(extracted.get("phone") or ""),
            default_country_code=default_country_code,
        )

        if not norm_email and not norm_phone:
            skipped_count += 1
            errors.append(
                {
                    "row": idx,
                    "reason": "Row has neither a valid email address nor a valid phone number.",
                }
            )
            continue

        ext_id = _clean_meta_value(str(extracted.get("external_id") or ""))
        platform_val = str(extracted.get("platform") or "").strip().lower()
        row_source = (source_channel or "").strip()
        if not row_source:
            if platform_val in ("ig", "instagram"):
                row_source = "instagram_lead_ads"
            elif platform_val in ("fb", "facebook"):
                row_source = "facebook_lead_ads"
            else:
                row_source = "meta_lead_ads"

        acquired_at = None
        if extracted.get("acquired_at"):
            acquired_at = parse_datetime(str(extracted["acquired_at"]).strip())

        try:
            with transaction.atomic():
                contact_obj, created = ContactService.upsert_from_source(
                    first_name=str(extracted.get("first_name") or ""),
                    last_name=str(extracted.get("last_name") or ""),
                    full_name=str(extracted.get("full_name") or ""),
                    email=norm_email,
                    phone=norm_phone,
                    city=str(extracted.get("city") or ""),
                    country=str(extracted.get("country") or ""),
                    timezone_name=str(extracted.get("timezone") or "UTC"),
                    source_channel=row_source,
                    source_page=str(extracted.get("source_page") or ""),
                    source_form=str(extracted.get("source_form") or source_form or ""),
                    campaign=str(extracted.get("campaign") or ""),
                    ad_set=str(extracted.get("ad_set") or ""),
                    ad=str(extracted.get("ad") or ""),
                    external_id=ext_id,
                    custom_fields=custom_fields,
                    tags=tag_objs,
                    acquired_at=acquired_at,
                    raw_answers=raw_answers,
                    is_form_submission=bool(trigger_workflows),
                    actor=actor,
                )
                if explicit_workflow is not None:
                    from automation.services import EnrollmentService
                    _, enr_created = EnrollmentService.enroll(
                        workflow=explicit_workflow,
                        contact=contact_obj,
                    )
                    if enr_created:
                        enrolled_count += 1
            if created:
                created_count += 1
            else:
                updated_count += 1
        except Exception as exc:
            failed_count += 1
            errors.append(
                {
                    "row": idx,
                    "reason": str(getattr(exc, "detail", exc))[:300],
                }
            )

    return {
        "status": "completed",
        "total_rows": len(rows),
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "failed": failed_count,
        "enrolled": enrolled_count,
        "detected_headers": headers,
        "applied_mapping": applied_mapping,
        "errors": errors[:100],
    }
