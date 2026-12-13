"""Provider-neutral, injectable contract for timetable structuring."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request
from uuid import UUID

from django.conf import settings

from apps.common.http import open_provider_request
from apps.imports.pdf import PdfDocument

PROMPT_VERSION = "ex-1.0"


class ProviderNotConfigured(RuntimeError):
    """No approved external model provider has been configured for this install."""


class ProviderCallError(RuntimeError):
    """A provider request failed; do not retry a possibly billed inference automatically."""


@dataclass(frozen=True, slots=True)
class LLMResult:
    """Untrusted canonical JSON proposal and minimal non-PII usage metadata."""

    payload: Mapping[str, Any]
    model: str | None = None
    prompt_version: str = PROMPT_VERSION
    duration_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost: Decimal | None = None


class LLMClient(Protocol):
    """An injectable client; provider adapters must never choose database IDs."""

    def extract(self, document: PdfDocument) -> LLMResult:
        """Return an untrusted proposal that the domain layer validates locally."""
        ...


class UnavailableLLMClient:
    """Safe default until a provider and its credentials are configured."""

    def __init__(self, reason: str = "No approved import-analysis provider is configured.") -> None:
        self._reason = reason

    def extract(self, document: PdfDocument) -> LLMResult:
        del document
        raise ProviderNotConfigured(self._reason)


class OpenRouterLLMClient:
    """Vision-capable OpenRouter adapter; returned JSON stays untrusted."""

    endpoint = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, *, api_key: str, model: str, timeout_seconds: int = 90) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds

    def extract(self, document: PdfDocument) -> LLMResult:
        prompt_path = Path(__file__).resolve().parents[2] / "ai/prompts/import_extraction_v1.md"
        system_prompt = prompt_path.read_text(encoding="utf-8")
        page_tables = [
            [[cell for cell in row] for row in page_rows]
            for page_rows in document.table_rows_by_page
        ]
        positioned_words = [
            [[text, x0, top, x1, bottom] for text, x0, top, x1, bottom in page_words]
            for page_words in document.positioned_words_by_page
        ]
        user_text = (
            "Extrait les faits de cet emploi du temps et renvoie uniquement le JSON canonique "
            "décrit dans les instructions système. Les nombres de pages et le booléen de couche "
            "texte ci-dessous proviennent du serveur; recopie-les exactement. Le serveur "
            "remplacera lui-même l’empreinte SHA-256.\n\n"
            f"PAGES={document.page_count}\n"
            f"TEXT_LAYER={json.dumps(document.has_text_layer)}\n"
            "TEXTE PAR PAGE:\n"
            + "\n\n".join(
                f"--- PAGE {index + 1} ---\n{text}"
                for index, text in enumerate(document.extracted_text_by_page)
            )
            + "\n\nTABLEAUX EXTRAITS PAR LE SERVEUR:\n"
            + json.dumps(page_tables, ensure_ascii=False, separators=(",", ":"))
            + "\n\nMOTS AVEC COORDONNEES EN POINTS PDF [texte,x0,haut,x1,bas], "
            "dans l’ordre de lecture extrait par le serveur:\n"
            + json.dumps(positioned_words, ensure_ascii=False, separators=(",", ":"))
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        for page_number, image_bytes in enumerate(document.page_images, start=1):
            encoded = base64.b64encode(image_bytes).decode("ascii")
            content.append(
                {
                    "type": "text",
                    "text": f"Image de la page {page_number} pour vérifier la mise en page.",
                }
            )
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{encoded}"},
                }
            )
        body = json.dumps(
            {
                "model": self._model,
                "temperature": 0,
                "max_tokens": 12000,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": content},
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://pedago-pilot.local",
                "X-Title": "PÉDAGO PILOT — analyse d’emploi du temps",
            },
            method="POST",
        )
        started = time.perf_counter()
        try:
            with open_provider_request(
                request,
                timeout=self._timeout_seconds,
                allowed_hosts={"openrouter.ai"},
            ) as response:
                raw_response = response.read(4 * 1024 * 1024 + 1)
                status = response.status
            if status != 200:
                raise RuntimeError(f"OpenRouter a répondu avec le statut HTTP {status}.")
        except HTTPError as exc:
            raise RuntimeError(f"OpenRouter a répondu avec le statut HTTP {exc.code}.") from exc
        except (TimeoutError, URLError, OSError) as exc:
            raise RuntimeError("OpenRouter est temporairement injoignable.") from exc
        if len(raw_response) > 4 * 1024 * 1024:
            raise RuntimeError("La réponse OpenRouter dépasse la taille autorisée.")
        try:
            response_json = json.loads(raw_response)
            choice = response_json["choices"][0]
            message = choice["message"]
            extracted = message["content"]
            if isinstance(extracted, list):
                extracted = "".join(
                    str(part.get("text", ""))
                    for part in extracted
                    if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
                )
            if not isinstance(extracted, str) or not extracted.strip():
                raise ValueError("empty model output")
            payload = json.loads(extracted)
            if not isinstance(payload, Mapping):
                raise ValueError("the model output is not an object")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("OpenRouter n’a pas renvoyé un objet JSON exploitable.") from exc

        usage = response_json.get("usage", {})
        usage = usage if isinstance(usage, dict) else {}
        return LLMResult(
            payload=payload,
            model=str(response_json.get("model") or self._model)[:120],
            prompt_version=PROMPT_VERSION,
            duration_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=_optional_int(usage.get("prompt_tokens")),
            output_tokens=_optional_int(usage.get("completion_tokens")),
            estimated_cost=_optional_decimal(usage.get("cost")),
        )


class NvidiaNIMLLMClient:
    """NVIDIA NIM adapter for French text/table extraction from the free trial endpoint."""

    endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"

    def __init__(self, *, api_key: str, model: str, timeout_seconds: int = 90) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds

    def extract(self, document: PdfDocument) -> LLMResult:
        prompt_path = Path(__file__).resolve().parents[2] / "ai/prompts/import_extraction_v1.md"
        system_prompt = prompt_path.read_text(encoding="utf-8")
        page_tables = [
            [[cell for cell in row] for row in page_rows]
            for page_rows in document.table_rows_by_page
        ]
        user_text = (
            "Extrait les faits de cet emploi du temps et renvoie uniquement le JSON canonique "
            "décrit dans les instructions système. Les nombres de pages et le booléen de couche "
            "texte ci-dessous proviennent du serveur; recopie-les exactement. Le serveur "
            "remplacera lui-même l’empreinte SHA-256.\n\n"
            f"PAGES={document.page_count}\n"
            f"TEXT_LAYER={json.dumps(document.has_text_layer)}\n"
            "TEXTE PAR PAGE:\n"
            + "\n\n".join(
                f"--- PAGE {index + 1} ---\n{text}"
                for index, text in enumerate(document.extracted_text_by_page)
            )
            + "\n\nTABLEAUX EXTRAITS PAR LE SERVEUR:\n"
            + json.dumps(page_tables, ensure_ascii=False, separators=(",", ":"))
        )
        body = json.dumps(
            {
                "model": self._model,
                "temperature": 0.1,
                "max_tokens": 12000,
                "stream": False,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_text},
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        started = time.perf_counter()
        try:
            with open_provider_request(
                request,
                timeout=self._timeout_seconds,
                allowed_hosts={"integrate.api.nvidia.com"},
            ) as response:
                raw_response = response.read(4 * 1024 * 1024 + 1)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise ProviderCallError(
                    "La clé API NVIDIA est absente, invalide ou refusée."
                ) from exc
            if exc.code == 402:
                raise ProviderCallError(
                    "NVIDIA a refusé l’appel gratuit (HTTP 402); aucun fournisseur payant "
                    "n’a été utilisé."
                ) from exc
            if exc.code == 429:
                raise ProviderCallError(
                    "La limite temporaire de l’API NVIDIA est atteinte; réessaie plus tard."
                ) from exc
            raise ProviderCallError(
                f"NVIDIA NIM a répondu avec le statut HTTP {exc.code}."
            ) from exc
        except (TimeoutError, URLError, OSError) as exc:
            raise ProviderCallError("L’API NVIDIA NIM est temporairement injoignable.") from exc
        if len(raw_response) > 4 * 1024 * 1024:
            raise ProviderCallError("La réponse NVIDIA NIM dépasse la taille autorisée.")
        try:
            response_json = json.loads(raw_response)
            choice = response_json["choices"][0]
            message = choice["message"]
            extracted = message["content"]
            if isinstance(extracted, list):
                extracted = "".join(
                    str(part.get("text", ""))
                    for part in extracted
                    if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
                )
            payload = _parse_json_object(extracted)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderCallError(
                "NVIDIA NIM n’a pas renvoyé un objet JSON exploitable."
            ) from exc

        usage = response_json.get("usage", {})
        usage = usage if isinstance(usage, dict) else {}
        return LLMResult(
            payload=payload,
            model=str(response_json.get("model") or self._model)[:120],
            prompt_version=PROMPT_VERSION,
            duration_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=_optional_int(usage.get("prompt_tokens")),
            output_tokens=_optional_int(usage.get("completion_tokens")),
            # NVIDIA's free trial endpoint does not return a per-request price.
            estimated_cost=None,
        )

    def _poll_pending(self, raw_response: bytes, headers: Any, started: float) -> bytes:
        try:
            pending = json.loads(raw_response)
        except (TypeError, ValueError) as exc:
            raise ProviderCallError("NVIDIA NIM a renvoyé un suivi d’analyse invalide.") from exc
        request_id = pending.get("requestId") if isinstance(pending, dict) else None
        request_id = request_id or headers.get("NVCF-REQID")
        try:
            safe_request_id = str(UUID(str(request_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ProviderCallError(
                "NVIDIA NIM n’a pas fourni d’identifiant de suivi valide."
            ) from exc

        deadline = started + self._timeout_seconds
        status_endpoint = self.endpoint.rsplit("/chat/completions", 1)[0]
        while time.perf_counter() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.perf_counter())))
            poll_request = Request(
                f"{status_endpoint}/status/{safe_request_id}",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Accept": "application/json",
                    "NVCF-POLL-SECONDS": "1",
                },
                method="GET",
            )
            try:
                with open_provider_request(
                    poll_request,
                    timeout=min(self._timeout_seconds, max(1, deadline - time.perf_counter())),
                    allowed_hosts={"integrate.api.nvidia.com"},
                ) as response:
                    result = cast(bytes, response.read(4 * 1024 * 1024 + 1))
                    if response.status == 200:
                        return result
                    if response.status != 202:
                        raise ProviderCallError(
                            f"NVIDIA NIM a terminé avec le statut HTTP {response.status}."
                        )
            except HTTPError as exc:
                raise ProviderCallError(
                    f"Le suivi NVIDIA NIM a échoué avec le statut HTTP {exc.code}."
                ) from exc
        raise ProviderCallError("L’analyse NVIDIA NIM a dépassé le délai autorisé.")


class DeepSeekLLMClient:
    """Direct DeepSeek API adapter for visual French timetable extraction."""

    endpoint = "https://api.deepseek.com/chat/completions"

    def __init__(self, *, api_key: str, model: str, timeout_seconds: int = 90) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds

    def extract(self, document: PdfDocument) -> LLMResult:
        prompt_path = Path(__file__).resolve().parents[2] / "ai/prompts/import_extraction_v1.md"
        system_prompt = prompt_path.read_text(encoding="utf-8")
        page_tables = [
            [[cell for cell in row] for row in page_rows]
            for page_rows in document.table_rows_by_page
        ]
        positioned_words = [
            [[text, x0, top, x1, bottom] for text, x0, top, x1, bottom in page_words]
            for page_words in document.positioned_words_by_page
        ]
        user_text = (
            "Extrait les faits de cet emploi du temps et renvoie uniquement le JSON canonique "
            "décrit dans les instructions système. Les nombres de pages et le booléen de couche "
            "texte ci-dessous proviennent du serveur; recopie-les exactement. Le serveur "
            "remplacera lui-même l’empreinte SHA-256.\n\n"
            f"PAGES={document.page_count}\n"
            f"TEXT_LAYER={json.dumps(document.has_text_layer)}\n"
            "TEXTE PAR PAGE:\n"
            + "\n\n".join(
                f"--- PAGE {index + 1} ---\n{text}"
                for index, text in enumerate(document.extracted_text_by_page)
            )
            + "\n\nTABLEAUX EXTRAITS PAR LE SERVEUR:\n"
            + json.dumps(page_tables, ensure_ascii=False, separators=(",", ":"))
            + "\n\nMOTS AVEC COORDONNEES EN POINTS PDF [texte,x0,haut,x1,bas], "
            "dans l’ordre de lecture extrait par le serveur:\n"
            + json.dumps(positioned_words, ensure_ascii=False, separators=(",", ":"))
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        for page_number, image_bytes in enumerate(document.page_images, start=1):
            encoded = base64.b64encode(image_bytes).decode("ascii")
            content.append(
                {
                    "type": "text",
                    "text": (
                        f"Page {page_number} rendue; vérifie la mise en page avec cette image."
                    ),
                }
            )
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{encoded}", "detail": "high"},
                }
            )

        body = json.dumps(
            {
                "model": self._model,
                "temperature": 0,
                "max_tokens": 8000,
                "stream": False,
                "thinking": {"type": "disabled"},
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": content},
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        started = time.perf_counter()
        try:
            with open_provider_request(
                request,
                timeout=self._timeout_seconds,
                allowed_hosts={"api.deepseek.com"},
            ) as response:
                raw_response = response.read(4 * 1024 * 1024 + 1)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                message = "La clé API DeepSeek est invalide ou refusée."
            elif exc.code == 402:
                message = (
                    "DeepSeek refuse l’appel (solde/quota insuffisant); "
                    "aucun repli n’a été utilisé."
                )
            elif exc.code == 429:
                message = "La limite temporaire de l’API DeepSeek est atteinte; réessaie plus tard."
            else:
                message = f"DeepSeek a répondu avec le statut HTTP {exc.code}."
            raise ProviderCallError(message) from exc
        except (TimeoutError, URLError, OSError) as exc:
            raise ProviderCallError(
                "L’API DeepSeek est temporairement injoignable; facturation de cet appel inconnue."
            ) from exc
        if len(raw_response) > 4 * 1024 * 1024:
            raise ProviderCallError("La réponse DeepSeek dépasse la taille autorisée.")
        try:
            response_json = json.loads(raw_response)
            choice = response_json["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ValueError("the model output was truncated")
            extracted = choice["message"]["content"]
            payload = _parse_json_object(extracted)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderCallError(
                "DeepSeek n’a pas renvoyé un objet JSON complet et exploitable."
            ) from exc

        usage = response_json.get("usage", {})
        usage = usage if isinstance(usage, dict) else {}
        return LLMResult(
            payload=payload,
            model=str(response_json.get("model") or self._model)[:120],
            prompt_version=PROMPT_VERSION,
            duration_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=_optional_int(usage.get("prompt_tokens")),
            output_tokens=_optional_int(usage.get("completion_tokens")),
            # DeepSeek's response does not expose a guaranteed billing amount.
            estimated_cost=_optional_decimal(usage.get("cost")),
        )


def _parse_json_object(value: object) -> Mapping[str, Any]:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("empty model output")
    text = value.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as json_exc:
        # Some models add a short preface despite the JSON-only instruction.
        start = text.find("{")
        if start < 0:
            raise ValueError("no JSON object found") from json_exc
        depth = 0
        in_string = False
        escaped = False
        end = -1
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end < 0:
            raise ValueError("unterminated JSON object") from json_exc
        parsed = json.loads(text[start:end])
    if not isinstance(parsed, Mapping):
        raise ValueError("the model output is not an object")
    return parsed


def _optional_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _optional_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except Exception:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def get_llm_client() -> LLMClient:
    """Build the explicitly configured server-side provider or fail closed."""
    provider = str(getattr(settings, "IMPORT_LLM_PROVIDER", "disabled")).strip().lower()
    model = str(getattr(settings, "IMPORT_LLM_MODEL", "")).strip()
    timeout = int(getattr(settings, "IMPORT_LLM_TIMEOUT_SECONDS", 90))
    openrouter_key = str(getattr(settings, "OPENROUTER_API_KEY", "")).strip()
    nvidia_key = str(getattr(settings, "NVIDIA_API_KEY", "")).strip()
    deepseek_key = str(getattr(settings, "DEEPSEEK_API_KEY", "")).strip()
    if provider == "openrouter" and openrouter_key:
        return OpenRouterLLMClient(
            api_key=openrouter_key,
            model=model,
            timeout_seconds=timeout,
        )
    if provider == "nvidia" and nvidia_key:
        return NvidiaNIMLLMClient(
            api_key=nvidia_key,
            model=model,
            timeout_seconds=timeout,
        )
    if provider == "nvidia":
        return UnavailableLLMClient(
            "Ajoute NVIDIA_API_KEY dans .env pour activer l’analyse via NVIDIA NIM."
        )
    if provider == "deepseek" and deepseek_key:
        return DeepSeekLLMClient(
            api_key=deepseek_key,
            model=model,
            timeout_seconds=timeout,
        )
    if provider == "deepseek":
        return UnavailableLLMClient(
            "Ajoute DEEPSEEK_API_KEY dans .env pour activer l’analyse via l’API DeepSeek directe."
        )
    return UnavailableLLMClient()
