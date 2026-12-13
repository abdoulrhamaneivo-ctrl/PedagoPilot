from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest

from apps.imports.domain import ImportValidationError, validate_canonical_result
from apps.imports.tests.test_domain import PDF_SHA256, canonical_result


def _set(path: tuple[str | int, ...], value: object) -> Callable[[dict[str, Any]], None]:
    def mutate(payload: dict[str, Any]) -> None:
        target: Any = payload
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return mutate


def _delete(path: tuple[str | int, ...]) -> Callable[[dict[str, Any]], None]:
    def mutate(payload: dict[str, Any]) -> None:
        target: Any = payload
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return mutate


def _append_cell(payload: dict[str, Any], cell: dict[str, Any]) -> None:
    payload["cells"].append(cell)


def _remove_break_times(payload: dict[str, Any]) -> None:
    payload["slots"][1]["start"] = None
    payload["slots"][1]["end"] = None


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_set(("schema_version",), "2.0"), "schema_version"),
        (_set(("document", "pages"), True), "pages"),
        (_set(("document", "text_layer"), "yes"), "text_layer"),
        (_set(("document", "source_sha256"), "xyz"), "source_sha256"),
        (_delete(("document", "pages")), "document must contain"),
        (_set(("header", "level"), "PHD"), "header.level"),
        (_set(("header", "semester"), True), "semester"),
        (_set(("header", "semester"), 11), "semester"),
        (_set(("header", "week_number"), 54), "week_number"),
        (_set(("header", "academic_year"), "2026/2027"), "academic_year"),
        (_set(("header", "date_start"), "2026-11-16T00:00:00"), "date_start"),
        (_set(("header", "confidence", "level"), False), "confidence"),
        (_set(("header", "confidence", "dates"), 1.1), "confidence"),
        (_delete(("header", "evidence", "week")), "header.evidence"),
        (_set(("slots",), []), "non-empty array"),
        (
            _set(
                ("slots",),
                [
                    {"slot_id": f"S{i}", "start": "08:00", "end": "09:00", "kind": "COURSE"}
                    for i in range(129)
                ],
            ),
            "at most 128",
        ),
        (_delete(("slots",)), "result must contain"),
        (_set(("slots", 0, "kind"), "LECTURE"), "kind must be"),
        (_set(("slots", 0, "start"), None), "course slots require"),
        (_set(("slots", 0, "end"), "08:00:30"), "whole minutes"),
        (_remove_break_times, "inferred break"),
        (_set(("slots", 1, "inferred"), " "), "must not be blank"),
        (_set(("slots", 0, "confidence"), 2), "confidence"),
        (_set(("cells",), "not-an-array"), "cells must be an array"),
        (
            _set(("cells",), [{"date": "2026-11-16", "weekday": "MONDAY", "slot_id": "S1"}] * 1001),
            "at most 1000",
        ),
        (_set(("cells", 0, "weekday"), "FUNDAY"), "weekday enum"),
        (_set(("cells", 0, "slot_id"), "S999"), "unknown slot_id"),
        (_set(("cells", 0, "empty"), "yes"), "empty must be a boolean"),
        (_set(("cells", 0, "end_marker"), "yes"), "end_marker must be a boolean"),
        (_set(("cells", 0, "flags"), ["flag"] * 21), "at most 20"),
        (_set(("cells", 0, "flags"), [1]), "at most 20 text items"),
        (_delete(("cells", 0, "evidence")), "requires confidence and evidence"),
        (_set(("anomalies",), "not-an-array"), "anomalies must be an array"),
        (
            _set(("anomalies",), [{"code": "x", "severity": "ALERTE", "description": "x"}] * 101),
            "at most 100",
        ),
        (
            _set(("anomalies",), [{"code": "x", "severity": "UNKNOWN", "description": "x"}]),
            "severity is invalid",
        ),
        (_set(("extractor", "prompt_version"), " "), "must not be blank"),
    ],
)
def test_canonical_schema_rejects_each_malformed_component(
    mutate: Callable[[dict[str, Any]], None],
    message: str,
) -> None:
    payload: dict[str, Any] = deepcopy(canonical_result())
    mutate(payload)

    with pytest.raises(ImportValidationError, match=message):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_canonical_schema_rejects_invalid_top_level_and_non_text_keys() -> None:
    with pytest.raises(ImportValidationError, match="must be an object"):
        validate_canonical_result([], expected_sha256=PDF_SHA256)

    payload: Any = canonical_result()
    payload["unexpected"] = "database-id-like-value"
    with pytest.raises(ImportValidationError, match="unsupported field"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)

    payload = canonical_result()
    payload["header"][1] = "not a text key"
    with pytest.raises(ImportValidationError, match="text keys"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_canonical_schema_rejects_duplicate_cells_and_malformed_anomalies() -> None:
    payload: Any = canonical_result()
    _append_cell(payload, deepcopy(payload["cells"][0]))
    with pytest.raises(ImportValidationError, match="duplicate a date"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)

    payload = canonical_result()
    payload["anomalies"] = [{"code": "X", "severity": "ALERTE"}]
    with pytest.raises(ImportValidationError, match="missing required fields"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)


def test_canonical_schema_rejects_bad_utf8_hash_and_conflicting_empty_cell() -> None:
    payload: Any = canonical_result()
    payload["document"]["source_sha256"] = "a" * 64
    with pytest.raises(ImportValidationError, match="does not match"):
        validate_canonical_result(payload, expected_sha256="b" * 64)

    payload = canonical_result()
    payload["cells"][0] = {
        "date": "2026-11-16",
        "weekday": "MONDAY",
        "slot_id": "S1",
        "empty": True,
        "module_raw": "Should not be present",
    }
    with pytest.raises(ImportValidationError, match="empty cell"):
        validate_canonical_result(payload, expected_sha256=PDF_SHA256)
