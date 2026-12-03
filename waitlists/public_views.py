from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from waitlists.selectors import get_public_waitlist, get_public_waitlists_queryset
from waitlists.serializers import (
    PublicWaitlistRegisterResponseSerializer,
    PublicWaitlistRegisterSerializer,
    PublicWaitlistSerializer,
)
from waitlists.services import (
    build_public_waitlist_payload,
    register_for_waitlist,
    unsubscribe_by_token,
)
from waitlists.throttling import PublicWaitlistRegistrationThrottle


def _get_client_ip(request) -> str | None:
    x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded:
        parts = [p.strip() for p in x_forwarded.split(",")]
        if parts:
            return parts[0]
    return request.META.get("REMOTE_ADDR")


class PublicWaitlistListView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        operation_id="public_waitlists_list",
        summary="List active public waitlists for a tenant",
        parameters=[
            OpenApiParameter(name="tenant", type=str, location=OpenApiParameter.QUERY, required=False),
            OpenApiParameter(name="modality_id", type=str, location=OpenApiParameter.QUERY, required=False),
        ],
        responses={200: PublicWaitlistSerializer(many=True)},
    )
    def get(self, request, tenant_slug_or_id: str | None = None):
        tenant_ident = (
            tenant_slug_or_id
            or request.query_params.get("tenant")
            or request.headers.get("X-Tenant")
        )
        qs = get_public_waitlists_queryset(
            tenant_identifier=tenant_ident,
            modality_id=request.query_params.get("modality_id"),
        )
        return Response(
            [build_public_waitlist_payload(wl) for wl in qs],
            status=status.HTTP_200_OK,
        )


class PublicWaitlistDetailView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        operation_id="public_waitlist_detail",
        summary="Retrieve public waitlist details",
        responses={200: PublicWaitlistSerializer},
    )
    def get(self, request, slug_or_id: str, tenant_slug_or_id: str | None = None):
        tenant_ident = (
            tenant_slug_or_id
            or request.query_params.get("tenant")
            or request.headers.get("X-Tenant")
        )
        wl = get_public_waitlist(slug_or_id, tenant_identifier=tenant_ident)
        if wl is None:
            raise NotFound("Waitlist not found.")
        return Response(build_public_waitlist_payload(wl), status=status.HTTP_200_OK)


class PublicWaitlistRegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]
    throttle_classes = [PublicWaitlistRegistrationThrottle]

    @extend_schema(
        operation_id="public_waitlist_register",
        summary="Register a visitor onto a waitlist",
        request=PublicWaitlistRegisterSerializer,
        responses={201: PublicWaitlistRegisterResponseSerializer},
    )
    def post(self, request, slug_or_id: str, tenant_slug_or_id: str | None = None):
        tenant_ident = (
            tenant_slug_or_id
            or request.query_params.get("tenant")
            or request.headers.get("X-Tenant")
        )
        wl = get_public_waitlist(slug_or_id, tenant_identifier=tenant_ident)
        if wl is None:
            raise NotFound("Waitlist not found.")

        serializer = PublicWaitlistRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data

        result = register_for_waitlist(
            waitlist=wl,
            email=v["email"],
            name=v.get("name") or "",
            phone=v.get("phone") or "",
            modality_id=v.get("modality_id"),
            additional_data=v.get("additional_data") or {},
            marketing_consent=v.get("marketing_consent", True),
            source=v.get("source") or "website",
            source_url=v.get("source_url") or "",
            utm_data=v.get("utm_data") or {},
            ip_address=_get_client_ip(request),
            honeypot=v.get("_hp") or "",
        )
        return Response(result, status=status.HTTP_201_CREATED)


class PublicWaitlistUnsubscribeView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        operation_id="public_waitlist_unsubscribe_get",
        summary="Unsubscribe from a waitlist via signed token (GET)",
        responses={200: dict},
    )
    def get(self, request, token: str):
        reg = unsubscribe_by_token(token)
        return Response(
            {
                "status": "unsubscribed",
                "waitlist_slug": reg.waitlist.slug,
                "email": reg.email,
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        operation_id="public_waitlist_unsubscribe_post",
        summary="Unsubscribe from a waitlist via signed token (POST)",
        responses={200: dict},
    )
    def post(self, request, token: str):
        reg = unsubscribe_by_token(token)
        return Response(
            {
                "status": "unsubscribed",
                "waitlist_slug": reg.waitlist.slug,
                "email": reg.email,
            },
            status=status.HTTP_200_OK,
        )
