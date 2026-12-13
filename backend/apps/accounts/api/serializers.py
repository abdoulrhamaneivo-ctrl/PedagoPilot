"""Request and response schemas for the accounts API."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.accounts.models import Affectation, Utilisateur


class ErrorEnvelopeSerializer(serializers.Serializer[Any]):
    """Common API error response envelope."""

    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(allow_null=True)
    request_id = serializers.UUIDField()


class LoginRequestSerializer(serializers.Serializer[Any]):
    """Credentials submitted to start a session."""

    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(max_length=1024, trim_whitespace=False, write_only=True)

    def validate_email(self, value: str) -> str:
        return value.strip().casefold()


class ReauthRequestSerializer(serializers.Serializer[Any]):
    """Current password used to mint a short-lived signature token."""

    password = serializers.CharField(max_length=1024, trim_whitespace=False, write_only=True)


class ReauthResponseSerializer(serializers.Serializer[Any]):
    """Short-lived token for a sensitive operation."""

    token = serializers.CharField()
    expires_in = serializers.IntegerField(min_value=1, max_value=300)


class ChangePasswordRequestSerializer(serializers.Serializer[Any]):
    """Current and replacement credentials for a signed-in account."""

    current_password = serializers.CharField(
        max_length=1024,
        trim_whitespace=False,
        write_only=True,
    )
    new_password = serializers.CharField(
        max_length=1024,
        trim_whitespace=False,
        write_only=True,
    )


class PasswordResetRequestSerializer(serializers.Serializer[Any]):
    """Email address for a non-enumerating password reset request."""

    email = serializers.EmailField(max_length=254)

    def validate_email(self, value: str) -> str:
        return value.strip().casefold()


class PasswordResetConfirmSerializer(serializers.Serializer[Any]):
    """Single-use token and new password from a reset link."""

    uid = serializers.CharField(max_length=64)
    token = serializers.CharField(max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(max_length=1024, trim_whitespace=False, write_only=True)


class PasswordResetResponseSerializer(serializers.Serializer[Any]):
    detail = serializers.CharField()
    email_configured = serializers.BooleanField()


class SessionResponseSerializer(serializers.Serializer[Any]):
    """Successful login/logout response."""

    detail = serializers.CharField()
    must_change_password = serializers.BooleanField(required=False)


class ScopeResponseSerializer(serializers.Serializer[Any]):
    """Server-derived authorization scope returned by `/me`."""

    unrestricted = serializers.BooleanField()
    institution_ids = serializers.ListField(child=serializers.UUIDField())
    filiere_ids = serializers.ListField(child=serializers.UUIDField())
    classe_ids = serializers.ListField(child=serializers.UUIDField())


class UserProfileSerializer(serializers.ModelSerializer[Utilisateur]):
    """Non-secret profile fields for the authenticated account."""

    class Meta:
        model = Utilisateur
        fields = (
            "id",
            "email",
            "nom",
            "telephone",
            "role",
            "mfa_active",
            "must_change_password",
        )
        read_only_fields = fields


class MeResponseSerializer(serializers.Serializer[Any]):
    """Authenticated profile and its effective scope."""

    user = UserProfileSerializer()
    scope = ScopeResponseSerializer()


class CreateUserRequestSerializer(serializers.Serializer[Any]):
    """Fields accepted when creating a platform account."""

    email = serializers.EmailField(max_length=254)
    nom = serializers.CharField(max_length=255, trim_whitespace=True)
    telephone = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    role = serializers.ChoiceField(choices=Utilisateur.Role.choices)
    password = serializers.CharField(max_length=1024, trim_whitespace=False, write_only=True)

    def validate_email(self, value: str) -> str:
        return value.strip().casefold()

    def validate_nom(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Ce champ ne peut pas être vide.")
        return cleaned

    def validate_password(self, value: str) -> str:
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value


class UserSummarySerializer(serializers.ModelSerializer[Utilisateur]):
    """Public administrative fields; password hashes are never serialized."""

    class Meta:
        model = Utilisateur
        fields = (
            "id",
            "email",
            "nom",
            "telephone",
            "role",
            "est_actif",
            "mfa_active",
            "must_change_password",
        )
        read_only_fields = fields


class CreateUserResponseSerializer(serializers.Serializer[Any]):
    utilisateur = UserSummarySerializer()
    lien_initial_envoye = serializers.BooleanField()


class PaginatedUsersResponseSerializer(serializers.Serializer[Any]):
    """Standard pagination envelope for account lists."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = UserSummarySerializer(many=True)


class DeactivateUserRequestSerializer(serializers.Serializer[Any]):
    """Empty-body endpoint schema for account deactivation."""

    pass


class AdminPasswordResetResponseSerializer(serializers.Serializer[Any]):
    """One-time password returned only to an authenticated platform admin."""

    detail = serializers.CharField()
    mot_de_passe_provisoire = serializers.CharField()
    changement_requis = serializers.BooleanField()


class CreateAssignmentRequestSerializer(serializers.Serializer[Any]):
    """Fields accepted when assigning an account to a domain scope."""

    utilisateur_id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=Affectation.Role.choices)
    date_debut = serializers.DateField()
    date_fin = serializers.DateField(required=False, allow_null=True)
    classe_id = serializers.UUIDField(required=False, allow_null=True)
    filiere_id = serializers.UUIDField(required=False, allow_null=True)
    institution_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        role = attrs["role"]
        classe_id: UUID | None = attrs.get("classe_id")
        filiere_id: UUID | None = attrs.get("filiere_id")
        institution_id: UUID | None = attrs.get("institution_id")
        if role == Affectation.Role.DELEGUE and classe_id is None:
            raise serializers.ValidationError(
                {"classe_id": "Une classe est obligatoire pour un délégué."}
            )
        scopes = sum(value is not None for value in (classe_id, filiere_id, institution_id))
        if role != Affectation.Role.ADMIN_PLATEFORME and scopes != 1:
            raise serializers.ValidationError(
                "Une affectation doit cibler exactement une classe, filière ou institution."
            )
        if role == Affectation.Role.ADMIN_PLATEFORME and scopes:
            raise serializers.ValidationError(
                "Une affectation d’administrateur plateforme ne cible pas de référentiel."
            )
        return attrs


class EndAssignmentRequestSerializer(serializers.Serializer[Any]):
    """Explicit end date for an assignment."""

    date_fin = serializers.DateField()


class AssignmentResponseSerializer(serializers.ModelSerializer[Affectation]):
    """Safe affectation fields for administrative responses."""

    utilisateur_id = serializers.UUIDField(read_only=True)
    classe_id = serializers.UUIDField(read_only=True, allow_null=True)
    filiere_id = serializers.UUIDField(read_only=True, allow_null=True)
    institution_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Affectation
        fields = (
            "id",
            "utilisateur_id",
            "role",
            "classe_id",
            "filiere_id",
            "institution_id",
            "date_debut",
            "date_fin",
        )
        read_only_fields = fields


class PaginatedAssignmentsResponseSerializer(serializers.Serializer[Any]):
    """Standard pagination envelope for assignment lists."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = AssignmentResponseSerializer(many=True)
