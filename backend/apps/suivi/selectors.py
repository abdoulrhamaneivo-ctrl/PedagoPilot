"""Scope-aware selectors and row locks for signed declarations."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import Case, CharField, OuterRef, QuerySet, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.http import Http404

from apps.planning.models import Seance, SeanceVersion
from apps.planning.selectors import select_occurrences
from apps.suivi.models import Declaration, DeclarationLot, RattrapageAdministratif, RattrapageLot

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_declaration_lots(scope: Scope) -> QuerySet[DeclarationLot]:
    """Return declaration batches visible in the supplied server-derived scope."""
    return (
        DeclarationLot.objects.for_scope(scope)
        .select_related("classe", "delegue")
        .order_by("-signe_le", "id")
    )


def select_rattrapage_lots(scope: Scope) -> QuerySet[RattrapageLot]:
    """Return audited administrative batches inside the supplied scope."""
    return (
        RattrapageLot.objects.for_scope(scope)
        .select_related("classe", "cree_par")
        .order_by("-cree_le", "id")
    )


def select_rattrapages(
    scope: Scope,
    *,
    seance_ids: Iterable[UUID] | None = None,
) -> QuerySet[RattrapageAdministratif]:
    """Return append-only administrative evidence in the supplied scope."""
    rows = RattrapageAdministratif.objects.for_scope(scope).select_related(
        "seance", "lot", "lot__classe", "lot__cree_par"
    )
    if seance_ids is not None:
        rows = rows.filter(seance_id__in=set(seance_ids))
    return rows.order_by("seance_id", "lot__cree_le", "id")


def annotate_followup_state(
    scope: Scope,
    occurrences: QuerySet[SeanceVersion],
) -> QuerySet[SeanceVersion]:
    """Attach the effective status and its source without conflating signatures with admin data."""
    signed_status = (
        Declaration.objects.for_scope(scope)
        .filter(seance_id=OuterRef("seance_id"), est_courante=True)
        .order_by("-version", "-declare_le", "-pk")
        .values("statut")[:1]
    )
    administrative_status = (
        RattrapageAdministratif.objects.for_scope(scope)
        .filter(seance_id=OuterRef("seance_id"), est_courante=True)
        .values("statut")[:1]
    )
    return (
        occurrences.annotate(_signed_status=Subquery(signed_status))
        .annotate(_administrative_status=Subquery(administrative_status))
        .annotate(
            statut_declaration_courante=Coalesce("_signed_status", "_administrative_status")
        )
        .annotate(
            origine_suivi_courant=Case(
                When(
                    _administrative_status__isnull=False,
                    then=Value("RATTRAPAGE_ADMINISTRATIF"),
                ),
                When(_signed_status__isnull=False, then=Value("SIGNATURE_DELEGUE")),
                default=Value("NON_RENSEIGNE"),
                output_field=CharField(max_length=32),
            )
        )
    )


def get_declaration_lot_by_key(
    scope: Scope,
    *,
    delegue_id: UUID,
    cle_idempotence: UUID,
) -> DeclarationLot | None:
    """Find an actor's idempotency record without crossing the current scope."""
    return select_declaration_lots(scope).filter(
        delegue_id=delegue_id,
        cle_idempotence=cle_idempotence,
    ).first()


def select_declarations(
    scope: Scope,
    *,
    seance_id: UUID | None = None,
    lot_id: UUID | None = None,
) -> QuerySet[Declaration]:
    """Return visible declarations, optionally for one stable session identity."""
    queryset = (
        Declaration.objects.for_scope(scope)
        .select_related(
            "seance",
            "lot",
            "lot__classe",
            "declare_par",
            "rectifie_declaration",
        )
        .order_by("seance_id", "version", "declare_le", "id")
    )
    if seance_id is not None:
        queryset = queryset.filter(seance_id=seance_id)
    if lot_id is not None:
        queryset = queryset.filter(lot_id=lot_id)
    return queryset


def select_lot_declarations(scope: Scope, lot_id: UUID) -> QuerySet[Declaration]:
    """Return declarations for one visible signing lot."""
    if not select_declaration_lots(scope).filter(pk=lot_id).exists():
        raise Http404
    return select_declarations(scope, lot_id=lot_id)


def get_declaration(scope: Scope, declaration_id: UUID) -> Declaration:
    """Fetch one declaration inside scope; conceal an out-of-scope identifier."""
    declaration = select_declarations(scope).filter(pk=declaration_id).first()
    if declaration is None:
        raise Http404
    return declaration


def get_current_declaration(scope: Scope, seance_id: UUID) -> Declaration | None:
    """Return the visible current declaration for one stable session identity."""
    return select_declarations(scope, seance_id=seance_id).filter(est_courante=True).first()


def get_declaration_history(
    scope: Scope,
    seance_id: UUID,
    *,
    declared_by_id: UUID | None = None,
) -> QuerySet[Declaration]:
    """Return a visible session's history or hide the identity with a 404."""
    if not Seance.objects.for_scope(scope).filter(pk=seance_id).exists():
        raise Http404
    history = select_declarations(scope, seance_id=seance_id)
    if declared_by_id is not None:
        history = history.filter(declare_par_id=declared_by_id)
    return history


def select_occurrences_for_identity_ids(
    scope: Scope,
    seance_ids: Iterable[UUID],
    *,
    include_history: bool = False,
) -> QuerySet[SeanceVersion]:
    """Select scoped occurrences for requested stable identities.

    By default only official current occurrences are returned. History is an
    explicit opt-in for rectification and audit workflows.
    """
    return (
        select_occurrences(scope, include_history=include_history)
        .filter(seance_id__in=set(seance_ids))
        .select_related(
            "version",
            "version__programmation",
            "version__programmation__annee_academique",
            "version__programmation__classe",
            "module",
            "seance",
        )
    )


def select_current_occurrences_for_identities(
    scope: Scope,
    seance_ids: Iterable[UUID],
) -> QuerySet[SeanceVersion]:
    """Compatibility name for the default current-occurrence selection."""
    return select_occurrences_for_identity_ids(scope, seance_ids)


def lock_occurrences(scope: Scope, occurrence_ids: Iterable[UUID]) -> QuerySet[SeanceVersion]:
    """Prove occurrence visibility, then lock rows in stable primary-key order.

    Call only after locking the class, academic year, programs/versions and
    stable ``Seance`` identity rows. The caller must evaluate the queryset
    inside the same ``transaction.atomic`` block.
    """
    requested_ids = set(occurrence_ids)
    visible_ids = set(
        SeanceVersion.objects.for_scope(scope)
        .filter(pk__in=requested_ids)
        .values_list("pk", flat=True)
    )
    if visible_ids != requested_ids:
        raise Http404
    return (
        SeanceVersion.unscoped.filter(pk__in=visible_ids)
        .order_by("pk")
        .select_for_update(of=("self",))
    )


def lock_declaration(scope: Scope, declaration_id: UUID) -> Declaration:
    """Lock one declaration only after proving it is visible in the caller scope."""
    visible = get_declaration(scope, declaration_id)
    return Declaration.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def lock_current_declaration(scope: Scope, seance_id: UUID) -> Declaration | None:
    """Lock a visible current declaration after the stable session identity lock."""
    visible = get_current_declaration(scope, seance_id)
    if visible is None:
        return None
    return Declaration.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def lock_declarations(
    scope: Scope,
    seance_ids: Iterable[UUID],
) -> QuerySet[Declaration]:
    """Lock visible declarations in deterministic session/version/primary-key order."""
    requested_ids = set(seance_ids)
    visible_ids = set(
        Declaration.objects.for_scope(scope)
        .filter(seance_id__in=requested_ids)
        .values_list("pk", flat=True)
    )
    return (
        Declaration.unscoped.filter(pk__in=visible_ids)
        .order_by("seance_id", "version", "pk")
        .select_for_update(of=("self",))
    )
