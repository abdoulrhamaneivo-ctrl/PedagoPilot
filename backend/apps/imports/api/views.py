"""Scoped HTTP adapters for the import workflow services."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from uuid import UUID, uuid4

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.signing import BadSignature, TimestampSigner
from django.http import FileResponse, Http404
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.models import Utilisateur
from apps.imports.api.serializers import (
    EmptyImportRequestSerializer,
    ImportConfirmationRequestSerializer,
    ImportConfirmationResponseSerializer,
    ImportDocumentResponseSerializer,
    ImportListQuerySerializer,
    ImportPageResponseSerializer,
    ImportReviewRequestSerializer,
    ImportUploadRequestSerializer,
)
from apps.imports.api.throttles import IMPORT_THROTTLE_CLASSES
from apps.imports.domain import ImportValidationError
from apps.imports.services import (
    ImportConfirmation,
    ImportConflict,
    ImportFileRejected,
    ImportPolicyViolation,
    ImportScannerUnavailable,
    abandonner_import,
    confirmer_import,
    creer_import,
    lister_imports,
    obtenir_import,
    relancer_import,
    revoir_import,
)

IMPORT_ROLES = (
    Utilisateur.Role.ADMIN_PLATEFORME,
    Utilisateur.Role.DELEGUE,
    Utilisateur.Role.DIRECTEUR,
)


class ImportPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class ImportConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The import conflicts with its current state."
    default_code = "IMPORT_CONFLICT"


class ImportFileRejectedException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The uploaded PDF was rejected."
    default_code = "IMPORT_FILE_REJECTED"

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail, code=code)
        self.default_code = code


class ImportScannerUnavailableException(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = (
        "Le contrôle antivirus ClamAV est indisponible; le PDF n’a pas été envoyé."
    )
    default_code = "IMPORT_SCANNER_UNAVAILABLE"


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) and value else str(uuid4())


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    try:
        return callback(**kwargs)
    except ImportValidationError as exc:
        raise ValidationError(str(exc)) from exc
    except ImportPolicyViolation as exc:
        raise PermissionDenied(
            "You do not have permission to perform this import operation."
        ) from exc
    except ImportFileRejected as exc:
        raise ImportFileRejectedException(exc.code, str(exc)) from exc
    except ImportScannerUnavailable as exc:
        raise ImportScannerUnavailableException() from exc
    except ImportConflict as exc:
        raise ImportConflictException(str(exc)) from exc
    except Http404 as exc:
        raise NotFound("The requested import was not found.") from exc


class ImportListCreateView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    required_roles = IMPORT_ROLES

    def get_throttles(self) -> list[Any]:
        self.throttle_scope = "imports_upload" if self.request.method == "POST" else "imports_read"
        return super().get_throttles()

    @extend_schema(
        operation_id="imports_list",
        responses={
            200: ImportPageResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = ImportListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = _call(
            lister_imports,
            actor=cast(Utilisateur, request.user),
            classe_id=query.validated_data.get("classe"),
        )
        paginator = ImportPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        if page is None or paginator.page is None:
            raise APIException("Import pagination could not be applied.")
        payload = {
            "count": paginator.page.paginator.count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": page,
        }
        return Response(ImportPageResponseSerializer(payload, context={"request": request}).data)

    @extend_schema(
        operation_id="imports_create",
        request=ImportUploadRequestSerializer,
        responses={
            202: ImportDocumentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        content_type = request.content_type.lower()
        if content_type != "multipart/form-data" and not content_type.startswith(
            "multipart/form-data;"
        ):
            raise ValidationError({"fichier": "Upload a multipart/form-data PDF."})
        serializer = ImportUploadRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = _call(
            creer_import,
            actor=cast(Utilisateur, request.user),
            fichier=serializer.validated_data["fichier"],
            classe_cible_id=serializer.validated_data.get("classe_cible_id"),
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        response = Response(
            ImportDocumentResponseSerializer(document, context={"request": request}).data,
            status=status.HTTP_202_ACCEPTED,
        )
        response["Location"] = request.build_absolute_uri(
            reverse("imports-detail", kwargs={"import_id": document.pk})
        )
        return response


class ImportDetailView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_read"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_retrieve",
        responses={
            200: ImportDocumentResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, import_id: UUID) -> Response:
        document = _call(obtenir_import, actor=cast(Utilisateur, request.user), import_id=import_id)
        return Response(
            ImportDocumentResponseSerializer(document, context={"request": request}).data
        )


class ImportDownloadView(APIView):
    """Stream the original PDF only after current user and scope checks."""

    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_download"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_download",
        parameters=[
            OpenApiParameter(
                name="token",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=True,
            )
        ],
        responses={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, import_id: UUID) -> FileResponse:
        token_values = request.query_params.getlist("token")
        if len(token_values) != 1:
            raise NotFound("The requested import file was not found.")
        signer = TimestampSigner(salt="apps.imports.private-download.v1")
        try:
            signed_actor_import = signer.unsign(
                token_values[0],
                max_age=int(getattr(settings, "IMPORT_DOWNLOAD_URL_TTL_SECONDS", 300)),
            )
        except (BadSignature, ValueError, TypeError) as exc:
            raise NotFound("The requested import file was not found.") from exc
        expected_actor_import = f"{request.user.pk}:{import_id}"
        if not constant_time_compare(signed_actor_import, expected_actor_import):
            raise NotFound("The requested import file was not found.")
        document = _call(obtenir_import, actor=cast(Utilisateur, request.user), import_id=import_id)
        storage = FileSystemStorage(
            location=getattr(
                settings,
                "PRIVATE_IMPORT_ROOT",
                settings.BASE_DIR / "private-imports",
            ),
            base_url=None,
        )
        try:
            source = storage.open(document.fichier_chemin, "rb")
        except (FileNotFoundError, OSError) as exc:
            raise NotFound("The requested import file was not found.") from exc
        response = FileResponse(
            source,
            as_attachment=True,
            filename=f"import-{document.pk}.pdf",
            content_type="application/pdf",
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Frame-Options"] = "DENY"
        response["Content-Security-Policy"] = "sandbox"
        response["Referrer-Policy"] = "no-referrer"
        return response


class ImportReviewView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_write"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_review",
        request=ImportReviewRequestSerializer,
        responses={
            200: ImportDocumentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def patch(self, request: Request, import_id: UUID) -> Response:
        serializer = ImportReviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = _call(
            revoir_import,
            actor=cast(Utilisateur, request.user),
            import_id=import_id,
            decisions_humaines=serializer.validated_data["decisions_humaines"],
            classe_cible_id=serializer.validated_data.get("classe_cible_id"),
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(
            ImportDocumentResponseSerializer(document, context={"request": request}).data
        )


class ImportConfirmView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_write"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_confirm",
        request=ImportConfirmationRequestSerializer,
        responses={
            200: ImportConfirmationResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, import_id: UUID) -> Response:
        body = ImportConfirmationRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        result = cast(
            ImportConfirmation,
            _call(
                confirmer_import,
                actor=cast(Utilisateur, request.user),
                import_id=import_id,
                request_id=_request_id(request),
                ip=_request_ip(request),
                motif_revision=body.validated_data.get("motif_revision", ""),
            ),
        )
        payload = {
            "document": result.document,
            "programmation_version_id": result.programmation_version.pk,
            "programmation_id": result.programmation_version.programmation_id,
            "programmation_version_numero": result.programmation_version.numero_version,
            "programmation_version_statut": result.programmation_version.statut,
        }
        return Response(
            ImportConfirmationResponseSerializer(
                payload,
                context={"request": request},
            ).data
        )


class ImportDiscardView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_write"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_discard",
        request=EmptyImportRequestSerializer,
        responses={
            200: ImportDocumentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, import_id: UUID) -> Response:
        body = EmptyImportRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        document = _call(
            abandonner_import,
            actor=cast(Utilisateur, request.user),
            import_id=import_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(
            ImportDocumentResponseSerializer(document, context={"request": request}).data
        )


class ImportRetryView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = IMPORT_THROTTLE_CLASSES
    throttle_scope = "imports_write"
    required_roles = IMPORT_ROLES

    @extend_schema(
        operation_id="imports_retry",
        request=EmptyImportRequestSerializer,
        responses={
            202: ImportDocumentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, import_id: UUID) -> Response:
        body = EmptyImportRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        document = _call(
            relancer_import,
            actor=cast(Utilisateur, request.user),
            import_id=import_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(
            ImportDocumentResponseSerializer(document, context={"request": request}).data,
            status=status.HTTP_202_ACCEPTED,
        )
