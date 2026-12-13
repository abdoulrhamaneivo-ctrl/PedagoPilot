"""Scope-aware selectors for the EP-1 reference entities."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import Model, QuerySet
from django.http import Http404

from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
    ModuleEnseignant,
)

if TYPE_CHECKING:
    from apps.accounts.scope import Scope


def select_institutions(scope: Scope) -> QuerySet[Institution]:
    """Return only institutions visible to ``scope``."""
    return Institution.objects.for_scope(scope).filter(est_archive=False)


def select_filieres(scope: Scope) -> QuerySet[Filiere]:
    """Return only study tracks visible to ``scope``."""
    return Filiere.objects.for_scope(scope).filter(est_archive=False)


def select_annees(scope: Scope) -> QuerySet[AnneeAcademique]:
    """Return only academic years represented by visible classes."""
    return AnneeAcademique.objects.for_scope(scope).filter(est_archive=False)


def select_classes(scope: Scope) -> QuerySet[Classe]:
    """Return only classes visible to ``scope``."""
    return Classe.objects.for_scope(scope).filter(est_archive=False)


def get_class(scope: Scope, class_id: UUID) -> Classe:
    """Fetch a class by identifier within scope, returning 404 across scopes."""
    try:
        return select_classes(scope).get(pk=class_id)
    except Classe.DoesNotExist as exc:
        raise Http404 from exc


def select_calendriers_semestre(scope: Scope) -> QuerySet[CalendrierSemestre]:
    """Return semester calendars visible to the supplied server-derived scope."""
    return CalendrierSemestre.objects.for_scope(scope).filter(est_archive=False)


def select_enseignants() -> QuerySet[Enseignant]:
    """Return the global teacher reference catalog for an authorized caller."""
    return Enseignant.objects.filter(est_archive=False)


def select_modules(scope: Scope) -> QuerySet[Module]:
    """Return modules belonging to classes visible to ``scope``."""
    return Module.objects.for_scope(scope).filter(est_archive=False).prefetch_related("enseignants")


def select_module_aliases(scope: Scope) -> QuerySet[ModuleAlias]:
    """Return module aliases only when their associated module is in scope."""
    return ModuleAlias.objects.for_scope(scope).filter(est_archive=False)


def select_module_enseignants(scope: Scope) -> QuerySet[ModuleEnseignant]:
    """Return teacher links for modules visible to ``scope``."""
    return ModuleEnseignant.objects.filter(
        est_archive=False, module_id__in=select_modules(scope).values("pk")
    )


def _get_or_404[ModelT: Model](queryset: QuerySet[ModelT], entity_id: UUID) -> ModelT:
    entity = queryset.filter(pk=entity_id).first()
    if entity is None:
        raise Http404
    return entity


def get_institution(scope: Scope, institution_id: UUID) -> Institution:
    """Fetch an institution in scope, concealing cross-scope identifiers."""
    return _get_or_404(select_institutions(scope), institution_id)


def get_filiere(scope: Scope, filiere_id: UUID) -> Filiere:
    """Fetch a study track in scope, concealing cross-scope identifiers."""
    return _get_or_404(select_filieres(scope), filiere_id)


def get_annee(scope: Scope, year_id: UUID) -> AnneeAcademique:
    """Fetch an academic year in scope, concealing cross-scope identifiers."""
    return _get_or_404(select_annees(scope), year_id)


def get_calendrier_semestre(scope: Scope, calendar_id: UUID) -> CalendrierSemestre:
    """Fetch a semester calendar in scope, returning the same result as absent IDs."""
    return _get_or_404(select_calendriers_semestre(scope), calendar_id)


def get_module(scope: Scope, module_id: UUID) -> Module:
    """Fetch a module in scope, concealing cross-scope identifiers."""
    return _get_or_404(select_modules(scope), module_id)


def get_module_alias(scope: Scope, alias_id: UUID) -> ModuleAlias:
    """Fetch an alias only if its module is visible to ``scope``."""
    return _get_or_404(select_module_aliases(scope), alias_id)


def get_enseignant(teacher_id: UUID) -> Enseignant:
    """Fetch one teacher from the global reference catalog."""
    return _get_or_404(select_enseignants(), teacher_id)
