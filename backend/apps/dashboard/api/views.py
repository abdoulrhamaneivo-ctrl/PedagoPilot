"""Scoped, read-only dashboard endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.dashboard.api.serializers import (
    DashboardAttentionResponseSerializer,
    DashboardKpisResponseSerializer,
    DashboardQuerySerializer,
    DashboardSeriesResponseSerializer,
)
from apps.dashboard.domain import DashboardValidationError
from apps.dashboard.services import dashboard_attention, dashboard_kpis, dashboard_series
from apps.progression.api.throttles import PROGRESSION_THROTTLE_CLASSES


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    """Translate expected dashboard-domain failures to stable REST errors."""
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound) as exc:
        raise NotFound("The requested dashboard resource was not found.") from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc
    except DashboardValidationError as exc:
        raise ValidationError(str(exc)) from exc


class DashboardReadView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_read"
    required_roles = (Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE)

    def _filters(self, request: Request) -> dict[str, Any]:
        serializer = DashboardQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        return cast(dict[str, Any], serializer.validated_data)

    def _payload(self, request: Request, service: Callable[..., Any]) -> Any:
        return _call(
            service,
            actor=cast(Utilisateur, request.user),
            filters=self._filters(request),
        )


class DashboardKpisView(DashboardReadView):
    @extend_schema(
        operation_id="dashboard_kpis",
        description="Aggregated session and module indicators for the actor's authorized scope.",
        parameters=[DashboardQuerySerializer],
        responses={
            200: DashboardKpisResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-query-parameters": True,
            "x-week-filter": "ProgrammationHebdo.numero_semaine",
        },
    )
    def get(self, request: Request) -> Response:
        payload = self._payload(request, dashboard_kpis)
        return Response(DashboardKpisResponseSerializer(payload).data)


class DashboardSeriesView(DashboardReadView):
    @extend_schema(
        operation_id="dashboard_series",
        description="Time series and module progress for the actor's authorized scope.",
        parameters=[DashboardQuerySerializer],
        responses={
            200: DashboardSeriesResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-query-parameters": True,
            "x-week-filter": "ProgrammationHebdo.numero_semaine",
        },
    )
    def get(self, request: Request) -> Response:
        payload = self._payload(request, dashboard_series)
        return Response(DashboardSeriesResponseSerializer(payload).data)


class DashboardAttentionView(DashboardReadView):
    @extend_schema(
        operation_id="dashboard_attention",
        description="Modules requiring attention in the actor's authorized scope.",
        parameters=[DashboardQuerySerializer],
        responses={
            200: DashboardAttentionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-query-parameters": True,
            "x-week-filter": "ProgrammationHebdo.numero_semaine",
        },
    )
    def get(self, request: Request) -> Response:
        payload = self._payload(request, dashboard_attention)
        return Response(DashboardAttentionResponseSerializer(payload).data)
