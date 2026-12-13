"""Pure validation and normalization helpers for reference data."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from datetime import date


class ReferentielValidationError(ValueError):
    """A supplied reference value is invalid according to the domain rules."""


class ReferentielConflict(RuntimeError):
    """A requested reference write conflicts with an existing natural key."""


def normalize_text(value: str) -> str:
    """Normalize text for matching without losing word boundaries or apostrophes."""
    if not isinstance(value, str):
        raise ReferentielValidationError("A text value is required.")

    punctuation: dict[int, str] = {
        ord("’"): "'",
        ord("‘"): "'",
        ord("‛"): "'",
        ord("`"): "'",
        ord("´"): "'",
    }
    canonical = value.translate(punctuation)
    decomposed = unicodedata.normalize("NFKD", canonical.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.split())


def clean_text(value: str, *, field_name: str, max_length: int) -> str:
    """Trim display text and reject blank or overlong values."""
    if not isinstance(value, str):
        raise ReferentielValidationError(f"{field_name} must be text.")
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ReferentielValidationError(f"{field_name} must not be blank.")
    if len(cleaned) > max_length:
        raise ReferentielValidationError(f"{field_name} exceeds {max_length} characters.")
    return cleaned


def clean_optional_text(value: str | None, *, field_name: str, max_length: int) -> str:
    """Trim optional display text, mapping missing or whitespace-only values to empty."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ReferentielValidationError(f"{field_name} must be text.")
    cleaned = " ".join(value.split())
    if len(cleaned) > max_length:
        raise ReferentielValidationError(f"{field_name} exceeds {max_length} characters.")
    return cleaned


def clean_aliases(values: Iterable[str]) -> list[str]:
    """Trim aliases and deduplicate them by normalized text, preserving order."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        cleaned = clean_text(value, field_name="alias", max_length=255)
        normalized = normalize_text(cleaned)
        if normalized not in seen:
            result.append(cleaned)
            seen.add(normalized)
    return result


def validate_semester(value: int) -> int:
    """Return a valid semester number from 1 through 10."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
        raise ReferentielValidationError("Semester must be an integer between 1 and 10.")
    return value


def validate_level_semester(*, niveau: str, semestre: int) -> None:
    """Enforce the explicit timetable coherence rule for semesters five and six."""
    validate_semester(semestre)
    if semestre in {5, 6} and niveau != "L3":
        raise ReferentielValidationError("Semesters 5 and 6 are reserved for L3 classes.")


def validate_positive_minutes(value: int) -> int:
    """Require a positive, integral official module volume in minutes."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ReferentielValidationError(
            "The official volume must be a positive integer in minutes."
        )
    return value


def validate_date_range(*, date_debut: date, date_fin: date, label: str) -> None:
    """Require an inclusive date range with its end on or after its start."""
    if date_fin < date_debut:
        raise ReferentielValidationError(f"{label} end date cannot precede its start date.")


def validate_calendar_dates(
    *,
    academic_start: date,
    academic_end: date | None,
    date_debut: date,
    date_fin: date | None,
    jours_feries: Iterable[date],
    jours_sans_cours: Iterable[date] = (),
) -> list[date]:
    """Validate known dates without inventing an end for an open year or semester."""
    if date_fin is not None:
        validate_date_range(date_debut=date_debut, date_fin=date_fin, label="Semester")
    if date_debut < academic_start or (
        academic_end is not None
        and (date_debut > academic_end or (date_fin is not None and date_fin > academic_end))
    ):
        raise ReferentielValidationError("Semester dates must fall within the academic year.")

    holidays = list(jours_feries)
    if len(holidays) != len(set(holidays)):
        raise ReferentielValidationError("Holiday dates must be unique.")
    no_class_days = list(jours_sans_cours)
    if len(no_class_days) != len(set(no_class_days)):
        raise ReferentielValidationError("No-class dates must be unique.")
    if set(holidays) & set(no_class_days):
        raise ReferentielValidationError(
            "A date cannot be both a public holiday and a no-class day."
        )
    configured_days = (*holidays, *no_class_days)
    if any(
        day < date_debut
        or (date_fin is not None and day > date_fin)
        or (academic_end is not None and day > academic_end)
        for day in configured_days
    ):
        raise ReferentielValidationError(
            "Configured dates must fall within the semester calendar and academic year."
        )
    return sorted(holidays)


def validate_module_dates(*, date_debut: date | None, date_cloture: date | None) -> None:
    """Require a module's optional closure date to follow its optional start date."""
    if date_debut is not None and date_cloture is not None and date_cloture < date_debut:
        raise ReferentielValidationError("Module closure date cannot precede its start date.")
