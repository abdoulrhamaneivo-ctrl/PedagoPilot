"""Scoped read queries and locking primitives for import documents."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from django.db.models import QuerySet
from django.http import Http404

from apps.accounts.scope import Scope
from apps.imports.domain import ClassCandidate, ModuleCandidate
from apps.imports.models import ImportDocument
from apps.planning.models import ProgrammationHebdo
from apps.planning.selectors import get_programmation_for_week, select_programmations
from apps.referentiel.models import CalendrierSemestre, Classe, Enseignant, Module
from apps.referentiel.selectors import (
    select_calendriers_semestre,
    select_classes,
    select_module_aliases,
    select_modules,
)


def select_import_documents(scope: Scope) -> QuerySet[ImportDocument]:
    """Return imports visible to the server-derived caller scope."""
    return ImportDocument.objects.for_scope(scope).select_related(
        "importe_par", "classe_detectee", "classe_cible"
    )


def get_import_document(scope: Scope, import_id: UUID) -> ImportDocument:
    """Fetch one visible import and conceal cross-scope identifiers with 404."""
    document = select_import_documents(scope).filter(pk=import_id).first()
    if document is None:
        raise Http404
    return document


def lock_import_document(scope: Scope, import_id: UUID) -> ImportDocument:
    """Lock one visible import row after proving its scope."""
    visible = get_import_document(scope, import_id)
    return ImportDocument.unscoped.select_for_update(of=("self",)).get(pk=visible.pk)


def get_import_by_hash_and_class(
    scope: Scope,
    *,
    actor_id: UUID,
    sha256: str,
    classe_id: UUID | None = None,
) -> ImportDocument | None:
    """Find a duplicate within an authorized class, or actor-local if class is unknown.

    The actor-local fallback deliberately avoids using an unknown/unselected class as
    a cross-actor lookup key, which would reveal whether another class has this PDF.
    """
    queryset = select_import_documents(scope).filter(sha256=sha256)
    if classe_id is None:
        queryset = queryset.filter(importe_par_id=actor_id, classe_cible__isnull=True)
    else:
        queryset = queryset.filter(classe_cible_id=classe_id)
    return queryset.first()


def select_class_candidates(scope: Scope) -> tuple[ClassCandidate, ...]:
    """Build identification candidates only from classes visible to the caller."""
    level_semesters: dict[str, tuple[int, ...]] = {
        Classe.Niveau.L1: (1, 2),
        Classe.Niveau.L2: (3, 4),
        Classe.Niveau.L3: (5, 6),
        Classe.Niveau.M1: (7, 8),
        Classe.Niveau.M2: (9, 10),
    }
    rows = select_classes(scope).select_related(
        "filiere", "filiere__institution", "annee_academique"
    )
    return tuple(
        ClassCandidate(
            id=row.pk,
            name=row.nom,
            aliases=tuple(value for value in row.aliases if isinstance(value, str)),
            level=row.niveau,
            semester_numbers=level_semesters[row.niveau],
            academic_year=row.annee_academique.libelle,
            faculty_codes=tuple(
                value
                for value in (row.filiere.code_faculte, *row.filiere.aliases)
                if isinstance(value, str) and value
            ),
            institution_names=tuple(
                value
                for value in (row.filiere.institution.nom, *row.filiere.institution.aliases)
                if isinstance(value, str) and value
            ),
            active=row.est_active,
        )
        for row in rows
    )


def select_module_candidates(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
) -> tuple[ModuleCandidate, ...]:
    """Select modules and aliases for exactly one visible class and semester."""
    rows = tuple(
        select_modules(scope)
        .filter(classe_id=classe_id, semestre=semestre)
        .order_by("intitule_normalise", "id")
    )
    if not rows:
        return ()
    alias_rows = select_module_aliases(scope).filter(module_id__in=[row.pk for row in rows])
    aliases_by_module: dict[UUID, list[str]] = {row.pk: [] for row in rows}
    for alias in alias_rows:
        aliases_by_module[alias.module_id].append(alias.texte_normalise)
    return tuple(
        ModuleCandidate(
            id=row.pk,
            name=row.intitule_officiel,
            aliases=tuple(aliases_by_module[row.pk]),
        )
        for row in rows
    )


def select_class_modules(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
) -> tuple[Module, ...]:
    """Return actual module rows for an in-scope class/semester."""
    return tuple(
        select_modules(scope)
        .filter(classe_id=classe_id, semestre=semestre)
        .order_by("intitule_normalise", "id")
    )


def select_class_module_teachers(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
) -> tuple[Enseignant, ...]:
    """Read only teachers attached to modules in the authorized class/semester."""
    teachers: dict[UUID, Enseignant] = {}
    modules = select_class_modules(scope, classe_id=classe_id, semestre=semestre)
    for module in modules:
        for teacher in module.enseignants.all():
            teachers[teacher.pk] = teacher
    return tuple(
        sorted(teachers.values(), key=lambda teacher: (teacher.nom_normalise, str(teacher.pk)))
    )


def get_semester_calendar(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
) -> CalendrierSemestre | None:
    """Return the optional configured calendar in the caller's scope."""
    return (
        select_calendriers_semestre(scope)
        .filter(
            classe_id=classe_id,
            semestre=semestre,
        )
        .first()
    )


def get_official_week(
    scope: Scope,
    *,
    classe_id: UUID,
    annee_academique_id: UUID,
    numero_semaine: int,
) -> ProgrammationHebdo | None:
    """Look up a weekly program through the existing EP-4 scoped selector."""
    return get_programmation_for_week(scope, classe_id, annee_academique_id, numero_semaine)


def get_existing_week_numbers(
    scope: Scope,
    *,
    classe_id: UUID,
    annee_academique_id: UUID,
    before_week_number: int,
) -> tuple[int, ...]:
    """Return only already registered earlier week numbers in the visible class/year."""
    return tuple(
        select_programmations(scope)
        .filter(
            classe_id=classe_id,
            annee_academique_id=annee_academique_id,
            numero_semaine__lt=before_week_number,
        )
        .order_by("numero_semaine")
        .values_list("numero_semaine", flat=True)
    )


def get_visible_module_ids(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
    module_ids: Sequence[UUID],
) -> tuple[UUID, ...]:
    """Resolve human-selected module identifiers inside the target class/semester."""
    requested = tuple(dict.fromkeys(module_ids))
    if not requested:
        return ()
    rows = select_modules(scope).filter(
        classe_id=classe_id,
        semestre=semestre,
        pk__in=requested,
    )
    found = tuple(rows.order_by("pk").values_list("pk", flat=True))
    if len(found) != len(requested):
        raise Http404
    return found
