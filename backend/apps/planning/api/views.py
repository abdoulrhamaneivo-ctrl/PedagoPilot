"""Read and revision-validation endpoints for weekly programs."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date as Date
from typing import Any
from uuid import UUID

from django.db import IntegrityError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope
from apps.planning.api.serializers import (
    EmptyRequestSerializer,
    ProgrammationDiffResponseSerializer,
    ProgrammationListQuerySerializer,
    ProgrammationResponseSerializer,
    ProgrammationRevisionCreateSerializer,
    ProgrammationVersionResponseSerializer,
    RevisionConflictResolutionResponseSerializer,
    SeanceListQuerySerializer,
    SeanceVersionResponseSerializer,
    VersionDiffQuerySerializer,
)
from apps.planning.api.throttles import PLANNING_THROTTLE_CLASSES
from apps.planning.domain import PlanningConflict, PlanningValidationError
from apps.planning.selectors import (
    get_programmation,
    select_occurrences,
    select_occurrences_for_class_day,
    select_programmations,
    select_versions,
)
from apps.planning.services import (
    calculate_programmation_diff,
    confirm_programmation_version,
    prepare_programmation_version,
    resoudre_conflit_revision,
    validate_programmation_revision,
)
from apps.referentiel.selectors import get_class

READ_ROLES = (
    Utilisateur.Role.DELEGUE,
    Utilisateur.Role.DIRECTEUR,
    Utilisateur.Role.ADMIN_PLATEFORME,
)


class PlanningPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The requested operation violates a planning rule."
    default_code = "PLANNING_POLICY_VIOLATION"


class PlanningConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The requested planning state conflicts with an existing version."
    default_code = "PLANNING_CONFLICT"


class PlanningClassInactiveException(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_detail = "The class is inactive and cannot receive a planning change."
    default_code = "CLASS_NOT_ACTIVE"


def _scope(request: Request) -> Scope:
    value = getattr(request, "scope", None)
    if not isinstance(value, Scope):
        raise PermissionDenied("The server-derived access scope is unavailable.")
    return value


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) else ""


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    """Translate expected domain and database failures to stable REST errors."""
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound) as exc:
        raise NotFound("The requested planning resource was not found.") from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc
    except PlanningValidationError as exc:
        if str(exc) == "CLASS_NOT_ACTIVE":
            raise PlanningClassInactiveException() from exc
        raise PlanningPolicyException(str(exc)) from exc
    except PlanningConflict as exc:
        raise PlanningConflictException(str(exc)) from exc
    except IntegrityError as exc:
        raise PlanningConflictException() from exc


def _query(serializer_class: type[Any], request: Request) -> dict[str, Any]:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class ProgrammationListView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="programmations_list",
        parameters=[ProgrammationListQuerySerializer],
        responses={
            200: ProgrammationResponseSerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        filters = _query(ProgrammationListQuerySerializer, request)
        queryset = select_programmations(_scope(request))
        model_filters: dict[str, Any] = {}
        if "classe" in filters:
            model_filters["classe_id"] = filters["classe"]
        if "annee" in filters:
            model_filters["annee_academique_id"] = filters["annee"]
        if "semaine" in filters:
            model_filters["numero_semaine"] = filters["semaine"]
        queryset = queryset.filter(**model_filters)
        return Response(ProgrammationResponseSerializer(queryset, many=True).data)


class ProgrammationVersionsView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="programmations_versions_list",
        responses={
            200: ProgrammationVersionResponseSerializer(many=True),
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, programmation_id: UUID) -> Response:
        scope = _scope(request)
        _call(get_programmation, scope=scope, programmation_id=programmation_id)
        versions = select_versions(scope, programmation_id)
        return Response(ProgrammationVersionResponseSerializer(versions, many=True).data)


class ProgrammationDiffView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="programmations_diff",
        parameters=[VersionDiffQuerySerializer],
        responses={
            200: ProgrammationDiffResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, programmation_id: UUID) -> Response:
        filters = _query(VersionDiffQuerySerializer, request)
        scope = _scope(request)
        result = _call(
            calculate_programmation_diff,
            scope=scope,
            programmation_id=programmation_id,
            version_a_id=filters["a"],
            version_b_id=filters["b"],
        )
        return Response(ProgrammationDiffResponseSerializer(result).data)


class SeanceListView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = READ_ROLES

    @extend_schema(
        operation_id="seances_list",
        parameters=[SeanceListQuerySerializer],
        responses={
            200: SeanceVersionResponseSerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        filters = _query(SeanceListQuerySerializer, request)
        queryset = select_occurrences(_scope(request))
        if "classe" in filters:
            queryset = queryset.filter(version__programmation__classe_id=filters["classe"])
        if "date" in filters:
            queryset = queryset.filter(date=filters["date"])
        else:
            if "du" in filters:
                queryset = queryset.filter(date__gte=filters["du"])
            if "au" in filters:
                queryset = queryset.filter(date__lte=filters["au"])
        if "statut" in filters:
            queryset = queryset.filter(statut_suivi=filters["statut"])
        if "module" in filters:
            queryset = queryset.filter(module_id=filters["module"])
        if "enseignant" in filters:
            queryset = queryset.filter(enseignant_id=filters["enseignant"])
        return Response(SeanceVersionResponseSerializer(queryset, many=True).data)


class ClasseJourView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = (Utilisateur.Role.DELEGUE,)

    @extend_schema(
        operation_id="classe_jour_seances",
        responses={
            200: SeanceVersionResponseSerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, classe_id: UUID, date: str) -> Response:
        try:
            parsed_date = Date.fromisoformat(date)
        except ValueError as exc:
            raise ValidationError({"date": "Enter a valid ISO date."}) from exc

        scope = _scope(request)
        _call(get_class, scope=scope, class_id=classe_id)
        occurrences = select_occurrences_for_class_day(scope, classe_id, parsed_date)
        return Response(SeanceVersionResponseSerializer(occurrences, many=True).data)


class RevisionConflictsView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_read"
    required_roles = (Utilisateur.Role.DIRECTEUR, Utilisateur.Role.ADMIN_PLATEFORME)

    @extend_schema(
        operation_id="classe_revision_conflicts_list",
        responses={
            200: SeanceVersionResponseSerializer(many=True),
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, classe_id: UUID) -> Response:
        scope = _scope(request)
        _call(get_class, scope=scope, class_id=classe_id)
        rows = select_occurrences(scope, include_history=True).filter(
            version__programmation__classe_id=classe_id,
            conflit_revision=True,
        )
        return Response(SeanceVersionResponseSerializer(rows, many=True).data)


class RevisionConflictResolveView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_validate"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="seance_revision_conflict_resolve",
        request=EmptyRequestSerializer,
        responses={
            200: RevisionConflictResolutionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, seance_id: UUID) -> Response:
        body = EmptyRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        occurrence_ids = _call(
            resoudre_conflit_revision,
            actor=request.user,
            seance_id=seance_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        payload = {
            "seance_id": seance_id,
            "resolved_occurrence_ids": occurrence_ids,
            "count": len(occurrence_ids),
        }
        return Response(RevisionConflictResolutionResponseSerializer(payload).data)


class ProgrammationVersionValidateView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_validate"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="programmation_version_validate",
        request=None,
        responses={
            200: ProgrammationVersionResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(
        self,
        request: Request,
        programmation_id: UUID,
        version_id: UUID,
    ) -> Response:
        body = EmptyRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        version = _call(
            validate_programmation_revision,
            actor=request.user,
            programmation_id=programmation_id,
            version_id=version_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(ProgrammationVersionResponseSerializer(version).data)


class ProgrammationRevisionCreateView(APIView):
    """Let a class director prepare a complete replacement for a published week."""

    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_validate"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="programmation_revision_create",
        request=ProgrammationRevisionCreateSerializer,
        responses={
            201: ProgrammationVersionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, programmation_id: UUID) -> Response:
        body = ProgrammationRevisionCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        programmation = _call(
            get_programmation,
            scope=_scope(request),
            programmation_id=programmation_id,
        )
        values = body.validated_data
        version = _call(
            prepare_programmation_version,
            actor=request.user,
            classe_id=programmation.classe_id,
            annee_academique_id=programmation.annee_academique_id,
            numero_semaine=programmation.numero_semaine,
            date_debut=programmation.date_debut,
            date_fin=programmation.date_fin,
            sessions=values["seances"],
            expected_base_version_id=values["base_version_id"],
            motif_revision=values["motif_revision"],
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(
            ProgrammationVersionResponseSerializer(version).data,
            status=status.HTTP_201_CREATED,
        )


class ProgrammationVersionConfirmView(APIView):
    """Publish a clean manual revision after the director reviews its diff."""

    permission_classes = (HasScopePermission,)
    throttle_classes = PLANNING_THROTTLE_CLASSES
    throttle_scope = "planning_validate"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="programmation_version_confirm",
        request=EmptyRequestSerializer,
        responses={
            200: ProgrammationVersionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(
        self,
        request: Request,
        programmation_id: UUID,
        version_id: UUID,
    ) -> Response:
        body = EmptyRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        version = _call(
            confirm_programmation_version,
            actor=request.user,
            programmation_id=programmation_id,
            version_id=version_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(ProgrammationVersionResponseSerializer(version).data)
