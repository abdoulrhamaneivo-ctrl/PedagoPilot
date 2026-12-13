"""Asynchronous PDF import execution."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from celery import shared_task  # type: ignore[import-untyped]

from apps.imports.services import ImportRetryableError, analyser_import


# Celery's decorator package does not ship typing metadata.
@shared_task(  # type: ignore[untyped-decorator]
    bind=True,
    name="apps.imports.analyze_import",
    autoretry_for=(ImportRetryableError,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=2,
)
def analyze_import_task(self: Any, import_id: str) -> None:
    """Analyze one import; the only serialized task argument is its UUID."""
    del self
    try:
        parsed_id = UUID(import_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("import_id must be a UUID.") from exc
    analyser_import(parsed_id)
