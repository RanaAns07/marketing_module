import uuid
from django.db.models import Count, Q, QuerySet
from rest_framework import status
from core.exceptions import ApplicationError
from enquiries.selectors import resolve_public_tenant
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)


def _parse_uuid(val: str | uuid.UUID | None) -> uuid.UUID | None:
    if isinstance(val, uuid.UUID):
        return val
    try:
        return uuid.UUID(str(val).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def get_waitlists_queryset(
    *,
    modality_id: str | None = None,
    status_filter: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> QuerySet[Waitlist]:
    qs = (
        Waitlist.objects.select_related("tenant")
        .prefetch_related("default_tags")
        .annotate(
            registrations_count=Count("registrations", distinct=True),
            active_subscribers_count=Count(
                "registrations",
                filter=Q(registrations__status=WaitlistRegistration.Status.SUBSCRIBED),
                distinct=True,
            ),
        )
        .order_by("-created_at", "-id")
    )
    if modality_id:
        qs = qs.filter(modality_id__iexact=modality_id.strip())
    if status_filter:
        qs = qs.filter(status=status_filter.strip().lower())
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    if search:
        term = search.strip()
        qs = qs.filter(
            Q(name__icontains=term)
            | Q(slug__icontains=term)
            | Q(modality_id__icontains=term)
            | Q(modality_name__icontains=term)
        )
    return qs


def get_waitlist_registrations_queryset(
    *,
    waitlist: Waitlist | None = None,
    waitlist_id: str | uuid.UUID | None = None,
    status_filter: str | None = None,
    modality_id: str | None = None,
    search: str | None = None,
) -> QuerySet[WaitlistRegistration]:
    qs = WaitlistRegistration.objects.select_related("tenant", "waitlist", "contact").order_by(
        "-registered_at",
        "-id",
    )
    if waitlist is not None:
        qs = qs.filter(waitlist=waitlist)
    elif waitlist_id:
        parsed = _parse_uuid(waitlist_id)
        if parsed:
            qs = qs.filter(waitlist_id=parsed)
    if status_filter:
        qs = qs.filter(status=status_filter.strip().lower())
    if modality_id:
        qs = qs.filter(modality_id__iexact=modality_id.strip())
    if search:
        term = search.strip()
        qs = qs.filter(
            Q(email__icontains=term)
            | Q(name__icontains=term)
            | Q(phone__icontains=term)
            | Q(modality_id__icontains=term)
        )
    return qs


def get_waitlist_notification_history_queryset(
    *,
    waitlist: Waitlist | None = None,
    registration_id: str | uuid.UUID | None = None,
) -> QuerySet[WaitlistNotificationHistory]:
    qs = WaitlistNotificationHistory.objects.select_related(
        "tenant",
        "waitlist",
        "registration",
        "schedule",
        "message",
    ).order_by("-created_at", "-id")
    if waitlist is not None:
        qs = qs.filter(waitlist=waitlist)
    if registration_id:
        parsed = _parse_uuid(registration_id)
        if parsed:
            qs = qs.filter(registration_id=parsed)
    return qs


def get_waitlist_schedules_queryset(*, waitlist: Waitlist) -> QuerySet[WaitlistNotificationSchedule]:
    return WaitlistNotificationSchedule.objects.select_related(
        "tenant",
        "waitlist",
        "template",
        "created_by",
    ).filter(waitlist=waitlist)


def get_public_waitlists_queryset(
    *,
    tenant_identifier: str | None,
    modality_id: str | None = None,
) -> QuerySet[Waitlist]:
    tenant = resolve_public_tenant(tenant_identifier)
    if tenant is None:
        return Waitlist.unscoped_objects.none()
    qs = Waitlist.unscoped_objects.filter(
        tenant=tenant,
        is_active=True,
        status__in=[
            Waitlist.Status.OPEN,
            Waitlist.Status.LAUNCHING_SOON,
        ],
    ).order_by("name", "-created_at")
    if modality_id:
        qs = qs.filter(modality_id__iexact=modality_id.strip())
    return qs


def get_public_waitlist(
    slug_or_id: str,
    *,
    tenant_identifier: str | None = None,
) -> Waitlist | None:
    clean = str(slug_or_id or "").strip()
    if not clean:
        return None
    qs = Waitlist.unscoped_objects.select_related("tenant").filter(
        is_active=True,
        tenant__is_active=True,
        tenant__deactivated_at__isnull=True,
    )
    if tenant_identifier:
        tenant = resolve_public_tenant(tenant_identifier)
        if tenant is None:
            return None
        qs = qs.filter(tenant=tenant)

    parsed = _parse_uuid(clean)
    if parsed is not None:
        return qs.filter(pk=parsed).first()

    matches = list(qs.filter(slug__iexact=clean)[:2])
    if not matches:
        return None
    if len(matches) > 1:
        raise ApplicationError(
            detail="Multiple tenants share this waitlist slug. Specify tenant slug or X-Tenant header.",
            code="ambiguous_waitlist_slug",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return matches[0]
