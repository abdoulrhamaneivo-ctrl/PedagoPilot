"""Celery tasks for asynchronous report rendering and retention cleanup."""

from __future__ import annotations

from uuid import UUID

from celery import shared_task  # type: ignore[import-untyped]

from apps.reports.services import generer_rapport, purger_rapports_expires


@shared_task(name="reports.generate", ignore_result=True)  # type: ignore[untyped-decorator]
def generate_report(report_id: str) -> bool:
    try:
        parsed_id = UUID(report_id)
    except (TypeError, ValueError):
        return False
    return generer_rapport(parsed_id)


@shared_task(name="reports.purge_expired", ignore_result=True)  # type: ignore[untyped-decorator]
def purge_expired_reports() -> int:
    return purger_rapports_expires()
