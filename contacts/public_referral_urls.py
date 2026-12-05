from django.urls import re_path
from contacts.public_views import PublicReferralConfigView, PublicReferralSubmitView

urlpatterns = [
    re_path(
        r"^(?P<tenant_slug_or_id>[^/]+)/config/?$",
        PublicReferralConfigView.as_view(),
        name="public-referral-tenant-config",
    ),
    re_path(
        r"^(?P<tenant_slug_or_id>[^/]+)/submit/?$",
        PublicReferralSubmitView.as_view(),
        name="public-referral-tenant-submit",
    ),
    re_path(r"^config/?$", PublicReferralConfigView.as_view(), name="public-referral-config"),
    re_path(r"^submit/?$", PublicReferralSubmitView.as_view(), name="public-referral-submit"),
]
