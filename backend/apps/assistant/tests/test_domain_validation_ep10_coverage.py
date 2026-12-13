from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from apps.assistant.domain import (
    AssistantValidationError,
    normaliser_arguments_outil,
    normaliser_question,
    reponse_numerique_etayee,
)
from apps.reports.models import Rapport

CLASS_ID = "00000000-0000-4000-8000-000000000001"


@pytest.mark.parametrize("raw", [None, 42, b"question"])
def test_question_rejects_non_text(raw: object) -> None:
    with pytest.raises(AssistantValidationError):
        normaliser_question(raw)


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        (None, {}),
        ("execute_sql", {}),
        ("get_module", []),
        ("get_module", {1: "not-a-field"}),
        ("get_module", {}),
        ("get_module", {"module_id": 123}),
        ("get_module", {"module_id": "not-a-uuid"}),
        ("get_overview", {"classe_ids": tuple()}),
        ("get_overview", {"classe_ids": [str(uuid4()) for _ in range(51)]}),
        ("get_overview", {"classe_ids": ["not-a-uuid"]}),
        (
            "get_overview",
            {"periode": {"du": "2026-02-03", "au": "2026-02-02"}},
        ),
        ("list_modules", {"classe_id": CLASS_ID, "statut": "UNKNOWN"}),
        ("list_modules", {"classe_id": CLASS_ID, "tri": "random"}),
        (
            "list_sessions",
            {"classe_id": CLASS_ID, "date": "2026-02-02", "du": "2026-02-01", "au": "2026-02-03"},
        ),
        ("list_sessions", {"classe_id": CLASS_ID}),
        ("list_sessions", {"classe_id": CLASS_ID, "du": "2026-02-01"}),
        ("list_sessions", {"classe_id": CLASS_ID, "date": 42}),
        (
            "list_sessions",
            {"classe_id": CLASS_ID, "date": "not-a-date"},
        ),
        (
            "list_sessions",
            {"classe_id": CLASS_ID, "du": "2026-02-02", "au": "2026-02-01"},
        ),
        (
            "list_sessions",
            {"classe_id": CLASS_ID, "date": "2026-02-01", "module_id": "bad-uuid"},
        ),
        (
            "list_sessions",
            {"classe_id": CLASS_ID, "date": "2026-02-01", "statut": "UNKNOWN"},
        ),
        ("get_schedule", {"classe_id": CLASS_ID}),
        (
            "get_schedule",
            {"classe_id": CLASS_ID, "date": "2026-02-01", "semaine": 5, "annee_id": CLASS_ID},
        ),
        ("get_schedule", {"classe_id": CLASS_ID, "semaine": 5}),
        (
            "get_schedule",
            {"classe_id": CLASS_ID, "annee_id": CLASS_ID, "semaine": True},
        ),
        (
            "get_schedule",
            {"classe_id": CLASS_ID, "annee_id": CLASS_ID, "semaine": 0},
        ),
        (
            "compare_periods",
            {
                "classe_id": CLASS_ID,
                "periode_a": {"du": "2026-02-01", "au": "2026-02-02"},
                "periode_b": {"du": "2026-02-03", "au": "bad-date"},
            },
        ),
        ("list_attention_modules", {}),
    ],
)
def test_tool_contract_rejects_malformed_values(name: object, arguments: object) -> None:
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil(name, arguments)


def test_tool_contract_normalizes_dates_and_optional_overview_period() -> None:
    overview = normaliser_arguments_outil("get_overview", {"classe_ids": []})
    assert overview == {"classe_ids": []}
    overview_period = normaliser_arguments_outil(
        "get_overview",
        {"periode": {"du": date(2026, 1, 1), "au": date(2026, 1, 31)}},
    )
    assert overview_period["periode"] == {"du": "2026-01-01", "au": "2026-01-31"}
    sessions = normaliser_arguments_outil(
        "list_unreported",
        {"classe_id": CLASS_ID, "du": "2026-01-01", "au": "2026-01-31"},
    )
    assert sessions["du"] == "2026-01-01"

    schedule = normaliser_arguments_outil(
        "get_schedule", {"classe_id": CLASS_ID, "date": date(2026, 1, 31)}
    )
    assert schedule["date"] == "2026-01-31"
    comparison = normaliser_arguments_outil(
        "compare_periods",
        {
            "classe_id": CLASS_ID,
            "periode_a": {"du": "2026-01-01", "au": "2026-01-31"},
            "periode_b": {"du": "2026-02-01", "au": "2026-02-28"},
        },
    )
    assert comparison["periode_b"] == {"du": "2026-02-01", "au": "2026-02-28"}
    attention = normaliser_arguments_outil("list_attention_modules", {"classe_id": CLASS_ID})
    assert attention == {"classe_id": CLASS_ID}


@pytest.mark.parametrize(
    "arguments",
    [
        {"type": 42, "format": Rapport.Format.PDF, "parametres": {}},
        {"type": Rapport.Type.BILAN_PERIODE, "format": 42, "parametres": {}},
        {"type": Rapport.Type.BILAN_PERIODE, "format": Rapport.Format.PDF, "parametres": []},
        {
            "type": Rapport.Type.BILAN_PERIODE,
            "format": Rapport.Format.PDF,
            "parametres": {"unknown": "value"},
        },
    ],
)
def test_generate_report_arguments_are_strict(arguments: object) -> None:
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil("generate_report", arguments)


def test_numeric_evidence_rejects_ambiguous_or_malformed_facts() -> None:
    assert not reponse_numerique_etayee("Il reste 120 minutes.", None)
    assert not reponse_numerique_etayee("Il reste 120 minutes.", {"faits_numeriques": "bad"})
    assert reponse_numerique_etayee("Aucun chiffre.", {"autre": []})
    assert reponse_numerique_etayee(
        "Aucun chiffre.",
        [None, {"value": 1, "source": "", "unit": "minutes"}, {"source": "tool"}],
    )
    assert not reponse_numerique_etayee(
        "Il reste 120 minutes.",
        [{"value": 120, "source": "tool", "unit": None}],
    )
    assert not reponse_numerique_etayee(
        "Il reste 120 minutes.",
        [{"value": 120, "source": "tool", "unit": "heures"}],
    )
    assert not reponse_numerique_etayee(
        "Il reste 120.",
        [
            {"value": 120, "source": "get_module", "unit": "minutes"},
            {"value": 120, "source": "list_sessions", "unit": "seances"},
        ],
    )
