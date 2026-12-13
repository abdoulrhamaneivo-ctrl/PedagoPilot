"""Pure contracts, matching, reconciliation, and checks for timetable imports."""

from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time
from difflib import SequenceMatcher
from enum import StrEnum
from typing import Any
from uuid import UUID


class ImportValidationError(ValueError):
    """Raised when an extraction does not satisfy the canonical import contract."""


class MatchMethod(StrEnum):
    EXACT = "EXACT"
    ALIAS = "ALIAS"
    FUZZY = "FUZZY"
    HUMAN = "HUMAN"
    UNMATCHED = "UNMATCHED"


class AnomalySeverity(StrEnum):
    WARNING = "ALERTE"
    BLOCKING = "BLOQUANTE"


@dataclass(frozen=True, slots=True)
class ClassCandidate:
    """One class already filtered to the actor's server-derived scope."""

    id: UUID
    name: str
    aliases: tuple[str, ...]
    level: str
    semester_numbers: tuple[int, ...]
    academic_year: str
    faculty_codes: tuple[str, ...]
    institution_names: tuple[str, ...]
    active: bool


@dataclass(frozen=True, slots=True)
class ModuleCandidate:
    """A module from the selected class and semester only."""

    id: UUID
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClassIdentification:
    state: str
    candidate_id: UUID | None
    score: float | None
    blocked_reason: str = ""
    candidates: tuple[tuple[UUID, float], ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleMatch:
    method: MatchMethod
    candidate_id: UUID | None
    score: float
    margin: float
    candidates: tuple[tuple[UUID, float], ...] = ()


@dataclass(frozen=True, slots=True)
class ImportAnomaly:
    code: str
    severity: AnomalySeverity
    message: str
    evidence: str = ""
    cell_id: str = ""

    @property
    def blocking(self) -> bool:
        return self.severity == AnomalySeverity.BLOCKING


@dataclass(frozen=True, slots=True)
class ScheduleAnalysis:
    anomalies: tuple[ImportAnomaly, ...]
    revision_required: bool

    @property
    def has_blocking_anomalies(self) -> bool:
        return any(item.blocking for item in self.anomalies)

    @property
    def requires_human_review(self) -> bool:
        return self.revision_required or any(not item.blocking for item in self.anomalies)


_TOP_LEVEL_KEYS = {
    "schema_version",
    "document",
    "header",
    "slots",
    "cells",
    "anomalies",
    "extractor",
}
_DOCUMENT_KEYS = {"pages", "text_layer", "source_sha256"}
_HEADER_KEYS = {
    "institution_raw",
    "direction_raw",
    "faculty_code_raw",
    "level_raw",
    "level",
    "semester",
    "class_name_raw",
    "academic_year",
    "week_number",
    "date_start",
    "date_end",
    "signatory_raw",
    "signatory_role_raw",
    "confidence",
    "evidence",
}
_HEADER_CONFIDENCE_KEYS = {"level", "semester", "class_name", "week", "dates"}
_SLOT_KEYS = {
    "slot_id",
    "start",
    "end",
    "kind",
    "label_raw",
    "inferred",
    "confidence",
    "evidence",
}
_CELL_KEYS = {
    "date",
    "weekday",
    "slot_id",
    "empty",
    "module_raw",
    "teacher_raw",
    "teacher_title",
    "teacher_name",
    "confidence",
    "evidence",
    "end_marker",
    "flags",
}
_ANOMALY_KEYS = {"code", "severity", "description", "evidence"}
_EXTRACTOR_KEYS = {"method", "llm_model", "prompt_version"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_WEEKDAYS = {
    "MONDAY": 0,
    "TUESDAY": 1,
    "WEDNESDAY": 2,
    "THURSDAY": 3,
    "FRIDAY": 4,
    "SATURDAY": 5,
    "SUNDAY": 6,
}
_LEVEL_FOR_SEMESTER = {
    1: "L1",
    2: "L1",
    3: "L2",
    4: "L2",
    5: "L3",
    6: "L3",
    7: "M1",
    8: "M1",
    9: "M2",
    10: "M2",
}

# Timetable extraction limits sized well above a normal one-week schedule.
# They bound validation work and the JSON stored in PostgreSQL.
MAX_CANONICAL_SLOTS = 128
MAX_CANONICAL_CELLS = 1000
MAX_CANONICAL_ANOMALIES = 100
MAX_FLAGS_PER_CELL = 20


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise ImportValidationError(f"{label} must be an object with text keys.")
    return value


def _strict_keys(value: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unsupported = set(value) - allowed
    if unsupported:
        # Database IDs are especially sensitive: they can only be supplied by a
        # human review action and are never accepted in model output.
        raise ImportValidationError(f"{label} contains unsupported field(s).")


def _required_text(value: object, label: str, *, allow_blank: bool = False) -> str:
    if not isinstance(value, str):
        raise ImportValidationError(f"{label} must be text.")
    cleaned = " ".join(value.split())
    if not allow_blank and not cleaned:
        raise ImportValidationError(f"{label} must not be blank.")
    if len(cleaned) > 1000:
        raise ImportValidationError(f"{label} exceeds 1000 characters.")
    return cleaned


def _confidence(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ImportValidationError(f"{label} confidence must be numeric.")
    score = float(value)
    if not 0 <= score <= 1:
        raise ImportValidationError(f"{label} confidence must be between 0 and 1.")
    return score


def _parse_iso_date(value: object, label: str) -> date:
    if not isinstance(value, str):
        raise ImportValidationError(f"{label} must be an ISO date.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ImportValidationError(f"{label} must be an ISO date.") from exc
    if parsed.isoformat() != value:
        raise ImportValidationError(f"{label} must be an ISO date.")
    return parsed


def _parse_time(value: object, label: str, *, nullable: bool = False) -> time | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise ImportValidationError(f"{label} must be an HH:MM time.")
    try:
        parsed = time.fromisoformat(value)
    except ValueError as exc:
        raise ImportValidationError(f"{label} must be an HH:MM time.") from exc
    if parsed.second or parsed.microsecond or parsed.tzinfo is not None:
        raise ImportValidationError(f"{label} must use whole minutes without a timezone.")
    return parsed


def validate_canonical_result(
    payload: object,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate and copy a schema v1 extraction without trusting any model IDs."""
    result = _mapping(payload, "result")
    _strict_keys(result, _TOP_LEVEL_KEYS, "result")
    required_top = _TOP_LEVEL_KEYS
    if set(result) != required_top:
        raise ImportValidationError("result must contain every canonical top-level field.")
    if result["schema_version"] != "1.0":
        raise ImportValidationError("schema_version must be '1.0'.")

    document = _mapping(result["document"], "document")
    _strict_keys(document, _DOCUMENT_KEYS, "document")
    if set(document) != _DOCUMENT_KEYS:
        raise ImportValidationError("document must contain pages, text_layer, and source_sha256.")
    pages = document["pages"]
    if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= 3:
        raise ImportValidationError("document.pages must be an integer from 1 to 3.")
    if not isinstance(document["text_layer"], bool):
        raise ImportValidationError("document.text_layer must be a boolean.")
    source_sha256 = document["source_sha256"]
    if not isinstance(source_sha256, str) or not _SHA256.fullmatch(source_sha256):
        raise ImportValidationError(
            "document.source_sha256 must be a lowercase SHA-256 hex digest."
        )
    if expected_sha256 is not None and source_sha256 != expected_sha256:
        raise ImportValidationError("document.source_sha256 does not match the uploaded PDF.")

    header = _mapping(result["header"], "header")
    _strict_keys(header, _HEADER_KEYS, "header")
    if set(header) != _HEADER_KEYS:
        raise ImportValidationError("header is missing canonical fields.")
    for field in (
        "institution_raw",
        "direction_raw",
        "faculty_code_raw",
        "level_raw",
        "class_name_raw",
        "academic_year",
        "signatory_raw",
        "signatory_role_raw",
    ):
        _required_text(
            header[field],
            f"header.{field}",
            allow_blank=field in {"direction_raw", "signatory_raw", "signatory_role_raw"},
        )
    if header["level"] not in _LEVEL_FOR_SEMESTER.values():
        raise ImportValidationError("header.level must be L1, L2, L3, M1, or M2.")
    semester = header["semester"]
    if isinstance(semester, bool) or not isinstance(semester, int) or not 1 <= semester <= 10:
        raise ImportValidationError("header.semester must be an integer between 1 and 10.")
    week_number = header["week_number"]
    if (
        isinstance(week_number, bool)
        or not isinstance(week_number, int)
        or not 1 <= week_number <= 53
    ):
        raise ImportValidationError("header.week_number must be an integer from 1 to 53.")
    if not re.fullmatch(r"\d{4}-\d{4}", str(header["academic_year"])):
        raise ImportValidationError("header.academic_year must use YYYY-YYYY format.")
    for field in ("date_start", "date_end"):
        _parse_iso_date(header[field], f"header.{field}")

    confidence = _mapping(header["confidence"], "header.confidence")
    _strict_keys(confidence, _HEADER_CONFIDENCE_KEYS, "header.confidence")
    if set(confidence) != _HEADER_CONFIDENCE_KEYS:
        raise ImportValidationError("header.confidence is missing a derived field.")
    for field, value in confidence.items():
        _confidence(value, f"header.{field}")
    evidence = _mapping(header["evidence"], "header.evidence")
    _strict_keys(evidence, _HEADER_CONFIDENCE_KEYS, "header.evidence")
    if set(evidence) != _HEADER_CONFIDENCE_KEYS:
        raise ImportValidationError("header.evidence is missing a derived field.")
    for field, value in evidence.items():
        _required_text(value, f"header.{field} evidence")

    slots = result["slots"]
    if not isinstance(slots, list) or not slots:
        raise ImportValidationError("slots must be a non-empty array.")
    if len(slots) > MAX_CANONICAL_SLOTS:
        raise ImportValidationError(f"slots must contain at most {MAX_CANONICAL_SLOTS} items.")
    slots_by_id: dict[str, Mapping[str, Any]] = {}
    for index, raw_slot in enumerate(slots):
        slot = _mapping(raw_slot, f"slots[{index}]")
        _strict_keys(slot, _SLOT_KEYS, f"slots[{index}]")
        required = {"slot_id", "start", "end", "kind"}
        if not required <= set(slot):
            raise ImportValidationError(f"slots[{index}] is missing required fields.")
        slot_id = _required_text(slot["slot_id"], f"slots[{index}].slot_id")
        if slot_id in slots_by_id:
            raise ImportValidationError("slot_id values must be unique.")
        if slot["kind"] not in {"COURSE", "BREAK"}:
            raise ImportValidationError(f"slots[{index}].kind must be COURSE or BREAK.")
        start = _parse_time(slot["start"], f"slots[{index}].start", nullable=True)
        end = _parse_time(slot["end"], f"slots[{index}].end", nullable=True)
        if slot["kind"] == "COURSE" and (start is None or end is None):
            raise ImportValidationError("course slots require start and end times.")
        if (start is None) != (end is None):
            raise ImportValidationError("slot start and end must both be present or absent.")
        if slot["kind"] == "BREAK" and start is None and "inferred" not in slot:
            raise ImportValidationError("an inferred break requires its source evidence.")
        if "label_raw" in slot:
            _required_text(slot["label_raw"], f"slots[{index}].label_raw", allow_blank=True)
        if "inferred" in slot:
            _required_text(slot["inferred"], f"slots[{index}].inferred")
        if "confidence" in slot:
            _confidence(slot["confidence"], f"slots[{index}]")
        if "evidence" in slot:
            _required_text(slot["evidence"], f"slots[{index}].evidence")
        slots_by_id[slot_id] = slot

    cells = result["cells"]
    if not isinstance(cells, list):
        raise ImportValidationError("cells must be an array.")
    if len(cells) > MAX_CANONICAL_CELLS:
        raise ImportValidationError(f"cells must contain at most {MAX_CANONICAL_CELLS} items.")
    seen_cells: set[tuple[str, str]] = set()
    for index, raw_cell in enumerate(cells):
        cell = _mapping(raw_cell, f"cells[{index}]")
        _strict_keys(cell, _CELL_KEYS, f"cells[{index}]")
        required_cell = {"date", "weekday", "slot_id"}
        if not required_cell <= set(cell):
            raise ImportValidationError(f"cells[{index}] is missing its date, weekday, or slot_id.")
        cell_date = _parse_iso_date(cell["date"], f"cells[{index}].date")
        if cell["weekday"] not in _WEEKDAYS:
            raise ImportValidationError(f"cells[{index}].weekday is not a weekday enum.")
        slot_id = cell["slot_id"]
        if not isinstance(slot_id, str) or slot_id not in slots_by_id:
            raise ImportValidationError(f"cells[{index}].slot_id references an unknown slot_id.")
        cell_key = (cell_date.isoformat(), slot_id)
        if cell_key in seen_cells:
            raise ImportValidationError("cells must not duplicate a date and slot_id.")
        seen_cells.add(cell_key)
        if "empty" in cell and not isinstance(cell["empty"], bool):
            raise ImportValidationError(f"cells[{index}].empty must be a boolean.")
        empty = cell.get("empty", False)
        if empty:
            if any(
                key in cell and cell[key] not in (None, "", [], False)
                for key in ("module_raw", "teacher_raw", "end_marker")
            ):
                raise ImportValidationError("an empty cell cannot contain a course value.")
            continue
        if "module_raw" in cell:
            _required_text(cell["module_raw"], f"cells[{index}].module_raw", allow_blank=True)
        if "teacher_raw" in cell:
            _required_text(cell["teacher_raw"], f"cells[{index}].teacher_raw", allow_blank=True)
        for field in ("teacher_title", "teacher_name"):
            if field in cell:
                _required_text(cell[field], f"cells[{index}].{field}", allow_blank=True)
        if "confidence" in cell:
            _confidence(cell["confidence"], f"cells[{index}]")
        if "evidence" in cell:
            _required_text(cell["evidence"], f"cells[{index}].evidence")
        if "end_marker" in cell and not isinstance(cell["end_marker"], bool):
            raise ImportValidationError(f"cells[{index}].end_marker must be a boolean.")
        if "flags" in cell and (
            not isinstance(cell["flags"], list)
            or len(cell["flags"]) > MAX_FLAGS_PER_CELL
            or any(not isinstance(flag, str) for flag in cell["flags"])
        ):
            raise ImportValidationError(
                f"cells[{index}].flags must contain at most {MAX_FLAGS_PER_CELL} text items."
            )
        if "flags" in cell:
            for flag_index, flag in enumerate(cell["flags"]):
                _required_text(flag, f"cells[{index}].flags[{flag_index}]", allow_blank=True)
        if cell.get("module_raw") and ("confidence" not in cell or "evidence" not in cell):
            raise ImportValidationError(
                "every extracted course cell requires confidence and evidence."
            )

    anomalies = result["anomalies"]
    if not isinstance(anomalies, list):
        raise ImportValidationError("anomalies must be an array.")
    if len(anomalies) > MAX_CANONICAL_ANOMALIES:
        raise ImportValidationError(
            f"anomalies must contain at most {MAX_CANONICAL_ANOMALIES} items."
        )
    for index, raw_anomaly in enumerate(anomalies):
        anomaly = _mapping(raw_anomaly, f"anomalies[{index}]")
        _strict_keys(anomaly, _ANOMALY_KEYS, f"anomalies[{index}]")
        if not {"code", "severity", "description"} <= set(anomaly):
            raise ImportValidationError(f"anomalies[{index}] is missing required fields.")
        _required_text(anomaly["code"], f"anomalies[{index}].code")
        if anomaly["severity"] not in {item.value for item in AnomalySeverity}:
            raise ImportValidationError(f"anomalies[{index}].severity is invalid.")
        _required_text(anomaly["description"], f"anomalies[{index}].description")
        if "evidence" in anomaly:
            _required_text(anomaly["evidence"], f"anomalies[{index}].evidence", allow_blank=True)

    extractor = _mapping(result["extractor"], "extractor")
    _strict_keys(extractor, _EXTRACTOR_KEYS, "extractor")
    if set(extractor) != _EXTRACTOR_KEYS:
        raise ImportValidationError("extractor must contain method, llm_model, and prompt_version.")
    for field in _EXTRACTOR_KEYS:
        _required_text(extractor[field], f"extractor.{field}", allow_blank=field == "llm_model")

    return copy.deepcopy(dict(result))


def _normalize(value: str) -> str:
    canonical = value.translate(str.maketrans("’‘‛`", "''''"))
    decomposed = unicodedata.normalize("NFKD", canonical.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w']+", " ", without_marks).split())


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize(left), _normalize(right)).ratio()


def identify_class(
    header: Mapping[str, Any], candidates: Sequence[ClassCandidate]
) -> ClassIdentification:
    """Score only visible class candidates; IDs remain backend-owned."""
    level = str(header.get("level", ""))
    semester = header.get("semester")
    academic_year = str(header.get("academic_year", ""))
    if isinstance(semester, bool) or not isinstance(semester, int):
        return ClassIdentification("INCONNU", None, None, "INVALID_HEADER")

    ranked: list[tuple[ClassCandidate, float]] = []
    inactive_match = False
    contradiction = False
    for candidate in candidates:
        if candidate.level != level or semester not in candidate.semester_numbers:
            class_raw = str(header.get("class_name_raw", ""))
            if (
                class_raw.strip()
                and max(
                    (_similarity(class_raw, name) for name in (candidate.name, *candidate.aliases)),
                    default=0.0,
                )
                >= 0.70
            ):
                contradiction = True
            continue
        if _LEVEL_FOR_SEMESTER.get(semester) != candidate.level:
            contradiction = True
            continue
        if candidate.academic_year != academic_year:
            continue
        if not candidate.active:
            inactive_match = True
            continue

        class_raw = str(header.get("class_name_raw", ""))
        faculty_raw = str(header.get("faculty_code_raw", ""))
        institution_raw = str(header.get("institution_raw", ""))
        known_fields = sum(
            bool(value.strip()) for value in (class_raw, faculty_raw, institution_raw)
        )
        if not known_fields:
            continue
        name_score = (
            max(
                (_similarity(class_raw, name) for name in (candidate.name, *candidate.aliases)),
                default=0.0,
            )
            if class_raw.strip()
            else 0.0
        )
        faculty_score = (
            max(
                (
                    1.0 if _normalize(faculty_raw) == _normalize(value) else 0.0
                    for value in candidate.faculty_codes
                ),
                default=0.0,
            )
            if faculty_raw.strip()
            else 0.0
        )
        institution_score = (
            max(
                (_similarity(institution_raw, value) for value in candidate.institution_names),
                default=0.0,
            )
            if institution_raw.strip()
            else 0.0
        )
        score = 0.5 * name_score + 0.3 * faculty_score + 0.2 * institution_score
        ranked.append((candidate, round(score, 4)))

    ranked.sort(key=lambda item: (-item[1], str(item[0].id)))
    if not ranked:
        reason = (
            "CLASS_NOT_ACTIVE"
            if inactive_match
            else "CLASS_LEVEL_OR_SEMESTER_MISMATCH"
            if contradiction
            else "NO_CANDIDATE"
        )
        return ClassIdentification("INCONNU", None, None, reason)
    top_candidate, top_score = ranked[0]
    tied = len(ranked) > 1 and ranked[1][1] == top_score
    if top_score < 0.70:
        return ClassIdentification(
            "INCONNU",
            None,
            top_score,
            "NO_CANDIDATE",
            tuple((candidate.id, score) for candidate, score in ranked),
        )
    if top_score >= 0.95 and not tied:
        class_raw = str(header.get("class_name_raw", "")).strip()
        faculty_raw = str(header.get("faculty_code_raw", "")).strip()
        institution_raw = str(header.get("institution_raw", "")).strip()
        if class_raw and faculty_raw and institution_raw:
            return ClassIdentification("CERTAIN", top_candidate.id, top_score)
    return ClassIdentification(
        "AMBIGU",
        None if tied else top_candidate.id,
        top_score,
        "",
        tuple((candidate.id, score) for candidate, score in ranked),
    )


def match_module(raw_name: str, candidates: Sequence[ModuleCandidate]) -> ModuleMatch:
    """Match a source title to class/semester-filtered modules and aliases."""
    normalized_raw = _normalize(raw_name)
    if not normalized_raw:
        return ModuleMatch(MatchMethod.UNMATCHED, None, 0.0, 0.0)
    ranked: list[tuple[ModuleCandidate, float, MatchMethod]] = []
    for candidate in candidates:
        normalized_name = _normalize(candidate.name)
        normalized_aliases = {_normalize(alias) for alias in candidate.aliases}
        if normalized_raw == normalized_name:
            ranked.append((candidate, 1.0, MatchMethod.EXACT))
            continue
        if normalized_raw in normalized_aliases:
            ranked.append((candidate, 1.0, MatchMethod.ALIAS))
            continue
        score = _similarity(raw_name, candidate.name)
        if normalized_aliases:
            score = max(
                score,
                *(
                    SequenceMatcher(None, normalized_raw, alias).ratio()
                    for alias in normalized_aliases
                ),
            )
        ranked.append((candidate, round(score, 4), MatchMethod.FUZZY))
    ranked.sort(key=lambda item: (-item[1], str(item[0].id)))
    if not ranked:
        return ModuleMatch(MatchMethod.UNMATCHED, None, 0.0, 0.0)
    best, score, method = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = round(score - second_score, 4)
    candidate_scores = tuple((item.id, value) for item, value, _method in ranked)
    if score == 1.0 and (len(ranked) == 1 or second_score < 1.0):
        return ModuleMatch(method, best.id, score, margin, candidate_scores)
    if score >= 0.92 and margin >= 0.10:
        return ModuleMatch(MatchMethod.FUZZY, best.id, score, margin, candidate_scores)
    if score >= 0.70:
        return ModuleMatch(MatchMethod.HUMAN, None, score, margin, candidate_scores)
    return ModuleMatch(MatchMethod.UNMATCHED, None, score, margin, candidate_scores)


def reconcile_canonical_sources(
    text_result: Mapping[str, Any],
    structured_result: Mapping[str, Any],
    vision_result: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], tuple[ImportAnomaly, ...]]:
    """Reconcile independent extractions without silently overwriting evidence."""
    text_copy = copy.deepcopy(dict(text_result))
    structured_copy = copy.deepcopy(dict(structured_result))
    vision_copy = copy.deepcopy(dict(vision_result)) if vision_result is not None else None
    anomalies: list[ImportAnomaly] = []

    def compare(label: str, left: object, right: object, evidence: str = "") -> None:
        if left is None or right is None:
            return
        if _normalize(str(left)) != _normalize(str(right)):
            anomalies.append(
                ImportAnomaly(
                    "SOURCE_DISAGREEMENT",
                    AnomalySeverity.WARNING,
                    f"Les sources d’extraction divergent pour {label}.",
                    evidence=evidence,
                )
            )

    text_header = text_copy.get("header", {})
    model_header = structured_copy.get("header", {})
    visual_header = vision_copy.get("header", {}) if vision_copy is not None else {}
    for field in (
        "level",
        "semester",
        "class_name_raw",
        "academic_year",
        "week_number",
        "date_start",
        "date_end",
    ):
        compare(f"header.{field}", text_header.get(field), model_header.get(field))
        if vision_copy is not None:
            compare(f"header.{field}", text_header.get(field), visual_header.get(field))

    text_cells = {
        (str(cell.get("date")), str(cell.get("slot_id"))): cell
        for cell in text_copy.get("cells", [])
        if isinstance(cell, Mapping)
    }
    model_cells = {
        (str(cell.get("date")), str(cell.get("slot_id"))): cell
        for cell in structured_copy.get("cells", [])
        if isinstance(cell, Mapping)
    }
    visual_cells = {
        (str(cell.get("date")), str(cell.get("slot_id"))): cell
        for cell in (vision_copy or {}).get("cells", [])
        if isinstance(cell, Mapping)
    }
    for key in sorted(set(text_cells) | set(model_cells) | set(visual_cells)):
        left = text_cells.get(key, {})
        model = model_cells.get(key, {})
        vision = visual_cells.get(key, {})
        cell_id = f"{key[0]}:{key[1]}"
        for field in ("module_raw", "teacher_raw", "end_marker", "empty"):
            compare(f"cell.{field}", left.get(field), model.get(field), cell_id)
            if vision_copy is not None:
                compare(f"cell.{field}", left.get(field), vision.get(field), cell_id)

    # The exact text/position extraction is the conservative value source.
    # Structured/vision output may fill a missing field but cannot override it.
    result = text_copy
    result.setdefault("header", {})
    for field, value in model_header.items():
        if result["header"].get(field) in (None, ""):
            result["header"][field] = copy.deepcopy(value)
    model_by_key = model_cells
    visual_by_key = visual_cells
    reconciled_cells: list[dict[str, Any]] = []
    for raw_cell in result.get("cells", []):
        if not isinstance(raw_cell, Mapping):
            continue
        cell = copy.deepcopy(dict(raw_cell))
        key = (str(cell.get("date")), str(cell.get("slot_id")))
        sources = [model_by_key.get(key, {})]
        if vision_copy is not None:
            sources.append(visual_by_key.get(key, {}))
        for field in (
            "module_raw",
            "teacher_raw",
            "teacher_title",
            "teacher_name",
            "confidence",
            "evidence",
            "end_marker",
            "flags",
        ):
            if cell.get(field) in (None, "", [], False):
                for source in sources:
                    if source.get(field) not in (None, "", [], False):
                        cell[field] = copy.deepcopy(source[field])
                        break
        reconciled_cells.append(cell)
    result["cells"] = reconciled_cells
    return result, tuple(anomalies)


def validate_text_evidence(
    payload: Mapping[str, Any],
    text_by_page: Sequence[str],
) -> tuple[ImportAnomaly, ...]:
    """Flag extracted claims whose source words are absent from a searchable PDF."""
    if not text_by_page:
        return ()
    searchable_text = _normalize(" ".join(text_by_page))
    tokens = set(searchable_text.split())
    anomalies: list[ImportAnomaly] = []

    def anchored(value: object) -> bool:
        normalized = _normalize(str(value))
        if not normalized:
            return True
        return all(token in tokens for token in normalized.split())

    header = payload.get("header", {})
    for field in ("level_raw", "faculty_code_raw", "class_name_raw"):
        value = header.get(field)
        if value and not anchored(value):
            anomalies.append(
                ImportAnomaly(
                    "SOURCE_TEXT_MISMATCH",
                    AnomalySeverity.WARNING,
                    "Une valeur d’identification ne se retrouve pas dans le texte extrait du PDF.",
                    evidence=str(value),
                )
            )
    for cell in payload.get("cells", []):
        if not isinstance(cell, Mapping):
            continue
        key = f"{cell.get('date', '')}:{cell.get('slot_id', '')}"
        for field in ("module_raw", "teacher_raw"):
            value = cell.get(field)
            if value and not anchored(value):
                anomalies.append(
                    ImportAnomaly(
                        "SOURCE_TEXT_MISMATCH",
                        AnomalySeverity.WARNING,
                        "Une valeur de cellule ne se retrouve pas dans le texte extrait du PDF.",
                        evidence=str(value),
                        cell_id=key,
                    )
                )
    return tuple(anomalies)


def analyze_canonical_schedule(
    payload: Mapping[str, Any],
    *,
    class_level: str,
    active_academic_year: tuple[date, date | None],
    official_week_exists: bool,
    module_match_results: Mapping[str, bool],
    teacher_match_results: Mapping[str, bool],
    calendar_week_numbers: Sequence[int] | None,
    existing_week_numbers: Sequence[int] = (),
    public_holidays: Sequence[date] = (),
    calendar_date_range: tuple[date, date | None] | None = None,
    no_class_days: Sequence[date] = (),
) -> ScheduleAnalysis:
    """Apply V01–V11 as deterministic, auditable anomalies to a canonical result."""
    result = validate_canonical_result(payload)
    header = result["header"]
    anomalies: list[ImportAnomaly] = []

    def add(
        code: str, severity: AnomalySeverity, message: str, evidence: str = "", cell_id: str = ""
    ) -> None:
        anomalies.append(ImportAnomaly(code, severity, message, evidence, cell_id))

    week_start = _parse_iso_date(header["date_start"], "header.date_start")
    week_end = _parse_iso_date(header["date_end"], "header.date_end")
    semester = int(header["semester"])
    week_number = int(header["week_number"])
    holidays = set(public_holidays) | set(no_class_days)
    prior_days = tuple(
        date.fromordinal(week_start.toordinal() - offset)
        for offset in range(1, week_start.weekday() + 1)
    )
    valid_first_working_day = week_start not in holidays and all(
        day in holidays for day in prior_days
    )
    if week_end < week_start or (week_end - week_start).days > 6 or not valid_first_working_day:
        add(
            "V02_WEEK_RANGE",
            AnomalySeverity.BLOCKING,
            (
                "Les bornes doivent couvrir au plus sept jours et commencer un lundi ou le "
                "premier jour ouvré vérifiable."
            ),
            f"{week_start.isoformat()}..{week_end.isoformat()}",
        )

    expected_level = _LEVEL_FOR_SEMESTER.get(semester)
    if expected_level != class_level or header["level"] != class_level:
        add(
            "V07_LEVEL_SEMESTER",
            AnomalySeverity.BLOCKING,
            "Le niveau de la classe n’est pas compatible avec le semestre extrait.",
            f"{class_level}/S{semester}/{header['level']}",
        )

    year_start, year_end = active_academic_year
    if week_start < year_start or (year_end is not None and week_end > year_end):
        add(
            "V09_OUTSIDE_ACADEMIC_YEAR",
            AnomalySeverity.WARNING,
            "Les dates extraites sortent des bornes de l’année académique active.",
            f"{week_start.isoformat()}..{week_end.isoformat()}",
        )

    if calendar_week_numbers is None:
        if calendar_date_range is None:
            add(
                "V06_CALENDAR_UNAVAILABLE",
                AnomalySeverity.WARNING,
                (
                    "Le calendrier académique n’est pas configuré; la numérotation et les "
                    "jours fériés ne peuvent pas être vérifiés."
                ),
                str(week_number),
            )
        else:
            add(
                "V06_WEEK_NUMBER_UNVERIFIABLE",
                AnomalySeverity.WARNING,
                (
                    "Le calendrier fournit des bornes et jours fériés, mais aucune convention "
                    "de numérotation; le numéro extrait n’est pas déduit des dates."
                ),
                str(week_number),
            )
    else:
        configured_weeks = set(calendar_week_numbers)
        if configured_weeks and week_number not in configured_weeks:
            add(
                "V06_WEEK_OUTSIDE_CALENDAR",
                AnomalySeverity.WARNING,
                "Le numéro de semaine ne figure pas dans le calendrier configuré.",
                str(week_number),
            )
    prior_weeks = sorted(set(existing_week_numbers))
    if prior_weeks and week_number > prior_weeks[-1] + 1:
        add(
            "V06_UNEXPLAINED_WEEK_GAP",
            AnomalySeverity.WARNING,
            "Un numéro de semaine antérieur est absent des programmations déjà enregistrées.",
            f"{prior_weeks[-1]}->{week_number}",
        )
    if calendar_date_range is not None and (
        week_start < calendar_date_range[0]
        or (calendar_date_range[1] is not None and week_end > calendar_date_range[1])
    ):
        add(
            "V06_DATES_OUTSIDE_CALENDAR",
            AnomalySeverity.WARNING,
            "Les dates extraites sortent des bornes du calendrier de semestre configuré.",
            f"{week_start.isoformat()}..{week_end.isoformat()}",
        )

    slots = {slot["slot_id"]: slot for slot in result["slots"]}
    timed_slots: list[tuple[time, time, str, str]] = []
    for slot_id, slot in slots.items():
        start = _parse_time(slot.get("start"), f"slot.{slot_id}.start", nullable=True)
        end = _parse_time(slot.get("end"), f"slot.{slot_id}.end", nullable=True)
        if start is None or end is None:
            continue
        if end <= start:
            add(
                "V03_INVALID_SLOT",
                AnomalySeverity.BLOCKING,
                "L’heure de fin doit être postérieure à l’heure de début.",
                (
                    f"{slot_id} {start.isoformat(timespec='minutes')}.."
                    f"{end.isoformat(timespec='minutes')}"
                ),
            )
        timed_slots.append((start, end, slot_id, str(slot["kind"])))
    timed_slots.sort(key=lambda item: (item[0], item[1], item[2]))
    for previous, current in zip(timed_slots, timed_slots[1:], strict=False):
        if current[0] < previous[1]:
            add(
                "V03_OVERLAPPING_SLOTS",
                AnomalySeverity.BLOCKING,
                "Deux créneaux se chevauchent ou ne sont pas ordonnés.",
                f"{previous[2]}/{current[2]}",
            )

    actual_cells: set[tuple[str, str]] = set()
    for cell in result["cells"]:
        cell_date = _parse_iso_date(cell["date"], "cell.date")
        cell_id = f"{cell_date.isoformat()}:{cell['slot_id']}"
        slot = slots[cell["slot_id"]]
        actual_cells.add((cell_date.isoformat(), str(cell["slot_id"])))
        if cell.get("empty"):
            continue
        if cell_date in no_class_days:
            add(
                "V12_SESSION_ON_NO_CLASS_DAY",
                AnomalySeverity.WARNING,
                "Une séance apparaît un jour déclaré sans cours pour cette classe.",
                cell_date.isoformat(),
                cell_id,
            )
        if _WEEKDAYS[cell["weekday"]] != cell_date.weekday():
            add(
                "V01_WEEKDAY_MISMATCH",
                AnomalySeverity.BLOCKING,
                "Le jour indiqué ne correspond pas à la date reconstituée.",
                cell["weekday"],
                cell_id,
            )
        if slot["kind"] == "BREAK":
            add(
                "V04_BREAK_HAS_COURSE",
                AnomalySeverity.WARNING,
                "Une matière a été détectée dans un créneau de pause.",
                str(cell.get("module_raw", "")),
                cell_id,
            )
        module_raw = str(cell.get("module_raw", "")).strip()
        if not module_raw:
            add(
                "V05_MISSING_MODULE",
                AnomalySeverity.WARNING,
                "La cellule de cours n’a pas d’intitulé de module exploitable.",
                str(cell.get("evidence", "")),
                cell_id,
            )
        elif not module_match_results.get(module_raw, False):
            add(
                "V05_UNMATCHED_MODULE",
                AnomalySeverity.WARNING,
                "Le module extrait nécessite un rapprochement humain.",
                module_raw,
                cell_id,
            )
        teacher_raw = str(cell.get("teacher_raw", "")).strip()
        if not teacher_raw:
            teacher_raw = " ".join(
                part
                for part in (
                    str(cell.get("teacher_title", "")).strip(),
                    str(cell.get("teacher_name", "")).strip(),
                )
                if part
            )
        if not teacher_raw or not teacher_match_results.get(teacher_raw, False):
            add(
                "V05_MISSING_OR_UNKNOWN_TEACHER",
                AnomalySeverity.WARNING,
                "L’enseignant est absent ou non rapproché; la publication reste possible.",
                teacher_raw or str(cell.get("evidence", "")),
                cell_id,
            )
        if cell.get("end_marker"):
            add(
                "V11_END_MODULE_MARKER",
                AnomalySeverity.WARNING,
                "La mention de fin signale une alerte; elle ne clôture pas le module.",
                str(cell.get("evidence", "")),
                cell_id,
            )
            if not module_raw or not module_match_results.get(module_raw, False):
                add(
                    "V11_UNKNOWN_MODULE_FOR_END_MARKER",
                    AnomalySeverity.WARNING,
                    "La mention de fin ne peut pas être reliée à un module officiel.",
                    module_raw or str(cell.get("evidence", "")),
                    cell_id,
                )

    for slot_id, slot in slots.items():
        if slot["kind"] != "COURSE":
            continue
        day = week_start
        while day <= week_end:
            key = (day.isoformat(), slot_id)
            if key not in actual_cells and day.weekday() < 5:
                add(
                    "V04_EMPTY_COURSE_CELL",
                    AnomalySeverity.WARNING,
                    "Une cellule de cours est vide sans jour libre déclaré.",
                    f"{day.isoformat()}:{slot_id}",
                    f"{day.isoformat()}:{slot_id}",
                )
            day = date.fromordinal(day.toordinal() + 1)

    revision_required = official_week_exists
    if revision_required:
        add(
            "V08_REVISION_REQUIRED",
            AnomalySeverity.WARNING,
            "Une programmation officielle existe; l’import doit suivre le flux de révision EP-4.",
            f"S{week_number}",
        )
    return ScheduleAnalysis(tuple(anomalies), revision_required)
