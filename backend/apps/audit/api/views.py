"""Platform-admin-only read access to the full audit log."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.models import Utilisateur
from apps.audit.api.serializers import (
    AuditQuerySerializer,
    PaginatedAuditResponseSerializer,
)
from apps.audit.models import AuditLog


class AuditPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class AuditLogListView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_audit_read"
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_audit_list",
        parameters=[AuditQuerySerializer],
        responses={
            200: PaginatedAuditResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = AuditQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = AuditLog.objects.all()
        for field in ("entity", "entity_id", "actor_id", "action"):
            value = query.validated_data.get(field)
            if value is not None:
                rows = rows.filter(**{field: value})
        rows = rows.order_by("-created_at", "-id")
        paginator = AuditPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        if page is None:
            raise RuntimeError("Audit pagination could not be applied.")
        page_state = paginator.page
        if page_state is None:
            raise RuntimeError("Audit pagination state is unavailable.")
        payload = {
            "count": page_state.paginator.count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": page,
        }
        return Response(PaginatedAuditResponseSerializer(payload).data, status=status.HTTP_200_OK)
