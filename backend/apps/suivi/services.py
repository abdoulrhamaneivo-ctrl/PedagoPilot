"""Transactional use cases for signing, correcting, and tracing declarations."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.http import Http404, HttpRequest
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.accounts.selectors import lock_active_assignments_for_class
from apps.accounts.services.authentication import verify_reauth_token
from apps.audit.services import write_audit_entry
from apps.planning.models import ProgrammationHebdo, SeanceVersion
from apps.planning.selectors import (
    lock_annee,
    lock_class,
    lock_programmation,
    lock_programmation_version,
    lock_seance_identities,
    select_occurrences,
    select_programmations,
)
from apps.referentiel.models import Classe
from apps.suivi.domain import (
    BUSINESS_TIME_ZONE,
    MAX_RECTIFICATION_REASON_LENGTH,
    SIGNATURE_SCHEMA_VERSION,
    DeclarationInput,
    DeclarationValidationError,
    ReauthenticationRequired,
    declaration_content_hash,
    declaration_signature_hash,
    effective_minutes,
    normalize_declaration,
    normalize_declarations,
    session_has_started,
    session_is_late,
)
from apps.suivi.models import Declaration, DeclarationLot, RattrapageAdministratif
from apps.suivi.selectors import (
    get_current_declaration,
    get_declaration,
    get_declaration_lot_by_key,
    lock_current_declaration,
    lock_declaration,
    lock_occurrences,
    select_lot_declarations,
)
from apps.suivi.selectors import (
    get_declaration_history as select_declaration_history,
)


class DeclarationConflict(RuntimeError):
    """Raised when a signed declaration conflicts with an existing state."""


def _actor_scope(actor: Utilisateur, *, allowed_role: str) -> Scope:
    if not actor.is_active or actor.role != allowed_role:
        raise PolicyViolation("The actor's role cannot perform this operation.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("The actor has no active assignment for this operation.")
    return scope


def _request_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DeclarationValidationError("request_id is required for an audited operation.")
    return value


def _lock_actor_assignment_for_class(
    actor: Utilisateur,
    *,
    role: str,
    classe: Classe,
) -> None:
    """Revalidate and lock the live assignment after taking the class lock."""
    assignments = lock_active_assignments_for_class(
        actor_id=actor.pk,
        role=role,
        classe_id=classe.pk,
        filiere_id=classe.filiere_id,
        institution_id=classe.filiere.institution_id,
    )
    if not assignments:
        raise Http404


def _uuid(value: UUID | str, field_name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise DeclarationValidationError(f"{field_name} must be a UUID.")
    try:
        return UUID(value)
    except ValueError as exc:
        raise DeclarationValidationError(f"{field_name} must be a UUID.") from exc


def _local_date(value: date | str) -> date:
    if isinstance(value, datetime):
        raise DeclarationValidationError("date must be a local calendar date.")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise DeclarationValidationError("date must be an ISO date.") from exc
    raise DeclarationValidationError("date must be a local calendar date.")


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


def _canonical_declaration_input(value: DeclarationInput) -> dict[str, Any]:
    return {
        "seance_id": str(value.seance_id),
        "statut": value.statut,
        "observation": value.observation,
        "date_report": value.date_report.isoformat() if value.date_report else None,
        "heure_debut_report": (
            value.heure_debut_report.isoformat(timespec="minutes")
            if value.heure_debut_report
            else None
        ),
        "heure_fin_report": (
            value.heure_fin_report.isoformat(timespec="minutes")
            if value.heure_fin_report
            else None
        ),
    }


def _normalized_batch(
    declarations: Iterable[DeclarationInput | Mapping[str, Any]],
) -> tuple[DeclarationInput, ...]:
    try:
        return normalize_declarations(declarations)
    except DeclarationValidationError:
        raise
    except (TypeError, ValueError) as exc:
        raise DeclarationValidationError("The declaration batch is invalid.") from exc


def _lot_content_hash(
    *,
    classe_id: UUID,
    session_date: date,
    declarations: tuple[DeclarationInput, ...],
    operation: str = "SIGNATURE_LOT_V1",
    reference_id: UUID | None = None,
) -> str:
    content: dict[str, Any] = {
        "operation": operation,
        "classe_id": str(classe_id),
        "date": session_date.isoformat(),
        "declarations": [_canonical_declaration_input(item) for item in declarations],
    }
    if reference_id is not None:
        content["rectifie_declaration_id"] = str(reference_id)
    return declaration_content_hash(content)


def _lookup_idempotent_lot(
    *,
    scope: Scope,
    actor: Utilisateur,
    key: UUID,
    content_hash: str,
) -> DeclarationLot | None:
    existing = get_declaration_lot_by_key(
        scope,
        delegue_id=actor.pk,
        cle_idempotence=key,
    )
    if existing is None:
        return None
    if existing.contenu_hash != content_hash:
        raise DeclarationConflict("The idempotency key was already used with different content.")
    return existing


def _lookup_idempotent_rectification(
    *,
    scope: Scope,
    actor: Utilisateur,
    key: UUID,
    content_hash: str,
    previous_declaration_id: UUID,
) -> Declaration | None:
    lot = _lookup_idempotent_lot(
        scope=scope,
        actor=actor,
        key=key,
        content_hash=content_hash,
    )
    if lot is None:
        return None
    corrected = select_lot_declarations(scope, lot.pk).filter(
        rectifie_declaration_id=previous_declaration_id
    ).first()
    if corrected is None:
        raise DeclarationConflict("The idempotency key has no matching correction.")
    return corrected


def _session_reference_hash(request: HttpRequest) -> str:
    session = getattr(request, "session", None)
    session_key = getattr(session, "session_key", None)
    if not isinstance(session_key, str) or not session_key:
        raise ReauthenticationRequired("A current authenticated session is required to sign.")
    return salted_hmac(
        "pedago-pilot.declaration.session-reference.v1",
        session_key,
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).hexdigest()


def _verify_signing_request(
    actor: Utilisateur,
    *,
    request: HttpRequest,
    reauth_token: str,
) -> tuple[str, str]:
    request_actor = getattr(request, "user", None)
    if request_actor is None or getattr(request_actor, "pk", None) != actor.pk:
        raise ReauthenticationRequired("Reauthentication must belong to the signing actor.")
    if not verify_reauth_token(request, reauth_token):
        raise ReauthenticationRequired("A valid recent reauthentication is required to sign.")
    session_hash = _session_reference_hash(request)
    user_agent = request.META.get("HTTP_USER_AGENT", "")
    if not isinstance(user_agent, str):
        raise DeclarationValidationError("user_agent must be text.")
    user_agent = user_agent.strip()
    if len(user_agent) > 512:
        raise DeclarationValidationError("user_agent exceeds 512 characters.")
    return session_hash, user_agent


def _lock_session_context(
    *,
    scope: Scope,
    classe: Classe,
    session_date: date,
    session_ids: tuple[UUID, ...],
) -> tuple[Classe, tuple[SeanceVersion, ...]]:
    """Take year/program/version/identity/occurrence locks after the class lock."""
    lock_annee(scope, classe.annee_academique_id)

    requested_ids = set(session_ids)
    visible_history = tuple(
        select_occurrences(scope, include_history=True)
        .filter(seance_id__in=requested_ids)
        .select_related("version__programmation__classe")
    )
    visible_identity_ids = {row.seance_id for row in visible_history}
    if visible_identity_ids != requested_ids:
        raise Http404
    if any(row.version.programmation.classe_id != classe.pk for row in visible_history):
        raise Http404

    current_before_lock = tuple(
        select_occurrences(scope)
        .filter(
            seance_id__in=requested_ids,
            date=session_date,
            version__programmation__classe_id=classe.pk,
        )
        .select_related(
            "seance",
            "version",
            "version__programmation",
            "version__programmation__classe",
            "version__programmation__annee_academique",
            "module",
        )
        .order_by("seance_id", "pk")
    )
    if (
        len(current_before_lock) != len(requested_ids)
        or {row.seance_id for row in current_before_lock} != requested_ids
    ):
        raise DeclarationConflict("Every declared session must be current on the requested day.")

    programs: dict[UUID, ProgrammationHebdo] = {}
    version_programs: dict[UUID, UUID] = {}
    for occurrence in current_before_lock:
        version_programs[occurrence.version_id] = occurrence.version.programmation_id
    for program_id in sorted(set(version_programs.values()), key=str):
        programs[program_id] = lock_programmation(scope, program_id)
    for version_id, program_id in sorted(
        version_programs.items(),
        key=lambda pair: (str(pair[1]), str(pair[0])),
    ):
        lock_programmation_version(scope, program_id, version_id)

    locked_identities = tuple(lock_seance_identities(scope, session_ids))
    if len(locked_identities) != len(requested_ids):
        raise EntityNotFound("One or more session identities were not found.")

    fresh = tuple(
        select_occurrences(scope)
        .filter(
            seance_id__in=requested_ids,
            date=session_date,
            version__programmation__classe_id=classe.pk,
        )
        .select_related(
            "seance",
            "version",
            "version__programmation",
            "version__programmation__classe",
            "module",
        )
        .order_by("seance_id", "pk")
    )
    if len(fresh) != len(requested_ids) or {row.seance_id for row in fresh} != requested_ids:
        raise DeclarationConflict("A session stopped being current during signing.")
    if any(programs.get(row.version.programmation_id) is None for row in fresh):
        raise DeclarationConflict("The weekly programme changed during signing.")
    if any(
        programs[row.version.programmation_id].version_courante_id != row.version_id
        for row in fresh
    ):
        raise DeclarationConflict("A session stopped being official during signing.")

    occurrence_ids = tuple(row.pk for row in fresh)
    locked_occurrences = tuple(lock_occurrences(scope, occurrence_ids))
    if len(locked_occurrences) != len(set(occurrence_ids)):
        raise EntityNotFound("One or more current session occurrences could not be locked.")
    return classe, fresh


def _signature_payload(
    *,
    actor: Utilisateur,
    classe: Classe,
    occurrence: SeanceVersion,
    declaration: DeclarationInput,
    version: int,
    tardive: bool,
    signed_at: datetime,
    ip: str | None,
    user_agent: str,
    session_reference_hash: str,
) -> dict[str, Any]:
    module = occurrence.module
    payload: dict[str, Any] = {
        "schema_version": SIGNATURE_SCHEMA_VERSION,
        "hash_algorithm": "HMAC-SHA256",
        "actor": {"id": str(actor.pk), "name": actor.nom},
        "class": {"id": str(classe.pk), "name": classe.nom},
        "session": {
            "id": str(occurrence.seance_id),
            "date": occurrence.date.isoformat(),
            "heure_debut": occurrence.heure_debut.isoformat(timespec="minutes"),
            "heure_fin": occurrence.heure_fin.isoformat(timespec="minutes"),
            "module_id": str(occurrence.module_id) if occurrence.module_id else None,
            "module": (
                module.intitule_officiel
                if module is not None
                else occurrence.intitule_source
            ),
        },
        "declaration": {
            "statut": declaration.statut,
            "observation": declaration.observation,
            "version": version,
            "tardive": tardive,
            "date_report": declaration.date_report.isoformat() if declaration.date_report else None,
            "heure_debut_report": (
                declaration.heure_debut_report.isoformat(timespec="minutes")
                if declaration.heure_debut_report
                else None
            ),
            "heure_fin_report": (
                declaration.heure_fin_report.isoformat(timespec="minutes")
                if declaration.heure_fin_report
                else None
            ),
        },
        "signed_at_utc": signed_at.astimezone(UTC).isoformat(),
        "signed_at_local": timezone.localtime(
            signed_at,
            timezone=BUSINESS_TIME_ZONE,
        ).isoformat(),
        "ip": ip,
        "user_agent": user_agent,
        "auth_method": DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        "session_reference_hash": session_reference_hash,
    }
    return payload


def _update_followup_cache(
    occurrence: SeanceVersion,
    *,
    status: str,
    updated_at: datetime,
) -> None:
    updated = SeanceVersion.unscoped.filter(pk=occurrence.pk).update(
        statut_suivi=status,
        updated_at=updated_at,
    )
    if updated != 1:
        raise DeclarationConflict("The session follow-up cache could not be updated.")


def sign_declaration_lot(
    actor: Utilisateur,
    *,
    classe_id: UUID,
    date: date | str,
    declarations: Iterable[DeclarationInput | Mapping[str, Any]],
    cle_idempotence: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> DeclarationLot:
    """Sign one or more current sessions for a single class-local day."""
    actor_scope = _actor_scope(actor, allowed_role=Utilisateur.Role.DELEGUE)
    request_id = _request_id(request_id)
    class_id = _uuid(classe_id, "classe_id")
    session_date = _local_date(date)
    idempotency_key = _uuid(cle_idempotence, "cle_idempotence")
    normalized = _normalized_batch(declarations)
    session_ids = tuple(item.seance_id for item in normalized)
    content_hash = _lot_content_hash(
        classe_id=class_id,
        session_date=session_date,
        declarations=normalized,
    )

    with transaction.atomic():
        classe = lock_class(actor_scope, class_id)
        if not classe.est_active:
            raise DeclarationValidationError("CLASS_NOT_ACTIVE")
        _lock_actor_assignment_for_class(
            actor,
            role=Utilisateur.Role.DELEGUE,
            classe=classe,
        )
        # Revalidate authorization before returning an idempotent replay.
        replay = _lookup_idempotent_lot(
            scope=actor_scope,
            actor=actor,
            key=idempotency_key,
            content_hash=content_hash,
        )
        if replay is not None:
            return replay

        classe, occurrences = _lock_session_context(
            scope=actor_scope,
            classe=classe,
            session_date=session_date,
            session_ids=session_ids,
        )
        # A same-key request may have committed while this request waited for the class lock.
        replay = _lookup_idempotent_lot(
            scope=actor_scope,
            actor=actor,
            key=idempotency_key,
            content_hash=content_hash,
        )
        if replay is not None:
            return replay
        if classe.pk not in actor_scope.classe_ids:
            raise Http404
        signed_at = timezone.now()
        for occurrence in occurrences:
            if not session_has_started(occurrence.date, occurrence.heure_debut, now=signed_at):
                raise DeclarationValidationError("SESSION_IN_FUTURE")
            if get_current_declaration(actor_scope, occurrence.seance_id) is not None:
                raise DeclarationConflict("This session already has a current declaration.")
            if RattrapageAdministratif.objects.for_scope(actor_scope).filter(
                seance_id=occurrence.seance_id
            ).exists():
                raise DeclarationConflict(
                    "This session already has an administrative historical entry."
                )

        session_reference_hash, user_agent = _verify_signing_request(
            actor,
            request=reauth_request,
            reauth_token=reauth_token,
        )
        lot = DeclarationLot(
            classe=classe,
            date=session_date,
            delegue=actor,
            signe_le=signed_at,
            methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
            ip=ip,
            user_agent=user_agent,
            cle_idempotence=idempotency_key,
            contenu_hash=content_hash,
            session_reference_hash=session_reference_hash,
        )
        try:
            with transaction.atomic():
                lot.save(force_insert=True)
        except IntegrityError:
            replay = _lookup_idempotent_lot(
                scope=actor_scope,
                actor=actor,
                key=idempotency_key,
                content_hash=content_hash,
            )
            if replay is not None:
                return replay
            raise DeclarationConflict("The signing batch could not be created.") from None

        late_after_hours = getattr(settings, "DECLARATION_LATE_AFTER_HOURS", 24)
        audit_statuses: dict[str, int] = {}
        late_count = 0
        for occurrence, item in zip(occurrences, normalized, strict=True):
            late = session_is_late(
                occurrence.date,
                occurrence.heure_fin,
                signed_at=signed_at,
                threshold_hours=late_after_hours,
            )
            signature_payload = _signature_payload(
                actor=actor,
                classe=classe,
                occurrence=occurrence,
                declaration=item,
                version=1,
                tardive=late,
                signed_at=signed_at,
                ip=ip,
                user_agent=user_agent,
                session_reference_hash=session_reference_hash,
            )
            signature_hash = declaration_signature_hash(
                signature_payload,
                secret=settings.SECRET_KEY,
            )
            Declaration.unscoped.create(
                seance_id=occurrence.seance_id,
                lot=lot,
                statut=item.statut,
                observation=item.observation,
                date_report=item.date_report,
                heure_debut_report=item.heure_debut_report,
                heure_fin_report=item.heure_fin_report,
                version=1,
                est_courante=True,
                tardive=late,
                declare_par=actor,
                declare_le=signed_at,
                signature_payload=signature_payload,
                signature_hash=signature_hash,
                signature_schema_version=SIGNATURE_SCHEMA_VERSION,
            )
            _update_followup_cache(occurrence, status=item.statut, updated_at=signed_at)
            audit_statuses[item.statut] = audit_statuses.get(item.statut, 0) + 1
            late_count += int(late)

        _audit(
            actor=actor,
            action="DECLARATION_LOT_SIGNE",
            entity="declaration_lot",
            entity_id=lot.pk,
            request_id=request_id,
            ip=ip,
            after={
                "classe_id": str(classe.pk),
                "date": session_date.isoformat(),
                "declarations_count": len(normalized),
                "statuts": audit_statuses,
                "declarations_tardives": late_count,
            },
        )
        # Each signed lot appears in the active Director's in-app inbox.
        # Idempotent replays return above and never create a second alert.
        from apps.alerts.services import notifier_lot_declaration_signe

        notifier_lot_declaration_signe(lot, nombre_seances=len(normalized))
        module_ids = {
            occurrence.module_id for occurrence in occurrences if occurrence.module_id is not None
        }
        if module_ids:
            # Keep progression recalculation in the signed batch transaction.
            # This local import avoids an EP-5 <-> EP-6 module import cycle.
            from apps.progression.services import recalculer_modules_apres_declaration

            recalculer_modules_apres_declaration(
                actor=actor,
                scope=actor_scope,
                classe=classe,
                module_ids=module_ids,
                request_id=request_id,
                ip=ip,
            )
        return lot


def rectify_declaration(
    actor: Utilisateur,
    declaration_id: UUID,
    *,
    statut: str,
    observation: str = "",
    date_report: date | str | None = None,
    heure_debut_report: time | str | None = None,
    heure_fin_report: time | str | None = None,
    motif_rectification: str,
    cle_idempotence: UUID | str,
    reauth_token: str,
    reauth_request: HttpRequest,
    request_id: str,
    ip: str | None,
) -> Declaration:
    """Append a linked correction while preserving the original signed row."""
    actor_scope = _actor_scope(actor, allowed_role=Utilisateur.Role.DELEGUE)
    request_id = _request_id(request_id)
    declaration_uuid = _uuid(declaration_id, "declaration_id")
    idempotency_key = _uuid(cle_idempotence, "cle_idempotence")
    if not isinstance(motif_rectification, str) or not motif_rectification.strip():
        raise DeclarationValidationError("motif_rectification is required.")
    clean_motif = motif_rectification.strip()
    if len(clean_motif) > MAX_RECTIFICATION_REASON_LENGTH:
        raise DeclarationValidationError(
            f"motif_rectification exceeds {MAX_RECTIFICATION_REASON_LENGTH} characters."
        )
    corrected = normalize_declaration(
        {
            "seance_id": get_declaration(actor_scope, declaration_uuid).seance_id,
            "statut": statut,
            "observation": observation,
            "date_report": date_report,
            "heure_debut_report": heure_debut_report,
            "heure_fin_report": heure_fin_report,
        }
    )
    content_hash = declaration_content_hash(
        {
            "operation": "RECTIFICATION_V1",
            "declaration_id": str(declaration_uuid),
            "declaration": _canonical_declaration_input(corrected),
            "motif_rectification": clean_motif,
        }
    )

    with transaction.atomic():
        visible_original = get_declaration(actor_scope, declaration_uuid)
        identity_id = visible_original.seance_id
        session_class_id = visible_original.seance.classe_id
        session_date = visible_original.lot.date
        if session_class_id not in actor_scope.classe_ids:
            raise Http404

        classe = lock_class(actor_scope, session_class_id)
        if not classe.est_active:
            raise DeclarationValidationError("CLASS_NOT_ACTIVE")
        _lock_actor_assignment_for_class(
            actor,
            role=Utilisateur.Role.DELEGUE,
            classe=classe,
        )
        lock_annee(actor_scope, classe.annee_academique_id)
        visible_occurrences = tuple(
            select_occurrences(actor_scope, include_history=True)
            .filter(seance_id=identity_id)
            .select_related("version__programmation")
        )
        program_ids = sorted(
            {row.version.programmation_id for row in visible_occurrences},
            key=str,
        )
        programs: dict[UUID, ProgrammationHebdo] = {}
        for program_id in program_ids:
            programs[program_id] = lock_programmation(actor_scope, program_id)
        version_programs = sorted(
            {
                (row.version_id, row.version.programmation_id)
                for row in visible_occurrences
            },
            key=lambda pair: (str(pair[1]), str(pair[0])),
        )
        for version_id, program_id in version_programs:
            lock_programmation_version(actor_scope, program_id, version_id)
        locked_identities = tuple(lock_seance_identities(actor_scope, (identity_id,)))
        if len(locked_identities) != 1:
            raise EntityNotFound("The session identity was not found.")
        refreshed_program_versions = dict(
            select_programmations(actor_scope)
            .filter(pk__in=program_ids)
            .values_list("pk", "version_courante_id")
        )
        if refreshed_program_versions != {
            program_id: program.version_courante_id
            for program_id, program in programs.items()
        }:
            raise DeclarationConflict("The current weekly programme changed during rectification.")
        refreshed_occurrences = tuple(
            select_occurrences(actor_scope, include_history=True)
            .filter(seance_id=identity_id)
            .select_related("version__programmation")
        )
        if {
            (row.pk, row.version_id, row.version.programmation_id)
            for row in refreshed_occurrences
        } != {
            (row.pk, row.version_id, row.version.programmation_id)
            for row in visible_occurrences
        }:
            raise DeclarationConflict("The session schedule changed during rectification.")
        visible_occurrences = refreshed_occurrences
        occurrence_ids = tuple(row.pk for row in visible_occurrences)
        tuple(lock_occurrences(actor_scope, occurrence_ids))
        # Same-class corrections serialize on the class row; recheck after all EP-4 locks.
        replayed = _lookup_idempotent_rectification(
            scope=actor_scope,
            actor=actor,
            key=idempotency_key,
            content_hash=content_hash,
            previous_declaration_id=declaration_uuid,
        )
        if replayed is not None:
            return replayed
        current_original = lock_declaration(actor_scope, declaration_uuid)
        current = lock_current_declaration(actor_scope, identity_id)
        if current is None or current.pk != current_original.pk or not current.est_courante:
            raise DeclarationConflict("Only the current declaration can be rectified.")
        matching_occurrences = [
            row for row in visible_occurrences if row.date == session_date
        ]
        if len(matching_occurrences) != 1:
            raise EntityNotFound("The historical session occurrence was not found.")
        session_occurrence = matching_occurrences[0]

        session_reference_hash, user_agent = _verify_signing_request(
            actor,
            request=reauth_request,
            reauth_token=reauth_token,
        )
        signed_at = timezone.now()
        next_version = current.version + 1
        corrected_lot_hash = content_hash
        lot = DeclarationLot(
            classe=classe,
            date=session_date,
            delegue=actor,
            signe_le=signed_at,
            methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
            ip=ip,
            user_agent=user_agent,
            cle_idempotence=idempotency_key,
            contenu_hash=corrected_lot_hash,
            session_reference_hash=session_reference_hash,
        )
        try:
            with transaction.atomic():
                lot.save(force_insert=True)
        except IntegrityError:
            replayed = _lookup_idempotent_rectification(
                scope=actor_scope,
                actor=actor,
                key=idempotency_key,
                content_hash=content_hash,
                previous_declaration_id=declaration_uuid,
            )
            if replayed is not None:
                return replayed
            raise DeclarationConflict("The rectification batch could not be created.") from None

        current.est_courante = False
        current.save(update_fields=("est_courante", "updated_at"))
        late = session_is_late(
            session_occurrence.date,
            session_occurrence.heure_fin,
            signed_at=signed_at,
            threshold_hours=getattr(settings, "DECLARATION_LATE_AFTER_HOURS", 24),
        )
        signature_payload = _signature_payload(
            actor=actor,
            classe=classe,
            occurrence=session_occurrence,
            declaration=corrected,
            version=next_version,
            tardive=late,
            signed_at=signed_at,
            ip=ip,
            user_agent=user_agent,
            session_reference_hash=session_reference_hash,
        )
        signature_payload["rectification"] = {
            "previous_declaration_id": str(current.pk),
            "motif": clean_motif,
        }
        signature_hash = declaration_signature_hash(
            signature_payload,
            secret=settings.SECRET_KEY,
        )
        corrected_row = Declaration.unscoped.create(
            seance_id=identity_id,
            lot=lot,
            statut=corrected.statut,
            observation=corrected.observation,
            date_report=corrected.date_report,
            heure_debut_report=corrected.heure_debut_report,
            heure_fin_report=corrected.heure_fin_report,
            version=next_version,
            est_courante=True,
            tardive=late,
            rectifie_declaration=current,
            motif_rectification=clean_motif,
            declare_par=actor,
            declare_le=signed_at,
            signature_payload=signature_payload,
            signature_hash=signature_hash,
            signature_schema_version=SIGNATURE_SCHEMA_VERSION,
        )
        current_occurrence = next(
            (
                row
                for row in visible_occurrences
                if row.date == session_date
                and programs[row.version.programmation_id].version_courante_id
                == row.version_id
            ),
            session_occurrence,
        )
        _update_followup_cache(
            current_occurrence,
            status=corrected.statut,
            updated_at=signed_at,
        )
        _audit(
            actor=actor,
            action="DECLARATION_RECTIFIEE",
            entity="declaration",
            entity_id=corrected_row.pk,
            request_id=request_id,
            ip=ip,
            before={"declaration_id": str(current.pk), "statut": current.statut},
            after={
                "declaration_id": str(corrected_row.pk),
                "statut": corrected_row.statut,
                "version": corrected_row.version,
            },
        )
        current_module_ids = set(
            select_occurrences(actor_scope)
            .filter(seance_id=identity_id)
            .exclude(module_id__isnull=True)
            .values_list("module_id", flat=True)
        )
        if current_module_ids:
            # Recompute from official current occurrences, never the historical
            # occurrence snapshot used to preserve the signed correction.
            from apps.progression.services import recalculer_modules_apres_declaration

            recalculer_modules_apres_declaration(
                actor=actor,
                scope=actor_scope,
                classe=classe,
                module_ids=current_module_ids,
                request_id=request_id,
                ip=ip,
            )
        return corrected_row


def request_declaration_rectification(
    actor: Utilisateur,
    declaration_id: UUID,
    *,
    request_id: str,
    ip: str | None,
    motif: str = "",
) -> Declaration:
    """Let a scoped director request a correction without changing signed data."""
    director_scope = _actor_scope(actor, allowed_role=Utilisateur.Role.DIRECTEUR)
    request_id = _request_id(request_id)
    declaration_uuid = _uuid(declaration_id, "declaration_id")
    if not isinstance(motif, str):
        raise DeclarationValidationError("motif must be text.")
    clean_motif = motif.strip()
    if len(clean_motif) > MAX_RECTIFICATION_REASON_LENGTH:
        raise DeclarationValidationError(
            f"motif exceeds {MAX_RECTIFICATION_REASON_LENGTH} characters."
        )
    with transaction.atomic():
        declaration = get_declaration(director_scope, declaration_uuid)
        classe = lock_class(director_scope, declaration.seance.classe_id)
        _lock_actor_assignment_for_class(
            actor,
            role=Utilisateur.Role.DIRECTEUR,
            classe=classe,
        )
        # Recheck with the live, now-locked assignment scope before auditing.
        declaration = get_declaration(director_scope, declaration_uuid)
        _audit(
            actor=actor,
            action="DEMANDE_RECTIFICATION_DECLARATION",
            entity="declaration",
            entity_id=declaration.pk,
            request_id=request_id,
            ip=ip,
            before={"statut": declaration.statut},
            after={"demande": "RECTIFICATION", "motif": clean_motif},
        )
        from apps.alerts.services import notifier_demande_rectification

        notifier_demande_rectification(declaration)
        return declaration


def get_declaration_history(
    actor: Utilisateur,
    seance_id: UUID | str,
    *,
    request_id: str,
    ip: str | None,
) -> QuerySet[Declaration]:
    """Return scoped history and durably log denied scope reads."""
    allowed_roles = {
        Utilisateur.Role.DELEGUE,
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.ADMIN_PLATEFORME,
    }
    if not actor.is_active or actor.role not in allowed_roles:
        raise PolicyViolation("The actor's role cannot read declaration history.")
    request_id = _request_id(request_id)
    identity_id = _uuid(seance_id, "seance_id")
    scope = build_scope(actor)
    try:
        # A delegate may consult only declarations that they personally
        # signed. Directors and platform administrators retain their
        # class-scoped history view, without exposing IP or user-agent data.
        return select_declaration_history(
            scope,
            identity_id,
            declared_by_id=(
                actor.pk if actor.role == Utilisateur.Role.DELEGUE else None
            ),
        )
    except Http404:
        # Keep the audit outside a transaction that will be rolled back by the 404.
        with transaction.atomic():
            _audit(
                actor=actor,
                action="ACCES_REFUSE",
                entity="seance",
                entity_id=identity_id,
                request_id=request_id,
                ip=ip,
                after={"result": "REFUSE", "resource": "seance"},
            )
        raise


def declaration_effective_minutes(declaration: Declaration, *, duree_minutes: int) -> int:
    """Expose the pure RG-25/26 rule for callers that calculate progression."""
    return effective_minutes(declaration.statut, duree_minutes)
