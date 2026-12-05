from datetime import datetime, time, timedelta, timezone as dt_timezone
from django.utils import timezone
from django.utils.dateparse import parse_date
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from contacts.models import Appointment
from contacts.services import ContactService, book_appointment
from core.context import tenant_context
from core.exceptions import ApplicationError
from enquiries.selectors import resolve_public_tenant


class PublicTourBookSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    full_name = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, allow_null=True)
    starts_at = serializers.DateTimeField()
    location = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    source = serializers.CharField(max_length=100, required=False, allow_blank=True, default="website")
    utm_data = serializers.DictField(required=False, default=dict)
    _hp = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        email = (attrs.get("email") or "").strip()
        phone = (attrs.get("phone") or "").strip()
        if not email and not phone:
            raise serializers.ValidationError("Either email or phone is required to book a tour.")
        return attrs


class PublicReferralSubmitSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    full_name = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, allow_null=True)
    referred_by = serializers.CharField(max_length=255)
    referred_by_email = serializers.EmailField(required=False, allow_blank=True, default="")
    referred_by_member_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    offer = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    utm_data = serializers.DictField(required=False, default=dict)
    _hp = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        email = (attrs.get("email") or "").strip()
        phone = (attrs.get("phone") or "").strip()
        if not email and not phone:
            raise serializers.ValidationError("Either email or phone is required.")
        if not (attrs.get("referred_by") or "").strip():
            raise serializers.ValidationError("referred_by is required.")
        return attrs


def _resolve_tenant_or_404(request, tenant_slug_or_id: str | None = None):
    ident = (
        tenant_slug_or_id
        or request.query_params.get("tenant")
        or request.headers.get("X-Tenant")
    )
    tenant = resolve_public_tenant(ident)
    if tenant is None:
        raise NotFound("Gym workspace not found.")
    return tenant


def _tenant_branding_summary(tenant) -> dict:
    s = tenant.settings if isinstance(tenant.settings, dict) else {}
    bc = s.get("brand_colors") if isinstance(s.get("brand_colors"), dict) else {}
    return {
        "tenant_id": str(tenant.id),
        "tenant_name": tenant.name,
        "tenant_slug": tenant.slug,
        "primary_color": bc.get("primary_color") or bc.get("primary") or s.get("primary_color") or "",
        "logo_url": s.get("logo_url") or "",
    }


class PublicTourConfigView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(summary="Retrieve public tour booking configuration and available slots", responses={200: dict})
    def get(self, request, tenant_slug_or_id: str | None = None):
        tenant = _resolve_tenant_or_404(request, tenant_slug_or_id)
        s = tenant.settings if isinstance(tenant.settings, dict) else {}
        cfg = s.get("tour_booking") if isinstance(s.get("tour_booking"), dict) else {}

        slot_minutes = int(cfg.get("slot_duration_minutes") or 30)
        start_hour = int(cfg.get("start_hour") or 9)
        end_hour = int(cfg.get("end_hour") or 19)
        default_location = str(cfg.get("location") or tenant.name)
        confirmation_message = str(
            cfg.get("confirmation_message")
            or "Your gym tour is booked! We've sent your confirmation by email and SMS."
        )

        date_str = request.query_params.get("date")
        target_date = parse_date(date_str) if date_str else timezone.now().date()
        if target_date is None:
            raise ApplicationError(
                detail="Invalid date format. Use YYYY-MM-DD.",
                code="invalid_date",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        day_start = datetime.combine(target_date, time(start_hour, 0), tzinfo=dt_timezone.utc)
        day_end = datetime.combine(target_date, time(end_hour, 0), tzinfo=dt_timezone.utc)

        booked_starts = set(
            Appointment.unscoped_objects.filter(
                tenant=tenant,
                status__in=[Appointment.Status.BOOKED, Appointment.Status.RESCHEDULED],
                starts_at__gte=day_start,
                starts_at__lt=day_end,
            ).values_list("starts_at", flat=True)
        )
        booked_keys = {dt.replace(second=0, microsecond=0) for dt in booked_starts}

        available_slots: list[str] = []
        cursor = day_start
        now = timezone.now()
        while cursor < day_end:
            if cursor > now and cursor.replace(second=0, microsecond=0) not in booked_keys:
                available_slots.append(cursor.isoformat())
            cursor += timedelta(minutes=slot_minutes)

        return Response(
            {
                **_tenant_branding_summary(tenant),
                "date": target_date.isoformat(),
                "slot_duration_minutes": slot_minutes,
                "location": default_location,
                "confirmation_message": confirmation_message,
                "available_slots": available_slots,
            },
            status=status.HTTP_200_OK,
        )


class PublicTourBookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        summary="Public self-service gym tour booking",
        request=PublicTourBookSerializer,
        responses={201: dict},
    )
    def post(self, request, tenant_slug_or_id: str | None = None):
        tenant = _resolve_tenant_or_404(request, tenant_slug_or_id)
        serializer = PublicTourBookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data

        if (v.get("_hp") or "").strip():
            return Response(
                {"status": "success", "confirmation_message": "Your gym tour is booked!"},
                status=status.HTTP_201_CREATED,
            )

        utm = dict(v.get("utm_data") or {})
        s = tenant.settings if isinstance(tenant.settings, dict) else {}
        cfg = s.get("tour_booking") if isinstance(s.get("tour_booking"), dict) else {}
        location = (v.get("location") or cfg.get("location") or tenant.name).strip()
        confirmation_message = str(
            cfg.get("confirmation_message")
            or "Your gym tour is booked! We've sent your confirmation by email and SMS."
        )

        with tenant_context(tenant):
            contact, _ = ContactService.upsert_from_source(
                first_name=v.get("first_name", ""),
                last_name=v.get("last_name", ""),
                full_name=v.get("full_name", ""),
                email=v.get("email"),
                phone=v.get("phone"),
                source_channel=(v.get("source") or "website").strip(),
                source_page="tour-booking",
                source_form="Online Tour Booking",
                campaign=str(utm.get("utm_campaign") or ""),
                ad_set=str(utm.get("utm_content") or ""),
                ad=str(utm.get("utm_term") or ""),
                tags=["tour-booking"],
                is_form_submission=True,
                emit_events=True,
            )
            appointment = book_appointment(
                contact=contact,
                starts_at=v["starts_at"],
                location=location,
                notes=v.get("notes", ""),
                external_ref="public_tour_booking",
            )
            contact.refresh_from_db()

        return Response(
            {
                "status": "success",
                "appointment_id": str(appointment.id),
                "contact_id": str(contact.id),
                "starts_at": appointment.starts_at.isoformat(),
                "location": appointment.location,
                "stage": contact.lead_status.name if contact.lead_status else "Appointment booked",
                "confirmation_message": confirmation_message,
            },
            status=status.HTTP_201_CREATED,
        )


class PublicReferralConfigView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(summary="Retrieve public referral landing page configuration", responses={200: dict})
    def get(self, request, tenant_slug_or_id: str | None = None):
        tenant = _resolve_tenant_or_404(request, tenant_slug_or_id)
        s = tenant.settings if isinstance(tenant.settings, dict) else {}
        cfg = s.get("referral_program") if isinstance(s.get("referral_program"), dict) else {}
        return Response(
            {
                **_tenant_branding_summary(tenant),
                "title": str(cfg.get("title") or f"You've been invited to {tenant.name}!"),
                "description": str(
                    cfg.get("description")
                    or "Enter your details below to claim your friend's referral offer."
                ),
                "offer": str(cfg.get("offer") or ""),
                "confirmation_message": str(
                    cfg.get("confirmation_message")
                    or "Thanks! Your referral offer has been claimed and our team will be in touch shortly."
                ),
            },
            status=status.HTTP_200_OK,
        )


class PublicReferralSubmitView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    @extend_schema(
        summary="Submit a public referral lead form",
        request=PublicReferralSubmitSerializer,
        responses={201: dict},
    )
    def post(self, request, tenant_slug_or_id: str | None = None):
        tenant = _resolve_tenant_or_404(request, tenant_slug_or_id)
        serializer = PublicReferralSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data

        if (v.get("_hp") or "").strip():
            return Response(
                {"status": "success", "confirmation_message": "Thanks! Your referral has been received."},
                status=status.HTTP_201_CREATED,
            )

        referred_by = v["referred_by"].strip()
        custom_fields = {"referred_by": referred_by}
        if v.get("referred_by_email"):
            custom_fields["referred_by_email"] = v["referred_by_email"].strip().lower()
        if v.get("referred_by_member_id"):
            custom_fields["referred_by_member_id"] = v["referred_by_member_id"].strip()
        if v.get("offer"):
            custom_fields["referral_offer"] = v["offer"].strip()
        if v.get("notes"):
            custom_fields["referral_notes"] = v["notes"].strip()

        utm = dict(v.get("utm_data") or {})
        s = tenant.settings if isinstance(tenant.settings, dict) else {}
        cfg = s.get("referral_program") if isinstance(s.get("referral_program"), dict) else {}
        confirmation_message = str(
            cfg.get("confirmation_message")
            or "Thanks! Your referral offer has been claimed and our team will be in touch shortly."
        )

        with tenant_context(tenant):
            contact, _ = ContactService.upsert_from_source(
                first_name=v.get("first_name", ""),
                last_name=v.get("last_name", ""),
                full_name=v.get("full_name", ""),
                email=v.get("email"),
                phone=v.get("phone"),
                source_channel="referral",
                source_page="referral",
                source_form="Referral Form",
                campaign=str(utm.get("utm_campaign") or ""),
                ad_set=str(utm.get("utm_content") or ""),
                ad=str(utm.get("utm_term") or ""),
                custom_fields=custom_fields,
                tags=["referral"],
                is_form_submission=True,
                emit_events=True,
            )

        return Response(
            {
                "status": "success",
                "contact_id": str(contact.id),
                "referred_by": referred_by,
                "tags": ["referral"],
                "confirmation_message": confirmation_message,
            },
            status=status.HTTP_201_CREATED,
        )
