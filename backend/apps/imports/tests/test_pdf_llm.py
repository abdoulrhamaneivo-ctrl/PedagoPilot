from __future__ import annotations

import json
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.test import override_settings

from apps.imports.domain import validate_canonical_result
from apps.imports.llm import (
    PROMPT_VERSION,
    LLMResult,
    OpenRouterLLMClient,
    ProviderNotConfigured,
    UnavailableLLMClient,
    get_llm_client,
)
from apps.imports.pdf import PdfInspectionError, inspect_pdf


def _minimal_pdf(*, pages: int = 1) -> bytes:
    """Build a tiny valid PDF with one labelled timetable-like cell per page."""
    objects: list[bytes] = []
    page_ids = [3 + index * 2 for index in range(pages)]
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects.append(b"<</Type /Catalog /Pages 2 0 R>>")
    objects.append(f"<</Type /Pages /Kids [{kids}] /Count {pages}>>".encode())
    for index, page_id in enumerate(page_ids):
        content_id = page_id + 1
        objects.append(
            (
                f"<</Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources <</Font <</F1 {3 + pages * 2} 0 R>>>> "
                f"/Contents {content_id} 0 R>>"
            ).encode()
        )
        label = f"MONDAY COURSE {index + 1}".encode()
        stream = b"BT /F1 12 Tf 72 720 Td (" + label + b") Tj ET\n"
        objects.append(
            b"<</Length " + str(len(stream)).encode() + b">>\nstream\n" + stream + b"endstream"
        )
    objects.append(b"<</Type /Font /Subtype /Type1 /BaseFont /Helvetica>>")

    output = BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets = [0]
    for object_id, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(f"{object_id} 0 obj\n".encode())
        output.write(body)
        output.write(b"\nendobj\n")
    xref_offset = output.tell()
    output.write(f"xref\n0 {len(objects) + 1}\n".encode())
    output.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(
        (
            f"trailer\n<</Size {len(objects) + 1} /Root 1 0 R>>\nstartxref\n{xref_offset}\n%%EOF\n"
        ).encode()
    )
    return output.getvalue()


def test_inspect_pdf_extracts_text_positions_and_renders_page() -> None:
    document = inspect_pdf(_minimal_pdf())

    assert document.page_count == 1
    assert document.has_text_layer is True
    assert "MONDAY COURSE 1" in document.extracted_text_by_page[0]
    assert document.positioned_words_by_page[0]
    assert len(document.positioned_words_by_page[0][0]) == 5
    assert document.page_images[0].startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize(
    ("data", "expected_code"),
    [
        (b"", "INVALID_PDF"),
        (b"<html>%PDF-1.4</html>", "INVALID_PDF"),
        (_minimal_pdf(pages=4), "PDF_PAGE_COUNT_INVALID"),
        (b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024), "PDF_TOO_LARGE"),
    ],
)
def test_inspect_pdf_rejects_invalid_inputs(data: bytes, expected_code: str) -> None:
    with pytest.raises(PdfInspectionError) as exc_info:
        inspect_pdf(data)

    assert exc_info.value.code == expected_code


def test_inspect_pdf_requires_bytes() -> None:
    with pytest.raises(PdfInspectionError, match="PDF bytes"):
        inspect_pdf("not bytes")  # type: ignore[arg-type]


@override_settings(IMPORT_LLM_PROVIDER="disabled")
def test_default_client_fails_closed_without_an_approved_provider() -> None:
    document = inspect_pdf(_minimal_pdf())
    client = get_llm_client()

    assert isinstance(client, UnavailableLLMClient)
    with pytest.raises(ProviderNotConfigured):
        client.extract(document)


def test_openrouter_client_sends_page_images_and_parses_json_without_a_live_call() -> None:
    document = inspect_pdf(_minimal_pdf())
    proposed_payload = {"schema_version": "1.0", "header": {"semester": 5}}
    provider_response = json.dumps(
        {
            "model": "deepseek/deepseek-v4.1-flash-1017",
            "choices": [{"message": {"content": json.dumps(proposed_payload)}}],
            "usage": {"prompt_tokens": 123, "completion_tokens": 45, "cost": "0.002"},
        }
    ).encode()

    class FakeResponse:
        status = 200
        headers: dict[str, str] = {}

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return provider_response

    with patch(
        "apps.imports.llm.open_provider_request", return_value=FakeResponse()
    ) as request_call:
        result = OpenRouterLLMClient(
            api_key="test-key-not-sent-to-the-test-provider",
            model="deepseek/deepseek-v4.1-flash-1017",
        ).extract(document)

    assert result.payload == proposed_payload
    assert result.model == "deepseek/deepseek-v4.1-flash-1017"
    assert result.input_tokens == 123
    assert result.output_tokens == 45
    assert result.estimated_cost == Decimal("0.002")
    request = request_call.call_args.args[0]
    sent_body = json.loads(request.data)
    user_content = sent_body["messages"][1]["content"]
    assert any(item.get("type") == "image_url" for item in user_content)


def test_llm_result_carries_only_proposal_and_optional_usage_metadata() -> None:
    result = LLMResult(
        payload={"schema_version": "1.0", "cells": []},
        model=None,
        duration_ms=23,
        input_tokens=10,
        output_tokens=2,
    )

    assert result.prompt_version == PROMPT_VERSION
    assert result.model is None
    assert result.duration_ms == 23
    assert result.input_tokens == 10
    assert result.output_tokens == 2


def test_versioned_prompt_example_matches_the_domain_canonical_schema() -> None:
    prompt_path = Path(__file__).resolve().parents[3] / "ai/prompts/import_extraction_v1.md"
    prompt = prompt_path.read_text(encoding="utf-8")
    before, fenced_json = prompt.split("```json", maxsplit=1)
    del before
    example_json, _after = fenced_json.split("```", maxsplit=1)
    payload = json.loads(example_json)

    validated = validate_canonical_result(payload, expected_sha256="a" * 64)

    assert validated == payload
