from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from apps.dashboard.domain import (
    DashboardFilters,
    DashboardValidationError,
    normaliser_filtres,
    taux_pourcentage,
)


def test_normaliser_filtres_returns_empty_defaults_and_preserves_validated_dataclass() -> None:
    empty = normaliser_filtres(None)
    validated = DashboardFilters(semestre=2)

    assert empty == DashboardFilters()
    assert empty.as_json()["semaine"] is None
    assert normaliser_filtres(validated) is validated


def test_normaliser_filtres_converts_all_valid_filter_types_to_json_values() -> None:
    academic_year = uuid4()
    filiere = uuid4()
    classe = uuid4()
    module = uuid4()
    enseignant = uuid4()
    start = date(2026, 9, 1)
    end = date(2026, 9, 30)

    normalized = normaliser_filtres(
        {
            "annee": str(academic_year),
            "semestre": "2",
            "mois": 9,
            "semaine": 37,
            "du": start.isoformat(),
            "au": end,
            "filiere": filiere,
            "promotion": "  2026-2027  ",
            "classe": str(classe),
            "module": module,
            "enseignant": str(enseignant),
            "statut": "EFFECTUE",
            "statut_module": "EN_COURS",
            "q": "  Droit  ",
        }
    )

    assert normalized.annee == academic_year
    assert normalized.semestre == 2
    assert normalized.du == start
    assert normalized.au == end
    assert normalized.promotion == "2026-2027"
    assert normalized.q == "Droit"
    assert normalized.as_json() == {
        "annee": str(academic_year),
        "semestre": 2,
        "mois": 9,
        "semaine": 37,
        "du": "2026-09-01",
        "au": "2026-09-30",
        "filiere": str(filiere),
        "promotion": "2026-2027",
        "classe": str(classe),
        "module": str(module),
        "enseignant": str(enseignant),
        "statut": "EFFECTUE",
        "statut_module": "EN_COURS",
        "q": "Droit",
    }


@pytest.mark.parametrize(
    "filters",
    [
        [],
        "annee=2026",
        {"inconnu": "x"},
        {"annee": 42},
        {"annee": "not-a-uuid"},
        {"semestre": True},
        {"semestre": 1.5},
        {"semestre": "1.5"},
        {"semestre": 11},
        {"du": datetime(2026, 9, 1, tzinfo=UTC), "au": "2026-09-30"},
        {"du": "2026-99-99", "au": "2026-10-01"},
        {"du": 42, "au": "2026-10-01"},
        {"du": "2026-09-01"},
        {"du": "2026-09-30", "au": "2026-09-01"},
        {"promotion": 2026},
        {"promotion": "x" * 41},
        {"q": 7},
        {"q": "x" * 121},
        {"statut": "UNKNOWN"},
        {"statut_module": "UNKNOWN"},
    ],
)
def test_normaliser_filtres_rejects_malformed_values(filters: object) -> None:
    with pytest.raises(DashboardValidationError):
        normaliser_filtres(filters)  # type: ignore[arg-type]


def test_percentage_is_rounded_and_zero_for_nonpositive_volume() -> None:
    assert taux_pourcentage(1, 3) == 33.33
    assert taux_pourcentage(50, 0) == 0.0
    assert taux_pourcentage(50, -1) == 0.0
