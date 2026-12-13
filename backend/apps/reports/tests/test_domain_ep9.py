from __future__ import annotations

from uuid import uuid4

import pytest

from apps.reports.domain import ReportValidationError, normaliser_parametres
from apps.reports.models import Rapport


@pytest.mark.parametrize(
    ("type_rapport", "format_rapport", "parametres"),
    [
        (
            Rapport.Type.BILAN_HEBDOMADAIRE,
            Rapport.Format.PDF,
            {"classe": str(uuid4()), "annee": str(uuid4()), "semaine": 53},
        ),
        (
            Rapport.Type.BILAN_PERIODE,
            Rapport.Format.XLSX,
            {"du": "2026-01-01", "au": "2026-01-31"},
        ),
        (
            Rapport.Type.FICHE_MODULE,
            Rapport.Format.PDF,
            {"module": str(uuid4())},
        ),
        (
            Rapport.Type.RAPPORT_ENSEIGNANT,
            Rapport.Format.XLSX,
            {"enseignant": str(uuid4())},
        ),
        (
            Rapport.Type.HEURES_NON_DISPENSEES,
            Rapport.Format.CSV,
            {"du": "2026-02-01", "au": "2026-02-28"},
        ),
        (
            Rapport.Type.JOURNAL_DECLARATIONS,
            Rapport.Format.CSV,
            {"du": "2026-02-01", "au": "2026-02-28"},
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "SEMAINES",
                "classe": str(uuid4()),
                "annee": str(uuid4()),
                "semaine_a": 1,
                "semaine_b": 53,
            },
        ),
    ],
)
def test_normaliser_parametres_accepts_all_report_families(
    type_rapport: str, format_rapport: str, parametres: dict[str, object]
) -> None:
    normalized = normaliser_parametres(type_rapport, format_rapport, parametres)
    assert isinstance(normalized, dict)
    assert normalized


@pytest.mark.parametrize(
    ("type_rapport", "format_rapport", "parametres"),
    [
        (Rapport.Type.BILAN_HEBDOMADAIRE, Rapport.Format.CSV, {}),
        (Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, {"du": "2026-02-01"}),
        (Rapport.Type.FICHE_MODULE, Rapport.Format.XLSX, {}),
        (Rapport.Type.RAPPORT_ENSEIGNANT, Rapport.Format.CSV, {}),
        (Rapport.Type.HEURES_NON_DISPENSEES, Rapport.Format.XLSX, {}),
        (Rapport.Type.JOURNAL_DECLARATIONS, Rapport.Format.XLSX, {}),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "SEMAINES",
                "classe": str(uuid4()),
                "annee": str(uuid4()),
                "semaine_a": 1,
                "semaine_b": 1,
            },
        ),
    ],
)
def test_normaliser_parametres_rejects_missing_or_unsupported_combinations(
    type_rapport: str, format_rapport: str, parametres: dict[str, object]
) -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(type_rapport, format_rapport, parametres)


def test_normaliser_parametres_rejects_unknown_or_non_object_values() -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.BILAN_PERIODE,
            Rapport.Format.PDF,
            {"du": "2026-01-01", "au": "2026-01-31", "secret": "private"},
        )

    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.BILAN_PERIODE,
            Rapport.Format.PDF,
            ["not", "an", "object"],  # type: ignore[arg-type]
        )


def test_normaliser_parametres_rejects_invalid_week_and_non_explicit_comparison() -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.BILAN_HEBDOMADAIRE,
            Rapport.Format.PDF,
            {"classe": str(uuid4()), "annee": str(uuid4()), "semaine": 54},
        )

    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {"classe": str(uuid4()), "annee": str(uuid4()), "semaine_a": 1, "semaine_b": 2},
        )


def test_normaliser_parametres_validates_comparison_versions_as_uuid_pair() -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {"mode_comparaison": "VERSIONS", "version_a": str(uuid4())},
        )


@pytest.mark.parametrize(
    ("type_rapport", "format_rapport", "parametres"),
    [
        ("UNKNOWN", Rapport.Format.PDF, {}),
        (Rapport.Type.BILAN_HEBDOMADAIRE, Rapport.Format.PDF, {}),
        (Rapport.Type.RAPPORT_ENSEIGNANT, Rapport.Format.XLSX, {}),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {"mode_comparaison": "SEMAINES", "semaine_a": 1, "semaine_b": 2},
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "SEMAINES",
                "classe": str(uuid4()),
                "annee": str(uuid4()),
                "semaine_a": 1,
                "semaine_b": 2,
                "version_a": str(uuid4()),
            },
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "VERSIONS",
                "version_a": str(uuid4()),
                "version_b": "bad-uuid",
            },
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "VERSIONS",
                "version_a": str(uuid4()),
                "version_b": str(uuid4()),
                "semaine_a": 1,
            },
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "VERSIONS",
                "version_a": str(shared := uuid4()),
                "version_b": str(shared),
            },
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {"mode_comparaison": "UNKNOWN"},
        ),
    ],
)
def test_normaliser_parametres_rejects_missing_and_mixed_comparison_fields(
    type_rapport: str,
    format_rapport: str,
    parametres: dict[str, object],
) -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(type_rapport, format_rapport, parametres)


@pytest.mark.parametrize("week", [True, "not-a-week", "1.5", "01", 0, 54, None])
def test_week_number_requires_an_explicit_integer_in_the_supported_range(week: object) -> None:
    with pytest.raises(ReportValidationError):
        normaliser_parametres(
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            {
                "mode_comparaison": "SEMAINES",
                "classe": str(uuid4()),
                "annee": str(uuid4()),
                "semaine_a": week,
                "semaine_b": 2,
            },
        )


def test_week_number_accepts_explicit_integer_text_after_whitespace_normalization() -> None:
    result = normaliser_parametres(
        Rapport.Type.COMPARAISON,
        Rapport.Format.PDF,
        {
            "mode_comparaison": "SEMAINES",
            "classe": str(uuid4()),
            "annee": str(uuid4()),
            "semaine_a": " 12 ",
            "semaine_b": 13,
        },
    )
    assert result["semaine_a"] == 12


def test_comparison_versions_accepts_two_distinct_valid_uuids() -> None:
    version_a, version_b = uuid4(), uuid4()
    result = normaliser_parametres(
        Rapport.Type.COMPARAISON,
        Rapport.Format.PDF,
        {
            "mode_comparaison": "VERSIONS",
            "version_a": str(version_a),
            "version_b": str(version_b),
        },
    )
    assert result["version_a"] == str(version_a)
    assert result["version_b"] == str(version_b)
