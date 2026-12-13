"""Transactional use cases for the academic reference catalog."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Model, QuerySet
from django.utils import timezone

from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.audit.services import write_audit_entry
from apps.planning.selectors import lock_class
from apps.progression.models import FinModule
from apps.progression.selectors import select_module_ids_with_declarations
from apps.referentiel.domain import (
    ReferentielConflict,
    ReferentielValidationError,
    clean_aliases,
    clean_optional_text,
    clean_text,
    normalize_text,
    validate_calendar_dates,
    validate_level_semester,
    validate_module_dates,
    validate_positive_minutes,
    validate_semester,
)
from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
)
from apps.referentiel.selectors import (
    select_annees,
    select_calendriers_semestre,
    select_classes,
    select_enseignants,
    select_filieres,
    select_institutions,
    select_module_aliases,
    select_modules,
)

Snapshot = Callable[[Any], dict[str, Any]]


def _admin_scope(actor: Utilisateur) -> Scope:
    """Require an active platform administrator and return its server scope."""
    if not actor.is_active or actor.role != Utilisateur.Role.ADMIN_PLATEFORME:
        raise PolicyViolation("Only an active platform administrator may modify referentials.")
    return build_scope(actor)


def _director_scope(actor: Utilisateur) -> Scope:
    """Require an active director with a scoped class assignment."""
    if not actor.is_active or actor.role != Utilisateur.Role.DIRECTEUR:
        raise PolicyViolation("Only an active director may perform this class-scoped operation.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("A director must have an active class assignment for this action.")
    return scope


def _module_creation_scope(actor: Utilisateur) -> Scope:
    """Allow module creation to Admins and Directors within their class scope."""
    if actor.role == Utilisateur.Role.ADMIN_PLATEFORME:
        return _admin_scope(actor)
    if actor.role == Utilisateur.Role.DIRECTEUR:
        return _director_scope(actor)
    raise PolicyViolation("Only a platform administrator or director may create a module.")


def _require_entity[ModelT: Model](entity: ModelT | None, label: str) -> ModelT:
    if entity is None:
        raise EntityNotFound(f"The requested {label} was not found in your scope.")
    return entity


def _clean_alias_values(values: Iterable[str] | None) -> list[str]:
    if isinstance(values, str):
        raise PolicyViolation("aliases must be a list of text values.")
    try:
        return clean_aliases(values or ())
    except (TypeError, ReferentielValidationError) as exc:
        raise PolicyViolation(str(exc)) from exc


def _clean_required(value: str, *, field_name: str, max_length: int) -> str:
    try:
        return clean_text(value, field_name=field_name, max_length=max_length)
    except ReferentielValidationError as exc:
        raise PolicyViolation(str(exc)) from exc


def _clean_optional(value: str | None, *, field_name: str, max_length: int) -> str:
    try:
        return clean_optional_text(value, field_name=field_name, max_length=max_length)
    except ReferentielValidationError as exc:
        raise PolicyViolation(str(exc)) from exc


def _validation(callback: Callable[[], Any]) -> Any:
    try:
        return callback()
    except ReferentielValidationError as exc:
        raise PolicyViolation(str(exc)) from exc


def _snapshot(instance: Any, *fields: str) -> dict[str, Any]:
    """Build an audit-safe snapshot from explicitly selected fields."""
    result: dict[str, Any] = {}
    for field_name in fields:
        value = getattr(instance, field_name)
        if field_name.endswith("_id") and isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, list):
            value = [item.isoformat() if isinstance(item, date) else item for item in value]
        result[field_name] = value
    return result


def _audit(
    *,
    actor: Utilisateur,
    action: str,
    entity: str,
    entity_id: UUID,
    request_id: str,
    ip: str | None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    write_audit_entry(
        action=action,
        entity=entity,
        entity_id=entity_id,
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )


def _create_idempotently[ModelT: Model](
    *,
    queryset: QuerySet[ModelT],
    candidate: ModelT,
    lookup: dict[str, Any],
    comparable_fields: tuple[str, ...],
    conflict_message: str,
    lock_existing: bool = True,
) -> tuple[ModelT, bool]:
    existing_queryset = queryset.filter(**lookup)
    if lock_existing:
        existing_queryset = existing_queryset.select_for_update()
    existing = existing_queryset.first()
    if existing is not None:
        if all(
            getattr(existing, field) == getattr(candidate, field) for field in comparable_fields
        ):
            return existing, False
        raise ReferentielConflict(conflict_message)

    try:
        with transaction.atomic():
            candidate.save(force_insert=True)
    except IntegrityError as exc:
        raise ReferentielConflict(conflict_message) from exc
    return candidate, True


def _update_fields[ModelT: Model](
    *,
    instance: ModelT,
    changes: dict[str, Any],
    action: str,
    entity: str,
    actor: Utilisateur,
    request_id: str,
    ip: str | None,
    snapshot: Snapshot,
    relation_update: Callable[[], None] | None = None,
    relation_changed: bool = False,
    record_changed_fields: bool = False,
) -> ModelT:
    before = snapshot(instance)
    changed_fields: list[str] = []
    for field_name, value in changes.items():
        if getattr(instance, field_name) != value:
            setattr(instance, field_name, value)
            changed_fields.append(field_name)
    if changed_fields:
        instance.save(update_fields=(*changed_fields, "updated_at"))
    if relation_update is not None:
        relation_update()
    if changed_fields or relation_changed:
        after = snapshot(instance)
        if record_changed_fields:
            changed_names = set(changed_fields)
            if relation_changed:
                changed_names.add("enseignants")
            after["fields_changed"] = sorted(changed_names)
        _audit(
            actor=actor,
            action=action,
            entity=entity,
            entity_id=instance.pk,
            request_id=request_id,
            ip=ip,
            before=before,
            after=after,
        )
    return instance


def _snapshot_institution(entity: Institution) -> dict[str, Any]:
    return _snapshot(entity, "nom", "code", "aliases")


def _snapshot_filiere(entity: Filiere) -> dict[str, Any]:
    return _snapshot(entity, "institution_id", "nom", "code_faculte", "aliases")


def _snapshot_annee(entity: AnneeAcademique) -> dict[str, Any]:
    return _snapshot(entity, "libelle", "date_debut", "date_fin", "est_courante")


def _snapshot_classe(entity: Classe) -> dict[str, Any]:
    return _snapshot(
        entity,
        "filiere_id",
        "niveau",
        "promotion",
        "nom",
        "annee_academique_id",
        "est_active",
        "active_depuis",
        "aliases",
    )


def _snapshot_calendrier(entity: CalendrierSemestre) -> dict[str, Any]:
    return _snapshot(
        entity,
        "classe_id",
        "semestre",
        "date_debut",
        "date_fin",
        "jours_feries",
        "jours_sans_cours",
    )


def _snapshot_enseignant(entity: Enseignant) -> dict[str, Any]:
    """Keep teacher names and aliases out of immutable audit snapshots."""
    return _snapshot(entity, "statut")


def _snapshot_module(entity: Module) -> dict[str, Any]:
    return {
        **_snapshot(
            entity,
            "classe_id",
            "semestre",
            "code",
            "intitule_officiel",
            "intitule_normalise",
            "volume_minutes",
            "date_debut",
            "date_cloture",
            "statut",
        ),
        "enseignants_ids": sorted(
            str(item) for item in entity.enseignants.values_list("pk", flat=True)
        ),
    }


def _snapshot_alias(entity: ModuleAlias) -> dict[str, Any]:
    return _snapshot(entity, "module_id", "texte_normalise", "cree_par_id")


def _normalize_alias_list(values: Iterable[str] | None) -> list[str]:
    return _clean_alias_values(values)


@transaction.atomic
def create_institution(
    *,
    actor: Utilisateur,
    nom: str,
    code: str = "",
    aliases: Iterable[str] | None = None,
    request_id: str,
    ip: str | None = None,
) -> Institution:
    """Create an institution; identical retries return the first created row."""
    scope = _admin_scope(actor)
    name = _clean_required(nom, field_name="nom", max_length=255)
    institution_code = _clean_optional(code, field_name="code", max_length=40)
    clean_alias_list = _normalize_alias_list(aliases)
    existing = next(
        (
            row
            for row in select_institutions(scope).select_for_update()
            if normalize_text(row.nom) == normalize_text(name)
            and normalize_text(row.code) == normalize_text(institution_code)
        ),
        None,
    )
    candidate = Institution(nom=name, code=institution_code, aliases=clean_alias_list)
    if existing is not None:
        if _snapshot_institution(existing) == _snapshot_institution(candidate):
            return existing
        raise ReferentielConflict("An institution with this name and code already exists.")
    institution, created = _create_idempotently(
        queryset=select_institutions(scope),
        candidate=candidate,
        lookup={"nom": name, "code": institution_code},
        comparable_fields=("nom", "code", "aliases"),
        conflict_message="An institution with this name and code already exists.",
    )
    if created:
        _audit(
            actor=actor,
            action="INSTITUTION_CREATED",
            entity="institution",
            entity_id=institution.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_institution(institution),
        )
    return institution


@transaction.atomic
def update_institution(
    *,
    actor: Utilisateur,
    institution_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> Institution:
    """Update institution display metadata without deleting its history."""
    scope = _admin_scope(actor)
    institution = _require_entity(
        select_institutions(scope).select_for_update().filter(pk=institution_id).first(),
        "institution",
    )
    updates: dict[str, Any] = {}
    if "nom" in changes:
        updates["nom"] = _clean_required(changes["nom"], field_name="nom", max_length=255)
    if "code" in changes:
        updates["code"] = _clean_optional(changes["code"], field_name="code", max_length=40)
    if "aliases" in changes:
        updates["aliases"] = _normalize_alias_list(changes["aliases"])
    if set(changes) - {"nom", "code", "aliases"}:
        raise PolicyViolation("Unsupported institution fields were supplied.")
    next_name = updates.get("nom", institution.nom)
    next_code = updates.get("code", institution.code)
    if any(
        row.pk != institution.pk
        and normalize_text(row.nom) == normalize_text(next_name)
        and normalize_text(row.code) == normalize_text(next_code)
        for row in select_institutions(scope)
    ):
        raise ReferentielConflict("An institution with this name and code already exists.")
    return _update_fields(
        instance=institution,
        changes=updates,
        action="INSTITUTION_UPDATED",
        entity="institution",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_institution,
    )


@transaction.atomic
def create_filiere(
    *,
    actor: Utilisateur,
    institution_id: UUID,
    nom: str,
    code_faculte: str = "",
    aliases: Iterable[str] | None = None,
    request_id: str,
    ip: str | None = None,
) -> Filiere:
    """Create a filière under an existing in-scope institution."""
    scope = _admin_scope(actor)
    institution = _require_entity(
        select_institutions(scope).select_for_update().filter(pk=institution_id).first(),
        "institution",
    )
    name = _clean_required(nom, field_name="nom", max_length=255)
    code = _clean_optional(code_faculte, field_name="code_faculte", max_length=40)
    alias_list = _normalize_alias_list(aliases)
    existing = next(
        (
            row
            for row in select_filieres(scope)
            .select_for_update()
            .filter(institution_id=institution.pk)
            if normalize_text(row.nom) == normalize_text(name)
            and normalize_text(row.code_faculte) == normalize_text(code)
        ),
        None,
    )
    candidate = Filiere(
        institution=institution,
        nom=name,
        code_faculte=code,
        aliases=alias_list,
    )
    if existing is not None:
        if _snapshot_filiere(existing) == _snapshot_filiere(candidate):
            return existing
        raise ReferentielConflict("A filière with this name and code already exists.")
    filiere, created = _create_idempotently(
        queryset=select_filieres(scope),
        candidate=candidate,
        lookup={"institution": institution, "nom": name, "code_faculte": code},
        comparable_fields=("institution_id", "nom", "code_faculte", "aliases"),
        conflict_message="A filière with this name and code already exists.",
    )
    if created:
        _audit(
            actor=actor,
            action="FILIERE_CREATED",
            entity="filiere",
            entity_id=filiere.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_filiere(filiere),
        )
    return filiere


@transaction.atomic
def update_filiere(
    *,
    actor: Utilisateur,
    filiere_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> Filiere:
    """Update a filière's metadata and optionally its parent institution."""
    scope = _admin_scope(actor)
    filiere = _require_entity(
        select_filieres(scope).select_for_update().filter(pk=filiere_id).first(),
        "filière",
    )
    updates: dict[str, Any] = {}
    if "institution_id" in changes:
        institution_id = changes["institution_id"]
        updates["institution"] = _require_entity(
            select_institutions(scope).filter(pk=institution_id).first(), "institution"
        )
    if "nom" in changes:
        updates["nom"] = _clean_required(changes["nom"], field_name="nom", max_length=255)
    if "code_faculte" in changes:
        updates["code_faculte"] = _clean_optional(
            changes["code_faculte"], field_name="code_faculte", max_length=40
        )
    if "aliases" in changes:
        updates["aliases"] = _normalize_alias_list(changes["aliases"])
    if set(changes) - {"institution_id", "nom", "code_faculte", "aliases"}:
        raise PolicyViolation("Unsupported filière fields were supplied.")
    before_key = (
        filiere.institution_id,
        normalize_text(filiere.nom),
        normalize_text(filiere.code_faculte),
    )
    after_key = (
        updates.get("institution", filiere.institution).pk,
        normalize_text(updates.get("nom", filiere.nom)),
        normalize_text(updates.get("code_faculte", filiere.code_faculte)),
    )
    if before_key != after_key and any(
        row.pk != filiere.pk
        and normalize_text(row.nom) == after_key[1]
        and normalize_text(row.code_faculte) == after_key[2]
        for row in select_filieres(scope).filter(institution_id=after_key[0])
    ):
        raise ReferentielConflict("A filière with this name and code already exists.")
    return _update_fields(
        instance=filiere,
        changes=updates,
        action="FILIERE_UPDATED",
        entity="filiere",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_filiere,
    )


@transaction.atomic
def create_annee(
    *,
    actor: Utilisateur,
    libelle: str,
    date_debut: date,
    date_fin: date | None,
    est_courante: bool = False,
    request_id: str,
    ip: str | None = None,
) -> AnneeAcademique:
    """Create an academic year, validating its bounds and retry identity."""
    scope = _admin_scope(actor)
    label = _clean_required(libelle, field_name="libelle", max_length=20)
    if not isinstance(est_courante, bool):
        raise PolicyViolation("est_courante must be a boolean value.")
    _validation(
        lambda: validate_calendar_dates(
            academic_start=date_debut,
            academic_end=date_fin,
            date_debut=date_debut,
            date_fin=date_fin,
            jours_feries=(),
        )
    )
    candidate = AnneeAcademique(
        libelle=label,
        date_debut=date_debut,
        date_fin=date_fin,
        est_courante=est_courante,
    )
    year, created = _create_idempotently(
        queryset=select_annees(scope),
        candidate=candidate,
        lookup={"libelle": label},
        comparable_fields=("libelle", "date_debut", "date_fin", "est_courante"),
        conflict_message="An academic year with this label already exists.",
    )
    if created:
        _audit(
            actor=actor,
            action="ACADEMIC_YEAR_CREATED",
            entity="annee_academique",
            entity_id=year.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_annee(year),
        )
    return year


@transaction.atomic
def update_annee(
    *,
    actor: Utilisateur,
    annee_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> AnneeAcademique:
    """Update academic-year labels or dates without fabricating a calendar."""
    scope = _admin_scope(actor)
    year = _require_entity(
        select_annees(scope).select_for_update().filter(pk=annee_id).first(),
        "academic year",
    )
    updates: dict[str, Any] = {}
    allowed = {"libelle", "date_debut", "date_fin", "est_courante"}
    if set(changes) - allowed:
        raise PolicyViolation("Unsupported academic-year fields were supplied.")
    if "libelle" in changes:
        updates["libelle"] = _clean_required(
            changes["libelle"], field_name="libelle", max_length=20
        )
    for field_name in ("date_debut", "date_fin", "est_courante"):
        if field_name in changes:
            updates[field_name] = changes[field_name]
    if "est_courante" in updates and not isinstance(updates["est_courante"], bool):
        raise PolicyViolation("est_courante must be a boolean value.")
    start = updates.get("date_debut", year.date_debut)
    end = updates.get("date_fin", year.date_fin)
    _validation(
        lambda: validate_calendar_dates(
            academic_start=start,
            academic_end=end,
            date_debut=start,
            date_fin=end,
            jours_feries=(),
        )
    )
    for calendar in select_calendriers_semestre(scope).filter(classe__annee_academique=year):
        try:
            validate_calendar_dates(
                academic_start=start,
                academic_end=end,
                date_debut=calendar.date_debut,
                date_fin=calendar.date_fin,
                jours_feries=calendar.jours_feries,
                jours_sans_cours=calendar.jours_sans_cours,
            )
        except ReferentielValidationError as exc:
            raise PolicyViolation(str(exc)) from exc
    if "libelle" in updates:
        duplicate = (
            select_annees(scope).filter(libelle=updates["libelle"]).exclude(pk=year.pk).exists()
        )
        if duplicate:
            raise ReferentielConflict("An academic year with this label already exists.")
    return _update_fields(
        instance=year,
        changes=updates,
        action="ACADEMIC_YEAR_UPDATED",
        entity="annee_academique",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_annee,
    )


@transaction.atomic
def create_classe(
    *,
    actor: Utilisateur,
    filiere_id: UUID,
    annee_academique_id: UUID,
    niveau: str,
    promotion: str,
    nom: str,
    aliases: Iterable[str] | None = None,
    request_id: str,
    ip: str | None = None,
) -> Classe:
    """Create an inactive class whose references are both in administrator scope."""
    scope = _admin_scope(actor)
    filiere = _require_entity(
        select_filieres(scope).select_for_update().filter(pk=filiere_id).first(), "filière"
    )
    year = _require_entity(
        select_annees(scope).select_for_update().filter(pk=annee_academique_id).first(),
        "academic year",
    )
    if niveau not in Classe.Niveau.values:
        raise PolicyViolation("The requested class level is invalid.")
    promotion_value = _clean_required(promotion, field_name="promotion", max_length=40)
    class_name = _clean_required(nom, field_name="nom", max_length=255)
    alias_list = _normalize_alias_list(aliases)
    existing = next(
        (
            row
            for row in select_classes(scope)
            .select_for_update()
            .filter(filiere=filiere, niveau=niveau, annee_academique=year)
            if normalize_text(row.nom) == normalize_text(class_name)
        ),
        None,
    )
    candidate = Classe(
        filiere=filiere,
        niveau=niveau,
        promotion=promotion_value,
        nom=class_name,
        annee_academique=year,
        aliases=alias_list,
        est_active=False,
        active_depuis=None,
    )
    if existing is not None:
        if _snapshot_classe(existing) == _snapshot_classe(candidate):
            return existing
        raise ReferentielConflict("A class with this name already exists for the academic year.")
    classe, created = _create_idempotently(
        queryset=select_classes(scope),
        candidate=candidate,
        lookup={
            "filiere": filiere,
            "niveau": niveau,
            "nom": class_name,
            "annee_academique": year,
        },
        comparable_fields=(
            "filiere_id",
            "niveau",
            "promotion",
            "nom",
            "annee_academique_id",
            "est_active",
            "active_depuis",
            "aliases",
        ),
        conflict_message="A class with this name already exists for the academic year.",
    )
    if created:
        _audit(
            actor=actor,
            action="CLASS_CREATED",
            entity="classe",
            entity_id=classe.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_classe(classe),
        )
    return classe


@transaction.atomic
def update_classe(
    *,
    actor: Utilisateur,
    classe_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> Classe:
    """Update class metadata, leaving activation to its dedicated use case."""
    scope = _admin_scope(actor)
    classe = _require_entity(
        select_classes(scope).select_for_update().filter(pk=classe_id).first(), "class"
    )
    allowed = {"filiere_id", "annee_academique_id", "niveau", "promotion", "nom", "aliases"}
    if set(changes) - allowed:
        raise PolicyViolation("Unsupported class fields were supplied.")
    updates: dict[str, Any] = {}
    if "filiere_id" in changes:
        updates["filiere"] = _require_entity(
            select_filieres(scope).filter(pk=changes["filiere_id"]).first(), "filière"
        )
    if "annee_academique_id" in changes:
        updates["annee_academique"] = _require_entity(
            select_annees(scope).filter(pk=changes["annee_academique_id"]).first(),
            "academic year",
        )
    if "niveau" in changes:
        if changes["niveau"] not in Classe.Niveau.values:
            raise PolicyViolation("The requested class level is invalid.")
        updates["niveau"] = changes["niveau"]
    if "promotion" in changes:
        updates["promotion"] = _clean_required(
            changes["promotion"], field_name="promotion", max_length=40
        )
    if "nom" in changes:
        updates["nom"] = _clean_required(changes["nom"], field_name="nom", max_length=255)
    if "aliases" in changes:
        updates["aliases"] = _normalize_alias_list(changes["aliases"])
    next_filiere = updates.get("filiere", classe.filiere)
    next_year = updates.get("annee_academique", classe.annee_academique)
    next_name = updates.get("nom", classe.nom)
    next_level = updates.get("niveau", classe.niveau)
    for module in select_modules(scope).filter(classe=classe):
        try:
            validate_level_semester(
                niveau=next_level,
                semestre=module.semestre,
            )
        except ReferentielValidationError as exc:
            raise PolicyViolation(str(exc)) from exc
    for calendar in select_calendriers_semestre(scope).filter(classe=classe):
        try:
            validate_calendar_dates(
                academic_start=next_year.date_debut,
                academic_end=next_year.date_fin,
                date_debut=calendar.date_debut,
                date_fin=calendar.date_fin,
                jours_feries=calendar.jours_feries,
            )
        except ReferentielValidationError as exc:
            raise PolicyViolation(str(exc)) from exc
    if (next_filiere.pk, next_level, normalize_text(next_name), next_year.pk) != (
        classe.filiere_id,
        classe.niveau,
        normalize_text(classe.nom),
        classe.annee_academique_id,
    ) and any(
        row.pk != classe.pk and normalize_text(row.nom) == normalize_text(next_name)
        for row in select_classes(scope).filter(
            filiere=next_filiere,
            niveau=next_level,
            annee_academique=next_year,
        )
    ):
        raise ReferentielConflict("A class with this name already exists for the academic year.")
    return _update_fields(
        instance=classe,
        changes=updates,
        action="CLASS_UPDATED",
        entity="classe",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_classe,
    )


@transaction.atomic
def set_class_active(
    *,
    actor: Utilisateur,
    class_id: UUID,
    est_active: bool,
    active_depuis: date | None = None,
    request_id: str,
    ip: str | None = None,
) -> Classe:
    """Activate or deactivate a class; activation date defaults to today."""
    scope = _admin_scope(actor)
    classe = _require_entity(
        select_classes(scope).select_for_update().filter(pk=class_id).first(), "class"
    )
    if not isinstance(est_active, bool):
        raise PolicyViolation("Class activation must be a boolean value.")
    if not est_active and active_depuis is not None:
        raise PolicyViolation("A deactivated class cannot have an activation date.")
    activation_date = (
        active_depuis or (classe.active_depuis if classe.est_active else timezone.localdate())
        if est_active
        else None
    )
    if est_active and activation_date is not None and activation_date > timezone.localdate():
        raise PolicyViolation("A class cannot be activated from a future date.")
    if classe.est_active == est_active and classe.active_depuis == activation_date:
        return classe
    before = _snapshot_classe(classe)
    classe.est_active = est_active
    classe.active_depuis = activation_date
    classe.save(update_fields=("est_active", "active_depuis", "updated_at"))
    _audit(
        actor=actor,
        action="CLASS_ACTIVATED" if est_active else "CLASS_DEACTIVATED",
        entity="classe",
        entity_id=classe.pk,
        request_id=request_id,
        ip=ip,
        before=before,
        after=_snapshot_classe(classe),
    )
    return classe


@transaction.atomic
def create_calendrier_semestre(
    *,
    actor: Utilisateur,
    class_id: UUID,
    semestre: int,
    date_debut: date,
    jours_feries: Iterable[date] = (),
    jours_sans_cours: Iterable[date] = (),
    request_id: str,
    ip: str | None = None,
) -> CalendrierSemestre:
    """Create a class semester calendar inside the academic-year bounds."""
    scope = _admin_scope(actor)
    classe = _require_entity(
        select_classes(scope).select_for_update().filter(pk=class_id).first(), "class"
    )
    _validation(lambda: validate_semester(semestre))
    _validation(lambda: validate_level_semester(niveau=classe.niveau, semestre=semestre))
    holidays = _validation(
        lambda: validate_calendar_dates(
            academic_start=classe.annee_academique.date_debut,
            academic_end=classe.annee_academique.date_fin,
            date_debut=date_debut,
            date_fin=None,
            jours_feries=jours_feries,
            jours_sans_cours=jours_sans_cours,
        )
    )
    candidate = CalendrierSemestre(
        classe=classe,
        semestre=semestre,
        date_debut=date_debut,
        date_fin=None,
        jours_feries=holidays,
        jours_sans_cours=sorted(set(jours_sans_cours)),
    )
    calendar, created = _create_idempotently(
        queryset=select_calendriers_semestre(scope),
        candidate=candidate,
        lookup={"classe": classe, "semestre": semestre},
        comparable_fields=(
            "classe_id",
            "semestre",
            "date_debut",
            "date_fin",
            "jours_feries",
            "jours_sans_cours",
        ),
        conflict_message="A semester calendar already exists for this class and semester.",
    )
    if created:
        _audit(
            actor=actor,
            action="SEMESTER_CALENDAR_CREATED",
            entity="calendrier_semestre",
            entity_id=calendar.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_calendrier(calendar),
        )
    return calendar


@transaction.atomic
def update_calendrier_semestre(
    *,
    actor: Utilisateur,
    calendrier_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> CalendrierSemestre:
    """Update dates/holidays in an in-scope semester calendar."""
    scope = _admin_scope(actor)
    calendar = _require_entity(
        select_calendriers_semestre(scope).select_for_update().filter(pk=calendrier_id).first(),
        "semester calendar",
    )
    if calendar.date_fin is not None:
        raise ReferentielConflict("A closed semester calendar cannot be edited.")
    allowed = {
        "class_id",
        "semestre",
        "date_debut",
        "jours_feries",
        "jours_sans_cours",
    }
    if set(changes) - allowed:
        raise PolicyViolation("Unsupported semester-calendar fields were supplied.")
    updates: dict[str, Any] = {}
    if "class_id" in changes:
        updates["classe"] = _require_entity(
            select_classes(scope).filter(pk=changes["class_id"]).first(), "class"
        )
    if "semestre" in changes:
        updates["semestre"] = _validation(lambda: validate_semester(changes["semestre"]))
    if "date_debut" in changes:
        updates["date_debut"] = changes["date_debut"]
    if "jours_feries" in changes:
        updates["jours_feries"] = list(changes["jours_feries"])
    if "jours_sans_cours" in changes:
        updates["jours_sans_cours"] = list(changes["jours_sans_cours"])
    next_class = updates.get("classe", calendar.classe)
    next_semester = updates.get("semestre", calendar.semestre)
    _validation(lambda: validate_level_semester(niveau=next_class.niveau, semestre=next_semester))
    next_start = updates.get("date_debut", calendar.date_debut)
    next_end = calendar.date_fin
    next_holidays = updates.get("jours_feries", calendar.jours_feries)
    next_no_class_days = updates.get("jours_sans_cours", calendar.jours_sans_cours)
    _validation(
        lambda: validate_calendar_dates(
            academic_start=next_class.annee_academique.date_debut,
            academic_end=next_class.annee_academique.date_fin,
            date_debut=next_start,
            date_fin=next_end,
            jours_feries=next_holidays,
            jours_sans_cours=next_no_class_days,
        )
    )
    duplicate = (
        select_calendriers_semestre(scope)
        .filter(classe=next_class, semestre=next_semester)
        .exclude(pk=calendar.pk)
        .exists()
    )
    if duplicate:
        raise ReferentielConflict("A semester calendar already exists for this class and semester.")
    return _update_fields(
        instance=calendar,
        changes=updates,
        action="SEMESTER_CALENDAR_UPDATED",
        entity="calendrier_semestre",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_calendrier,
    )


@transaction.atomic
def close_calendrier_semestre(
    *,
    actor: Utilisateur,
    calendrier_id: UUID,
    request_id: str,
    ip: str | None = None,
) -> CalendrierSemestre:
    """Close an open semester on the business-local date and audit the action."""
    scope = _admin_scope(actor)
    calendar = _require_entity(
        select_calendriers_semestre(scope).select_for_update().filter(pk=calendrier_id).first(),
        "semester calendar",
    )
    if calendar.date_fin is not None:
        raise ReferentielConflict("This semester is already closed.")
    closure_date = timezone.localdate()
    _validation(
        lambda: validate_calendar_dates(
            academic_start=calendar.classe.annee_academique.date_debut,
            academic_end=calendar.classe.annee_academique.date_fin,
            date_debut=calendar.date_debut,
            date_fin=closure_date,
            jours_feries=calendar.jours_feries,
            jours_sans_cours=calendar.jours_sans_cours,
        )
    )
    return _update_fields(
        instance=calendar,
        changes={"date_fin": closure_date},
        action="SEMESTER_CALENDAR_CLOSED",
        entity="calendrier_semestre",
        actor=actor,
        request_id=request_id,
        ip=ip,
        snapshot=_snapshot_calendrier,
    )


def _clean_teacher_fields(
    *,
    titre: str | None,
    nom_complet: str,
    aliases: Iterable[str] | None,
    statut: str,
) -> dict[str, Any]:
    title = _clean_optional(titre, field_name="titre", max_length=80)
    name = _clean_required(nom_complet, field_name="nom_complet", max_length=255)
    normalized_name = normalize_text(name)
    if not normalized_name:
        raise PolicyViolation("nom_complet must not be blank.")
    if statut not in Enseignant.Statut.values:
        raise PolicyViolation("The requested teacher status is invalid.")
    return {
        "titre": title,
        "nom_complet": name,
        "nom_normalise": normalized_name,
        "aliases": _normalize_alias_list(aliases),
        "statut": statut,
    }


@transaction.atomic
def create_enseignant(
    *,
    actor: Utilisateur,
    nom_complet: str,
    titre: str = "",
    aliases: Iterable[str] | None = None,
    statut: str = Enseignant.Statut.CONFIRME,
    request_id: str,
    ip: str | None = None,
) -> Enseignant:
    """Create a confirmed or administrator-reviewed teacher record."""
    _admin_scope(actor)
    values = _clean_teacher_fields(
        titre=titre,
        nom_complet=nom_complet,
        aliases=aliases,
        statut=statut,
    )
    candidate = Enseignant(**values)
    existing = next(
        (
            row
            for row in select_enseignants().select_for_update()
            if row.nom_normalise == values["nom_normalise"]
        ),
        None,
    )
    if existing is not None:
        comparable_fields = ("titre", "nom_complet", "nom_normalise", "aliases", "statut")
        if all(
            getattr(existing, field_name) == getattr(candidate, field_name)
            for field_name in comparable_fields
        ):
            return existing
        raise ReferentielConflict(
            "A teacher with this normalized name already exists; review it manually."
        )
    teacher, created = _create_idempotently(
        queryset=select_enseignants(),
        candidate=candidate,
        lookup={
            "titre": values["titre"],
            "nom_complet": values["nom_complet"],
            "nom_normalise": values["nom_normalise"],
        },
        comparable_fields=("titre", "nom_complet", "nom_normalise", "aliases", "statut"),
        conflict_message="A teacher with this normalized name already exists; review it manually.",
    )
    if created:
        _audit(
            actor=actor,
            action="TEACHER_CREATED",
            entity="enseignant",
            entity_id=teacher.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_enseignant(teacher),
        )
    return teacher


@transaction.atomic
def create_teacher_candidate(
    *,
    actor: Utilisateur,
    nom_complet: str,
    titre: str = "",
    aliases: Iterable[str] | None = None,
    request_id: str,
    ip: str | None = None,
) -> None:
    """Accept an unconfirmed teacher suggestion without probing the admin catalog."""
    _director_scope(actor)
    values = _clean_teacher_fields(
        titre=titre,
        nom_complet=nom_complet,
        aliases=aliases,
        statut=Enseignant.Statut.A_CONFIRMER,
    )
    candidate = Enseignant(**values)
    try:
        with transaction.atomic():
            candidate.save(force_insert=True)
    except IntegrityError:
        # A normalized-name collision has the same generic response as a new
        # suggestion. The director cannot learn whether the catalog has a match.
        return None
    _audit(
        actor=actor,
        action="TEACHER_CANDIDATE_CREATED",
        entity="enseignant",
        entity_id=candidate.pk,
        request_id=request_id,
        ip=ip,
        after=_snapshot_enseignant(candidate),
    )
    return None


@transaction.atomic
def update_enseignant(
    *,
    actor: Utilisateur,
    enseignant_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> Enseignant:
    """Update or confirm a teacher from the administrator's catalog."""
    _admin_scope(actor)
    teacher = _require_entity(
        select_enseignants().select_for_update().filter(pk=enseignant_id).first(), "teacher"
    )
    allowed = {"titre", "nom_complet", "aliases", "statut"}
    if set(changes) - allowed:
        raise PolicyViolation("Unsupported teacher fields were supplied.")
    updates: dict[str, Any] = {}
    next_title = changes.get("titre", teacher.titre)
    next_name = changes.get("nom_complet", teacher.nom_complet)
    next_aliases = changes.get("aliases", teacher.aliases)
    next_status = changes.get("statut", teacher.statut)
    values = _clean_teacher_fields(
        titre=next_title,
        nom_complet=next_name,
        aliases=next_aliases,
        statut=next_status,
    )
    for field_name, value in values.items():
        if field_name == "statut" and actor.role != Utilisateur.Role.ADMIN_PLATEFORME:
            raise PolicyViolation("Only an administrator may confirm a teacher.")
        if field_name in changes or field_name == "nom_normalise":
            updates[field_name] = value
    new_name_normalized = values["nom_normalise"]
    if (
        new_name_normalized != teacher.nom_normalise
        and select_enseignants()
        .filter(nom_normalise=new_name_normalized)
        .exclude(pk=teacher.pk)
        .exists()
    ):
        raise ReferentielConflict("A teacher with this normalized name already exists.")
    try:
        return _update_fields(
            instance=teacher,
            changes=updates,
            action="TEACHER_UPDATED",
            entity="enseignant",
            actor=actor,
            request_id=request_id,
            ip=ip,
            snapshot=_snapshot_enseignant,
            record_changed_fields=True,
        )
    except IntegrityError as exc:
        raise ReferentielConflict("A teacher with this normalized name already exists.") from exc


def _resolve_teachers(teacher_ids: Iterable[UUID]) -> list[Enseignant]:
    identifiers = list(dict.fromkeys(teacher_ids))
    if not identifiers:
        return []
    teachers = list(select_enseignants().filter(pk__in=identifiers).order_by("nom_normalise", "id"))
    if len(teachers) != len(identifiers):
        raise EntityNotFound("One or more requested teachers were not found.")
    return teachers


@transaction.atomic
def create_module(
    *,
    actor: Utilisateur,
    class_id: UUID,
    semestre: int,
    intitule_officiel: str,
    volume_minutes: int,
    code: str = "",
    enseignant_ids: Iterable[UUID] = (),
    date_debut: date | None = None,
    date_cloture: date | None = None,
    request_id: str,
    ip: str | None = None,
) -> Module:
    """Create a module with an official positive volume in the actor's authorized scope."""
    scope = _module_creation_scope(actor)
    # Lock the base class row before checking for an existing module. Scoped
    # Director querysets use DISTINCT across class/filière/institution joins;
    # PostgreSQL rejects SELECT FOR UPDATE on those querysets. The class lock
    # also serializes module creation for this class, so the subsequent scoped
    # checks and idempotent lookup do not need to lock the joined queryset.
    classe = _require_entity(
        Classe.unscoped.select_for_update(of=("self",))
        .filter(pk=class_id, est_archive=False)
        .first(),
        "class",
    )
    if not select_classes(scope).filter(pk=classe.pk).exists():
        raise EntityNotFound("The requested class was not found in your scope.")
    _validation(lambda: validate_level_semester(niveau=classe.niveau, semestre=semestre))
    _validation(lambda: validate_positive_minutes(volume_minutes))
    _validation(lambda: validate_module_dates(date_debut=date_debut, date_cloture=date_cloture))
    title = _clean_required(intitule_officiel, field_name="intitule_officiel", max_length=255)
    normalized_title = normalize_text(title)
    module_code = _clean_optional(code, field_name="code", max_length=40)
    teachers = _resolve_teachers(enseignant_ids)
    candidate = Module(
        classe=classe,
        semestre=semestre,
        code=module_code,
        intitule_officiel=title,
        intitule_normalise=normalized_title,
        volume_minutes=volume_minutes,
        statut=Module.Statut.NON_COMMENCE,
        date_debut=date_debut,
        date_cloture=date_cloture,
    )
    existing = (
        select_modules(scope)
        .filter(
            classe=classe,
            semestre=semestre,
            intitule_normalise=normalized_title,
        )
        .first()
    )
    if existing is not None:
        same = all(
            getattr(existing, field) == getattr(candidate, field)
            for field in (
                "classe_id",
                "semestre",
                "code",
                "intitule_officiel",
                "intitule_normalise",
                "volume_minutes",
                "date_debut",
                "date_cloture",
                "statut",
            )
        ) and set(existing.enseignants.values_list("pk", flat=True)) == {
            item.pk for item in teachers
        }
        if same:
            return existing
        raise ReferentielConflict(
            "A module with this normalized title already exists for this class and semester."
        )
    module, created = _create_idempotently(
        queryset=select_modules(scope),
        candidate=candidate,
        lookup={
            "classe": classe,
            "semestre": semestre,
            "intitule_normalise": normalized_title,
        },
        comparable_fields=(
            "classe_id",
            "semestre",
            "code",
            "intitule_officiel",
            "intitule_normalise",
            "volume_minutes",
            "date_debut",
            "date_cloture",
            "statut",
        ),
        conflict_message=(
            "A module with this title or code already exists for this class and semester."
        ),
        lock_existing=False,
    )
    if created:
        module.enseignants.set(teachers)
        _audit(
            actor=actor,
            action="MODULE_CREATED",
            entity="module",
            entity_id=module.pk,
            request_id=request_id,
            ip=ip,
            after=_snapshot_module(module),
        )
    return module


@transaction.atomic
def update_module(
    *,
    actor: Utilisateur,
    module_id: UUID,
    request_id: str,
    ip: str | None = None,
    **changes: Any,
) -> Module:
    """Update mutable module reference fields and its teacher associations."""
    scope = _admin_scope(actor)
    allowed = {
        "class_id",
        "semestre",
        "intitule_officiel",
        "volume_minutes",
        "code",
        "enseignant_ids",
        "date_debut",
        "date_cloture",
    }
    if set(changes) - allowed:
        raise PolicyViolation("Unsupported module fields were supplied.")
    module_snapshot = _require_entity(select_modules(scope).filter(pk=module_id).first(), "module")
    target_class = module_snapshot.classe
    if "class_id" in changes:
        target_class = _require_entity(
            select_classes(scope).filter(pk=changes["class_id"]).first(), "class"
        )
    for class_id in sorted({module_snapshot.classe_id, target_class.pk}, key=str):
        lock_class(scope, class_id)
    module = _require_entity(
        select_modules(scope).filter(pk=module_snapshot.pk).first(),
        "module",
    )
    module = Module.unscoped.select_for_update(of=("self",)).get(pk=module.pk)
    if module.classe_id != module_snapshot.classe_id:
        raise ReferentielConflict("The module class changed while its update was being prepared.")
    updates: dict[str, Any] = {}
    next_class = module.classe
    if "class_id" in changes:
        next_class = _require_entity(
            select_classes(scope).filter(pk=changes["class_id"]).first(), "class"
        )
        updates["classe"] = next_class
    next_semester = changes.get("semestre", module.semestre)
    _validation(lambda: validate_level_semester(niveau=next_class.niveau, semestre=next_semester))
    if "semestre" in changes:
        updates["semestre"] = next_semester
    if "intitule_officiel" in changes:
        title = _clean_required(
            changes["intitule_officiel"], field_name="intitule_officiel", max_length=255
        )
        updates["intitule_officiel"] = title
        updates["intitule_normalise"] = normalize_text(title)
    if "volume_minutes" in changes:
        updates["volume_minutes"] = _validation(
            lambda: validate_positive_minutes(changes["volume_minutes"])
        )
        if updates["volume_minutes"] != module.volume_minutes:
            has_declarations = select_module_ids_with_declarations(scope, {module.pk})
            has_fin_events = FinModule.objects.for_scope(scope).filter(module_id=module.pk).exists()
            if has_declarations or has_fin_events:
                raise ReferentielConflict(
                    "The module volume cannot change after a declaration or finish event exists."
                )
    if "code" in changes:
        updates["code"] = _clean_optional(changes["code"], field_name="code", max_length=40)
    if "date_debut" in changes:
        updates["date_debut"] = changes["date_debut"]
    if "date_cloture" in changes:
        updates["date_cloture"] = changes["date_cloture"]
    _validation(
        lambda: validate_module_dates(
            date_debut=updates.get("date_debut", module.date_debut),
            date_cloture=updates.get("date_cloture", module.date_cloture),
        )
    )
    next_title_normalized = updates.get("intitule_normalise", module.intitule_normalise)
    next_code = updates.get("code", module.code)
    duplicate_title = (
        select_modules(scope)
        .filter(
            classe=next_class,
            semestre=next_semester,
            intitule_normalise=next_title_normalized,
        )
        .exclude(pk=module.pk)
        .exists()
    )
    duplicate_code = (
        bool(next_code)
        and select_modules(scope)
        .filter(
            classe=next_class,
            semestre=next_semester,
            code=next_code,
        )
        .exclude(pk=module.pk)
        .exists()
    )
    if duplicate_title or duplicate_code:
        raise ReferentielConflict(
            "A module with this title or code already exists for this class and semester."
        )
    relation_update: Callable[[], None] | None = None
    relation_changed = False
    if "enseignant_ids" in changes:
        teachers = _resolve_teachers(changes["enseignant_ids"])
        teacher_ids = {teacher.pk for teacher in teachers}
        current_ids = set(module.enseignants.values_list("pk", flat=True))
        relation_changed = current_ids != teacher_ids

        def update_teacher_relation() -> None:
            module.enseignants.set(teachers)

        relation_update = update_teacher_relation
    try:
        return _update_fields(
            instance=module,
            changes=updates,
            action="MODULE_UPDATED",
            entity="module",
            actor=actor,
            request_id=request_id,
            ip=ip,
            snapshot=_snapshot_module,
            relation_update=relation_update,
            relation_changed=relation_changed,
        )
    except IntegrityError as exc:
        raise ReferentielConflict(
            "The module update conflicts with an existing reference."
        ) from exc


@transaction.atomic
def create_module_alias(
    *,
    actor: Utilisateur,
    module_id: UUID,
    texte: str,
    request_id: str,
    ip: str | None = None,
) -> ModuleAlias:
    """Record a human-validated normalized alias for an in-scope module."""
    scope = _admin_scope(actor)
    module = _require_entity(
        select_modules(scope).select_for_update().filter(pk=module_id).first(), "module"
    )
    clean_text_value = _clean_required(texte, field_name="alias", max_length=255)
    normalized = normalize_text(clean_text_value)
    if not normalized:
        raise PolicyViolation("The normalized alias must not be blank.")
    existing = (
        select_module_aliases(scope)
        .select_for_update()
        .filter(
            module=module,
            texte_normalise=normalized,
        )
        .first()
    )
    if existing is not None:
        return existing
    alias = ModuleAlias(module=module, texte_normalise=normalized, cree_par=actor)
    try:
        with transaction.atomic():
            alias.save(force_insert=True)
    except IntegrityError as exc:
        duplicate = (
            select_module_aliases(scope)
            .filter(
                module=module,
                texte_normalise=normalized,
            )
            .first()
        )
        if duplicate is not None:
            return duplicate
        raise ReferentielConflict("This alias conflicts with an existing alias.") from exc
    _audit(
        actor=actor,
        action="MODULE_ALIAS_CREATED",
        entity="module_alias",
        entity_id=alias.pk,
        request_id=request_id,
        ip=ip,
        after=_snapshot_alias(alias),
    )
    return alias


@transaction.atomic
def create_module_alias_from_import_review(
    *,
    actor: Utilisateur,
    module_id: UUID,
    texte: str,
    request_id: str,
    ip: str | None = None,
) -> ModuleAlias:
    """Create an alias only after a scoped Director/Delegate import decision."""
    if not actor.is_active or actor.role not in {
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.DELEGUE,
    }:
        raise PolicyViolation("Only an active director or delegate may confirm an import alias.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("An active assignment is required to confirm an import alias.")
    visible_module = _require_entity(select_modules(scope).filter(pk=module_id).first(), "module")
    classe = lock_class(scope, visible_module.classe_id)
    if not classe.est_active:
        raise PolicyViolation("Aliases cannot be added to a module in an inactive class.")
    module = _require_entity(
        Module.unscoped.select_for_update(of=("self",))
        .select_related("classe")
        .filter(pk=module_id, classe_id=classe.pk)
        .first(),
        "module",
    )
    # `select_modules(scope)` is DISTINCT because the scope traverses related
    # rows; PostgreSQL cannot combine DISTINCT with FOR UPDATE. Recheck the
    # locked row through the scoped selector without requesting another lock.
    if not select_modules(scope).filter(pk=module.pk, classe_id=classe.pk).exists():
        raise EntityNotFound("The requested module was not found in your scope.")
    if actor.role == Utilisateur.Role.DELEGUE and module.classe_id not in scope.classe_ids:
        raise EntityNotFound("The requested module was not found in your scope.")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
        raise PolicyViolation("A valid request identifier is required for the alias audit.")
    clean_text_value = _clean_required(texte, field_name="alias", max_length=255)
    normalized = normalize_text(clean_text_value)
    if not normalized:
        raise PolicyViolation("The normalized alias must not be blank.")
    existing = (
        ModuleAlias.unscoped.select_for_update(of=("self",))
        .filter(
            module=module,
            texte_normalise=normalized,
        )
        .first()
    )
    if existing is not None:
        if not select_module_aliases(scope).filter(pk=existing.pk).exists():
            raise EntityNotFound("The requested alias was not found in your scope.")
        return existing
    alias = ModuleAlias(module=module, texte_normalise=normalized, cree_par=actor)
    try:
        with transaction.atomic():
            alias.save(force_insert=True)
    except IntegrityError as exc:
        duplicate = (
            select_module_aliases(scope).filter(module=module, texte_normalise=normalized).first()
        )
        if duplicate is not None:
            return duplicate
        raise ReferentielConflict("This alias conflicts with an existing alias.") from exc
    _audit(
        actor=actor,
        action="MODULE_ALIAS_CREATED_FROM_IMPORT_REVIEW",
        entity="module_alias",
        entity_id=alias.pk,
        request_id=request_id,
        ip=ip,
        after=_snapshot_alias(alias),
    )
    return alias
