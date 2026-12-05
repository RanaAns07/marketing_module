from django.urls import re_path
from contacts.public_views import PublicTourBookView, PublicTourConfigView

urlpatterns = [
    re_path(r"^(?P<tenant_slug_or_id>[^/]+)/config/?$", PublicTourConfigView.as_view(), name="public-tour-tenant-config"),
    re_path(r"^(?P<tenant_slug_or_id>[^/]+)/book/?$", PublicTourBookView.as_view(), name="public-tour-tenant-book"),
    re_path(r"^config/?$", PublicTourConfigView.as_view(), name="public-tour-config"),
    re_path(r"^book/?$", PublicTourBookView.as_view(), name="public-tour-book"),
]
