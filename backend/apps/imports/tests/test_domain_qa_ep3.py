from __future__ import annotations

from datetime import date

import pytest

from apps.imports.domain import analyze_canonical_schedule
from apps.imports.tests.test_domain import canonical_result


@pytest.mark.rule("RG-15")
def test_v09_warns_when_week_dates_are_outside_the_active_academic_year() -> None:
    payload = canonical_result()
    payload["header"]["date_start"] = "2027-08-30"
    payload["header"]["date_end"] = "2027-09-04"
    payload["cells"][0]["date"] = "2027-08-30"

    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={},
        teacher_match_results={},
        calendar_week_numbers=None,
    )

    anomaly = next(item for item in result.anomalies if item.code == "V09_OUTSIDE_ACADEMIC_YEAR")
    assert anomaly.severity.value == "ALERTE"


@pytest.mark.rule("RG-11")
def test_v04_warns_when_a_course_cell_is_in_a_break_slot() -> None:
    payload = canonical_result()
    payload["cells"][0]["slot_id"] = "P1"

    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={"Gestion de projet en marketing": True},
        teacher_match_results={"Dr N'DRI": True},
        calendar_week_numbers=None,
    )

    assert "V04_BREAK_HAS_COURSE" in {item.code for item in result.anomalies}


@pytest.mark.rule("RG-46")
def test_v11_end_marker_only_warns_and_never_closes_a_module() -> None:
    payload = canonical_result()
    payload["cells"][0]["end_marker"] = True

    result = analyze_canonical_schedule(
        payload,
        class_level="L3",
        active_academic_year=(date(2026, 9, 1), date(2027, 8, 31)),
        official_week_exists=False,
        module_match_results={"Gestion de projet en marketing": True},
        teacher_match_results={"Dr N'DRI": True},
        calendar_week_numbers=None,
    )

    assert "V11_END_MODULE_MARKER" in {item.code for item in result.anomalies}
    assert not result.has_blocking_anomalies
