"""Scoped REST endpoints for progression metrics and module closure."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from uuid import UUID

from django.db import IntegrityError
from django.http import Http404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotFound,
    PermissionDenied,
)
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.progression.api.serializers import (
    ExamActionRequestSerializer,
    ExamCancelRequestSerializer,
    ExamEventResponseSerializer,
    ExamListQuerySerializer,
    FinModuleResponseSerializer,
    IdempotencyKeySerializer,
    ModuleDetailResponseSerializer,
    ModuleListQuerySerializer,
    ModuleProgressionResponseSerializer,
    ReopenModuleRequestSerializer,
    ScheduleExamRequestSerializer,
    SignalModuleRequestSerializer,
)
from apps.progression.api.throttles import PROGRESSION_THROTTLE_CLASSES
from apps.progression.domain import ProgressionValidationError
from apps.progression.services import (
    ProgressionConflict,
    annuler_examen,
    detail_module_progression,
    lister_examens,
    lister_modules_progression,
    marquer_examen_compose,
    planifier_examen,
    rouvrir_module,
    signaler_fin_module,
)
from apps.suivi.domain import ReauthenticationRequired


class ProgressionPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The requested progression action violates a domain rule."
    default_code = "PROGRESSION_POLICY_VIOLATION"


class ProgressionConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The requested progression state conflicts with a prior action."
    default_code = "PROGRESSION_CONFLICT"


class ReauthenticationRequiredException(AuthenticationFailed):
    default_detail = "Recent reauthentication is required for this operation."
    default_code = "REAUTH_REQUIRED"


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) else ""


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    """Translate domain and database failures to stable REST responses."""
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound) as exc:
        raise NotFound("The requested progression resource was not found.") from exc
    except ReauthenticationRequired as exc:
        raise ReauthenticationRequiredException() from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc
    except ProgressionConflict as exc:
        raise ProgressionConflictException(str(exc)) from exc
    except ProgressionValidationError as exc:
        raise ProgressionPolicyException(str(exc)) from exc
    except IntegrityError as exc:
        raise ProgressionConflictException() from exc


def _idempotency_key(request: Request) -> UUID:
    raw_value = request.headers.get("Idempotency-Key")
    serializer = IdempotencyKeySerializer(data={"key": raw_value})
    serializer.is_valid(raise_exception=True)
    return cast(UUID, serializer.validated_data["key"])


READ_ROLES = (
    Utilisateur.Role.DELEGUE,
    Utilisateur.Role.DIRECTEUR,
    Utilisateur.Role.ADMIN_PLATEFORME,
)


class ModuleListView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="modules_progression_list",
        parameters=[ModuleListQuerySerializer],
        responses={
            200: ModuleProgressionResponseSerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = ModuleListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = _call(
            lister_modules_progression,
            actor=cast(Utilisateur, request.user),
            classe_id=query.validated_data.get("classe"),
            statut=query.validated_data.get("statut"),
        )
        return Response(ModuleProgressionResponseSerializer(rows, many=True).data)


class ModuleDetailView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="modules_progression_detail",
        responses={
            200: ModuleDetailResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, module_id: UUID) -> Response:
        result = _call(
            detail_module_progression,
            actor=cast(Utilisateur, request.user),
            module_id=module_id,
        )
        return Response(ModuleDetailResponseSerializer(result).data)


class ModuleSignalEndView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_write"
    required_roles = (Utilisateur.Role.DELEGUE,)

    @extend_schema(
        operation_id="modules_signaler_fin",
        request=SignalModuleRequestSerializer,
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        responses={
            201: FinModuleResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, module_id: UUID) -> Response:
        serializer = SignalModuleRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        event = _call(
            signaler_fin_module,
            actor=cast(Utilisateur, request.user),
            module_id=module_id,
            observation=fields.get("observation", ""),
            cle_idempotence=_idempotency_key(request),
            reauth_token=fields["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(FinModuleResponseSerializer(event).data, status=status.HTTP_201_CREATED)


class ModuleReopenView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_write"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="modules_rouvrir",
        request=ReopenModuleRequestSerializer,
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        responses={
            201: FinModuleResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, module_id: UUID) -> Response:
        serializer = ReopenModuleRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        event = _call(
            rouvrir_module,
            actor=cast(Utilisateur, request.user),
            module_id=module_id,
            justification=fields["justification"],
            cle_idempotence=_idempotency_key(request),
            reauth_token=fields["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(FinModuleResponseSerializer(event).data, status=status.HTTP_201_CREATED)


class ExamListCreateView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="examens_list",
        parameters=[ExamListQuerySerializer],
        responses={200: ExamEventResponseSerializer(many=True), 400: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request) -> Response:
        query = ExamListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = _call(
            lister_examens,
            actor=cast(Utilisateur, request.user),
            classe_id=query.validated_data["classe"],
            du=query.validated_data.get("du"),
            au=query.validated_data.get("au"),
        )
        return Response(ExamEventResponseSerializer(rows, many=True).data)

    @extend_schema(
        operation_id="examens_planifier",
        request=ScheduleExamRequestSerializer,
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        responses={
            201: ExamEventResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = ScheduleExamRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        event = _call(
            planifier_examen,
            actor=cast(Utilisateur, request.user),
            module_id=fields["module_id"],
            exam_date=fields["date"],
            start=fields["heure_debut"],
            end=fields["heure_fin"],
            location=fields.get("lieu", ""),
            idempotency_key=_idempotency_key(request),
            reauth_token=fields["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(ExamEventResponseSerializer(event).data, status=status.HTTP_201_CREATED)


class ExamComposeView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_write"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="examens_marquer_compose",
        request=ExamActionRequestSerializer,
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        responses={
            201: ExamEventResponseSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, exam_id: UUID) -> Response:
        serializer = ExamActionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = _call(
            marquer_examen_compose,
            actor=cast(Utilisateur, request.user),
            exam_id=exam_id,
            idempotency_key=_idempotency_key(request),
            reauth_token=serializer.validated_data["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(ExamEventResponseSerializer(event).data, status=status.HTTP_201_CREATED)


class ExamCancelView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PROGRESSION_THROTTLE_CLASSES
    throttle_scope = "progression_write"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="examens_annuler",
        request=ExamCancelRequestSerializer,
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        responses={
            201: ExamEventResponseSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, exam_id: UUID) -> Response:
        serializer = ExamCancelRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = _call(
            annuler_examen,
            actor=cast(Utilisateur, request.user),
            exam_id=exam_id,
            motif=serializer.validated_data["motif"],
            idempotency_key=_idempotency_key(request),
            reauth_token=serializer.validated_data["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(ExamEventResponseSerializer(event).data, status=status.HTTP_201_CREATED)
