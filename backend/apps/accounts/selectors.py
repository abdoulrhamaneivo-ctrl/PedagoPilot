"""Scope-aware account queries and the self-assignment scope bootstrap selector."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db.models import Q, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.accounts.models import Affectation, Utilisateur

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


@dataclass(frozen=True, slots=True)
class ActiveAssignmentTarget:
    """Minimal assignment data used only to construct the requesting actor's scope."""

    role: str
    classe_id: UUID | None
    filiere_id: UUID | None
    institution_id: UUID | None


def select_active_assignments_for_actor(
    actor_id: UUID,
    *,
    on_date: date | None = None,
) -> tuple[ActiveAssignmentTarget, ...]:
    """Read only this actor's currently effective assignment targets.

    Per EP1-Q4, an unset ``date_fin`` is the sole active marker; future start
    dates are excluded by the service-layer policy.

    This is the sole application selector allowed to use ``Affectation.unscoped``:
    the actor's own assignments are the server-side source from which a Scope is
    constructed. It returns target IDs only and never accepts client scope input.
    """
    current_date = on_date or timezone.localdate()
    rows = Affectation.unscoped.filter(
        utilisateur_id=actor_id,
        date_debut__lte=current_date,
        date_fin__isnull=True,
    ).values_list("role", "classe_id", "filiere_id", "institution_id")
    return tuple(
        ActiveAssignmentTarget(
            role=role,
            classe_id=classe_id,
            filiere_id=filiere_id,
            institution_id=institution_id,
        )
        for role, classe_id, filiere_id, institution_id in rows
    )


def lock_active_assignments_for_class(
    *,
    actor_id: UUID,
    role: str,
    classe_id: UUID,
    filiere_id: UUID,
    institution_id: UUID,
    on_date: date | None = None,
) -> tuple[Affectation, ...]:
    """Lock the active assignment rows authorizing ``actor_id`` for one class.

    Call inside ``transaction.atomic`` after the class row has been locked. The
    assignment lock serializes sensitive operations with assignment revocation
    and account deactivation. Platform administrators are assignment-free and
    can bypass this check at the calling service.
    """
    if role == Utilisateur.Role.ADMIN_PLATEFORME:
        return ()

    current_date = on_date or timezone.localdate()
    assignments = Affectation.unscoped.filter(
        utilisateur_id=actor_id,
        role=role,
        date_debut__lte=current_date,
        date_fin__isnull=True,
    )
    if role == Utilisateur.Role.DELEGUE:
        assignments = assignments.filter(classe_id=classe_id)
    elif role == Utilisateur.Role.DIRECTEUR:
        assignments = assignments.filter(
            Q(classe_id=classe_id)
            | Q(filiere_id=filiere_id)
            | Q(institution_id=institution_id)
        )
    else:
        return ()

    return tuple(
        assignments.order_by("pk").select_for_update(of=("self",))
    )


def select_affectations(scope: Scope) -> QuerySet[Affectation]:
    """Return assignments visible in the caller's scope."""
    return Affectation.objects.for_scope(scope)


def select_users_for_platform_admin(scope: Scope) -> QuerySet[Utilisateur]:
    """Return accounts only for an explicit platform-administrator scope."""
    if scope.role != Utilisateur.Role.ADMIN_PLATEFORME or not scope.unrestricted:
        raise PermissionDenied("An explicit platform-administrator scope is required.")
    return Utilisateur.objects.all()


def get_user_for_platform_admin(scope: Scope, user_id: UUID) -> Utilisateur:
    """Fetch one account within the explicit platform-administrator selector."""
    try:
        return select_users_for_platform_admin(scope).get(pk=user_id)
    except Utilisateur.DoesNotExist as exc:
        raise Http404 from exc
