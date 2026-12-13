from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import Utilisateur
from apps.assistant.llm import (
    AssistantLLMResult,
    AssistantToolCall,
)
from apps.assistant.models import Conversation, MessageIA
from apps.reports.models import Rapport
from tests.test_suivi_ep5 import make_class, make_delegate, make_director, make_user

CONVERSATION_URL = "/api/v1/assistant/conversations/"


class FakeAssistantClient:
    def __init__(self, *results: AssistantLLMResult) -> None:
        self.results = iter(results)
        self.calls = 0

    def complete(self, *, messages: Any, tools: Any) -> AssistantLLMResult:
        del messages, tools
        self.calls += 1
        return next(self.results)


def _events(response: Any) -> dict[str, list[dict[str, Any]]]:
    body = b"".join(response.streaming_content).decode("utf-8")
    parsed: dict[str, list[dict[str, Any]]] = {}
    for block in body.strip().split("\n\n"):
        lines = block.splitlines()
        event_line = next(line for line in lines if line.startswith("event: "))
        data_line = next(line for line in lines if line.startswith("data: "))
        event = event_line.removeprefix("event: ")
        payload = json.loads(data_line.removeprefix("data: "))
        parsed.setdefault(event, []).append(payload)
    return parsed


def _new_conversation(client: APIClient) -> uuid.UUID:
    response = client.post(CONVERSATION_URL, {}, format="json")
    assert response.status_code == 201, response.data
    return uuid.UUID(response.data["id"])


def _post_message(
    client: APIClient,
    conversation_id: uuid.UUID,
    *,
    message: str,
    key: uuid.UUID,
) -> Any:
    return client.post(
        f"{CONVERSATION_URL}{conversation_id}/messages/",
        {"message": message},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(key),
    )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-39")
@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
def test_api_sse_turn_is_private_and_idempotent_on_replay() -> None:
    classe = make_class("assistant-api-replay")
    actor = make_director(classe, "assistant-api-replay")
    client = APIClient()
    client.force_login(actor)
    conversation_id = _new_conversation(client)
    key = uuid.uuid4()
    provider = FakeAssistantClient(AssistantLLMResult(texte="La consultation est terminée."))

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=provider):
        first_response = _post_message(
            client,
            conversation_id,
            message="Fais un résumé.",
            key=key,
        )
        first_events = _events(first_response)
        replay_response = _post_message(
            client,
            conversation_id,
            message="Fais un résumé.",
            key=key,
        )
        replay_events = _events(replay_response)

    assert first_response.status_code == replay_response.status_code == 200
    assert first_response["Content-Type"].startswith("text/event-stream")
    assert "private" in first_response["Cache-Control"]
    assert first_response["X-Accel-Buffering"] == "no"
    assert first_events["reponse"][0]["texte"] == "La consultation est terminée."
    assert first_events["termine"][0]["rejoue"] is False
    assert replay_events["termine"][0]["rejoue"] is True
    assert replay_events["termine"][0]["message_id"] == first_events["termine"][0]["message_id"]
    assert provider.calls == 1
    assert MessageIA.unscoped.filter(conversation_id=conversation_id).count() == 2


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-39")
@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
def test_api_sse_accept_header_allows_stream_and_json_error_responses() -> None:
    classe = make_class("assistant-api-accept")
    actor = make_director(classe, "assistant-api-accept")
    client = APIClient()
    client.force_login(actor)
    conversation_id = _new_conversation(client)
    provider = FakeAssistantClient(AssistantLLMResult(texte="Les données sont à jour."))
    accept = "text/event-stream, application/json"

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=provider):
        response = client.post(
            f"{CONVERSATION_URL}{conversation_id}/messages/",
            {"message": "Bonjour"},
            format="json",
            HTTP_ACCEPT=accept,
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/event-stream")
    assert _events(response)["reponse"][0]["texte"] == "Les données sont à jour."
    assert provider.calls == 1

    invalid = client.post(
        f"{CONVERSATION_URL}{conversation_id}/messages/",
        {"unexpected": "champ"},
        format="json",
        HTTP_ACCEPT=accept,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert invalid.status_code == 400
    assert invalid["Content-Type"].startswith("application/json")


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-39")
@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
def test_api_rejects_wrong_role_and_hides_conversations_outside_owner_scope() -> None:
    classe = make_class("assistant-api-scope")
    owner = make_director(classe, "assistant-api-scope-owner")
    other_in_scope = make_delegate(classe, "assistant-api-scope-other")
    foreign_class = make_class("assistant-api-scope-foreign")
    foreign_actor = make_delegate(foreign_class, "assistant-api-scope-foreign")

    owner_client = APIClient()
    owner_client.force_login(owner)
    conversation_id = _new_conversation(owner_client)

    admin = make_user("assistant-api-scope-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    admin_client = APIClient()
    admin_client.force_login(admin)
    denied_create = admin_client.post(CONVERSATION_URL, {}, format="json")

    key = uuid.uuid4()
    for actor in (other_in_scope, foreign_actor):
        actor_client = APIClient()
        actor_client.force_login(actor)
        hidden = _post_message(
            actor_client,
            conversation_id,
            message="Lis cette conversation.",
            key=key,
        )
        assert hidden.status_code == 404

    assert denied_create.status_code == 403
    conversation = Conversation.unscoped.get(pk=conversation_id)
    assert conversation.utilisateur_id == owner.pk
    assert MessageIA.unscoped.filter(conversation_id=conversation_id).count() == 0


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
def test_api_streams_report_tool_provenance_and_replays_without_regeneration() -> None:
    classe = make_class("assistant-api-report")
    actor = make_director(classe, "assistant-api-report")
    client = APIClient()
    client.force_login(actor)
    conversation_id = _new_conversation(client)
    key = uuid.uuid4()
    report_id = uuid.uuid4()
    fake_report = SimpleNamespace(
        pk=report_id,
        type=Rapport.Type.BILAN_PERIODE,
        format=Rapport.Format.PDF,
        etat=Rapport.Etat.EN_ATTENTE,
        nombre_lignes=4,
    )
    provider = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(
                AssistantToolCall(
                    "generate_report",
                    {
                        "type": Rapport.Type.BILAN_PERIODE,
                        "format": Rapport.Format.PDF,
                        "parametres": {
                            "du": "2026-01-01",
                            "au": "2026-01-31",
                            "classe": str(classe.pk),
                        },
                    },
                ),
            ),
        ),
        AssistantLLMResult(texte="Le rapport est demandé."),
    )

    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=provider),
        patch("apps.assistant.tools.demander_rapport", return_value=fake_report) as create_report,
        patch(
            "apps.assistant.tools.select_report_covered_class_ids",
            return_value=frozenset({classe.pk}),
        ),
    ):
        response = _post_message(
            client,
            conversation_id,
            message="Prépare le bilan mensuel.",
            key=key,
        )
        events = _events(response)
        replay_response = _post_message(
            client,
            conversation_id,
            message="Prépare le bilan mensuel.",
            key=key,
        )
        replay_events = _events(replay_response)

    assert response.status_code == replay_response.status_code == 200
    assert events["outil"][0]["outil"] == "generate_report"
    persisted = json.loads(events["outil"][0]["resultat"])
    report_result = persisted["resultat"]
    assert report_result["rapport_id"] == str(report_id)
    assert report_result["url"] == f"/api/v1/reports/{report_id}/"
    assert "path" not in report_result and "chemin" not in report_result
    assert events["reponse"][0]["sources"] == ["generate_report"]
    assert events["termine"][0]["rejoue"] is False
    assert replay_events["termine"][0]["rejoue"] is True
    assert provider.calls == 2
    assert create_report.call_count == 1
    user_message = MessageIA.unscoped.get(
        conversation_id=conversation_id,
        role=MessageIA.Role.USER,
        cle_idempotence=key,
    )
    assert create_report.call_args.kwargs["request_id"] == user_message.request_id
    through = Conversation.classes_scope.through
    assert set(
        through.objects.filter(conversation_id=conversation_id).values_list("classe_id", flat=True)
    ) == {classe.pk}


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-39")
@override_settings(
    IMPORT_LLM_PROVIDER="disabled",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
def test_api_returns_503_without_persisting_when_provider_is_unavailable() -> None:
    classe = make_class("assistant-api-provider-offline")
    actor = make_director(classe, "assistant-api-provider-offline")
    client = APIClient()
    client.force_login(actor)
    conversation_id = _new_conversation(client)

    response = _post_message(
        client,
        conversation_id,
        message="Réponds à cette question.",
        key=uuid.uuid4(),
    )

    assert response.status_code == 503
    assert not MessageIA.unscoped.filter(conversation_id=conversation_id).exists()
