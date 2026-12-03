import uuid
from unittest.mock import patch
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from accounts.models import Membership, User
from contacts.models import Contact
from core.context import clear_current_tenant, set_current_tenant
from core.models import Tenant
from enquiries.models import (
    EnquiryForm,
    EnquiryFormField,
    EnquirySubmission,
    EnquirySubmissionResponse,
)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class DynamicEnquiryFormsTests(TestCase):
    def setUp(self):
        clear_current_tenant()
        self.tenant_a = Tenant.objects.create(
            name="Gym Alpha",
            slug=f"gym-alpha-{uuid.uuid4().hex[:6]}",
        )
        self.tenant_b = Tenant.objects.create(
            name="Gym Beta",
            slug=f"gym-beta-{uuid.uuid4().hex[:6]}",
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
        Membership.objects.create(
            tenant=self.tenant_a,
            user=self.user_a,
            role=Membership.Role.OWNER,
        )
        set_current_tenant(self.tenant_b)
        Membership.objects.create(
            tenant=self.tenant_b,
            user=self.user_b,
            role=Membership.Role.OWNER,
        )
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

    def _create_full_form(self, publish=True):
        resp = self.client_a.post(
            "/api/v1/enquiries/forms/",
            data={
                "name": "General Gym Enquiry",
                "slug": "general-enquiry",
                "title": "Ask Us Anything",
                "description": "Tell us your fitness goals.",
                "confirmation_message": "Thanks for reaching out!",
                "publish_immediately": publish,
                "fields": [
                    {
                        "label": "Full Name",
                        "field_key": "full_name",
                        "field_type": "text",
                        "is_required": True,
                        "order": 0,
                        "contact_field_mapping": "full_name",
                    },
                    {
                        "label": "Email",
                        "field_key": "email",
                        "field_type": "email",
                        "is_required": False,
                        "order": 1,
                        "contact_field_mapping": "email",
                    },
                    {
                        "label": "Phone",
                        "field_key": "phone",
                        "field_type": "phone",
                        "is_required": False,
                        "order": 2,
                        "contact_field_mapping": "phone",
                    },
                    {
                        "label": "Age",
                        "field_key": "age",
                        "field_type": "number",
                        "is_required": False,
                        "order": 3,
                        "validation_rules": {"min_value": 16, "max_value": 100},
                    },
                    {
                        "label": "Preferred Start Date",
                        "field_key": "start_date",
                        "field_type": "date",
                        "is_required": False,
                        "order": 4,
                    },
                    {
                        "label": "Prior Gym Experience",
                        "field_key": "has_experience",
                        "field_type": "yes_no",
                        "is_required": False,
                        "order": 5,
                    },
                    {
                        "label": "Primary Goal",
                        "field_key": "goal",
                        "field_type": "dropdown",
                        "is_required": True,
                        "order": 6,
                        "options": ["Weight Loss", "Strength", "Mobility"],
                        "allow_other": True,
                    },
                    {
                        "label": "Preferred Time",
                        "field_key": "preferred_time",
                        "field_type": "radio",
                        "is_required": False,
                        "order": 7,
                        "options": ["Morning", "Evening"],
                        "allow_other": True,
                    },
                    {
                        "label": "Interests",
                        "field_key": "interests",
                        "field_type": "checkbox",
                        "is_required": False,
                        "order": 8,
                        "options": ["Pilates", "Yoga", "Boxing"],
                        "allow_other": True,
                    },
                    {
                        "label": "Message",
                        "field_key": "notes",
                        "field_type": "textarea",
                        "is_required": False,
                        "order": 9,
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        return resp.data

    def test_form_crud_fields_and_draft_vs_published_isolation(self):
        form_data = self._create_full_form(publish=False)
        form_id = form_data["id"]

        pub_resp = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/"
        )
        self.assertEqual(pub_resp.status_code, status.HTTP_404_NOT_FOUND)

        pub_action = self.client_a.post(f"/api/v1/enquiries/forms/{form_id}/publish/")
        self.assertEqual(pub_action.status_code, status.HTTP_200_OK)
        self.assertEqual(pub_action.data["published_version"], 1)

        pub_resp = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/"
        )
        self.assertEqual(pub_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(pub_resp.data["version"], 1)
        self.assertEqual(len(pub_resp.data["fields"]), 10)
        self.assertNotIn("target_workflow", pub_resp.data)
        self.assertNotIn("published_by", pub_resp.data)

        pub_by_uuid = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.id}/general-enquiry/"
        )
        self.assertEqual(pub_by_uuid.status_code, status.HTTP_200_OK)
        self.assertEqual(pub_by_uuid.data["slug"], "general-enquiry")

        add_field = self.client_a.post(
            f"/api/v1/enquiries/forms/{form_id}/fields/",
            data={
                "label": "How did you hear about us?",
                "field_key": "referral_source",
                "field_type": "other",
                "is_required": False,
                "options": ["Instagram", "Friend"],
                "allow_other": True,
            },
            format="json",
        )
        self.assertEqual(add_field.status_code, status.HTTP_201_CREATED)

        pub_before_republish = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/"
        )
        self.assertEqual(len(pub_before_republish.data["fields"]), 10)

        self.client_a.post(f"/api/v1/enquiries/forms/{form_id}/publish/")
        pub_after_republish = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/"
        )
        self.assertEqual(pub_after_republish.data["version"], 2)
        self.assertEqual(len(pub_after_republish.data["fields"]), 11)

        self.client_a.post(f"/api/v1/enquiries/forms/{form_id}/deactivate/")
        deact_resp = self.public_client.get(
            f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/"
        )
        self.assertEqual(deact_resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_validation_other_option_and_invalid_submissions(self):
        self._create_full_form(publish=True)
        url = f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/submit/"

        missing_req = self.public_client.post(
            url,
            data={"responses": {"email": "lead@example.com"}},
            format="json",
        )
        self.assertEqual(missing_req.status_code, status.HTTP_400_BAD_REQUEST)

        unexpected_key = self.public_client.post(
            url,
            data={"responses": {"full_name": "Alex", "goal": "Strength", "hacked_field": "x"}},
            format="json",
        )
        self.assertEqual(unexpected_key.status_code, status.HTTP_400_BAD_REQUEST)

        invalid_email = self.public_client.post(
            url,
            data={"responses": {"full_name": "Alex", "goal": "Strength", "email": "not-an-email"}},
            format="json",
        )
        self.assertEqual(invalid_email.status_code, status.HTTP_400_BAD_REQUEST)

        invalid_number = self.public_client.post(
            url,
            data={"responses": {"full_name": "Alex", "goal": "Strength", "age": 10}},
            format="json",
        )
        self.assertEqual(invalid_number.status_code, status.HTTP_400_BAD_REQUEST)

        missing_other = self.public_client.post(
            url,
            data={"responses": {"full_name": "Alex", "goal": "other"}},
            format="json",
        )
        self.assertEqual(missing_other.status_code, status.HTTP_400_BAD_REQUEST)

        valid_other = self.public_client.post(
            url,
            data={
                "responses": {
                    "full_name": "Alex Runner",
                    "email": "alex@example.com",
                    "phone": "+13125550194",
                    "age": 29,
                    "start_date": "2026-12-15",
                    "has_experience": "yes",
                    "goal": "other",
                    "preferred_time": "Morning",
                    "interests": ["Yoga", "other"],
                    "notes": "Looking for marathon prep",
                },
                "other_responses": {
                    "goal": "Marathon Endurance",
                    "interests": "Calisthenics",
                },
            },
            format="json",
        )
        self.assertEqual(valid_other.status_code, status.HTTP_201_CREATED, valid_other.data)
        self.assertIsNotNone(valid_other.data["contact_id"])

        sub_id = valid_other.data["submission_id"]
        sub_resp = self.client_a.get(f"/api/v1/enquiries/submissions/{sub_id}/")
        self.assertEqual(sub_resp.status_code, status.HTTP_200_OK)
        by_key = {r["field_key"]: r for r in sub_resp.data["responses"]}
        self.assertEqual(by_key["goal"]["value"], "other")
        self.assertEqual(by_key["goal"]["other_text"], "Marathon Endurance")
        self.assertEqual(by_key["interests"]["other_text"], "Calisthenics")
        self.assertEqual(by_key["has_experience"]["value"], True)

    def test_contact_matching_deduplication_anonymous_and_historical_preservation(self):
        form_data = self._create_full_form(publish=True)
        form_id = form_data["id"]
        url = f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/submit/"

        anon_resp = self.public_client.post(
            url,
            data={"responses": {"full_name": "Anonymous Visitor", "goal": "Mobility"}},
            format="json",
        )
        self.assertEqual(anon_resp.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(anon_resp.data["contact_id"])
        self.assertEqual(EnquirySubmission.unscoped_objects.filter(pk=anon_resp.data["submission_id"]).count(), 1)

        first = self.public_client.post(
            url,
            data={
                "responses": {
                    "full_name": "Sarah Connor",
                    "email": "sarah@example.com",
                    "phone": "+13125550199",
                    "goal": "Strength",
                }
            },
            format="json",
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        contact_id_1 = first.data["contact_id"]

        second = self.public_client.post(
            url,
            data={
                "responses": {
                    "full_name": "Sarah Connor",
                    "email": "SARAH@example.com",
                    "goal": "Mobility",
                }
            },
            format="json",
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.data["contact_id"], contact_id_1)

        contact = Contact.unscoped_objects.get(pk=contact_id_1)
        self.assertEqual(contact.phone, "+13125550199")
        self.assertEqual(Contact.unscoped_objects.filter(tenant=self.tenant_a, email="sarah@example.com").count(), 1)

        goal_field = EnquiryFormField.unscoped_objects.get(form_id=form_id, field_key="goal")
        del_resp = self.client_a.delete(f"/api/v1/enquiries/forms/{form_id}/fields/{goal_field.id}/")
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)

        preserved = EnquirySubmissionResponse.unscoped_objects.get(
            submission_id=first.data["submission_id"],
            field_key="goal",
        )
        self.assertIsNone(preserved.field_id)
        self.assertEqual(preserved.value, "Strength")
        self.assertEqual(preserved.field_label, "Primary Goal")

    def test_tenant_isolation(self):
        form_data = self._create_full_form(publish=True)
        form_id = form_data["id"]

        resp_b = self.client_b.get(f"/api/v1/enquiries/forms/{form_id}/")
        self.assertEqual(resp_b.status_code, status.HTTP_404_NOT_FOUND)

        list_b = self.client_b.get("/api/v1/enquiries/forms/")
        self.assertEqual(list_b.status_code, status.HTTP_200_OK)
        results = list_b.data["results"] if isinstance(list_b.data, dict) else list_b.data
        self.assertEqual(len(results), 0)

    def test_enquiry_submission_does_not_trigger_automation(self):
        from unittest.mock import patch

        self._create_full_form(publish=True)
        with patch("contacts.services.publish") as mock_contacts_publish, patch(
            "enquiries.services.publish"
        ) as mock_enquiries_publish:
            resp = self.public_client.post(
                f"/api/v1/public/enquiries/forms/{self.tenant_a.slug}/general-enquiry/submit/",
                data={
                    "responses": {
                        "full_name": "No Auto User",
                        "email": "noauto@example.com",
                        "age": 30,
                        "goal": "Strength",
                    }
                },
                format="json",
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
            mock_contacts_publish.assert_not_called()
            mock_enquiries_publish.assert_not_called()
