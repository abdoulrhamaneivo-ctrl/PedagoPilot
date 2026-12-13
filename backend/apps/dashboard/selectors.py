"""Scoped read selectors for dashboard data."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import CharField, Q, QuerySet
from django.db.models.functions import Cast
from django.http import Http404

from apps.planning.models import SeanceVersion
from apps.planning.selectors import select_occurrences
from apps.progression.models import FinModule
from apps.progression.selectors import select_fin_module_events, select_occurrences_for_modules
from apps.referentiel.models import CalendrierSemestre, Module
from apps.referentiel.selectors import (
    get_annee,
    get_class,
    get_filiere,
    get_module,
    select_calendriers_semestre,
    select_module_enseignants,
    select_modules,
)
from apps.suivi.selectors import annotate_followup_state

if TYPE_CHECKING:
    from apps.accounts.scope import Scope
    from apps.dashboard.domain import DashboardFilters


def validate_dashboard_filter_entities(scope: Scope, filters: DashboardFilters) -> None:
    """Ensure every supplied reference ID resolves inside the actor's scope."""
    if filters.annee is not None:
        get_annee(scope, filters.annee)
    if filters.filiere is not None:
        get_filiere(scope, filters.filiere)
    if filters.classe is not None:
        get_class(scope, filters.classe)
    if filters.module is not None:
        get_module(scope, filters.module)
    if filters.enseignant is not None:
        # Enseignant is a global reference table, so visibility is established
        # through a scoped module assignment or current official occurrence.
        is_visible_teacher = (
            select_module_enseignants(scope).filter(enseignant_id=filters.enseignant).exists()
            or select_occurrences(scope).filter(enseignant_id=filters.enseignant).exists()
        )
        if not is_visible_teacher:
            raise Http404


def _q_search_expression(query: str) -> Q:
    return (
        Q(module__intitule_officiel__icontains=query)
        | Q(module__code__icontains=query)
        | Q(enseignant__nom_complet__icontains=query)
        | Q(enseignant_source__icontains=query)
        | Q(version__programmation__classe__nom__icontains=query)
        | Q(version__programmation__classe__promotion__icontains=query)
        | Q(_dashboard_search_week__icontains=query)
        | Q(_dashboard_search_date__icontains=query)
    )


def select_dashboard_occurrences(
    scope: Scope,
    filters: DashboardFilters,
    *,
    include_q: bool = True,
) -> QuerySet[SeanceVersion]:
    """Return current official occurrences filtered by the common contract.

    ``semaine`` is explicitly matched to ProgrammationHebdo.numero_semaine;
    this deliberately does not derive a week number from dates or ISO rules.
    """
    occurrences = (
        select_occurrences(scope)
        .select_related(
            "version__programmation__annee_academique",
            "version__programmation__classe__filiere",
            "module",
            "enseignant",
        )
        .annotate(
            _dashboard_search_week=Cast("version__programmation__numero_semaine", CharField()),
            _dashboard_search_date=Cast("date", CharField()),
        )
    )

    occurrences = annotate_followup_state(scope, occurrences)

    if filters.annee is not None:
        occurrences = occurrences.filter(version__programmation__annee_academique_id=filters.annee)
    if filters.semestre is not None:
        occurrences = occurrences.filter(module__semestre=filters.semestre)
    if filters.mois is not None:
        occurrences = occurrences.filter(date__month=filters.mois)
    if filters.semaine is not None:
        occurrences = occurrences.filter(version__programmation__numero_semaine=filters.semaine)
    if filters.du is not None and filters.au is not None:
        occurrences = occurrences.filter(date__range=(filters.du, filters.au))
    if filters.filiere is not None:
        occurrences = occurrences.filter(version__programmation__classe__filiere_id=filters.filiere)
    if filters.promotion is not None:
        occurrences = occurrences.filter(
            version__programmation__classe__promotion__iexact=filters.promotion
        )
    if filters.classe is not None:
        occurrences = occurrences.filter(version__programmation__classe_id=filters.classe)
    if filters.module is not None:
        occurrences = occurrences.filter(module_id=filters.module)
    if filters.enseignant is not None:
        occurrences = occurrences.filter(enseignant_id=filters.enseignant)
    if filters.statut is not None:
        if filters.statut == SeanceVersion.StatutSuivi.NON_RENSEIGNE:
            occurrences = occurrences.filter(statut_declaration_courante__isnull=True)
        else:
            occurrences = occurrences.filter(statut_declaration_courante=filters.statut)
    if include_q and filters.q is not None:
        occurrences = occurrences.filter(_q_search_expression(filters.q))

    return occurrences.order_by("date", "heure_debut", "id")


def _module_search_expression(query: str) -> Q:
    return (
        Q(intitule_officiel__icontains=query)
        | Q(code__icontains=query)
        | Q(classe__nom__icontains=query)
        | Q(classe__promotion__icontains=query)
    )


def select_dashboard_modules(
    scope: Scope,
    filters: DashboardFilters,
) -> QuerySet[Module]:
    """Select module rows in scope, with session filters selecting module IDs.

    Whole-course progression is calculated later for these selected modules.
    Date, week, month, teacher and session-status constraints decide which
    modules participate, while they never truncate a selected module's history.
    """
    modules = (
        select_modules(scope)
        .select_related("classe", "classe__filiere", "classe__annee_academique")
        .order_by("classe__filiere__nom", "classe__nom", "semestre", "intitule_normalise", "id")
    )
    if filters.annee is not None:
        modules = modules.filter(classe__annee_academique_id=filters.annee)
    if filters.semestre is not None:
        modules = modules.filter(semestre=filters.semestre)
    if filters.filiere is not None:
        modules = modules.filter(classe__filiere_id=filters.filiere)
    if filters.promotion is not None:
        modules = modules.filter(classe__promotion__iexact=filters.promotion)
    if filters.classe is not None:
        modules = modules.filter(classe_id=filters.classe)
    if filters.module is not None:
        modules = modules.filter(pk=filters.module)

    session_filters_narrow_modules = any(
        value is not None
        for value in (
            filters.mois,
            filters.semaine,
            filters.du,
            filters.enseignant,
            filters.statut,
        )
    )
    if session_filters_narrow_modules:
        matched_module_ids = (
            select_dashboard_occurrences(scope, filters)
            .exclude(module_id__isnull=True)
            .values("module_id")
        )
        modules = modules.filter(pk__in=matched_module_ids)
    elif filters.q is not None:
        # Search spans module/class text as well as schedule date, explicit
        # week number and teacher text. The session query shares all dimension
        # filters, so search composes with them instead of widening the scope.
        matched_module_ids = (
            select_dashboard_occurrences(scope, filters)
            .exclude(module_id__isnull=True)
            .values("module_id")
        )
        modules = modules.filter(
            _module_search_expression(filters.q) | Q(pk__in=matched_module_ids)
        )
    return modules


def select_dashboard_progression_occurrences(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[SeanceVersion]:
    """Return complete current official history for selected modules."""
    return (
        select_occurrences_for_modules(scope, module_ids)
        .select_related(
            "version__programmation__annee_academique",
            "version__programmation__classe",
            "module",
        )
        .order_by("module_id", "date", "heure_debut", "id")
    )


def select_dashboard_latest_events(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[FinModule]:
    """Return lifecycle events newest first for selected modules, in scope."""
    if not module_ids:
        return select_fin_module_events(scope).none()
    return (
        select_fin_module_events(scope)
        .filter(module_id__in=module_ids)
        .order_by("module_id", "-le", "-id")
    )


def select_dashboard_calendar_rows(
    scope: Scope,
    module_ids: set[UUID],
) -> QuerySet[CalendrierSemestre]:
    """Return configured calendars only for selected module class/semesters."""
    if not module_ids:
        return select_calendriers_semestre(scope).none()
    module_pairs = (
        Module.objects.for_scope(scope)
        .filter(pk__in=module_ids)
        .values_list("classe_id", "semestre")
    )
    predicate = Q(pk__in=[])
    for class_id, semester in module_pairs:
        predicate |= Q(classe_id=class_id, semestre=semester)
    return (
        select_calendriers_semestre(scope).filter(predicate).order_by("classe_id", "semestre", "id")
    )
