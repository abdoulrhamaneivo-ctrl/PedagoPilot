"""Transactional assignment services that enforce scope and audit writes."""

from __future__ import annotations

import uuid
from datetime import date

from django.db import IntegrityError, transaction
from django.db.models import Model, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.accounts.domain.errors import (
    AlreadyInactive,
    AssignmentConflict,
    EntityNotFound,
    PolicyViolation,
)
from apps.accounts.domain.policies import (
    require_platform_administrator,
    validate_assignment,
    validate_assignment_end,
)
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.accounts.selectors import select_affectations, select_users_for_platform_admin
from apps.audit.services import write_audit_entry
from apps.referentiel.models import Classe, Filiere, Institution
from apps.referentiel.selectors import get_class, select_filieres, select_institutions


def _assignment_snapshot(assignment: Affectation) -> dict[str, str | None]:
    """Return identifiers and dates only; never copy account PII into the audit row."""
    return {
        "utilisateur_id": str(assignment.utilisateur_id),
        "role": assignment.role,
        "classe_id": str(assignment.classe_id) if assignment.classe_id else None,
        "filiere_id": str(assignment.filiere_id) if assignment.filiere_id else None,
        "institution_id": (str(assignment.institution_id) if assignment.institution_id else None),
        "date_debut": assignment.date_debut.isoformat(),
        "date_fin": assignment.date_fin.isoformat() if assignment.date_fin else None,
    }


def _get_in_scope[ModelT: Model](
    queryset: QuerySet[ModelT],
    entity_id: uuid.UUID,
    entity_name: str,
) -> ModelT:
    entity = queryset.filter(pk=entity_id).first()
    if entity is None:
        raise EntityNotFound(f"The requested {entity_name} was not found in your scope.")
    return entity


def _resolve_scope_references(
    *,
    scope: Scope,
    class_id: uuid.UUID | None,
    filiere_id: uuid.UUID | None,
    institution_id: uuid.UUID | None,
) -> tuple[Classe | None, Filiere | None, Institution | None]:
    try:
        classe = get_class(scope, class_id) if class_id is not None else None
    except Http404 as exc:
        raise EntityNotFound("The requested class was not found in your scope.") from exc

    filiere = (
        _get_in_scope(select_filieres(scope), filiere_id, "program")
        if filiere_id is not None
        else None
    )
    institution = (
        _get_in_scope(select_institutions(scope), institution_id, "institution")
        if institution_id is not None
        else None
    )

    return classe, filiere, institution


@transaction.atomic
def create_assignment(
    *,
    actor: Utilisateur,
    user_id: uuid.UUID,
    role: str,
    date_debut: date,
    date_fin: date | None = None,
    classe_id: uuid.UUID | None = None,
    filiere_id: uuid.UUID | None = None,
    institution_id: uuid.UUID | None = None,
    request_id: str,
    ip: str | None = None,
) -> Affectation:
    """Assign a scoped role; reference IDs are resolved only through scoped selectors."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    user = select_users_for_platform_admin(scope).select_for_update().filter(pk=user_id).first()
    if user is None:
        raise EntityNotFound("The requested account was not found.")

    validate_assignment(
        role=role,
        user_role=user.role,
        user_active=user.est_actif,
        class_id=classe_id,
        filiere_id=filiere_id,
        institution_id=institution_id,
        start_date=date_debut,
        end_date=date_fin,
        today=timezone.localdate(),
    )
    classe, filiere, institution = _resolve_scope_references(
        scope=scope,
        class_id=classe_id,
        filiere_id=filiere_id,
        institution_id=institution_id,
    )

    existing = (
        select_affectations(scope)
        .filter(
            utilisateur=user,
            role=role,
            classe=classe,
            filiere=filiere,
            institution=institution,
            date_debut=date_debut,
        )
        .first()
    )
    if existing is not None:
        if existing.date_fin == date_fin:
            return existing
        raise AssignmentConflict("An assignment already exists for this target and start date.")

    assignment = Affectation(
        utilisateur=user,
        role=role,
        classe=classe,
        filiere=filiere,
        institution=institution,
        date_debut=date_debut,
        date_fin=date_fin,
    )

    try:
        # A savepoint allows a uniqueness violation to become a domain conflict
        # while leaving the outer use-case transaction usable for normal rollback.
        with transaction.atomic():
            assignment.save(force_insert=True)
    except IntegrityError as exc:
        constraint_name = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint_name in {
            "one_open_delegate_per_class",
            "affectation_target_start_uniq",
        }:
            raise AssignmentConflict("This assignment conflicts with an existing record.") from exc
        raise

    write_audit_entry(
        action="ASSIGNMENT_CREATED",
        entity="affectation",
        entity_id=assignment.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        after=_assignment_snapshot(assignment),
    )
    return assignment


@transaction.atomic
def end_assignment(
    *,
    actor: Utilisateur,
    assignment_id: uuid.UUID,
    date_fin: date,
    request_id: str,
    ip: str | None = None,
) -> Affectation:
    """Close a scoped assignment and append its before/after audit snapshot."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    assignment = select_affectations(scope).select_for_update().filter(pk=assignment_id).first()
    if assignment is None:
        raise EntityNotFound("The requested assignment was not found in your scope.")
    if assignment.date_fin is not None:
        raise AlreadyInactive("The assignment is already ended.")

    validate_assignment_end(
        start_date=assignment.date_debut,
        end_date=date_fin,
        today=timezone.localdate(),
    )
    before = _assignment_snapshot(assignment)
    assignment.date_fin = date_fin
    assignment.save(update_fields=("date_fin", "updated_at"))

    write_audit_entry(
        action="ASSIGNMENT_ENDED",
        entity="affectation",
        entity_id=assignment.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        before=before,
        after=_assignment_snapshot(assignment),
    )
    return assignment


@transaction.atomic
def reopen_assignment(
    *,
    actor: Utilisateur,
    assignment_id: uuid.UUID,
    request_id: str,
    ip: str | None = None,
) -> Affectation:
    """Undo an assignment end made today, keeping the original row and audit trail."""
    require_platform_administrator(actor)
    scope = build_scope(actor)
    visible_assignment = select_affectations(scope).filter(pk=assignment_id).first()
    if visible_assignment is None:
        raise EntityNotFound("The requested assignment was not found in your scope.")

    user = (
        select_users_for_platform_admin(scope)
        .select_for_update()
        .filter(pk=visible_assignment.utilisateur_id)
        .first()
    )
    if user is None:
        raise EntityNotFound("The requested account was not found.")
    if not user.est_actif:
        raise PolicyViolation("Reactivate the account before reopening its assignment.")

    assignment = (
        select_affectations(scope)
        .select_for_update()
        .filter(pk=assignment_id, utilisateur=user)
        .first()
    )
    if assignment is None:
        raise EntityNotFound("The requested assignment was not found in your scope.")
    if assignment.date_fin is None:
        raise PolicyViolation("This assignment is already active.")

    today = timezone.localdate()
    if assignment.date_fin != today:
        raise PolicyViolation(
            "Only an assignment ended today can be reopened. Create a new assignment for today."
        )

    conflicting = (
        select_affectations(scope)
        .filter(
            utilisateur=user,
            role=assignment.role,
            classe=assignment.classe,
            filiere=assignment.filiere,
            institution=assignment.institution,
            date_fin__isnull=True,
        )
        .exclude(pk=assignment.pk)
        .exists()
    )
    if conflicting:
        raise AssignmentConflict("An active assignment already exists for this account and scope.")

    before = _assignment_snapshot(assignment)
    assignment.date_fin = None
    try:
        with transaction.atomic():
            assignment.save(update_fields=("date_fin", "updated_at"))
    except IntegrityError as exc:
        constraint_name = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint_name == "one_open_delegate_per_class":
            raise AssignmentConflict(
                "Another active delegate is already assigned to this class."
            ) from exc
        raise

    write_audit_entry(
        action="ASSIGNMENT_REOPENED",
        entity="affectation",
        entity_id=assignment.id,
        actor_id=actor.id,
        request_id=request_id,
        ip=ip,
        before=before,
        after=_assignment_snapshot(assignment),
    )
    return assignment
