from __future__ import annotations

import pytest

from apps.assistant.domain import (
    ALLOWED_TOOLS,
    AssistantValidationError,
    normaliser_arguments_outil,
    normaliser_question,
    reponse_numerique_etayee,
)
from apps.assistant.llm import (
    AssistantLLMResult,
    AssistantToolCall,
    ProviderNotConfigured,
    UnavailableAssistantLLMClient,
)


@pytest.mark.rule("RG-39")
def test_tool_registry_is_a_closed_allowlist() -> None:
    assert ALLOWED_TOOLS == frozenset(
        {
            "get_overview",
            "list_modules",
            "get_module",
            "list_sessions",
            "get_schedule",
            "compare_periods",
            "list_attention_modules",
            "generate_report",
            "list_unreported",
        }
    )
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil("execute_sql", {"query": "select 1"})


@pytest.mark.rule("RG-39")
def test_tool_arguments_are_strict_and_dates_are_explicit() -> None:
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil("get_module", {"module_id": "not-a-uuid", "sql": "x"})
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil(
            "get_schedule", {"classe_id": "00000000-0000-4000-8000-000000000001"}
        )
    with pytest.raises(AssistantValidationError):
        normaliser_arguments_outil(
            "list_sessions", {"classe_id": "00000000-0000-4000-8000-000000000001"}
        )

    result = normaliser_arguments_outil(
        "get_schedule",
        {
            "classe_id": "00000000-0000-4000-8000-000000000001",
            "annee_id": "00000000-0000-4000-8000-000000000002",
            "semaine": 12,
        },
    )
    assert result["semaine"] == 12


def test_question_is_bounded_and_normalized() -> None:
    assert normaliser_question("  Bonjour\n  ") == "Bonjour"
    with pytest.raises(AssistantValidationError):
        normaliser_question("\n\t ")
    with pytest.raises(AssistantValidationError):
        normaliser_question("x" * 5000)


@pytest.mark.rule("RG-40")
def test_numeric_claims_must_match_tool_evidence() -> None:
    evidence = [{"value": 120, "unit": "minutes", "source": "get_module"}]
    assert reponse_numerique_etayee("Il reste 120 minutes.", evidence)
    assert not reponse_numerique_etayee("Il reste 121 minutes.", evidence)
    assert not reponse_numerique_etayee("Il reste 120 heures.", evidence)
    assert reponse_numerique_etayee("Il reste 120 min.", evidence)
    assert not reponse_numerique_etayee("Il reste cent vingt minutes.", evidence)
    assert not reponse_numerique_etayee("Il reste douze minutes.", evidence)
    assert not reponse_numerique_etayee("Un module reste à traiter.", evidence)
    assert reponse_numerique_etayee("Je peux t'aider de deux façons.", [])
    assert reponse_numerique_etayee("Je peux t'aider à consulter un module.", [])
    assert not reponse_numerique_etayee("Deux modules restent à traiter.", [])
    assert reponse_numerique_etayee("Je ne sais pas.", evidence)
    assert reponse_numerique_etayee("Un élément reste à vérifier.", [])
    assert reponse_numerique_etayee(
        "Je garde le périmètre L3 Digitalisation des services 3.",
        [],
        labels_non_numeriques=("L3", "Digitalisation des services 3"),
    )
    assert not reponse_numerique_etayee(
        "La classe L3 a 3 séances.",
        [],
        labels_non_numeriques=("L3",),
    )
    assert not reponse_numerique_etayee(
        "Il reste 120.",
        [
            {"value": 120, "unit": "minutes", "source": "get_module"},
            {"value": 120, "unit": "séances", "source": "list_sessions"},
        ],
    )
    assert not reponse_numerique_etayee(
        "Le module a 120 minutes restantes.",
        {"id": 120, "faits_numeriques": [{"value": 60, "unit": "minutes"}]},
    )


@pytest.mark.rule("RG-40")
def test_numeric_claim_accepts_unit_after_a_list_separator() -> None:
    evidence = [
        {"value": 0, "unit": "séances", "source": "get_overview"},
        {"value": 0, "unit": "minutes", "source": "get_overview"},
        {"value": 0, "unit": "modules", "source": "get_overview"},
    ]

    assert reponse_numerique_etayee(
        "Séances prévues : 0 ; séances effectuées : 0 ; aucune minute non dispensée. "
        "Modules rattachés : 0, tous statuts confondus.",
        evidence,
    )


def test_unavailable_client_fails_closed_and_protocol_result_is_typed() -> None:
    with pytest.raises(ProviderNotConfigured):
        UnavailableAssistantLLMClient().complete(messages=(), tools=())

    result = AssistantLLMResult(
        texte="Résumé sans chiffre.",
        appels_outils=(AssistantToolCall("get_overview", {"classe_ids": []}),),
    )
    assert result.appels_outils[0].nom == "get_overview"
