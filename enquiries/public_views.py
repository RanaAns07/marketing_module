from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from enquiries.selectors import get_public_published_enquiry_form
from enquiries.serializers import (
    PublicEnquiryFormConfigSerializer,
    PublicEnquirySubmitResponseSerializer,
    PublicEnquirySubmitSerializer,
)
from enquiries.services import (
    build_public_form_config,
    process_public_enquiry_submission,
)
from enquiries.throttling import PublicEnquirySubmissionThrottle


def _get_client_ip(request) -> str | None:
    x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded:
        parts = [p.strip() for p in x_forwarded.split(",")]
        if parts:
            return parts[0]
    return request.META.get("REMOTE_ADDR")


class PublicEnquiryFormConfigView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        operation_id="public_enquiry_form_config",
        summary="Retrieve published dynamic enquiry form configuration",
        parameters=[
            OpenApiParameter(
                name="tenant",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Tenant slug or UUID",
            ),
        ],
        responses={200: PublicEnquiryFormConfigSerializer},
    )
    def get(self, request, slug_or_id: str, tenant_slug_or_id: str | None = None):
        tenant_ident = (
            tenant_slug_or_id
            or request.query_params.get("tenant")
            or request.headers.get("X-Tenant")
        )
        form = get_public_published_enquiry_form(
            slug_or_id,
            tenant_identifier=tenant_ident,
        )
        if form is None:
            raise NotFound("Published enquiry form not found.")
        return Response(build_public_form_config(form), status=status.HTTP_200_OK)


class PublicEnquiryFormSubmitView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]
    throttle_classes = [PublicEnquirySubmissionThrottle]

    @extend_schema(
        operation_id="public_enquiry_form_submit",
        summary="Submit responses to a published dynamic enquiry form",
        request=PublicEnquirySubmitSerializer,
        responses={201: PublicEnquirySubmitResponseSerializer},
    )
    def post(self, request, slug_or_id: str, tenant_slug_or_id: str | None = None):
        tenant_ident = (
            tenant_slug_or_id
            or request.query_params.get("tenant")
            or request.headers.get("X-Tenant")
        )
        form = get_public_published_enquiry_form(
            slug_or_id,
            tenant_identifier=tenant_ident,
        )
        if form is None:
            raise NotFound("Published enquiry form not found.")

        serializer = PublicEnquirySubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data

        result = process_public_enquiry_submission(
            form=form,
            responses=v["responses"],
            other_responses=v.get("other_responses") or {},
            source=v.get("source") or "website",
            source_url=v.get("source_url") or "",
            utm_data=v.get("utm_data") or {},
            ip_address=_get_client_ip(request),
            user_agent=str(request.META.get("HTTP_USER_AGENT") or ""),
            honeypot=v.get("_hp") or "",
        )
        return Response(result, status=status.HTTP_201_CREATED)
