"""Append-only module-finishing events and their idempotency records."""

from __future__ import annotations

import uuid
from typing import cast

from django.conf import settings
from django.db import models
from django.db.models import Q, Value
from django.db.models.expressions import Expression
from django.db.models.functions import Length, Replace, Trim
from django.db.models.lookups import Exact, GreaterThan
from django.utils import timezone

from apps.common.managers import ScopedManager


def _non_blank_observation() -> Expression:
    """Build a portable check that rejects ASCII whitespace-only text."""
    normalized: str | Expression = "observation_ou_justification"
    for whitespace in (" ", "\t", "\n", "\r", "\f", "\v"):
        normalized = Replace(normalized, Value(whitespace), Value(""))
    return GreaterThan(Length(Trim(normalized)), Value(0))


class FinModule(models.Model):
    """Immutable user/system event that closes or reopens a module."""

    class Type(models.TextChoices):
        FIN_NORMALE = "FIN_NORMALE", "Fin normale"
        FIN_ANTICIPEE = "FIN_ANTICIPEE", "Fin anticipée"
        REOUVERTURE = "REOUVERTURE", "Réouverture manuelle"
        REOUVERTURE_AUTO = "REOUVERTURE_AUTO", "Réouverture automatique"

    class ActorType(models.TextChoices):
        USER = "USER", "Utilisateur"
        SYSTEME = "SYSTEME", "Système"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    module = models.ForeignKey(
        "referentiel.Module",
        on_delete=models.PROTECT,
        related_name="evenements_fin",
    )
    type = models.CharField(max_length=24, choices=Type.choices)
    observation_ou_justification = models.TextField(blank=True, default="")
    heures_effectuees_min = models.PositiveIntegerField()
    heures_restantes_min = models.PositiveIntegerField()
    acteur_type = models.CharField(max_length=8, choices=ActorType.choices)
    acteur = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="evenements_fin_module",
    )
    signature_hash = models.CharField(max_length=64, blank=True, default="")
    cle_idempotence = models.UUIDField(default=uuid.uuid4)
    le = models.DateTimeField(default=timezone.now)

    objects: ScopedManager[FinModule] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "fin_module"
        ordering = ("le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    type__in=("FIN_NORMALE", "FIN_ANTICIPEE", "REOUVERTURE", "REOUVERTURE_AUTO")
                ),
                name="fin_module_type_allowed",
            ),
            models.CheckConstraint(
                condition=Q(heures_effectuees_min__gte=0, heures_restantes_min__gte=0),
                name="fin_module_minutes_nonnegative",
            ),
            models.CheckConstraint(
                condition=(
                    Q(acteur_type="USER", acteur__isnull=False)
                    | Q(acteur_type="SYSTEME", acteur__isnull=True)
                ),
                name="fin_module_actor_consistent",
            ),
            models.CheckConstraint(
                condition=cast(
                    Q,
                    (
                        Q(
                            type="REOUVERTURE_AUTO",
                            acteur_type="SYSTEME",
                            signature_hash="",
                        )
                        | (
                            Q(
                                type__in=("FIN_NORMALE", "FIN_ANTICIPEE", "REOUVERTURE"),
                                acteur_type="USER",
                            )
                            & Exact(Length("signature_hash"), Value(64))
                        )
                    ),
                ),
                name="fin_module_signature_by_event_type",
            ),
            models.CheckConstraint(
                condition=(
                    Q(type="FIN_NORMALE", heures_restantes_min=0)
                    | (
                        Q(type="FIN_ANTICIPEE", heures_restantes_min__gt=0)
                        & _non_blank_observation()
                    )
                    | (Q(type="REOUVERTURE") & _non_blank_observation())
                    | Q(type="REOUVERTURE_AUTO", acteur_type="SYSTEME")
                ),
                name="fin_module_event_metadata_valid",
            ),
            models.UniqueConstraint(
                fields=("acteur", "cle_idempotence"),
                name="fin_module_actor_key_uniq",
            ),
            models.UniqueConstraint(
                fields=("cle_idempotence",),
                condition=Q(acteur__isnull=True),
                name="fin_module_system_key_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=("module", "le"), name="fin_module_module_time_idx"),
            models.Index(fields=("acteur", "le"), name="fin_module_actor_time_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.module_id}:{self.type}:{self.pk}"


class ExamenEvenement(models.Model):
    """Append-only history for an exam attached to a normally finished module.

    Exam scheduling and completion are deliberately kept out of timetable and
    declaration rows: those records are already signed/versioned and must not
    be rewritten to represent an assessment.
    """

    class Type(models.TextChoices):
        PROGRAMME = "PROGRAMME", "Examen programmé"
        REPROGRAMME = "REPROGRAMME", "Examen reprogrammé"
        COMPOSE = "COMPOSE", "Examen composé"
        ANNULE = "ANNULE", "Examen annulé"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    examen_id = models.UUIDField(default=uuid.uuid4, db_index=True)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="examens_evenements",
    )
    module = models.ForeignKey(
        "referentiel.Module",
        on_delete=models.PROTECT,
        related_name="examens_evenements",
    )
    type = models.CharField(max_length=12, choices=Type.choices)
    date = models.DateField()
    heure_debut = models.TimeField()
    heure_fin = models.TimeField()
    lieu = models.CharField(max_length=120, blank=True, default="")
    motif = models.CharField(max_length=500, blank=True, default="")
    acteur = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="examens_evenements_crees",
    )
    signature_hash = models.CharField(max_length=64)
    cle_idempotence = models.UUIDField()
    le = models.DateTimeField(default=timezone.now, editable=False)

    objects: ScopedManager[ExamenEvenement] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "examen_evenement"
        ordering = ("le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(type__in=("PROGRAMME", "REPROGRAMME", "COMPOSE", "ANNULE")),
                name="exam_event_type_allowed",
            ),
            models.CheckConstraint(
                condition=Q(heure_fin__gt=models.F("heure_debut")),
                name="exam_event_time_range_valid",
            ),
            models.CheckConstraint(
                condition=Q(signature_hash__regex=r"^[0-9a-f]{64}$"),
                name="exam_event_signature_valid",
            ),
            models.UniqueConstraint(
                fields=("acteur", "cle_idempotence"),
                name="exam_event_actor_key_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("classe", "date", "heure_debut"), name="exam_event_class_date_idx"
            ),
            models.Index(fields=("examen_id", "le"), name="exam_event_exam_time_idx"),
            models.Index(fields=("module", "le"), name="exam_event_module_time_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.classe_id}:{self.module_id}:{self.type}:{self.examen_id}"
