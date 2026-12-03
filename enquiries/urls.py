from django.urls import include, path
from rest_framework.routers import DefaultRouter
from enquiries.views import EnquiryFormViewSet, EnquirySubmissionViewSet

router = DefaultRouter()
router.register("forms", EnquiryFormViewSet, basename="enquiry-forms")
router.register("submissions", EnquirySubmissionViewSet, basename="enquiry-submissions")

urlpatterns = [
    path("", include(router.urls)),
]
