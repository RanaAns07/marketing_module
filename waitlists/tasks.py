from datetime import timedelta
from typing import Any
from celery import shared_task
from django.db import transaction
from django.utils import timezone
from core.context import TenantAwareTask, tenant_context
from core.events import EventName, publish
from core.models import Tenant
from waitlists.models import (
    Waitlist,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)
from waitlists.services import execute_waitlist_notification_schedule


@shared_task(
    base=TenantAwareTask,
    bind=True,
    max_retries=3,
    name="waitlists.tasks.process_waitlist_schedule_task",
)
def process_waitlist_schedule_task(self, tenant_id: str, schedule_id: str) -> dict[str, Any]:
    return execute_waitlist_notification_schedule(schedule_id)


@shared_task(name="waitlists.tasks.process_due_waitlist_notifications_beat_task")
def process_due_waitlist_notifications_beat_task() -> dict[str, Any]:
    now = timezone.now()
    tenant_ids = list(
        Tenant.objects.filter(is_active=True, deactivated_at__isnull=True).values_list("id", flat=True)
    )
    claimed = 0
    for tid in tenant_ids:
        with tenant_context(tid):
            with transaction.atomic():
                due_schedules = list(
                    WaitlistNotificationSchedule.objects.select_for_update(skip_locked=True).filter(
                        status=WaitlistNotificationSchedule.Status.SCHEDULED,
                        scheduled_for__lte=now,
                    )[:25]
                )
                for sched in due_schedules:
                    sched.status = WaitlistNotificationSchedule.Status.PROCESSING
                    sched.locked_at = now
                    sched.started_at = now
                    sched.save(update_fields=["status", "locked_at", "started_at", "updated_at"])
                    claimed += 1
                    tid_str = str(tid)
                    sid_str = str(sched.id)
                    transaction.on_commit(
                        lambda t=tid_str, s=sid_str: process_waitlist_schedule_task.apply_async(
                            args=[t, s],
                            queue="messaging",
                        )
                    )
    return {"tenants_scanned": len(tenant_ids), "schedules_claimed": claimed}


@shared_task(name="waitlists.tasks.check_approaching_waitlist_launches_beat_task")
def check_approaching_waitlist_launches_beat_task() -> dict[str, Any]:
    now = timezone.now()
    tenant_ids = list(
        Tenant.objects.filter(is_active=True, deactivated_at__isnull=True).values_list("id", flat=True)
    )
    waitlists_notified = 0
    for tid in tenant_ids:
        with tenant_context(tid):
            candidates = list(
                Waitlist.objects.filter(
                    is_active=True,
                    status__in=[Waitlist.Status.OPEN, Waitlist.Status.LAUNCHING_SOON],
                    launch_date__isnull=False,
                    launch_date__gt=now,
                )
            )
            for wl in candidates:
                cfg = dict(wl.email_settings or {})
                if cfg.get("approaching_notified_at"):
                    continue
                days_before = int(cfg.get("launch_approaching_days_before") or 3)
                if wl.launch_date <= now + timedelta(days=days_before):
                    cfg["approaching_notified_at"] = now.isoformat()
                    wl.email_settings = cfg
                    if wl.status == Waitlist.Status.OPEN:
                        wl.status = Waitlist.Status.LAUNCHING_SOON
                    wl.save(update_fields=["status", "email_settings", "updated_at"])
                    waitlists_notified += 1

                    regs = list(
                        WaitlistRegistration.objects.filter(
                            waitlist=wl,
                            status=WaitlistRegistration.Status.SUBSCRIBED,
                        ).select_related("contact")
                    )
                    for reg in regs:
                        if reg.contact_id:
                            publish(
                                EventName.WAITLIST_LAUNCH_APPROACHING,
                                tenant_id=tid,
                                contact_id=reg.contact_id,
                                payload={
                                    "waitlist_id": str(wl.id),
                                    "waitlist_slug": wl.slug,
                                    "waitlist_name": wl.name,
                                    "modality_id": wl.modality_id,
                                    "launch_date": wl.launch_date.isoformat(),
                                    "registration_id": str(reg.id),
                                },
                            )
    return {"tenants_scanned": len(tenant_ids), "waitlists_notified": waitlists_notified}
