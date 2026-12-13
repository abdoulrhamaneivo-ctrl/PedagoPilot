from __future__ import annotations

import uuid
from typing import Any, ClassVar, TypeVar, cast

from django.db import models
from django.db.models import Q

AppendOnlyModel = TypeVar("AppendOnlyModel", bound=models.Model)


class AppendOnlyQuerySet(models.QuerySet[AppendOnlyModel]):
    """Reject common ORM mutation paths before PostgreSQL enforces the invariant."""

    def update(self, **kwargs: Any) -> int:
        raise TypeError("AuditLog is append-only; updates are prohibited")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise TypeError("AuditLog is append-only; deletes are prohibited")


class AppendOnlyManager(models.Manager[AppendOnlyModel]):
    def get_queryset(self) -> AppendOnlyQuerySet[AppendOnlyModel]:
        # Manager._hints is set by Django at runtime but isn't exposed by
        # django-stubs; retain those router hints when building our typed queryset.
        hints = cast(dict[str, Any], getattr(self, "_hints", {}))
        return cast(
            AppendOnlyQuerySet[AppendOnlyModel],
            AppendOnlyQuerySet(self.model, using=self._db, hints=hints),
        )


class AuditLog(models.Model):
    class ActorType(models.TextChoices):
        USER = "USER", "User"
        SYSTEM = "SYSTEM", "System"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Deliberately a UUID value rather than a FK: the accounts.User model is
    # introduced in EP-1, and deleting a user must never cascade into the audit log.
    actor_type = models.CharField(max_length=8, choices=ActorType.choices)
    actor_id = models.UUIDField(null=True, blank=True)

    action = models.CharField(max_length=100)
    entity = models.CharField(max_length=100)
    entity_id = models.UUIDField()
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    objects: ClassVar[AppendOnlyManager[AuditLog]] = cast(Any, AppendOnlyManager())

    class Meta:
        db_table = "audit_log"
        ordering = ("created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(actor_type="SYSTEM", actor_id__isnull=True)
                    | Q(actor_type="USER", actor_id__isnull=False)
                ),
                name="audit_actor_type_consistent",
            ),
        ]
        indexes = [
            models.Index(fields=("entity", "entity_id"), name="audit_entity_idx"),
            models.Index(fields=("actor_id", "created_at"), name="audit_actor_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.action}:{self.entity}:{self.entity_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise TypeError("AuditLog is append-only; updates are prohibited")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise TypeError("AuditLog is append-only; deletes are prohibited")


class ArchiveEntry(models.Model):
    """Append-only marker for a record moved into logical long-term archive."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    category = models.CharField(max_length=32)
    entity_id = models.UUIDField()
    archived_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    objects: ClassVar[AppendOnlyManager[ArchiveEntry]] = cast(Any, AppendOnlyManager())

    class Meta:
        db_table = "archive_entry"
        ordering = ("archived_at", "category", "entity_id")
        constraints = [
            models.UniqueConstraint(
                fields=("category", "entity_id"),
                name="archive_category_entity_uniq",
            ),
            models.CheckConstraint(
                condition=Q(
                    category__in=(
                        "alert",
                        "alert_email",
                        "account",
                        "academic_year",
                        "assistant_conversation",
                        "assistant_message",
                        "audit_log",
                        "calendar",
                        "class",
                        "declaration",
                        "declaration_lot",
                        "institution",
                        "import_document",
                        "module",
                        "module_alias",
                        "module_teacher",
                        "module_event",
                        "planning",
                        "planning_occurrence",
                        "planning_version",
                        "report",
                        "session_identity",
                        "study_track",
                        "teacher",
                        "assignment",
                    )
                ),
                name="archive_category_allowed",
            ),
        ]
        indexes = [
            models.Index(fields=("category", "archived_at"), name="archive_category_time_idx")
        ]

    def __str__(self) -> str:
        return f"{self.category}:{self.entity_id}"
