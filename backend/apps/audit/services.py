from __future__ import annotations

import uuid
from typing import Any

from django.db import transaction

from apps.audit.models import AuditLog


@transaction.atomic
def write_audit_entry(
    *,
    action: str,
    entity: str,
    entity_id: uuid.UUID,
    request_id: str,
    actor_id: uuid.UUID | None = None,
    actor_type: AuditLog.ActorType | str | None = None,
    before: dict[str, Any] | list[Any] | None = None,
    after: dict[str, Any] | list[Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Append one audit row in the caller's database transaction.

    Nested ``transaction.atomic`` blocks share the outer transaction, so callers
    should invoke this service inside the use-case transaction that performs the
    audited write. ``actor_type`` defaults to USER when an actor id is supplied,
    otherwise SYSTEM.
    """
    if actor_type is None:
        actor_type = AuditLog.ActorType.USER if actor_id is not None else AuditLog.ActorType.SYSTEM
    if actor_type == AuditLog.ActorType.USER and actor_id is None:
        raise ValueError("USER audit entries require actor_id")
    if actor_type == AuditLog.ActorType.SYSTEM and actor_id is not None:
        raise ValueError("SYSTEM audit entries cannot have actor_id")

    return AuditLog.objects.create(
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        entity=entity,
        entity_id=entity_id,
        before=before,
        after=after,
        ip=ip,
        request_id=request_id,
    )
