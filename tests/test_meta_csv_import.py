import json
import uuid
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from accounts.models import Membership, User
from contacts.models import Contact
from core.context import clear_current_tenant, set_current_tenant
from core.models import Tenant


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class MetaCSVLeadImportTests(TestCase):
    def setUp(self):
        clear_current_tenant()
        self.tenant = Tenant.objects.create(
            name="CoreCain Studio",
            slug=f"corecain-{uuid.uuid4().hex[:6]}",
        )
        self.user = User.objects.create_user(
            email=f"owner_{uuid.uuid4().hex[:6]}@test.com",
            password="Password123!",
            email_verified=True,
        )
        set_current_tenant(self.tenant)
        Membership.objects.create(
            tenant=self.tenant,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        clear_current_tenant()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.client.credentials(HTTP_X_TENANT=str(self.tenant.id))

    def tearDown(self):
        clear_current_tenant()

    def test_meta_utf16_tab_delimited_preview_and_import(self):
        tsv_content = (
            "id\tcreated_time\tcampaign_name\tadset_name\tad_name\tform_name\tplatform\tfull_name\temail\tphone_number\twhat_is_your_fitness_goal?\n"
            "l:100001\t2026-12-01T10:00:00+00:00\tWinter Promo\tUK Women\tReel Ad 1\tTrial Form\tig\tSarah Jones\tsarah@example.com\tp:+447985260404\tBuild Strength\n"
            "l:100002\t2026-12-01T11:30:00+00:00\tWinter Promo\tUK Men\tReel Ad 2\tTrial Form\tfb\tMike Ross\tmike@example.com\tp:07985260405\tWeight Loss\n"
            "l:100003\t2026-12-01T12:00:00+00:00\tWinter Promo\tUK Men\tReel Ad 2\tTrial Form\tfb\tNo Contact Info\t\t\tMobility\n"
        )
        utf16_bytes = tsv_content.encode("utf-16")

        preview_file = SimpleUploadedFile("meta_leads.csv", utf16_bytes, content_type="text/csv")
        preview_resp = self.client.post(
            "/api/v1/leads/import-csv/preview/",
            data={"file": preview_file},
            format="multipart",
        )
        self.assertEqual(preview_resp.status_code, status.HTTP_200_OK, preview_resp.data)
        self.assertEqual(preview_resp.data["total_rows"], 3)
        self.assertEqual(preview_resp.data["suggested_mapping"]["email"], "email")
        self.assertEqual(preview_resp.data["suggested_mapping"]["phone_number"], "phone")
        self.assertEqual(
            preview_resp.data["suggested_mapping"]["what_is_your_fitness_goal?"],
            "custom_field:what_is_your_fitness_goal",
        )

        import_file = SimpleUploadedFile("meta_leads.csv", utf16_bytes, content_type="text/csv")
        import_resp = self.client.post(
            "/api/v1/leads/import-csv/",
            data={
                "file": import_file,
                "tags": "Meta Import,Winter",
                "default_country_code": "+44",
            },
            format="multipart",
        )
        self.assertEqual(import_resp.status_code, status.HTTP_200_OK, import_resp.data)
        self.assertEqual(import_resp.data["created"], 2)
        self.assertEqual(import_resp.data["updated"], 0)
        self.assertEqual(import_resp.data["skipped"], 1)
        self.assertEqual(import_resp.data["failed"], 0)

        sarah = Contact.unscoped_objects.get(tenant=self.tenant, email="sarah@example.com")
        self.assertEqual(sarah.phone, "+447985260404")
        self.assertEqual(sarah.external_id, "100001")
        self.assertEqual(sarah.source_channel, "instagram_lead_ads")
        self.assertEqual(sarah.campaign, "Winter Promo")
        self.assertEqual(sarah.custom_fields["what_is_your_fitness_goal"], "Build Strength")

        mike = Contact.unscoped_objects.get(tenant=self.tenant, email="mike@example.com")
        self.assertEqual(mike.phone, "+447985260405")
        self.assertEqual(mike.source_channel, "facebook_lead_ads")

        reimport_file = SimpleUploadedFile("meta_leads.csv", utf16_bytes, content_type="text/csv")
        reimport_resp = self.client.post(
            "/api/v1/leads/import-csv/",
            data={"file": reimport_file, "default_country_code": "+44"},
            format="multipart",
        )
        self.assertEqual(reimport_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(reimport_resp.data["created"], 0)
        self.assertEqual(reimport_resp.data["updated"], 2)
        self.assertEqual(Contact.unscoped_objects.filter(tenant=self.tenant).count(), 2)

    def test_custom_column_mapping_override(self):
        csv_content = (
            "Client Full Name,Best Contact Mail,Preferred Modality\n"
            "Emma Stone,emma@example.com,Pilates\n"
        )
        upload = SimpleUploadedFile("custom.csv", csv_content.encode("utf-8"), content_type="text/csv")
        resp = self.client.post(
            "/api/v1/leads/import-csv/",
            data={
                "file": upload,
                "column_mapping": json.dumps(
                    {
                        "Client Full Name": "full_name",
                        "Best Contact Mail": "email",
                        "Preferred Modality": "custom_field:modality",
                    }
                ),
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["created"], 1)
        emma = Contact.unscoped_objects.get(tenant=self.tenant, email="emma@example.com")
        self.assertEqual(emma.full_name, "Emma Stone")
        self.assertEqual(emma.custom_fields["modality"], "Pilates")
