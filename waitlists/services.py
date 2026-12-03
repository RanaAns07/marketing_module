from typing import Any
import uuid
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import status as status_codes
from accounts.models import User
from contacts.models import Contact, Tag
from contacts.services import (
    ContactService,
    log_contact_activity,
    normalize_email,
    normalize_phone_e164,
)
from contacts.models import Activity
from core.context import require_tenant, require_tenant_id, tenant_context
from core.events import EventName, publish
from core.exceptions import ApplicationError
from enquiries.services import _is_valid_email
from messaging.models import Channel, Message, MessageTemplate
from messaging.services import MessagingService
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)


def _generate_unique_waitlist_slug(name: str, tenant_id: uuid.UUID, exclude_id: uuid.UUID | None = None) -> str:
    base = slugify(name or "waitlist")[:120] or "waitlist"
    candidate = base
    counter = 1
    while True:
        qs = Waitlist.unscoped_objects.filter(tenant_id=tenant_id, slug=candidate)
        if exclude_id is not None:
            qs = qs.exclude(pk=exclude_id)
        if not qs.exists():
            return candidate
        candidate = f"{base}-{counter}"
        counter += 1


def build_waitlist_unsubscribe_url(token: str) -> str:
    base = str(getattr(settings, "PUBLIC_BASE_URL", "") or getattr(settings, "FRONTEND_BASE_URL", "") or "").strip().rstrip("/")
    if base:
        return f"{base}/api/v1/public/waitlists/unsubscribe/{token}/"
    return f"/api/v1/public/waitlists/unsubscribe/{token}/"


def build_public_waitlist_payload(waitlist: Waitlist) -> dict[str, Any]:
    return {
        "slug": waitlist.slug,
        "name": waitlist.name,
        "description": waitlist.description,
        "modality_id": waitlist.modality_id,
        "modality_name": waitlist.modality_name,
        "modality_availability": waitlist.modality_availability,
        "status": waitlist.status,
        "launch_date": waitlist.launch_date.isoformat() if waitlist.launch_date else None,
        "extra_fields_schema": waitlist.extra_fields_schema or [],
    }


@transaction.atomic
def create_waitlist(
    *,
    name: str,
    modality_id: str,
    slug: str | None = None,
    description: str = "",
    modality_name: str = "",
    modality_availability: str = Waitlist.ModalityAvailability.COMING_SOON,
    status: str = Waitlist.Status.OPEN,
    launch_date: Any = None,
    is_active: bool = True,
    extra_fields_schema: list[Any] | None = None,
    email_settings: dict[str, Any] | None = None,
    default_tag_ids: list[Any] | None = None,
) -> Waitlist:
    tenant = require_tenant()
    clean_name = (name or "").strip()
    clean_mod = (modality_id or "").strip()
    if not clean_name:
        raise ApplicationError(
            detail="Waitlist name is required.",
            code="missing_waitlist_name",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )
    if not clean_mod:
        raise ApplicationError(
            detail="modality_id is required.",
            code="missing_modality_id",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    if slug and str(slug).strip():
        final_slug = slugify(str(slug).strip())
        if Waitlist.unscoped_objects.filter(tenant_id=tenant.id, slug=final_slug).exists():
            raise ApplicationError(
                detail=f"A waitlist with slug '{final_slug}' already exists in this tenant.",
                code="duplicate_waitlist_slug",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
    else:
        final_slug = _generate_unique_waitlist_slug(clean_name, tenant.id)

    waitlist = Waitlist.objects.create(
        tenant=tenant,
        name=clean_name,
        slug=final_slug,
        description=description or "",
        modality_id=clean_mod,
        modality_name=(modality_name or clean_name).strip(),
        modality_availability=modality_availability or Waitlist.ModalityAvailability.COMING_SOON,
        status=status or Waitlist.Status.OPEN,
        launch_date=launch_date,
        is_active=bool(is_active),
        extra_fields_schema=list(extra_fields_schema or []),
        email_settings=dict(email_settings or {}),
    )

    if default_tag_ids:
        tags = Tag.objects.filter(pk__in=default_tag_ids)
        waitlist.default_tags.set(tags)

    return waitlist


@transaction.atomic
def update_waitlist(*, waitlist: Waitlist, **changes: Any) -> Waitlist:
    tenant_id = require_tenant_id()
    update_fields = ["updated_at"]

    if "name" in changes and changes["name"] is not None:
        waitlist.name = str(changes["name"]).strip()
        update_fields.append("name")
    if "slug" in changes and changes["slug"] is not None:
        clean_slug = slugify(str(changes["slug"]).strip())
        if Waitlist.unscoped_objects.filter(tenant_id=tenant_id, slug=clean_slug).exclude(pk=waitlist.pk).exists():
            raise ApplicationError(
                detail=f"A waitlist with slug '{clean_slug}' already exists.",
                code="duplicate_waitlist_slug",
                status_code=status_codes.HTTP_400_BAD_REQUEST,
            )
        waitlist.slug = clean_slug
        update_fields.append("slug")
    if "description" in changes and changes["description"] is not None:
        waitlist.description = changes["description"]
        update_fields.append("description")
    if "modality_id" in changes and changes["modality_id"] is not None:
        waitlist.modality_id = str(changes["modality_id"]).strip()
        update_fields.append("modality_id")
    if "modality_name" in changes and changes["modality_name"] is not None:
        waitlist.modality_name = str(changes["modality_name"]).strip()
        update_fields.append("modality_name")
    if "modality_availability" in changes and changes["modality_availability"] is not None:
        waitlist.modality_availability = changes["modality_availability"]
        update_fields.append("modality_availability")
    if "status" in changes and changes["status"] is not None:
        waitlist.status = changes["status"]
        update_fields.append("status")
    if "launch_date" in changes:
        waitlist.launch_date = changes["launch_date"]
        update_fields.append("launch_date")
    if "is_active" in changes and changes["is_active"] is not None:
        waitlist.is_active = bool(changes["is_active"])
        update_fields.append("is_active")
    if "extra_fields_schema" in changes and changes["extra_fields_schema"] is not None:
        waitlist.extra_fields_schema = list(changes["extra_fields_schema"])
        update_fields.append("extra_fields_schema")
    if "email_settings" in changes and changes["email_settings"] is not None:
        merged = dict(waitlist.email_settings or {})
        merged.update(changes["email_settings"])
        waitlist.email_settings = merged
        update_fields.append("email_settings")

    waitlist.save(update_fields=list(dict.fromkeys(update_fields)))

    if "default_tag_ids" in changes and changes["default_tag_ids"] is not None:
        tags = Tag.objects.filter(pk__in=changes["default_tag_ids"])
        waitlist.default_tags.set(tags)

    return waitlist


@transaction.atomic
def sync_modality_availability(
    *,
    modality_id: str,
    availability_status: str,
    modality_name: str = "",
    launch_date: Any = None,
) -> dict[str, Any]:
    require_tenant_id()
    clean_mod = str(modality_id or "").strip()
    norm_avail = str(availability_status or "").strip().lower()
    if norm_avail not in Waitlist.ModalityAvailability.values:
        raise ApplicationError(
            detail=f"Unsupported modality availability status '{availability_status}'.",
            code="invalid_modality_availability",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )
    waitlists = list(Waitlist.objects.filter(modality_id__iexact=clean_mod))
    updated_ids: list[str] = []
    for wl in waitlists:
        wl.modality_availability = norm_avail
        u_fields = ["modality_availability", "updated_at"]
        if modality_name:
            wl.modality_name = modality_name.strip()
            u_fields.append("modality_name")
        if launch_date is not None:
            wl.launch_date = launch_date
            u_fields.append("launch_date")
        wl.save(update_fields=u_fields)
        updated_ids.append(str(wl.id))
    return {
        "modality_id": clean_mod,
        "modality_availability": norm_avail,
        "updated_waitlists": updated_ids,
    }


@transaction.atomic
def register_for_waitlist(
    *,
    waitlist: Waitlist,
    email: str,
    name: str = "",
    phone: str = "",
    modality_id: str | None = None,
    additional_data: dict[str, Any] | None = None,
    marketing_consent: bool = True,
    source: str = "website",
    source_url: str = "",
    utm_data: dict[str, Any] | None = None,
    ip_address: str | None = None,
    honeypot: str = "",
) -> dict[str, Any]:
    if honeypot and str(honeypot).strip():
        return {
            "status": "subscribed",
            "registration_id": str(uuid.uuid4()),
            "waitlist_slug": waitlist.slug,
            "modality_id": waitlist.modality_id,
            "confirmation_sent": False,
        }

    if not waitlist.is_active or waitlist.status in (Waitlist.Status.DRAFT, Waitlist.Status.CLOSED):
        raise ApplicationError(
            detail="This waitlist is not currently accepting registrations.",
            code="waitlist_not_open",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    clean_mod = str(modality_id or waitlist.modality_id).strip()
    if clean_mod.lower() != waitlist.modality_id.strip().lower():
        raise ApplicationError(
            detail=f"Modality '{clean_mod}' does not match waitlist modality '{waitlist.modality_id}'.",
            code="modality_mismatch",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    norm_email = normalize_email(email)
    if not norm_email or not _is_valid_email(norm_email):
        raise ApplicationError(
            detail="A valid email address is required to join the waitlist.",
            code="invalid_email_format",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    norm_phone = ""
    if phone and str(phone).strip():
        norm_phone = normalize_phone_e164(phone) or ""

    with tenant_context(waitlist.tenant_id):
        existing_active = (
            WaitlistRegistration.objects.select_for_update()
            .filter(waitlist=waitlist, email=norm_email)
            .exclude(status=WaitlistRegistration.Status.UNSUBSCRIBED)
            .first()
        )
        if existing_active is not None:
            raise ApplicationError(
                detail="This email address is already registered on this waitlist.",
                code="duplicate_waitlist_registration",
                status_code=status_codes.HTTP_409_CONFLICT,
            )

        utm = dict(utm_data or {})
        default_tags = list(waitlist.default_tags.all())
        contact, _ = ContactService.upsert_from_source(
            full_name=(name or "").strip(),
            email=norm_email,
            phone=norm_phone or None,
            source_channel=(source or "waitlist").strip(),
            source_page=waitlist.slug,
            source_form=f"waitlist:{waitlist.slug}",
            campaign=str(utm.get("utm_campaign") or ""),
            ad_set=str(utm.get("utm_content") or ""),
            ad=str(utm.get("utm_term") or ""),
            custom_fields={
                f"waitlist_{waitlist.modality_id}": "subscribed",
                **(additional_data or {}),
            },
            tags=default_tags,
            is_form_submission=False,
        )

        now = timezone.now()
        try:
            registration = WaitlistRegistration.objects.create(
                tenant_id=waitlist.tenant_id,
                waitlist=waitlist,
                contact=contact,
                email=norm_email,
                name=(name or "").strip() or contact.full_name,
                phone=norm_phone,
                modality_id=waitlist.modality_id,
                additional_data=dict(additional_data or {}),
                marketing_consent=bool(marketing_consent),
                consent_recorded_at=now if marketing_consent else None,
                status=WaitlistRegistration.Status.SUBSCRIBED,
                source=(source or "website").strip(),
                source_url=source_url or "",
                ip_address=ip_address,
                utm_data=utm,
                registered_at=now,
            )
        except IntegrityError as exc:
            raise ApplicationError(
                detail="This email address is already registered on this waitlist.",
                code="duplicate_waitlist_registration",
                status_code=status_codes.HTTP_409_CONFLICT,
            ) from exc

        log_contact_activity(
            contact=contact,
            activity_type=Activity.ActivityType.FORM_SUBMISSION,
            description=f"Joined waitlist '{waitlist.name}' ({waitlist.modality_id}).",
            metadata={
                "waitlist_id": str(waitlist.id),
                "waitlist_slug": waitlist.slug,
                "modality_id": waitlist.modality_id,
                "registration_id": str(registration.id),
            },
        )

        publish(
            EventName.WAITLIST_REGISTRATION_CREATED,
            tenant_id=waitlist.tenant_id,
            contact_id=contact.id,
            payload={
                "waitlist_id": str(waitlist.id),
                "waitlist_slug": waitlist.slug,
                "waitlist_name": waitlist.name,
                "modality_id": waitlist.modality_id,
                "registration_id": str(registration.id),
                "email": norm_email,
                "marketing_consent": bool(marketing_consent),
            },
        )

        email_cfg = waitlist.email_settings or {}
        confirmation_sent = False
        if email_cfg.get("send_confirmation_email", False):
            hist = send_waitlist_notification_to_registration(
                registration=registration,
                notification_type=WaitlistNotificationSchedule.NotificationType.CONFIRMATION,
                subject=email_cfg.get("confirmation_subject") or f"You're on the {waitlist.name} waitlist!",
                body=email_cfg.get("confirmation_body")
                or f"Hi {{{{first_name}}}}, thanks for joining the {waitlist.name} waitlist! We'll notify you as soon as it's available.",
                template_id=email_cfg.get("confirmation_template_id"),
                idempotency_key=f"wl_confirm:{registration.id}",
                require_marketing_consent=False,
            )
            confirmation_sent = hist is not None and hist.status in (
                WaitlistNotificationHistory.Status.QUEUED,
                WaitlistNotificationHistory.Status.SENT,
                WaitlistNotificationHistory.Status.DELIVERED,
            )

        return {
            "status": registration.status,
            "registration_id": str(registration.id),
            "waitlist_slug": waitlist.slug,
            "modality_id": waitlist.modality_id,
            "confirmation_sent": confirmation_sent,
        }


@transaction.atomic
def update_waitlist_registration_status(
    *,
    registration: WaitlistRegistration,
    new_status: str,
) -> WaitlistRegistration:
    require_tenant_id()
    if new_status not in WaitlistRegistration.Status.values:
        raise ApplicationError(
            detail=f"Invalid registration status '{new_status}'.",
            code="invalid_registration_status",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    old_status = registration.status
    if old_status == new_status:
        return registration

    now = timezone.now()
    registration.status = new_status
    u_fields = ["status", "updated_at"]
    if new_status == WaitlistRegistration.Status.NOTIFIED:
        registration.notified_at = now
        u_fields.append("notified_at")
    elif new_status == WaitlistRegistration.Status.CONVERTED:
        registration.converted_at = now
        u_fields.append("converted_at")
    elif new_status == WaitlistRegistration.Status.UNSUBSCRIBED:
        registration.unsubscribed_at = now
        u_fields.append("unsubscribed_at")

    try:
        registration.save(update_fields=u_fields)
    except IntegrityError as exc:
        raise ApplicationError(
            detail="Another active registration already exists for this email on this waitlist.",
            code="duplicate_waitlist_registration",
            status_code=status_codes.HTTP_409_CONFLICT,
        ) from exc

    payload = {
        "waitlist_id": str(registration.waitlist_id),
        "waitlist_slug": registration.waitlist.slug,
        "modality_id": registration.modality_id,
        "registration_id": str(registration.id),
        "old_status": old_status,
        "new_status": new_status,
    }
    publish(
        EventName.WAITLIST_REGISTRATION_UPDATED,
        tenant_id=registration.tenant_id,
        contact_id=registration.contact_id,
        payload=payload,
    )
    if new_status == WaitlistRegistration.Status.UNSUBSCRIBED:
        publish(
            EventName.WAITLIST_REGISTRATION_UNSUBSCRIBED,
            tenant_id=registration.tenant_id,
            contact_id=registration.contact_id,
            payload=payload,
        )
    return registration


@transaction.atomic
def unsubscribe_by_token(token: str) -> WaitlistRegistration:
    clean = str(token or "").strip()
    reg = (
        WaitlistRegistration.unscoped_objects.select_related("waitlist", "contact", "tenant")
        .filter(unsubscribe_token=clean)
        .first()
    )
    if reg is None:
        raise ApplicationError(
            detail="Invalid or unknown waitlist unsubscribe token.",
            code="invalid_unsubscribe_token",
            status_code=status_codes.HTTP_404_NOT_FOUND,
        )
    with tenant_context(reg.tenant_id):
        if reg.status == WaitlistRegistration.Status.UNSUBSCRIBED:
            return reg
        return update_waitlist_registration_status(
            registration=reg,
            new_status=WaitlistRegistration.Status.UNSUBSCRIBED,
        )


def send_waitlist_notification_to_registration(
    *,
    registration: WaitlistRegistration,
    notification_type: str,
    subject: str = "",
    body: str = "",
    template: MessageTemplate | None = None,
    template_id: Any = None,
    schedule: WaitlistNotificationSchedule | None = None,
    idempotency_key: str,
    require_marketing_consent: bool = True,
) -> WaitlistNotificationHistory:
    tenant_id = require_tenant_id()

    existing = WaitlistNotificationHistory.objects.filter(
        idempotency_key=idempotency_key,
    ).first()
    if existing is not None:
        return existing

    waitlist = registration.waitlist
    contact = registration.contact

    if registration.status == WaitlistRegistration.Status.UNSUBSCRIBED:
        return WaitlistNotificationHistory.objects.create(
            tenant_id=tenant_id,
            waitlist=waitlist,
            registration=registration,
            schedule=schedule,
            notification_type=notification_type,
            recipient_email=registration.email,
            subject=subject or "",
            idempotency_key=idempotency_key,
            status=WaitlistNotificationHistory.Status.SKIPPED,
            error="Registration is unsubscribed.",
        )

    if require_marketing_consent and not registration.marketing_consent:
        return WaitlistNotificationHistory.objects.create(
            tenant_id=tenant_id,
            waitlist=waitlist,
            registration=registration,
            schedule=schedule,
            notification_type=notification_type,
            recipient_email=registration.email,
            subject=subject or "",
            idempotency_key=idempotency_key,
            status=WaitlistNotificationHistory.Status.SKIPPED,
            error="Marketing consent not granted.",
        )

    if contact is None:
        contact, _ = ContactService.upsert_from_source(
            full_name=registration.name,
            email=registration.email,
            phone=registration.phone or None,
            source_channel="waitlist",
            source_page=waitlist.slug,
        )
        registration.contact = contact
        registration.save(update_fields=["contact", "updated_at"])

    if contact.email_subscription == Contact.SubscriptionStatus.UNSUBSCRIBED:
        return WaitlistNotificationHistory.objects.create(
            tenant_id=tenant_id,
            waitlist=waitlist,
            registration=registration,
            schedule=schedule,
            notification_type=notification_type,
            recipient_email=registration.email,
            subject=subject or "",
            idempotency_key=idempotency_key,
            status=WaitlistNotificationHistory.Status.SKIPPED,
            error="Contact has unsubscribed from emails.",
        )

    resolved_template = template
    if resolved_template is None and template_id:
        resolved_template = MessageTemplate.objects.filter(pk=template_id, active=True).first()

    eff_subject = subject or (resolved_template.subject if resolved_template else "") or f"Update on {waitlist.name}"
    eff_body = body or (resolved_template.body if resolved_template else "")
    unsub_url = build_waitlist_unsubscribe_url(registration.unsubscribe_token)
    extra_ctx = {
        "waitlist_name": waitlist.name,
        "modality_id": waitlist.modality_id,
        "modality_name": waitlist.modality_name or waitlist.name,
        "launch_date": waitlist.launch_date.strftime("%Y-%m-%d") if waitlist.launch_date else "",
        "waitlist_unsubscribe_url": unsub_url,
    }

    try:
        msg = MessagingService.send(
            contact=contact,
            channel=Channel.EMAIL,
            subject=eff_subject,
            body=eff_body if resolved_template is None else "",
            template=resolved_template,
            source=Message.Source.WORKFLOW,
            idempotency_key=idempotency_key,
            extra_context=extra_ctx,
            metadata={
                "waitlist_id": str(waitlist.id),
                "waitlist_registration_id": str(registration.id),
                "waitlist_notification_type": notification_type,
                "waitlist_unsubscribe_url": unsub_url,
            },
        )
        hist = WaitlistNotificationHistory.objects.create(
            tenant_id=tenant_id,
            waitlist=waitlist,
            registration=registration,
            schedule=schedule,
            notification_type=notification_type,
            recipient_email=registration.email,
            subject=msg.subject or eff_subject,
            message=msg,
            idempotency_key=idempotency_key,
            status=WaitlistNotificationHistory.Status.QUEUED,
            sent_at=timezone.now(),
        )
        if (
            notification_type == WaitlistNotificationSchedule.NotificationType.LAUNCH_ANNOUNCEMENT
            and registration.status == WaitlistRegistration.Status.SUBSCRIBED
        ):
            update_waitlist_registration_status(
                registration=registration,
                new_status=WaitlistRegistration.Status.NOTIFIED,
            )
        return hist
    except Exception as exc:
        return WaitlistNotificationHistory.objects.create(
            tenant_id=tenant_id,
            waitlist=waitlist,
            registration=registration,
            schedule=schedule,
            notification_type=notification_type,
            recipient_email=registration.email,
            subject=eff_subject,
            idempotency_key=idempotency_key,
            status=WaitlistNotificationHistory.Status.FAILED,
            error=str(exc)[:1000],
        )


@transaction.atomic
def create_waitlist_notification_schedule(
    *,
    waitlist: Waitlist,
    notification_type: str = WaitlistNotificationSchedule.NotificationType.SCHEDULED_UPDATE,
    subject: str = "",
    body: str = "",
    template_id: Any = None,
    scheduled_for: Any = None,
    require_marketing_consent: bool = True,
    created_by: User | None = None,
) -> WaitlistNotificationSchedule:
    tenant_id = require_tenant_id()
    tpl = None
    if template_id:
        tpl = MessageTemplate.objects.filter(pk=template_id, channel=Channel.EMAIL).first()
        if tpl is None:
            raise ApplicationError(
                detail="Specified email template not found.",
                code="template_not_found",
                status_code=status_codes.HTTP_404_NOT_FOUND,
            )

    if tpl is None and not (body or "").strip():
        raise ApplicationError(
            detail="Either template_id or body is required for a waitlist notification.",
            code="missing_notification_content",
            status_code=status_codes.HTTP_400_BAD_REQUEST,
        )

    return WaitlistNotificationSchedule.objects.create(
        tenant_id=tenant_id,
        waitlist=waitlist,
        notification_type=notification_type,
        template=tpl,
        subject=subject or (tpl.subject if tpl else ""),
        body=body or "",
        scheduled_for=scheduled_for or timezone.now(),
        status=WaitlistNotificationSchedule.Status.SCHEDULED,
        require_marketing_consent=bool(require_marketing_consent),
        created_by=created_by,
    )


@transaction.atomic
def trigger_waitlist_launch_announcement(
    *,
    waitlist: Waitlist,
    subject: str = "",
    body: str = "",
    template_id: Any = None,
    scheduled_for: Any = None,
    require_marketing_consent: bool = True,
    created_by: User | None = None,
    dispatch_now: bool = True,
) -> WaitlistNotificationSchedule:
    schedule = create_waitlist_notification_schedule(
        waitlist=waitlist,
        notification_type=WaitlistNotificationSchedule.NotificationType.LAUNCH_ANNOUNCEMENT,
        subject=subject or f"{waitlist.name} is now launching!",
        body=body or ("" if template_id else f"Hi {{{{first_name}}}}, great news — {waitlist.name} is launching!"),
        template_id=template_id,
        scheduled_for=scheduled_for or timezone.now(),
        require_marketing_consent=require_marketing_consent,
        created_by=created_by,
    )

    email_cfg = dict(waitlist.email_settings or {})
    email_cfg["launch_announced_at"] = timezone.now().isoformat()
    waitlist.email_settings = email_cfg
    if waitlist.status in (Waitlist.Status.OPEN, Waitlist.Status.LAUNCHING_SOON):
        waitlist.status = Waitlist.Status.LAUNCHED
    waitlist.save(update_fields=["status", "email_settings", "updated_at"])

    active_regs = list(
        WaitlistRegistration.objects.filter(
            waitlist=waitlist,
            status__in=[
                WaitlistRegistration.Status.SUBSCRIBED,
                WaitlistRegistration.Status.NOTIFIED,
            ],
        ).select_related("contact")
    )
    for reg in active_regs:
        if reg.contact_id:
            publish(
                EventName.WAITLIST_LAUNCH_ANNOUNCED,
                tenant_id=waitlist.tenant_id,
                contact_id=reg.contact_id,
                payload={
                    "waitlist_id": str(waitlist.id),
                    "waitlist_slug": waitlist.slug,
                    "waitlist_name": waitlist.name,
                    "modality_id": waitlist.modality_id,
                    "registration_id": str(reg.id),
                    "schedule_id": str(schedule.id),
                },
            )

    if dispatch_now and (scheduled_for is None or scheduled_for <= timezone.now()):
        def _enqueue():
            from waitlists.tasks import process_waitlist_schedule_task
            try:
                process_waitlist_schedule_task.apply_async(
                    args=[str(waitlist.tenant_id), str(schedule.id)],
                    queue="messaging",
                )
            except Exception:
                process_waitlist_schedule_task(str(waitlist.tenant_id), str(schedule.id))

        transaction.on_commit(_enqueue)

    return schedule


def execute_waitlist_notification_schedule(schedule_id: str | uuid.UUID) -> dict[str, Any]:
    tenant_id = require_tenant_id()
    now = timezone.now()

    with transaction.atomic():
        schedule = (
            WaitlistNotificationSchedule.objects.select_for_update(skip_locked=True)
            .select_related("waitlist", "template")
            .filter(
                pk=schedule_id,
                status__in=[
                    WaitlistNotificationSchedule.Status.SCHEDULED,
                    WaitlistNotificationSchedule.Status.PROCESSING,
                ],
            )
            .first()
        )
        if schedule is None:
            return {"status": "skipped_or_locked", "schedule_id": str(schedule_id)}
        if schedule.status == WaitlistNotificationSchedule.Status.COMPLETED:
            return {"status": "already_completed", "schedule_id": str(schedule_id)}
        schedule.status = WaitlistNotificationSchedule.Status.PROCESSING
        schedule.locked_at = now
        if schedule.started_at is None:
            schedule.started_at = now
        schedule.save(update_fields=["status", "locked_at", "started_at", "updated_at"])

    registrations = list(
        WaitlistRegistration.objects.select_related("waitlist", "contact")
        .filter(waitlist=schedule.waitlist)
        .exclude(status=WaitlistRegistration.Status.CONVERTED)
    )

    sent_count = 0
    failed_count = 0
    skipped_count = 0

    for reg in registrations:
        idemp_key = f"wl_sched:{schedule.id}:reg:{reg.id}"
        hist = send_waitlist_notification_to_registration(
            registration=reg,
            notification_type=schedule.notification_type,
            subject=schedule.subject,
            body=schedule.body,
            template=schedule.template,
            schedule=schedule,
            idempotency_key=idemp_key,
            require_marketing_consent=schedule.require_marketing_consent,
        )
        if hist.status == WaitlistNotificationHistory.Status.SKIPPED:
            skipped_count += 1
        elif hist.status == WaitlistNotificationHistory.Status.FAILED:
            failed_count += 1
        else:
            sent_count += 1

    schedule.total_recipients = len(registrations)
    schedule.sent_count = sent_count
    schedule.failed_count = failed_count
    schedule.skipped_count = skipped_count
    schedule.status = (
        WaitlistNotificationSchedule.Status.FAILED
        if (len(registrations) > 0 and sent_count == 0 and failed_count > 0)
        else WaitlistNotificationSchedule.Status.COMPLETED
    )
    schedule.completed_at = timezone.now()
    schedule.locked_at = None
    schedule.save(
        update_fields=[
            "total_recipients",
            "sent_count",
            "failed_count",
            "skipped_count",
            "status",
            "completed_at",
            "locked_at",
            "updated_at",
        ]
    )

    return {
        "status": schedule.status,
        "schedule_id": str(schedule.id),
        "total": len(registrations),
        "sent": sent_count,
        "failed": failed_count,
        "skipped": skipped_count,
    }


@transaction.atomic
def retry_failed_waitlist_notification(history: WaitlistNotificationHistory) -> WaitlistNotificationHistory:
    require_tenant_id()
    if history.status != WaitlistNotificationHistory.Status.FAILED:
        return history

    reg = history.registration
    waitlist = history.waitlist
    contact = reg.contact
    if contact is None or reg.status == WaitlistRegistration.Status.UNSUBSCRIBED:
        history.status = WaitlistNotificationHistory.Status.SKIPPED
        history.error = "Cannot retry: registration unsubscribed or contact missing."
        history.save(update_fields=["status", "error", "updated_at"])
        return history

    schedule = history.schedule
    tpl = schedule.template if schedule else None
    body = schedule.body if schedule else ""
    if not tpl and not body:
        body = f"Update regarding {waitlist.name}."

    retry_idemp = f"{history.idempotency_key}:retry:{history.attempts + 1}"
    try:
        msg = MessagingService.send(
            contact=contact,
            channel=Channel.EMAIL,
            subject=history.subject or f"Update on {waitlist.name}",
            body=body if tpl is None else "",
            template=tpl,
            source=Message.Source.WORKFLOW,
            idempotency_key=retry_idemp,
        )
        history.message = msg
        history.status = WaitlistNotificationHistory.Status.QUEUED
        history.error = ""
        history.attempts += 1
        history.sent_at = timezone.now()
        history.save(update_fields=["message", "status", "error", "attempts", "sent_at", "updated_at"])
    except Exception as exc:
        history.attempts += 1
        history.error = str(exc)[:1000]
        history.save(update_fields=["attempts", "error", "updated_at"])
    return history
