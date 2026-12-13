"""Scope-aware selectors for weekly programs and their session snapshots."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import F, QuerySet
from django.http import Http404

from apps.planning.models import (
    ProgrammationHebdo,
    ProgrammationVersion,
    Seance,
    SeanceVersion,
)
from apps.referentiel.models import AnneeAcademique, Classe
from apps.referentiel.selectors import get_annee, get_class

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_programmations(scope: Scope) -> QuerySet[ProgrammationHebdo]:
    """Return weekly programs visible to the supplied server-derived scope."""
    return (
        ProgrammationHebdo.objects.for_scope(scope)
        .select_related("classe", "annee_academique", "version_courante")
        .order_by("-date_debut", "classe_id", "numero_semaine")
    )


def get_programmation(scope: Scope, programmation_id: UUID) -> ProgrammationHebdo:
    """Fetch one program inside scope; conceal identifiers outside scope."""
    result = select_programmations(scope).filter(pk=programmation_id).first()
    if result is None:
        raise Http404
    return result


def get_programmation_for_week(
    scope: Scope,
    class_id: UUID,
    year_id: UUID,
    week_number: int,
) -> ProgrammationHebdo | None:
    """Look up the unique class/year/week key without crossing the supplied scope."""
    return (
        select_programmations(scope)
        .filter(
            classe_id=class_id,
            annee_academique_id=year_id,
            numero_semaine=week_number,
        )
        .first()
    )


def lock_class(scope: Scope, class_id: UUID) -> Classe:
    """Lock a class after proving it is visible in the caller's scope."""
    visible = get_class(scope, class_id)
    return Classe.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def lock_annee(scope: Scope, year_id: UUID) -> AnneeAcademique:
    """Lock an academic year after proving it is visible in the caller's scope."""
    visible = get_annee(scope, year_id)
    return AnneeAcademique.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def lock_programmation(
    scope: Scope,
    programmation_id: UUID,
) -> ProgrammationHebdo:
    """Lock a visible program without combining DISTINCT and FOR UPDATE."""
    visible = get_programmation(scope, programmation_id)
    return ProgrammationHebdo.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def lock_programmation_for_week(
    scope: Scope,
    class_id: UUID,
    year_id: UUID,
    week_number: int,
) -> ProgrammationHebdo | None:
    """Lock a visible weekly-program key, returning None when it is absent."""
    visible = get_programmation_for_week(scope, class_id, year_id, week_number)
    if visible is None:
        return None
    return ProgrammationHebdo.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def select_versions(
    scope: Scope,
    programmation_id: UUID,
) -> QuerySet[ProgrammationVersion]:
    """Return all visible versions for a program, including replaced versions."""
    return (
        ProgrammationVersion.objects.for_scope(scope)
        .filter(programmation_id=programmation_id)
        .select_related("programmation", "cree_par", "valide_par")
        .order_by("numero_version", "id")
    )


def select_programmation_versions(
    scope: Scope,
    programmation: ProgrammationHebdo,
) -> QuerySet[ProgrammationVersion]:
    """Return visible versions for an already selected program instance."""
    return select_versions(scope, programmation.pk)


def get_version(
    scope: Scope,
    programmation_id: UUID,
    version_id: UUID,
) -> ProgrammationVersion:
    """Fetch a version only when its parent program and version are visible."""
    result = select_versions(scope, programmation_id).filter(pk=version_id).first()
    if result is None:
        raise Http404
    return result


def get_programmation_version(
    scope: Scope,
    version_id: UUID,
) -> ProgrammationVersion:
    """Fetch one visible version regardless of its parent path identifier."""
    result = (
        ProgrammationVersion.objects.for_scope(scope)
        .select_related("programmation", "programmation__classe")
        .filter(pk=version_id)
        .first()
    )
    if result is None:
        raise Http404
    return result


def get_version_by_id(scope: Scope, version_id: UUID) -> ProgrammationVersion:
    """Convenience lookup for internal services with an explicit scope."""
    return get_programmation_version(scope, version_id)


def lock_programmation_version(
    scope: Scope,
    programmation_id: UUID,
    version_id: UUID,
) -> ProgrammationVersion:
    """Lock a visible version after verifying its parent-program boundary."""
    visible = get_version(scope, programmation_id, version_id)
    return ProgrammationVersion.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def get_version_courante(
    scope: Scope,
    programmation: ProgrammationHebdo,
) -> ProgrammationVersion | None:
    """Return the current official version for a visible program, if present."""
    if programmation.version_courante_id is None:
        return None
    return (
        ProgrammationVersion.objects.for_scope(scope)
        .filter(pk=programmation.version_courante_id, programmation_id=programmation.pk)
        .first()
    )


def select_occurrences(
    scope: Scope,
    *,
    include_history: bool = False,
) -> QuerySet[SeanceVersion]:
    """Return visible session occurrences, current version only by default.

    History access is explicit so ordinary schedule reads never mix old and
    current versions. The read does not update declarations or conflict flags.
    """
    queryset = (
        SeanceVersion.objects.for_scope(scope)
        .select_related(
            "version",
            "version__programmation",
            "version__programmation__classe",
            "seance",
            "module",
            "enseignant",
            "origine_seance",
        )
        .order_by("date", "heure_debut", "id")
    )
    if not include_history:
        queryset = queryset.filter(
            version__statut=ProgrammationVersion.Statut.OFFICIELLE,
            version__programmation__version_courante_id=F("version_id"),
        )
    return queryset


def get_version_occurrences(
    scope: Scope,
    version_id: UUID,
) -> QuerySet[SeanceVersion]:
    """Return all occurrences in one in-scope version, without side effects."""
    # Filtering the scoped version as well as the scoped occurrence keeps this
    # selector fail-closed if a malformed internal row crosses class boundaries.
    if not ProgrammationVersion.objects.for_scope(scope).filter(pk=version_id).exists():
        raise Http404
    return (
        SeanceVersion.objects.for_scope(scope)
        .filter(version_id=version_id)
        .select_related("seance", "module", "enseignant", "origine_seance")
        .order_by("date", "heure_debut", "id")
    )


def select_occurrences_for_class_day(
    scope: Scope,
    class_id: UUID,
    session_date: date,
) -> QuerySet[SeanceVersion]:
    """Return official occurrences for one visible class and date."""
    return select_occurrences(scope).filter(
        version__programmation__classe_id=class_id,
        date=session_date,
    )


def select_seance_versions(
    scope: Scope,
    version: ProgrammationVersion,
) -> QuerySet[SeanceVersion]:
    """Return occurrences for a version after checking its scoped visibility."""
    visible_version = ProgrammationVersion.objects.for_scope(scope).filter(pk=version.pk)
    if not visible_version.exists():
        raise Http404
    return get_version_occurrences(scope, version.pk)


def lock_version_occurrences(
    scope: Scope,
    version_id: UUID,
) -> QuerySet[SeanceVersion]:
    """Lock visible version occurrences without applying DISTINCT to FOR UPDATE."""
    version = get_programmation_version(scope, version_id)
    visible_ids = SeanceVersion.objects.for_scope(scope).filter(version_id=version.pk).values("pk")
    return SeanceVersion.unscoped.filter(pk__in=visible_ids).select_for_update(of=("self",))


def lock_seance_identities(
    scope: Scope,
    session_ids: Iterable[UUID],
) -> QuerySet[Seance]:
    """Prove identity visibility, then lock only those stable session rows.

    Callers must evaluate the returned queryset inside their atomic transaction.
    Missing or out-of-scope IDs are concealed as a single 404.
    """
    requested_ids = set(session_ids)
    scoped_ids = set(
        Seance.objects.for_scope(scope)
        .filter(pk__in=requested_ids)
        .values_list("pk", flat=True)
    )
    if scoped_ids != requested_ids:
        raise Http404
    return (
        Seance.unscoped.filter(pk__in=scoped_ids)
        .order_by("pk")
        .select_for_update(of=("self",))
    )
