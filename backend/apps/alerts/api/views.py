"""Recipient-scoped REST endpoints for in-app alerts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from uuid import UUID

from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.alerts.api.serializers import (
    AlertMarkAllReadResponseSerializer,
    AlertQuerySerializer,
    AlertResponseSerializer,
    AlertThresholdRequestSerializer,
    AlertThresholdResponseSerializer,
    EmptyRequestSerializer,
    PaginatedAlertsResponseSerializer,
)
from apps.alerts.api.throttles import ALERTS_THROTTLE_CLASSES
from apps.alerts.services import (
    lister_alertes,
    marquer_alerte_lue,
    marquer_toutes_alertes_lues,
)
from apps.alerts.thresholds import get_alert_thresholds, update_alert_thresholds


class AlertsPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class AlertPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The alert request violates an application rule."
    default_code = "ALERT_POLICY_VIOLATION"


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound) as exc:
        raise NotFound("The requested alert was not found.") from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc


ALERT_ROLES = (
    Utilisateur.Role.DELEGUE,
    Utilisateur.Role.DIRECTEUR,
    Utilisateur.Role.ADMIN_PLATEFORME,
)


class AlertListView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = ALERTS_THROTTLE_CLASSES
    throttle_scope = "alerts_read"
    required_roles = ALERT_ROLES

    @extend_schema(
        operation_id="alertes_list",
        parameters=[AlertQuerySerializer],
        responses={
            200: PaginatedAlertsResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = AlertQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = _call(lister_alertes, actor=cast(Utilisateur, request.user))
        unread_count = rows.filter(lue_le__isnull=True).count()
        paginator = AlertsPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        if page is None:
            raise APIException("Alert pagination could not be applied.")
        page_state = paginator.page
        if page_state is None:
            raise APIException("Alert pagination state is unavailable.")
        payload = {
            "count": page_state.paginator.count,
            "unread_count": unread_count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": page,
        }
        return Response(PaginatedAlertsResponseSerializer(payload).data)


class AlertMarkReadView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = ALERTS_THROTTLE_CLASSES
    throttle_scope = "alerts_write"
    required_roles = ALERT_ROLES

    @extend_schema(
        operation_id="alertes_mark_read",
        request=EmptyRequestSerializer,
        responses={
            200: AlertResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def patch(self, request: Request, alerte_id: UUID) -> Response:
        serializer = EmptyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        alert = _call(
            marquer_alerte_lue,
            actor=cast(Utilisateur, request.user),
            alerte_id=alerte_id,
        )
        return Response(AlertResponseSerializer(alert).data, status=status.HTTP_200_OK)


class AlertMarkAllReadView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = ALERTS_THROTTLE_CLASSES
    throttle_scope = "alerts_write"
    required_roles = ALERT_ROLES

    @extend_schema(
        operation_id="alertes_mark_all_read",
        request=EmptyRequestSerializer,
        responses={
            200: AlertMarkAllReadResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def patch(self, request: Request) -> Response:
        serializer = EmptyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = _call(
            marquer_toutes_alertes_lues,
            actor=cast(Utilisateur, request.user),
        )
        return Response(AlertMarkAllReadResponseSerializer({"modifiees": updated}).data)


class AdminAlertThresholdsView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = ALERTS_THROTTLE_CLASSES
    throttle_scope = "alerts_write"
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_alert_thresholds_read",
        responses={
            200: AlertThresholdResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        del request
        return Response(AlertThresholdResponseSerializer(get_alert_thresholds()).data)

    @extend_schema(
        operation_id="admin_alert_thresholds_update",
        request=AlertThresholdRequestSerializer,
        responses={
            200: AlertThresholdResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def patch(self, request: Request) -> Response:
        serializer = AlertThresholdRequestSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        service_changes = {
            external: values[internal]
            for internal, external in (
                ("ecart_progression_minutes", "DASHBOARD_DELAY_THRESHOLD_MINUTES"),
                ("sans_declaration_heures", "DASHBOARD_UNREPORTED_AFTER_HOURS"),
                ("report_sans_rattrapage_jours", "ALERT_REPORT_NO_MAKEUP_AFTER_DAYS"),
            )
            if internal in values
        }
        try:
            result = update_alert_thresholds(
                actor=cast(Utilisateur, request.user),
                changes=service_changes,
                request_id=str(getattr(request, "request_id", "")),
                ip=request.META.get("REMOTE_ADDR"),
            )
        except PolicyViolation as exc:
            raise PermissionDenied(str(exc)) from exc
        except ValueError as exc:
            raise AlertPolicyException(str(exc)) from exc
        return Response(AlertThresholdResponseSerializer(result).data)
