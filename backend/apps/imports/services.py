"""Transactional import workflows; model output never publishes a timetable."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import socket
import struct
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope, system_scope
from apps.audit.services import write_audit_entry
from apps.imports.domain import (
    AnomalySeverity,
    ClassCandidate,
    ImportAnomaly,
    ImportValidationError,
    MatchMethod,
    analyze_canonical_schedule,
    identify_class,
    match_module,
    validate_canonical_result,
    validate_text_evidence,
)
from apps.imports.models import ImportDocument
from apps.imports.selectors import (
    get_existing_week_numbers,
    get_import_by_hash_and_class,
    get_import_document,
    get_official_week,
    get_semester_calendar,
    get_visible_module_ids,
    lock_import_document,
    select_class_candidates,
    select_class_module_teachers,
    select_import_documents,
    select_module_candidates,
)
from apps.planning.domain import PlanningConflict, PlanningValidationError, SessionInput
from apps.planning.models import ProgrammationVersion
from apps.planning.selectors import get_version_courante, lock_class
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.referentiel.domain import normalize_text
from apps.referentiel.models import Classe, Enseignant, ModuleEnseignant
from apps.referentiel.selectors import get_class, select_enseignants

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_ANALYSIS_ATTEMPTS = 3
CLAMAV_CHUNK_BYTES = 64 * 1024
MAX_CANONICAL_JSON_BYTES = 1_000_000
MAX_CANONICAL_JSON_NODES = 20_000
MAX_CANONICAL_JSON_DEPTH = 16
logger = logging.getLogger(__name__)


class ImportPolicyViolation(PermissionError):
    """Raised when an import operation is not allowed for the caller."""


class ImportFileRejected(ValueError):
    """Raised when an uploaded file cannot safely enter the import pipeline."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ImportScannerUnavailable(RuntimeError):
    """Raised when fail-closed ClamAV scanning cannot be completed."""


class ImportConflict(RuntimeError):
    """Raised when an import lifecycle transition conflicts with its current state."""


class ImportRetryableError(RuntimeError):
    """A transient analysis failure that may be retried by Celery."""


def _normalize_planning_error(error: Exception) -> Exception:
    """Translate expected EP-4 failures into the import API error contract."""
    if isinstance(error, PlanningConflict):
        return ImportConflict("The weekly programme conflicts with its current state.")
    if isinstance(error, PlanningValidationError):
        return ImportValidationError("The extracted weekly programme is invalid.")
    if isinstance(error, PolicyViolation):
        return ImportPolicyViolation("The actor cannot create or confirm this weekly programme.")
    return error


@dataclass(frozen=True, slots=True)
class ImportConfirmation:
    document: ImportDocument
    programmation_version: ProgrammationVersion


class _PrivateFileSystemStorage(FileSystemStorage):
    """Private local storage with restrictive permissions and no URL support."""

    def __init__(self) -> None:
        root = (
            Path(
                getattr(
                    settings, "PRIVATE_IMPORT_ROOT", Path(settings.BASE_DIR) / "private-imports"
                )
            )
            .expanduser()
            .resolve()
        )
        for public_root_value in (
            getattr(settings, "MEDIA_ROOT", None),
            getattr(settings, "STATIC_ROOT", None),
        ):
            if not public_root_value:
                continue
            public_root = Path(public_root_value).expanduser().resolve()
            if root == public_root or public_root in root.parents:
                raise ImportPolicyViolation("Private import storage must be outside public roots.")
        super().__init__(
            location=root,
            base_url=None,
            file_permissions_mode=0o600,
            directory_permissions_mode=0o700,
        )

    def url(self, name: str | None) -> str:
        del name
        raise ImportPolicyViolation("Private import documents do not have public URLs.")


def _storage() -> _PrivateFileSystemStorage:
    return _PrivateFileSystemStorage()


def _actor_scope(actor: Utilisateur) -> Scope:
    if not actor.is_active or actor.role not in {
        Utilisateur.Role.ADMIN_PLATEFORME,
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.DELEGUE,
    }:
        raise ImportPolicyViolation(
            "Only an active platform administrator, director or delegate may import a PDF."
        )
    scope = build_scope(actor)
    if not scope.has_access:
        raise ImportPolicyViolation("An active class assignment is required for imports.")
    return scope


def _parse_uuid(value: UUID | str | None, label: str) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise ImportValidationError(f"{label} must be a UUID.")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ImportValidationError(f"{label} must be a UUID.") from exc


def _request_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ImportValidationError("request_id must be nonblank and at most 128 characters.")
    return value.strip()


def _resolve_target_class(
    actor: Utilisateur,
    scope: Scope,
    requested_class_id: UUID | str | None,
) -> Classe | None:
    target_id = _parse_uuid(requested_class_id, "classe_cible_id")
    if actor.role == Utilisateur.Role.DELEGUE:
        if len(scope.classe_ids) != 1:
            raise ImportPolicyViolation("A delegate must have exactly one active class assignment.")
        assigned_id = next(iter(scope.classe_ids))
        if target_id is not None and target_id != assigned_id:
            raise Http404
        target_id = assigned_id
    if target_id is None:
        return None
    target = get_class(scope, target_id)
    if not target.est_active:
        raise ImportFileRejected("CLASS_NOT_ACTIVE", "Imports are disabled for inactive classes.")
    return target


def _read_upload(upload: BinaryIO | bytes) -> bytes:
    if isinstance(upload, bytes):
        data = upload
    else:
        data = upload.read(MAX_UPLOAD_BYTES + 1)
        if not isinstance(data, bytes):
            raise ImportFileRejected("INVALID_PDF", "The uploaded file is not a binary PDF.")
    if not data:
        raise ImportFileRejected("INVALID_PDF", "The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImportFileRejected("PDF_TOO_LARGE", "The PDF must not exceed 10 MiB.")
    return data


def scan_with_clamav(data: bytes) -> None:
    """Scan with ClamAV, unless an explicit deployment flag disables scanning."""
    if not getattr(settings, "IMPORT_ANTIVIRUS_ENABLED", True):
        # Preserve an operational log so unscanned uploads are never silent to maintainers.
        logger.warning(
            "PDF antivirus scan is disabled; accepting upload without malware scanning."
        )
        return

    host = str(getattr(settings, "CLAMAV_HOST", "")).strip()
    if not host:
        raise ImportScannerUnavailable("ClamAV is not configured; the upload was refused.")
    try:
        port = int(getattr(settings, "CLAMAV_PORT", 3310))
        timeout = float(getattr(settings, "CLAMAV_TIMEOUT_SECONDS", 5))
        if not 1 <= port <= 65535 or not 0 < timeout <= 30:
            raise ValueError("invalid ClamAV connection settings")
        with socket.create_connection((host, port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(b"zINSTREAM\0")
            for offset in range(0, len(data), CLAMAV_CHUNK_BYTES):
                chunk = data[offset : offset + CLAMAV_CHUNK_BYTES]
                connection.sendall(struct.pack(">I", len(chunk)))
                connection.sendall(chunk)
            connection.sendall(b"\0\0\0\0")
            response = bytearray()
            while len(response) <= 4096:
                part = connection.recv(1024)
                if not part:
                    break
                response.extend(part)
                if b"\0" in part or b"\n" in part:
                    break
        reply = bytes(response).decode("utf-8", errors="replace").strip("\0\r\n ")
    except Exception as exc:
        raise ImportScannerUnavailable("ClamAV scanning could not be completed.") from exc
    if reply.rsplit(":", maxsplit=1)[-1].strip() == "OK":
        return
    if "FOUND" in reply:
        raise ImportFileRejected("PDF_MALWARE_DETECTED", "ClamAV detected unsafe PDF content.")
    raise ImportScannerUnavailable("ClamAV returned an incomplete or invalid scan result.")


def _audit_import(
    *,
    actor: Utilisateur | None,
    action: str,
    document: ImportDocument,
    request_id: str,
    ip: str | None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    write_audit_entry(
        action=action,
        entity="import_document",
        entity_id=document.pk,
        actor_id=actor.pk if actor is not None else None,
        actor_type="USER" if actor is not None else "SYSTEM",
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )


def _state_snapshot(document: ImportDocument) -> dict[str, Any]:
    return {
        "etat": document.etat,
        "sha256": document.sha256,
        "classe_cible_id": str(document.classe_cible_id) if document.classe_cible_id else None,
        "anomalies_count": len(document.anomalies_json),
    }


def _has_unmatched_official_modules(anomalies: object) -> bool:
    """Keep planned sessions without a recognized official module out of publication."""
    return isinstance(anomalies, list) and any(
        isinstance(anomaly, Mapping) and anomaly.get("code") == "V05_UNMATCHED_MODULE"
        for anomaly in anomalies
    )


def _review_decisions_snapshot(decisions: object) -> dict[str, Any]:
    """Return only human review changes needed for a useful audit trail."""
    if not isinstance(decisions, Mapping):
        return {"classe_id": None, "modules": {}, "enseignants": {}, "libelles_modules": {}}

    def safe_map(name: str) -> dict[str, str]:
        value = decisions.get(name, {})
        if not isinstance(value, Mapping):
            return {}
        return {
            str(key): str(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }

    class_id = decisions.get("classe_id")
    return {
        "classe_id": str(class_id) if class_id is not None else None,
        "modules": safe_map("modules"),
        "enseignants": safe_map("enseignants"),
        "libelles_modules": safe_map("libelles_modules"),
    }


def _enqueue_analysis(import_id: UUID) -> None:
    from apps.imports.tasks import analyze_import_task

    analyze_import_task.delay(str(import_id))


def _enqueue_or_mark_failed(import_id: UUID) -> None:
    try:
        _enqueue_analysis(import_id)
    except Exception:
        _system_failure(import_id, code="ANALYSIS_QUEUE_UNAVAILABLE")


def creer_import(
    actor: Utilisateur,
    fichier: BinaryIO | bytes,
    *,
    classe_cible_id: UUID | str | None,
    request_id: str,
    ip: str | None,
) -> ImportDocument:
    """Validate, scan, privately store, and enqueue one PDF idempotently."""
    scope = _actor_scope(actor)
    target = _resolve_target_class(actor, scope, classe_cible_id)
    request_id = _request_id(request_id)
    data = _read_upload(fichier)
    digest = hashlib.sha256(data).hexdigest()
    scan_with_clamav(data)
    from apps.imports.pdf import PdfInspectionError, inspect_pdf

    try:
        inspect_pdf(data)
    except PdfInspectionError as exc:
        safe_messages = {
            "INVALID_PDF": "Le fichier doit être un PDF valide.",
            "PDF_TOO_LARGE": "Le PDF doit faire au plus 10 Mio.",
            "PDF_PAGE_COUNT_INVALID": "Le PDF doit contenir de 1 à 3 pages.",
            "PDF_PAGE_UNREADABLE": "Une page du PDF ne peut pas être lue.",
        }
        raise ImportFileRejected(
            exc.code,
            safe_messages.get(exc.code, "Le PDF n’a pas pu être validé."),
        ) from exc
    target_id = target.pk if target is not None else None
    existing = get_import_by_hash_and_class(
        scope, actor_id=actor.pk, sha256=digest, classe_id=target_id
    )
    if existing is not None:
        return existing

    storage = _storage()
    key = f"{uuid.uuid4().hex}/{digest}.pdf"
    stored_key = ""
    try:
        with transaction.atomic():
            if target is not None:
                locked_target = lock_class(scope, target.pk)
                if not locked_target.est_active:
                    raise ImportFileRejected(
                        "CLASS_NOT_ACTIVE",
                        "Imports are disabled for inactive classes.",
                    )
            # A class row is the serialization key for all actors authorized for
            # that class. Recheck only after acquiring it to prevent concurrent
            # duplicate files for the same class while keeping classes independent.
            existing = get_import_by_hash_and_class(
                scope, actor_id=actor.pk, sha256=digest, classe_id=target_id
            )
            if existing is not None:
                return existing
            stored_key = storage.save(key, ContentFile(data), max_length=512)
            document = ImportDocument.unscoped.create(
                importe_par=actor,
                classe_cible=target,
                fichier_chemin=stored_key,
                sha256=digest,
                etat=ImportDocument.Etat.UPLOADED,
            )
            _audit_import(
                actor=actor,
                action="IMPORT_UPLOADED",
                document=document,
                request_id=request_id,
                ip=ip,
                after={
                    "etat": document.etat,
                    "sha256": digest,
                    "classe_cible_id": str(target.pk) if target else None,
                    "controle_antivirus": (
                        "désactivé"
                        if not getattr(settings, "IMPORT_ANTIVIRUS_ENABLED", True)
                        else "effectué"
                    ),
                },
            )
            transaction.on_commit(lambda: _enqueue_or_mark_failed(document.pk))
            return document
    except IntegrityError:
        if stored_key:
            storage.delete(stored_key)
        duplicate = get_import_by_hash_and_class(
            scope, actor_id=actor.pk, sha256=digest, classe_id=target_id
        )
        if duplicate is not None:
            return duplicate
        raise ImportConflict("The import could not be created due to a concurrent write.") from None
    except Exception:
        if stored_key:
            storage.delete(stored_key)
        raise


def obtenir_import(actor: Utilisateur, import_id: UUID | str) -> ImportDocument:
    """Return one import in the caller's scope, with foreign IDs concealed."""
    scope = _actor_scope(actor)
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    return get_import_document(scope, parsed_id)


def lister_imports(actor: Utilisateur, classe_id: UUID | None = None) -> QuerySet[ImportDocument]:
    """Return a lazy import queryset restricted to the actor's current class scope."""
    scope = _actor_scope(actor)
    queryset = select_import_documents(scope)
    if classe_id is not None:
        queryset = queryset.filter(Q(classe_cible_id=classe_id) | Q(classe_detectee_id=classe_id))
    return queryset.order_by("-created_at", "id")


def _class_selection(
    actor: Utilisateur,
    scope: Scope,
    document: ImportDocument,
    canonical: Mapping[str, Any],
) -> tuple[Classe | None, ClassCandidate | None, Any]:
    candidates = select_class_candidates(scope)
    header = canonical["header"]
    identification = identify_class(header, candidates)
    decisions = document.decisions_humaines_json
    human_class_id = None
    if isinstance(decisions, Mapping) and decisions.get("classe_id"):
        human_class_id = _parse_uuid(decisions.get("classe_id"), "classe_id")
    target_id = human_class_id or document.classe_cible_id
    if actor.role == Utilisateur.Role.DELEGUE and target_id is None:
        if len(scope.classe_ids) != 1:
            return None, None, identification
        target_id = next(iter(scope.classe_ids))
    if target_id is None and identification.state == "CERTAIN":
        target_id = identification.candidate_id
    if target_id is None:
        return None, None, identification

    target = get_class(scope, target_id)
    if not target.est_active:
        return target, None, identification
    if human_class_id is not None or (
        document.classe_cible_id is not None and identification.state != "CERTAIN"
    ):
        selected_candidate = next(
            (candidate for candidate in candidates if candidate.id == target_id),
            None,
        )
        if selected_candidate is None:
            raise Http404
        return target, selected_candidate, identification
    scores = dict(identification.candidates)
    if identification.candidate_id is not None:
        scores.setdefault(identification.candidate_id, identification.score or 0.0)
    if identification.state == "CERTAIN" and identification.candidate_id != target_id:
        return target, None, identification
    if identification.state == "INCONNU" or scores.get(target_id, 0.0) < 0.70:
        return target, None, identification
    if target_id not in {candidate.id for candidate in candidates}:
        raise Http404
    selected_candidate = next(candidate for candidate in candidates if candidate.id == target_id)
    return target, selected_candidate, identification


def _decision_maps(document: ImportDocument) -> tuple[dict[str, str], dict[str, str]]:
    decisions = document.decisions_humaines_json
    modules = decisions.get("modules", {}) if isinstance(decisions, Mapping) else {}
    teachers = decisions.get("enseignants", {}) if isinstance(decisions, Mapping) else {}
    if not isinstance(modules, Mapping) or not isinstance(teachers, Mapping):
        return {}, {}
    return (
        {str(key): str(value) for key, value in modules.items()},
        {str(key): str(value) for key, value in teachers.items()},
    )


def _human_module_labels(
    document: ImportDocument,
    canonical: Mapping[str, Any],
) -> dict[str, str]:
    decisions = document.decisions_humaines_json
    raw_labels = decisions.get("libelles_modules", {}) if isinstance(decisions, Mapping) else {}
    if not isinstance(raw_labels, Mapping):
        return {}
    allowed = {
        f"{cell.get('date')}:{cell.get('slot_id')}"
        for cell in canonical["cells"]
        if not cell.get("empty")
    }
    return {
        str(cell_id): str(label) for cell_id, label in raw_labels.items() if str(cell_id) in allowed
    }


def _import_teacher_candidates(
    scope: Scope,
    *,
    classe_id: UUID,
    semestre: int,
    actor: Utilisateur | None,
) -> Iterable[Enseignant]:
    """Use the EMSP directory for admins/directors and class links for delegates."""
    if actor is not None and actor.role in {
        Utilisateur.Role.ADMIN_PLATEFORME,
        Utilisateur.Role.DIRECTEUR,
    }:
        return select_enseignants()
    return select_class_module_teachers(scope, classe_id=classe_id, semestre=semestre)


def _module_and_teacher_matches(
    scope: Scope,
    document: ImportDocument,
    canonical: Mapping[str, Any],
    target: Classe,
    *,
    actor: Utilisateur | None = None,
) -> tuple[dict[str, bool], dict[str, bool], bool]:
    header = canonical["header"]
    module_candidates = select_module_candidates(
        scope,
        classe_id=target.pk,
        semestre=header["semester"],
    )
    module_decisions, teacher_decisions = _decision_maps(document)
    requested_module_ids = tuple(
        _parse_uuid(value, "module_id") for value in module_decisions.values()
    )
    get_visible_module_ids(
        scope,
        classe_id=target.pk,
        semestre=header["semester"],
        module_ids=tuple(item for item in requested_module_ids if item is not None),
    )
    # Admins/directors can consult the EMSP-wide directory; delegates stay
    # within teachers already linked to their authorized class and semester.
    teacher_candidates = _import_teacher_candidates(
        scope,
        classe_id=target.pk,
        semestre=header["semester"],
        actor=actor,
    )
    visible_teacher_ids = {str(item.pk) for item in teacher_candidates}
    if any(value not in visible_teacher_ids for value in teacher_decisions.values()):
        raise Http404

    module_matches: dict[str, bool] = {}
    needs_human_module = False
    corrected_labels = _human_module_labels(document, canonical)
    for cell in canonical["cells"]:
        cell_id = f"{cell.get('date')}:{cell.get('slot_id')}"
        raw = corrected_labels.get(cell_id, str(cell.get("module_raw", ""))).strip()
        if not raw:
            continue
        if raw in module_decisions:
            module_matches[raw] = True
            continue
        match = match_module(raw, module_candidates)
        module_matches[raw] = match.candidate_id is not None
        if match.method in {MatchMethod.HUMAN, MatchMethod.UNMATCHED}:
            needs_human_module = True
    teacher_matches: dict[str, bool] = {}
    for cell in canonical["cells"]:
        raw, _, _ = _pdf_teacher_name_parts(cell)
        if not raw:
            continue
        if raw in teacher_decisions:
            teacher_matches[raw] = True
            continue
        # A name present in the official PDF will be persisted as an
        # unconfirmed teacher candidate when the reviewed programme is
        # confirmed, so it is not an unresolved teacher warning here.
        _, _, name = _pdf_teacher_name_parts(cell)
        teacher_matches[raw] = bool(name and any(char.isalnum() for char in name))
    return module_matches, teacher_matches, needs_human_module


def _serialize_anomalies(anomalies: tuple[ImportAnomaly, ...]) -> list[dict[str, str]]:
    return [
        {
            "code": item.code,
            "severity": item.severity.value,
            "description": item.message,
            "evidence": item.evidence,
            "cell_id": item.cell_id,
        }
        for item in anomalies
    ]


def _evaluate_canonical(
    actor: Utilisateur,
    scope: Scope,
    document: ImportDocument,
    canonical: Mapping[str, Any],
    text_by_page: tuple[str, ...],
) -> tuple[str, Classe | None, Classe | None, str, Decimal | None, list[dict[str, str]]]:
    target, matched_class, identification = _class_selection(actor, scope, document, canonical)
    detected = None
    if identification.candidate_id is not None:
        try:
            detected = get_class(scope, identification.candidate_id)
        except Http404:
            detected = None
    recorded_class_choice = (
        isinstance(document.decisions_humaines_json, Mapping)
        and document.decisions_humaines_json.get("classe_id")
    )
    human_class_choice = bool(
        recorded_class_choice
        or (
            document.classe_cible_id is not None
            and identification.state != "CERTAIN"
        )
    )
    if (identification.state == "INCONNU" and not human_class_choice) or (
        document.classe_cible_id and matched_class is None and not human_class_choice
    ):
        blocker = ImportAnomaly(
            identification.blocked_reason or "IMPORT_BLOCKED_CLASS_MISMATCH",
            AnomalySeverity.BLOCKING,
            "Le document ne correspond pas à une classe active et accessible.",
            str(canonical["header"].get("class_name_raw", "")),
        )
        return (
            ImportDocument.Etat.BLOCKED,
            detected,
            target,
            ImportDocument.Identification.INCONNU,
            Decimal(str(identification.score)) if identification.score is not None else None,
            _serialize_anomalies((blocker,)),
        )
    class_anomalies: tuple[ImportAnomaly, ...]
    if target is None or matched_class is None:
        review = ImportAnomaly(
            "IMPORT_CLASS_NEEDS_REVIEW",
            AnomalySeverity.WARNING,
            "Choisir une classe parmi les classes visibles avant confirmation.",
            str(canonical["header"].get("class_name_raw", "")),
        )
        state = ImportDocument.Etat.NEEDS_REVIEW
        class_anomalies = (review,)
        baseline_matches: tuple[dict[str, bool], dict[str, bool], bool] = ({}, {}, False)
        metrics_scope = scope
    else:
        state = ImportDocument.Etat.READY_FOR_REVIEW
        class_anomalies = ()
        baseline_matches = _module_and_teacher_matches(
            scope,
            document,
            canonical,
            target,
            actor=actor,
        )
        metrics_scope = scope
    if target is None or matched_class is None:
        schedule_analysis = analyze_canonical_schedule(
            canonical,
            class_level=str(canonical["header"]["level"]),
            active_academic_year=(
                date.fromisoformat(str(canonical["header"]["date_start"])),
                date.fromisoformat(str(canonical["header"]["date_end"])),
            ),
            official_week_exists=False,
            module_match_results={},
            teacher_match_results={},
            calendar_week_numbers=None,
        )
    else:
        module_matches, teacher_matches, human_module = baseline_matches
        year = target.annee_academique
        calendar = get_semester_calendar(
            metrics_scope,
            classe_id=target.pk,
            semestre=canonical["header"]["semester"],
        )
        week = get_official_week(
            metrics_scope,
            classe_id=target.pk,
            annee_academique_id=target.annee_academique_id,
            numero_semaine=canonical["header"]["week_number"],
        )
        current_version = get_version_courante(metrics_scope, week) if week is not None else None
        existing_week_numbers = get_existing_week_numbers(
            metrics_scope,
            classe_id=target.pk,
            annee_academique_id=target.annee_academique_id,
            before_week_number=canonical["header"]["week_number"],
        )
        schedule_analysis = analyze_canonical_schedule(
            canonical,
            class_level=target.niveau,
            active_academic_year=(year.date_debut, year.date_fin),
            official_week_exists=(
                current_version is not None
                and current_version.statut == ProgrammationVersion.Statut.OFFICIELLE
            ),
            module_match_results=module_matches,
            teacher_match_results=teacher_matches,
            calendar_week_numbers=None,
            existing_week_numbers=existing_week_numbers,
            public_holidays=tuple(calendar.jours_feries) if calendar else (),
            calendar_date_range=(calendar.date_debut, calendar.date_fin) if calendar else None,
            no_class_days=tuple(calendar.jours_sans_cours) if calendar else (),
        )
        if human_module:
            state = ImportDocument.Etat.NEEDS_REVIEW
    evidence_anomalies = validate_text_evidence(canonical, text_by_page)
    anomalies = class_anomalies + tuple(schedule_analysis.anomalies) + evidence_anomalies
    if any(item.blocking for item in anomalies):
        state = ImportDocument.Etat.BLOCKED
    elif (
        (identification.state == ImportDocument.Identification.AMBIGU and not human_class_choice)
        or target is None
        or matched_class is None
        or baseline_matches[2]
        or evidence_anomalies
    ):
        state = ImportDocument.Etat.NEEDS_REVIEW
    score = Decimal(str(identification.score)) if identification.score is not None else None
    return (
        state,
        detected,
        target,
        identification.state,
        score,
        _serialize_anomalies(anomalies),
    )


def _private_pdf_bytes(document: ImportDocument) -> bytes:
    try:
        with _storage().open(document.fichier_chemin, "rb") as source:
            data = source.read(MAX_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise ImportFileRejected(
            "PRIVATE_FILE_UNAVAILABLE", "The private PDF is unavailable."
        ) from exc
    if not isinstance(data, bytes) or not data or len(data) > MAX_UPLOAD_BYTES:
        raise ImportFileRejected("PRIVATE_FILE_INVALID", "The private PDF failed integrity checks.")
    if hashlib.sha256(data).hexdigest() != document.sha256:
        raise ImportFileRejected(
            "PRIVATE_FILE_HASH_MISMATCH", "The private PDF failed integrity checks."
        )
    return data


def _bounded_json_chunks(payload: object) -> list[str]:
    """Encode JSON only after a bounded preflight of nodes, depth, and byte size."""
    if not isinstance(payload, dict):
        raise ImportValidationError("The extraction result must be a JSON object.")

    estimated_bytes = 0
    node_count = 0
    pending: list[tuple[object, int]] = [(payload, 0)]

    def add_string_size(value: str) -> None:
        nonlocal estimated_bytes
        if len(value) > MAX_CANONICAL_JSON_BYTES:
            raise ImportValidationError("The extraction result exceeds the JSON size limit.")
        estimated_bytes += 2  # JSON quotation marks.
        for character in value:
            codepoint = ord(character)
            if character in {'"', "\\"}:
                estimated_bytes += 2
            elif codepoint < 0x20:
                estimated_bytes += 6
            else:
                try:
                    estimated_bytes += len(character.encode("utf-8"))
                except UnicodeEncodeError as exc:
                    raise ImportValidationError(
                        "The extraction result contains invalid Unicode text."
                    ) from exc
            if estimated_bytes > MAX_CANONICAL_JSON_BYTES:
                raise ImportValidationError("The extraction result exceeds the JSON size limit.")

    while pending:
        value, depth = pending.pop()
        node_count += 1
        if node_count > MAX_CANONICAL_JSON_NODES:
            raise ImportValidationError("The extraction result contains too many JSON values.")
        if depth > MAX_CANONICAL_JSON_DEPTH:
            raise ImportValidationError("The extraction result is nested too deeply.")

        if isinstance(value, dict):
            count = len(value)
            estimated_bytes += 2 + count  # Braces and a colon per member.
            if count > MAX_CANONICAL_JSON_NODES:
                raise ImportValidationError("The extraction result contains too many JSON values.")
            if count > 1:
                estimated_bytes += count - 1  # Member separators.
            for key, child in value.items():
                if not isinstance(key, str):
                    raise ImportValidationError("JSON object keys must be text.")
                add_string_size(key)
                pending.append((child, depth + 1))
        elif isinstance(value, list):
            count = len(value)
            estimated_bytes += 2 + max(count - 1, 0)  # Brackets and separators.
            if count > MAX_CANONICAL_JSON_NODES:
                raise ImportValidationError("The extraction result contains too many JSON values.")
            pending.extend((child, depth + 1) for child in value)
        elif isinstance(value, str):
            add_string_size(value)
        elif value is None or isinstance(value, bool):
            estimated_bytes += 4 if value is None or value is False else 5
        elif isinstance(value, int):
            if value.bit_length() > 4096:
                raise ImportValidationError("The extraction result contains an oversized number.")
            estimated_bytes += len(str(value))
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ImportValidationError("The extraction result contains a non-finite number.")
            estimated_bytes += 24  # Upper bound for a JSON float representation.
        else:
            raise ImportValidationError("The extraction result is not valid JSON data.")

        if estimated_bytes > MAX_CANONICAL_JSON_BYTES:
            raise ImportValidationError("The extraction result exceeds the JSON size limit.")

    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False)
    chunks: list[str] = []
    encoded_bytes = 0
    try:
        for chunk in encoder.iterencode(payload):
            encoded_bytes += len(chunk.encode("utf-8"))
            if encoded_bytes > MAX_CANONICAL_JSON_BYTES:
                raise ImportValidationError("The extraction result exceeds the JSON size limit.")
            chunks.append(chunk)
    except ImportValidationError:
        raise
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ImportValidationError("The extraction result is not valid JSON data.") from exc
    return chunks


def _canonical_payload(payload: object, *, sha256: str) -> dict[str, Any]:
    chunks = _bounded_json_chunks(payload)
    try:
        copied = json.loads("".join(chunks))
    except (TypeError, ValueError) as exc:
        raise ImportValidationError("The extraction result is not valid JSON data.") from exc
    if not isinstance(copied, dict) or not isinstance(copied.get("document"), dict):
        raise ImportValidationError("The extraction result has no canonical document metadata.")
    # The model never supplies the verified upload hash; the server owns it.
    copied["document"]["source_sha256"] = sha256
    return validate_canonical_result(copied, expected_sha256=sha256)


def _llm_cost(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        cost = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ImportValidationError("The extraction cost metadata is invalid.") from exc
    if not cost.is_finite() or cost < 0:
        raise ImportValidationError("The extraction cost metadata is invalid.")
    return cost.quantize(Decimal("0.000001"))


def _metadata_text(value: object, *, max_length: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ImportValidationError("The extraction metadata is invalid.")
    return value.strip()[:max_length]


def _system_failure(
    import_id: UUID,
    *,
    code: str,
    retryable: bool = False,
) -> None:
    scope = system_scope()
    request_id = str(uuid.uuid4())
    with transaction.atomic():
        visible = get_import_document(scope, import_id)
        if visible.classe_cible_id is not None:
            lock_class(scope, visible.classe_cible_id)
        document = lock_import_document(scope, import_id)
        if document.etat in {ImportDocument.Etat.CONFIRMED, ImportDocument.Etat.DISCARDED}:
            return
        before = _state_snapshot(document)
        document.etat = ImportDocument.Etat.FAILED
        document.code_erreur = code[:64]
        document.analyse_terminee_le = timezone.now()
        document.save(update_fields=("etat", "code_erreur", "analyse_terminee_le", "updated_at"))
        _audit_import(
            actor=None,
            action="IMPORT_ANALYSIS_FAILED",
            document=document,
            request_id=request_id,
            ip=None,
            before=before,
            after={"etat": document.etat, "code_erreur": document.code_erreur},
        )
    if retryable:
        raise ImportRetryableError("A transient import analysis failure occurred.")


def analyser_import(import_id: UUID | str, *, llm_client: Any | None = None) -> ImportDocument:
    """Run one bounded, server-side analysis attempt for an uploaded PDF."""
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    system = system_scope()
    initial = get_import_document(system, parsed_id)
    actor = initial.importe_par
    if not actor.is_active:
        _system_failure(parsed_id, code="IMPORT_ACTOR_INACTIVE")
        return get_import_document(system, parsed_id)
    scope = build_scope(actor)
    if not scope.has_access:
        _system_failure(parsed_id, code="IMPORT_SCOPE_REVOKED")
        return get_import_document(system, parsed_id)

    request_id = str(uuid.uuid4())
    with transaction.atomic():
        visible = get_import_document(scope, parsed_id)
        target_snapshot = None
        if visible.classe_cible_id is not None:
            target_snapshot = lock_class(scope, visible.classe_cible_id)
        document = lock_import_document(scope, parsed_id)
        if document.etat not in {ImportDocument.Etat.UPLOADED, ImportDocument.Etat.FAILED}:
            return document
        if target_snapshot is not None and not target_snapshot.est_active:
            before = _state_snapshot(document)
            document.etat = ImportDocument.Etat.BLOCKED
            document.anomalies_json = [
                {
                    "code": "CLASS_NOT_ACTIVE",
                    "severity": AnomalySeverity.BLOCKING.value,
                    "description": "La classe cible est inactive.",
                    "evidence": "",
                    "cell_id": "",
                }
            ]
            document.analyse_terminee_le = timezone.now()
            document.save(
                update_fields=("etat", "anomalies_json", "analyse_terminee_le", "updated_at")
            )
            _audit_import(
                actor=None,
                action="IMPORT_ANALYSIS_BLOCKED",
                document=document,
                request_id=request_id,
                ip=None,
                before=before,
                after={"etat": document.etat, "code": "CLASS_NOT_ACTIVE"},
            )
            from apps.alerts.services import notifier_import

            notifier_import(document)
            return document
        if document.tentatives_analyse >= MAX_ANALYSIS_ATTEMPTS:
            raise ImportConflict("The maximum number of analysis attempts was reached.")
        before = _state_snapshot(document)
        document.etat = ImportDocument.Etat.ANALYSING
        document.tentatives_analyse += 1
        attempt_number = document.tentatives_analyse
        document.analyse_commencee_le = timezone.now()
        document.analyse_terminee_le = None
        document.code_erreur = ""
        document.save(
            update_fields=(
                "etat",
                "tentatives_analyse",
                "analyse_commencee_le",
                "analyse_terminee_le",
                "code_erreur",
                "updated_at",
            )
        )
        _audit_import(
            actor=None,
            action="IMPORT_ANALYSIS_STARTED",
            document=document,
            request_id=request_id,
            ip=None,
            before=before,
            after={"etat": document.etat, "tentative": attempt_number},
        )

    try:
        raw_pdf = _private_pdf_bytes(document)
        from apps.imports.llm import ProviderCallError, ProviderNotConfigured, get_llm_client
        from apps.imports.pdf import PdfInspectionError, inspect_pdf

        try:
            pdf_document = inspect_pdf(raw_pdf)
        except PdfInspectionError as exc:
            raise ImportFileRejected(exc.code, "The private PDF failed integrity checks.") from exc
        client = llm_client if llm_client is not None else get_llm_client()
        llm_result = client.extract(pdf_document)
        canonical = _canonical_payload(llm_result.payload, sha256=document.sha256)
        analysis_state, detected, target, identification, score, anomalies = _evaluate_canonical(
            actor,
            scope,
            document,
            canonical,
            pdf_document.extracted_text_by_page,
        )
        if target is not None and not target.est_active:
            raise ImportConflict("The target class is inactive.")
        try:
            llm_cost = _llm_cost(llm_result.estimated_cost)
        except AttributeError as exc:
            raise ImportValidationError("The extraction metadata is invalid.") from exc
        llm_model = _metadata_text(llm_result.model, max_length=120)
        prompt_version = _metadata_text(llm_result.prompt_version, max_length=40)
        if not prompt_version:
            raise ImportValidationError("The prompt version metadata is required.")
    except ImportConflict:
        _system_failure(parsed_id, code="IMPORT_TARGET_UNAVAILABLE")
        return get_import_document(system, parsed_id)
    except Exception as exc:
        from apps.imports.llm import ProviderCallError, ProviderNotConfigured

        if isinstance(exc, ProviderNotConfigured):
            _system_failure(parsed_id, code="LLM_PROVIDER_UNCONFIGURED")
            return get_import_document(system, parsed_id)
        if isinstance(exc, ProviderCallError):
            # Do not repeat a hosted request: a timeout may happen after the provider ran it.
            _system_failure(parsed_id, code="LLM_PROVIDER_ERROR")
            return get_import_document(system, parsed_id)
        if isinstance(exc, ImportValidationError):
            _system_failure(parsed_id, code="INVALID_LLM_RESULT")
            return get_import_document(system, parsed_id)
        if isinstance(exc, ImportFileRejected):
            _system_failure(parsed_id, code=exc.code)
            return get_import_document(system, parsed_id)
        should_retry = attempt_number < MAX_ANALYSIS_ATTEMPTS
        _system_failure(parsed_id, code="ANALYSIS_TEMPORARY_FAILURE", retryable=should_retry)
        return get_import_document(system, parsed_id)

    with transaction.atomic():
        latest = get_import_document(scope, parsed_id)
        locked_target = None
        if latest.classe_cible_id is not None:
            locked_target = lock_class(scope, latest.classe_cible_id)
        document = lock_import_document(scope, parsed_id)
        if (
            document.etat != ImportDocument.Etat.ANALYSING
            or document.tentatives_analyse != attempt_number
        ):
            return document
        before = _state_snapshot(document)
        if locked_target is not None and not locked_target.est_active:
            analysis_state = ImportDocument.Etat.BLOCKED
            target = locked_target
            anomalies = [
                *anomalies,
                {
                    "code": "CLASS_NOT_ACTIVE",
                    "severity": AnomalySeverity.BLOCKING.value,
                    "description": "La classe cible est inactive.",
                    "evidence": "",
                    "cell_id": "",
                },
            ]
        document.etat = analysis_state
        document.resultat_json = canonical
        document.classe_detectee = detected
        document.classe_cible = target
        document.identification = identification
        document.score = score
        document.anomalies_json = anomalies
        document.modele_llm = llm_model
        document.version_prompt = prompt_version
        document.cout_estime = llm_cost
        document.analyse_terminee_le = timezone.now()
        document.save(
            update_fields=(
                "etat",
                "resultat_json",
                "classe_detectee",
                "classe_cible",
                "identification",
                "score",
                "anomalies_json",
                "modele_llm",
                "version_prompt",
                "cout_estime",
                "analyse_terminee_le",
                "updated_at",
            )
        )
        _audit_import(
            actor=None,
            action="IMPORT_ANALYSIS_COMPLETED",
            document=document,
            request_id=request_id,
            ip=None,
            before=before,
            after={
                "etat": document.etat,
                "classe_detectee_id": str(detected.pk) if detected else None,
                "classe_cible_id": str(target.pk) if target else None,
                "anomalies_count": len(anomalies),
                "tentative": attempt_number,
            },
        )
        from apps.alerts.services import notifier_import

        notifier_import(document)
        return document


def _validate_review_decisions(
    decisions: object,
    canonical: Mapping[str, Any],
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    if not isinstance(decisions, Mapping) or any(not isinstance(key, str) for key in decisions):
        raise ImportValidationError("Human review decisions must be an object.")
    if set(decisions) - {"modules", "enseignants", "libelles_modules"}:
        raise ImportValidationError("Human review contains unsupported decision fields.")
    raw_modules = decisions.get("modules", {})
    raw_teachers = decisions.get("enseignants", {})
    raw_labels = decisions.get("libelles_modules", {})
    if any(not isinstance(value, Mapping) for value in (raw_modules, raw_teachers, raw_labels)):
        raise ImportValidationError("Human review maps must be objects.")

    module_names = {
        str(cell.get("module_raw", "")).strip()
        for cell in canonical["cells"]
        if str(cell.get("module_raw", "")).strip()
    }
    teacher_names = {
        raw
        for cell in canonical["cells"]
        if (raw := _pdf_teacher_name_parts(cell)[0])
    }
    cell_ids = {
        f"{cell['date']}:{cell['slot_id']}": cell
        for cell in canonical["cells"]
        if not cell.get("empty")
    }
    labels: dict[str, str] = {}
    for cell_id, raw_label in raw_labels.items():
        if not isinstance(cell_id, str) or cell_id not in cell_ids:
            raise ImportValidationError("A corrected module label references an unknown cell.")
        if not isinstance(raw_label, str):
            raise ImportValidationError("Corrected module labels must be text.")
        label = " ".join(raw_label.split())
        if not label or len(label) > 255:
            raise ImportValidationError("Corrected module labels must contain 1 to 255 characters.")
        labels[cell_id] = label
        module_names.add(label)

    def clean_id_map(
        value: Mapping[Any, Any], allowed_names: set[str], label: str
    ) -> dict[str, str]:
        result: dict[str, str] = {}
        for raw_name, raw_id in value.items():
            if not isinstance(raw_name, str) or raw_name not in allowed_names:
                raise ImportValidationError(
                    f"A {label} decision references an unknown source value."
                )
            parsed = _parse_uuid(raw_id, f"{label}_id")
            if parsed is None:
                raise ImportValidationError(f"A {label} decision requires a UUID.")
            result[raw_name] = str(parsed)
        return result

    return (
        clean_id_map(raw_modules, module_names, "module"),
        clean_id_map(raw_teachers, teacher_names, "enseignant"),
        labels,
    )


def _merge_review_decisions(
    existing: object,
    *,
    previous_target_id: UUID | None,
    target_id: UUID,
    module_decisions: Mapping[str, str],
    teacher_decisions: Mapping[str, str],
    corrected_labels: Mapping[str, str],
    canonical: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge same-target decisions; clear entity IDs when the target class changes."""
    stored = existing if isinstance(existing, Mapping) else {}
    target_changed = previous_target_id != target_id
    old_modules = stored.get("modules", {})
    old_teachers = stored.get("enseignants", {})
    old_labels = stored.get("libelles_modules", {})
    if target_changed:
        old_modules = {}
        old_teachers = {}
        old_labels = {}
    modules = (
        {str(key): str(value) for key, value in old_modules.items()}
        if isinstance(old_modules, Mapping)
        else {}
    )
    teachers = (
        {str(key): str(value) for key, value in old_teachers.items()}
        if isinstance(old_teachers, Mapping)
        else {}
    )
    labels = (
        {str(key): str(value) for key, value in old_labels.items()}
        if isinstance(old_labels, Mapping)
        else {}
    )
    modules.update(module_decisions)
    teachers.update(teacher_decisions)
    labels.update(corrected_labels)
    for cell in canonical["cells"]:
        if cell.get("empty"):
            continue
        original_label = str(cell.get("module_raw", "")).strip()
        corrected_label = labels.get(f"{cell['date']}:{cell['slot_id']}")
        if original_label and corrected_label and original_label in modules:
            existing_selection = modules.get(corrected_label)
            if existing_selection is not None and existing_selection != modules[original_label]:
                raise ImportValidationError(
                    "A corrected module label has conflicting human selections."
                )
            modules[corrected_label] = modules[original_label]
    return {
        "modules": modules,
        "enseignants": teachers,
        "libelles_modules": labels,
        "classe_id": str(target_id),
        "revue_effectuee": True,
    }


def _create_review_alias_if_useful(
    *,
    actor: Utilisateur,
    module_id: UUID,
    alias_text: str,
    official_name: str,
    request_id: str,
    ip: str | None,
) -> bool:
    """Create a useful normalized alias and translate expected domain errors."""
    from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
    from apps.referentiel.domain import ReferentielConflict, normalize_text
    from apps.referentiel.services import create_module_alias_from_import_review

    normalized_alias = normalize_text(alias_text) if alias_text else ""
    if (
        not normalized_alias
        or not any(character.isalnum() for character in alias_text)
        or normalized_alias == normalize_text(official_name)
    ):
        return False
    try:
        create_module_alias_from_import_review(
            actor=actor,
            module_id=module_id,
            texte=alias_text,
            request_id=request_id,
            ip=ip,
        )
    except EntityNotFound as exc:
        raise Http404 from exc
    except PolicyViolation as exc:
        raise ImportValidationError("The selected module alias is invalid.") from exc
    except ReferentielConflict as exc:
        raise ImportConflict(
            "The selected module alias conflicts with the reference catalog."
        ) from exc
    return True


def relancer_import(
    actor: Utilisateur,
    import_id: UUID | str,
    *,
    request_id: str,
    ip: str | None,
) -> ImportDocument:
    """Requeue a failed import while its three-attempt budget remains."""
    scope = _actor_scope(actor)
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    request_id = _request_id(request_id)
    initial = get_import_document(scope, parsed_id)
    with transaction.atomic():
        if initial.classe_cible_id is not None:
            lock_class(scope, initial.classe_cible_id)
        document = lock_import_document(scope, parsed_id)
        if document.etat != ImportDocument.Etat.FAILED:
            raise ImportConflict("Only a failed import can be retried.")
        if document.tentatives_analyse >= MAX_ANALYSIS_ATTEMPTS:
            raise ImportConflict("The maximum number of analysis attempts was reached.")
        before = _state_snapshot(document)
        document.etat = ImportDocument.Etat.UPLOADED
        document.code_erreur = ""
        document.analyse_terminee_le = None
        document.save(update_fields=("etat", "code_erreur", "analyse_terminee_le", "updated_at"))
        _audit_import(
            actor=actor,
            action="IMPORT_RETRY_REQUESTED",
            document=document,
            request_id=request_id,
            ip=ip,
            before=before,
            after={"etat": document.etat, "tentatives_analyse": document.tentatives_analyse},
        )
        transaction.on_commit(lambda: _enqueue_or_mark_failed(document.pk))
        return document


def revoir_import(
    actor: Utilisateur,
    import_id: UUID | str,
    decisions_humaines: object,
    *,
    classe_cible_id: UUID | str | None = None,
    request_id: str,
    ip: str | None,
) -> ImportDocument:
    """Persist scoped human matches/corrections and refresh deterministic checks."""
    scope = _actor_scope(actor)
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    request_id = _request_id(request_id)
    initial = get_import_document(scope, parsed_id)
    if initial.etat not in {
        ImportDocument.Etat.READY_FOR_REVIEW,
        ImportDocument.Etat.NEEDS_REVIEW,
        ImportDocument.Etat.BLOCKED,
    } or not isinstance(initial.resultat_json, Mapping):
        raise ImportConflict("This import is not available for review.")
    canonical = validate_canonical_result(
        initial.resultat_json,
        expected_sha256=initial.sha256,
    )
    module_decisions, teacher_decisions, corrected_labels = _validate_review_decisions(
        decisions_humaines,
        canonical,
    )
    for cell in canonical["cells"]:
        if cell.get("empty"):
            continue
        original_label = str(cell.get("module_raw", "")).strip()
        corrected_label = corrected_labels.get(f"{cell['date']}:{cell['slot_id']}")
        if original_label and corrected_label and original_label in module_decisions:
            selected_id = module_decisions.pop(original_label)
            existing_selection = module_decisions.get(corrected_label)
            if existing_selection is not None and existing_selection != selected_id:
                raise ImportValidationError(
                    "A corrected module label has conflicting human selections."
                )
            module_decisions[corrected_label] = selected_id
    requested_target_id = _parse_uuid(classe_cible_id, "classe_cible_id")
    target_id = requested_target_id or initial.classe_cible_id
    if actor.role == Utilisateur.Role.DELEGUE:
        if len(scope.classe_ids) != 1:
            raise ImportPolicyViolation("A delegate must have exactly one active class assignment.")
        assigned_id = next(iter(scope.classe_ids))
        if target_id is not None and target_id != assigned_id:
            raise Http404
        target_id = assigned_id
    if target_id is None and initial.classe_detectee_id is not None:
        target_id = initial.classe_detectee_id
    if target_id is None:
        raise ImportValidationError("A visible target class must be selected before review.")
    target = get_class(scope, target_id)
    if not target.est_active:
        raise ImportPolicyViolation("Imports are disabled for inactive classes.")
    semester = int(canonical["header"]["semester"])
    module_ids = tuple(UUID(value) for value in module_decisions.values())
    try:
        get_visible_module_ids(
            scope,
            classe_id=target.pk,
            semestre=semester,
            module_ids=module_ids,
        )
    except Http404 as exc:
        raise ImportValidationError(
            "Le module choisi n’est pas disponible pour cette classe et ce semestre."
        ) from exc
    teachers = _import_teacher_candidates(
        scope,
        classe_id=target.pk,
        semestre=semester,
        actor=actor,
    )
    visible_teacher_ids = {str(teacher.pk) for teacher in teachers}
    if any(value not in visible_teacher_ids for value in teacher_decisions.values()):
        raise ImportValidationError(
            "L’enseignant choisi n’est pas dans le répertoire. "
            "Actualisez la liste puis vérifiez la revue."
        )

    from apps.imports.pdf import PdfInspectionError, inspect_pdf

    try:
        pdf_document = inspect_pdf(_private_pdf_bytes(initial))
    except PdfInspectionError as exc:
        raise ImportFileRejected(exc.code, "The private PDF failed integrity checks.") from exc

    request_id = _request_id(request_id)
    with transaction.atomic():
        target = lock_class(scope, target.pk)
        if not target.est_active:
            raise ImportPolicyViolation("Imports are disabled for inactive classes.")
        document = lock_import_document(scope, parsed_id)
        if document.etat not in {
            ImportDocument.Etat.READY_FOR_REVIEW,
            ImportDocument.Etat.NEEDS_REVIEW,
            ImportDocument.Etat.BLOCKED,
        }:
            raise ImportConflict("The import state changed before review was saved.")
        if document.sha256 != initial.sha256:
            raise ImportConflict("The uploaded PDF changed during review.")
        before = _state_snapshot(document)
        before["decisions_humaines"] = _review_decisions_snapshot(document.decisions_humaines_json)
        previous_state = document.etat
        decisions = _merge_review_decisions(
            document.decisions_humaines_json,
            previous_target_id=document.classe_cible_id,
            target_id=target.pk,
            module_decisions=module_decisions,
            teacher_decisions=teacher_decisions,
            corrected_labels=corrected_labels,
            canonical=canonical,
        )
        document.decisions_humaines_json = decisions
        document.classe_cible = target

        candidates = select_module_candidates(scope, classe_id=target.pk, semestre=semester)
        candidates_by_id = {str(candidate.id): candidate for candidate in candidates}
        for raw, selected_id in module_decisions.items():
            candidate = candidates_by_id[selected_id]
            method = match_module(raw, (candidate,)).method
            if method not in {MatchMethod.EXACT, MatchMethod.ALIAS}:
                alias_text = " ".join(raw.split())
                _create_review_alias_if_useful(
                    actor=actor,
                    module_id=candidate.id,
                    alias_text=alias_text,
                    official_name=candidate.name,
                    request_id=request_id,
                    ip=ip,
                )

        state, detected, reevaluated_target, identification, score, anomalies = _evaluate_canonical(
            actor,
            scope,
            document,
            canonical,
            pdf_document.extracted_text_by_page,
        )
        if reevaluated_target is None or reevaluated_target.pk != target.pk:
            raise ImportConflict("The reviewed target class could not be resolved.")
        document.etat = state
        document.classe_detectee = detected
        document.classe_cible = target
        document.identification = identification
        document.score = score
        document.anomalies_json = anomalies
        document.save(
            update_fields=(
                "etat",
                "classe_detectee",
                "classe_cible",
                "identification",
                "score",
                "anomalies_json",
                "decisions_humaines_json",
                "updated_at",
            )
        )
        _audit_import(
            actor=actor,
            action="IMPORT_REVIEWED",
            document=document,
            request_id=request_id,
            ip=ip,
            before=before,
            after={
                "etat": document.etat,
                "classe_cible_id": str(target.pk),
                "modules_decides": len(module_decisions),
                "enseignants_decides": len(teacher_decisions),
                "libelles_corriges": len(corrected_labels),
                "decisions_humaines": _review_decisions_snapshot(document.decisions_humaines_json),
            },
        )
        if previous_state != state:
            from apps.alerts.services import notifier_import

            notifier_import(document)
        return document


def _pdf_teacher_name_parts(cell: Mapping[str, Any]) -> tuple[str, str, str]:
    """Read a title/name pair from the canonical cell, with a raw-text fallback."""
    raw = " ".join(str(cell.get("teacher_raw", "")).split())
    title = " ".join(str(cell.get("teacher_title", "")).split())
    name = " ".join(str(cell.get("teacher_name", "")).split())
    if not raw:
        raw = " ".join(part for part in (title, name) if part)
    if not name:
        name = raw
        if raw:
            title_prefixes = {normalize_text(item) for item in (
                "Professeur",
                "Prof.",
                "Prof",
                "Pr.",
                "Pr",
                "Docteur",
                "Dr.",
                "Dr",
                "Mme",
                "Mlle",
                "M.",
            )}
            first_word, separator, remainder = raw.partition(" ")
            normalized_title_word = normalize_text(first_word.rstrip("."))
            expected_title = normalize_text(title.rstrip(".")) if title else ""
            if separator and (
                normalized_title_word in title_prefixes
                or (expected_title and normalized_title_word == expected_title)
            ):
                title = title or first_word
                name = remainder.strip()
    return raw, title, name


def _get_or_create_pdf_teacher(
    *,
    actor: Utilisateur,
    document: ImportDocument,
    classe_id: UUID,
    cell: Mapping[str, Any],
    request_id: str,
    ip: str | None,
) -> Enseignant:
    """Upsert an unconfirmed teacher from a reviewed official timetable cell."""
    raw, title, name = _pdf_teacher_name_parts(cell)
    if not raw or not name:
        raise ImportConflict("An extracted teacher name could not be registered safely.")
    normalized_name = normalize_text(name)
    if not normalized_name:
        raise ImportConflict("An extracted teacher name could not be registered safely.")
    identity_keys = {normalized_name, normalize_text(raw)}
    if title:
        identity_keys.add(normalize_text(f"{title} {name}"))

    # A title can be extracted separately from a pre-existing full display
    # name, so compare both the normalized name and its source spelling.
    matches: list[Enseignant] = []
    for candidate in Enseignant.objects.select_for_update().order_by("id"):
        candidate_keys = {candidate.nom_normalise}
        candidate_keys.update(
            normalize_text(alias) for alias in candidate.aliases if isinstance(alias, str)
        )
        if candidate_keys & identity_keys:
            matches.append(candidate)
    if len(matches) > 1:
        raise ImportConflict("The extracted teacher matches multiple reference records.")
    if matches:
        return matches[0]

    aliases = [raw] if normalize_text(raw) != normalized_name else []
    teacher = Enseignant(
        titre=title,
        nom_complet=name,
        nom_normalise=normalized_name,
        aliases=aliases,
        statut=Enseignant.Statut.A_CONFIRMER,
    )
    try:
        with transaction.atomic():
            teacher.save(force_insert=True)
    except IntegrityError:
        existing = (
            Enseignant.objects.select_for_update()
            .filter(nom_normalise=normalized_name)
            .first()
        )
        if existing is None:
            raise ImportConflict(
                "The extracted teacher conflicts with the reference catalog."
            ) from None
        return existing

    write_audit_entry(
        action="TEACHER_CANDIDATE_IMPORTED",
        entity="enseignant",
        entity_id=teacher.pk,
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        after={
            "statut": teacher.statut,
            "classe_id": str(classe_id),
            "source_document_id": str(document.pk),
        },
    )
    return teacher


def _link_pdf_teacher_to_module(
    *,
    module_id: UUID,
    teacher: Enseignant,
    actor: Utilisateur,
    document: ImportDocument,
    request_id: str,
    ip: str | None,
) -> None:
    """Attach the extracted teacher to a recognized module idempotently."""
    relation = (
        ModuleEnseignant.objects.select_for_update()
        .filter(module_id=module_id, enseignant_id=teacher.pk)
        .first()
    )
    if relation is None:
        relation = ModuleEnseignant.objects.create(module_id=module_id, enseignant=teacher)
        write_audit_entry(
            action="MODULE_TEACHER_LINKED_FROM_IMPORT",
            entity="module_enseignant",
            entity_id=relation.pk,
            actor_id=actor.pk,
            request_id=request_id,
            ip=ip,
            after={
                "module_id": str(module_id),
                "enseignant_id": str(teacher.pk),
                "source_document_id": str(document.pk),
            },
        )
    elif relation.est_archive:
        relation.est_archive = False
        relation.save(update_fields=("est_archive", "updated_at"))
        write_audit_entry(
            action="MODULE_TEACHER_LINK_RESTORED_FROM_IMPORT",
            entity="module_enseignant",
            entity_id=relation.pk,
            actor_id=actor.pk,
            request_id=request_id,
            ip=ip,
            after={
                "module_id": str(module_id),
                "enseignant_id": str(teacher.pk),
                "source_document_id": str(document.pk),
            },
        )


def _session_inputs(
    scope: Scope,
    document: ImportDocument,
    canonical: Mapping[str, Any],
    target: Classe,
    *,
    actor: Utilisateur | None = None,
    request_id: str = "",
    ip: str | None = None,
) -> tuple[SessionInput, ...]:
    semester = int(canonical["header"]["semester"])
    candidates = select_module_candidates(scope, classe_id=target.pk, semestre=semester)
    by_id = {str(candidate.id): candidate for candidate in candidates}
    module_decisions, teacher_decisions = _decision_maps(document)
    corrected_labels = _human_module_labels(document, canonical)
    visible_module_ids = tuple(UUID(value) for value in module_decisions.values())
    if visible_module_ids:
        get_visible_module_ids(
            scope,
            classe_id=target.pk,
            semestre=semester,
            module_ids=visible_module_ids,
        )
    teacher_candidates = _import_teacher_candidates(
        scope,
        classe_id=target.pk,
        semestre=semester,
        actor=actor,
    )
    teacher_by_id = {str(teacher.pk): teacher for teacher in teacher_candidates}
    teacher_ids = {str(teacher.pk) for teacher in teacher_candidates}
    if any(value not in teacher_ids for value in teacher_decisions.values()):
        raise Http404
    teacher_by_name = {
        normalize_text(teacher.nom_normalise): teacher for teacher in teacher_candidates
    }
    slots = {str(slot["slot_id"]): slot for slot in canonical["slots"]}
    sessions: list[SessionInput] = []
    imported_teacher_cache: dict[str, Enseignant] = {}
    for cell in canonical["cells"]:
        if cell.get("empty"):
            continue
        slot = slots[str(cell["slot_id"])]
        if slot["kind"] == "BREAK":
            continue
        start = slot.get("start")
        end = slot.get("end")
        if not isinstance(start, str) or not isinstance(end, str):
            raise ImportConflict("A course slot has no verified times.")
        cell_id = f"{cell['date']}:{cell['slot_id']}"
        source_label = corrected_labels.get(cell_id, str(cell.get("module_raw", ""))).strip()
        selected_module_id = module_decisions.get(source_label)
        module_id: UUID | None = None
        method = MatchMethod.UNMATCHED
        match_confidence: float | None = None
        if selected_module_id is not None:
            candidate = by_id.get(selected_module_id)
            if candidate is None:
                raise Http404
            module_id = candidate.id
            method = MatchMethod.HUMAN
            match_confidence = 1.0
        elif source_label:
            module_match = match_module(source_label, candidates)
            if module_match.candidate_id is not None:
                module_id = module_match.candidate_id
                method = module_match.method
                match_confidence = module_match.score
            else:
                method = MatchMethod.HUMAN
                match_confidence = module_match.score if module_match.score else None
        # An empty source title cannot be normalized into a session safely; review
        # must supply a human correction before this schedule can be prepared.
        if not source_label:
            raise ImportConflict("A course cell needs a human-corrected module title.")
        raw_teacher, _, _ = _pdf_teacher_name_parts(cell)
        selected_teacher_id = teacher_decisions.get(raw_teacher)
        teacher_id: UUID | None = None
        if selected_teacher_id is not None:
            teacher = teacher_by_id.get(selected_teacher_id)
            if teacher is None:
                raise Http404
            teacher_id = teacher.pk
        elif raw_teacher:
            teacher = teacher_by_name.get(normalize_text(raw_teacher))
            if teacher is not None:
                teacher_id = teacher.pk
            elif actor is not None:
                _, _, name = _pdf_teacher_name_parts(cell)
                cache_key = normalize_text(name or raw_teacher)
                teacher = imported_teacher_cache.get(cache_key)
                if teacher is None:
                    teacher = _get_or_create_pdf_teacher(
                        actor=actor,
                        document=document,
                        classe_id=target.pk,
                        cell=cell,
                        request_id=request_id,
                        ip=ip,
                    )
                    imported_teacher_cache[cache_key] = teacher
                teacher_id = teacher.pk
        if actor is not None and module_id is not None and teacher_id is not None:
            teacher = teacher_by_id.get(str(teacher_id))
            if teacher is None:
                teacher = imported_teacher_cache.get(normalize_text(raw_teacher))
            if teacher is None:
                teacher = Enseignant.objects.select_for_update().filter(pk=teacher_id).first()
            if teacher is not None:
                _link_pdf_teacher_to_module(
                    module_id=module_id,
                    teacher=teacher,
                    actor=actor,
                    document=document,
                    request_id=request_id,
                    ip=ip,
                )
        sessions.append(
            SessionInput(
                date=date.fromisoformat(str(cell["date"])),
                heure_debut=time.fromisoformat(start),
                heure_fin=time.fromisoformat(end),
                module_id=module_id,
                intitule_source=source_label,
                match_methode=(
                    method.value
                    if method in {MatchMethod.EXACT, MatchMethod.ALIAS, MatchMethod.FUZZY}
                    else MatchMethod.HUMAN.value
                ),
                match_confiance=match_confidence,
                enseignant_id=teacher_id,
                enseignant_source=raw_teacher,
                fin_module_annoncee=bool(cell.get("end_marker", False)),
            )
        )
    return tuple(sessions)


def confirmer_import(
    actor: Utilisateur,
    import_id: UUID | str,
    *,
    request_id: str,
    ip: str | None,
    motif_revision: str = "",
) -> ImportConfirmation:
    """Confirm a reviewed import, requiring a Director reason to replace a published week."""
    scope = _actor_scope(actor)
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    request_id = _request_id(request_id)
    initial = get_import_document(scope, parsed_id)
    if initial.classe_cible_id is None or not isinstance(initial.resultat_json, Mapping):
        raise ImportConflict("A reviewed target class and canonical result are required.")
    if not isinstance(
        initial.decisions_humaines_json, Mapping
    ) or not initial.decisions_humaines_json.get("revue_effectuee"):
        raise ImportConflict("The import must pass an explicit human review before confirmation.")
    canonical = validate_canonical_result(initial.resultat_json, expected_sha256=initial.sha256)
    if any(
        isinstance(anomaly, Mapping) and anomaly.get("severity") == AnomalySeverity.BLOCKING.value
        for anomaly in initial.anomalies_json
    ):
        raise ImportConflict("Blocking schedule anomalies must be resolved before confirmation.")
    if _has_unmatched_official_modules(initial.anomalies_json):
        raise ImportConflict(
            "Unmatched official modules must be resolved and reviewed before confirmation."
        )
    target = get_class(scope, initial.classe_cible_id)
    if not target.est_active:
        raise ImportConflict("The target class is inactive.")

    with transaction.atomic():
        target = lock_class(scope, target.pk)
        if not target.est_active:
            raise ImportConflict("The target class is inactive.")
        document = lock_import_document(scope, parsed_id)
        if document.etat not in {
            ImportDocument.Etat.READY_FOR_REVIEW,
            ImportDocument.Etat.NEEDS_REVIEW,
        }:
            raise ImportConflict("Only a reviewed import can be confirmed.")
        if document.classe_cible_id != target.pk or document.resultat_json != initial.resultat_json:
            raise ImportConflict("The import changed while it was being confirmed.")
        if not document.decisions_humaines_json.get("revue_effectuee"):
            raise ImportConflict(
                "The import must pass an explicit human review before confirmation."
            )
        if any(
            isinstance(anomaly, Mapping)
            and anomaly.get("severity") == AnomalySeverity.BLOCKING.value
            for anomaly in document.anomalies_json
        ):
            raise ImportConflict(
                "Blocking schedule anomalies must be resolved before confirmation."
            )
        if _has_unmatched_official_modules(document.anomalies_json):
            raise ImportConflict(
                "Unmatched official modules must be resolved and reviewed before confirmation."
            )
        sessions = _session_inputs(
            scope,
            document,
            canonical,
            target,
            actor=actor,
            request_id=request_id,
            ip=ip,
        )
        before = _state_snapshot(document)
        try:
            week = get_official_week(
                scope,
                classe_id=target.pk,
                annee_academique_id=target.annee_academique_id,
                numero_semaine=int(canonical["header"]["week_number"]),
            )
            base_version = get_version_courante(scope, week) if week is not None else None
            is_revision = (
                base_version is not None
                and base_version.statut == ProgrammationVersion.Statut.OFFICIELLE
            )
            if is_revision:
                # Pin the revision to the official version observed here; the planning service
                # rechecks this base under lock so a concurrent publication cannot be replaced.
                if actor.role != Utilisateur.Role.DIRECTEUR:
                    raise ImportPolicyViolation(
                        "Une mise à jour d’un planning publié doit être confirmée par le Directeur."
                    )
                if not isinstance(motif_revision, str) or not 5 <= len(
                    motif_revision.strip()
                ) <= 500:
                    raise ImportValidationError(
                        "Indiquez un motif de mise à jour de 5 à 500 caractères."
                    )
            elif motif_revision:
                raise ImportValidationError(
                    "Un motif de révision n’est accepté que pour une semaine déjà publiée."
                )
            version = prepare_programmation_version(
                actor=actor,
                classe_id=target.pk,
                annee_academique_id=target.annee_academique_id,
                numero_semaine=int(canonical["header"]["week_number"]),
                date_debut=str(canonical["header"]["date_start"]),
                date_fin=str(canonical["header"]["date_end"]),
                sessions=sessions,
                request_id=request_id,
                ip=ip,
                source_document_id=document.pk,
                expected_base_version_id=(
                    base_version.pk if is_revision and base_version is not None else None
                ),
                motif_revision=motif_revision.strip() if is_revision else "",
            )
            if version.statut == ProgrammationVersion.Statut.BROUILLON:
                version = confirm_programmation_version(
                    actor=actor,
                    programmation_id=version.programmation_id,
                    version_id=version.pk,
                    request_id=request_id,
                    ip=ip,
                )
            elif version.statut != ProgrammationVersion.Statut.A_VALIDER:
                raise ImportConflict("The linked weekly programme is not in a confirmable state.")
        except (PlanningConflict, PlanningValidationError, PolicyViolation) as exc:
            raise _normalize_planning_error(exc) from exc
        document.etat = ImportDocument.Etat.CONFIRMED
        document.confirmee_le = timezone.now()
        document.save(update_fields=("etat", "confirmee_le", "updated_at"))
        _audit_import(
            actor=actor,
            action="IMPORT_CONFIRMED",
            document=document,
            request_id=request_id,
            ip=ip,
            before=before,
            after={
                "etat": document.etat,
                "programmation_version_id": str(version.pk),
                "programmation_version_statut": version.statut,
            },
        )
        return ImportConfirmation(document=document, programmation_version=version)


def abandonner_import(
    actor: Utilisateur,
    import_id: UUID | str,
    *,
    request_id: str,
    ip: str | None,
) -> ImportDocument:
    """Mark a scoped import discarded without deleting its immutable source PDF."""
    scope = _actor_scope(actor)
    parsed_id = _parse_uuid(import_id, "import_id")
    if parsed_id is None:
        raise ImportValidationError("import_id is required.")
    request_id = _request_id(request_id)
    initial = get_import_document(scope, parsed_id)
    with transaction.atomic():
        if initial.classe_cible_id is not None:
            lock_class(scope, initial.classe_cible_id)
        document = lock_import_document(scope, parsed_id)
        if document.etat in {ImportDocument.Etat.CONFIRMED, ImportDocument.Etat.DISCARDED}:
            raise ImportConflict("A confirmed or discarded import cannot be discarded again.")
        before = _state_snapshot(document)
        document.etat = ImportDocument.Etat.DISCARDED
        document.abandonnee_le = timezone.now()
        document.save(update_fields=("etat", "abandonnee_le", "updated_at"))
        _audit_import(
            actor=actor,
            action="IMPORT_DISCARDED",
            document=document,
            request_id=request_id,
            ip=ip,
            before=before,
            after={"etat": document.etat},
        )
        return document
