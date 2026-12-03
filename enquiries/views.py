from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from accounts.permissions import IsOwnerOrAdminOrReadOnly, IsTenantMember
from core.views import TenantScopedViewSet
from enquiries.models import EnquiryForm, EnquiryFormField, EnquirySubmission
from enquiries.selectors import (
    get_enquiry_forms_queryset,
    get_enquiry_submissions_queryset,
)
from enquiries.serializers import (
    EnquiryFormCreateSerializer,
    EnquiryFormDetailSerializer,
    EnquiryFormFieldInputSerializer,
    EnquiryFormFieldReorderSerializer,
    EnquiryFormFieldSerializer,
    EnquiryFormFieldUpdateSerializer,
    EnquiryFormListSerializer,
    EnquiryFormUpdateSerializer,
    EnquirySubmissionSerializer,
)
from enquiries.services import (
    add_enquiry_form_field,
    create_enquiry_form,
    publish_enquiry_form,
    reorder_enquiry_form_fields,
    update_enquiry_form,
    update_enquiry_form_field,
)


class EnquiryFormViewSet(TenantScopedViewSet):
    permission_classes = [IsAuthenticated, IsTenantMember, IsOwnerOrAdminOrReadOnly]
    lookup_value_regex = "[0-9a-f-]{36}"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EnquiryForm.objects.none()
        is_active_param = self.request.query_params.get("is_active")
        is_active = None
        if is_active_param is not None and str(is_active_param).strip() != "":
            is_active = str(is_active_param).strip().lower() in ("true", "1", "yes")
        return get_enquiry_forms_queryset(
            status_filter=self.request.query_params.get("status"),
            is_active=is_active,
            search=self.request.query_params.get("search"),
        )

    def get_serializer_class(self):
        if self.action == "list":
            return EnquiryFormListSerializer
        if self.action == "create":
            return EnquiryFormCreateSerializer
        if self.action in ("update", "partial_update"):
            return EnquiryFormUpdateSerializer
        return EnquiryFormDetailSerializer

    @extend_schema(request=EnquiryFormCreateSerializer, responses={201: EnquiryFormDetailSerializer})
    def create(self, request, *args, **kwargs):
        serializer = EnquiryFormCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data
        form = create_enquiry_form(
            name=v["name"],
            slug=v.get("slug"),
            title=v.get("title", ""),
            description=v.get("description", ""),
            submit_button_text=v.get("submit_button_text", "Submit"),
            confirmation_message=v.get("confirmation_message", ""),
            is_active=v.get("is_active", True),
            default_tag_ids=v.get("default_tag_ids"),
            target_workflow_id=v.get("target_workflow_id"),
            assignee_id=v.get("assignee_id"),
            fields_data=v.get("fields"),
            publish_immediately=v.get("publish_immediately", False),
            published_by=getattr(request, "membership", None),
        )
        return Response(
            EnquiryFormDetailSerializer(form, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=EnquiryFormUpdateSerializer, responses={200: EnquiryFormDetailSerializer})
    def partial_update(self, request, *args, **kwargs):
        form = self.get_object()
        serializer = EnquiryFormUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data
        kwargs_update = {k: val for k, val in v.items() if k not in ("target_workflow_id", "assignee_id")}
        if "target_workflow_id" in v:
            kwargs_update["target_workflow_id"] = v["target_workflow_id"]
        if "assignee_id" in v:
            kwargs_update["assignee_id"] = v["assignee_id"]
        updated = update_enquiry_form(form=form, **kwargs_update)
        return Response(
            EnquiryFormDetailSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=None, responses={200: EnquiryFormDetailSerializer})
    @action(detail=True, methods=["post"], url_path="publish")
    def publish(self, request, pk=None):
        form = self.get_object()
        published = publish_enquiry_form(
            form=form,
            published_by=getattr(request, "membership", None),
        )
        return Response(
            EnquiryFormDetailSerializer(published, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=None, responses={200: EnquiryFormDetailSerializer})
    @action(detail=True, methods=["post"], url_path="activate")
    def activate(self, request, pk=None):
        form = self.get_object()
        updated = update_enquiry_form(form=form, is_active=True)
        return Response(
            EnquiryFormDetailSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=None, responses={200: EnquiryFormDetailSerializer})
    @action(detail=True, methods=["post"], url_path="deactivate")
    def deactivate(self, request, pk=None):
        form = self.get_object()
        updated = update_enquiry_form(form=form, is_active=False)
        return Response(
            EnquiryFormDetailSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        methods=["GET"],
        responses={200: EnquiryFormFieldSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        request=EnquiryFormFieldInputSerializer,
        responses={201: EnquiryFormFieldSerializer},
    )
    @action(detail=True, methods=["get", "post"], url_path="fields")
    def fields_collection(self, request, pk=None):
        form = self.get_object()
        if request.method == "GET":
            qs = form.fields.order_by("order", "created_at", "id")
            return Response(EnquiryFormFieldSerializer(qs, many=True).data)
        serializer = EnquiryFormFieldInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        field = add_enquiry_form_field(form=form, **serializer.validated_data)
        return Response(
            EnquiryFormFieldSerializer(field).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        methods=["PATCH"],
        request=EnquiryFormFieldUpdateSerializer,
        responses={200: EnquiryFormFieldSerializer},
    )
    @action(detail=True, methods=["patch", "delete"], url_path=r"fields/(?P<field_id>[0-9a-f-]{36})")
    def field_detail(self, request, pk=None, field_id=None):
        form = self.get_object()
        field = EnquiryFormField.objects.filter(form=form, pk=field_id).first()
        if field is None:
            raise NotFound("Form field not found.")
        if request.method == "DELETE":
            field.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        serializer = EnquiryFormFieldUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = update_enquiry_form_field(field=field, **serializer.validated_data)
        return Response(EnquiryFormFieldSerializer(updated).data)

    @extend_schema(
        request=EnquiryFormFieldReorderSerializer,
        responses={200: EnquiryFormFieldSerializer(many=True)},
    )
    @action(detail=True, methods=["post"], url_path="fields/reorder")
    def reorder_fields(self, request, pk=None):
        form = self.get_object()
        serializer = EnquiryFormFieldReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reorder_enquiry_form_fields(form=form, field_order=serializer.validated_data["fields"])
        qs = form.fields.order_by("order", "created_at", "id")
        return Response(EnquiryFormFieldSerializer(qs, many=True).data)


class EnquirySubmissionViewSet(TenantScopedViewSet):
    permission_classes = [IsAuthenticated, IsTenantMember]
    serializer_class = EnquirySubmissionSerializer
    lookup_value_regex = "[0-9a-f-]{36}"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EnquirySubmission.objects.none()
        return get_enquiry_submissions_queryset(
            form_id=self.request.query_params.get("form_id"),
            contact_id=self.request.query_params.get("contact_id"),
            status_filter=self.request.query_params.get("status"),
            search=self.request.query_params.get("search"),
        )
