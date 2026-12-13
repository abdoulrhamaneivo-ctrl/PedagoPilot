"""Provider contract checks for the server-side DeepSeek assistant adapter."""

from __future__ import annotations

import json

import pytest
from django.test import override_settings

from apps.assistant.llm import (
    AssistantLLMClient,
    AssistantProviderError,
    ProviderNotConfigured,
    _provider_messages,
    get_assistant_llm_client,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._body = json.dumps(payload).encode()

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, _limit: int) -> bytes:
        return self._body


def test_assistant_provider_uses_deepseek_import_configuration() -> None:
    with override_settings(
        IMPORT_LLM_PROVIDER="deepseek",
        DEEPSEEK_API_KEY="server-only-test-key",
        IMPORT_LLM_MODEL="deepseek-flash",
        IMPORT_LLM_TIMEOUT_SECONDS=45,
    ):
        client = get_assistant_llm_client()

    assert isinstance(client, AssistantLLMClient)
    assert client._model == "deepseek-flash"
    assert client._timeout_seconds == 45


def test_assistant_stays_disabled_without_provider_key() -> None:
    with (
        override_settings(
            IMPORT_LLM_PROVIDER="deepseek",
            DEEPSEEK_API_KEY="",
            IMPORT_LLM_MODEL="deepseek-flash",
        ),
        pytest.raises(ProviderNotConfigured),
    ):
        get_assistant_llm_client()


def test_provider_messages_rebuild_saved_function_call_round() -> None:
    converted = _provider_messages(
        [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Combien reste-t-il ?"},
            {
                "role": "assistant",
                "content": json.dumps(
                    {"appels_outils": [{"nom": "get_overview", "arguments": {"classe_ids": []}}]}
                ),
            },
            {
                "role": "tool",
                "name": "get_overview",
                "content": '{"resultat":{"modules":[]}}',
            },
        ]
    )

    assert converted[2]["tool_calls"][0]["function"]["name"] == "get_overview"
    assert converted[3] == {
        "role": "tool",
        "tool_call_id": "pp_tool_0",
        "content": '{"resultat":{"modules":[]}}',
    }


def test_deepseek_response_parses_tool_calls_and_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    response = _FakeResponse(
        {
            "model": "deepseek-flash",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "list_modules",
                                    "arguments": '{"classe_id":"classe"}',
                                }
                            }
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 18, "completion_tokens": 7},
        }
    )
    monkeypatch.setattr(
        "apps.assistant.llm.open_provider_request", lambda *_args, **_kwargs: response
    )
    client = AssistantLLMClient(api_key="test-key", model="deepseek-flash")

    result = client.complete(
        messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "q"}],
        tools=[
            {
                "type": "function",
                "function": {"name": "list_modules", "parameters": {"type": "object"}},
            }
        ],
    )

    assert result.texte == ""
    assert result.appels_outils[0].nom == "list_modules"
    assert result.appels_outils[0].arguments == {"classe_id": "classe"}
    assert (result.tokens_entree, result.tokens_sortie) == (18, 7)


def test_deepseek_rejects_invalid_json_response(monkeypatch: pytest.MonkeyPatch) -> None:
    response = _FakeResponse({"choices": [{"message": {"content": "", "tool_calls": []}}]})
    monkeypatch.setattr(
        "apps.assistant.llm.open_provider_request", lambda *_args, **_kwargs: response
    )
    client = AssistantLLMClient(api_key="test-key", model="deepseek-flash")

    with pytest.raises(AssistantProviderError):
        client.complete(messages=[{"role": "user", "content": "q"}], tools=[])
