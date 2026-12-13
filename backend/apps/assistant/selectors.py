"""Scope-aware reads for the assistant's fixed, read-only tool catalogue."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import QuerySet

from apps.dashboard.domain import DashboardFilters, normaliser_filtres
from apps.dashboard.selectors import (
    select_dashboard_occurrences,
    validate_dashboard_filter_entities,
)
from apps.planning.models import ProgrammationHebdo, ProgrammationVersion, SeanceVersion
from apps.planning.selectors import (
    get_programmation_for_week,
    select_occurrences,
    select_programmations,
)
from apps.progression.models import FinModule
from apps.progression.selectors import select_fin_module_events, select_module_occurrences
from apps.referentiel.models import Classe, Module
from apps.referentiel.selectors import get_annee, get_class, get_module, select_classes
from apps.reports.models import Rapport

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_visible_classes(scope: Scope) -> QuerySet[Classe]:
    """Return the current classes visible to the server-derived actor scope."""
    return select_classes(scope).select_related("filiere", "annee_academique")


def list_visible_class_ids(scope: Scope, *, limit: int) -> list[UUID]:
    """Return a bounded list of authorized class IDs for overview coverage."""
    return list(select_visible_classes(scope).order_by("pk").values_list("pk", flat=True)[:limit])


def get_visible_class(scope: Scope, class_id: UUID) -> Classe:
    """Resolve a class in scope; conceal foreign IDs with 404 semantics."""
    return get_class(scope, class_id)


def get_visible_module(scope: Scope, module_id: UUID) -> Module:
    """Resolve a module in scope; conceal foreign IDs with 404 semantics."""
    return get_module(scope, module_id)


def select_sessions(
    scope: Scope,
    values: Mapping[str, object],
) -> QuerySet[SeanceVersion]:
    """Return current official sessions after validating every referenced entity."""
    filters: DashboardFilters = normaliser_filtres(values)
    validate_dashboard_filter_entities(scope, filters)
    return select_dashboard_occurrences(scope, filters)


def list_sessions(
    scope: Scope,
    values: Mapping[str, object],
    *,
    limit: int,
) -> list[SeanceVersion]:
    """Materialize a bounded set of scoped, filtered current sessions."""
    return list(select_sessions(scope, values)[:limit])


def select_current_sessions(scope: Scope) -> QuerySet[SeanceVersion]:
    """Return official current occurrences with the related display fields loaded."""
    return select_occurrences(scope)


def select_module_sessions(scope: Scope, module_id: UUID) -> QuerySet[SeanceVersion]:
    """Return official current sessions of one visible module."""
    return select_module_occurrences(scope, module_id)


def list_module_sessions(
    scope: Scope,
    module_id: UUID,
    *,
    limit: int,
) -> list[SeanceVersion]:
    """Materialize a bounded set of official sessions for a visible module."""
    return list(select_module_sessions(scope, module_id)[:limit])


def list_module_closures(
    scope: Scope,
    module_id: UUID,
    *,
    limit: int,
) -> list[FinModule]:
    """Return chronological lifecycle events for one visible module."""
    get_visible_module(scope, module_id)
    return list(
        select_fin_module_events(scope, module_id=module_id)
        .select_related("acteur")
        .order_by("le", "id")[:limit]
    )


def list_program_version_sessions(
    scope: Scope,
    *,
    class_id: UUID,
    version_id: UUID,
    limit: int,
) -> list[SeanceVersion]:
    """Return sessions from the current official version of a visible program."""
    program = (
        select_occurrences(scope)
        .filter(version_id=version_id, version__programmation__classe_id=class_id)
        .select_related("version__programmation__classe")
    )
    return list(program[:limit])


def get_weekly_program(
    scope: Scope,
    *,
    class_id: UUID,
    year_id: UUID,
    week_number: int,
) -> ProgrammationHebdo | None:
    """Read a class/year/official-week program without deriving ISO weeks."""
    get_visible_class(scope, class_id)
    get_annee(scope, year_id)
    return get_programmation_for_week(scope, class_id, year_id, week_number)


def get_weekly_program_for_date(
    scope: Scope,
    *,
    class_id: UUID,
    day: date,
) -> ProgrammationHebdo | None:
    """Resolve a date to its official weekly program using published date bounds."""
    classe = get_visible_class(scope, class_id)
    return (
        select_programmations(scope)
        .filter(
            classe_id=class_id,
            annee_academique_id=classe.annee_academique_id,
            date_debut__lte=day,
            date_fin__gte=day,
            version_courante__statut=ProgrammationVersion.Statut.OFFICIELLE,
        )
        .order_by("date_debut", "numero_semaine", "pk")
        .first()
    )


def select_report_covered_class_ids(report_id: UUID) -> frozenset[UUID]:
    """Read a report's recorded class coverage using its auto-created through model."""
    relation = Rapport.classes_scope.through
    return frozenset(
        relation.objects.filter(rapport_id=report_id).values_list("classe_id", flat=True)
    )
