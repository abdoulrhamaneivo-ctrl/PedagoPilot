"""REST endpoints for scoped declaration signing and history."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from uuid import UUID

from django.db import IntegrityError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotFound,
    PermissionDenied,
)
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope
from apps.suivi.admin_services import (
    RattrapageConflict,
    RattrapageValidationError,
    enregistrer_rattrapage_historique,
    lister_seances_a_rattraper,
)
from apps.suivi.api.serializers import (
    DeclarationCorrectionAcceptedSerializer,
    DeclarationCorrectionRequestSerializer,
    DeclarationHistoryQuerySerializer,
    DeclarationHistoryResponseSerializer,
    DeclarationLotRequestSerializer,
    DeclarationLotResponseSerializer,
    DeclarationRectifyRequestSerializer,
    DeclarationResponseSerializer,
    RattrapageBatchRequestSerializer,
    RattrapageBatchResponseSerializer,
    RattrapageCandidatePageResponseSerializer,
    RattrapageCandidateResponseSerializer,
    RattrapageQuerySerializer,
)
from apps.suivi.api.throttles import SUIVI_THROTTLE_CLASSES
from apps.suivi.domain import DeclarationValidationError, ReauthenticationRequired
from apps.suivi.selectors import select_lot_declarations, select_rattrapages
from apps.suivi.services import (
    DeclarationConflict,
    get_declaration_history,
    rectify_declaration,
    request_declaration_rectification,
    sign_declaration_lot,
)


class DeclarationPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The declaration violates a follow-up rule."
    default_code = "DECLARATION_POLICY_VIOLATION"


class SessionFutureException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "Une séance ne peut pas être signée avant son heure prévue de début."
    default_code = "SESSION_IN_FUTURE"


class ReauthenticationRequiredException(AuthenticationFailed):
    default_detail = "Recent reauthentication is required for this operation."
    default_code = "REAUTH_REQUIRED"


class DeclarationConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The declaration conflicts with the current state."
    default_code = "DECLARATION_CONFLICT"


class DeclarationPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request: Request) -> int | None:
        if request.query_params.get(self.page_size_query_param) == "":
            return self.page_size
        return super().get_page_size(request)


class RattrapagePagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = "page_size"
    max_page_size = 200

    def get_page_size(self, request: Request) -> int | None:
        if request.query_params.get(self.page_size_query_param) == "":
            return self.page_size
        return super().get_page_size(request)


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
    """Translate expected selector/domain/database failures to stable REST errors."""
    try:
        return callback(**kwargs)
    except (Http404, EntityNotFound) as exc:
        raise NotFound("The requested declaration was not found.") from exc
    except ReauthenticationRequired as exc:
        raise ReauthenticationRequiredException() from exc
    except PolicyViolation as exc:
        raise PermissionDenied(str(exc)) from exc
    except DeclarationValidationError as exc:
        if str(exc) == "SESSION_IN_FUTURE":
            raise SessionFutureException() from exc
        raise DeclarationPolicyException(str(exc)) from exc
    except RattrapageValidationError as exc:
        raise DeclarationPolicyException(str(exc)) from exc
    except RattrapageConflict as exc:
        raise DeclarationConflictException(str(exc)) from exc
    except DeclarationConflict as exc:
        raise DeclarationConflictException(str(exc)) from exc
    except IntegrityError as exc:
        raise DeclarationConflictException() from exc


class DeclarationLotCreateView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_sign"
    required_roles = (Utilisateur.Role.DELEGUE,)

    @extend_schema(
        operation_id="declarations_lot_create",
        request=DeclarationLotRequestSerializer,
        responses={
            201: DeclarationLotResponseSerializer,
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
        serializer = DeclarationLotRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        lot = _call(
            sign_declaration_lot,
            actor=cast(Utilisateur, request.user),
            classe_id=fields["classe_id"],
            date=fields["date"],
            declarations=fields["declarations"],
            cle_idempotence=fields["cle_idempotence"],
            reauth_token=fields["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        declarations = _call(
            select_lot_declarations,
            scope=_scope(request),
            lot_id=cast(UUID, lot.pk),
        )
        payload = {
            "id": lot.pk,
            "classe_id": lot.classe_id,
            "date": lot.date,
            "signe_le": lot.signe_le,
            "methode_auth": lot.methode_auth,
            "declarations": declarations,
        }
        return Response(
            DeclarationLotResponseSerializer(payload).data,
            status=status.HTTP_201_CREATED,
        )


class DeclarationRectifyView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_rectify"
    required_roles = (Utilisateur.Role.DELEGUE,)

    @extend_schema(
        operation_id="declarations_rectify",
        request=DeclarationRectifyRequestSerializer,
        responses={
            200: DeclarationResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, declaration_id: UUID) -> Response:
        serializer = DeclarationRectifyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        declaration = _call(
            rectify_declaration,
            actor=cast(Utilisateur, request.user),
            declaration_id=declaration_id,
            statut=fields["statut"],
            observation=fields.get("observation", ""),
            date_report=fields.get("date_report"),
            heure_debut_report=fields.get("heure_debut_report"),
            heure_fin_report=fields.get("heure_fin_report"),
            motif_rectification=fields["motif_rectification"],
            cle_idempotence=fields["cle_idempotence"],
            reauth_token=fields["reauth_token"],
            reauth_request=request._request,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(DeclarationResponseSerializer(declaration).data)


class DeclarationRectificationRequestView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_director"
    required_roles = (Utilisateur.Role.DIRECTEUR,)

    @extend_schema(
        operation_id="declarations_rectification_request",
        request=DeclarationCorrectionRequestSerializer,
        responses={
            202: DeclarationCorrectionAcceptedSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, declaration_id: UUID) -> Response:
        serializer = DeclarationCorrectionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _call(
            request_declaration_rectification,
            actor=cast(Utilisateur, request.user),
            declaration_id=declaration_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
            motif=serializer.validated_data.get("motif", ""),
        )
        payload = {"accepted": True, "message": "La demande de rectification a été enregistrée."}
        return Response(
            DeclarationCorrectionAcceptedSerializer(payload).data,
            status=status.HTTP_202_ACCEPTED,
        )


class SeanceDeclarationHistoryView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_read"
    required_roles = (
        Utilisateur.Role.DELEGUE,
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.ADMIN_PLATEFORME,
    )

    @extend_schema(
        operation_id="seances_declaration_history",
        parameters=[DeclarationHistoryQuerySerializer],
        responses={
            200: DeclarationHistoryResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, seance_id: UUID) -> Response:
        query = DeclarationHistoryQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        history = _call(
            get_declaration_history,
            actor=cast(Utilisateur, request.user),
            seance_id=seance_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        paginator = DeclarationPagination()
        page = paginator.paginate_queryset(history, request, view=self)
        if page is None:
            raise APIException("Declaration history pagination could not be applied.")
        page_state = paginator.page
        if page_state is None:
            raise APIException("Declaration history pagination state is unavailable.")
        payload = {
            "count": page_state.paginator.count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": page,
        }
        return Response(DeclarationHistoryResponseSerializer(payload).data)


class RattrapageCandidatesView(APIView):
    """List completed published sessions for an Admin or scoped Director."""

    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_director"
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME, Utilisateur.Role.DIRECTEUR)

    @extend_schema(
        operation_id="admin_rattrapage_candidates",
        parameters=[RattrapageQuerySerializer],
        responses={
            200: RattrapageCandidatePageResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = RattrapageQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        fields = query.validated_data
        rows = _call(
            lister_seances_a_rattraper,
            actor=cast(Utilisateur, request.user),
            classe_id=fields["classe_id"],
            du=fields["du"],
            au=fields["au"],
            inclure_saisies=fields["inclure_saisies"],
        )
        paginator = RattrapagePagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        if page is None:
            raise APIException("La pagination des séances historiques n’a pas pu être appliquée.")
        response = paginator.get_paginated_response(
            RattrapageCandidateResponseSerializer(page, many=True).data
        )
        response["Cache-Control"] = "private, no-store"
        return response


class RattrapageCreateView(APIView):
    """Create an audited historical batch distinct from Délégué signatures."""

    permission_classes = (HasScopePermission,)
    throttle_classes = SUIVI_THROTTLE_CLASSES
    throttle_scope = "suivi_director"
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME, Utilisateur.Role.DIRECTEUR)

    @extend_schema(
        operation_id="admin_rattrapage_create",
        request=RattrapageBatchRequestSerializer,
        responses={
            201: RattrapageBatchResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = RattrapageBatchRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        lot = _call(
            enregistrer_rattrapage_historique,
            actor=cast(Utilisateur, request.user),
            classe_id=fields["classe_id"],
            declarations=fields["declarations"],
            motif=fields["motif"],
            cle_idempotence=fields["cle_idempotence"],
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        rows = select_rattrapages(_scope(request)).filter(lot_id=lot.pk).order_by("id")
        payload = {
            "id": lot.pk,
            "classe_id": lot.classe_id,
            "cree_par_id": lot.cree_par_id,
            "cree_le": lot.cree_le,
            "motif": lot.motif,
            "rattrapages": rows,
        }
        response = Response(
            RattrapageBatchResponseSerializer(payload).data,
            status=status.HTTP_201_CREATED,
        )
        response["Cache-Control"] = "private, no-store"
        return response
