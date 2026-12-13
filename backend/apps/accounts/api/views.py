"""Versioned session-authentication and account administration endpoints."""

from __future__ import annotations

import binascii
from collections.abc import Callable
from typing import Any
from uuid import UUID

from django.conf import settings
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse
from django.middleware.csrf import CsrfViewMiddleware, get_token
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import generics, serializers, status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotAuthenticated,
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import (
    AdminPasswordResetResponseSerializer,
    AssignmentResponseSerializer,
    ChangePasswordRequestSerializer,
    CreateAssignmentRequestSerializer,
    CreateUserRequestSerializer,
    CreateUserResponseSerializer,
    DeactivateUserRequestSerializer,
    EndAssignmentRequestSerializer,
    ErrorEnvelopeSerializer,
    LoginRequestSerializer,
    MeResponseSerializer,
    PaginatedAssignmentsResponseSerializer,
    PaginatedUsersResponseSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PasswordResetResponseSerializer,
    ReauthRequestSerializer,
    ReauthResponseSerializer,
    ScopeResponseSerializer,
    SessionResponseSerializer,
    UserProfileSerializer,
    UserSummarySerializer,
)
from apps.accounts.api.throttling import (
    LoginRateThrottle,
    PasswordChangeRateThrottle,
    PasswordResetRateThrottle,
    ReauthenticationRateThrottle,
)
from apps.accounts.domain.errors import (
    AccountConflict,
    AlreadyActive,
    AlreadyInactive,
    AssignmentConflict,
    EntityNotFound,
    PolicyViolation,
)
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import Scope
from apps.accounts.selectors import (
    get_user_for_platform_admin,
    select_affectations,
    select_users_for_platform_admin,
)
from apps.accounts.services.assignments import (
    create_assignment,
    end_assignment,
    reopen_assignment,
)
from apps.accounts.services.authentication import (
    AuthenticationServiceUnavailable,
    authenticate_credentials,
    reauthenticate,
)
from apps.accounts.services.password_reset import (
    password_email_is_configured,
    send_password_setup_email,
)
from apps.accounts.services.users import (
    create_user,
    deactivate_user,
    reactivate_user,
    reset_user_password,
)
from apps.audit.services import write_audit_entry


class DomainPolicyException(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "The requested operation violates a business rule."
    default_code = "POLICY_VIOLATION"


class AccountConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "An account with this email already exists."
    default_code = "ACCOUNT_CONFLICT"


class AssignmentConflictException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The requested assignment conflicts with the current state."
    default_code = "ASSIGNMENT_CONFLICT"


class AlreadyInactiveException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The account or assignment is already inactive."
    default_code = "ALREADY_INACTIVE"


class AlreadyActiveException(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The account is already active."
    default_code = "ALREADY_ACTIVE"


class AuthServiceUnavailableException(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The authentication service is temporarily unavailable."
    default_code = "AUTH_SERVICE_UNAVAILABLE"


class CsrfTokenResponseSerializer(serializers.Serializer[Any]):
    """Token that browser clients send in the ``X-CSRFToken`` request header."""

    csrf_token = serializers.CharField()


class PasswordUpdateResponseSerializer(serializers.Serializer[Any]):
    detail = serializers.CharField()


class AccountsPagination(PageNumberPagination):
    """Small, bounded page sizes for account and assignment lists."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) and value else ""


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _request_scope(request: Request) -> Scope:
    """Read only the scope installed by ``HasScopePermission``."""
    scope = getattr(request, "scope", None)
    if not isinstance(scope, Scope):
        raise PermissionDenied("The server-derived access scope is unavailable.")
    return scope


def _enforce_login_csrf(request: Request) -> None:
    """Apply Django's CSRF check to the anonymous login view explicitly."""
    raw_request: HttpRequest = request._request

    def csrf_probe(_request: HttpRequest) -> HttpResponse:
        return HttpResponse(status=status.HTTP_200_OK)

    rejection = CsrfViewMiddleware(csrf_probe).process_view(
        raw_request,
        csrf_probe,
        (),
        {},
    )
    if rejection is not None:
        raise DjangoPermissionDenied("CSRF verification failed.")


def _domain_call(callback: Callable[..., Any], **kwargs: Any) -> Any:
    """Translate expected domain failures to stable HTTP responses."""
    try:
        return callback(**kwargs)
    except EntityNotFound as exc:
        raise NotFound(str(exc), code="not_found") from exc
    except PolicyViolation as exc:
        raise DomainPolicyException(str(exc), code=PolicyViolation.code) from exc
    except AccountConflict as exc:
        raise AccountConflictException() from exc
    except AssignmentConflict as exc:
        raise AssignmentConflictException() from exc
    except AlreadyInactive as exc:
        raise AlreadyInactiveException() from exc
    except AlreadyActive as exc:
        raise AlreadyActiveException() from exc
    except ValueError as exc:
        raise DomainPolicyException(str(exc)) from exc
    except IntegrityError as exc:
        # Unique constraints remain the final concurrency guard for writes.
        raise AssignmentConflictException() from exc


class CsrfTokenView(APIView):
    """Issue a CSRF token before a browser client attempts session login."""

    permission_classes = (AllowAny,)

    @extend_schema(responses={200: CsrfTokenResponseSerializer})
    def get(self, request: Request) -> Response:
        return Response({"csrf_token": get_token(request._request)})


class LoginView(APIView):
    """Authenticate a password and establish a Django session."""

    permission_classes = (AllowAny,)
    throttle_classes = (LoginRateThrottle,)

    @extend_schema(
        request=LoginRequestSerializer,
        description=(
            "Browser clients first GET `/api/v1/auth/csrf/`, then send the returned token in "
            "`X-CSRFToken` with this POST. Credentials are answered generically on failure."
        ),
        responses={
            200: SessionResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        _enforce_login_csrf(request)
        serializer = LoginRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = authenticate_credentials(
                request._request,
                email=serializer.validated_data["email"],
                password=serializer.validated_data["password"],
            )
        except AuthenticationServiceUnavailable as exc:
            raise AuthServiceUnavailableException() from exc
        if user is None:
            # Identical response for unknown, inactive, locked, and wrong-password accounts.
            raise AuthenticationFailed("Adresse e-mail ou mot de passe invalide.")

        backend = settings.AUTHENTICATION_BACKENDS[0]
        login(request._request, user, backend=backend)
        write_audit_entry(
            action="AUTH_LOGIN_SUCCEEDED",
            entity="utilisateur",
            entity_id=user.pk,
            actor_id=user.pk,
            request_id=_request_id(request),
            ip=_request_ip(request),
            after={"result": "SUCCEEDED"},
        )
        return Response(
            {
                "detail": "Connexion réussie.",
                "must_change_password": user.must_change_password,
            },
            status=status.HTTP_200_OK,
        )


class PasswordResetRequestView(APIView):
    """Send a reset link without revealing whether an account exists."""

    permission_classes = (AllowAny,)
    throttle_classes = (PasswordResetRateThrottle,)

    @extend_schema(
        request=PasswordResetRequestSerializer,
        responses={
            202: PasswordResetResponseSerializer,
            400: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = Utilisateur.objects.filter(
            email__iexact=serializer.validated_data["email"],
            est_actif=True,
        ).first()
        if user is not None and password_email_is_configured():
            send_password_setup_email(user)
        return Response(
            {
                "detail": (
                    "Si l’adresse correspond à un compte actif, un lien de réinitialisation "
                    "sera envoyé."
                ),
                "email_configured": password_email_is_configured(),
            },
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(APIView):
    """Apply a one-time reset token and invalidate all old password sessions."""

    permission_classes = (AllowAny,)
    throttle_classes = (PasswordResetRateThrottle,)

    @extend_schema(
        request=PasswordResetConfirmSerializer,
        responses={
            200: PasswordUpdateResponseSerializer,
            400: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        try:
            user_id = force_str(urlsafe_base64_decode(fields["uid"]))
            user = Utilisateur.objects.filter(pk=user_id, est_actif=True).first()
        except (binascii.Error, TypeError, ValueError):
            user = None
        if user is None or not default_token_generator.check_token(user, fields["token"]):
            raise ValidationError(
                {"token": "Le lien est invalide ou a expiré. Demandez-en un nouveau."}
            )

        try:
            validate_password(fields["new_password"], user=user)
        except DjangoValidationError as exc:
            raise ValidationError({"new_password": list(exc.messages)}) from exc

        with transaction.atomic():
            locked_user = Utilisateur.objects.select_for_update().filter(pk=user.pk).first()
            if (
                locked_user is None
                or not locked_user.is_active
                or not default_token_generator.check_token(locked_user, fields["token"])
            ):
                raise ValidationError(
                    {"token": "Le lien est invalide ou a expiré. Demandez-en un nouveau."}
                )
            locked_user.set_password(fields["new_password"])
            locked_user.must_change_password = False
            locked_user.save(update_fields=("password", "must_change_password", "updated_at"))
            write_audit_entry(
                action="AUTH_PASSWORD_RESET_SUCCEEDED",
                entity="utilisateur",
                entity_id=locked_user.pk,
                actor_id=locked_user.pk,
                request_id=_request_id(request),
                ip=_request_ip(request),
                after={"result": "SUCCEEDED"},
            )
        return Response({"detail": "Mot de passe mis à jour. Vous pouvez vous connecter."})


class LogoutView(APIView):
    """Invalidate the current authenticated session."""

    permission_classes = (HasScopePermission,)
    required_roles = tuple(Utilisateur.Role.values)
    allow_empty_scope = True
    allow_password_change_pending = True

    @extend_schema(
        request=None,
        responses={
            200: SessionResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        actor = request.user
        if not isinstance(actor, Utilisateur):
            raise AuthenticationFailed("Authentication is required.")
        with transaction.atomic():
            logout(request._request)
            write_audit_entry(
                action="AUTH_LOGOUT_SUCCEEDED",
                entity="utilisateur",
                entity_id=actor.pk,
                actor_id=actor.pk,
                request_id=_request_id(request),
                ip=_request_ip(request),
                after={"result": "SUCCEEDED"},
            )
        return Response({"detail": "Déconnexion réussie."}, status=status.HTTP_200_OK)


class ReauthenticationView(APIView):
    """Issue a user-and-session-bound reauthentication token (maximum 300 s)."""

    permission_classes = (HasScopePermission,)
    required_roles = tuple(Utilisateur.Role.values)
    throttle_classes = (ReauthenticationRateThrottle,)

    @extend_schema(
        request=ReauthRequestSerializer,
        responses={
            200: ReauthResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = ReauthRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = reauthenticate(request._request, serializer.validated_data["password"])
        if token is None:
            raise AuthenticationFailed("La ré-authentification a échoué.")
        expires_in = min(300, int(settings.AUTH_REAUTH_MAX_AGE_SECONDS))
        return Response({"token": token, "expires_in": expires_in})


class PasswordChangeView(APIView):
    """Require the current password when replacing a password in a live session."""

    permission_classes = (HasScopePermission,)
    required_roles = tuple(Utilisateur.Role.values)
    allow_empty_scope = True
    allow_password_change_pending = True
    throttle_classes = (PasswordChangeRateThrottle,)

    @extend_schema(
        request=ChangePasswordRequestSerializer,
        responses={
            200: PasswordUpdateResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = ChangePasswordRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = request.user
        if not isinstance(actor, Utilisateur):
            raise NotAuthenticated("Authentication is required.")
        with transaction.atomic():
            user = Utilisateur.objects.select_for_update().get(pk=actor.pk)
            if not user.check_password(serializer.validated_data["current_password"]):
                raise AuthenticationFailed("Le mot de passe actuel est incorrect.")
            try:
                validate_password(serializer.validated_data["new_password"], user=user)
            except DjangoValidationError as exc:
                raise ValidationError({"new_password": list(exc.messages)}) from exc
            user.set_password(serializer.validated_data["new_password"])
            user.must_change_password = False
            user.save(update_fields=("password", "must_change_password", "updated_at"))
            update_session_auth_hash(request._request, user)
            write_audit_entry(
                action="AUTH_PASSWORD_CHANGED",
                entity="utilisateur",
                entity_id=user.pk,
                actor_id=user.pk,
                request_id=_request_id(request),
                ip=_request_ip(request),
                after={"result": "SUCCEEDED"},
            )
        return Response({"detail": "Mot de passe mis à jour."})


class MeView(APIView):
    """Return the caller's own profile and server-derived visible scope."""

    permission_classes = (HasScopePermission,)
    required_roles = tuple(Utilisateur.Role.values)
    allow_empty_scope = True
    allow_password_change_pending = True

    @extend_schema(responses={200: MeResponseSerializer, 401: ErrorEnvelopeSerializer})
    def get(self, request: Request) -> Response:
        scope = _request_scope(request)
        actor = request.user
        if not isinstance(actor, Utilisateur):
            raise NotAuthenticated("Authentication is required.")
        scope_data = ScopeResponseSerializer(
            {
                "unrestricted": scope.unrestricted,
                "institution_ids": sorted(scope.institution_ids, key=str),
                "filiere_ids": sorted(scope.filiere_ids, key=str),
                "classe_ids": sorted(scope.classe_ids, key=str),
            }
        ).data
        return Response(
            {
                "user": UserProfileSerializer(actor).data,
                "scope": scope_data,
            }
        )


class UserListCreateView(generics.GenericAPIView[Utilisateur]):
    """Paginated account list and audited account creation for platform admins."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    pagination_class = AccountsPagination

    @extend_schema(
        operation_id="admin_utilisateurs_list",
        responses={
            200: PaginatedUsersResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        scope = _request_scope(request)
        accounts = select_users_for_platform_admin(scope).order_by("nom", "id")
        page = self.paginate_queryset(accounts)
        if page is None:
            return Response(UserSummarySerializer(accounts, many=True).data)
        serializer = UserSummarySerializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id="admin_utilisateurs_create",
        request=CreateUserRequestSerializer,
        responses={
            201: CreateUserResponseSerializer,
            400: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = CreateUserRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = _domain_call(
            create_user,
            actor=request.user,
            request_id=_request_id(request),
            ip=_request_ip(request),
            **serializer.validated_data,
        )
        return Response(
            CreateUserResponseSerializer(
                {"utilisateur": user, "lien_initial_envoye": False}
            ).data,
            status=status.HTTP_201_CREATED,
        )


class UserDetailView(APIView):
    """Fetch a platform account or deactivate it without deleting history."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_utilisateur_retrieve",
        responses={
            200: UserSummarySerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
    )
    def get(self, request: Request, user_id: UUID) -> Response:
        scope = _request_scope(request)
        user = get_user_for_platform_admin(scope, user_id)
        return Response(UserSummarySerializer(user).data)

    @extend_schema(
        operation_id="admin_utilisateur_deactivate",
        request=DeactivateUserRequestSerializer,
        responses={
            204: OpenApiResponse(description="The account has been deactivated."),
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def delete(self, request: Request, user_id: UUID) -> Response:
        scope = _request_scope(request)
        get_user_for_platform_admin(scope, user_id)
        _domain_call(
            deactivate_user,
            actor=request.user,
            user_id=user_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserReactivateView(APIView):
    """Reactivate a platform account while preserving its ended assignments."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_utilisateur_reactivate",
        request=None,
        responses={
            200: UserSummarySerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, user_id: UUID) -> Response:
        scope = _request_scope(request)
        get_user_for_platform_admin(scope, user_id)
        user = _domain_call(
            reactivate_user,
            actor=request.user,
            user_id=user_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(UserSummarySerializer(user).data)


class UserPasswordResetView(APIView):
    """Reset a user's password; return the temporary credential once to the admin."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_utilisateur_reset_password",
        request=None,
        responses={
            200: AdminPasswordResetResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, user_id: UUID) -> Response:
        scope = _request_scope(request)
        get_user_for_platform_admin(scope, user_id)
        temporary_password = _domain_call(
            reset_user_password,
            actor=request.user,
            user_id=user_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        response = Response(
            AdminPasswordResetResponseSerializer(
                {
                    "detail": (
                        "Mot de passe réinitialisé. Le changement sera exigé "
                        "à la prochaine connexion."
                    ),
                    "mot_de_passe_provisoire": temporary_password,
                    "changement_requis": True,
                }
            ).data
        )
        response["Cache-Control"] = "private, no-store"
        return response


class AssignmentListCreateView(generics.GenericAPIView[Affectation]):
    """Paginated assignment list and audited assignment creation."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)
    pagination_class = AccountsPagination

    @extend_schema(
        responses={
            200: PaginatedAssignmentsResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        }
    )
    def get(self, request: Request) -> Response:
        scope = _request_scope(request)
        assignments = select_affectations(scope).order_by("date_debut", "id")
        page = self.paginate_queryset(assignments)
        if page is None:
            return Response(AssignmentResponseSerializer(assignments, many=True).data)
        serializer = AssignmentResponseSerializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    @extend_schema(
        request=CreateAssignmentRequestSerializer,
        responses={
            201: AssignmentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = CreateAssignmentRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = _domain_call(
            create_assignment,
            actor=request.user,
            user_id=serializer.validated_data.pop("utilisateur_id"),
            request_id=_request_id(request),
            ip=_request_ip(request),
            **serializer.validated_data,
        )
        return Response(
            AssignmentResponseSerializer(assignment).data,
            status=status.HTTP_201_CREATED,
        )


class AssignmentEndView(APIView):
    """End a visible assignment through its scope-aware domain service."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        request=EndAssignmentRequestSerializer,
        responses={
            200: AssignmentResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, assignment_id: UUID) -> Response:
        serializer = EndAssignmentRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = _domain_call(
            end_assignment,
            actor=request.user,
            assignment_id=assignment_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
            **serializer.validated_data,
        )
        return Response(AssignmentResponseSerializer(assignment).data)


class AssignmentReopenView(APIView):
    """Undo an assignment end made today and retain the audit event."""

    permission_classes = (HasScopePermission,)
    required_roles = (Utilisateur.Role.ADMIN_PLATEFORME,)

    @extend_schema(
        operation_id="admin_affectation_reopen",
        request=None,
        responses={
            200: AssignmentResponseSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            422: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, assignment_id: UUID) -> Response:
        assignment = _domain_call(
            reopen_assignment,
            actor=request.user,
            assignment_id=assignment_id,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return Response(AssignmentResponseSerializer(assignment).data)
