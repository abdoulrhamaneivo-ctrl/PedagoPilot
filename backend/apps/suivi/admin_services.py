"""Audited historical backfill for official sessions in authorized scopes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.audit.models import AuditLog
from apps.audit.services import write_audit_entry
from apps.planning.models import SeanceVersion
from apps.planning.selectors import (
    lock_annee,
    lock_class,
    lock_programmation,
    lock_programmation_version,
    lock_seance_identities,
    select_occurrences,
)
from apps.referentiel.models import Classe
from apps.referentiel.selectors import get_class
from apps.suivi.domain import (
    BUSINESS_TIME_ZONE,
    DeclarationInput,
    DeclarationValidationError,
    declaration_content_hash,
    normalize_declarations,
)
from apps.suivi.models import Declaration, RattrapageAdministratif, RattrapageLot
from apps.suivi.selectors import (
    annotate_followup_state,
    lock_occurrences,
    select_declarations,
    select_rattrapages,
)
from apps.suivi.services import _update_followup_cache


class RattrapageConflict(RuntimeError):
    """Raised when historical evidence conflicts with an existing session record."""


class RattrapageValidationError(ValueError):
    """Raised when an administrative backfill violates its bounded input contract."""


def _backfill_scope(actor: Utilisateur) -> Scope:
    """Allow Admins globally and Directors only inside their active assignments."""
    if not actor.is_active or actor.role not in {
        Utilisateur.Role.ADMIN_PLATEFORME,
        Utilisateur.Role.DIRECTEUR,
    }:
        raise PolicyViolation("Seul l’Admin ou le Directeur peut saisir le suivi historique.")
    scope = build_scope(actor)
    if actor.role == Utilisateur.Role.ADMIN_PLATEFORME and not scope.unrestricted:
        raise PolicyViolation("Le périmètre administrateur n’est pas disponible.")
    if actor.role == Utilisateur.Role.DIRECTEUR and not scope.has_access:
        raise PolicyViolation(
            "Le Directeur doit avoir une affectation active pour saisir le passé."
        )
    return scope


def _uuid(value: UUID | str, field_name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(value)
    except (TypeError, ValueError) as exc:
        raise RattrapageValidationError(f"{field_name} doit être un UUID valide.") from exc


def _period(start: date | str, end: date | str) -> tuple[date, date]:
    try:
        start_day = date.fromisoformat(start) if isinstance(start, str) else start
        end_day = date.fromisoformat(end) if isinstance(end, str) else end
    except (TypeError, ValueError) as exc:
        raise RattrapageValidationError("La période doit utiliser des dates ISO valides.") from exc
    if not isinstance(start_day, date) or not isinstance(end_day, date) or start_day > end_day:
        raise RattrapageValidationError("La date de début doit précéder la date de fin.")
    if (end_day - start_day).days > 366:
        raise RattrapageValidationError("La période ne peut pas dépasser une année scolaire.")
    local_today = timezone.localdate(timezone=BUSINESS_TIME_ZONE)
    if end_day > local_today:
        raise RattrapageValidationError("La période ne peut pas inclure des séances futures.")
    return start_day, end_day


def lister_seances_a_rattraper(
    actor: Utilisateur,
    *,
    classe_id: UUID | str,
    du: date | str,
    au: date | str,
    inclure_saisies: bool = False,
) -> list[dict[str, object]]:
    """List pending sessions, optionally including admin backfills for audited correction."""
    scope = _backfill_scope(actor)
    class_id = _uuid(classe_id, "classe_id")
    start_day, end_day = _period(du, au)
    classe = get_class(scope, class_id)
    if not classe.est_active or not classe.annee_academique.est_courante:
        raise RattrapageValidationError("La classe doit être active dans l’année courante.")

    now = timezone.now()
    occurrences = annotate_followup_state(
        scope,
        select_occurrences(scope)
        .filter(
            version__programmation__classe_id=class_id,
            version__programmation__annee_academique__est_courante=True,
            date__range=(start_day, end_day),
        )
        .select_related(
            "version__programmation",
            "module",
            "enseignant",
        )
        .order_by("date", "heure_debut", "seance_id"),
    )
    past_rows = [
        row
        for row in occurrences
        if datetime.combine(row.date, row.heure_fin, tzinfo=BUSINESS_TIME_ZONE) < now
    ]
    session_ids = {row.seance_id for row in past_rows}
    signed_by_session = {
        row.seance_id: row
        for row in select_declarations(scope).filter(
            seance_id__in=session_ids,
            est_courante=True,
        )
    }
    backfill_by_session = {
        row.seance_id: row
        for row in select_rattrapages(scope, seance_ids=session_ids).filter(est_courante=True)
    }

    result: list[dict[str, object]] = []
    for occurrence in past_rows:
        signed = signed_by_session.get(occurrence.seance_id)
        backfill = backfill_by_session.get(occurrence.seance_id)
        # Delegate signatures belong to declaration history and never reappear in
        # the administrator's separate historical backfill workflow.
        if signed is not None:
            continue
        if backfill is not None and not inclure_saisies:
            continue
        if backfill is not None:
            status = backfill.statut
            origin = "RATTRAPAGE_ADMINISTRATIF"
            record_id = backfill.pk
            recorded_at = backfill.lot.cree_le
            actor_name = backfill.lot.cree_par.nom
            observation = backfill.observation
            editable = True
        else:
            status = None
            origin = "NON_RENSEIGNE"
            record_id = None
            recorded_at = None
            actor_name = ""
            observation = ""
            editable = True

        result.append(
            {
                "seance_id": occurrence.seance_id,
                "date": occurrence.date,
                "heure_debut": occurrence.heure_debut,
                "heure_fin": occurrence.heure_fin,
                "duree_minutes": occurrence.duree_minutes,
                "numero_semaine": occurrence.version.programmation.numero_semaine,
                "module": occurrence.module.intitule_officiel
                if occurrence.module
                else "Temps libre",
                "enseignant": (
                    occurrence.enseignant.nom_complet
                    if occurrence.enseignant_id and occurrence.enseignant
                    else occurrence.enseignant_source or "Non renseigné"
                ),
                "statut": status,
                "origine": origin,
                "rattrapage_id": record_id,
                "cree_le": recorded_at,
                "acteur": actor_name,
                "observation": observation,
                "peut_saisir": editable,
            }
        )
    return result


def _canonical_input(item: DeclarationInput, rectification_id: UUID | None) -> dict[str, object]:
    return {
        "seance_id": str(item.seance_id),
        "statut": item.statut,
        "observation": item.observation,
        "rectifie_rattrapage_id": str(rectification_id) if rectification_id else None,
    }


def _normalize_items(
    items: Iterable[Mapping[str, Any]],
) -> tuple[tuple[DeclarationInput, ...], dict[UUID, UUID | None]]:
    try:
        materialized = tuple(items)
        normalized = normalize_declarations(
            {
                key: value
                for key, value in item.items()
                if key in {"seance_id", "statut", "observation"}
            }
            for item in materialized
        )
        rectifications: dict[UUID, UUID | None] = {}
        for item in materialized:
            session_id = _uuid(item.get("seance_id"), "seance_id")
            raw_previous_id = item.get("rectifie_rattrapage_id")
            rectifications[session_id] = (
                _uuid(raw_previous_id, "rectifie_rattrapage_id")
                if raw_previous_id is not None
                else None
            )
        if len(rectifications) != len(materialized):
            raise RattrapageValidationError("Une séance ne peut apparaître qu’une seule fois.")
        return normalized, rectifications
    except DeclarationValidationError as exc:
        raise RattrapageValidationError(str(exc)) from exc


def _lock_current_sessions(
    scope: Scope,
    classe: Classe,
    session_ids: tuple[UUID, ...],
) -> tuple[SeanceVersion, ...]:
    """Lock the current official session rows in the same order as Délégué signing."""
    visible_history = tuple(
        select_occurrences(scope, include_history=True)
        .filter(seance_id__in=session_ids)
        .select_related("version__programmation")
    )
    if {row.seance_id for row in visible_history} != set(session_ids):
        raise Http404
    if any(row.version.programmation.classe_id != classe.pk for row in visible_history):
        raise Http404

    before = tuple(
        select_occurrences(scope)
        .filter(seance_id__in=session_ids, version__programmation__classe_id=classe.pk)
        .select_related("version__programmation")
        .order_by("seance_id", "pk")
    )
    if {row.seance_id for row in before} != set(session_ids) or len(before) != len(session_ids):
        raise RattrapageConflict(
            "Toutes les séances doivent appartenir au planning publié courant."
        )

    version_to_program = {row.version_id: row.version.programmation_id for row in before}
    programs = {
        program_id: lock_programmation(scope, program_id)
        for program_id in sorted(set(version_to_program.values()), key=str)
    }
    for version_id, program_id in sorted(
        version_to_program.items(), key=lambda pair: (str(pair[1]), str(pair[0]))
    ):
        lock_programmation_version(scope, program_id, version_id)

    identities = tuple(lock_seance_identities(scope, session_ids))
    if len(identities) != len(session_ids):
        raise Http404
    fresh = tuple(
        select_occurrences(scope)
        .filter(seance_id__in=session_ids, version__programmation__classe_id=classe.pk)
        .select_related("version__programmation")
        .order_by("seance_id", "pk")
    )
    if {row.seance_id for row in fresh} != set(session_ids) or len(fresh) != len(session_ids):
        raise RattrapageConflict(
            "Le planning a changé pendant la saisie. Actualisez puis réessayez."
        )
    if any(
        programs[row.version.programmation_id].version_courante_id != row.version_id
        for row in fresh
    ):
        raise RattrapageConflict("Une séance n’appartient plus au planning publié courant.")
    locked = tuple(lock_occurrences(scope, (row.pk for row in fresh)))
    if len(locked) != len(fresh):
        raise RattrapageConflict("Une séance n’a pas pu être verrouillée.")
    return fresh


def enregistrer_rattrapage_historique(
    actor: Utilisateur,
    *,
    classe_id: UUID | str,
    declarations: Iterable[Mapping[str, Any]],
    motif: str,
    cle_idempotence: UUID | str,
    request_id: str,
    ip: str | None,
) -> RattrapageLot:
    """Record or append a correction for completed sessions without impersonating a delegate."""
    scope = _backfill_scope(actor)
    class_id = _uuid(classe_id, "classe_id")
    idempotency_key = _uuid(cle_idempotence, "cle_idempotence")
    normalized, rectifications = _normalize_items(declarations)
    reason = motif.strip() if isinstance(motif, str) else ""
    if len(reason) < 10 or len(reason) > 1000:
        raise RattrapageValidationError(
            "Le motif ou la source doit contenir entre 10 et 1000 caractères."
        )
    if not request_id.strip():
        raise RattrapageValidationError("L’identifiant de requête est requis pour l’audit.")
    session_ids = tuple(item.seance_id for item in normalized)
    payload_hash = declaration_content_hash(
        {
            "operation": "RATTRAPAGE_ADMINISTRATIF_V1",
            "classe_id": str(class_id),
            "motif": reason,
            "declarations": [
                _canonical_input(item, rectifications[item.seance_id]) for item in normalized
            ],
        }
    )

    with transaction.atomic():
        classe = lock_class(scope, class_id)
        if not classe.est_active or not classe.annee_academique.est_courante:
            raise RattrapageValidationError("La classe doit être active dans l’année courante.")
        existing_lot = (
            RattrapageLot.objects.for_scope(scope)
            .filter(
                cree_par_id=actor.pk,
                cle_idempotence=idempotency_key,
            )
            .first()
        )
        if existing_lot is not None:
            if existing_lot.contenu_hash != payload_hash:
                raise RattrapageConflict(
                    "Cette clé d’idempotence a déjà servi avec d’autres données."
                )
            return existing_lot

        lock_annee(scope, classe.annee_academique_id)
        occurrences = _lock_current_sessions(scope, classe, session_ids)
        now = timezone.now()
        occurrence_by_session = {row.seance_id: row for row in occurrences}
        for row in occurrences:
            end = datetime.combine(row.date, row.heure_fin, tzinfo=BUSINESS_TIME_ZONE)
            if end >= now:
                raise RattrapageValidationError(
                    "Une saisie historique exige une séance déjà terminée."
                )

        signed_rows = tuple(
            Declaration.unscoped.select_for_update(of=("self",)).filter(
                seance_id__in=session_ids,
                est_courante=True,
            )
        )
        if signed_rows:
            raise RattrapageConflict(
                "Une séance déjà signée par le Délégué ne peut pas être remplacée "
                "par une saisie administrative."
            )
        current_backfills = tuple(
            RattrapageAdministratif.unscoped.select_for_update(of=("self",)).filter(
                seance_id__in=session_ids,
                est_courante=True,
            )
        )
        backfill_by_session = {row.seance_id: row for row in current_backfills}
        for item in normalized:
            existing = backfill_by_session.get(item.seance_id)
            correction_id = rectifications[item.seance_id]
            if existing is None and correction_id is not None:
                raise RattrapageConflict("La saisie à corriger n’est plus la saisie courante.")
            if existing is not None and correction_id != existing.pk:
                raise RattrapageConflict(
                    "Cette séance possède déjà une saisie administrative. "
                    "Actualisez avant de la corriger."
                )

        lot = RattrapageLot(
            classe=classe,
            cree_par=actor,
            cree_le=now,
            motif=reason,
            cle_idempotence=idempotency_key,
            contenu_hash=payload_hash,
        )
        try:
            lot.save(force_insert=True)
        except IntegrityError:
            replay = (
                RattrapageLot.objects.for_scope(scope)
                .filter(
                    cree_par_id=actor.pk,
                    cle_idempotence=idempotency_key,
                )
                .first()
            )
            if replay is not None and replay.contenu_hash == payload_hash:
                return replay
            raise RattrapageConflict("La saisie n’a pas pu être enregistrée.") from None

        counts: Counter[str] = Counter()
        corrected_count = 0
        for item in normalized:
            previous = backfill_by_session.get(item.seance_id)
            if previous is not None:
                updated = RattrapageAdministratif.unscoped.filter(
                    pk=previous.pk
                ).supersede_current()
                if updated != 1:
                    raise RattrapageConflict(
                        "La saisie à corriger a changé. Actualisez puis réessayez."
                    )
                corrected_count += 1
            RattrapageAdministratif.unscoped.create(
                lot=lot,
                seance_id=item.seance_id,
                statut=item.statut,
                observation=item.observation,
                version=previous.version + 1 if previous is not None else 1,
                est_courante=True,
                rectifie_rattrapage=previous,
                motif_rectification=reason if previous is not None else "",
            )
            _update_followup_cache(
                occurrence_by_session[item.seance_id],
                status=item.statut,
                updated_at=now,
            )
            counts[item.statut] += 1

        write_audit_entry(
            action="RATTRAPAGE_ADMINISTRATIF_CREE",
            entity="rattrapage_lot",
            entity_id=lot.pk,
            actor_id=actor.pk,
            actor_type=AuditLog.ActorType.USER,
            request_id=request_id[:128],
            ip=ip,
            after={
                "classe_id": str(classe.pk),
                "nombre_seances": len(normalized),
                "statuts": dict(counts),
                "nombre_rectifications": corrected_count,
                "motif": reason,
                "origine": "SAISIE_ADMINISTRATIVE",
            },
        )
        return lot
