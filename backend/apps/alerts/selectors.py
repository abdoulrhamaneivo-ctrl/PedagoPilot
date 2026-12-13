"""Scope-aware alert reads and explicit system selectors for periodic rules."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import Exists, OuterRef, Q, QuerySet
from django.http import Http404

from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import system_scope
from apps.alerts.models import Alerte, AlerteEmail
from apps.planning.models import ProgrammationHebdo, ProgrammationVersion, SeanceVersion
from apps.planning.selectors import select_occurrences
from apps.referentiel.models import CalendrierSemestre, Classe
from apps.suivi.models import Declaration, RattrapageAdministratif

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_alertes(scope: Scope) -> QuerySet[Alerte]:
    """Return alerts belonging only to the authenticated scope recipient."""
    return Alerte.objects.for_scope(scope).select_related(
        "module",
        "module__classe",
        "classe",
        "import_document",
        "programmation_version",
        "programmation_version__programmation",
        "seance",
        "declaration",
    )


def get_alerte(scope: Scope, alerte_id: UUID) -> Alerte:
    """Fetch one recipient-owned alert or return a concealing 404."""
    alerte = select_alertes(scope).filter(pk=alerte_id).first()
    if alerte is None:
        raise Http404
    return alerte


def lock_alerte(scope: Scope, alerte_id: UUID) -> Alerte:
    """Lock one recipient-owned alert after its scope has been verified."""
    visible = get_alerte(scope, alerte_id)
    try:
        return Alerte.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)
    except Alerte.DoesNotExist as exc:
        raise Http404 from exc


def select_email_delivery(delivery_id: UUID) -> AlerteEmail | None:
    """Select one internal outbox row and its current recipient address."""
    return (
        AlerteEmail.objects.select_related("alerte", "alerte__destinataire")
        .filter(pk=delivery_id)
        .first()
    )


def lock_email_delivery(delivery_id: UUID) -> AlerteEmail:
    """Lock one internal outbox row for an atomic state transition."""
    try:
        return (
            AlerteEmail.objects.select_for_update(of=("self",))
            .select_related("alerte", "alerte__destinataire")
            .get(pk=delivery_id)
        )
    except AlerteEmail.DoesNotExist as exc:
        raise Http404 from exc


def active_class_recipients(
    *,
    classe_id: UUID,
    filiere_id: UUID,
    institution_id: UUID,
    roles: Iterable[Utilisateur.Role],
    on_date: date,
) -> tuple[UUID, ...]:
    """Return active assigned users for one class and a set of allowed roles."""
    rows = (
        Affectation.objects.for_scope(system_scope())
        .filter(
            role__in=tuple(roles),
            date_debut__lte=on_date,
            date_fin__isnull=True,
            utilisateur__est_actif=True,
        )
        .filter(
            Q(classe_id=classe_id)
            | Q(filiere_id=filiere_id)
            | Q(institution_id=institution_id)
            | Q(classe__filiere_id=filiere_id)
            | Q(classe__filiere__institution_id=institution_id)
            | Q(filiere__institution_id=institution_id)
        )
        .order_by("utilisateur_id")
        .values_list("utilisateur_id", flat=True)
        .distinct()
    )
    return tuple(rows)


def current_unreported_occurrences(*, scope: Scope, through_date: date) -> QuerySet[SeanceVersion]:
    """Select current official occurrences with no current signed declaration."""
    declarations = Declaration.objects.for_scope(scope).filter(
        seance_id=OuterRef("seance_id"), est_courante=True
    )
    backfills = RattrapageAdministratif.objects.for_scope(scope).filter(
        seance_id=OuterRef("seance_id")
    )
    return (
        select_occurrences(scope)
        .filter(date__lte=through_date)
        .annotate(_has_current_declaration=Exists(declarations))
        .annotate(_has_administrative_backfill=Exists(backfills))
        .filter(_has_current_declaration=False, _has_administrative_backfill=False)
        .select_related("version__programmation__classe__filiere")
    )


def current_reports_without_makeup(
    *, scope: Scope, declared_before: datetime
) -> QuerySet[Declaration]:
    """Select current report declarations with no current official makeup."""
    makeups = select_occurrences(scope).filter(
        type_seance="RATTRAPAGE",
        origine_seance_id=OuterRef("seance_id"),
    )
    return (
        Declaration.objects.for_scope(scope)
        .filter(
            est_courante=True,
            statut=Declaration.Statut.REPORTE,
            date_report__isnull=True,
            declare_le__lt=declared_before,
        )
        .annotate(_has_makeup=Exists(makeups))
        .filter(_has_makeup=False)
        .select_related("seance__classe__filiere", "lot__classe")
    )


def active_classes_for_current_year(*, scope: Scope) -> QuerySet[Classe]:
    """Select active classes whose configured academic year is current."""
    return (
        Classe.objects.for_scope(scope)
        .filter(est_active=True, annee_academique__est_courante=True)
        .select_related("filiere", "filiere__institution", "annee_academique")
    )


def configured_calendars_for_day(*, scope: Scope, day: date) -> QuerySet[CalendrierSemestre]:
    """Select only configured semester calendars whose explicit dates cover day."""
    return (
        CalendrierSemestre.objects.for_scope(scope)
        .filter(date_debut__lte=day, date_fin__gte=day)
        .select_related("classe", "classe__filiere", "classe__filiere__institution")
    )


def has_official_programming_overlapping(
    *, scope: Scope, classe_id: UUID, starts: date, ends: date
) -> bool:
    """Check explicit schedule bounds for a current official program."""
    return (
        ProgrammationHebdo.objects.for_scope(scope)
        .filter(
            classe_id=classe_id,
            annee_academique__est_courante=True,
            date_debut__lte=ends,
            date_fin__gte=starts,
            version_courante__statut=ProgrammationVersion.Statut.OFFICIELLE,
        )
        .exists()
    )
