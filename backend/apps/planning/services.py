"""Transactional use cases for weekly programmes and their revisions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.alerts.services import notifier_conflit_revision_resolu
from apps.audit.services import write_audit_entry
from apps.planning.domain import (
    PlanningConflict,
    PlanningValidationError,
    SessionInput,
    diff_sessions,
    normalize_sessions,
    session_diff_key,
    session_payload,
    touched_old_sessions,
    validate_week,
)
from apps.planning.models import (
    ProgrammationHebdo,
    ProgrammationVersion,
    Seance,
    SeanceVersion,
)
from apps.planning.selectors import (
    get_programmation,
    get_programmation_version,
    get_version_courante,
    get_version_occurrences,
    lock_annee,
    lock_class,
    lock_programmation,
    lock_programmation_for_week,
    lock_programmation_version,
    lock_seance_identities,
    select_occurrences,
    select_programmation_versions,
)
from apps.progression.services import (
    alerter_fin_module_annoncee,
    reouvrir_modules_auto,
)
from apps.referentiel.models import AnneeAcademique, Classe
from apps.referentiel.selectors import (
    get_class,
    get_enseignant,
    select_modules,
)


class DeclaredSessionChecker(Protocol):
    """EP-5 read port; callers lock each stable identity in this same transaction first.

    The declaration writer must lock the same ``Seance`` row before appending a
    declaration so a timetable confirmation cannot race the declaration check.
    ``None`` means the state is unknown and therefore requires director review.
    """

    def has_signed_declaration(self, session_id: UUID) -> bool | None: ...


DeclarationCheck = DeclaredSessionChecker | Callable[[UUID], bool | None]


def _actor_scope(actor: Utilisateur, *, allowed_roles: set[str] | None = None) -> Scope:
    if not actor.is_active:
        raise PolicyViolation("An active actor is required for this operation.")
    scope = build_scope(actor)
    if allowed_roles is not None and scope.role not in allowed_roles:
        raise PolicyViolation("The actor's role cannot perform this operation.")
    if not scope.has_access:
        raise PolicyViolation("The actor has no active assignment for this operation.")
    return scope


def _request_values(request_id: str, ip: str | None) -> tuple[str, str | None]:
    if not isinstance(request_id, str) or not request_id.strip():
        raise PlanningValidationError("request_id is required for an audited operation.")
    return request_id, ip


def _parse_date(value: date | str, field_name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise PlanningValidationError(f"{field_name} must be an ISO date.") from exc
    raise PlanningValidationError(f"{field_name} must be a date.")


def _lock_class_year(
    scope: Scope,
    class_id: UUID,
    year_id: UUID,
) -> tuple[Classe, AnneeAcademique]:
    class_entity = lock_class(scope, class_id)
    year = lock_annee(scope, year_id)
    return class_entity, year


def _serialize_session(session: SessionInput) -> dict[str, Any]:
    return {
        "date": session.date.isoformat(),
        "heure_debut": session.heure_debut.isoformat(timespec="minutes"),
        "heure_fin": session.heure_fin.isoformat(timespec="minutes"),
        "module_id": str(session.module_id) if session.module_id else None,
        "intitule_source": session.intitule_source,
        "match_methode": session.match_methode,
        "match_confiance": (
            float(session.match_confiance) if session.match_confiance is not None else None
        ),
        "enseignant_id": str(session.enseignant_id) if session.enseignant_id else None,
        "enseignant_source": session.enseignant_source,
        "type_seance": session.type_seance,
        "origine_seance_id": (
            str(session.origine_seance_id) if session.origine_seance_id else None
        ),
        "statut_suivi": session.statut_suivi,
        "fin_module_annoncee": session.fin_module_annoncee,
    }


def _payload_hash(
    *,
    class_id: UUID,
    year_id: UUID,
    week_number: int,
    date_start: date,
    date_end: date,
    sessions: tuple[SessionInput, ...],
) -> str:
    payload = {
        "classe_id": str(class_id),
        "annee_academique_id": str(year_id),
        "numero_semaine": week_number,
        "date_debut": date_start.isoformat(),
        "date_fin": date_end.isoformat(),
        "seances": [_serialize_session(session) for session in sessions],
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _check_declared(checker: DeclarationCheck | None, session_id: UUID) -> bool | None:
    try:
        if checker is None:
            # EP-5 declarations attach to the stable Seance identity, not one
            # immutable version occurrence. Read that source of truth when no
            # test/adapter checker is injected.
            from apps.suivi.models import Declaration

            result = Declaration.unscoped.filter(seance_id=session_id).exists()
        else:
            method = getattr(checker, "has_signed_declaration", None)
            result = (
                method(session_id)
                if callable(method)
                else checker(session_id)  # type: ignore[operator]
            )
    except Exception:
        # An unavailable EP-5 dependency is unknown, never evidence of no signature.
        return None
    if result is True or result is False or result is None:
        return result
    return None


def _check_occurrences(
    *,
    scope: Scope,
    checker: DeclarationCheck | None,
    occurrences: Iterable[SeanceVersion],
) -> dict[UUID, bool | None]:
    """Lock stable identities, then check their declaration state in this transaction."""
    rows = tuple(occurrences)
    session_ids = tuple(sorted({row.seance_id for row in rows}, key=str))
    locked = tuple(lock_seance_identities(scope, session_ids))
    if len(locked) != len(session_ids):
        raise PlanningConflict("One or more session identities could not be locked.")
    return {
        row.pk: _check_declared(checker, row.seance_id)
        for row in rows
    }


def _completed_session_ids(session_ids: Iterable[UUID]) -> set[UUID]:
    """Return session identities whose current signed status records work as done."""
    from apps.suivi.models import Declaration

    ids = tuple(set(session_ids))
    if not ids:
        return set()
    return set(
        Declaration.unscoped.filter(
            seance_id__in=ids,
            est_courante=True,
            statut__in=(Declaration.Statut.EFFECTUE, Declaration.Statut.PARTIEL),
        ).values_list("seance_id", flat=True)
    )


def _reject_completed_session_changes(occurrences: Iterable[SeanceVersion]) -> None:
    """Prevent edits to completed work, including stale drafts validated later."""
    completed_ids = _completed_session_ids(item.seance_id for item in occurrences)
    if completed_ids:
        raise PlanningConflict(
            "A completed or partially completed session "
            "cannot be changed in a timetable revision."
        )


def _diff_uuid_list(diff_json: Mapping[str, Any], key: str) -> tuple[UUID, ...]:
    raw_values = diff_json.get(key, [])
    if not isinstance(raw_values, list):
        raise PlanningConflict("The revision occurrence record is invalid.")
    try:
        values = tuple(UUID(str(value)) for value in raw_values)
    except (TypeError, ValueError) as exc:
        raise PlanningConflict("The revision occurrence record is invalid.") from exc
    if len(values) != len(set(values)):
        raise PlanningConflict("The revision occurrence record contains duplicates.")
    return values


def _newly_added_module_ids(
    *,
    scope: Scope,
    version: ProgrammationVersion,
) -> tuple[UUID, ...]:
    """Resolve module IDs for added rows in the version being made official."""
    raw_diff = version.diff_json.get("diff")
    if not isinstance(raw_diff, Mapping):
        raise PlanningConflict("The programme version diff is invalid.")
    raw_added = raw_diff.get("ajoutees", [])
    if not isinstance(raw_added, list):
        raise PlanningConflict("The programme version additions are invalid.")
    added_keys: set[tuple[str, str, str, str]] = set()
    for item in raw_added:
        if not isinstance(item, Mapping):
            raise PlanningConflict("The programme version additions are invalid.")
        try:
            added_keys.add(session_diff_key(item))
        except (PlanningValidationError, TypeError, ValueError) as exc:
            raise PlanningConflict("The programme version additions are invalid.") from exc
    if not added_keys:
        return ()
    occurrences = get_version_occurrences(scope, version.pk)
    module_ids = {
        occurrence.module_id
        for occurrence in occurrences
        if occurrence.module_id is not None
        and session_diff_key(session_payload(occurrence)) in added_keys
    }
    return tuple(sorted(module_ids, key=str))


def _alert_announced_fin_modules(
    *,
    scope: Scope,
    version: ProgrammationVersion,
) -> None:
    """Send in-app delegate alerts for official end markers; never close modules."""
    for occurrence in get_version_occurrences(scope, version.pk):
        if occurrence.module_id is not None and occurrence.fin_module_annoncee:
            alerter_fin_module_annoncee(
                scope=scope,
                module_id=occurrence.module_id,
                occurrence_id=occurrence.pk,
                programmation_version_id=version.pk,
            )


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


def _find_program_for_update(
    scope: Scope,
    *,
    class_id: UUID,
    year_id: UUID,
    week_number: int,
) -> ProgrammationHebdo | None:
    return lock_programmation_for_week(scope, class_id, year_id, week_number)


def _find_version_by_document(
    scope: Scope,
    programming: ProgrammationHebdo,
    source_document_id: UUID | None,
    payload_hash: str,
) -> ProgrammationVersion | None:
    versions = select_programmation_versions(scope, programming)
    if source_document_id is not None:
        versions = versions.filter(source_document_id=source_document_id)
    else:
        versions = versions.filter(diff_json__payload_hash=payload_hash)
    existing = versions.first()
    if existing is None:
        return None
    if existing.diff_json.get("payload_hash") != payload_hash:
        raise PlanningConflict("The source document was already used with different content.")
    return existing


def _validate_session_references(
    *,
    scope: Scope,
    class_id: UUID,
    sessions: tuple[SessionInput, ...],
) -> None:
    module_ids = {session.module_id for session in sessions if session.module_id is not None}
    if module_ids:
        visible_modules = select_modules(scope).filter(pk__in=module_ids, classe_id=class_id)
        if set(visible_modules.values_list("pk", flat=True)) != module_ids:
            raise PlanningValidationError("Every selected module must belong to the target class.")
    for session in sessions:
        if session.enseignant_id is not None:
            try:
                get_enseignant(session.enseignant_id)
            except Http404 as exc:
                raise PlanningValidationError("A selected teacher was not found.") from exc
        if session.origine_seance_id is not None:
            origin_exists = (
                select_occurrences(scope, include_history=True)
                .filter(
                    seance_id=session.origine_seance_id,
                    version__programmation__classe_id=class_id,
                )
                .exists()
            )
            if not origin_exists:
                raise PlanningValidationError("A make-up session origin must belong to the class.")


def _occurrence_key(occurrence: SeanceVersion) -> tuple[str, str, str, str]:
    return session_diff_key(session_payload(occurrence))


def _append_occurrences(
    *,
    version: ProgrammationVersion,
    class_id: UUID,
    sessions: tuple[SessionInput, ...],
    reusable: Mapping[tuple[str, str, str, str], SeanceVersion],
) -> None:
    for session in sessions:
        key = session_diff_key(session)
        prior_occurrence = reusable.get(key)
        if prior_occurrence is None:
            identity = Seance(classe_id=class_id)
            identity.save(force_insert=True)
        else:
            identity = prior_occurrence.seance

        occurrence = SeanceVersion(
            version=version,
            seance=identity,
            date=session.date,
            heure_debut=session.heure_debut,
            heure_fin=session.heure_fin,
            duree_minutes=session.duree_minutes,
            module_id=session.module_id,
            intitule_source=session.intitule_source,
            match_methode=session.match_methode,
            match_confiance=(
                Decimal(str(session.match_confiance))
                if session.match_confiance is not None
                else None
            ),
            enseignant_id=session.enseignant_id,
            enseignant_source=session.enseignant_source,
            type_seance=session.type_seance,
            origine_seance_id=session.origine_seance_id,
            # A replacement timetable cannot create or transfer a declaration.
            # Preserve it only when the stable occurrence key is unchanged;
            # changed/new sessions start unreported and signed changes remain
            # visible through the audited revision-conflict workflow.
            statut_suivi=(
                prior_occurrence.statut_suivi
                if prior_occurrence is not None
                else SeanceVersion.StatutSuivi.NON_RENSEIGNE
            ),
            fin_module_annoncee=(
                prior_occurrence.fin_module_annoncee if prior_occurrence is not None else False
            ),
        )
        occurrence.save(force_insert=True)


def prepare_programmation_version(
    *,
    actor: Utilisateur,
    classe_id: UUID,
    annee_academique_id: UUID,
    numero_semaine: int,
    date_debut: date | str,
    date_fin: date | str,
    sessions: Iterable[SessionInput | Mapping[str, Any]],
    request_id: str,
    ip: str | None,
    source_document_id: UUID | None = None,
    expected_base_version_id: UUID | None = None,
    motif_revision: str = "",
    declared_session_checker: DeclarationCheck | None = None,
) -> ProgrammationVersion:
    """Create one immutable draft from a verified structured schedule.

    Import confirmation remains a separate action; this operation never makes
    its version official. Replays with the same source document or payload hash
    return the already-created version.
    """
    request_id, ip = _request_values(request_id, ip)
    if expected_base_version_id is not None:
        scope = _actor_scope(actor, allowed_roles={Utilisateur.Role.DIRECTEUR})
        if not isinstance(motif_revision, str) or not 5 <= len(motif_revision.strip()) <= 500:
            raise PlanningValidationError(
                "A revision reason between 5 and 500 characters is required."
            )
        motif_revision = motif_revision.strip()
    else:
        scope = _actor_scope(actor)
    week_start = _parse_date(date_debut, "date_debut")
    week_end = _parse_date(date_fin, "date_fin")
    if source_document_id is not None and not isinstance(source_document_id, UUID):
        raise PlanningValidationError("source_document_id must be a UUID or null.")

    with transaction.atomic():
        class_entity, year = _lock_class_year(scope, classe_id, annee_academique_id)
        if not class_entity.est_active:
            raise PlanningValidationError("CLASS_NOT_ACTIVE")
        if class_entity.annee_academique_id != year.pk:
            raise PlanningValidationError("The academic year must be assigned to the target class.")
        try:
            validate_week(
                numero_semaine=numero_semaine,
                date_debut=week_start,
                date_fin=week_end,
                academic_start=year.date_debut,
                academic_end=year.date_fin,
            )
            normalized = normalize_sessions(sessions, date_debut=week_start, date_fin=week_end)
        except PlanningValidationError:
            raise
        except (TypeError, ValueError) as exc:
            raise PlanningValidationError("The structured programme is invalid.") from exc
        _validate_session_references(scope=scope, class_id=class_entity.pk, sessions=normalized)
        content_hash = _payload_hash(
            class_id=class_entity.pk,
            year_id=year.pk,
            week_number=numero_semaine,
            date_start=week_start,
            date_end=week_end,
            sessions=normalized,
        )
        programming = _find_program_for_update(
            scope,
            class_id=class_entity.pk,
            year_id=year.pk,
            week_number=numero_semaine,
        )
        if programming is None:
            candidate = ProgrammationHebdo(
                classe_id=class_entity.pk,
                annee_academique_id=year.pk,
                numero_semaine=numero_semaine,
                date_debut=week_start,
                date_fin=week_end,
            )
            try:
                with transaction.atomic():
                    candidate.save(force_insert=True)
                programming = candidate
                _audit(
                    actor=actor,
                    action="PROGRAMMATION_CREEE",
                    entity="programmation_hebdo",
                    entity_id=programming.pk,
                    request_id=request_id,
                    ip=ip,
                    after={
                        "classe_id": str(class_entity.pk),
                        "annee_academique_id": str(year.pk),
                        "numero_semaine": numero_semaine,
                    },
                )
            except IntegrityError:
                programming = _find_program_for_update(
                    scope,
                    class_id=class_entity.pk,
                    year_id=year.pk,
                    week_number=numero_semaine,
                )
                if programming is None:
                    raise PlanningConflict("The weekly programme could not be created.") from None

        if expected_base_version_id is not None:
            current = get_version_courante(scope, programming)
            if current is None or current.statut != ProgrammationVersion.Statut.OFFICIELLE:
                raise PlanningConflict("Only a published weekly programme can be revised.")
            if current.pk != expected_base_version_id:
                raise PlanningConflict("The weekly programme changed after the editor was opened.")

        if (programming.date_debut, programming.date_fin) != (week_start, week_end):
            raise PlanningConflict("The week bounds cannot change within one weekly programme.")

        replay = _find_version_by_document(
            scope,
            programming,
            source_document_id,
            content_hash,
        )
        if replay is not None:
            return replay

        versions = select_programmation_versions(scope, programming)
        if versions.filter(
            statut__in=(
                ProgrammationVersion.Statut.BROUILLON,
                ProgrammationVersion.Statut.A_VALIDER,
            )
        ).exists():
            raise PlanningConflict("A programme revision is already awaiting confirmation.")

        current = get_version_courante(scope, programming)
        prior_occurrences = (
            tuple(get_version_occurrences(scope, current.pk)) if current is not None else ()
        )
        prior_by_key = {_occurrence_key(item): item for item in prior_occurrences}
        old_payloads = [session_payload(item) for item in prior_occurrences]
        new_payloads = list(normalized)
        difference = diff_sessions(old_payloads, new_payloads)
        old_by_key = {_occurrence_key(item): item for item in prior_occurrences}
        changed_old: list[SeanceVersion] = []
        for old_session in touched_old_sessions(difference):
            key = session_diff_key(old_session)
            occurrence = old_by_key.get(key)
            if occurrence is not None:
                changed_old.append(occurrence)

        conflict_occurrences: list[SeanceVersion] = []
        touched_occurrences: list[SeanceVersion] = []
        requires_director = False
        touched_occurrences.extend(changed_old)
        declaration_states = _check_occurrences(
            scope=scope,
            checker=declared_session_checker,
            occurrences=changed_old,
        )
        _reject_completed_session_changes(changed_old)
        for occurrence in changed_old:
            declared = declaration_states[occurrence.pk]
            if declared is True or declared is None:
                requires_director = True
                conflict_occurrences.append(occurrence)

        max_version = versions.order_by("-numero_version").values_list(
            "numero_version", flat=True
        ).first()
        next_number = (max_version or 0) + 1
        version = ProgrammationVersion(
            programmation=programming,
            numero_version=next_number,
            source_document_id=source_document_id,
            # Database guards require every version to be inserted as a draft.
            # A guarded revision enters A_VALIDER through the audited lifecycle
            # transition immediately below, in this same transaction.
            statut=ProgrammationVersion.Statut.BROUILLON,
            diff_json={
                "base_version_id": str(current.pk) if current is not None else None,
                "payload_hash": content_hash,
                "diff": difference,
                "occurrences_touchees_ids": [str(item.pk) for item in touched_occurrences],
            },
            motif_revision=motif_revision,
            cree_par=actor,
        )
        try:
            with transaction.atomic():
                version.save(force_insert=True)
        except IntegrityError as exc:
            replay = _find_version_by_document(
                scope,
                programming,
                source_document_id,
                content_hash,
            )
            if replay is not None:
                return replay
            raise PlanningConflict(
                "The programme version conflicts with a concurrent write."
            ) from exc

        if requires_director:
            version.statut = ProgrammationVersion.Statut.A_VALIDER
            version.save(update_fields=("statut", "updated_at"))
            from apps.alerts.services import notifier_revision_a_valider

            notifier_revision_a_valider(version)

        reusable = prior_by_key
        _append_occurrences(
            version=version,
            class_id=class_entity.pk,
            sessions=normalized,
            reusable=reusable,
        )
        _audit(
            actor=actor,
            action=(
                "PROGRAMMATION_REVISION_A_VALIDER"
                if requires_director
                else "PROGRAMMATION_VERSION_BROUILLON_CREEE"
            ),
            entity="programmation_version",
            entity_id=version.pk,
            request_id=request_id,
            ip=ip,
            after={
                "programmation_id": str(programming.pk),
                "numero_version": next_number,
                "statut": version.statut,
                "occurrences": len(normalized),
                "motif_revision": motif_revision,
                "occurrences_a_marquer_conflit_ids": [
                    str(item.pk) for item in conflict_occurrences
                ],
            },
        )
        return version


def _lock_programming_and_version(
    scope: Scope,
    *,
    programmation_id: UUID,
    version_id: UUID,
) -> tuple[ProgrammationHebdo, ProgrammationVersion]:
    programming = lock_programmation(scope, programmation_id)
    version = lock_programmation_version(scope, programmation_id, version_id)
    return programming, version


def confirm_programmation_version(
    *,
    actor: Utilisateur,
    programmation_id: UUID,
    version_id: UUID,
    request_id: str,
    ip: str | None,
    declared_session_checker: DeclarationCheck | None = None,
) -> ProgrammationVersion:
    """Explicitly publish a ready draft; guarded revisions need director review."""
    request_id, ip = _request_values(request_id, ip)
    scope = _actor_scope(actor)
    with transaction.atomic():
        program_snapshot = get_programmation(scope, programmation_id)
        class_entity, year = _lock_class_year(
            scope,
            program_snapshot.classe_id,
            program_snapshot.annee_academique_id,
        )
        if class_entity.annee_academique_id != year.pk:
            raise PlanningConflict(
                "The class academic year changed after this version was prepared."
            )
        if not (
            year.date_debut <= program_snapshot.date_debut <= program_snapshot.date_fin
            and (year.date_fin is None or program_snapshot.date_fin <= year.date_fin)
        ):
            raise PlanningConflict("The programme bounds no longer fit within the academic year.")
        programming, version = _lock_programming_and_version(
            scope,
            programmation_id=programmation_id,
            version_id=version_id,
        )
        if (programming.classe_id, programming.annee_academique_id) != (
            program_snapshot.classe_id,
            program_snapshot.annee_academique_id,
        ):
            raise PlanningConflict("The weekly programme target changed during validation.")
        if not class_entity.est_active:
            raise PlanningValidationError("CLASS_NOT_ACTIVE")
        if version.statut == ProgrammationVersion.Statut.OFFICIELLE:
            if programming.version_courante_id == version.pk:
                return version
            raise PlanningConflict("An official version is not the current version.")
        if version.statut == ProgrammationVersion.Statut.A_VALIDER:
            return version
        if version.statut != ProgrammationVersion.Statut.BROUILLON:
            raise PlanningConflict("Only a confirmed draft can be published by its importer.")
        base_version_id = programming.version_courante_id
        if version.diff_json.get("base_version_id") != (
            str(base_version_id) if base_version_id else None
        ):
            raise PlanningConflict("The weekly programme changed after this draft was prepared.")
        touched_ids = _diff_uuid_list(version.diff_json, "occurrences_touchees_ids")
        touched_occurrences: tuple[SeanceVersion, ...] = ()
        if touched_ids:
            if base_version_id is None:
                raise PlanningConflict("A first version cannot touch historical occurrences.")
            old_occurrences = tuple(
                get_version_occurrences(scope, base_version_id).filter(pk__in=touched_ids)
            )
            if len(old_occurrences) != len(set(touched_ids)):
                raise PlanningConflict("One or more touched historical occurrences are missing.")
            touched_occurrences = old_occurrences
            declaration_states = _check_occurrences(
                scope=scope,
                checker=declared_session_checker,
                occurrences=touched_occurrences,
            )
            _reject_completed_session_changes(touched_occurrences)
            conflict_ids: set[UUID] = set()
            for occurrence in touched_occurrences:
                state = declaration_states[occurrence.pk]
                if state is True or state is None:
                    conflict_ids.add(occurrence.pk)
            if conflict_ids:
                version.statut = ProgrammationVersion.Statut.A_VALIDER
                version.save(update_fields=("statut", "updated_at"))
                _audit(
                    actor=actor,
                    action="PROGRAMMATION_REVISION_A_VALIDER",
                    entity="programmation_version",
                    entity_id=version.pk,
                    request_id=request_id,
                    ip=ip,
                    before={"statut": ProgrammationVersion.Statut.BROUILLON},
                    after={
                        "statut": version.statut,
                        "programmation_id": str(programming.pk),
                        "numero_version": version.numero_version,
                        "occurrences_a_marquer_conflit_ids": sorted(
                            str(value) for value in conflict_ids
                        ),
                    },
                )
                from apps.alerts.services import notifier_revision_a_valider

                notifier_revision_a_valider(version)
                return version
        previous = get_version_courante(scope, programming)
        if previous is not None:
            previous.statut = ProgrammationVersion.Statut.REMPLACEE
            previous.save(update_fields=("statut", "updated_at"))
        version.statut = ProgrammationVersion.Statut.OFFICIELLE
        version.valide_par = actor
        version.valide_le = timezone.now()
        version.save(update_fields=("statut", "valide_par", "valide_le", "updated_at"))
        programming.version_courante = version
        programming.save(update_fields=("version_courante", "updated_at"))
        if previous is None:
            from apps.alerts.services import notifier_nouvelle_semaine_officielle

            notifier_nouvelle_semaine_officielle(version)
        new_module_ids = _newly_added_module_ids(scope=scope, version=version)
        if new_module_ids:
            reouvrir_modules_auto(
                scope=scope,
                module_ids=new_module_ids,
                programmation_version_id=version.pk,
                request_id=request_id,
                ip=ip,
            )
        _alert_announced_fin_modules(scope=scope, version=version)
        _audit(
            actor=actor,
            action="PROGRAMMATION_VERSION_OFFICIELLE",
            entity="programmation_version",
            entity_id=version.pk,
            request_id=request_id,
            ip=ip,
            before={"statut": ProgrammationVersion.Statut.BROUILLON},
            after={
                "statut": version.statut,
                "programmation_id": str(programming.pk),
                "numero_version": version.numero_version,
            },
        )
        return version


def validate_programmation_revision(
    *,
    actor: Utilisateur,
    programmation_id: UUID,
    version_id: UUID,
    request_id: str,
    ip: str | None,
    declared_session_checker: DeclarationCheck | None = None,
) -> ProgrammationVersion:
    """Publish an A_VALIDER revision after an explicitly authorized director review."""
    request_id, ip = _request_values(request_id, ip)
    scope = _actor_scope(actor, allowed_roles={Utilisateur.Role.DIRECTEUR})
    with transaction.atomic():
        program_snapshot = get_programmation(scope, programmation_id)
        class_entity, year = _lock_class_year(
            scope,
            program_snapshot.classe_id,
            program_snapshot.annee_academique_id,
        )
        if class_entity.annee_academique_id != year.pk:
            raise PlanningConflict(
                "The class academic year changed after this revision was prepared."
            )
        if not (
            year.date_debut <= program_snapshot.date_debut <= program_snapshot.date_fin
            and (year.date_fin is None or program_snapshot.date_fin <= year.date_fin)
        ):
            raise PlanningConflict("The programme bounds no longer fit within the academic year.")
        programming, version = _lock_programming_and_version(
            scope,
            programmation_id=programmation_id,
            version_id=version_id,
        )
        if (programming.classe_id, programming.annee_academique_id) != (
            program_snapshot.classe_id,
            program_snapshot.annee_academique_id,
        ):
            raise PlanningConflict("The weekly programme target changed during validation.")
        if not class_entity.est_active:
            raise PlanningValidationError("CLASS_NOT_ACTIVE")
        if version.statut == ProgrammationVersion.Statut.OFFICIELLE:
            if programming.version_courante_id == version.pk:
                return version
            raise PlanningConflict("An official version is not the current version.")
        if version.statut != ProgrammationVersion.Statut.A_VALIDER:
            raise PlanningConflict("Only a revision awaiting director approval can be validated.")
        if version.diff_json.get("base_version_id") != (
            str(programming.version_courante_id) if programming.version_courante_id else None
        ):
            raise PlanningConflict("The weekly programme changed after this revision was prepared.")
        base_version_id = programming.version_courante_id
        if base_version_id is None:
            raise PlanningConflict("A director-approved revision must replace an official version.")
        touched_ids = _diff_uuid_list(version.diff_json, "occurrences_touchees_ids")
        if not touched_ids:
            raise PlanningConflict("The revision conflict record is invalid.")
        old_occurrences = get_version_occurrences(scope, base_version_id)
        touched_occurrences = tuple(old_occurrences.filter(pk__in=touched_ids))
        if len(touched_occurrences) != len(set(touched_ids)):
            raise PlanningConflict("One or more touched historical occurrences are missing.")
        declaration_states = _check_occurrences(
            scope=scope,
            checker=declared_session_checker,
            occurrences=touched_occurrences,
        )
        _reject_completed_session_changes(touched_occurrences)
        conflict_ids: set[UUID] = set()
        for occurrence in touched_occurrences:
            state = declaration_states[occurrence.pk]
            if state is True or state is None:
                conflict_ids.add(occurrence.pk)
        conflict_occurrences = tuple(
            occurrence for occurrence in touched_occurrences if occurrence.pk in conflict_ids
        )
        for occurrence in conflict_occurrences:
            if not occurrence.conflit_revision:
                occurrence.conflit_revision = True
                occurrence.save(update_fields=("conflit_revision", "updated_at"))
        previous = get_version_courante(scope, programming)
        if previous is not None:
            previous.statut = ProgrammationVersion.Statut.REMPLACEE
            previous.save(update_fields=("statut", "updated_at"))
        version.statut = ProgrammationVersion.Statut.OFFICIELLE
        version.valide_par = actor
        version.valide_le = timezone.now()
        version.save(update_fields=("statut", "valide_par", "valide_le", "updated_at"))
        programming.version_courante = version
        programming.save(update_fields=("version_courante", "updated_at"))
        new_module_ids = _newly_added_module_ids(scope=scope, version=version)
        if new_module_ids:
            reouvrir_modules_auto(
                scope=scope,
                module_ids=new_module_ids,
                programmation_version_id=version.pk,
                request_id=request_id,
                ip=ip,
            )
        _alert_announced_fin_modules(scope=scope, version=version)
        _audit(
            actor=actor,
            action="PROGRAMMATION_REVISION_VALIDEE",
            entity="programmation_version",
            entity_id=version.pk,
            request_id=request_id,
            ip=ip,
            before={"statut": ProgrammationVersion.Statut.A_VALIDER},
            after={
                "statut": version.statut,
                "programmation_id": str(programming.pk),
                "numero_version": version.numero_version,
                "conflits_marques_ids": [str(item.pk) for item in conflict_occurrences],
            },
        )
        return version


def resoudre_conflit_revision(
    *,
    actor: Utilisateur,
    seance_id: UUID,
    request_id: str,
    ip: str | None,
) -> tuple[UUID, ...]:
    """Clear historical conflict flags through an explicit, audited director action."""
    request_id, ip = _request_values(request_id, ip)
    scope = _actor_scope(actor, allowed_roles={Utilisateur.Role.DIRECTEUR})
    visible_identity = Seance.objects.for_scope(scope).filter(pk=seance_id).first()
    if visible_identity is None:
        from django.http import Http404

        raise Http404
    class_snapshot = get_class(scope, visible_identity.classe_id)

    with transaction.atomic():
        class_entity, year = _lock_class_year(
            scope,
            class_snapshot.pk,
            class_snapshot.annee_academique_id,
        )
        if class_entity.annee_academique_id != year.pk:
            raise PlanningConflict("The class academic year changed during conflict resolution.")

        conflict_rows = SeanceVersion.objects.for_scope(scope).filter(
            seance_id=seance_id,
            conflit_revision=True,
            version__programmation__classe_id=class_entity.pk,
        )
        programme_version_pairs = tuple(
            conflict_rows.order_by("version__programmation_id", "version_id")
            .values_list("version__programmation_id", "version_id")
            .distinct()
        )
        if not programme_version_pairs:
            return ()

        version_to_programme = {
            version_id: programme_id for programme_id, version_id in programme_version_pairs
        }
        programme_ids = tuple(sorted({item[0] for item in programme_version_pairs}, key=str))
        for programme_id in programme_ids:
            programme = lock_programmation(scope, programme_id)
            if (programme.classe_id, programme.annee_academique_id) != (
                class_entity.pk,
                year.pk,
            ):
                raise PlanningConflict("The conflict occurrence moved outside its class calendar.")

        version_ids = tuple(sorted({item[1] for item in programme_version_pairs}, key=str))
        for version_id in version_ids:
            programme_id = version_to_programme[version_id]
            lock_programmation_version(scope, programme_id, version_id)

        locked_identities = tuple(lock_seance_identities(scope, (seance_id,)))
        if len(locked_identities) != 1:
            raise PlanningConflict("The stable session identity could not be locked.")
        occurrences = tuple(
            SeanceVersion.unscoped.select_for_update(of=("self",))
            .filter(
                seance_id=seance_id,
                conflit_revision=True,
                version_id__in=version_ids,
            )
            .order_by("pk")
        )
        if not occurrences:
            return ()

        occurrence_ids = tuple(item.pk for item in occurrences)
        for occurrence in occurrences:
            _audit(
                actor=actor,
                action="PROGRAMMATION_CONFLIT_RESOLU",
                entity="seance_version",
                entity_id=occurrence.pk,
                request_id=request_id,
                ip=ip,
                before={"conflit_revision": True, "seance_id": str(seance_id)},
                after={"conflit_revision": False, "seance_id": str(seance_id)},
            )
        SeanceVersion.unscoped.filter(pk__in=occurrence_ids).update(
            conflit_revision=False,
            updated_at=timezone.now(),
        )
        _audit(
            actor=actor,
            action="PROGRAMMATION_CONFLIT_RESOLUTION_CLOTUREE",
            entity="seance",
            entity_id=seance_id,
            request_id=request_id,
            ip=ip,
            before={"occurrences_en_conflit": [str(item) for item in occurrence_ids]},
            after={"conflit_revision": False, "occurrences_resolues": len(occurrence_ids)},
        )
        notifier_conflit_revision_resolu(
            seance_id=seance_id,
            occurrence_ids=occurrence_ids,
        )
        return occurrence_ids


def calculate_programmation_diff(
    *,
    scope: Scope,
    programmation_id: UUID,
    version_a_id: UUID,
    version_b_id: UUID,
) -> dict[str, list[dict[str, Any]]]:
    """Return a read-only diff for two historical versions in the supplied scope."""
    programming = get_programmation(scope, programmation_id)
    version_a = get_programmation_version(scope, version_a_id)
    version_b = get_programmation_version(scope, version_b_id)
    if version_a.programmation_id != programming.pk or version_b.programmation_id != programming.pk:
        raise Http404
    old_sessions = (
        session_payload(item) for item in get_version_occurrences(scope, version_a.pk)
    )
    new_sessions = (
        session_payload(item) for item in get_version_occurrences(scope, version_b.pk)
    )
    return diff_sessions(old_sessions, new_sessions)
