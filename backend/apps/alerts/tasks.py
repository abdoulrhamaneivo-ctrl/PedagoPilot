"""Celery tasks for periodic alert rules and durable email outbox delivery."""

from __future__ import annotations

from uuid import UUID

from celery import shared_task  # type: ignore[import-untyped]

from apps.alerts.services import (
    evaluer_alertes_periodiques,
    livrer_email_alerte,
    relancer_outbox_email,
)


@shared_task(name="alerts.deliver_alert_email", ignore_result=True)  # type: ignore[untyped-decorator]
def deliver_alert_email(delivery_id: str) -> bool:
    try:
        parsed = UUID(delivery_id)
    except (TypeError, ValueError):
        return False
    return livrer_email_alerte(parsed)


@shared_task(name="alerts.evaluate_periodic_rules", ignore_result=True)  # type: ignore[untyped-decorator]
def evaluate_periodic_rules() -> dict[str, int]:
    return evaluer_alertes_periodiques()


@shared_task(name="alerts.dispatch_email_outbox", ignore_result=True)  # type: ignore[untyped-decorator]
def dispatch_email_outbox() -> int:
    return relancer_outbox_email()
