"""Transactional account creation and deactivation services."""

from __future__ import annotations

import secrets
import string
import uuid
from datetime import date
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.domain.errors import (
    AccountConflict,
    AlreadyActive,
    AlreadyInactive,
    EntityNotFound,
    PolicyViolation,
)
from apps.accounts.domain.policies import require_platform_administrator, validate_account_role
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import build_scope
from apps.accounts.selectors import select_users_for_platform_admin
from apps.audit.services import write_audit_entry


def _account_snapshot(user: Utilisateur) -> dict[str, Any]:
    """Return an audit-safe snapshot that excludes contact and credential data."""
    return {"role": user.role, "est_actif": user.est_actif}


@transaction.atomic
def create_user(
    *,
    actor: Utilisateur,
    email: str,
    nom: str,
    role: str,
    password: str,
    telephone: str = "",
    request_id: str,
    ip: str | None = None,
) -> Utilisateur:
    """Create a password-protected account and audit its non-PII metadata."""
    require_platform_administrator(actor)
    validate_account_role(role)
    if not email.strip():
        raise PolicyViolation("An email address is required.")
    normalized_email = email.strip().casefold()
    if len(normalized_email) > 254:
        raise PolicyViolation("A valid email address is required.")
    try:
        validate_email(normalized_email)
    except ValidationError as exc:
        raise PolicyViolation("A valid email address is required.") from exc
    candidate = Utilisateur(
        email=normalized_email,
        nom=nom,
        telephone=telephone,
        role=role,
        est_actif=True,
        must_change_password=True,
        mfa_active=False,
    )
    validate_password(password, user=candidate)
    candidate.set_password(password)
    try:
        with transaction.atomic():
            candidate.save(force_insert=True)
    except IntegrityError as exc:
        constraint_name = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint_name in {"utilisateur_email_ci_uniq", "utilisateur_email_key"}:
            raise AccountConflict("An account with this email already exists.") from exc
        raise

    write_audit_entry(
        action="ACCOUNT_CREATED",
        entity="utilisateur",
        entity_id=candidate.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        after=_account_snapshot(candidate),
    )
    return candidate


@transaction.atomic
def deactivate_user(
    *,
    actor: Utilisateur,
    user_id: uuid.UUID,
    request_id: str,
    ip: str | None = None,
) -> Utilisateur:
    """Deactivate an account without deleting history or copying its PII to audit."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    user = select_users_for_platform_admin(scope).select_for_update().filter(pk=user_id).first()
    if user is None:
        raise EntityNotFound("The requested account was not found.")

    if not user.est_actif:
        raise AlreadyInactive("The account is already inactive.")
    if (
        user.role == Utilisateur.Role.ADMIN_PLATEFORME
        and Utilisateur.objects.filter(
            role=Utilisateur.Role.ADMIN_PLATEFORME,
            est_actif=True,
        ).count()
        <= 1
    ):
        raise PolicyViolation("The last active platform administrator cannot be blocked.")

    before = _account_snapshot(user)
    user.est_actif = False
    user.save(update_fields=("est_actif", "updated_at"))

    today: date = timezone.localdate()
    assignments = (
        Affectation.objects.for_scope(scope)
        .select_for_update()
        .filter(utilisateur=user, date_fin__isnull=True)
    )
    for assignment in assignments:
        if assignment.date_debut > today:
            raise PolicyViolation("A future assignment must be corrected before deactivation.")
        before_assignment = {
            "utilisateur_id": str(assignment.utilisateur_id),
            "role": assignment.role,
            "classe_id": str(assignment.classe_id) if assignment.classe_id else None,
            "filiere_id": str(assignment.filiere_id) if assignment.filiere_id else None,
            "institution_id": (
                str(assignment.institution_id) if assignment.institution_id else None
            ),
            "date_debut": assignment.date_debut.isoformat(),
            "date_fin": None,
        }
        assignment.date_fin = today
        assignment.save(update_fields=("date_fin", "updated_at"))
        write_audit_entry(
            action="ASSIGNMENT_ENDED_ACCOUNT_DEACTIVATED",
            entity="affectation",
            entity_id=assignment.id,
            actor_id=actor.id,
            request_id=request_id,
            ip=ip,
            before=before_assignment,
            after={**before_assignment, "date_fin": today.isoformat()},
        )

    write_audit_entry(
        action="ACCOUNT_DEACTIVATED",
        entity="utilisateur",
        entity_id=user.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        before=before,
        after=_account_snapshot(user),
    )
    return user


@transaction.atomic
def reactivate_user(
    *,
    actor: Utilisateur,
    user_id: uuid.UUID,
    request_id: str,
    ip: str | None = None,
) -> Utilisateur:
    """Reactivate an account without restoring ended assignments or history."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    user = select_users_for_platform_admin(scope).select_for_update().filter(pk=user_id).first()
    if user is None:
        raise EntityNotFound("The requested account was not found.")
    if user.est_actif:
        raise AlreadyActive("The account is already active.")

    before = _account_snapshot(user)
    user.est_actif = True
    user.save(update_fields=("est_actif", "updated_at"))
    write_audit_entry(
        action="ACCOUNT_REACTIVATED",
        entity="utilisateur",
        entity_id=user.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        before=before,
        after=_account_snapshot(user),
    )
    return user


def _new_temporary_password() -> str:
    """Create a strong, non-ambiguous password to hand to a user once."""
    alphabet = string.ascii_letters + string.digits + "!@#$%*-_"
    required = (
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%*-_"),
    )
    characters = list(required + tuple(secrets.choice(alphabet) for _ in range(20)))
    secrets.SystemRandom().shuffle(characters)
    return "".join(characters)


@transaction.atomic
def reset_user_password(
    *,
    actor: Utilisateur,
    user_id: uuid.UUID,
    request_id: str,
    ip: str | None = None,
) -> str:
    """Reset an active account to a one-time password and require a first-login change."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    user = select_users_for_platform_admin(scope).select_for_update().filter(pk=user_id).first()
    if user is None:
        raise EntityNotFound("The requested account was not found.")
    if not user.est_actif:
        raise PolicyViolation("Reactivate this account before resetting its password.")

    temporary_password = _new_temporary_password()
    try:
        validate_password(temporary_password, user=user)
    except ValidationError as exc:
        raise PolicyViolation("A valid temporary password could not be generated.") from exc

    before = {"must_change_password": user.must_change_password}
    user.set_password(temporary_password)
    user.must_change_password = True
    user.save(update_fields=("password", "must_change_password", "updated_at"))
    write_audit_entry(
        action="ACCOUNT_PASSWORD_RESET_BY_ADMIN",
        entity="utilisateur",
        entity_id=user.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        before=before,
        after={"must_change_password": True},
    )
    return temporary_password
