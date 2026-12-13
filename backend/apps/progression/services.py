"""Transactional module progression, closure, reopening, and recalculation use cases."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpRequest
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import Scope, build_scope, system_scope
from apps.accounts.selectors import lock_active_assignments_for_class
from apps.accounts.services.authentication import verify_reauth_token
from apps.alerts.models import Alerte
from apps.alerts.services import creer_alerte
from apps.audit.services import write_audit_entry
from apps.planning.models import SeanceVersion
from apps.planning.selectors import lock_class, select_occurrences
from apps.progression.domain import (
    OccurrenceProgression,
    ProgressionCalculee,
    ProgressionValidationError,
    calculer_progression,
    peut_signaler_apres_reouverture,
)
from apps.progression.models import ExamenEvenement, FinModule
from apps.progression.selectors import (
    get_exam_event_by_key,
    get_fin_module_by_key,
    get_latest_exam_event,
    get_latest_fin_module_event,
    get_module_progression,
    lock_module,
    select_exam_events,
    select_exam_events_for_modules,
    select_fin_module_events,
    select_module_occurrences,
    select_module_schedule_history,
    select_modules_progression,
    select_occurrences_for_modules,
)
from apps.referentiel.models import Classe, Module
from apps.suivi.domain import BUSINESS_TIME_ZONE, ReauthenticationRequired

MAX_EVENT_TEXT_LENGTH = 1000
CLOSED_STATUSES = frozenset({Module.Statut.TERMINE, Module.Statut.CLOTURE_EXCEPTIONNEL})


class ProgressionConflict(RuntimeError):
    """Raised when a module event conflicts with its current lifecycle state."""


@dataclass(frozen=True, slots=True)
class ModuleProgression:
    """Module entity and metrics recomputed from current official occurrences."""

    module: Module
    progression: ProgressionCalculee
    dernier_evenement_type: str | None = None
    snapshot_reouverture_minutes: int | None = None
    seances_programmees: tuple[SeanceVersion, ...] = ()
    historique_programmation: tuple[SeanceVersion, ...] = ()
    evenements_fin: tuple[FinModule, ...] = ()
    dernier_examen_type: str | None = None
    dernier_examen_date: date | None = None

    @property
    def statut(self) -> str:
        """Return explicit event state, preserving an unfulfilled reopening cycle."""
        if self.dernier_evenement_type == FinModule.Type.FIN_NORMALE:
            return Module.Statut.TERMINE
        if self.dernier_evenement_type == FinModule.Type.FIN_ANTICIPEE:
            return Module.Statut.CLOTURE_EXCEPTIONNEL
        if (
            self.dernier_evenement_type
            in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}
            and self.snapshot_reouverture_minutes is not None
            and not peut_signaler_apres_reouverture(
                self.progression.effectue_minutes,
                self.snapshot_reouverture_minutes,
            )
        ):
            return Module.Statut.EN_COURS
        return self.progression.statut_calcule


def _actor_scope(actor: Utilisateur, *, role: str | None = None) -> Scope:
    if not actor.is_active or (role is not None and actor.role != role):
        raise PolicyViolation("The actor's role cannot perform this progression operation.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("The actor has no active assignment for this operation.")
    return scope


def _request_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ProgressionValidationError("request_id must be non-blank and at most 128 characters.")
    return value


def _uuid(value: UUID | str, field_name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise ProgressionValidationError(f"{field_name} must be a UUID.")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ProgressionValidationError(f"{field_name} must be a UUID.") from exc


def _clean_event_text(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ProgressionValidationError(f"{field_name} must be text.")
    clean = value.strip()
    if len(clean) > MAX_EVENT_TEXT_LENGTH:
        raise ProgressionValidationError(
            f"{field_name} exceeds {MAX_EVENT_TEXT_LENGTH} characters."
        )
    return clean


def _lock_actor_assignment(
    actor: Utilisateur,
    *,
    role: str,
    classe: Classe,
) -> None:
    assignments = lock_active_assignments_for_class(
        actor_id=actor.pk,
        role=role,
        classe_id=classe.pk,
        filiere_id=classe.filiere_id,
        institution_id=classe.filiere.institution_id,
    )
    if not assignments:
        raise Http404


def _lock_module_context(
    actor: Utilisateur,
    module_id: UUID,
    *,
    role: str,
) -> tuple[Scope, Classe, Module]:
    scope = _actor_scope(actor, role=role)
    module_snapshot = get_module_progression(scope, module_id)
    classe = lock_class(scope, module_snapshot.classe_id)
    if not classe.est_active:
        raise ProgressionConflict("A module in an inactive class cannot be changed.")
    _lock_actor_assignment(actor, role=role, classe=classe)
    module = lock_module(scope, module_id)
    if module.classe_id != classe.pk:
        raise ProgressionConflict("The module moved while its class context was being locked.")
    return scope, classe, module


def _aware_boundary(day: Any, clock: Any) -> datetime:
    try:
        return datetime.combine(day, clock, tzinfo=BUSINESS_TIME_ZONE)
    except (TypeError, ValueError) as exc:
        raise ProgressionValidationError("An occurrence has invalid date or time values.") from exc


def _domain_occurrence(row: SeanceVersion) -> OccurrenceProgression:
    return OccurrenceProgression(
        duree_minutes=row.duree_minutes,
        statut_declaration=getattr(row, "statut_declaration_courante", None),
        debut=_aware_boundary(row.date, row.heure_debut),
        fin=_aware_boundary(row.date, row.heure_fin),
        type_seance=row.type_seance,
        fin_module_annoncee=row.fin_module_annoncee,
    )


def _metrics_for_module(
    scope: Scope,
    module: Module,
    *,
    maintenant: datetime | None = None,
) -> tuple[ProgressionCalculee, tuple[SeanceVersion, ...]]:
    occurrences = tuple(select_module_occurrences(scope, module.pk))
    domain_rows = tuple(_domain_occurrence(row) for row in occurrences)
    metrics = calculer_progression(
        module.volume_minutes,
        domain_rows,
        maintenant=maintenant or timezone.now(),
    )
    return metrics, occurrences


def _metrics_for_modules(
    scope: Scope,
    modules: Iterable[Module],
    *,
    maintenant: datetime | None = None,
) -> dict[UUID, tuple[ProgressionCalculee, tuple[SeanceVersion, ...]]]:
    module_rows = tuple(modules)
    module_ids = {module.pk for module in module_rows}
    grouped: dict[UUID, list[SeanceVersion]] = defaultdict(list)
    for occurrence in select_occurrences_for_modules(scope, module_ids):
        if occurrence.module_id is not None:
            grouped[occurrence.module_id].append(occurrence)
    now = maintenant or timezone.now()
    return {
        module.pk: (
            calculer_progression(
                module.volume_minutes,
                tuple(_domain_occurrence(row) for row in grouped.get(module.pk, [])),
                maintenant=now,
            ),
            tuple(grouped.get(module.pk, [])),
        )
        for module in module_rows
    }


def _latest_events_for_modules(
    scope: Scope,
    module_ids: set[UUID],
) -> dict[UUID, FinModule]:
    if not module_ids:
        return {}
    latest: dict[UUID, FinModule] = {}
    events = (
        select_fin_module_events(scope)
        .filter(module_id__in=module_ids)
        .order_by("module_id", "-le", "-id")
    )
    for event in events:
        latest.setdefault(event.module_id, event)
    return latest


def _latest_exams_for_modules(
    scope: Scope,
    module_ids: set[UUID],
) -> dict[UUID, ExamenEvenement]:
    if not module_ids:
        return {}
    latest: dict[UUID, ExamenEvenement] = {}
    for event in select_exam_events_for_modules(scope, module_ids):
        latest[event.module_id] = event
    return latest


def _module_progression(
    module: Module,
    metrics: ProgressionCalculee,
    event: FinModule | None,
    exam: ExamenEvenement | None = None,
) -> ModuleProgression:
    snapshot = None
    if event is not None and event.type in {
        FinModule.Type.REOUVERTURE,
        FinModule.Type.REOUVERTURE_AUTO,
    }:
        snapshot = event.heures_effectuees_min
    return ModuleProgression(
        module=module,
        progression=metrics,
        dernier_evenement_type=event.type if event is not None else None,
        snapshot_reouverture_minutes=snapshot,
        dernier_examen_type=exam.type if exam is not None else None,
        dernier_examen_date=exam.date if exam is not None else None,
    )


def _session_start_date(occurrences: Iterable[SeanceVersion]) -> Any:
    days = [
        row.date
        for row in occurrences
        if getattr(row, "statut_declaration_courante", None) == "EFFECTUE"
    ]
    return min(days) if days else None


def _module_snapshot(module: Module) -> dict[str, Any]:
    return {
        "statut": module.statut,
        "date_debut": module.date_debut.isoformat() if module.date_debut else None,
        "date_cloture": module.date_cloture.isoformat() if module.date_cloture else None,
        "volume_minutes": module.volume_minutes,
    }


def _audit(
    *,
    actor: Utilisateur | None,
    action: str,
    module: Module,
    request_id: str,
    ip: str | None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    write_audit_entry(
        action=action,
        entity="module",
        entity_id=module.pk,
        actor_id=actor.pk if actor is not None else None,
        actor_type="USER" if actor is not None else "SYSTEM",
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )


def _event_signature_hash(
    *,
    actor: Utilisateur,
    module: Module,
    event_type: str,
    texte: str,
    effective_minutes: int,
    remaining_minutes: int,
    request: HttpRequest,
) -> str:
    session_key = getattr(getattr(request, "session", None), "session_key", None)
    if not isinstance(session_key, str) or not session_key:
        raise ReauthenticationRequired("A current authenticated session is required.")
    session_hash = salted_hmac(
        "pedago-pilot.fin-module.session-reference.v1",
        session_key,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()
    canonical = json.dumps(
        {
            "schema": "fin-module-v1",
            "action": event_type,
            "acteur_id": str(actor.pk),
            "module_id": str(module.pk),
            "observation_ou_justification": texte,
            "heures_effectuees_min": effective_minutes,
            "heures_restantes_min": remaining_minutes,
            "session_reference_hash": session_hash,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return salted_hmac(
        "pedago-pilot.fin-module.signature.v1",
        canonical,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()


def _verify_reauthentication(
    actor: Utilisateur,
    *,
    request: HttpRequest,
    token: str,
) -> None:
    request_actor = getattr(request, "user", None)
    if request_actor is None or getattr(request_actor, "pk", None) != actor.pk:
        raise ReauthenticationRequired("Reauthentication must belong to the action actor.")
    if not verify_reauth_token(request, token):
        raise ReauthenticationRequired("A valid recent reauthentication is required.")


def _event_content_matches(
    event: FinModule,
    *,
    module_id: UUID,
    expected_types: set[str],
    texte: str,
) -> bool:
    return (
        event.module_id == module_id
        and event.type in expected_types
        and event.observation_ou_justification == texte
    )


def _latest_cycle_id(scope: Scope, module_id: UUID) -> str:
    event = select_fin_module_events(scope, module_id=module_id).order_by("-le", "-id").first()
    return str(event.pk) if event is not None else "INITIAL"


def _recipient_ids(module: Module, *, roles: set[str]) -> tuple[UUID, ...]:
    today = timezone.localdate(timezone=BUSINESS_TIME_ZONE)
    assignments = Affectation.objects.for_scope(system_scope()).filter(
        role__in=roles,
        date_debut__lte=today,
        date_fin__isnull=True,
        utilisateur__est_actif=True,
    )
    if roles == {Utilisateur.Role.DELEGUE}:
        assignments = assignments.filter(classe_id=module.classe_id)
    else:
        classe = module.classe
        assignments = assignments.filter(
            Q(classe_id=classe.pk)
            | Q(filiere_id=classe.filiere_id)
            | Q(institution_id=classe.filiere.institution_id)
        )
    return tuple(sorted(set(assignments.values_list("utilisateur_id", flat=True)), key=str))


def _emit_alerts(
    *,
    module: Module,
    role: str,
    type_alerte: str,
    metrics: ProgressionCalculee,
    cycle_id: str,
) -> None:
    recipients = _recipient_ids(module, roles={role})
    payload = {
        "heures_effectuees_min": metrics.effectue_minutes,
        "heures_restantes_min": metrics.restant_minutes,
    }
    for recipient_id in recipients:
        dedup = f"{module.pk}:{cycle_id}:{type_alerte}:{recipient_id}"
        creer_alerte(
            destinataire_id=recipient_id,
            module_id=module.pk,
            type_alerte=type_alerte,
            payload=payload,
            cle_dedup=dedup,
        )


def _alert_for_progression(
    *,
    scope: Scope,
    module: Module,
    previous_status: str,
    metrics: ProgressionCalculee,
    alerts_allowed: bool,
) -> None:
    if not alerts_allowed:
        return
    cycle_id = _latest_cycle_id(scope, module.pk)
    if metrics.statut_calcule == Module.Statut.VOLUME_ATTEINT:
        if previous_status != Module.Statut.VOLUME_ATTEINT:
            _emit_alerts(
                module=module,
                role=Utilisateur.Role.DELEGUE,
                type_alerte=Alerte.Type.FIN_MODULE_A_SIGNALER,
                metrics=metrics,
                cycle_id=cycle_id,
            )
            _emit_alerts(
                module=module,
                role=Utilisateur.Role.DIRECTEUR,
                type_alerte=Alerte.Type.VOLUME_ATTEINT,
                metrics=metrics,
                cycle_id=cycle_id,
            )
    if metrics.depassement_minutes > 0:
        _emit_alerts(
            module=module,
            role=Utilisateur.Role.DIRECTEUR,
            type_alerte=Alerte.Type.DEPASSEMENT_VOLUME,
            metrics=metrics,
            cycle_id=cycle_id,
        )


def _apply_open_progression_cache(
    *,
    scope: Scope,
    actor: Utilisateur | None,
    module: Module,
    metrics: ProgressionCalculee,
    occurrences: tuple[SeanceVersion, ...],
    request_id: str,
    ip: str | None,
) -> None:
    before = _module_snapshot(module)
    previous_status = module.statut
    latest_event = get_latest_fin_module_event(scope, module.pk)
    next_status: str
    next_close_date: date | None
    if latest_event is not None and latest_event.type == FinModule.Type.FIN_NORMALE:
        next_status = Module.Statut.TERMINE
        next_close_date = timezone.localtime(
            latest_event.le,
            timezone=BUSINESS_TIME_ZONE,
        ).date()
    elif latest_event is not None and latest_event.type == FinModule.Type.FIN_ANTICIPEE:
        next_status = Module.Statut.CLOTURE_EXCEPTIONNEL
        next_close_date = timezone.localtime(
            latest_event.le,
            timezone=BUSINESS_TIME_ZONE,
        ).date()
    elif (
        latest_event is not None
        and latest_event.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}
        and not peut_signaler_apres_reouverture(
            metrics.effectue_minutes,
            latest_event.heures_effectuees_min,
        )
    ):
        next_status = Module.Statut.EN_COURS
        next_close_date = None
    else:
        next_status = metrics.statut_calcule
        next_close_date = None
    module.statut = next_status
    module.date_debut = _session_start_date(occurrences)
    module.date_cloture = next_close_date
    changed = before != _module_snapshot(module)
    if changed:
        module.save(update_fields=("statut", "date_debut", "date_cloture", "updated_at"))
        after = _module_snapshot(module)
        after.update(
            {
                "heures_effectuees_min": metrics.effectue_minutes,
                "heures_restantes_min": metrics.restant_minutes,
                "depassement_min": metrics.depassement_minutes,
            }
        )
        _audit(
            actor=actor,
            action="PROGRESSION_MODULE_RECALCULEE",
            module=module,
            request_id=request_id,
            ip=ip,
            before=before,
            after=after,
        )
    _alert_for_progression(
        scope=scope,
        module=module,
        previous_status=previous_status,
        metrics=metrics,
        alerts_allowed=next_status not in CLOSED_STATUSES
        and not (
            latest_event is not None
            and latest_event.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}
            and next_status == Module.Statut.EN_COURS
            and not peut_signaler_apres_reouverture(
                metrics.effectue_minutes,
                latest_event.heures_effectuees_min,
            )
        ),
    )


def _event_snapshot(metrics: ProgressionCalculee) -> dict[str, int]:
    return {
        "heures_effectuees_min": metrics.effectue_minutes,
        "heures_restantes_min": metrics.restant_minutes,
    }


def _recalcule_locked_module(
    *,
    scope: Scope,
    actor: Utilisateur | None,
    module: Module,
    request_id: str,
    ip: str | None,
    maintenant: datetime | None = None,
) -> ProgressionCalculee:
    metrics, occurrences = _metrics_for_module(scope, module, maintenant=maintenant)
    _apply_open_progression_cache(
        scope=scope,
        actor=actor,
        module=module,
        metrics=metrics,
        occurrences=occurrences,
        request_id=request_id,
        ip=ip,
    )
    return metrics


def lister_modules_progression(
    actor: Utilisateur,
    *,
    classe_id: UUID | None = None,
    statut: str | None = None,
) -> list[ModuleProgression]:
    """Return in-scope modules with metrics recalculated from current schedule."""
    scope = _actor_scope(actor)
    if statut is not None and statut not in Module.Statut.values:
        raise ProgressionValidationError("statut is not supported.")
    modules = tuple(select_modules_progression(scope, classe_id=classe_id))
    calculated = _metrics_for_modules(scope, modules)
    latest_events = _latest_events_for_modules(scope, {module.pk for module in modules})
    latest_exams = _latest_exams_for_modules(scope, {module.pk for module in modules})
    result = [
        _module_progression(
            module,
            calculated[module.pk][0],
            latest_events.get(module.pk),
            latest_exams.get(module.pk),
        )
        for module in modules
    ]
    if statut is not None:
        result = [row for row in result if row.statut == statut]
    return result


def detail_module_progression(actor: Utilisateur, module_id: UUID) -> ModuleProgression:
    """Return one module, its schedule snapshots, and its closure/reopen history."""
    scope = _actor_scope(actor)
    module = get_module_progression(scope, module_id)
    metrics, current_occurrences = _metrics_for_module(scope, module)
    event = get_latest_fin_module_event(scope, module.pk)
    latest_exam = _latest_exams_for_modules(scope, {module.pk}).get(module.pk)
    schedule_rows = tuple(select_module_schedule_history(scope, module.pk))
    current_ids = {row.pk for row in current_occurrences}
    return ModuleProgression(
        module=module,
        progression=metrics,
        dernier_evenement_type=event.type if event is not None else None,
        snapshot_reouverture_minutes=(
            event.heures_effectuees_min
            if event is not None
            and event.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}
            else None
        ),
        seances_programmees=current_occurrences,
        historique_programmation=tuple(row for row in schedule_rows if row.pk not in current_ids),
        evenements_fin=tuple(select_fin_module_events(scope, module_id=module.pk)),
        dernier_examen_type=latest_exam.type if latest_exam is not None else None,
        dernier_examen_date=latest_exam.date if latest_exam is not None else None,
    )


def _exam_signature_hash(
    *,
    actor: Utilisateur,
    module: Module,
    exam_id: UUID,
    event_type: str,
    exam_date: date,
    start: time,
    end: time,
    location: str,
    motif: str,
    request: HttpRequest,
) -> str:
    session_key = getattr(getattr(request, "session", None), "session_key", None)
    if not isinstance(session_key, str) or not session_key:
        raise ReauthenticationRequired("A current authenticated session is required.")
    session_hash = salted_hmac(
        "pedago-pilot.exam.session-reference.v1",
        session_key,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()
    canonical = json.dumps(
        {
            "schema": "exam-event-v1",
            "action": event_type,
            "acteur_id": str(actor.pk),
            "module_id": str(module.pk),
            "examen_id": str(exam_id),
            "date": exam_date.isoformat(),
            "heure_debut": start.isoformat(timespec="minutes"),
            "heure_fin": end.isoformat(timespec="minutes"),
            "lieu": location,
            "motif": motif,
            "session_reference_hash": session_hash,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return salted_hmac(
        "pedago-pilot.exam.signature.v1",
        canonical,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()


def _exam_text(value: str, *, field_name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ProgressionValidationError(f"{field_name} must be text.")
    clean = value.strip()
    if len(clean) > maximum:
        raise ProgressionValidationError(f"{field_name} exceeds {maximum} characters.")
    return clean


def _exam_current_time() -> datetime:
    """Return the business clock for exam rules; kept injectable for deterministic checks."""
    return timezone.now()


def _current_exams_for_class(scope: Scope, class_id: UUID) -> dict[UUID, ExamenEvenement]:
    latest: dict[UUID, ExamenEvenement] = {}
    for event in select_exam_events(scope, classe_id=class_id):
        latest[event.examen_id] = event
    return latest


def lister_examens(
    actor: Utilisateur,
    *,
    classe_id: UUID,
    du: date | None = None,
    au: date | None = None,
) -> tuple[ExamenEvenement, ...]:
    """List current exam states in the actor's class scope, omitting cancelled exams."""
    if actor.role not in {
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.DELEGUE,
        Utilisateur.Role.ADMIN_PLATEFORME,
    }:
        raise PolicyViolation("The actor's role cannot read exam events.")
    scope = _actor_scope(actor)
    from apps.referentiel.selectors import get_class

    get_class(scope, classe_id)
    if du is not None and au is not None and au < du:
        raise ProgressionValidationError("The exam range end must not be before its start.")
    current = _current_exams_for_class(scope, classe_id)
    rows = [
        event
        for event in current.values()
        if event.type != ExamenEvenement.Type.ANNULE
        and (du is None or event.date >= du)
        and (au is None or event.date <= au)
    ]
    return tuple(sorted(rows, key=lambda row: (row.date, row.heure_debut, str(row.pk))))


def _check_exam_slot(
    *,
    scope: Scope,
    classe: Classe,
    exam_date: date,
    start: time,
    end: time,
    current_exams: dict[UUID, ExamenEvenement],
    exclude_exam_id: UUID | None = None,
) -> None:
    if end <= start:
        raise ProgressionValidationError("The exam end time must follow its start time.")
    if any(
        session.heure_debut < end and session.heure_fin > start
        for session in select_occurrences(scope).filter(
            version__programmation__classe_id=classe.pk,
            date=exam_date,
        )
    ):
        raise ProgressionConflict("The exam overlaps an official class session.")
    for exam_id, event in current_exams.items():
        if exam_id == exclude_exam_id or event.type not in {
            ExamenEvenement.Type.PROGRAMME,
            ExamenEvenement.Type.REPROGRAMME,
        }:
            continue
        if event.date == exam_date and event.heure_debut < end and event.heure_fin > start:
            raise ProgressionConflict("The exam overlaps another scheduled exam in this class.")


@transaction.atomic
def planifier_examen(
    actor: Utilisateur,
    *,
    module_id: UUID,
    exam_date: date,
    start: time,
    end: time,
    location: str = "",
    idempotency_key: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> ExamenEvenement:
    """Schedule a class exam for one normally completed module and preserve evidence."""
    request_id = _request_id(request_id)
    module_uuid = _uuid(module_id, "module_id")
    key = _uuid(idempotency_key, "cle_idempotence")
    clean_location = _exam_text(location, field_name="lieu", maximum=120)
    scope, classe, module = _lock_module_context(
        actor,
        module_uuid,
        role=Utilisateur.Role.DIRECTEUR,
    )
    from apps.referentiel.selectors import get_annee

    academic_year = get_annee(scope, classe.annee_academique_id)
    if exam_date < academic_year.date_debut or (
        academic_year.date_fin is not None and exam_date > academic_year.date_fin
    ):
        raise ProgressionValidationError("The exam date is outside the class academic year.")
    _reauth_context(actor, reauth_token=reauth_token, reauth_request=reauth_request)
    replay = get_exam_event_by_key(scope, actor_id=actor.pk, idempotency_key=key)
    if replay is not None:
        if (
            replay.type == ExamenEvenement.Type.PROGRAMME
            and replay.module_id == module.pk
            and replay.date == exam_date
            and replay.heure_debut == start
            and replay.heure_fin == end
            and replay.lieu == clean_location
        ):
            return replay
        raise ProgressionConflict("The idempotency key was already used with other exam data.")

    if exam_date < timezone.localdate(timezone=BUSINESS_TIME_ZONE):
        raise ProgressionValidationError("A new exam cannot be scheduled in the past.")
    if any(value is None for value in (start, end)) or any(
        clock.tzinfo is not None or clock.second or clock.microsecond for clock in (start, end)
    ):
        raise ProgressionValidationError("Exam times must use local minute precision.")
    scheduled_start = datetime.combine(exam_date, start, tzinfo=BUSINESS_TIME_ZONE)
    if scheduled_start <= _exam_current_time():
        raise ProgressionValidationError("A new exam must be scheduled after the current time.")

    state = detail_module_progression(actor, module.pk)
    # An exceptional closure is a completed module for exam scheduling only;
    # its distinct lifecycle status remains unchanged in progression and reports.
    if state.statut not in CLOSED_STATUSES:
        raise ProgressionValidationError(
            "Only a completed or exceptionally closed module can receive an exam."
        )

    current_exams = _current_exams_for_class(scope, classe.pk)
    if any(
        event.module_id == module.pk
        and event.type in {ExamenEvenement.Type.PROGRAMME, ExamenEvenement.Type.COMPOSE}
        for event in current_exams.values()
    ):
        raise ProgressionConflict("This completed module already has an exam record.")
    _check_exam_slot(
        scope=scope,
        classe=classe,
        exam_date=exam_date,
        start=start,
        end=end,
        current_exams=current_exams,
    )

    exam_id = uuid.uuid4()
    signature = _exam_signature_hash(
        actor=actor,
        module=module,
        exam_id=exam_id,
        event_type=ExamenEvenement.Type.PROGRAMME,
        exam_date=exam_date,
        start=start,
        end=end,
        location=clean_location,
        motif="",
        request=reauth_request,
    )
    event = ExamenEvenement.unscoped.create(
        examen_id=exam_id,
        classe=classe,
        module=module,
        type=ExamenEvenement.Type.PROGRAMME,
        date=exam_date,
        heure_debut=start,
        heure_fin=end,
        lieu=clean_location,
        acteur=actor,
        signature_hash=signature,
        cle_idempotence=key,
    )
    write_audit_entry(
        action="EXAMEN_PROGRAMME",
        entity="examen",
        entity_id=exam_id,
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        before=None,
        after={
            "event_id": str(event.pk),
            "classe_id": str(classe.pk),
            "module_id": str(module.pk),
            "date": exam_date.isoformat(),
            "heure_debut": start.isoformat(timespec="minutes"),
            "heure_fin": end.isoformat(timespec="minutes"),
            "lieu": clean_location,
        },
    )
    return event


@transaction.atomic
def marquer_examen_compose(
    actor: Utilisateur,
    *,
    exam_id: UUID,
    idempotency_key: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> ExamenEvenement:
    """Record that the scheduled assessment was taken, without changing module history."""
    request_id = _request_id(request_id)
    exam_uuid = _uuid(exam_id, "examen_id")
    key = _uuid(idempotency_key, "cle_idempotence")
    scope = _actor_scope(actor, role=Utilisateur.Role.DIRECTEUR)
    initial = get_latest_exam_event(scope, exam_uuid)
    if initial is None:
        raise Http404
    scope, classe, module = _lock_module_context(
        actor,
        initial.module_id,
        role=Utilisateur.Role.DIRECTEUR,
    )
    _reauth_context(actor, reauth_token=reauth_token, reauth_request=reauth_request)
    replay = get_exam_event_by_key(scope, actor_id=actor.pk, idempotency_key=key)
    if replay is not None:
        if replay.examen_id == exam_uuid and replay.type == ExamenEvenement.Type.COMPOSE:
            return replay
        raise ProgressionConflict("The idempotency key was already used with another exam action.")

    latest = get_latest_exam_event(scope, exam_uuid)
    if latest is None or latest.classe_id != classe.pk or latest.module_id != module.pk:
        raise Http404
    if latest.type != ExamenEvenement.Type.PROGRAMME:
        raise ProgressionConflict("Only a scheduled exam can be marked as composed.")
    if detail_module_progression(actor, module.pk).statut not in CLOSED_STATUSES:
        raise ProgressionConflict("The module is no longer completed or exceptionally closed.")
    if (
        datetime.combine(latest.date, latest.heure_fin, tzinfo=BUSINESS_TIME_ZONE)
        > _exam_current_time()
    ):
        raise ProgressionValidationError("An exam cannot be marked composed before it has ended.")

    signature = _exam_signature_hash(
        actor=actor,
        module=module,
        exam_id=exam_uuid,
        event_type=ExamenEvenement.Type.COMPOSE,
        exam_date=latest.date,
        start=latest.heure_debut,
        end=latest.heure_fin,
        location=latest.lieu,
        motif="",
        request=reauth_request,
    )
    event = ExamenEvenement.unscoped.create(
        examen_id=exam_uuid,
        classe=classe,
        module=module,
        type=ExamenEvenement.Type.COMPOSE,
        date=latest.date,
        heure_debut=latest.heure_debut,
        heure_fin=latest.heure_fin,
        lieu=latest.lieu,
        motif=latest.motif,
        acteur=actor,
        signature_hash=signature,
        cle_idempotence=key,
    )
    write_audit_entry(
        action="EXAMEN_COMPOSE",
        entity="examen",
        entity_id=exam_uuid,
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        before={"event_id": str(latest.pk), "etat": latest.type},
        after={
            "event_id": str(event.pk),
            "classe_id": str(classe.pk),
            "module_id": str(module.pk),
            "date": latest.date.isoformat(),
            "etat": event.type,
        },
    )
    return event


@transaction.atomic
def annuler_examen(
    actor: Utilisateur,
    *,
    exam_id: UUID,
    motif: str,
    idempotency_key: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> ExamenEvenement:
    """Cancel a scheduled exam by appending a reasoned event; preserve earlier schedules."""
    request_id = _request_id(request_id)
    exam_uuid = _uuid(exam_id, "examen_id")
    key = _uuid(idempotency_key, "cle_idempotence")
    clean_motif = _exam_text(motif, field_name="motif", maximum=500)
    if not clean_motif:
        raise ProgressionValidationError("A cancellation reason is required.")
    scope = _actor_scope(actor, role=Utilisateur.Role.DIRECTEUR)
    initial = get_latest_exam_event(scope, exam_uuid)
    if initial is None:
        raise Http404
    scope, classe, module = _lock_module_context(
        actor,
        initial.module_id,
        role=Utilisateur.Role.DIRECTEUR,
    )
    _reauth_context(actor, reauth_token=reauth_token, reauth_request=reauth_request)
    replay = get_exam_event_by_key(scope, actor_id=actor.pk, idempotency_key=key)
    if replay is not None:
        if (
            replay.examen_id == exam_uuid
            and replay.type == ExamenEvenement.Type.ANNULE
            and replay.motif == clean_motif
        ):
            return replay
        raise ProgressionConflict("The idempotency key was already used with another exam action.")
    latest = get_latest_exam_event(scope, exam_uuid)
    if latest is None or latest.classe_id != classe.pk or latest.module_id != module.pk:
        raise Http404
    if latest.type != ExamenEvenement.Type.PROGRAMME:
        raise ProgressionConflict("Only a scheduled exam can be cancelled.")
    signature = _exam_signature_hash(
        actor=actor,
        module=module,
        exam_id=exam_uuid,
        event_type=ExamenEvenement.Type.ANNULE,
        exam_date=latest.date,
        start=latest.heure_debut,
        end=latest.heure_fin,
        location=latest.lieu,
        motif=clean_motif,
        request=reauth_request,
    )
    event = ExamenEvenement.unscoped.create(
        examen_id=exam_uuid,
        classe=classe,
        module=module,
        type=ExamenEvenement.Type.ANNULE,
        date=latest.date,
        heure_debut=latest.heure_debut,
        heure_fin=latest.heure_fin,
        lieu=latest.lieu,
        motif=clean_motif,
        acteur=actor,
        signature_hash=signature,
        cle_idempotence=key,
    )
    write_audit_entry(
        action="EXAMEN_ANNULE",
        entity="examen",
        entity_id=exam_uuid,
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        before={"event_id": str(latest.pk), "etat": latest.type},
        after={"event_id": str(event.pk), "motif": clean_motif},
    )
    return event


@transaction.atomic
def alerter_fin_module_annoncee(
    *,
    scope: Scope,
    module_id: UUID,
    occurrence_id: UUID,
    programmation_version_id: UUID,
) -> tuple[Alerte, ...]:
    """Notify the class delegate about an official end marker without closing it."""
    module = get_module_progression(scope, module_id)
    metrics, _occurrences = _metrics_for_module(scope, module)
    payload = {
        "heures_effectuees_min": metrics.effectue_minutes,
        "heures_restantes_min": metrics.restant_minutes,
    }
    alerts: list[Alerte] = []
    for recipient_id in _recipient_ids(module, roles={Utilisateur.Role.DELEGUE}):
        dedup_key = (
            f"{module.pk}:{programmation_version_id}:{occurrence_id}:FIN_ANNONCEE:{recipient_id}"
        )
        alerts.append(
            creer_alerte(
                destinataire_id=recipient_id,
                module_id=module.pk,
                type_alerte=Alerte.Type.FIN_MODULE_A_SIGNALER,
                payload=payload,
                cle_dedup=dedup_key,
            )
        )
    return tuple(alerts)


@transaction.atomic
def recalculer_modules_apres_declaration(
    *,
    actor: Utilisateur,
    scope: Scope,
    classe: Classe,
    module_ids: Iterable[UUID],
    request_id: str,
    ip: str | None,
) -> tuple[ModuleProgression, ...]:
    """Recompute affected modules inside the already class-locked EP-5 transaction."""
    _request_id(request_id)
    unique_ids = tuple(sorted(set(module_ids), key=str))
    results: list[ModuleProgression] = []
    for module_id in unique_ids:
        visible = get_module_progression(scope, module_id)
        if visible.classe_id != classe.pk:
            raise Http404
        module = lock_module(scope, module_id)
        metrics = _recalcule_locked_module(
            scope=scope,
            actor=actor,
            module=module,
            request_id=request_id,
            ip=ip,
        )
        event = get_latest_fin_module_event(scope, module.pk)
        results.append(_module_progression(module, metrics, event))
    return tuple(results)


def _reauth_context(
    actor: Utilisateur,
    *,
    reauth_token: str,
    reauth_request: HttpRequest,
) -> None:
    _verify_reauthentication(actor, request=reauth_request, token=reauth_token)


@transaction.atomic
def signaler_fin_module(
    actor: Utilisateur,
    module_id: UUID,
    *,
    observation: str = "",
    cle_idempotence: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> FinModule:
    """Let the active class delegate signal normal or exceptional module end."""
    request_id = _request_id(request_id)
    module_uuid = _uuid(module_id, "module_id")
    key = _uuid(cle_idempotence, "cle_idempotence")
    clean_observation = _clean_event_text(observation, "observation")
    scope, _classe, module = _lock_module_context(
        actor,
        module_uuid,
        role=Utilisateur.Role.DELEGUE,
    )
    _reauth_context(actor, reauth_token=reauth_token, reauth_request=reauth_request)
    existing = get_fin_module_by_key(scope, actor_id=actor.pk, cle_idempotence=key)
    if existing is not None:
        if _event_content_matches(
            existing,
            module_id=module.pk,
            expected_types={FinModule.Type.FIN_NORMALE, FinModule.Type.FIN_ANTICIPEE},
            texte=clean_observation,
        ):
            return existing
        raise ProgressionConflict("The idempotency key was already used with other content.")
    latest_event = get_latest_fin_module_event(scope, module.pk)
    if latest_event is not None and latest_event.type in {
        FinModule.Type.FIN_NORMALE,
        FinModule.Type.FIN_ANTICIPEE,
    }:
        raise ProgressionConflict("A closed module must be reopened before another end signal.")

    metrics, occurrences = _metrics_for_module(scope, module)
    if (
        latest_event is not None
        and latest_event.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}
        and not peut_signaler_apres_reouverture(
            metrics.effectue_minutes,
            latest_event.heures_effectuees_min,
        )
    ):
        raise ProgressionConflict("At least one new effective minute is required after reopening.")
    if metrics.effectue_minutes < module.volume_minutes and not clean_observation:
        raise ProgressionValidationError("observation is required for an exceptional finish.")
    event_type = (
        FinModule.Type.FIN_NORMALE
        if metrics.effectue_minutes >= module.volume_minutes
        else FinModule.Type.FIN_ANTICIPEE
    )
    remaining = metrics.restant_minutes
    signature_hash = _event_signature_hash(
        actor=actor,
        module=module,
        event_type=event_type,
        texte=clean_observation,
        effective_minutes=metrics.effectue_minutes,
        remaining_minutes=remaining,
        request=reauth_request,
    )
    before = _module_snapshot(module)
    try:
        with transaction.atomic():
            event = FinModule.unscoped.create(
                module=module,
                type=event_type,
                observation_ou_justification=clean_observation,
                heures_effectuees_min=metrics.effectue_minutes,
                heures_restantes_min=remaining,
                acteur_type=FinModule.ActorType.USER,
                acteur=actor,
                signature_hash=signature_hash,
                cle_idempotence=key,
            )
    except IntegrityError as exc:
        replay = get_fin_module_by_key(scope, actor_id=actor.pk, cle_idempotence=key)
        if replay is not None and _event_content_matches(
            replay,
            module_id=module.pk,
            expected_types={FinModule.Type.FIN_NORMALE, FinModule.Type.FIN_ANTICIPEE},
            texte=clean_observation,
        ):
            return replay
        raise ProgressionConflict("The module end event conflicts with another request.") from exc

    module.statut = (
        Module.Statut.TERMINE
        if event_type == FinModule.Type.FIN_NORMALE
        else Module.Statut.CLOTURE_EXCEPTIONNEL
    )
    module.date_debut = _session_start_date(occurrences)
    module.date_cloture = timezone.localdate(timezone=BUSINESS_TIME_ZONE)
    module.save(update_fields=("statut", "date_debut", "date_cloture", "updated_at"))
    after = _module_snapshot(module)
    after.update(_event_snapshot(metrics))
    after["fin_module_event_id"] = str(event.pk)
    _audit(
        actor=actor,
        action="MODULE_FIN_SIGNALEE",
        module=module,
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )
    _emit_alerts(
        module=module,
        role=Utilisateur.Role.DIRECTEUR,
        type_alerte=Alerte.Type.FIN_MODULE_SIGNALEE,
        metrics=metrics,
        cycle_id=str(event.pk),
    )
    return event


@transaction.atomic
def rouvrir_module(
    actor: Utilisateur,
    module_id: UUID,
    *,
    justification: str,
    cle_idempotence: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> FinModule:
    """Let the assigned director manually reopen a closed module."""
    request_id = _request_id(request_id)
    module_uuid = _uuid(module_id, "module_id")
    key = _uuid(cle_idempotence, "cle_idempotence")
    clean_justification = _clean_event_text(justification, "justification")
    if not clean_justification:
        raise ProgressionValidationError("justification is required.")
    scope, _classe, module = _lock_module_context(
        actor,
        module_uuid,
        role=Utilisateur.Role.DIRECTEUR,
    )
    _reauth_context(actor, reauth_token=reauth_token, reauth_request=reauth_request)
    existing = get_fin_module_by_key(scope, actor_id=actor.pk, cle_idempotence=key)
    if existing is not None:
        if _event_content_matches(
            existing,
            module_id=module.pk,
            expected_types={FinModule.Type.REOUVERTURE},
            texte=clean_justification,
        ):
            return existing
        raise ProgressionConflict("The idempotency key was already used with other content.")
    latest_event = get_latest_fin_module_event(scope, module.pk)
    if latest_event is None or latest_event.type not in {
        FinModule.Type.FIN_NORMALE,
        FinModule.Type.FIN_ANTICIPEE,
    }:
        raise ProgressionConflict("Only a closed module can be manually reopened.")

    metrics, _occurrences = _metrics_for_module(scope, module)
    signature_hash = _event_signature_hash(
        actor=actor,
        module=module,
        event_type=FinModule.Type.REOUVERTURE,
        texte=clean_justification,
        effective_minutes=metrics.effectue_minutes,
        remaining_minutes=metrics.restant_minutes,
        request=reauth_request,
    )
    before = _module_snapshot(module)
    try:
        with transaction.atomic():
            event = FinModule.unscoped.create(
                module=module,
                type=FinModule.Type.REOUVERTURE,
                observation_ou_justification=clean_justification,
                heures_effectuees_min=metrics.effectue_minutes,
                heures_restantes_min=metrics.restant_minutes,
                acteur_type=FinModule.ActorType.USER,
                acteur=actor,
                signature_hash=signature_hash,
                cle_idempotence=key,
            )
    except IntegrityError as exc:
        replay = get_fin_module_by_key(scope, actor_id=actor.pk, cle_idempotence=key)
        if replay is not None and _event_content_matches(
            replay,
            module_id=module.pk,
            expected_types={FinModule.Type.REOUVERTURE},
            texte=clean_justification,
        ):
            return replay
        raise ProgressionConflict(
            "The module reopening event conflicts with another request."
        ) from exc

    module.statut = Module.Statut.EN_COURS
    module.date_cloture = None
    module.save(update_fields=("statut", "date_cloture", "updated_at"))
    after = _module_snapshot(module)
    after.update(_event_snapshot(metrics))
    after["fin_module_event_id"] = str(event.pk)
    _audit(
        actor=actor,
        action="MODULE_REOUVERT_MANUELLEMENT",
        module=module,
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )
    _alert_for_reopening(module=module, metrics=metrics, event_id=event.pk)
    return event


def _alert_for_reopening(*, module: Module, metrics: ProgressionCalculee, event_id: UUID) -> None:
    for role in (Utilisateur.Role.DELEGUE, Utilisateur.Role.DIRECTEUR):
        _emit_alerts(
            module=module,
            role=role,
            type_alerte=Alerte.Type.MODULE_REOUVERTURE,
            metrics=metrics,
            cycle_id=str(event_id),
        )


@transaction.atomic
def reouvrir_modules_auto(
    *,
    scope: Scope,
    module_ids: Iterable[UUID],
    programmation_version_id: UUID,
    request_id: str,
    ip: str | None,
) -> tuple[FinModule, ...]:
    """Auto-reopen closed modules for newly added occurrences in a published version.

    The EP-4 publisher has already locked the class row and made this version
    current in the same outer transaction. Module locks are taken in UUID order.
    """
    request_id = _request_id(request_id)
    version_id = _uuid(programmation_version_id, "programmation_version_id")
    ids = tuple(sorted(set(module_ids), key=str))
    if not ids:
        return ()
    visible = tuple(get_module_progression(scope, module_id) for module_id in ids)
    class_ids = {module.classe_id for module in visible}
    if len(class_ids) != 1:
        raise ProgressionConflict("One publication can auto-reopen modules from one class only.")
    classe = lock_class(scope, next(iter(class_ids)))
    if not classe.est_active:
        raise ProgressionConflict("A module in an inactive class cannot be reopened.")

    events: list[FinModule] = []
    for module_id in ids:
        module = lock_module(scope, module_id)
        if module.classe_id not in class_ids:
            raise Http404
        latest_event = get_latest_fin_module_event(scope, module.pk)
        if latest_event is None or latest_event.type not in {
            FinModule.Type.FIN_NORMALE,
            FinModule.Type.FIN_ANTICIPEE,
        }:
            continue
        idempotency_key = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"pedago-pilot:reopen:{version_id}:{module.pk}",
        )
        existing = get_fin_module_by_key(
            scope,
            actor_id=None,
            cle_idempotence=idempotency_key,
        )
        if existing is not None:
            events.append(existing)
            continue
        metrics, _occurrences = _metrics_for_module(scope, module)
        before = _module_snapshot(module)
        try:
            with transaction.atomic():
                event = FinModule.unscoped.create(
                    module=module,
                    type=FinModule.Type.REOUVERTURE_AUTO,
                    observation_ou_justification="",
                    heures_effectuees_min=metrics.effectue_minutes,
                    heures_restantes_min=metrics.restant_minutes,
                    acteur_type=FinModule.ActorType.SYSTEME,
                    acteur=None,
                    signature_hash="",
                    cle_idempotence=idempotency_key,
                )
        except IntegrityError as exc:
            replay = get_fin_module_by_key(
                scope,
                actor_id=None,
                cle_idempotence=idempotency_key,
            )
            if replay is None:
                raise ProgressionConflict(
                    "The automatic reopening event conflicts with another request."
                ) from exc
            event = replay
        module.statut = Module.Statut.EN_COURS
        module.date_cloture = None
        module.save(update_fields=("statut", "date_cloture", "updated_at"))
        after = _module_snapshot(module)
        after.update(_event_snapshot(metrics))
        after["fin_module_event_id"] = str(event.pk)
        after["programmation_version_id"] = str(version_id)
        _audit(
            actor=None,
            action="MODULE_REOUVERT_AUTOMATIQUEMENT",
            module=module,
            request_id=request_id,
            ip=ip,
            before=before,
            after=after,
        )
        _alert_for_reopening(module=module, metrics=metrics, event_id=event.pk)
        events.append(event)
    return tuple(events)
