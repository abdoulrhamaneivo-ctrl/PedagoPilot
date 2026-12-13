from __future__ import annotations

import math
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

import pytest

from apps.suivi.domain import (
    DeclarationInput,
    DeclarationValidationError,
    canonical_json,
    declaration_content_hash,
    declaration_signature_hash,
    effective_minutes,
    normalize_declaration,
    normalize_declarations,
    session_has_started,
    session_is_late,
)

SESSION_ID = UUID("00000000-0000-4000-8000-000000000101")
SESSION_ID_2 = UUID("00000000-0000-4000-8000-000000000102")
SESSION_DAY = date(2026, 11, 25)


def declaration_row(**overrides: object) -> dict[str, object]:
    return {
        "seance_id": SESSION_ID,
        "statut": "EFFECTUE",
        "observation": "",
        "date_report": None,
        "heure_debut_report": None,
        "heure_fin_report": None,
        **overrides,
    }


@pytest.mark.rule("RG-25")
@pytest.mark.parametrize(
    "status",
    ["EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL"],
)
def test_normalization_accepts_supported_statuses_with_required_observations(status: str) -> None:
    observation = "Motif de la situation" if status in {"ANNULE", "REPORTE", "PARTIEL"} else ""

    result = normalize_declaration(declaration_row(statut=status, observation=observation))

    assert result.statut == status
    assert result.observation == observation


@pytest.mark.rule("RG-25")
@pytest.mark.parametrize("status", ["ANNULE", "REPORTE", "PARTIEL"])
@pytest.mark.parametrize("observation", ["", "   "])
def test_statuses_requiring_a_motif_reject_blank_observations(
    status: str,
    observation: str,
) -> None:
    with pytest.raises(DeclarationValidationError, match="observation"):
        normalize_declaration(declaration_row(statut=status, observation=observation))


@pytest.mark.rule("RG-25")
def test_observation_is_trimmed_and_supported_status_is_required() -> None:
    result = normalize_declaration(
        declaration_row(statut="PARTIEL", observation="  Cours interrompu  ")
    )

    assert result.observation == "Cours interrompu"
    with pytest.raises(DeclarationValidationError, match="statut"):
        normalize_declaration(declaration_row(statut="INCONNU"))
    with pytest.raises(DeclarationValidationError, match="1000"):
        normalize_declaration(declaration_row(statut="PARTIEL", observation="x" * 1001))


@pytest.mark.rule("RG-27")
def test_report_requires_an_effective_date_and_complete_local_time_slot() -> None:
    reported = normalize_declaration(
        declaration_row(
            statut="REPORTE",
            observation="Salle indisponible",
            date_report=date(2026, 11, 27),
            heure_debut_report=time(9, 30),
            heure_fin_report=time(10, 30),
        )
    )
    pending = normalize_declaration(declaration_row(statut="REPORTE", observation="À reprogrammer"))

    assert reported.date_report == date(2026, 11, 27)
    assert pending.date_report is None
    with pytest.raises(DeclarationValidationError, match="report"):
        normalize_declaration(
            declaration_row(
                statut="REPORTE",
                observation="Salle indisponible",
                date_report=date(2026, 11, 27),
            )
        )
    with pytest.raises(DeclarationValidationError, match="report"):
        normalize_declaration(
            declaration_row(
                statut="REPORTE",
                observation="Salle indisponible",
                heure_debut_report=time(9, 30),
                heure_fin_report=time(10, 30),
            )
        )
    with pytest.raises(DeclarationValidationError, match="report"):
        normalize_declaration(
            declaration_row(
                statut="REPORTE",
                observation="Salle indisponible",
                date_report=date(2026, 11, 27),
                heure_debut_report=time(10, 30),
                heure_fin_report=time(9, 30),
            )
        )


@pytest.mark.rule("RG-27")
def test_non_report_status_cannot_carry_report_fields() -> None:
    with pytest.raises(DeclarationValidationError, match="report"):
        normalize_declaration(
            declaration_row(
                statut="EFFECTUE",
                date_report=date(2026, 11, 27),
                heure_debut_report=time(9, 30),
                heure_fin_report=time(10, 30),
            )
        )


@pytest.mark.rule("RG-23")
def test_session_becomes_declarable_at_local_start_in_abidjan() -> None:
    before_start = datetime(2026, 11, 25, 8, 59, tzinfo=UTC)
    at_start = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)

    assert session_has_started(SESSION_DAY, time(9, 0), now=before_start) is False
    assert session_has_started(SESSION_DAY, time(9, 0), now=at_start) is True


@pytest.mark.rule("RG-23")
def test_session_start_rejects_naive_instants_and_timezone_aware_local_times() -> None:
    with pytest.raises(DeclarationValidationError, match="aware"):
        session_has_started(SESSION_DAY, time(9, 0), now=datetime(2026, 11, 25, 9, 0))
    with pytest.raises(DeclarationValidationError, match="local"):
        session_has_started(SESSION_DAY, time(9, 0, tzinfo=UTC), now=datetime.now(UTC))


@pytest.mark.rule("RG-23")
def test_late_declaration_is_allowed_but_marked_only_after_the_configured_threshold() -> None:
    session_end = time(10, 0)
    exact_deadline = datetime(2026, 11, 26, 10, 0, tzinfo=UTC)

    assert session_is_late(SESSION_DAY, session_end, signed_at=exact_deadline) is False
    assert (
        session_is_late(
            SESSION_DAY,
            session_end,
            signed_at=exact_deadline + timedelta(seconds=1),
        )
        is True
    )
    assert (
        session_is_late(
            SESSION_DAY,
            session_end,
            signed_at=exact_deadline,
            threshold_hours=12,
        )
        is True
    )


@pytest.mark.rule("RG-24")
def test_batch_normalization_sorts_by_stable_session_identity_and_rejects_duplicates() -> None:
    rows = [
        declaration_row(seance_id=SESSION_ID_2),
        declaration_row(seance_id=SESSION_ID),
    ]

    result = normalize_declarations(rows)

    assert [item.seance_id for item in result] == [SESSION_ID, SESSION_ID_2]
    with pytest.raises(DeclarationValidationError, match="duplicate"):
        normalize_declarations([rows[0], rows[0]])
    with pytest.raises(DeclarationValidationError, match="at least one"):
        normalize_declarations([])


@pytest.mark.rule("RG-30")
def test_signature_serialization_and_digest_are_canonical_sha256() -> None:
    first_payload = {"classe_id": "L2", "status": "EFFECTUE", "version": 1}
    reordered_payload = {"version": 1, "status": "EFFECTUE", "classe_id": "L2"}

    assert canonical_json(first_payload) == canonical_json(reordered_payload)
    assert declaration_content_hash(first_payload) == declaration_content_hash(reordered_payload)
    assert declaration_signature_hash(first_payload, secret="test-only-secret") == (
        declaration_signature_hash(reordered_payload, secret="test-only-secret")
    )
    assert declaration_signature_hash(
        first_payload,
        secret="test-only-secret",
    ) != declaration_signature_hash(first_payload, secret="different-secret")


@pytest.mark.rule("RG-30")
def test_signature_payload_has_versioned_algorithm_and_rejects_non_json_values() -> None:
    digest = declaration_signature_hash({"status": "EFFECTUE"}, secret="test-only-secret")

    assert len(digest) == 64
    assert digest == digest.lower()
    with pytest.raises(DeclarationValidationError, match="JSON"):
        canonical_json({"not_serializable": object()})


def test_normalize_declaration_rejects_bad_session_ids_and_non_object_inputs() -> None:
    with pytest.raises(DeclarationValidationError, match="seance_id"):
        normalize_declaration(declaration_row(seance_id="not-a-uuid"))
    with pytest.raises(DeclarationValidationError, match="object"):
        normalize_declaration(["not", "a", "mapping"])


@pytest.mark.rule("RG-25")
@pytest.mark.rule("RG-26")
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("EFFECTUE", 90),
        ("PARTIEL", 0),
        ("NON_EFFECTUE", 0),
        ("ANNULE", 0),
        ("REPORTE", 0),
    ],
)
def test_effective_minutes_follows_the_binary_status_rules(status: str, expected: int) -> None:
    assert effective_minutes(status, 90) == expected


def test_effective_minutes_rejects_invalid_status_and_duration() -> None:
    with pytest.raises(DeclarationValidationError, match="statut"):
        effective_minutes("UNKNOWN", 60)
    for invalid_duration in (0, -1, True, 1.5):
        with pytest.raises(DeclarationValidationError, match="duree_minutes"):
            effective_minutes("EFFECTUE", invalid_duration)  # type: ignore[arg-type]


def test_normalize_declaration_rejects_invalid_observation_type_and_report_time_precision() -> None:
    with pytest.raises(DeclarationValidationError, match="observation"):
        normalize_declaration(declaration_row(statut="PARTIEL", observation=12))
    with pytest.raises(DeclarationValidationError, match="minute"):
        normalize_declaration(
            declaration_row(
                statut="REPORTE",
                observation="Reprogrammé",
                date_report=date(2026, 11, 27),
                heure_debut_report=time(9, 30, 1),
                heure_fin_report=time(10, 30),
            )
        )


def test_late_marker_rejects_naive_instant_and_invalid_threshold() -> None:
    with pytest.raises(DeclarationValidationError, match="aware"):
        session_is_late(SESSION_DAY, time(10, 0), signed_at=datetime(2026, 11, 26, 10, 0))
    with pytest.raises(DeclarationValidationError, match="threshold"):
        session_is_late(
            SESSION_DAY,
            time(10, 0),
            signed_at=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
            threshold_hours=0,
        )


def test_normalized_dataclass_is_validated_and_immutably_copied() -> None:
    valid = DeclarationInput(seance_id=SESSION_ID, statut="EFFECTUE")
    normalized = normalize_declaration(valid)

    assert normalized is not valid
    assert normalized == valid
    with pytest.raises(DeclarationValidationError, match="statut"):
        normalize_declaration(DeclarationInput(seance_id=SESSION_ID, statut="INVALID"))


@pytest.mark.parametrize(
    "invalid_id",
    [123, object()],
)
def test_session_identity_rejects_invalid_types(invalid_id: object) -> None:
    with pytest.raises(DeclarationValidationError):
        normalize_declaration(declaration_row(seance_id=invalid_id))


@pytest.mark.parametrize(
    "invalid_date",
    [datetime(2026, 11, 27, 9, 0), "not-a-date", object()],
)
def test_report_date_rejects_non_calendar_values(invalid_date: object) -> None:
    with pytest.raises(DeclarationValidationError):
        normalize_declaration(declaration_row(date_report=invalid_date))


def test_mapping_rejects_unknown_fields_and_non_text_status() -> None:
    with pytest.raises(DeclarationValidationError, match="Unknown"):
        normalize_declaration(declaration_row(private_field="must not pass"))
    with pytest.raises(DeclarationValidationError, match="statut must be text"):
        normalize_declaration(declaration_row(statut=12))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("not-a-time", "10:00"),
        (9, "10:00"),
        (time(9, 0, tzinfo=UTC), "10:00"),
    ],
)
def test_report_slot_rejects_invalid_time_types_and_zones(start: object, end: object) -> None:
    with pytest.raises(DeclarationValidationError):
        normalize_declaration(
            declaration_row(
                statut="REPORTE",
                observation="À reprogrammer",
                date_report=date(2026, 11, 27),
                heure_debut_report=start,
                heure_fin_report=end,
            )
        )


@pytest.mark.parametrize("session_date", ["2026-11-25", datetime(2026, 11, 25, 9, 0)])
def test_started_and_late_calculations_reject_non_calendar_dates(session_date: object) -> None:
    with pytest.raises(DeclarationValidationError, match="calendar date"):
        session_has_started(session_date, time(9, 0), now=datetime.now(UTC))  # type: ignore[arg-type]
    with pytest.raises(DeclarationValidationError, match="calendar date"):
        session_is_late(
            session_date,
            time(10, 0),
            signed_at=datetime.now(UTC),
        )  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("end_time", "threshold"),
    [
        ("10:00", 24),
        (time(10, 0, 1), 24),
        (time(10, 0), True),
        (time(10, 0), "24"),
        (time(10, 0), math.inf),
        (time(10, 0), math.nan),
    ],
)
def test_late_calculation_rejects_non_local_time_or_invalid_threshold(
    end_time: object,
    threshold: object,
) -> None:
    with pytest.raises(DeclarationValidationError):
        session_is_late(
            SESSION_DAY,
            end_time,  # type: ignore[arg-type]
            signed_at=datetime.now(UTC),
            threshold_hours=threshold,  # type: ignore[arg-type]
        )


def test_signature_helpers_require_mapping_payload_secret_and_schema_version() -> None:
    with pytest.raises(DeclarationValidationError, match="JSON object"):
        canonical_json(["not", "a", "mapping"])  # type: ignore[arg-type]
    with pytest.raises(DeclarationValidationError, match="secret"):
        declaration_signature_hash({"status": "EFFECTUE"}, secret="")
    with pytest.raises(DeclarationValidationError, match="schema version"):
        declaration_signature_hash({"status": "EFFECTUE"}, secret="secret", schema_version=" ")
