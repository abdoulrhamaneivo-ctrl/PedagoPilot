from __future__ import annotations

import json
import uuid
from datetime import date, time, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from apps.assistant.llm import AssistantLLMResult, AssistantToolCall
from apps.reports.models import Rapport
from tests.test_progression_ep6 import (
    SIGN_URL,
    Scenario,
    get_reauth_token,
    make_scenario,
    make_session,
    publish_week,
    signed_lot_payload,
)
from tests.test_reports_ep9 import _create_report

ASSISTANT_CONVERSATIONS_URL = "/api/v1/assistant/conversations/"


class FakeAssistantClient:
    def __init__(self, *results: AssistantLLMResult) -> None:
        self.results = iter(results)
        self.calls = 0

    def complete(self, *, messages: Any, tools: Any) -> AssistantLLMResult:
        del messages, tools
        self.calls += 1
        return next(self.results)


def _assistant_events(response: Any) -> dict[str, list[dict[str, Any]]]:
    body = b"".join(response.streaming_content).decode("utf-8")
    events: dict[str, list[dict[str, Any]]] = {}
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        name = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        payload = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        events.setdefault(name, []).append(json.loads(payload))
    return events


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-08")
@pytest.mark.rule("AC-11")
@pytest.mark.rule("AC-13")
@pytest.mark.rule("RG-23")
@pytest.mark.rule("RG-30")
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
def test_e2e_signed_session_progression_report_and_assistant(
    tmp_path: Any,
    settings: Any,
) -> None:
    scenario: Scenario = make_scenario("ep11-e2e", volume_minutes=120)
    session_day = date.today() - timedelta(days=3)
    _version, occurrences = publish_week(
        scenario,
        [make_session(scenario.module, day=session_day, start=time(9), duration_minutes=60)],
    )

    reauth_token = get_reauth_token(scenario.delegate_client)
    signed = scenario.delegate_client.post(
        SIGN_URL,
        signed_lot_payload(
            scenario,
            occurrences,
            reauth_token=reauth_token,
        ),
        format="json",
    )
    assert signed.status_code == 201, signed.data

    progression = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    assert progression.status_code == 200, progression.data
    assert progression.data["heures_effectuees_min"] == 60
    assert progression.data["heures_restantes_min"] == 60

    settings.REPORTS_ROOT = tmp_path / "private-reports"
    settings.REPORTS_RETENTION_DAYS = None
    report = _create_report(
        scenario.director_client,
        Rapport.Type.BILAN_PERIODE,
        Rapport.Format.PDF,
        {
            "du": session_day.isoformat(),
            "au": session_day.isoformat(),
            "classe": str(scenario.classe.pk),
        },
    )
    assert report.status_code in {201, 202}, report.data
    report_id = report.data["id"]
    report_row = Rapport.unscoped.get(pk=report_id)
    assert report_row.etat == Rapport.Etat.TERMINE
    downloaded = scenario.director_client.get(f"/api/v1/reports/{report_id}/")
    assert downloaded.status_code == 200
    assert downloaded["Cache-Control"] == "private, no-store"
    assert b"".join(downloaded.streaming_content)

    conversation = scenario.director_client.post(
        ASSISTANT_CONVERSATIONS_URL,
        {},
        format="json",
    )
    assert conversation.status_code == 201, conversation.data
    conversation_id = conversation.data["id"]
    provider = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(
                AssistantToolCall("get_module", {"module_id": str(scenario.module.pk)}),
            ),
        ),
        AssistantLLMResult(texte="Il reste 60 minutes pour ce module."),
    )
    with patch("apps.assistant.services.get_assistant_llm_client", return_value=provider):
        answer = scenario.director_client.post(
            f"{ASSISTANT_CONVERSATIONS_URL}{conversation_id}/messages/",
            {"message": "Combien de minutes restent pour ce module ?"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )

    assert answer.status_code == 200
    events = _assistant_events(answer)
    assert events["outil"][0]["outil"] == "get_module"
    assert events["reponse"][0]["texte"] == "Il reste 60 minutes pour ce module."
    assert events["reponse"][0]["sources"] == ["get_module"]
    assert events["termine"][0]["rejoue"] is False
    assert provider.calls == 2
