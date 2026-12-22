import base64
from datetime import timedelta
import uuid
from unittest.mock import MagicMock, patch
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from accounts.models import Membership, User
from automation.models import Workflow, WorkflowEnrollment
from automation.services import _handle_exit_events_for_contact
from contacts.models import Appointment, Contact, LeadStatus
from contacts.services import (
    ContactService,
    complete_appointment,
    seed_default_lead_statuses,
)
from core.context import clear_current_tenant, set_current_tenant
from core.events import EventName
from core.models import Tenant
from integrations.providers.sendgrid import SendGridEmailProvider
from messaging.models import Channel, MessageTemplate


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class FitVorxBriefCRMFeaturesTests(TestCase):
    def setUp(self):
        clear_current_tenant()
        self.tenant = Tenant.objects.create(
            name="Core & Cain",
            slug=f"core-cain-{uuid.uuid4().hex[:6]}",
            settings={
                "gym_id": "d8e34bb4-22ff-41c3-93ad-4fd4f9d25dc8",
                "primary_color": "#CD7F32",
            },
        )
        self.owner = User.objects.create_user(
            email=f"mike_{uuid.uuid4().hex[:6]}@corecain.com",
            password="Password123!",
            first_name="Mike",
            last_name="Owner",
            email_verified=True,
        )
        set_current_tenant(self.tenant)
        self.membership = Membership.objects.create(
            tenant=self.tenant,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        seed_default_lead_statuses(self.tenant)
        clear_current_tenant()

        self.client = APIClient()
        self.client.force_authenticate(user=self.owner)
        self.client.credentials(HTTP_X_TENANT=str(self.tenant.id))
        self.public_client = APIClient()

    def tearDown(self):
        clear_current_tenant()

    def test_nine_stage_pipeline_board_and_seed_defaults(self):
        resp = self.client.post("/api/v1/lead-statuses/seed-defaults/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        names = [s["name"] for s in resp.data]
        self.assertEqual(
            names,
            [
                "New lead",
                "Call 1",
                "Call 2",
                "Call 3",
                "Appointment booked",
                "Appointment show",
                "Joined",
                "Follow-up needed",
                "Blow-out",
            ],
        )

        board = self.client.get("/api/v1/contacts/pipeline-board/")
        self.assertEqual(board.status_code, status.HTTP_200_OK)
        self.assertEqual(len(board.data["stages"]), 9)

    def test_stage_change_auto_stops_previous_stage_and_blowout_stops_all(self):
        set_current_tenant(self.tenant)
        new_lead_stage = LeadStatus.objects.get(name="New lead")
        call_1_stage = LeadStatus.objects.get(name="Call 1")
        followup_stage = LeadStatus.objects.get(name="Follow-up needed")
        blowout_stage = LeadStatus.objects.get(name="Blow-out")
        joined_stage = LeadStatus.objects.get(name="Joined")

        contact = Contact.objects.create(
            first_name="Sarah",
            email="sarah@example.com",
            lead_status=new_lead_stage,
        )
        wf_new = Workflow.objects.create(
            name="New Lead Nurture",
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.NEW_LEAD_CREATED,
        )
        wf_call1 = Workflow.objects.create(
            name="Call 1 Sequence",
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.LEAD_STATUS_CHANGED,
            trigger_config={"to_status_name": "Call 1"},
        )
        wf_onboarding = Workflow.objects.create(
            name="Member Onboarding",
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.EXTERNAL_EVENT,
            trigger_config={"event_type": "package.purchased"},
        )

        enr_new = WorkflowEnrollment.objects.create(
            workflow=wf_new,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )
        enr_call1 = WorkflowEnrollment.objects.create(
            workflow=wf_call1,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )

        _handle_exit_events_for_contact(
            contact=contact,
            event_name=EventName.LEAD_STATUS_CHANGED,
            payload={
                "old_status_id": str(call_1_stage.id),
                "old_status_name": call_1_stage.name,
                "new_status_id": str(followup_stage.id),
                "new_status_name": followup_stage.name,
            },
        )
        enr_new.refresh_from_db()
        enr_call1.refresh_from_db()
        self.assertEqual(enr_new.status, WorkflowEnrollment.Status.STOPPED)
        self.assertEqual(enr_call1.status, WorkflowEnrollment.Status.STOPPED)

        enr_onb = WorkflowEnrollment.objects.create(
            workflow=wf_onboarding,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )
        enr_sales = WorkflowEnrollment.objects.create(
            workflow=wf_call1,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )
        _handle_exit_events_for_contact(
            contact=contact,
            event_name=EventName.LEAD_STATUS_CHANGED,
            payload={
                "old_status_id": str(followup_stage.id),
                "old_status_name": followup_stage.name,
                "new_status_id": str(joined_stage.id),
                "new_status_name": joined_stage.name,
            },
        )
        enr_sales.refresh_from_db()
        enr_onb.refresh_from_db()
        self.assertEqual(enr_sales.status, WorkflowEnrollment.Status.STOPPED)
        self.assertEqual(enr_onb.status, WorkflowEnrollment.Status.ACTIVE)

        _handle_exit_events_for_contact(
            contact=contact,
            event_name=EventName.LEAD_STATUS_CHANGED,
            payload={
                "old_status_id": str(joined_stage.id),
                "old_status_name": joined_stage.name,
                "new_status_id": str(blowout_stage.id),
                "new_status_name": blowout_stage.name,
            },
        )
        enr_onb.refresh_from_db()
        self.assertEqual(enr_onb.status, WorkflowEnrollment.Status.STOPPED)
        clear_current_tenant()

    def test_auto_source_tagging_and_lead_sources_dropdown(self):
        sources_resp = self.client.get("/api/v1/contacts/lead-sources/")
        self.assertEqual(sources_resp.status_code, status.HTTP_200_OK)
        labels = [item["label"] for item in sources_resp.data]
        for expected in ("Walk-in", "Word of mouth", "Facebook", "Instagram", "Website", "Google", "Referral", "Corporate"):
            self.assertIn(expected, labels)

        set_current_tenant(self.tenant)
        c_web, _ = ContactService.upsert_from_source(
            email="web@example.com",
            full_name="Web Lead",
            source_channel="website",
        )
        c_land, _ = ContactService.upsert_from_source(
            email="land@example.com",
            full_name="Landing Lead",
            source_channel="landing_page",
        )
        c_fb, _ = ContactService.upsert_from_source(
            email="fb@example.com",
            full_name="FB Lead",
            source_channel="facebook_lead_ad",
        )
        self.assertIn("website", list(c_web.tags.values_list("name", flat=True)))
        self.assertIn("landing", list(c_land.tags.values_list("name", flat=True)))
        self.assertIn("facebook", list(c_fb.tags.values_list("name", flat=True)))
        clear_current_tenant()

    def test_public_tour_booking_and_appointment_show_progression(self):
        cfg_resp = self.public_client.get(
            f"/api/v1/public/tours/{self.tenant.slug}/config/?date={(timezone.now() + timedelta(days=1)).date().isoformat()}"
        )
        self.assertEqual(cfg_resp.status_code, status.HTTP_200_OK)
        self.assertGreater(len(cfg_resp.data["available_slots"]), 0)

        slot = cfg_resp.data["available_slots"][0]
        book_resp = self.public_client.post(
            f"/api/v1/public/tours/d8e34bb4-22ff-41c3-93ad-4fd4f9d25dc8/book/",
            data={
                "full_name": "Emma Prospect",
                "email": "emma@example.com",
                "phone": "+447700900123",
                "starts_at": slot,
            },
            format="json",
        )
        self.assertEqual(book_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(book_resp.data["stage"], "Appointment booked")

        set_current_tenant(self.tenant)
        appt = Appointment.objects.get(pk=book_resp.data["appointment_id"])
        complete_appointment(appointment=appt)
        contact = Contact.objects.get(pk=book_resp.data["contact_id"])
        self.assertEqual(contact.lead_status.name, "Appointment show")
        clear_current_tenant()

    def test_public_referral_submission_and_sales_report(self):
        ref_resp = self.public_client.post(
            f"/api/v1/public/referrals/{self.tenant.slug}/submit/",
            data={
                "full_name": "Jane Friend",
                "email": "jane.friend@example.com",
                "referred_by": "Mike Smith",
                "offer": "Free Intro Reformer Class",
            },
            format="json",
        )
        self.assertEqual(ref_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ref_resp.data["referred_by"], "Mike Smith")

        set_current_tenant(self.tenant)
        contact = Contact.objects.get(pk=ref_resp.data["contact_id"])
        self.assertEqual(contact.custom_fields["referred_by"], "Mike Smith")
        self.assertIn("referral", list(contact.tags.values_list("name", flat=True)))
        joined_stage = LeadStatus.objects.get(name="Joined")
        ContactService.change_status(contact=contact, new_status=joined_stage)
        contact.refresh_from_db()
        self.assertIsNotNone(contact.converted_at)
        clear_current_tenant()

        sales_resp = self.client.get("/api/v1/reports/sales/")
        self.assertEqual(sales_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(sales_resp.data["total_leads"], 1)
        self.assertEqual(sales_resp.data["total_joined"], 1)
        self.assertIn("enquiries_this_month", sales_resp.data)
        self.assertIn("appointments_booked", sales_resp.data)
        self.assertIn("tour_shows", sales_resp.data)
        ref_bucket = next(
            b for b in sales_resp.data["lead_source_breakdown"] if b["source"] == "referral"
        )
        self.assertEqual(ref_bucket["count"], 1)

        dash_resp = self.client.get("/api/v1/reports/dashboard/")
        self.assertEqual(dash_resp.status_code, status.HTTP_200_OK)
        self.assertIn("sales_stats", dash_resp.data)
        self.assertEqual(dash_resp.data["sales_stats"]["total_joined"], 1)

    def test_email_template_pdf_attachments(self):
        sample_pdf_b64 = base64.b64encode(b"%PDF-1.4 welcome brochure").decode("ascii")
        tpl_resp = self.client.post(
            "/api/v1/messaging/templates/",
            data={
                "channel": Channel.EMAIL,
                "name": "Welcome Brochure Email",
                "subject": "Welcome to Core & Cain!",
                "body": "Hi {{first_name}}, please find your welcome brochure attached.",
                "attachments": [
                    {
                        "filename": "welcome-brochure.pdf",
                        "content_type": "application/pdf",
                        "content_base64": sample_pdf_b64,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(tpl_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(tpl_resp.data["attachments"]), 1)
        self.assertEqual(tpl_resp.data["attachments"][0]["filename"], "welcome-brochure.pdf")

        provider = SendGridEmailProvider(
            credentials={"api_key": "SG.fake"},
            sender_identity="hello@corecain.com",
        )
        mock_resp = MagicMock(status_code=202, headers={"X-Message-Id": "sg_msg_123"})
        with patch("integrations.providers.sendgrid.requests.post", return_value=mock_resp) as mock_post:
            provider.send(
                to_email="member@example.com",
                subject="Welcome",
                html_body="<p>Hi</p>",
                attachments=tpl_resp.data["attachments"]
                + [
                    {
                        "filename": "Core & Cain Guide",
                        "url": "drive.google.com/file/d/abc123/view",
                    }
                ],
            )
            sent_json = mock_post.call_args.kwargs["json"]
            self.assertEqual(len(sent_json["attachments"]), 1)
            self.assertEqual(sent_json["attachments"][0]["filename"], "welcome-brochure.pdf")
            self.assertEqual(sent_json["attachments"][0]["content"], sample_pdf_b64)
            html_part = next(c["value"] for c in sent_json["content"] if c["type"] == "text/html")
            self.assertIn('href="https://drive.google.com/file/d/abc123/view"', html_part)
            self.assertIn("Core &amp; Cain Guide", html_part)

    def test_inbox_reply_and_workflow_step_preserve_attachments(self):
        from automation.models import WorkflowStep
        from automation.services import execute_action_step
        from inbox.models import Conversation
        from messaging.models import Message

        sample_pdf_b64 = base64.b64encode(b"%PDF-1.4 direct").decode("ascii")
        att_payload = [
            {
                "filename": "brochure.pdf",
                "content_type": "application/pdf",
                "content_base64": sample_pdf_b64,
            },
            {
                "filename": "Drive Doc",
                "url": "https://drive.google.com/file/d/xyz999/view",
            },
        ]

        set_current_tenant(self.tenant)
        contact = Contact.objects.create(
            first_name="Alex",
            email="alex@example.com",
        )
        conv = Conversation.objects.create(
            contact=contact,
            status=Conversation.Status.OPEN,
        )
        wf = Workflow.objects.create(
            name="Attachment WF",
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.NEW_LEAD_CREATED,
        )
        step = WorkflowStep.objects.create(
            workflow=wf,
            key="email_1",
            type=WorkflowStep.StepType.ACTION,
            subtype=WorkflowStep.Subtype.SEND_EMAIL,
            config={
                "subject": "Your Brochure",
                "body": "Hello {{first_name}}",
                "attachments": att_payload,
            },
        )
        enr = WorkflowEnrollment.objects.create(
            workflow=wf,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )
        with patch("messaging.tasks.dispatch_outbound_message_task.apply_async"):
            step_status, out = execute_action_step(enrollment=enr, step=step, contact=contact)
        self.assertEqual(step_status, "success")
        wf_msg = Message.objects.get(pk=out["message_id"])
        self.assertEqual(wf_msg.metadata["attachments"], att_payload)
        clear_current_tenant()

        with patch("messaging.tasks.dispatch_outbound_message_task.apply_async"):
            reply_resp = self.client.post(
                f"/api/v1/inbox/conversations/{conv.id}/reply/",
                data={
                    "channel": Channel.EMAIL,
                    "subject": "Re: Info",
                    "body": "See attached.",
                    "attachments": att_payload,
                },
                format="json",
            )
        self.assertEqual(reply_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(reply_resp.data["message"]["metadata"]["attachments"], att_payload)

    def test_same_twilio_number_allowed_for_sms_and_whatsapp(self):
        from core.exceptions import ApplicationError
        from integrations.services import create_channel_connection

        shared_phone = "+447700900555"
        set_current_tenant(self.tenant)
        sms_conn = create_channel_connection(
            channel="sms",
            provider="twilio",
            credentials={"account_sid": "AC123", "auth_token": "tok"},
            sender_identity=shared_phone,
        )
        wa_conn = create_channel_connection(
            channel="whatsapp",
            provider="twilio",
            credentials={"account_sid": "AC123", "auth_token": "tok"},
            sender_identity=f"whatsapp:{shared_phone}",
        )
        self.assertEqual(sms_conn.sender_identity, shared_phone)
        self.assertEqual(wa_conn.sender_identity, shared_phone)

        other_tenant = Tenant.objects.create(
            name="Other Gym",
            slug=f"other-gym-{uuid.uuid4().hex[:6]}",
        )
        set_current_tenant(other_tenant)
        with self.assertRaises(ApplicationError):
            create_channel_connection(
                channel="sms",
                provider="twilio",
                credentials={"account_sid": "AC999", "auth_token": "tok"},
                sender_identity=shared_phone,
            )
        clear_current_tenant()

    def test_appointment_reschedule_by_marketer_and_workflow_trigger(self):
        from automation.services import process_domain_event_for_automation
        from contacts.services import book_appointment

        marketer_user = User.objects.create_user(
            email=f"marketer_{uuid.uuid4().hex[:6]}@corecain.com",
            password="Password123!",
            first_name="Sam",
            last_name="Marketer",
            email_verified=True,
        )
        set_current_tenant(self.tenant)
        marketer_membership = Membership.objects.create(
            tenant=self.tenant,
            user=marketer_user,
            role=Membership.Role.MARKETER,
        )
        contact = Contact.objects.create(
            first_name="Liam",
            email="liam@example.com",
            assigned_to=marketer_membership,
        )
        orig_time = timezone.now() + timedelta(days=2)
        appt = book_appointment(
            contact=contact,
            starts_at=orig_time,
            location="Main Studio",
            actor=self.owner,
        )
        self.assertEqual(appt.status, Appointment.Status.BOOKED)
        clear_current_tenant()

        wf_resp = self.client.post(
            "/api/v1/automation/workflows/",
            data={
                "name": "Rescheduled Tour Confirmation",
                "trigger_type": Workflow.TriggerType.APPOINTMENT_RESCHEDULED,
                "steps": [
                    {
                        "key": "step_1",
                        "type": "action",
                        "subtype": "send_email",
                        "config": {
                            "subject": "Tour Rescheduled",
                            "body": "Hi {{first_name}}, your tour was moved to {{appointment_date}}.",
                        },
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(wf_resp.status_code, status.HTTP_201_CREATED)
        wf_id = wf_resp.data["id"]

        set_current_tenant(self.tenant)
        Workflow.objects.filter(pk=wf_id).update(status=Workflow.Status.ACTIVE)
        clear_current_tenant()

        marketer_client = APIClient()
        marketer_client.force_authenticate(user=marketer_user)
        marketer_client.credentials(HTTP_X_TENANT=str(self.tenant.id))

        new_time = timezone.now() + timedelta(days=4)
        with patch("contacts.services.publish") as mock_publish:
            resched_resp = marketer_client.post(
                f"/api/v1/appointments/{appt.id}/reschedule/",
                data={
                    "starts_at": new_time.isoformat(),
                    "location": "Studio B",
                    "notes": "Client requested afternoon",
                },
                format="json",
            )
            self.assertEqual(resched_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(resched_resp.data["status"], Appointment.Status.RESCHEDULED)
            self.assertEqual(resched_resp.data["location"], "Studio B")
            mock_publish.assert_called_once()
            self.assertEqual(mock_publish.call_args[0][0], EventName.APPOINTMENT_RESCHEDULED)
            published_payload = mock_publish.call_args.kwargs["payload"]

        set_current_tenant(self.tenant)
        with patch("automation.tasks.execute_enrollment_task.apply_async"):
            process_domain_event_for_automation(
                {
                    "name": EventName.APPOINTMENT_RESCHEDULED,
                    "contact_id": str(contact.id),
                    "payload": published_payload,
                }
            )
        self.assertTrue(
            WorkflowEnrollment.objects.filter(workflow_id=wf_id, contact=contact).exists()
        )
        clear_current_tenant()

    def test_admin_can_delete_workflow_and_marketer_cannot(self):
        marketer_user = User.objects.create_user(
            email=f"mkt_del_{uuid.uuid4().hex[:6]}@corecain.com",
            password="Password123!",
            email_verified=True,
        )
        set_current_tenant(self.tenant)
        Membership.objects.create(
            tenant=self.tenant,
            user=marketer_user,
            role=Membership.Role.MARKETER,
        )
        contact = Contact.objects.create(first_name="Test", email="delwf@example.com")
        wf = Workflow.objects.create(
            name="Accidental Workflow",
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.NEW_LEAD_CREATED,
        )
        WorkflowEnrollment.objects.create(
            workflow=wf,
            contact=contact,
            status=WorkflowEnrollment.Status.ACTIVE,
        )
        clear_current_tenant()

        marketer_client = APIClient()
        marketer_client.force_authenticate(user=marketer_user)
        marketer_client.credentials(HTTP_X_TENANT=str(self.tenant.id))

        forbidden_resp = marketer_client.delete(f"/api/v1/automation/workflows/{wf.id}/")
        self.assertEqual(forbidden_resp.status_code, status.HTTP_403_FORBIDDEN)

        delete_resp = self.client.delete(f"/api/v1/automation/workflows/{wf.id}/")
        self.assertEqual(delete_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Workflow.unscoped_objects.filter(pk=wf.id).exists())
        self.assertFalse(WorkflowEnrollment.unscoped_objects.filter(workflow_id=wf.id).exists())

    def test_meta_debug_token_uses_app_access_token(self):
        from integrations.providers.meta import MetaGraphProvider

        provider = MetaGraphProvider(app_id="123456", app_secret="secret_xyz")
        mock_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "data": {
                    "is_valid": True,
                    "user_id": "fb_user_99",
                    "scopes": ["pages_show_list", "leads_retrieval"],
                }
            },
        )
        with patch("integrations.providers.meta.requests.request", return_value=mock_resp) as mock_req:
            result = provider.debug_token("user_access_token_abc")
            sent_params = mock_req.call_args.kwargs["params"]
            self.assertEqual(sent_params["input_token"], "user_access_token_abc")
            self.assertEqual(sent_params["access_token"], "123456|secret_xyz")
            self.assertTrue(result.is_valid)
            self.assertEqual(result.meta_user_id, "fb_user_99")

    def test_whatsapp_numbered_placeholders_autofill_contact_name(self):
        from messaging.services import MessagingService

        set_current_tenant(self.tenant)
        contact = Contact.objects.create(
            first_name="Adnan",
            last_name="Khan",
            phone="+447700900888",
        )
        tpl = MessageTemplate.objects.create(
            channel=Channel.WHATSAPP,
            name="fitness_branded_app_offer",
            body="Congratulations {{1}}! Welcome to {{2}}.",
            variables=["1", "2"],
            whatsapp_content_sid="HX1234567890abcdef",
            approval_status=MessageTemplate.ApprovalStatus.APPROVED,
            active=True,
        )
        with patch("messaging.tasks.dispatch_outbound_message_task.apply_async"):
            msg = MessagingService.send(
                contact=contact,
                channel=Channel.WHATSAPP,
                template=tpl,
            )
        self.assertEqual(msg.body, "Congratulations Adnan! Welcome to Core & Cain.")
        self.assertEqual(msg.metadata["content_sid"], "HX1234567890abcdef")
        self.assertEqual(msg.metadata["content_variables"]["1"], "Adnan")
        self.assertEqual(msg.metadata["content_variables"]["2"], "Core & Cain")
        clear_current_tenant()

    def test_meta_pages_sync_across_workspaces_and_business_portfolio(self):
        from integrations.providers.base import NormalizedMetaPage
        from integrations.providers.meta import MetaGraphProvider
        from leads.models import MetaConnection, MetaPage
        from leads.services import sync_meta_pages

        other_tenant = Tenant.objects.create(
            name="North Fitness",
            slug=f"north-fit-{uuid.uuid4().hex[:6]}",
        )
        set_current_tenant(other_tenant)
        conn_other = MetaConnection.objects.create(
            user_access_token="tok_other",
            status=MetaConnection.Status.CONNECTED,
        )
        MetaPage.objects.create(
            connection=conn_other,
            page_id="1352513534605360",
            name="Core & Cain",
            page_access_token="ptok_old",
            selected=False,
            subscribed=False,
        )
        clear_current_tenant()

        set_current_tenant(self.tenant)
        conn_self = MetaConnection.objects.create(
            user_access_token="tok_self",
            status=MetaConnection.Status.CONNECTED,
        )
        fake_provider = MagicMock()
        fake_provider.list_pages.return_value = [
            NormalizedMetaPage(
                page_id="1352513534605360",
                name="Core & Cain",
                access_token="ptok_new",
            )
        ]
        with patch("leads.services.get_meta_provider", return_value=fake_provider):
            pages = sync_meta_pages(connection=conn_self)
        self.assertEqual([p.page_id for p in pages], ["1352513534605360"])
        clear_current_tenant()

        provider = MetaGraphProvider(app_id="111", app_secret="sec")
        accounts_resp = MagicMock(
            status_code=200,
            json=lambda: {"data": [{"id": "p1", "name": "FitVerx", "access_token": "t1"}]},
        )
        biz_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "data": [
                    {
                        "id": "b1",
                        "owned_pages": {
                            "data": [{"id": "1352513534605360", "name": "Core & Cain", "access_token": "t2"}]
                        },
                        "client_pages": {"data": []},
                    }
                ]
            },
        )
        dbg_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "data": {
                    "granular_scopes": [
                        {"scope": "pages_show_list", "target_ids": ["1352513534605360", "999888777"]}
                    ]
                }
            },
        )
        direct_page_resp = MagicMock(
            status_code=200,
            json=lambda: {"id": "999888777", "name": "Granular Page", "access_token": "t3"},
        )
        with patch(
            "integrations.providers.meta.requests.request",
            side_effect=[accounts_resp, biz_resp, dbg_resp, direct_page_resp],
        ):
            discovered = provider.list_pages("user_tok")
        self.assertEqual({p.page_id for p in discovered}, {"p1", "1352513534605360", "999888777"})

    def test_packages_scoped_to_currently_connected_gym_on_upsert_and_retrieval(self):
        from packages.models import Package
        from packages.services import bulk_sync_packages, upsert_package_from_external

        gym_a = "11111111-1111-1111-1111-111111111111"
        gym_b = "22222222-2222-2222-2222-222222222222"

        set_current_tenant(self.tenant)
        upsert_package_from_external(
            external_id="gym-a-pkg",
            name="Gym A Membership",
            price=49.00,
            external_url=f"https://app.fitverx.com/checkout/gym/{gym_a}/pkg-1",
        )
        self.assertEqual(Package.objects.count(), 1)

        upsert_package_from_external(
            external_id="gym-b-pkg",
            name="Gym B Membership",
            price=79.00,
            external_url=f"https://app.fitverx.com/checkout/gym/{gym_b}/pkg-2",
        )
        self.assertEqual(
            list(Package.objects.values_list("external_id", flat=True)),
            ["gym-b-pkg"],
        )

        Package.objects.create(
            external_id="stale-gym-a-leftover",
            name="Stale Gym A Offer",
            price=30.00,
            metadata={"gym_id": gym_a},
            synced_at=timezone.now(),
        )
        clear_current_tenant()

        list_resp = self.client.get("/api/v1/packages/")
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        rows = list_resp.data["results"] if isinstance(list_resp.data, dict) else list_resp.data
        self.assertEqual([r["external_id"] for r in rows], ["gym-b-pkg"])

        set_current_tenant(self.tenant)
        empty_res = bulk_sync_packages([], settings={"gym_id": gym_b})
        self.assertGreaterEqual(empty_res["deleted"], 1)
        self.assertEqual(Package.objects.filter(synced_at__isnull=False).count(), 0)
        clear_current_tenant()

    def test_switching_meta_account_removes_previous_pages_and_forms(self):
        from integrations.providers.base import NormalizedMetaPage, NormalizedMetaToken
        from leads.models import MetaConnection, MetaLeadForm, MetaPage
        from leads.services import (
            complete_meta_oauth_callback,
            disconnect_meta_connection,
        )

        set_current_tenant(self.tenant)
        conn_a = MetaConnection.objects.create(
            user_access_token="tok_account_a",
            meta_user_id="meta_user_a",
            meta_user_name="Account A",
            status=MetaConnection.Status.CONNECTED,
            scopes=["pages_show_list", "leads_retrieval"],
        )
        page_a = MetaPage.objects.create(
            connection=conn_a,
            page_id="page_a_100",
            name="Account A Page",
            page_access_token="ptok_a",
            selected=True,
            subscribed=True,
        )
        MetaLeadForm.objects.create(
            page=page_a,
            form_id="form_a_100",
            name="Account A Lead Form",
            selected=True,
        )
        clear_current_tenant()

        fake_provider = MagicMock()
        fake_provider.exchange_code_for_token.return_value = NormalizedMetaToken(
            access_token="tok_account_b",
            meta_user_id="meta_user_b",
            meta_user_name="Account B",
            is_valid=True,
            scopes=[
                "pages_show_list",
                "pages_read_engagement",
                "pages_manage_metadata",
                "pages_manage_ads",
                "leads_retrieval",
            ],
        )
        fake_provider.debug_token.return_value = fake_provider.exchange_code_for_token.return_value
        fake_provider.list_pages.return_value = [
            NormalizedMetaPage(
                page_id="page_b_200",
                name="Account B Page",
                access_token="ptok_b",
            )
        ]

        with patch("leads.services.get_meta_provider", return_value=fake_provider), patch(
            "leads.services.verify_meta_oauth_state",
            return_value={"tenant_id": str(self.tenant.id), "user_id": str(self.owner.id)},
        ):
            complete_meta_oauth_callback(code="oauth_code_b", state="signed_state")

        pages_resp = self.client.get("/api/v1/leads/pages/")
        self.assertEqual(pages_resp.status_code, status.HTTP_200_OK)
        page_rows = pages_resp.data["results"] if isinstance(pages_resp.data, dict) else pages_resp.data
        self.assertEqual([p["page_id"] for p in page_rows], ["page_b_200"])

        forms_resp = self.client.get("/api/v1/leads/forms/")
        self.assertEqual(forms_resp.status_code, status.HTTP_200_OK)
        form_rows = forms_resp.data["results"] if isinstance(forms_resp.data, dict) else forms_resp.data
        self.assertEqual(form_rows, [])

        set_current_tenant(self.tenant)
        with patch("leads.services.get_meta_provider", return_value=fake_provider):
            disconnect_meta_connection()
        clear_current_tenant()

        pages_after = self.client.get("/api/v1/leads/pages/")
        after_rows = pages_after.data["results"] if isinstance(pages_after.data, dict) else pages_after.data
        self.assertEqual(after_rows, [])
