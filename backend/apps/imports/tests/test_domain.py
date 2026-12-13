from __future__ import annotations

from dataclasses import replace
from datetime import date
from uuid import UUID

import pytest

from apps.imports.domain import (
    ClassCandidate,
    ImportValidationError,
    MatchMethod,
    ModuleCandidate,
    analyze_canonical_schedule,
    identify_class,
    match_module,
    reconcile_canonical_sources,
    validate_canonical_result,
)

PDF_SHA256 = "a" * 64


def canonical_result() -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "document": {"pages": 1, "text_layer": True, "source_sha256": PDF_SHA256},
        "header": {
            "institution_raw": "Ecole des Postes",
            "direction_raw": "Direction des études",
            "faculty_code_raw": "FS MENUM",
            "level_raw": "LICENCE 3",
            "level": "L3",
            "semester": 5,
            "class_name_raw": "Digitalisation des services 3",
            "academic_year": "2026-2027",
            "week_number": 1,
            "date_start": "2026-11-16",
            "date_end": "2026-11-21",
            "signatory_raw": "Responsable de formation",
            "signatory_role_raw": "Responsable de la formation",
            "confidence": {
                "level": 0.99,
                "semester": 0.99,
                "class_name": 0.98,
                "week": 0.99,
                "dates": 0.99,
            },
            "evidence": {
                "level": "LICENCE 3",
                "semester": "SEMESTRE 5",
                "class_name": "DIGITALISATION DES SERVICES 3",
                "week": "SEMAINE N° 01",
                "dates": "Du lundi 16/11/26 au samedi 21/11/26",
            },
        },
        "slots": [
            {"slot_id": "S1", "start": "08:00", "end": "10:00", "kind": "COURSE"},
            {"slot_id": "P1", "start": "10:00", "end": "10:15", "kind": "BREAK"},
            {"slot_id": "S2", "start": "10:15", "end": "12:15", "kind": "COURSE"},
        ],
        "cells": [
            {
                "date": "2026-11-16",
                "weekday": "MONDAY",
                "slot_id": "S1",
                "module_raw": "Gestion de projet en marketing",
                "teacher_raw": "Dr N'DRI",
                "teacher_title": "Dr",
                "teacher_name": "N'DRI",
                "confidence": 0.99,
                "evidence": "page1 row2 column1",
                "end_marker": False,
                "flags": [],
            }
        ],
        "anomalies": [],
        "extractor": {
            "method": "pdf_text+table+llm",
            "llm_model": "stub",
            "prompt_version": "ex-1.0",
        },
    }


def test_canonical_result_validates_and_rejects_database_ids() -> None:
    payload = canonical_result()
    validated = validate_canonical_result(payload, expected_sha256=PDF_SHA256)
    assert validated == payload

    payload["module_id"] = str(UUID(int=1))
    with pytest.raises(ImportValidationError, match="unsupported field"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value.update(schema_version="2.0"), "schema_version"),
        (lambda value: value["document"].update(pages=4), "pages"),
        (lambda value: value["document"].update(source_sha256="b" * 64), "source_sha256"),
        (lambda value: value["header"].update(semester=True), "semester"),
        (lambda value: value["header"].update(week_number=54), "week_number"),
        (lambda value: value["header"]["confidence"].update(level=1.01), "confidence"),
        (lambda value: value["cells"][0].update(confidence=-0.1), "confidence"),
        (lambda value: value["cells"][0].update(evidence=" "), "evidence"),
        (lambda value: value["cells"][0].update(slot_id="NOT_FOUND"), "slot_id"),
        (lambda value: value["cells"][0].update(date="not-a-date"), "date"),
    ],
)
def test_canonical_result_rejects_invalid_schema_values(mutate, message: str) -> None:
    payload = canonical_result()
    mutate(payload)
    with pytest.raises(ImportValidationError, match=message):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


@pytest.mark.parametrize(
    ("field", "maximum"),
    [("slots", 128), ("cells", 1000), ("anomalies", 100)],
)
def test_canonical_result_rejects_oversized_collections(field: str, maximum: int) -> None:
    payload = canonical_result()
    source = payload[field]
    assert isinstance(source, list)
    payload[field] = (source or [{"test": "item"}]) * (maximum + 1)

    with pytest.raises(ImportValidationError, match="at most"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_canonical_result_bounds_flags_per_cell() -> None:
    payload = canonical_result()
    payload["cells"][0]["flags"] = ["flag"] * 21

    with pytest.raises(ImportValidationError, match="flags must contain at most"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_cell_with_missing_module_is_allowed_for_v05_alert() -> None:
    payload = canonical_result()
    del payload["cells"][0]["module_raw"]
    validate_canonical_result(payload, expected_sha256=PDF_SHA256)
    analysis = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=tuple(range(1, 54)),
    )
    assert "V05_MISSING_MODULE" in {item.code for item in analysis.anomalies}

    payload = canonical_result()
    payload["cells"][0]["empty"] = True
    with pytest.raises(ImportValidationError, match="empty cell"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_identification_uses_weighted_visible_candidates_and_requires_unique_confidence() -> None:
    candidates = [
        ClassCandidate(
            id=UUID(int=1),
            name="Digitalisation des services 3",
            aliases=("DSER 3",),
            level="L3",
            semester_numbers=(5, 6),
            academic_year="2026-2027",
            faculty_codes=("FS MENUM",),
            institution_names=("Ecole des Postes",),
            active=True,
        )
    ]
    decision = identify_class(canonical_result()["header"], candidates)
    assert decision.state == "CERTAIN"
    assert decision.candidate_id == UUID(int=1)
    assert decision.score == 1.0

    partial_header = dict(canonical_result()["header"])
    partial_header["institution_raw"] = ""
    partial = identify_class(partial_header, candidates)
    assert partial.state == "AMBIGU"
    assert partial.candidate_id == UUID(int=1)

    duplicate = identify_class(canonical_result()["header"], [*candidates, *candidates])
    assert duplicate.state == "AMBIGU"
    assert duplicate.candidate_id is None


def test_identification_blocks_inactive_mismatched_or_unknown_class() -> None:
    base = ClassCandidate(
        id=UUID(int=2),
        name="Digitalisation des services 3",
        aliases=(),
        level="L3",
        semester_numbers=(5,),
        academic_year="2026-2027",
        faculty_codes=("FS MENUM",),
        institution_names=("Ecole des Postes",),
        active=False,
    )
    result = identify_class(canonical_result()["header"], [base])
    assert result.state == "INCONNU"
    assert result.candidate_id is None
    assert result.blocked_reason == "CLASS_NOT_ACTIVE"

    wrong_level = replace(base, active=True, level="L2", semester_numbers=(3, 4))
    result = identify_class(canonical_result()["header"], [wrong_level])
    assert result.state == "INCONNU"
    assert result.blocked_reason == "CLASS_LEVEL_OR_SEMESTER_MISMATCH"

    result = identify_class(canonical_result()["header"], [])
    assert result.state == "INCONNU"
    assert result.blocked_reason == "NO_CANDIDATE"


def test_module_matching_obeys_exact_alias_fuzzy_threshold_and_margin() -> None:
    candidates = [
        ModuleCandidate(UUID(int=3), "Droit du numérique", ("Droit numerique",)),
        ModuleCandidate(UUID(int=4), "Gestion de projet en marketing", ()),
    ]
    exact = match_module("Droit numerique", candidates)
    assert exact.method == MatchMethod.ALIAS
    assert exact.candidate_id == UUID(int=3)
    assert exact.score == 1.0

    fuzzy = match_module("Gestion de projet marketing", candidates)
    assert fuzzy.method in {MatchMethod.FUZZY, MatchMethod.HUMAN}
    if fuzzy.method == MatchMethod.FUZZY:
        assert fuzzy.score >= 0.92
        assert fuzzy.margin >= 0.10

    unknown = match_module("Statistiques avancées", candidates)
    assert unknown.method == MatchMethod.UNMATCHED
    assert unknown.candidate_id is None


def test_unique_high_confidence_fuzzy_module_is_automatic() -> None:
    candidate = ModuleCandidate(UUID(int=50), "Fuzzy Module", ())
    result = match_module("Fuzzy Modul", [candidate])

    assert result.method == MatchMethod.FUZZY
    assert result.candidate_id == candidate.id
    assert result.score >= 0.92
    assert result.margin >= 0.10


def test_reconciliation_flags_a_disagreement_without_overwriting_sources() -> None:
    text_result = canonical_result()
    model_result = canonical_result()
    model_result["cells"][0]["module_raw"] = "Droit du numérique"
    merged, anomalies = reconcile_canonical_sources(text_result, model_result)
    assert merged["cells"][0]["module_raw"] == "Gestion de projet en marketing"
    assert anomalies[0].code == "SOURCE_DISAGREEMENT"
    assert anomalies[0].blocking is False


def test_checks_cover_schedule_controls_and_revision_route() -> None:
    payload = canonical_result()
    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=True,
        module_match_results={"Gestion de projet en marketing": True},
        teacher_match_results={"Dr N'DRI": True},
        calendar_week_numbers=None,
    )
    codes = {anomaly.code for anomaly in result.anomalies}
    assert result.revision_required is True
    assert "V06_CALENDAR_UNAVAILABLE" in codes
    assert "V08_REVISION_REQUIRED" in codes

    invalid = canonical_result()
    invalid["cells"][0]["weekday"] = "TUESDAY"
    invalid["header"]["date_end"] = "2026-11-24"
    invalid["slots"][0]["end"] = "07:59"
    invalid_result = analyze_canonical_schedule(
        invalid,
        class_level="L2",
        active_academic_year=(date(2027, 1, 1), date(2027, 12, 31)),
        official_week_exists=False,
        module_match_results={"Gestion de projet en marketing": False},
        teacher_match_results={"Dr N'DRI": False},
        calendar_week_numbers=(1, 2, 3),
    )
    invalid_codes = {anomaly.code for anomaly in invalid_result.anomalies}
    assert {"V01_WEEKDAY_MISMATCH", "V02_WEEK_RANGE", "V03_INVALID_SLOT", "V07_LEVEL_SEMESTER"} <= (
        invalid_codes
    )
    assert invalid_result.has_blocking_anomalies


def test_non_monday_week_start_requires_prior_days_to_be_holidays() -> None:
    payload = canonical_result()
    payload["header"]["date_start"] = "2026-11-17"
    payload["cells"][0]["date"] = "2026-11-17"
    payload["cells"][0]["weekday"] = "TUESDAY"

    without_calendar = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
    )
    assert "V02_WEEK_RANGE" in {item.code for item in without_calendar.anomalies}

    monday_holiday = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
        public_holidays=(date(2026, 11, 16),),
    )
    assert "V02_WEEK_RANGE" not in {item.code for item in monday_holiday.anomalies}

    start_is_holiday = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
        public_holidays=(date(2026, 11, 16), date(2026, 11, 17)),
    )
    assert "V02_WEEK_RANGE" in {item.code for item in start_is_holiday.anomalies}


def test_explicitly_empty_cells_count_as_declared_free_cells() -> None:
    payload = canonical_result()
    payload["cells"][0] = {
        "date": "2026-11-16",
        "weekday": "MONDAY",
        "slot_id": "S1",
        "empty": True,
        "evidence": "page1: case vide",
    }
    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=tuple(range(1, 54)),
    )

    assert not any(
        item.code == "V04_EMPTY_COURSE_CELL" and item.cell_id == "2026-11-16:S1"
        for item in result.anomalies
    )


def test_configured_semester_calendar_checks_dates_without_iso_inference() -> None:
    result = analyze_canonical_schedule(
        canonical_result(),
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
        calendar_date_range=(date(2026, 11, 17), date(2027, 1, 31)),
    )

    codes = {item.code for item in result.anomalies}
    assert "V06_DATES_OUTSIDE_CALENDAR" in codes
    assert "V06_CALENDAR_UNAVAILABLE" not in codes
    assert "V06_WEEK_NUMBER_UNVERIFIABLE" in codes


def test_planned_session_on_a_class_no_course_day_is_flagged_for_review() -> None:
    result = analyze_canonical_schedule(
        canonical_result(),
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=tuple(range(1, 54)),
        no_class_days=(date(2026, 11, 16),),
    )

    anomaly = next(item for item in result.anomalies if item.code == "V12_SESSION_ON_NO_CLASS_DAY")
    assert anomaly.severity.value == "ALERTE"
    assert anomaly.evidence == "2026-11-16"


def test_v06_checks_registered_week_gaps_without_inventing_calendar_numbering() -> None:
    payload = canonical_result()
    payload["header"]["week_number"] = 5
    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
        existing_week_numbers=(1, 2, 3),
    )

    codes = {item.code for item in result.anomalies}
    assert "V06_CALENDAR_UNAVAILABLE" in codes
    assert "V06_UNEXPLAINED_WEEK_GAP" in codes
