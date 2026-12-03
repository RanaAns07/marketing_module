import uuid
from django.db.models import Count, Prefetch, Q, QuerySet
from rest_framework import status
from core.exceptions import ApplicationError
from core.models import Tenant
from enquiries.models import EnquiryForm, EnquiryFormField, EnquirySubmission


def _parse_uuid(val: str | uuid.UUID | None) -> uuid.UUID | None:
    if isinstance(val, uuid.UUID):
        return val
    try:
        return uuid.UUID(str(val).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def resolve_public_tenant(tenant_identifier: str | None) -> Tenant | None:
    if not tenant_identifier:
        return None
    clean = str(tenant_identifier).strip()
    if not clean:
        return None
    parsed = _parse_uuid(clean)
    if parsed is not None:
        tenant = Tenant.objects.filter(pk=parsed, is_active=True, deactivated_at__isnull=True).first()
        if tenant is not None:
            return tenant
        tenant = Tenant.objects.filter(
            Q(settings__gym_id=clean)
            | Q(settings__external_gym_id=clean)
            | Q(settings__fitverx_gym_id=clean)
            | Q(settings__tenant_id=clean),
            is_active=True,
            deactivated_at__isnull=True,
        ).first()
        if tenant is not None:
            return tenant
        tenant = Tenant.objects.filter(
            Q(settings__branding__tenant_id=clean)
            | Q(settings__brand_colors__tenant_id=clean),
            is_active=True,
            deactivated_at__isnull=True,
        ).first()
        if tenant is not None:
            return tenant
        from packages.models import Package
        pkg_tenant_id = (
            Package.unscoped_objects.filter(external_url__icontains=clean)
            .values_list("tenant_id", flat=True)
            .first()
        )
        if pkg_tenant_id is not None:
            return Tenant.objects.filter(
                pk=pkg_tenant_id,
                is_active=True,
                deactivated_at__isnull=True,
            ).first()
        return None
    return Tenant.objects.filter(slug__iexact=clean, is_active=True, deactivated_at__isnull=True).first()


def get_enquiry_forms_queryset(
    *,
    status_filter: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> QuerySet[EnquiryForm]:
    qs = (
        EnquiryForm.objects.select_related("tenant", "published_by", "target_workflow", "assignee")
        .prefetch_related(
            "default_tags",
            Prefetch("fields", queryset=EnquiryFormField.objects.order_by("order", "created_at")),
        )
        .annotate(fields_count=Count("fields", distinct=True))
        .order_by("-created_at", "-id")
    )
    if status_filter:
        qs = qs.filter(status=status_filter.strip().lower())
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    if search:
        term = search.strip()
        qs = qs.filter(
            Q(name__icontains=term)
            | Q(slug__icontains=term)
            | Q(title__icontains=term)
        )
    return qs


def get_enquiry_submissions_queryset(
    *,
    form_id: str | uuid.UUID | None = None,
    contact_id: str | uuid.UUID | None = None,
    status_filter: str | None = None,
    search: str | None = None,
) -> QuerySet[EnquirySubmission]:
    qs = (
        EnquirySubmission.objects.select_related("tenant", "form", "contact")
        .prefetch_related("responses")
        .order_by("-submitted_at", "-id")
    )
    if form_id:
        parsed = _parse_uuid(form_id)
        if parsed:
            qs = qs.filter(form_id=parsed)
    if contact_id:
        parsed = _parse_uuid(contact_id)
        if parsed:
            qs = qs.filter(contact_id=parsed)
    if status_filter:
        qs = qs.filter(status=status_filter.strip().lower())
    if search:
        term = search.strip()
        qs = qs.filter(
            Q(form_name_snapshot__icontains=term)
            | Q(form_slug_snapshot__icontains=term)
            | Q(contact__email__icontains=term)
            | Q(contact__full_name__icontains=term)
            | Q(responses__display_value__icontains=term)
        ).distinct()
    return qs


def get_public_published_enquiry_form(
    slug_or_id: str,
    *,
    tenant_identifier: str | None = None,
) -> EnquiryForm | None:
    clean = str(slug_or_id or "").strip()
    if not clean:
        return None

    qs = EnquiryForm.unscoped_objects.select_related("tenant").filter(
        is_active=True,
        status=EnquiryForm.Status.PUBLISHED,
        published_version__gt=0,
        tenant__is_active=True,
        tenant__deactivated_at__isnull=True,
    )

    if tenant_identifier:
        tenant = resolve_public_tenant(tenant_identifier)
        if tenant is None:
            return None
        qs = qs.filter(tenant=tenant)

    parsed_uuid = _parse_uuid(clean)
    if parsed_uuid is not None:
        return qs.filter(pk=parsed_uuid).first()

    matches = list(qs.filter(slug__iexact=clean)[:2])
    if not matches:
        return None
    if len(matches) > 1:
        raise ApplicationError(
            detail="Multiple tenants share this form slug. Specify the tenant slug or X-Tenant header.",
            code="ambiguous_form_slug",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return matches[0]
