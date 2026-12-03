import csv
import io
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from accounts.permissions import IsOwnerOrAdminOrReadOnly, IsTenantMember
from core.views import TenantScopedViewSet
from waitlists.models import (
    Waitlist,
    WaitlistNotificationHistory,
    WaitlistRegistration,
)
from waitlists.selectors import (
    get_waitlist_notification_history_queryset,
    get_waitlist_registrations_queryset,
    get_waitlist_schedules_queryset,
    get_waitlists_queryset,
)
from waitlists.serializers import (
    WaitlistCreateSerializer,
    WaitlistLaunchAnnounceSerializer,
    WaitlistNotificationHistorySerializer,
    WaitlistNotificationScheduleCreateSerializer,
    WaitlistNotificationScheduleSerializer,
    WaitlistRegistrationSerializer,
    WaitlistRegistrationStatusUpdateSerializer,
    WaitlistSerializer,
    WaitlistUpdateSerializer,
)
from waitlists.services import (
    create_waitlist,
    create_waitlist_notification_schedule,
    retry_failed_waitlist_notification,
    trigger_waitlist_launch_announcement,
    update_waitlist,
    update_waitlist_registration_status,
)


class WaitlistViewSet(TenantScopedViewSet):
    permission_classes = [IsAuthenticated, IsTenantMember, IsOwnerOrAdminOrReadOnly]
    lookup_value_regex = "[0-9a-f-]{36}"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Waitlist.objects.none()
        is_active_param = self.request.query_params.get("is_active")
        is_active = None
        if is_active_param is not None and str(is_active_param).strip() != "":
            is_active = str(is_active_param).strip().lower() in ("true", "1", "yes")
        return get_waitlists_queryset(
            modality_id=self.request.query_params.get("modality_id"),
            status_filter=self.request.query_params.get("status"),
            is_active=is_active,
            search=self.request.query_params.get("search"),
        )

    def get_serializer_class(self):
        if self.action == "create":
            return WaitlistCreateSerializer
        if self.action in ("update", "partial_update"):
            return WaitlistUpdateSerializer
        return WaitlistSerializer

    @extend_schema(request=WaitlistCreateSerializer, responses={201: WaitlistSerializer})
    def create(self, request, *args, **kwargs):
        serializer = WaitlistCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wl = create_waitlist(**serializer.validated_data)
        return Response(
            WaitlistSerializer(wl, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=WaitlistUpdateSerializer, responses={200: WaitlistSerializer})
    def partial_update(self, request, *args, **kwargs):
        wl = self.get_object()
        serializer = WaitlistUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = update_waitlist(waitlist=wl, **serializer.validated_data)
        return Response(
            WaitlistSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=None, responses={200: WaitlistSerializer})
    @action(detail=True, methods=["post"], url_path="activate")
    def activate(self, request, pk=None):
        wl = self.get_object()
        updated = update_waitlist(waitlist=wl, is_active=True)
        return Response(WaitlistSerializer(updated, context={"request": request}).data)

    @extend_schema(request=None, responses={200: WaitlistSerializer})
    @action(detail=True, methods=["post"], url_path="deactivate")
    def deactivate(self, request, pk=None):
        wl = self.get_object()
        updated = update_waitlist(waitlist=wl, is_active=False)
        return Response(WaitlistSerializer(updated, context={"request": request}).data)

    @extend_schema(responses={200: WaitlistRegistrationSerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="registrations")
    def registrations(self, request, pk=None):
        wl = self.get_object()
        qs = get_waitlist_registrations_queryset(
            waitlist=wl,
            status_filter=request.query_params.get("status"),
            search=request.query_params.get("search"),
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(WaitlistRegistrationSerializer(page, many=True).data)
        return Response(WaitlistRegistrationSerializer(qs, many=True).data)

    @extend_schema(responses={200: bytes})
    @action(detail=True, methods=["get"], url_path="registrations/export")
    def export_registrations(self, request, pk=None):
        wl = self.get_object()
        qs = get_waitlist_registrations_queryset(
            waitlist=wl,
            status_filter=request.query_params.get("status"),
            search=request.query_params.get("search"),
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([
            "id",
            "email",
            "name",
            "phone",
            "modality_id",
            "status",
            "marketing_consent",
            "source",
            "registered_at",
            "notified_at",
            "converted_at",
            "unsubscribed_at",
        ])
        for reg in qs:
            writer.writerow([
                str(reg.id),
                reg.email,
                reg.name,
                reg.phone,
                reg.modality_id,
                reg.status,
                reg.marketing_consent,
                reg.source,
                reg.registered_at.isoformat() if reg.registered_at else "",
                reg.notified_at.isoformat() if reg.notified_at else "",
                reg.converted_at.isoformat() if reg.converted_at else "",
                reg.unsubscribed_at.isoformat() if reg.unsubscribed_at else "",
            ])
        resp = HttpResponse(buffer.getvalue(), content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="waitlist-{wl.slug}-registrations.csv"'
        return resp

    @extend_schema(
        methods=["GET"],
        responses={200: WaitlistNotificationScheduleSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        request=WaitlistNotificationScheduleCreateSerializer,
        responses={201: WaitlistNotificationScheduleSerializer},
    )
    @action(detail=True, methods=["get", "post"], url_path="schedules")
    def schedules(self, request, pk=None):
        wl = self.get_object()
        if request.method == "GET":
            qs = get_waitlist_schedules_queryset(waitlist=wl)
            return Response(WaitlistNotificationScheduleSerializer(qs, many=True).data)
        serializer = WaitlistNotificationScheduleCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sched = create_waitlist_notification_schedule(
            waitlist=wl,
            created_by=request.user,
            **serializer.validated_data,
        )
        return Response(
            WaitlistNotificationScheduleSerializer(sched).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        request=WaitlistLaunchAnnounceSerializer,
        responses={201: WaitlistNotificationScheduleSerializer},
    )
    @action(detail=True, methods=["post"], url_path="announce-launch")
    def announce_launch(self, request, pk=None):
        wl = self.get_object()
        serializer = WaitlistLaunchAnnounceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sched = trigger_waitlist_launch_announcement(
            waitlist=wl,
            created_by=request.user,
            **serializer.validated_data,
        )
        return Response(
            WaitlistNotificationScheduleSerializer(sched).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(responses={200: WaitlistNotificationHistorySerializer(many=True)})
    @action(detail=True, methods=["get"], url_path="notifications")
    def notifications(self, request, pk=None):
        wl = self.get_object()
        qs = get_waitlist_notification_history_queryset(
            waitlist=wl,
            registration_id=request.query_params.get("registration_id"),
        )
        return Response(WaitlistNotificationHistorySerializer(qs, many=True).data)

    @extend_schema(request=None, responses={200: WaitlistNotificationHistorySerializer})
    @action(
        detail=True,
        methods=["post"],
        url_path=r"notifications/(?P<history_id>[0-9a-f-]{36})/retry",
    )
    def retry_notification(self, request, pk=None, history_id=None):
        wl = self.get_object()
        hist = WaitlistNotificationHistory.objects.select_related(
            "waitlist", "registration", "registration__contact", "schedule", "schedule__template"
        ).filter(waitlist=wl, pk=history_id).first()
        if hist is None:
            raise NotFound("Notification history record not found.")
        updated = retry_failed_waitlist_notification(hist)
        return Response(WaitlistNotificationHistorySerializer(updated).data)


class WaitlistRegistrationViewSet(TenantScopedViewSet):
    permission_classes = [IsAuthenticated, IsTenantMember, IsOwnerOrAdminOrReadOnly]
    lookup_value_regex = "[0-9a-f-]{36}"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return WaitlistRegistration.objects.none()
        return get_waitlist_registrations_queryset(
            waitlist_id=self.request.query_params.get("waitlist_id"),
            status_filter=self.request.query_params.get("status"),
            modality_id=self.request.query_params.get("modality_id"),
            search=self.request.query_params.get("search"),
        )

    def get_serializer_class(self):
        if self.action in ("update", "partial_update"):
            return WaitlistRegistrationStatusUpdateSerializer
        return WaitlistRegistrationSerializer

    @extend_schema(
        request=WaitlistRegistrationStatusUpdateSerializer,
        responses={200: WaitlistRegistrationSerializer},
    )
    def partial_update(self, request, *args, **kwargs):
        reg = self.get_object()
        serializer = WaitlistRegistrationStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = update_waitlist_registration_status(
            registration=reg,
            new_status=serializer.validated_data["status"],
        )
        return Response(WaitlistRegistrationSerializer(updated).data)
