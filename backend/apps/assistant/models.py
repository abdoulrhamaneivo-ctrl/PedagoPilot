"""Private, owner-scoped assistant conversations and their append-only history."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.common.managers import ScopedManager


class Conversation(models.Model):
    """A web assistant conversation owned by one authenticated user."""

    class Canal(models.TextChoices):
        WEB = "WEB", "Application web"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="conversations_assistant",
    )
    classes_scope = models.ManyToManyField(
        "referentiel.Classe",
        related_name="conversations_assistant_scope",
        blank=True,
    )
    canal = models.CharField(max_length=8, choices=Canal.choices, default=Canal.WEB)
    cree_le = models.DateTimeField(default=timezone.now, editable=False)
    modifie_le = models.DateTimeField(auto_now=True)
    # D8 remains open. The nullable field supports a future approved retention
    # policy; no default expiry is inferred here.
    expire_le = models.DateTimeField(null=True, blank=True)

    objects: ScopedManager[Conversation] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "conversation_ia"
        ordering = ("-modifie_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(canal="WEB"),
                name="assistant_conversation_channel_web",
            ),
            models.CheckConstraint(
                condition=Q(expire_le__isnull=True) | Q(expire_le__gt=F("cree_le")),
                name="assistant_conversation_expiry_after_creation",
            ),
        ]
        indexes = [
            models.Index(
                fields=("utilisateur", "-modifie_le"),
                name="assistant_conv_owner_time_idx",
            ),
            models.Index(fields=("expire_le",), name="assistant_conv_expiry_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.canal}:{self.pk}"


class MessageIA(models.Model):
    """One user, assistant, or tool-result entry in conversation order."""

    class Role(models.TextChoices):
        USER = "USER", "Utilisateur"
        ASSISTANT = "ASSISTANT", "Assistant"
        TOOL = "TOOL", "Résultat d’outil"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    ordre = models.PositiveIntegerField()
    cle_idempotence = models.UUIDField(null=True, blank=True)
    role = models.CharField(max_length=12, choices=Role.choices)
    contenu = models.TextField()
    # Assistant function calls are kept as structured trace data. The service
    # layer bounds its size and only writes allowlisted tool names/arguments.
    outils_appeles = models.JSONField(default=list, blank=True)
    outil = models.CharField(max_length=64, blank=True, default="")
    tokens_entree = models.PositiveIntegerField(null=True, blank=True)
    tokens_sortie = models.PositiveIntegerField(null=True, blank=True)
    modele = models.CharField(max_length=80, blank=True, default="")
    version_prompt = models.CharField(max_length=32, blank=True, default="")
    request_id = models.CharField(max_length=128, blank=True, default="")
    cree_le = models.DateTimeField(default=timezone.now, editable=False)

    objects: ScopedManager[MessageIA] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "message_ia"
        ordering = ("conversation_id", "ordre", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=("USER", "ASSISTANT", "TOOL")),
                name="assistant_message_role_allowed",
            ),
            models.CheckConstraint(
                condition=(
                    Q(role="TOOL", outil__gt="") | (Q(role__in=("USER", "ASSISTANT")) & Q(outil=""))
                ),
                name="assistant_message_tool_matches_role",
            ),
            models.CheckConstraint(
                condition=Q(ordre__gte=1),
                name="assistant_message_order_positive",
            ),
            models.UniqueConstraint(
                fields=("conversation", "ordre"),
                name="assistant_message_conversation_order_uniq",
            ),
            models.UniqueConstraint(
                fields=("conversation", "cle_idempotence"),
                condition=Q(role="USER", cle_idempotence__isnull=False),
                name="assistant_msg_user_idem_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("conversation", "cree_le", "id"),
                name="assistant_msg_time_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.role}:{self.conversation_id}:{self.ordre}"
