"""Scope-aware selectors and locks for progression records."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import QuerySet

from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.selectors import select_occurrences
from apps.progression.models import ExamenEvenement, FinModule
from apps.referentiel.models import Module
from apps.referentiel.selectors import get_class, get_module, select_modules
from apps.suivi.models import Declaration, RattrapageAdministratif
from apps.suivi.selectors import annotate_followup_state

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_modules_progression(
    scope: Scope,
    *,
    classe_id: UUID | None = None,
) -> QuerySet[Module]:
    """Return visible modules, optionally filtered by class."""
    modules = select_modules(scope).select_related("classe", "classe__filiere")
    if classe_id is not None:
        get_class(scope, classe_id)
        modules = modules.filter(classe_id=classe_id)
    return modules.order_by("classe_id", "semestre", "intitule_normalise", "id")


def get_module_progression(scope: Scope, module_id: UUID) -> Module:
    """Fetch one in-scope module or conceal its identifier with 404."""
    return get_module(scope, module_id)


def lock_module(scope: Scope, module_id: UUID) -> Module:
    """Lock one visible module; callers lock its class first."""
    visible = get_module(scope, module_id)
    return Module.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def select_module_occurrences(scope: Scope, module_id: UUID) -> QuerySet[SeanceVersion]:
    """Select current official occurrences and annotate current declaration status."""
    get_module(scope, module_id)
    return select_occurrences_for_modules(scope, {module_id})


def select_module_schedule_history(scope: Scope, module_id: UUID) -> QuerySet[SeanceVersion]:
    """Return published and replaced schedule snapshots for one visible module."""
    get_module(scope, module_id)
    return (
        select_occurrences(scope, include_history=True)
        .filter(
            module_id=module_id,
            version__statut__in=(
                ProgrammationVersion.Statut.OFFICIELLE,
                ProgrammationVersion.Statut.REMPLACEE,
            ),
        )
        .order_by("date", "heure_debut", "version__numero_version", "id")
    )


def select_occurrences_for_modules(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[SeanceVersion]:
    """Batch-select current official module occurrences with current declaration state."""
    if not module_ids:
        return SeanceVersion.objects.for_scope(scope).none()
    occurrences = (
        select_occurrences(scope)
        .filter(module_id__in=module_ids, version__statut=ProgrammationVersion.Statut.OFFICIELLE)
        .order_by("date", "heure_debut", "id")
    )
    return annotate_followup_state(scope, occurrences)


def select_fin_module_events(
    scope: Scope,
    *,
    module_id: UUID | None = None,
) -> QuerySet[FinModule]:
    """Return append-only events visible in the supplied scope."""
    events = FinModule.objects.for_scope(scope).select_related("module", "acteur")
    if module_id is not None:
        events = events.filter(module_id=module_id)
    return events.order_by("le", "id")


def select_exam_events(
    scope: Scope,
    *,
    classe_id: UUID,
    start: object | None = None,
    end: object | None = None,
) -> QuerySet[ExamenEvenement]:
    """Return exam history for a visible class and an optional inclusive date range."""
    events = ExamenEvenement.objects.for_scope(scope).filter(classe_id=classe_id)
    if start is not None:
        events = events.filter(date__gte=start)
    if end is not None:
        events = events.filter(date__lte=end)
    return events.select_related("module", "classe", "acteur").order_by("examen_id", "le", "id")


def get_exam_event_by_key(
    scope: Scope,
    *,
    actor_id: UUID,
    idempotency_key: UUID,
) -> ExamenEvenement | None:
    """Resolve an event replay without searching outside the actor's scope."""
    return (
        ExamenEvenement.objects.for_scope(scope)
        .select_related("module", "classe", "acteur")
        .filter(acteur_id=actor_id, cle_idempotence=idempotency_key)
        .first()
    )


def get_latest_exam_event(scope: Scope, exam_id: UUID) -> ExamenEvenement | None:
    """Return the current event snapshot for one in-scope exam identity."""
    return (
        ExamenEvenement.objects.for_scope(scope)
        .select_related("module", "classe", "acteur")
        .filter(examen_id=exam_id)
        .order_by("-le", "-id")
        .first()
    )


def select_exam_events_for_modules(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[ExamenEvenement]:
    """Batch-select exam history for scoped modules, ordered for latest-state folding."""
    if not module_ids:
        return ExamenEvenement.objects.for_scope(scope).none()
    return (
        ExamenEvenement.objects.for_scope(scope)
        .filter(module_id__in=module_ids)
        .select_related("module", "classe")
        .order_by("module_id", "le", "id")
    )


def get_fin_module_by_key(
    scope: Scope,
    *,
    actor_id: UUID | None,
    cle_idempotence: UUID,
) -> FinModule | None:
    """Find a same-scope event by actor/system idempotency key."""
    return (
        select_fin_module_events(scope)
        .filter(
            acteur_id=actor_id,
            cle_idempotence=cle_idempotence,
        )
        .first()
    )


def get_latest_reopening(scope: Scope, module_id: UUID) -> FinModule | None:
    """Return the newest manual or automatic reopen event for one module."""
    return (
        select_fin_module_events(scope, module_id=module_id)
        .filter(type__in=(FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO))
        .order_by("-le", "-id")
        .first()
    )


def get_latest_fin_module_event(scope: Scope, module_id: UUID) -> FinModule | None:
    """Return the newest lifecycle event for one module."""
    return select_fin_module_events(scope, module_id=module_id).order_by("-le", "-id").first()


def lock_module_events(scope: Scope, module_id: UUID) -> QuerySet[FinModule]:
    """Lock visible events in chronological order after the module row is locked."""
    visible = select_fin_module_events(scope, module_id=module_id).values("pk")
    return (
        FinModule.unscoped.filter(pk__in=visible)
        .order_by("le", "pk")
        .select_for_update(of=("self",))
    )


def select_module_ids_with_declarations(scope: Scope, module_ids: set[UUID]) -> set[UUID]:
    """Return module IDs with a declaration on any current or historical occurrence."""
    if not module_ids:
        return set()
    return set(
        Declaration.objects.for_scope(scope)
        .filter(seance__occurrences__module_id__in=module_ids)
        .values_list("seance__occurrences__module_id", flat=True)
        .distinct()
    ) | set(
        RattrapageAdministratif.objects.for_scope(scope)
        .filter(seance__occurrences__module_id__in=module_ids)
        .values_list("seance__occurrences__module_id", flat=True)
        .distinct()
    )
