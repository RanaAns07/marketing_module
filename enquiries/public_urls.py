from django.urls import re_path
from enquiries.public_views import (
    PublicEnquiryFormConfigView,
    PublicEnquiryFormSubmitView,
)

urlpatterns = [
    re_path(
        r"^forms/(?P<tenant_slug_or_id>[^/]+)/(?P<slug_or_id>[^/]+)/submit/?$",
        PublicEnquiryFormSubmitView.as_view(),
        name="public-enquiry-tenant-submit",
    ),
    re_path(
        r"^forms/(?P<slug_or_id>[^/]+)/submit/?$",
        PublicEnquiryFormSubmitView.as_view(),
        name="public-enquiry-submit",
    ),
    re_path(
        r"^forms/(?P<tenant_slug_or_id>[^/]+)/(?P<slug_or_id>[^/]+)/?$",
        PublicEnquiryFormConfigView.as_view(),
        name="public-enquiry-tenant-config",
    ),
    re_path(
        r"^forms/(?P<slug_or_id>[^/]+)/?$",
        PublicEnquiryFormConfigView.as_view(),
        name="public-enquiry-config",
    ),
]
