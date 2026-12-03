from django.urls import include, path
from rest_framework.routers import DefaultRouter
from waitlists.views import WaitlistRegistrationViewSet, WaitlistViewSet

router = DefaultRouter()
router.register("registrations", WaitlistRegistrationViewSet, basename="waitlist-registrations")
router.register("", WaitlistViewSet, basename="waitlists")

urlpatterns = [
    path("", include(router.urls)),
]
