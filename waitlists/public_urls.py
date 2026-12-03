from django.urls import re_path
from waitlists.public_views import (
    PublicWaitlistDetailView,
    PublicWaitlistListView,
    PublicWaitlistRegisterView,
    PublicWaitlistUnsubscribeView,
)

urlpatterns = [
    re_path(
        r"^unsubscribe/(?P<token>[^/]+)/?$",
        PublicWaitlistUnsubscribeView.as_view(),
        name="public-waitlist-unsubscribe",
    ),
    re_path(
        r"^(?P<tenant_slug_or_id>[^/]+)/(?P<slug_or_id>[^/]+)/register/?$",
        PublicWaitlistRegisterView.as_view(),
        name="public-waitlist-tenant-register",
    ),
    re_path(
        r"^(?P<slug_or_id>[^/]+)/register/?$",
        PublicWaitlistRegisterView.as_view(),
        name="public-waitlist-register",
    ),
    re_path(
        r"^(?P<tenant_slug_or_id>[^/]+)/(?P<slug_or_id>[^/]+)/?$",
        PublicWaitlistDetailView.as_view(),
        name="public-waitlist-tenant-detail",
    ),
    re_path(
        r"^(?P<slug_or_id>[^/]+)/?$",
        PublicWaitlistDetailView.as_view(),
        name="public-waitlist-detail",
    ),
    re_path(
        r"^$",
        PublicWaitlistListView.as_view(),
        name="public-waitlists-list",
    ),
]
