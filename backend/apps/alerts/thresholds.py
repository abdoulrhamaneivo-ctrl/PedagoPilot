"""Admin-only persisted threshold overrides for alert and dashboard rules."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.alerts.models import AlerteSeuils
from apps.audit.services import write_audit_entry

_SETTING_TO_FIELD = {
    "DASHBOARD_DELAY_THRESHOLD_MINUTES": "ecart_progression_minutes",
    "DASHBOARD_UNREPORTED_AFTER_HOURS": "sans_declaration_heures",
    "ALERT_REPORT_NO_MAKEUP_AFTER_DAYS": "report_sans_rattrapage_jours",
}


def get_alert_thresholds() -> dict[str, int]:
    """Read persisted overrides, falling back to approved configured defaults."""
    row = AlerteSeuils.objects.filter(pk="global").first()
    if row is None:
        return {
            "ecart_progression_minutes": int(settings.DASHBOARD_DELAY_THRESHOLD_MINUTES),
            "sans_declaration_heures": int(settings.DASHBOARD_UNREPORTED_AFTER_HOURS),
            "report_sans_rattrapage_jours": int(settings.ALERT_REPORT_NO_MAKEUP_AFTER_DAYS),
        }
    return {
        "ecart_progression_minutes": row.ecart_progression_minutes,
        "sans_declaration_heures": row.sans_declaration_heures,
        "report_sans_rattrapage_jours": row.report_sans_rattrapage_jours,
    }


@transaction.atomic
def update_alert_thresholds(
    *,
    actor: Utilisateur,
    changes: dict[str, Any],
    request_id: str,
    ip: str | None,
) -> dict[str, int]:
    """Persist Admin-only validated threshold changes and audit the transition."""
    if not actor.is_active or actor.role != Utilisateur.Role.ADMIN_PLATEFORME:
        raise PolicyViolation("Only an active platform administrator may change alert thresholds.")
    if not changes or set(changes) - set(_SETTING_TO_FIELD):
        raise ValueError("At least one supported alert threshold must be supplied.")
    updates: dict[str, int] = {}
    for external_name, internal_name in _SETTING_TO_FIELD.items():
        if external_name not in changes:
            continue
        value = changes[external_name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{external_name} must be a positive integer.")
        maximum = 10080 if external_name != "ALERT_REPORT_NO_MAKEUP_AFTER_DAYS" else 3650
        if value > maximum:
            raise ValueError(f"{external_name} is above its supported maximum.")
        updates[internal_name] = value

    current = get_alert_thresholds()
    defaults = {
        "ecart_progression_minutes": int(settings.DASHBOARD_DELAY_THRESHOLD_MINUTES),
        "sans_declaration_heures": int(settings.DASHBOARD_UNREPORTED_AFTER_HOURS),
        "report_sans_rattrapage_jours": int(settings.ALERT_REPORT_NO_MAKEUP_AFTER_DAYS),
    }
    row, _created = AlerteSeuils.objects.select_for_update().get_or_create(
        pk="global",
        defaults={
            **defaults,
            "modifie_par": actor,
        },
    )
    before = current
    for field, value in updates.items():
        setattr(row, field, value)
    row.modifie_par = actor
    row.modifie_le = timezone.now()
    row.save()
    after = {
        "ecart_progression_minutes": row.ecart_progression_minutes,
        "sans_declaration_heures": row.sans_declaration_heures,
        "report_sans_rattrapage_jours": row.report_sans_rattrapage_jours,
    }
    write_audit_entry(
        action="ALERT_THRESHOLDS_UPDATED",
        entity="alerte_seuils",
        entity_id=uuid.uuid5(uuid.NAMESPACE_URL, "pedago-pilot/alert-thresholds/global"),
        actor_id=actor.pk,
        request_id=request_id,
        ip=ip,
        before=before,
        after=after,
    )
    return after
