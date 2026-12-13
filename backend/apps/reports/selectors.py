"""Scope-aware read selectors used only by report services."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db.models import QuerySet
from django.utils import timezone

from apps.dashboard.domain import DashboardFilters, normaliser_filtres
from apps.dashboard.selectors import (
    select_dashboard_latest_events,
    select_dashboard_modules,
    select_dashboard_occurrences,
    select_dashboard_progression_occurrences,
    validate_dashboard_filter_entities,
)
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.selectors import get_version_occurrences
from apps.progression.models import FinModule
from apps.referentiel.models import Classe, Module
from apps.referentiel.selectors import select_classes, select_modules
from apps.suivi.domain import BUSINESS_TIME_ZONE
from apps.suivi.models import Declaration
from apps.suivi.selectors import select_declarations

if TYPE_CHECKING:
    from apps.accounts.scope import Scope
    from apps.reports.models import Rapport


_FILTER_NAMES = (
    "annee",
    "semestre",
    "mois",
    "semaine",
    "du",
    "au",
    "filiere",
    "promotion",
    "classe",
    "module",
    "enseignant",
    "statut",
    "statut_module",
    "q",
)


def rapport_filtres(parametres: dict[str, Any]) -> DashboardFilters:
    """Reconstruct the dashboard's typed filter contract from stored JSON."""
    return normaliser_filtres({key: parametres[key] for key in _FILTER_NAMES if key in parametres})


def select_report_occurrences(
    scope: Scope,
    parametres: dict[str, Any],
) -> QuerySet[SeanceVersion]:
    """Select current official occurrences with the exact persisted filters."""
    filters = rapport_filtres(parametres)
    validate_dashboard_filter_entities(scope, filters)
    return select_dashboard_occurrences(scope, filters)


def select_report_modules(scope: Scope, parametres: dict[str, Any]) -> QuerySet[Module]:
    """Select scoped modules using the dashboard's dimension and history rules."""
    filters = rapport_filtres(parametres)
    validate_dashboard_filter_entities(scope, filters)
    return select_dashboard_modules(scope, filters)


def select_report_progression_occurrences(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[SeanceVersion]:
    """Return full official module histories for cumulative progression metrics."""
    return select_dashboard_progression_occurrences(scope, module_ids)


def select_report_latest_module_events(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[FinModule]:
    """Return module lifecycle events needed by report status labels."""
    return select_dashboard_latest_events(scope, module_ids)


def select_report_declarations(
    scope: Scope,
    rapport: Rapport | dict[str, Any],
) -> QuerySet[Declaration]:
    """Return immutable signed declaration history for the selected signature period."""
    params = rapport if isinstance(rapport, dict) else rapport.parametres
    rows = select_declarations(scope)
    class_id = params.get("classe")
    if class_id is not None:
        rows = rows.filter(lot__classe_id=class_id)
    start_value = params.get("du")
    end_value = params.get("au")
    if start_value is not None and end_value is not None:
        start_day = datetime.fromisoformat(str(start_value)).date()
        end_day = datetime.fromisoformat(str(end_value)).date()
        start = timezone.make_aware(datetime.combine(start_day, time.min), BUSINESS_TIME_ZONE)
        end = timezone.make_aware(
            datetime.combine(end_day + timedelta(days=1), time.min), BUSINESS_TIME_ZONE
        )
        rows = rows.filter(declare_le__gte=start, declare_le__lt=end)
    status = params.get("statut")
    if status not in (None, "NON_RENSEIGNE"):
        rows = rows.filter(statut=status)
    elif status == "NON_RENSEIGNE":
        return rows.none()
    return rows.select_related(
        "seance",
        "lot__classe",
        "declare_par",
        "rectifie_declaration",
    ).order_by("declare_le", "id")


def select_report_scope_classes(
    scope: Scope,
    parametres: dict[str, Any],
) -> QuerySet[Classe]:
    """Return classes covered by report dimensions, independent of row dates.

    The service stores this set on the report. On later reads it requires the
    whole saved set to remain authorized, avoiding leaks after partial scope
    revocation even if one of several classes is still in scope.
    """
    filters = rapport_filtres(parametres)
    validate_dashboard_filter_entities(scope, filters)
    classes = select_classes(scope)
    if filters.classe is not None:
        classes = classes.filter(pk=filters.classe)
    if filters.filiere is not None:
        classes = classes.filter(filiere_id=filters.filiere)
    if filters.promotion is not None:
        classes = classes.filter(promotion__iexact=filters.promotion)
    if filters.annee is not None:
        classes = classes.filter(annee_academique_id=filters.annee)
    if filters.module is not None:
        classes = classes.filter(modules__pk=filters.module)
    if filters.enseignant is not None:
        classes = classes.filter(modules__enseignants__pk=filters.enseignant) | classes.filter(
            seances__occurrences__enseignant_id=filters.enseignant,
        )
    return classes.distinct().order_by("pk")


def select_report_version(
    scope: Scope,
    version_id: UUID,
) -> tuple[ProgrammationVersion, QuerySet[SeanceVersion]]:
    """Resolve a selected version and its occurrences within the current scope."""
    version = (
        ProgrammationVersion.objects.for_scope(scope)
        .select_related("programmation", "programmation__classe", "programmation__annee_academique")
        .filter(pk=version_id)
        .first()
    )
    if version is None:
        from django.http import Http404

        raise Http404
    return version, get_version_occurrences(scope, version.pk)


def select_report_module(scope: Scope, module_id: UUID) -> Module:
    """Resolve a module through its scoped manager."""
    module = select_modules(scope).filter(pk=module_id).first()
    if module is None:
        from django.http import Http404

        raise Http404
    return module
