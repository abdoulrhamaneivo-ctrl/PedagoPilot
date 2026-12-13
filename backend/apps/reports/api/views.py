"""Scoped report creation and authenticated private-file download endpoints."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from django.http import FileResponse, Http404, HttpResponseBase
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    NotFound,
    ParseError,
    PermissionDenied,
    ValidationError,
)
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.reports.api.serializers import (
    RapportCreateSerializer,
    RapportListQuerySerializer,
    RapportResponseSerializer,
)
from apps.reports.api.throttles import REPORTS_THROTTLE_CLASSES
from apps.reports.domain import (
    ReportConflictError,
    ReportNotFoundError,
    ReportValidationError,
)
from apps.reports.models import Rapport
from apps.reports.services import demander_rapport, lister_rapports, obtenir_rapport


class ReportConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The report request conflicts with an earlier request."
    default_code = "REPORT_CONFLICT"


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound, ReportNotFoundError) as exc:
        raise NotFound("The requested report was not found.") from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc
    except ReportConflictError as exc:
        raise ReportConflict from exc
    except ReportValidationError as exc:
        raise ValidationError(str(exc)) from exc


REPORT_ROLES = (Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE)


class ReportCreateView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = REPORTS_THROTTLE_CLASSES
    throttle_scope = "reports_create"
    required_roles = REPORT_ROLES

    def get_throttles(self) -> list[Any]:
        self.throttle_scope = "reports_read" if self.request.method == "GET" else "reports_create"
        return super().get_throttles()

    @extend_schema(
        operation_id="reports_create",
        description=(
            "Create a scoped private export. Requests covering more than 2,000 rows are queued. "
            "The Idempotency-Key header is required."
        ),
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        request=RapportCreateSerializer,
        responses={
            201: RapportResponseSerializer,
            202: RapportResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-request-fields": True,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = RapportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_key = request.headers.get("Idempotency-Key", "")
        try:
            key = UUID(raw_key)
        except (TypeError, ValueError) as exc:
            raise ParseError("A valid Idempotency-Key UUID header is required.") from exc

        payload = cast(dict[str, Any], serializer.validated_data)
        rapport = _call(
            demander_rapport,
            actor=cast(Utilisateur, request.user),
            type_rapport=payload["type"],
            format_rapport=payload["format"],
            parametres=payload["parametres"],
            cle_idempotence=key,
            request_id=getattr(request, "request_id", ""),
            ip=request.META.get("REMOTE_ADDR"),
        )
        response_status = (
            status.HTTP_202_ACCEPTED
            if rapport.etat in {Rapport.Etat.EN_ATTENTE, Rapport.Etat.EN_COURS}
            else status.HTTP_201_CREATED
        )
        response = Response(
            RapportResponseSerializer(rapport, context={"request": request}).data,
            status=response_status,
        )
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(
        operation_id="reports_list",
        description=(
            "List at most 50 private reports created by the authenticated actor whose full class "
            "scope is still authorized. An optional class filter narrows the history."
        ),
        parameters=[
            OpenApiParameter(
                name="classe_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=False,
            )
        ],
        responses={
            200: RapportResponseSerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
        extensions={"x-required-roles": ["DIRECTEUR", "DELEGUE"], "x-scope-enforced": True},
    )
    def get(self, request: Request) -> Response:
        query = RapportListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        reports = _call(
            lister_rapports,
            actor=cast(Utilisateur, request.user),
            class_id=query.validated_data.get("classe_id"),
        )
        response = Response(
            RapportResponseSerializer(
                reports,
                many=True,
                context={"request": request},
            ).data
        )
        response["Cache-Control"] = "private, no-store"
        return response


class ReportDetailView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = REPORTS_THROTTLE_CLASSES
    throttle_scope = "reports_read"
    required_roles = REPORT_ROLES

    @extend_schema(
        operation_id="reports_retrieve_or_download",
        description=(
            "Return processing status, or stream the completed private export after checking the "
            "creator's current class scope."
        ),
        responses={
            (200, "application/json"): RapportResponseSerializer,
            (200, "application/pdf"): OpenApiTypes.BINARY,
            (
                200,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ): OpenApiTypes.BINARY,
            (200, "text/csv"): OpenApiTypes.BINARY,
            202: RapportResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={"x-required-roles": ["DIRECTEUR", "DELEGUE"], "x-scope-enforced": True},
    )
    def get(self, request: Request, rapport_id: UUID) -> HttpResponseBase:
        rapport, file_path = _call(
            obtenir_rapport,
            actor=cast(Utilisateur, request.user),
            rapport_id=rapport_id,
            request_id=getattr(request, "request_id", ""),
            ip=request.META.get("REMOTE_ADDR"),
        )
        if file_path is None:
            status_response = Response(
                RapportResponseSerializer(rapport, context={"request": request}).data,
                status=status.HTTP_202_ACCEPTED
                if rapport.etat in {Rapport.Etat.EN_ATTENTE, Rapport.Etat.EN_COURS}
                else status.HTTP_200_OK,
            )
            status_response["Cache-Control"] = "private, no-store"
            return status_response

        if not isinstance(file_path, Path) or not file_path.is_file():
            raise NotFound("The completed report is no longer available.")
        mime_type = {
            Rapport.Format.PDF: "application/pdf",
            Rapport.Format.XLSX: (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            Rapport.Format.CSV: "text/csv; charset=utf-8",
        }[rapport.format]
        file_response = FileResponse(
            file_path.open("rb"),
            as_attachment=True,
            filename=f"rapport_{rapport.pk}.{rapport.format.lower()}",
            content_type=mime_type,
        )
        file_response["Cache-Control"] = "private, no-store"
        file_response["X-Content-Type-Options"] = "nosniff"
        return file_response
