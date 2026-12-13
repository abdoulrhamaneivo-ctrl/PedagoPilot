"""Pure validation and deterministic diff rules for weekly programmes."""

from __future__ import annotations

import math
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID


class PlanningValidationError(ValueError):
    """A structured programme violates a business rule."""


class PlanningConflict(RuntimeError):
    """A programme write conflicts with its current version or a database rule."""


@dataclass(frozen=True, slots=True)
class SessionInput:
    """Normalized schedule-cell data accepted from a trusted import adapter."""

    date: date
    heure_debut: time
    heure_fin: time
    module_id: UUID | None
    intitule_source: str
    match_methode: str = "HUMAN"
    match_confiance: float | None = None
    enseignant_id: UUID | None = None
    enseignant_source: str = ""
    type_seance: str = "REGULIERE"
    origine_seance_id: UUID | None = None
    statut_suivi: str = "NON_RENSEIGNE"
    fin_module_annoncee: bool = False

    @property
    def duree_minutes(self) -> int:
        """Return the computed integral duration for a same-day meeting."""
        start = self.heure_debut.hour * 60 + self.heure_debut.minute
        end = self.heure_fin.hour * 60 + self.heure_fin.minute
        return end - start


def _as_date(value: Any, field_name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise PlanningValidationError(f"{field_name} must be an ISO date.") from exc
    raise PlanningValidationError(f"{field_name} must be a date.")


def _as_time(value: Any, field_name: str) -> time:
    if isinstance(value, time):
        normalized = value.replace(tzinfo=None)
        if value.tzinfo is not None:
            raise PlanningValidationError(f"{field_name} must be a local wall-clock time.")
        if normalized.second or normalized.microsecond:
            raise PlanningValidationError(f"{field_name} must have minute precision.")
        return normalized
    if isinstance(value, str):
        try:
            parsed = time.fromisoformat(value)
        except ValueError as exc:
            raise PlanningValidationError(f"{field_name} must be an ISO time.") from exc
        return _as_time(parsed, field_name)
    raise PlanningValidationError(f"{field_name} must be a local wall-clock time.")


def _as_uuid(value: Any, field_name: str, *, nullable: bool = False) -> UUID | None:
    if nullable and value in (None, ""):
        return None
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError as exc:
            raise PlanningValidationError(f"{field_name} must be a UUID.") from exc
    raise PlanningValidationError(f"{field_name} must be a UUID.")


def _text(value: Any, field_name: str, *, required: bool, max_length: int) -> str:
    if not isinstance(value, str):
        raise PlanningValidationError(f"{field_name} must be text.")
    cleaned = " ".join(value.split())
    if required and not cleaned:
        raise PlanningValidationError(f"{field_name} must not be blank.")
    if len(cleaned) > max_length:
        raise PlanningValidationError(f"{field_name} exceeds {max_length} characters.")
    return cleaned


def _is_pause_or_blank(label: str) -> bool:
    decomposed = unicodedata.normalize("NFKD", label.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return not plain.strip() or "pause" in plain


def normalize_session(raw: SessionInput | Mapping[str, Any]) -> SessionInput | None:
    """Normalize one importer cell; blank and pause rows produce no session (RG-11)."""
    if isinstance(raw, SessionInput):
        session = replace(raw, match_methode="HUMAN") if raw.match_methode is None else raw
    elif isinstance(raw, Mapping):
        raw_label = raw.get("intitule_source", "")
        if raw_label is None:
            raw_label = ""
        label = _text(
            raw_label,
            "intitule_source",
            required=False,
            max_length=255,
        )
        if _is_pause_or_blank(label):
            return None
        confidence = raw.get("match_confiance")
        if confidence is not None:
            if isinstance(confidence, bool) or not isinstance(confidence, (float, int, Decimal)):
                raise PlanningValidationError("match_confiance must be a number between 0 and 1.")
            confidence = float(confidence)
            if not math.isfinite(confidence) or not 0 <= confidence <= 1:
                raise PlanningValidationError("match_confiance must be a number between 0 and 1.")
        raw_match_method = raw.get("match_methode")
        if raw_match_method in (None, ""):
            raw_match_method = "HUMAN"
        session = SessionInput(
            date=_as_date(raw.get("date"), "date"),
            heure_debut=_as_time(raw.get("heure_debut"), "heure_debut"),
            heure_fin=_as_time(raw.get("heure_fin"), "heure_fin"),
            module_id=_as_uuid(raw.get("module_id"), "module_id", nullable=True),
            intitule_source=label,
            match_methode=_text(
                raw_match_method,
                "match_methode",
                required=True,
                max_length=8,
            ),
            match_confiance=confidence,
            enseignant_id=_as_uuid(raw.get("enseignant_id"), "enseignant_id", nullable=True),
            enseignant_source=_text(
                raw.get("enseignant_source", ""),
                "enseignant_source",
                required=False,
                max_length=255,
            ),
            type_seance=_text(
                raw.get("type_seance", "REGULIERE"), "type_seance", required=True, max_length=12
            ),
            origine_seance_id=_as_uuid(
                raw.get("origine_seance_id"), "origine_seance_id", nullable=True
            ),
            statut_suivi=_text(
                raw.get("statut_suivi", "NON_RENSEIGNE"),
                "statut_suivi",
                required=True,
                max_length=20,
            ),
            fin_module_annoncee=raw.get("fin_module_annoncee", False),
        )
    else:
        raise PlanningValidationError("Each session must be an object.")

    if not isinstance(session.intitule_source, str):
        raise PlanningValidationError("intitule_source must be text.")
    if _is_pause_or_blank(session.intitule_source):
        return None
    if not isinstance(session.date, date) or isinstance(session.date, datetime):
        raise PlanningValidationError("date must be a date.")
    if not isinstance(session.heure_debut, time) or not isinstance(session.heure_fin, time):
        raise PlanningValidationError("Session times must be local wall-clock times.")
    if session.heure_debut.tzinfo is not None or session.heure_fin.tzinfo is not None:
        raise PlanningValidationError("Session times must be local wall-clock times.")
    if session.heure_debut.second or session.heure_debut.microsecond:
        raise PlanningValidationError("heure_debut must have minute precision.")
    if session.heure_fin.second or session.heure_fin.microsecond:
        raise PlanningValidationError("heure_fin must have minute precision.")
    if session.heure_fin <= session.heure_debut:
        raise PlanningValidationError("heure_fin must be later than heure_debut.")
    if session.duree_minutes <= 0:
        raise PlanningValidationError("Session duration must be a positive number of minutes.")
    if len(session.intitule_source) > 255:
        raise PlanningValidationError("intitule_source exceeds 255 characters.")
    if session.module_id is not None and not isinstance(session.module_id, UUID):
        raise PlanningValidationError("module_id must be a UUID or null.")
    if session.enseignant_id is not None and not isinstance(session.enseignant_id, UUID):
        raise PlanningValidationError("enseignant_id must be a UUID or null.")
    if session.origine_seance_id is not None and not isinstance(session.origine_seance_id, UUID):
        raise PlanningValidationError("origine_seance_id must be a UUID or null.")
    if not isinstance(session.type_seance, str) or session.type_seance not in {
        "REGULIERE",
        "RATTRAPAGE",
    }:
        raise PlanningValidationError("type_seance must be REGULIERE or RATTRAPAGE.")
    if not isinstance(session.match_methode, str) or session.match_methode not in {
        "EXACT",
        "ALIAS",
        "FUZZY",
        "HUMAN",
    }:
        raise PlanningValidationError("match_methode is not supported.")
    if session.match_confiance is not None:
        if isinstance(session.match_confiance, bool) or not isinstance(
            session.match_confiance, (float, int, Decimal)
        ):
            raise PlanningValidationError("match_confiance must be a number between 0 and 1.")
        confidence = float(session.match_confiance)
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise PlanningValidationError("match_confiance must be between 0 and 1.")
    if not isinstance(session.enseignant_source, str) or len(session.enseignant_source) > 255:
        raise PlanningValidationError("enseignant_source must be text of at most 255 characters.")
    if not isinstance(session.statut_suivi, str) or session.statut_suivi not in {
        "NON_RENSEIGNE",
        "EFFECTUE",
        "NON_EFFECTUE",
        "ANNULE",
        "REPORTE",
        "PARTIEL",
    }:
        raise PlanningValidationError("statut_suivi is not supported.")
    if not isinstance(session.fin_module_annoncee, bool):
        raise PlanningValidationError("fin_module_annoncee must be boolean.")
    return session


def normalize_sessions(
    sessions: Iterable[SessionInput | Mapping[str, Any]],
    *,
    date_debut: date,
    date_fin: date,
) -> tuple[SessionInput, ...]:
    """Normalize and validate schedule cells within the explicit week bounds."""
    if (
        not isinstance(date_debut, date)
        or isinstance(date_debut, datetime)
        or not isinstance(date_fin, date)
        or isinstance(date_fin, datetime)
    ):
        raise PlanningValidationError("Programme bounds must be dates.")
    if date_fin < date_debut:
        raise PlanningValidationError("date_fin cannot precede date_debut.")
    normalized: list[SessionInput] = []
    for raw in sessions:
        session = normalize_session(raw)
        if session is None:
            continue
        if not date_debut <= session.date <= date_fin:
            raise PlanningValidationError("Every session date must be within the programme bounds.")
        normalized.append(session)

    keys = [session_diff_key(session) for session in normalized]
    if len(keys) != len(set(keys)):
        raise PlanningValidationError("A programme cannot contain duplicate session diff keys.")

    ordered = sorted(normalized, key=lambda row: (row.date, row.heure_debut, row.heure_fin))
    previous_by_day: dict[date, SessionInput] = {}
    for session in ordered:
        previous = previous_by_day.get(session.date)
        if previous is not None and session.heure_debut < previous.heure_fin:
            raise PlanningValidationError("Sessions in one programme cannot overlap.")
        previous_by_day[session.date] = session
    return tuple(ordered)


def validate_week(
    *,
    numero_semaine: int,
    date_debut: date,
    date_fin: date,
    academic_start: date,
    academic_end: date | None,
) -> None:
    """Validate an explicit week number and date range without ISO inference."""
    if any(
        not isinstance(value, date) or isinstance(value, datetime)
        for value in (date_debut, date_fin, academic_start)
    ):
        raise PlanningValidationError("Programme bounds and academic year limits must be dates.")
    if academic_end is not None and (
        not isinstance(academic_end, date) or isinstance(academic_end, datetime)
    ):
        raise PlanningValidationError("The academic year end must be a date or null.")
    if isinstance(numero_semaine, bool) or not isinstance(numero_semaine, int):
        raise PlanningValidationError("numero_semaine must be a whole number.")
    if not 1 <= numero_semaine <= 53:
        raise PlanningValidationError("numero_semaine must be between 1 and 53.")
    if date_fin < date_debut:
        raise PlanningValidationError("date_fin cannot precede date_debut.")
    if academic_end is not None and academic_end < academic_start:
        raise PlanningValidationError("The academic year end cannot precede its start.")
    if date_debut < academic_start or (academic_end is not None and date_fin > academic_end):
        raise PlanningValidationError("Programme bounds must fall within the academic year.")


def session_diff_key(session: SessionInput | Mapping[str, Any]) -> tuple[str, str, str, str]:
    """Return the explicit session-comparison key from §6.2."""
    if isinstance(session, SessionInput):
        values = (session.date, session.heure_debut, session.heure_fin, session.module_id)
    else:
        values = (
            _as_date(session.get("date"), "date"),
            _as_time(session.get("heure_debut"), "heure_debut"),
            _as_time(session.get("heure_fin"), "heure_fin"),
            _as_uuid(session.get("module_id"), "module_id", nullable=True),
        )
    day, start, end, module_id = values
    return (
        day.isoformat(),
        start.isoformat(timespec="minutes"),
        end.isoformat(timespec="minutes"),
        str(module_id or ""),
    )


def _session_payload(session: Any) -> dict[str, Any]:
    if isinstance(session, SessionInput):
        return {
            "date": session.date.isoformat(),
            "heure_debut": session.heure_debut.isoformat(timespec="minutes"),
            "heure_fin": session.heure_fin.isoformat(timespec="minutes"),
            "module_id": str(session.module_id) if session.module_id else None,
            "enseignant_id": str(session.enseignant_id) if session.enseignant_id else None,
            "enseignant_source": session.enseignant_source,
            "intitule_source": session.intitule_source,
        }
    if isinstance(session, Mapping):
        normalized = normalize_session(session)
        if normalized is None:
            return {
                "date": "",
                "heure_debut": "",
                "heure_fin": "",
                "module_id": None,
                "enseignant_id": None,
                "enseignant_source": "",
                "intitule_source": "",
            }
        return _session_payload(normalized)
    return _session_payload(
        {
            name: getattr(session, name, None)
            for name in (
                "date",
                "heure_debut",
                "heure_fin",
                "module_id",
                "enseignant_id",
                "enseignant_source",
                "intitule_source",
            )
        }
    )


def session_payload(session: Any) -> dict[str, Any]:
    """Return stable diff fields from a domain value, mapping, or ORM occurrence."""
    return _session_payload(session)


def _row_sort_key(row: SessionInput | Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    payload = _session_payload(row)
    return (
        payload["date"],
        payload["heure_debut"],
        payload["heure_fin"],
        payload["module_id"] or "",
        payload["intitule_source"],
    )


def _diff_signature(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[str, ...]:
    changes: list[str] = []
    if old["date"] != new["date"]:
        changes.append("CHANGEMENT_JOUR")
    if (old["heure_debut"], old["heure_fin"]) != (
        new["heure_debut"],
        new["heure_fin"],
    ):
        changes.append("CHANGEMENT_HORAIRE")
    if old["module_id"] != new["module_id"]:
        changes.append("CHANGEMENT_MODULE")
    if (old.get("enseignant_id"), old.get("enseignant_source")) != (
        new.get("enseignant_id"),
        new.get("enseignant_source"),
    ):
        changes.append("CHANGEMENT_ENSEIGNANT")
    return tuple(changes)


def diff_sessions(
    old_sessions: Iterable[SessionInput | Mapping[str, Any]],
    new_sessions: Iterable[SessionInput | Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Compare versions deterministically by key, then conservative slot matching.

    Exact diff keys preserve identity. Remaining old/new rows are paired for an
    explicit movement only where the relationship is unambiguous; ambiguous
    edits remain an addition and a removal rather than a guessed identity.
    """
    old_rows = sorted((_session_payload(row) for row in old_sessions), key=_row_sort_key)
    new_rows = sorted((_session_payload(row) for row in new_sessions), key=_row_sort_key)

    def key(payload: Mapping[str, Any]) -> tuple[str, str, str, str]:
        return (
            payload["date"],
            payload["heure_debut"],
            payload["heure_fin"],
            payload["module_id"] or "",
        )

    old_by_key = {key(row): row for row in old_rows}
    new_by_key = {key(row): row for row in new_rows}
    matched_old = set(old_by_key) & set(new_by_key)
    unchanged: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for row_key in sorted(matched_old):
        before, after = old_by_key[row_key], new_by_key[row_key]
        changes = _diff_signature(before, after)
        if changes:
            changed.append({"type": list(changes), "avant": before, "apres": after})
        else:
            unchanged.append({"avant": before, "apres": after})

    remaining_old = [row for row in old_rows if key(row) not in matched_old]
    remaining_new = [row for row in new_rows if key(row) not in matched_old]

    # Pair unique same-module movements first (day/hour changes).
    old_module: dict[str, list[dict[str, Any]]] = defaultdict(list)
    new_module: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in remaining_old:
        if row["module_id"]:
            old_module[row["module_id"]].append(row)
    for row in remaining_new:
        if row["module_id"]:
            new_module[row["module_id"]].append(row)
    paired_old: set[int] = set()
    paired_new: set[int] = set()
    for module_id in sorted(set(old_module) & set(new_module)):
        olds = old_module[module_id]
        news = new_module[module_id]
        if len(olds) == len(news) == 1:
            before, after = olds[0], news[0]
            changes = _diff_signature(before, after)
            if changes:
                changed.append({"type": list(changes), "avant": before, "apres": after})
                paired_old.add(id(before))
                paired_new.add(id(after))

    # A module replacement is inferable only at a unique identical time slot.
    old_slot: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    new_slot: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in remaining_old:
        if id(row) not in paired_old:
            old_slot[(row["date"], row["heure_debut"], row["heure_fin"])].append(row)
    for row in remaining_new:
        if id(row) not in paired_new:
            new_slot[(row["date"], row["heure_debut"], row["heure_fin"])].append(row)
    for slot in sorted(set(old_slot) & set(new_slot)):
        olds, news = old_slot[slot], new_slot[slot]
        if len(olds) == len(news) == 1:
            before, after = olds[0], news[0]
            changes = _diff_signature(before, after)
            if changes:
                changed.append({"type": list(changes), "avant": before, "apres": after})
                paired_old.add(id(before))
                paired_new.add(id(after))

    removed = [row for row in remaining_old if id(row) not in paired_old]
    added = [row for row in remaining_new if id(row) not in paired_new]
    changed.sort(key=lambda item: (_row_sort_key(item["avant"]), _row_sort_key(item["apres"])))
    return {
        "ajoutees": sorted(added, key=_row_sort_key),
        "supprimees": sorted(removed, key=_row_sort_key),
        "modifiees": changed,
        "inchangees": unchanged,
    }


def touched_old_sessions(diff: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Return old occurrences that would be removed or displaced by a revision."""
    rows = list(diff.get("supprimees", ()))
    rows.extend(item["avant"] for item in diff.get("modifiees", ()))
    return tuple(sorted(rows, key=_row_sort_key))
