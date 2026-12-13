"""Role-scoped endpoints for EP-2 academic reference data."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar, cast
from uuid import UUID

from django.db import IntegrityError
from django.db.models import QuerySet
from django.http import Http404
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics, serializers, status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope
from apps.audit.services import write_audit_entry
from apps.referentiel.api.serializers import (
    AnneeAcademiqueRequestSerializer,
    AnneeAcademiqueResponseSerializer,
    CalendrierSemestreRequestSerializer,
    CalendrierSemestreResponseSerializer,
    ClasseActivationRequestSerializer,
    ClasseRequestSerializer,
    ClasseResponseSerializer,
    EnseignantCandidateAcceptedSerializer,
    EnseignantCandidateRequestSerializer,
    EnseignantRequestSerializer,
    EnseignantResponseSerializer,
    FiliereRequestSerializer,
    FiliereResponseSerializer,
    InstitutionRequestSerializer,
    InstitutionResponseSerializer,
    ModuleAliasRequestSerializer,
    ModuleAliasResponseSerializer,
    ModuleRequestSerializer,
    ModuleResponseSerializer,
    PaginatedAnneesSerializer,
    PaginatedCalendriersSerializer,
    PaginatedClassesSerializer,
    PaginatedEnseignantsSerializer,
    PaginatedFilieresSerializer,
    PaginatedInstitutionsSerializer,
    PaginatedModuleAliasesSerializer,
    PaginatedModulesSerializer,
    StrictRequestSerializer,
)
from apps.referentiel.api.throttles import REFERENCE_THROTTLE_CLASSES
from apps.referentiel.domain import ReferentielConflict, ReferentielValidationError
from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
    ModuleEnseignant,
)
from apps.referentiel.selectors import (
    select_annees,
    select_calendriers_semestre,
    select_classes,
    select_enseignants,
    select_filieres,
    select_institutions,
    select_module_aliases,
    select_modules,
)
from apps.referentiel.services import (
    close_calendrier_semestre,
    create_annee,
    create_calendrier_semestre,
    create_classe,
    create_enseignant,
    create_filiere,
    create_institution,
    create_module,
    create_module_alias,
    create_teacher_candidate,
    set_class_active,
    update_annee,
    update_calendrier_semestre,
    update_classe,
    update_enseignant,
    update_filiere,
    update_institution,
    update_module,
)


class ReferentielPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The requested operation violates a reference-data rule."
    default_code = "REFERENTIEL_POLICY_VIOLATION"


class ReferentielConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The requested reference conflicts with an existing record."
    default_code = "REFERENTIEL_CONFLICT"


class ReferentielPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


ARCHIVABLE_MODELS: dict[str, Any] = {
    "institutions": Institution,
    "filieres": Filiere,
    "annees-academiques": AnneeAcademique,
    "classes": Classe,
    "calendriers": CalendrierSemestre,
    "enseignants": Enseignant,
    "modules": Module,
    "module-aliases": ModuleAlias,
    "affectations-enseignants": ModuleEnseignant,
}


class ReferentielArchiveRequestSerializer(serializers.Serializer[Any]):
    """Explicit boolean request body for the archive toggle."""

    est_archive = serializers.BooleanField()


class ReferentielArchiveResponseSerializer(serializers.Serializer[Any]):
    """Result of an archive or restore operation."""

    id = serializers.UUIDField()
    est_archive = serializers.BooleanField()


class ReferentielArchiveView(APIView):
    """Admin-only reversible archive flag change; it never removes a row."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_write"

    @extend_schema(
        operation_id="admin_referentiel_archive",
        request=ReferentielArchiveRequestSerializer,
        responses={200: ReferentielArchiveResponseSerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, entity: str, entity_id: UUID) -> Response:
        if set(request.data) != {"est_archive"} or not isinstance(
            request.data.get("est_archive"), bool
        ):
            raise ValidationError({"est_archive": "A boolean est_archive value is required."})
        model = ARCHIVABLE_MODELS.get(entity)
        if model is None:
            raise NotFound("The requested reference was not found.")
        manager = getattr(model, "unscoped", None) or model._default_manager
        instance = manager.filter(pk=entity_id).first()
        if instance is None:
            raise NotFound("The requested reference was not found.")
        before = instance.est_archive
        after = request.data["est_archive"]
        if before != after:
            instance.est_archive = after
            instance.save(update_fields=("est_archive", "updated_at"))
            write_audit_entry(
                action="REFERENCE_ARCHIVED" if after else "REFERENCE_RESTORED",
                entity=entity,
                entity_id=instance.pk,
                actor_id=request.user.pk,
                request_id=_request_id(request),
                ip=_request_ip(request),
                before={"est_archive": before},
                after={"est_archive": after},
            )
        return Response({"id": instance.pk, "est_archive": instance.est_archive})


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) and value else ""


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _request_scope(request: Request) -> Scope:
    scope = getattr(request, "scope", None)
    if not isinstance(scope, Scope):
        raise PermissionDenied("The server-derived access scope is unavailable.")
    return scope


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    """Translate expected reference-domain failures to stable HTTP responses."""
    try:
        return callback(**kwargs)
    except Http404 as exc:
        raise NotFound("The requested reference was not found.") from exc
    except EntityNotFound as exc:
        raise NotFound("The requested reference was not found.") from exc
    except PolicyViolation as exc:
        raise ReferentielPolicyException(str(exc)) from exc
    except ReferentielConflict as exc:
        raise ReferentielConflictException(str(exc)) from exc
    except ReferentielValidationError as exc:
        raise ReferentielPolicyException(str(exc)) from exc
    except IntegrityError as exc:
        # Database constraints remain the final guard under concurrent writes.
        raise ReferentielConflictException() from exc
    except ValueError as exc:
        raise ReferentielPolicyException(str(exc)) from exc


def _parse_filter(field_name: str, raw_value: str) -> Any:
    if field_name.endswith("_id"):
        try:
            return UUID(raw_value)
        except ValueError as exc:
            raise ValidationError({field_name: "Enter a valid UUID."}) from exc
    if field_name in {"semestre"}:
        try:
            return int(raw_value)
        except ValueError as exc:
            raise ValidationError({field_name: "Enter a whole number."}) from exc
    if field_name in {"est_active", "est_courante"}:
        normalized = raw_value.casefold()
        if normalized not in {"true", "false"}:
            raise ValidationError({field_name: "Enter either 'true' or 'false'."})
        return normalized == "true"
    return raw_value


def _filter_queryset(
    queryset: QuerySet[Any],
    request: Request,
    allowed_filters: tuple[str, ...],
) -> QuerySet[Any]:
    unknown = set(request.query_params) - set(allowed_filters) - {"page", "page_size"}
    if unknown:
        raise ValidationError({"query": f"Unsupported filter(s): {', '.join(sorted(unknown))}."})
    filters = {
        field: _parse_filter(field, request.query_params[field])
        for field in allowed_filters
        if field in request.query_params
    }
    return queryset.filter(**filters)


def _map_payload(payload: dict[str, Any], field_map: dict[str, str]) -> dict[str, Any]:
    return {field_map.get(key, key): value for key, value in payload.items()}


ModelT = Any


class PlatformAdminListCreateView(generics.GenericAPIView[ModelT]):
    """Paginated read plus audited create for platform-admin reference APIs."""

    permission_classes = (HasScopePermission,)
    required_roles: tuple[Utilisateur.Role, ...] = (Utilisateur.Role.ADMIN_PLATEFORME,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_read"
    pagination_class = ReferentielPagination
    request_serializer_class: type[serializers.Serializer[Any]]
    response_serializer_class: type[serializers.BaseSerializer[Any]]
    page_serializer_class: type[serializers.Serializer[Any]]
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]]
    create_service: ClassVar[Callable[..., Any]]
    filter_fields: tuple[str, ...] = ()
    service_field_map: ClassVar[dict[str, str]] = {}

    def get_throttles(self) -> list[Any]:
        self.throttle_scope = (
            "referentiel_write" if self.request.method in {"POST", "PATCH"} else "referentiel_read"
        )
        return super().get_throttles()

    def get_serializer_class(self) -> type[serializers.BaseSerializer[Any]]:
        return self.response_serializer_class

    def get(self, request: Request) -> Response:
        queryset = type(self).selector(_request_scope(request))
        queryset = _filter_queryset(queryset, request, self.filter_fields)
        page = self.paginate_queryset(queryset)
        if page is None:
            data = self.response_serializer_class(queryset, many=True).data
            return Response(data)
        return self.get_paginated_response(self.response_serializer_class(page, many=True).data)

    def post(self, request: Request) -> Response:
        serializer = self.request_serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = _call(
            self.create_service,
            actor=request.user,
            request_id=_request_id(request),
            ip=_request_ip(request),
            **_map_payload(serializer.validated_data, self.service_field_map),
        )
        return Response(
            self.response_serializer_class(instance).data,
            status=status.HTTP_201_CREATED,
        )


class PlatformAdminDetailView(generics.GenericAPIView[ModelT]):
    """Scope-filtered detail read and audited partial update."""

    permission_classes = (HasScopePermission,)
    required_roles: tuple[Utilisateur.Role, ...] = (Utilisateur.Role.ADMIN_PLATEFORME,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_read"
    request_serializer_class: type[serializers.Serializer[Any]]
    response_serializer_class: type[serializers.BaseSerializer[Any]]
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]]
    updater: ClassVar[Callable[..., Any]]
    id_kwarg: str
    service_field_map: ClassVar[dict[str, str]] = {}

    def get_throttles(self) -> list[Any]:
        self.throttle_scope = (
            "referentiel_write" if self.request.method in {"POST", "PATCH"} else "referentiel_read"
        )
        return super().get_throttles()

    def get_serializer_class(self) -> type[serializers.BaseSerializer[Any]]:
        return self.response_serializer_class

    def _get_object(self, request: Request, **kwargs: Any) -> Any:
        entity_id = kwargs[self.id_kwarg]
        instance = type(self).selector(_request_scope(request)).filter(pk=entity_id).first()
        if instance is None:
            raise NotFound("The requested reference was not found.")
        return instance

    def get(self, request: Request, **kwargs: Any) -> Response:
        instance = self._get_object(request, **kwargs)
        return Response(self.response_serializer_class(instance).data)

    def patch(self, request: Request, **kwargs: Any) -> Response:
        serializer = self.request_serializer_class(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = _call(
            self.updater,
            actor=request.user,
            **{self.id_kwarg: kwargs[self.id_kwarg]},
            request_id=_request_id(request),
            ip=_request_ip(request),
            **_map_payload(serializer.validated_data, self.service_field_map),
        )
        return Response(self.response_serializer_class(instance).data)


class InstitutionListCreateView(PlatformAdminListCreateView):
    request_serializer_class = InstitutionRequestSerializer
    response_serializer_class = InstitutionResponseSerializer
    page_serializer_class = PaginatedInstitutionsSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_institutions
    create_service = staticmethod(create_institution)

    @extend_schema(
        operation_id="admin_institutions_list",
        responses={
            200: PaginatedInstitutionsSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        return super().get(request)

    @extend_schema(
        operation_id="admin_institutions_create",
        request=InstitutionRequestSerializer,
        responses={
            201: InstitutionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        return super().post(request)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_institution_retrieve",
        responses={200: InstitutionResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_institution_update",
        request=InstitutionRequestSerializer,
        responses={
            200: InstitutionResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class InstitutionDetailView(PlatformAdminDetailView):
    request_serializer_class = InstitutionRequestSerializer
    response_serializer_class = InstitutionResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_institutions
    updater = staticmethod(update_institution)
    id_kwarg = "institution_id"


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_filieres_list", responses={200: PaginatedFilieresSerializer}
    ),
    post=extend_schema(
        operation_id="admin_filieres_create",
        request=FiliereRequestSerializer,
        responses={
            201: FiliereResponseSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class FiliereListCreateView(PlatformAdminListCreateView):
    request_serializer_class = FiliereRequestSerializer
    response_serializer_class = FiliereResponseSerializer
    page_serializer_class = PaginatedFilieresSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_filieres
    create_service = staticmethod(create_filiere)
    filter_fields = ("institution_id",)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_filiere_retrieve",
        responses={200: FiliereResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_filiere_update",
        request=FiliereRequestSerializer,
        responses={
            200: FiliereResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class FiliereDetailView(PlatformAdminDetailView):
    request_serializer_class = FiliereRequestSerializer
    response_serializer_class = FiliereResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_filieres
    updater = staticmethod(update_filiere)
    id_kwarg = "filiere_id"


@extend_schema_view(
    get=extend_schema(operation_id="admin_annees_list", responses={200: PaginatedAnneesSerializer}),
    post=extend_schema(
        operation_id="admin_annees_create",
        request=AnneeAcademiqueRequestSerializer,
        responses={
            201: AnneeAcademiqueResponseSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class AnneeAcademiqueListCreateView(PlatformAdminListCreateView):
    request_serializer_class = AnneeAcademiqueRequestSerializer
    response_serializer_class = AnneeAcademiqueResponseSerializer
    page_serializer_class = PaginatedAnneesSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_annees
    create_service = staticmethod(create_annee)
    filter_fields = ("est_courante",)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_annee_retrieve",
        responses={200: AnneeAcademiqueResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_annee_update",
        request=AnneeAcademiqueRequestSerializer,
        responses={
            200: AnneeAcademiqueResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class AnneeAcademiqueDetailView(PlatformAdminDetailView):
    request_serializer_class = AnneeAcademiqueRequestSerializer
    response_serializer_class = AnneeAcademiqueResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_annees
    updater = staticmethod(update_annee)
    id_kwarg = "annee_id"


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_classes_list", responses={200: PaginatedClassesSerializer}
    ),
    post=extend_schema(
        operation_id="admin_classes_create",
        request=ClasseRequestSerializer,
        responses={
            201: ClasseResponseSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class ClasseListCreateView(PlatformAdminListCreateView):
    request_serializer_class = ClasseRequestSerializer
    response_serializer_class = ClasseResponseSerializer
    page_serializer_class = PaginatedClassesSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_classes
    create_service = staticmethod(create_classe)
    filter_fields = ("filiere_id", "annee_academique_id", "niveau", "est_active")


@extend_schema_view(
    get=extend_schema(
        operation_id="referentiel_classes_visibles",
        responses={
            200: PaginatedClassesSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        },
    ),
)
class VisibleClassListView(generics.GenericAPIView[Classe]):
    """List class labels inside a Director or Delegate's active assignment scope."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_read"
    pagination_class = ReferentielPagination
    serializer_class = ClasseResponseSerializer

    def get(self, request: Request) -> Response:
        classes = select_classes(_request_scope(request)).order_by(
            "niveau", "nom", "promotion", "id"
        )
        page = self.paginate_queryset(classes)
        if page is None:
            return Response(ClasseResponseSerializer(classes, many=True).data)
        return self.get_paginated_response(ClasseResponseSerializer(page, many=True).data)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_classe_retrieve",
        responses={200: ClasseResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_classe_update",
        request=ClasseRequestSerializer,
        responses={
            200: ClasseResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class ClasseDetailView(PlatformAdminDetailView):
    request_serializer_class = ClasseRequestSerializer
    response_serializer_class = ClasseResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_classes
    updater = staticmethod(update_classe)
    id_kwarg = "classe_id"


class ClasseActivationView(APIView):
    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_write"

    @extend_schema(
        operation_id="admin_classe_activate_or_deactivate",
        request=ClasseActivationRequestSerializer,
        responses={
            200: ClasseResponseSerializer,
            400: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, classe_id: UUID) -> Response:
        serializer = ClasseActivationRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        classe = _call(
            set_class_active,
            actor=request.user,
            class_id=classe_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
            **serializer.validated_data,
        )
        return Response(ClasseResponseSerializer(classe).data)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_calendriers_semestre_list",
        responses={200: PaginatedCalendriersSerializer},
    ),
    post=extend_schema(
        operation_id="admin_calendrier_semestre_create",
        request=CalendrierSemestreRequestSerializer,
        responses={
            201: CalendrierSemestreResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class CalendrierSemestreListCreateView(PlatformAdminListCreateView):
    request_serializer_class = CalendrierSemestreRequestSerializer
    response_serializer_class = CalendrierSemestreResponseSerializer
    page_serializer_class = PaginatedCalendriersSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_calendriers_semestre
    create_service = staticmethod(create_calendrier_semestre)
    filter_fields = ("classe_id", "semestre")
    service_field_map = {"classe_id": "class_id"}


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_calendrier_semestre_retrieve",
        responses={200: CalendrierSemestreResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_calendrier_semestre_update",
        request=CalendrierSemestreRequestSerializer,
        responses={
            200: CalendrierSemestreResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class CalendrierSemestreDetailView(PlatformAdminDetailView):
    request_serializer_class = CalendrierSemestreRequestSerializer
    response_serializer_class = CalendrierSemestreResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_calendriers_semestre
    updater = staticmethod(update_calendrier_semestre)
    id_kwarg = "calendrier_id"
    service_field_map = {"classe_id": "class_id"}


class CalendrierSemestreCloseView(APIView):
    """Close a semester explicitly; the server records the local business date."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_write"

    @extend_schema(
        operation_id="admin_calendrier_semestre_close",
        request=StrictRequestSerializer,
        responses={
            200: CalendrierSemestreResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, calendrier_id: UUID) -> Response:
        serializer = StrictRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        calendar = _call(
            close_calendrier_semestre,
            actor=cast(Utilisateur, request.user),
            calendrier_id=calendrier_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(CalendrierSemestreResponseSerializer(calendar).data)


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_enseignants_list",
        responses={200: PaginatedEnseignantsSerializer},
    ),
    post=extend_schema(
        operation_id="admin_enseignants_create",
        request=EnseignantRequestSerializer,
        responses={
            201: EnseignantResponseSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class EnseignantListCreateView(PlatformAdminListCreateView):
    request_serializer_class = EnseignantRequestSerializer
    response_serializer_class = EnseignantResponseSerializer
    page_serializer_class = PaginatedEnseignantsSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = lambda _scope: select_enseignants()
    create_service = staticmethod(create_enseignant)
    filter_fields = ("statut",)

    def get_permissions(self) -> list[Any]:
        self.required_roles = (
            (Utilisateur.Role.ADMIN_PLATEFORME,)
            if self.request.method == "POST"
            else (Utilisateur.Role.ADMIN_PLATEFORME, Utilisateur.Role.DIRECTEUR)
        )
        return list(super().get_permissions())


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_enseignant_retrieve",
        responses={200: EnseignantResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_enseignant_update",
        request=EnseignantRequestSerializer,
        responses={
            200: EnseignantResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class EnseignantDetailView(PlatformAdminDetailView):
    request_serializer_class = EnseignantRequestSerializer
    response_serializer_class = EnseignantResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = lambda _scope: select_enseignants()
    updater = staticmethod(update_enseignant)
    id_kwarg = "enseignant_id"

    def get_permissions(self) -> list[Any]:
        self.required_roles = (
            (Utilisateur.Role.ADMIN_PLATEFORME,)
            if self.request.method == "PATCH"
            else (Utilisateur.Role.ADMIN_PLATEFORME, Utilisateur.Role.DIRECTEUR)
        )
        return list(super().get_permissions())


class EnseignantCandidateView(APIView):
    """Allow a scoped director to register only an unconfirmed teacher candidate."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.DIRECTEUR,)
    throttle_classes = REFERENCE_THROTTLE_CLASSES
    throttle_scope = "referentiel_teacher_candidate"

    @extend_schema(
        operation_id="referentiel_enseignant_candidate_create",
        request=EnseignantCandidateRequestSerializer,
        responses={
            202: EnseignantCandidateAcceptedSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        scope = _request_scope(request)
        if not scope.has_access:
            raise PermissionDenied("A scoped director assignment is required.")
        serializer = EnseignantCandidateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _call(
            create_teacher_candidate,
            actor=request.user,
            request_id=_request_id(request),
            ip=_request_ip(request),
            **serializer.validated_data,
        )
        return Response(
            {
                "accepted": True,
                "message": "Votre proposition a été reçue pour vérification.",
            },
            status=status.HTTP_202_ACCEPTED,
        )


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_modules_list", responses={200: PaginatedModulesSerializer}
    ),
    post=extend_schema(
        operation_id="admin_modules_create",
        request=ModuleRequestSerializer,
        responses={
            201: ModuleResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class ModuleListCreateView(PlatformAdminListCreateView):
    request_serializer_class = ModuleRequestSerializer
    response_serializer_class = ModuleResponseSerializer
    page_serializer_class = PaginatedModulesSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_modules
    create_service = staticmethod(create_module)
    filter_fields = ("classe_id", "semestre", "statut")
    service_field_map = {"classe_id": "class_id"}


@extend_schema_view(
    get=extend_schema(
        operation_id="director_modules_list", responses={200: PaginatedModulesSerializer}
    ),
    post=extend_schema(
        operation_id="director_modules_create",
        request=ModuleRequestSerializer,
        responses={
            201: ModuleResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class DirectorModuleListCreateView(PlatformAdminListCreateView):
    """Read and create modules only within the authenticated Director's class scope."""

    required_roles = (Utilisateur.Role.DIRECTEUR,)
    request_serializer_class = ModuleRequestSerializer
    response_serializer_class = ModuleResponseSerializer
    page_serializer_class = PaginatedModulesSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_modules
    create_service = staticmethod(create_module)
    filter_fields = ("classe_id", "semestre", "statut")
    service_field_map = {"classe_id": "class_id"}


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_module_retrieve",
        responses={200: ModuleResponseSerializer, 404: ErrorEnvelopeSerializer},
    ),
    patch=extend_schema(
        operation_id="admin_module_update",
        request=ModuleRequestSerializer,
        responses={
            200: ModuleResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class ModuleDetailView(PlatformAdminDetailView):
    request_serializer_class = ModuleRequestSerializer
    response_serializer_class = ModuleResponseSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_modules
    updater = staticmethod(update_module)
    id_kwarg = "module_id"
    service_field_map = {"classe_id": "class_id"}


@extend_schema_view(
    get=extend_schema(
        operation_id="admin_module_aliases_list",
        responses={200: PaginatedModuleAliasesSerializer},
    ),
    post=extend_schema(
        operation_id="admin_module_aliases_create",
        request=ModuleAliasRequestSerializer,
        responses={
            201: ModuleAliasResponseSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    ),
)
class ModuleAliasListCreateView(PlatformAdminListCreateView):
    request_serializer_class = ModuleAliasRequestSerializer
    response_serializer_class = ModuleAliasResponseSerializer
    page_serializer_class = PaginatedModuleAliasesSerializer
    selector: ClassVar[Callable[[Scope], QuerySet[Any]]] = select_module_aliases
    create_service = staticmethod(create_module_alias)
    filter_fields = ("module_id",)


class ModuleAliasDetailView(generics.GenericAPIView[ModuleAlias]):
    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    serializer_class = ModuleAliasResponseSerializer

    @extend_schema(
        operation_id="admin_module_alias_retrieve",
        responses={200: ModuleAliasResponseSerializer, 404: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request, alias_id: UUID) -> Response:
        alias = select_module_aliases(_request_scope(request)).filter(pk=alias_id).first()
        if alias is None:
            raise NotFound("The requested module alias was not found.")
        return Response(ModuleAliasResponseSerializer(alias).data)
