"""Pure rules for alert recipients, channels, stable keys, and due times."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta, tzinfo

from apps.alerts.models import Alerte

EMAIL_ALERT_TYPES = frozenset(
    {
        Alerte.Type.IMPORT_A_VERIFIER,
        Alerte.Type.IMPORT_BLOQUE,
        Alerte.Type.NOUVELLE_SEMAINE,
        Alerte.Type.REVISION_A_VALIDER,
        Alerte.Type.SEANCES_JOUR_NON_DECLAREES,
        Alerte.Type.FIN_MODULE_A_SIGNALER,
    }
)


def requires_email(type_alerte: str) -> bool:
    """Whether the specification requests an email channel for this event."""
    return type_alerte in EMAIL_ALERT_TYPES


def stable_deduplication_key(*parts: object) -> str:
    """Build a bounded stable key without storing free text from the source."""
    canonical = ":".join(str(part) for part in parts)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    prefix = str(parts[0])[:32] if parts else "ALERTE"
    return f"{prefix}:{digest}"


def aware_session_end(session_date: date, end_time: time, business_zone: tzinfo) -> datetime:
    """Create an aware local session end from explicit schedule fields."""
    return datetime.combine(session_date, end_time, tzinfo=business_zone)


def is_due_after(end: datetime, *, now: datetime, delay: timedelta) -> bool:
    """Return whether an explicitly delayed deadline has been exceeded."""
    return end + delay < now


def monday_for(day: date) -> date:
    """Return the Monday anchor for a local calendar date, without ISO week IDs."""
    return day - timedelta(days=day.weekday())
