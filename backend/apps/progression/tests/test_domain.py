from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.progression.domain import (
    OccurrenceProgression,
    ProgressionValidationError,
    calculer_progression,
    peut_signaler_apres_reouverture,
)

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def occurrence(
    *,
    debut: datetime | None = None,
    fin: datetime | None = None,
    duree: int = 60,
    statut: str | None = "EFFECTUE",
    type_seance: str = "REGULIERE",
    fin_annoncee: bool = False,
) -> OccurrenceProgression:
    return OccurrenceProgression(
        duree_minutes=duree,
        statut_declaration=statut,
        debut=debut or NOW - timedelta(hours=2),
        fin=fin or NOW - timedelta(hours=1),
        type_seance=type_seance,
        fin_module_annoncee=fin_annoncee,
    )


@pytest.mark.rule("RG-25")
@pytest.mark.parametrize(
    ("statut", "expected"),
    [
        ("EFFECTUE", 60),
        ("NON_EFFECTUE", 0),
        ("ANNULE", 0),
        ("REPORTE", 0),
        ("PARTIEL", 0),
        (None, 0),
    ],
)
def test_effective_minutes_use_only_current_effectue_declarations(
    statut: str | None,
    expected: int,
) -> None:
    result = calculer_progression(120, [occurrence(statut=statut)], maintenant=NOW)

    assert result.effectue_minutes == expected


@pytest.mark.rule("RG-27")
def test_reported_origin_does_not_double_count_with_effective_makeup() -> None:
    original = occurrence(duree=90, statut="REPORTE")
    makeup = occurrence(duree=45, statut="EFFECTUE", type_seance="RATTRAPAGE")

    result = calculer_progression(180, [original, makeup], maintenant=NOW)

    assert result.effectue_minutes == 45
    assert result.heures_non_dispensees_minutes_par_statut["REPORTE"] == 90


@pytest.mark.rule("RG-25")
@pytest.mark.rule("RG-26")
def test_remaining_overage_rate_and_open_status_are_derived_in_minutes() -> None:
    below = calculer_progression(100, [occurrence(duree=99)], maintenant=NOW)
    reached = calculer_progression(100, [occurrence(duree=125)], maintenant=NOW)
    over = calculer_progression(
        100,
        [occurrence(duree=125), occurrence(duree=25)],
        maintenant=NOW,
    )

    assert (below.restant_minutes, below.depassement_minutes, below.statut_calcule) == (
        1,
        0,
        "EN_COURS",
    )
    assert (reached.restant_minutes, reached.depassement_minutes, reached.statut_calcule) == (
        0,
        25,
        "VOLUME_ATTEINT",
    )
    assert over.effectue_minutes == 150
    assert over.depassement_minutes == 50
    assert over.restant_minutes == 0
    assert over.taux_effectue == Decimal(150)


@pytest.mark.rule("RG-32")
def test_zero_effective_hours_means_not_started_even_with_announced_end_marker() -> None:
    result = calculer_progression(
        300,
        [occurrence(statut="NON_EFFECTUE", fin_annoncee=True)],
        maintenant=NOW,
    )

    assert result.statut_calcule == "NON_COMMENCE"
    assert result.effectue_minutes == 0


def test_elapsed_in_progress_and_future_calendar_buckets_follow_end_and_start() -> None:
    elapsed_effective = occurrence(duree=60)
    elapsed_partial = occurrence(
        duree=30,
        statut="PARTIEL",
        debut=NOW - timedelta(hours=3),
        fin=NOW,
    )
    elapsed_unreported = occurrence(duree=20, statut=None)
    in_progress = occurrence(
        duree=40,
        statut=None,
        debut=NOW - timedelta(minutes=30),
        fin=NOW + timedelta(minutes=30),
    )
    future = occurrence(
        duree=90,
        statut=None,
        debut=NOW + timedelta(minutes=1),
        fin=NOW + timedelta(hours=1),
    )

    result = calculer_progression(
        200,
        [elapsed_effective, elapsed_partial, elapsed_unreported, in_progress, future],
        maintenant=NOW,
    )

    assert result.effectue_minutes == 60
    assert result.heures_echues_programmees_minutes == 110
    assert result.ecart_effectue_vs_echu_minutes == -50
    assert result.heures_non_dispensees_minutes_par_statut == {
        "NON_EFFECTUE": 0,
        "ANNULE": 0,
        "REPORTE": 0,
        "PARTIEL": 30,
    }
    assert result.capacite_future_minutes == 90


@pytest.mark.rule("RG-25")
def test_future_non_effectue_status_does_not_count_as_undelivered() -> None:
    future = occurrence(
        duree=75,
        statut="NON_EFFECTUE",
        debut=NOW + timedelta(hours=2),
        fin=NOW + timedelta(hours=3),
    )

    result = calculer_progression(120, [future], maintenant=NOW)

    assert result.heures_non_dispensees_minutes_par_statut["NON_EFFECTUE"] == 0
    assert result.heures_echues_programmees_minutes == 0
    assert result.capacite_future_minutes == 75


@pytest.mark.rule("RG-47")
@pytest.mark.parametrize(
    ("current", "snapshot", "expected"),
    [(60, 60, False), (60, 59, True), (61, 60, True), (0, 60, False)],
)
def test_reopened_module_requires_new_effective_minutes(
    current: int,
    snapshot: int,
    expected: bool,
) -> None:
    assert peut_signaler_apres_reouverture(current, snapshot) is expected


@pytest.mark.rule("RG-25")
@settings(max_examples=1000, deadline=None)
@given(
    volume=st.integers(min_value=1, max_value=50_000),
    rows=st.lists(
        st.tuples(
            st.sampled_from(
                ["EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL", None]
            ),
            st.integers(min_value=1, max_value=10_000),
        ),
        max_size=35,
    ),
)
def test_randomized_minutes_obey_calculation_invariants(
    volume: int,
    rows: list[tuple[str | None, int]],
) -> None:
    input_rows = [
        occurrence(statut=status, duree=minutes)
        for status, minutes in rows
    ]
    expected_effective = sum(minutes for status, minutes in rows if status == "EFFECTUE")
    expected_undelivered = {
        status: sum(minutes for row_status, minutes in rows if row_status == status)
        for status in ("NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
    }

    result = calculer_progression(volume, input_rows, maintenant=NOW)

    assert result.effectue_minutes == expected_effective
    assert result.restant_minutes == max(0, volume - expected_effective)
    assert result.depassement_minutes == max(0, expected_effective - volume)
    assert result.heures_echues_programmees_minutes == sum(minutes for _, minutes in rows)
    assert dict(result.heures_non_dispensees_minutes_par_statut) == expected_undelivered
    assert result.restant_minutes * result.depassement_minutes == 0
    assert result.taux_effectue == Decimal(expected_effective) * 100 / Decimal(volume)


def test_volume_must_be_positive_integer_and_now_timezone_aware() -> None:
    with pytest.raises(ProgressionValidationError, match="volume_minutes"):
        calculer_progression(0, [], maintenant=NOW)
    with pytest.raises(ProgressionValidationError, match="volume_minutes"):
        calculer_progression(True, [], maintenant=NOW)
    with pytest.raises(ProgressionValidationError, match="aware"):
        calculer_progression(100, [], maintenant=datetime(2026, 11, 25, 12, 0))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duree": 0},
        {"duree": True},
        {"statut": "INCONNU"},
        {"type_seance": "IMPREVUE"},
        {"debut": datetime(2026, 11, 25, 10, 0)},
        {"fin": datetime(2026, 11, 25, 11, 0)},
        {"debut": NOW, "fin": NOW},
    ],
)
def test_occurrence_input_rejects_invalid_values(kwargs: dict[str, object]) -> None:
    with pytest.raises(ProgressionValidationError):
        occurrence(**kwargs)  # type: ignore[arg-type]


def test_reopening_snapshot_values_must_be_nonnegative_integer_minutes() -> None:
    with pytest.raises(ProgressionValidationError, match="snapshot_effectue_minutes"):
        peut_signaler_apres_reouverture(10, -1)
    with pytest.raises(ProgressionValidationError, match="effectue_minutes_actuels"):
        peut_signaler_apres_reouverture(True, 10)


def test_calculator_rejects_untyped_occurrence_rows() -> None:
    with pytest.raises(ProgressionValidationError, match="OccurrenceProgression"):
        calculer_progression(100, [object()], maintenant=NOW)  # type: ignore[list-item]
