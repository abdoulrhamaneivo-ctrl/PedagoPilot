"""Pure validation and canonical signing helpers for daily declarations."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils.crypto import salted_hmac

from apps.accounts.domain.errors import PolicyViolation

BUSINESS_TIME_ZONE = ZoneInfo("Africa/Abidjan")
SUPPORTED_STATUSES = frozenset(
    {"EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL"}
)
STATUSES_REQUIRING_OBSERVATION = frozenset({"ANNULE", "REPORTE", "PARTIEL"})
SIGNATURE_SCHEMA_VERSION = "v1"
SIGNATURE_ALGORITHM = "HMAC-SHA256"
MAX_OBSERVATION_LENGTH = 1000
MAX_RECTIFICATION_REASON_LENGTH = 1000


class ReauthenticationRequired(PolicyViolation):
    """Raised when a sensitive declaration write lacks recent reauthentication."""

    code = "REAUTH_REQUIRED"


class DeclarationValidationError(ValueError):
    """Raised when a daily declaration does not meet its domain contract."""


@dataclass(frozen=True, slots=True)
class DeclarationInput:
    """Validated fields submitted for one stable session identity."""

    seance_id: UUID
    statut: str
    observation: str = ""
    date_report: date | None = None
    heure_debut_report: time | None = None
    heure_fin_report: time | None = None


def _as_uuid(value: Any, field_name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise DeclarationValidationError(f"{field_name} must be a UUID.")
    try:
        return UUID(value)
    except ValueError as exc:
        raise DeclarationValidationError(f"{field_name} must be a UUID.") from exc


def _as_report_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        raise DeclarationValidationError("date_report must be a local calendar date.")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise DeclarationValidationError("date_report must be an ISO date.") from exc
    raise DeclarationValidationError("date_report must be a local calendar date.")


def _as_report_time(value: Any, field_name: str) -> time | None:
    if value is None or value == "":
        return None
    if isinstance(value, time):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = time.fromisoformat(value)
        except ValueError as exc:
            raise DeclarationValidationError(f"{field_name} must be a local time.") from exc
    else:
        raise DeclarationValidationError(f"{field_name} must be a local time.")
    if parsed.tzinfo is not None:
        raise DeclarationValidationError(f"{field_name} must be local wall-clock time.")
    if parsed.second or parsed.microsecond:
        raise DeclarationValidationError(f"{field_name} must have minute precision.")
    return parsed


def normalize_declaration(raw: DeclarationInput | Mapping[str, Any]) -> DeclarationInput:
    """Normalize and validate the user-supplied status and report details."""
    session_id: Any
    status_value: Any
    observation_value: Any
    report_date_value: Any
    report_start_value: Any
    report_end_value: Any
    if isinstance(raw, DeclarationInput):
        session_id = raw.seance_id
        status_value = raw.statut
        observation_value = raw.observation
        report_date_value = raw.date_report
        report_start_value = raw.heure_debut_report
        report_end_value = raw.heure_fin_report
    elif isinstance(raw, Mapping):
        allowed = {
            "seance_id",
            "statut",
            "observation",
            "date_report",
            "heure_debut_report",
            "heure_fin_report",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise DeclarationValidationError(
                f"Unknown declaration fields: {', '.join(sorted(str(key) for key in unknown))}."
            )
        session_id = raw.get("seance_id")
        status_value = raw.get("statut")
        observation_value = raw.get("observation", "")
        report_date_value = raw.get("date_report")
        report_start_value = raw.get("heure_debut_report")
        report_end_value = raw.get("heure_fin_report")
    else:
        raise DeclarationValidationError("Each declaration must be an object.")

    seance_id = _as_uuid(session_id, "seance_id")
    if not isinstance(status_value, str):
        raise DeclarationValidationError("statut must be text.")
    status = status_value.strip()
    if status not in SUPPORTED_STATUSES:
        raise DeclarationValidationError("statut is not supported.")
    if not isinstance(observation_value, str):
        raise DeclarationValidationError("observation must be text.")
    observation = observation_value.strip()
    if len(observation) > MAX_OBSERVATION_LENGTH:
        raise DeclarationValidationError(
            f"observation exceeds {MAX_OBSERVATION_LENGTH} characters."
        )
    if status in STATUSES_REQUIRING_OBSERVATION and not observation:
        raise DeclarationValidationError("observation is required for this statut.")

    report_date = _as_report_date(report_date_value)
    report_start = _as_report_time(report_start_value, "heure_debut_report")
    report_end = _as_report_time(report_end_value, "heure_fin_report")
    has_report_slot = report_start is not None or report_end is not None
    has_report_data = report_date is not None or has_report_slot
    if status != "REPORTE" and has_report_data:
        raise DeclarationValidationError("report details are allowed only for REPORTE.")
    if status == "REPORTE":
        if has_report_data and (report_date is None or report_start is None or report_end is None):
            raise DeclarationValidationError(
                "A report date requires a complete date and time slot."
            )
        if report_start is not None and report_end is not None and report_end <= report_start:
            raise DeclarationValidationError("The report end time must follow its start time.")

    return DeclarationInput(
        seance_id=seance_id,
        statut=status,
        observation=observation,
        date_report=report_date,
        heure_debut_report=report_start,
        heure_fin_report=report_end,
    )


def normalize_declarations(
    declarations: Iterable[DeclarationInput | Mapping[str, Any]],
) -> tuple[DeclarationInput, ...]:
    """Normalize a non-empty batch and give it a stable identity order."""
    normalized = tuple(normalize_declaration(item) for item in declarations)
    if not normalized:
        raise DeclarationValidationError("A declaration batch must contain at least one item.")
    session_ids = tuple(item.seance_id for item in normalized)
    if len(session_ids) != len(set(session_ids)):
        raise DeclarationValidationError("A declaration batch cannot contain duplicate sessions.")
    return tuple(sorted(normalized, key=lambda item: str(item.seance_id)))


def _validated_local_time(value: time, field_name: str) -> time:
    if not isinstance(value, time) or value.tzinfo is not None:
        raise DeclarationValidationError(f"{field_name} must be local wall-clock time.")
    if value.second or value.microsecond:
        raise DeclarationValidationError(f"{field_name} must have minute precision.")
    return value


def _aware_instant(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise DeclarationValidationError(f"{field_name} must be timezone-aware.")
    return value


def session_has_started(session_date: date, start_time: time, *, now: datetime) -> bool:
    """Return whether a session's local start has arrived in Africa/Abidjan."""
    if not isinstance(session_date, date) or isinstance(session_date, datetime):
        raise DeclarationValidationError("session_date must be a calendar date.")
    local_start_time = _validated_local_time(start_time, "start_time")
    aware_now = _aware_instant(now, "now").astimezone(BUSINESS_TIME_ZONE)
    local_start = datetime.combine(session_date, local_start_time, tzinfo=BUSINESS_TIME_ZONE)
    return aware_now >= local_start


def session_is_late(
    session_date: date,
    end_time: time,
    *,
    signed_at: datetime,
    threshold_hours: int | float = 24,
) -> bool:
    """Return a late marker without blocking a declaration made after the threshold."""
    if not isinstance(session_date, date) or isinstance(session_date, datetime):
        raise DeclarationValidationError("session_date must be a calendar date.")
    local_end_time = _validated_local_time(end_time, "end_time")
    aware_signed_at = _aware_instant(signed_at, "signed_at").astimezone(BUSINESS_TIME_ZONE)
    if (
        isinstance(threshold_hours, bool)
        or not isinstance(threshold_hours, (int, float))
        or not math.isfinite(float(threshold_hours))
        or threshold_hours <= 0
    ):
        raise DeclarationValidationError("threshold_hours must be a positive number.")
    session_end = datetime.combine(session_date, local_end_time, tzinfo=BUSINESS_TIME_ZONE)
    return aware_signed_at > session_end + timedelta(hours=float(threshold_hours))


def effective_minutes(statut: str, duree_minutes: int) -> int:
    """Return a declaration's contribution to completed hours (RG-25/26)."""
    if not isinstance(statut, str) or statut not in SUPPORTED_STATUSES:
        raise DeclarationValidationError("statut is not supported.")
    if (
        isinstance(duree_minutes, bool)
        or not isinstance(duree_minutes, int)
        or duree_minutes <= 0
    ):
        raise DeclarationValidationError("duree_minutes must be a positive integer.")
    return duree_minutes if statut == "EFFECTUE" else 0


def canonical_json(payload: Mapping[str, Any]) -> str:
    """Serialize a JSON mapping deterministically, rejecting non-JSON values."""
    if not isinstance(payload, Mapping):
        raise DeclarationValidationError("The signed payload must be a JSON object.")
    try:
        return json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise DeclarationValidationError(
            "The signed payload must contain valid JSON values."
        ) from exc


def declaration_content_hash(payload: Mapping[str, Any]) -> str:
    """Return SHA-256 for an idempotency payload without persisting its contents."""
    encoded = canonical_json(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def declaration_signature_hash(
    payload: Mapping[str, Any],
    *,
    secret: str,
    schema_version: str = SIGNATURE_SCHEMA_VERSION,
) -> str:
    """Return a versioned HMAC-SHA256 over a canonical declaration signature."""
    if not isinstance(secret, str) or not secret:
        raise DeclarationValidationError("A signing secret is required.")
    if not isinstance(schema_version, str) or not schema_version.strip():
        raise DeclarationValidationError("A signature schema version is required.")
    envelope = {
        "algorithm": SIGNATURE_ALGORITHM,
        "schema_version": schema_version,
        "payload": payload,
    }
    encoded = canonical_json(envelope)
    salt = f"pedago-pilot.declaration.signature.{schema_version}"
    return salted_hmac(
        salt,
        encoded,
        secret=secret,
        algorithm="sha256",
    ).hexdigest()


