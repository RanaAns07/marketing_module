from datetime import timedelta
import uuid
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from accounts.models import Membership, User
from contacts.models import Contact
from core.context import clear_current_tenant, set_current_tenant
from core.events import EventName
from core.models import Tenant
from messaging.models import Channel, Message, MessageTemplate
from messaging.selectors import get_broadcast_audience_queryset
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistNotificationSchedule,
    WaitlistRegistration,
)
from waitlists.services import (
    execute_waitlist_notification_schedule,
    retry_failed_waitlist_notification,
    sync_modality_availability,
)
from waitlists.tasks import (
    check_approaching_waitlist_launches_beat_task,
    process_due_waitlist_notifications_beat_task,
)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class WaitlistManagementAndAutomationTests(TestCase):
    def setUp(self):
        clear_current_tenant()
        self.tenant_a = Tenant.objects.create(
            name="North Fitness",
            slug=f"north-fit-{uuid.uuid4().hex[:6]}",
        )
        self.tenant_b = Tenant.objects.create(
            name="South Fitness",
            slug=f"south-fit-{uuid.uuid4().hex[:6]}",
        )
        self.user_a = User.objects.create_user(
            email=f"owner_a_{uuid.uuid4().hex[:6]}@test.com",
            password="Password123!",
            email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email=f"owner_b_{uuid.uuid4().hex[:6]}@test.com",
            password="Password123!",
            email_verified=True,
        )
        set_current_tenant(self.tenant_a)
        Membership.objects.create(tenant=self.tenant_a, user=self.user_a, role=Membership.Role.OWNER)
        set_current_tenant(self.tenant_b)
        Membership.objects.create(tenant=self.tenant_b, user=self.user_b, role=Membership.Role.OWNER)
        clear_current_tenant()

        self.client_a = APIClient()
        self.client_a.force_authenticate(user=self.user_a)
        self.client_a.credentials(HTTP_X_TENANT=str(self.tenant_a.id))

        self.client_b = APIClient()
        self.client_b.force_authenticate(user=self.user_b)
        self.client_b.credentials(HTTP_X_TENANT=str(self.tenant_b.id))

        self.public_client = APIClient()

    def tearDown(self):
        clear_current_tenant()

    def _create_waitlist(self, name="Yoga Coming Soon", slug="yoga-waitlist", modality_id="yoga", email_settings=None, launch_date=None):
        payload = {
            "name": name,
            "slug": slug,
            "description": "Be first to join Yoga classes.",
            "modality_id": modality_id,
            "modality_name": name,
            "modality_availability": "coming_soon",
            "status": "open",
            "is_active": True,
            "email_settings": email_settings or {},
        }
        if launch_date:
            payload["launch_date"] = launch_date.isoformat()
        resp = self.client_a.post("/api/v1/waitlists/", data=payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        return resp.data

    def test_waitlist_crud_modality_filter_and_registration_lifecycle(self):
        yoga = self._create_waitlist(name="Yoga Waitlist", slug="yoga", modality_id="yoga")
        boxing = self._create_waitlist(name="Boxing Waitlist", slug="boxing", modality_id="boxing")

        filtered = self.client_a.get("/api/v1/waitlists/?modality_id=yoga")
        self.assertEqual(filtered.status_code, status.HTTP_200_OK)
        rows = filtered.data["results"] if isinstance(filtered.data, dict) else filtered.data
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["modality_id"], "yoga")

        bad_mod = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/yoga/register/",
            data={"email": "member@example.com", "modality_id": "boxing"},
            format="json",
        )
        self.assertEqual(bad_mod.status_code, status.HTTP_400_BAD_REQUEST)

        reg_yoga = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/yoga/register/",
            data={
                "email": "member@example.com",
                "name": "Maya Lin",
                "phone": "+13125550111",
                "modality_id": "yoga",
                "marketing_consent": True,
            },
            format="json",
        )
        self.assertEqual(reg_yoga.status_code, status.HTTP_201_CREATED, reg_yoga.data)

        dup_yoga = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/yoga/register/",
            data={"email": "MEMBER@example.com", "modality_id": "yoga"},
            format="json",
        )
        self.assertEqual(dup_yoga.status_code, status.HTTP_409_CONFLICT)

        reg_boxing = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/boxing/register/",
            data={"email": "member@example.com", "modality_id": "boxing"},
            format="json",
        )
        self.assertEqual(reg_boxing.status_code, status.HTTP_201_CREATED)

        self.assertEqual(
            Contact.unscoped_objects.filter(tenant=self.tenant_a, email="member@example.com").count(),
            1,
        )

        set_current_tenant(self.tenant_a)
        audience = get_broadcast_audience_queryset({"waitlist_slug": "yoga"}, Channel.EMAIL)
        self.assertEqual(audience.count(), 1)
        clear_current_tenant()

        reg_obj = WaitlistRegistration.unscoped_objects.get(pk=reg_yoga.data["registration_id"])
        unsub = self.public_client.post(
            f"/api/v1/public/waitlists/unsubscribe/{reg_obj.unsubscribe_token}/"
        )
        self.assertEqual(unsub.status_code, status.HTTP_200_OK)
        reg_obj.refresh_from_db()
        self.assertEqual(reg_obj.status, WaitlistRegistration.Status.UNSUBSCRIBED)
        self.assertIsNotNone(reg_obj.unsubscribed_at)

        status_patch = self.client_a.patch(
            f"/api/v1/waitlists/registrations/{reg_boxing.data['registration_id']}/",
            data={"status": "converted"},
            format="json",
        )
        self.assertEqual(status_patch.status_code, status.HTTP_200_OK)
        self.assertEqual(status_patch.data["status"], "converted")

        export_resp = self.client_a.get(f"/api/v1/waitlists/{yoga['id']}/registrations/export/")
        self.assertEqual(export_resp.status_code, status.HTTP_200_OK)
        self.assertIn(b"member@example.com", export_resp.content)

        iso_resp = self.client_b.get(f"/api/v1/waitlists/{yoga['id']}/")
        self.assertEqual(iso_resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("waitlists.services.MessagingService.send")
    def test_confirmation_scheduled_launch_dedup_unsubscribe_and_retry(self, mock_send):
        def _fake_send(**kwargs):
            return Message.objects.create(
                contact=kwargs["contact"],
                channel=Channel.EMAIL,
                direction=Message.Direction.OUT,
                status=Message.Status.QUEUED,
                subject=kwargs.get("subject") or "Test",
                body=kwargs.get("body") or "Body",
                idempotency_key=kwargs.get("idempotency_key"),
            )

        mock_send.side_effect = _fake_send

        wl = self._create_waitlist(
            name="Pilates Reformer",
            slug="pilates-reformer",
            modality_id="pilates_reformer",
            email_settings={"send_confirmation_email": True},
        )
        wl_id = wl["id"]

        r1 = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/pilates-reformer/register/",
            data={"email": "sub1@example.com", "name": "Sub One", "marketing_consent": True},
            format="json",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertTrue(r1.data["confirmation_sent"])
        self.assertEqual(mock_send.call_count, 1)

        r2 = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/pilates-reformer/register/",
            data={"email": "noconsent@example.com", "name": "No Consent", "marketing_consent": False},
            format="json",
        )
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)

        r3 = self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/pilates-reformer/register/",
            data={"email": "unsub@example.com", "name": "Will Unsub", "marketing_consent": True},
            format="json",
        )
        reg3 = WaitlistRegistration.unscoped_objects.get(pk=r3.data["registration_id"])
        self.public_client.post(f"/api/v1/public/waitlists/unsubscribe/{reg3.unsubscribe_token}/")

        mock_send.reset_mock()

        sched_resp = self.client_a.post(
            f"/api/v1/waitlists/{wl_id}/schedules/",
            data={
                "notification_type": "scheduled_update",
                "subject": "Studio progress update",
                "body": "Equipment arrives next week!",
                "scheduled_for": (timezone.now() - timedelta(minutes=1)).isoformat(),
                "require_marketing_consent": True,
            },
            format="json",
        )
        self.assertEqual(sched_resp.status_code, status.HTTP_201_CREATED)
        sched_id = sched_resp.data["id"]

        set_current_tenant(self.tenant_a)
        exec_res = execute_waitlist_notification_schedule(sched_id)
        self.assertEqual(exec_res["sent"], 1)
        self.assertEqual(exec_res["skipped"], 2)
        self.assertEqual(mock_send.call_count, 1)

        dup_res = execute_waitlist_notification_schedule(sched_id)
        self.assertEqual(dup_res["status"], "skipped_or_locked")
        self.assertEqual(mock_send.call_count, 1)
        clear_current_tenant()

        mock_send.reset_mock()
        mock_send.side_effect = RuntimeError("SendGrid temporary error")
        announce_resp = self.client_a.post(
            f"/api/v1/waitlists/{wl_id}/announce-launch/",
            data={
                "subject": "We are live!",
                "body": "Book your first class now.",
                "dispatch_now": False,
            },
            format="json",
        )
        self.assertEqual(announce_resp.status_code, status.HTTP_201_CREATED)
        launch_sched_id = announce_resp.data["id"]

        wl_obj = Waitlist.unscoped_objects.get(pk=wl_id)
        self.assertEqual(wl_obj.modality_availability, Waitlist.ModalityAvailability.COMING_SOON)

        set_current_tenant(self.tenant_a)
        fail_res = execute_waitlist_notification_schedule(launch_sched_id)
        self.assertEqual(fail_res["failed"], 1)

        failed_hist = WaitlistNotificationHistory.objects.get(
            schedule_id=launch_sched_id,
            status=WaitlistNotificationHistory.Status.FAILED,
        )
        mock_send.side_effect = _fake_send
        retried = retry_failed_waitlist_notification(failed_hist)
        self.assertEqual(retried.status, WaitlistNotificationHistory.Status.QUEUED)
        self.assertEqual(retried.attempts, 2)
        self.assertIsNotNone(retried.message_id)

        sync_res = sync_modality_availability(
            modality_id="pilates_reformer",
            availability_status="available",
        )
        self.assertIn(str(wl_id), sync_res["updated_waitlists"])
        wl_obj.refresh_from_db()
        self.assertEqual(wl_obj.modality_availability, Waitlist.ModalityAvailability.AVAILABLE)
        clear_current_tenant()

    @patch("waitlists.tasks.publish")
    def test_approaching_launch_beat_task_emits_event_once(self, mock_publish):
        wl = self._create_waitlist(
            name="Boxing Launch",
            slug="boxing-launch",
            modality_id="boxing_launch",
            launch_date=timezone.now() + timedelta(days=2),
            email_settings={"launch_approaching_days_before": 3},
        )
        self.public_client.post(
            f"/api/v1/public/waitlists/{self.tenant_a.slug}/boxing-launch/register/",
            data={"email": "boxer@example.com", "name": "Rocky"},
            format="json",
        )
        res1 = check_approaching_waitlist_launches_beat_task()
        self.assertEqual(res1["waitlists_notified"], 1)
        self.assertTrue(mock_publish.called)
        self.assertEqual(mock_publish.call_args[0][0], EventName.WAITLIST_LAUNCH_APPROACHING)

        mock_publish.reset_mock()
        res2 = check_approaching_waitlist_launches_beat_task()
        self.assertEqual(res2["waitlists_notified"], 0)
        self.assertFalse(mock_publish.called)

    def test_public_waitlists_resolve_by_branding_tenant_id_and_top_level_gym_id(self):
        external_gym_id = "5771abc2-61a1-404a-8d29-d6ee4331cb6e"
        self.tenant_a.settings = {
            "branding": {
                "tenant_id": external_gym_id,
                "tenant_name": "FitVerx",
            }
        }
        self.tenant_a.save(update_fields=["settings", "updated_at"])
        self._create_waitlist(
            name="Pilates",
            slug="pilates",
            modality_id="pilates",
        )

        resp = self.public_client.get(f"/api/v1/public/waitlists/?tenant={external_gym_id}")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["slug"], "pilates")

        new_gym_id = "11111111-2222-3333-4444-555555555555"
        patch_resp = self.client_a.patch(
            "/api/v1/tenant/settings/",
            data={"gym_id": new_gym_id},
            format="json",
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_resp.data["gym_id"], new_gym_id)
        self.assertEqual(patch_resp.data["settings"]["gym_id"], new_gym_id)

        resp2 = self.public_client.get(f"/api/v1/public/waitlists/?tenant={new_gym_id}")
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp2.data), 1)
        self.assertEqual(resp2.data[0]["slug"], "pilates")

    def test_waitlist_registration_does_not_trigger_automation(self):
        self._create_waitlist(
            name="Yoga Waitlist",
            slug="yoga-waitlist",
            modality_id="yoga",
        )
        with patch("contacts.services.publish") as mock_contacts_publish, patch(
            "waitlists.services.publish"
        ) as mock_waitlists_publish:
            resp = self.public_client.post(
                f"/api/v1/public/waitlists/{self.tenant_a.slug}/yoga-waitlist/register/",
                data={"email": "yogi@example.com", "name": "Yogi"},
                format="json",
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
            mock_contacts_publish.assert_not_called()
            mock_waitlists_publish.assert_not_called()
