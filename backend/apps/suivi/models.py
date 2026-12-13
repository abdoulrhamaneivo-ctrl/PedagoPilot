"""Append-only signed daily declarations and their idempotent signing batches."""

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


def _non_blank_text_expression(field_name: str) -> Expression:
    """Build a portable DB check that rejects ASCII whitespace-only text."""
    normalized: str | Expression = field_name
    for whitespace in (" ", "\t", "\n", "\r", "\f", "\v"):
        normalized = Replace(normalized, Value(whitespace), Value(""))
    return GreaterThan(Length(Trim(normalized)), Value(0))


class SuiviHorodatages(models.Model):
    """Common timestamps for follow-up records."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class DeclarationLot(SuiviHorodatages):
    """One authenticated, idempotent signing action for a class and local day."""

    class MethodeAuth(models.TextChoices):
        MOT_DE_PASSE = "MOT_DE_PASSE", "Mot de passe"
        OTP = "OTP", "Code OTP"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="declarations_lots",
    )
    date = models.DateField()
    delegue = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="declarations_lots_signes",
    )
    signe_le = models.DateTimeField(default=timezone.now)
    methode_auth = models.CharField(max_length=16, choices=MethodeAuth.choices)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=512, blank=True, default="")
    cle_idempotence = models.UUIDField()
    contenu_hash = models.CharField(max_length=64)
    # A one-way reference only; never persist the session key or reauthentication token.
    session_reference_hash = models.CharField(max_length=64, blank=True, default="")

    objects: ScopedManager[DeclarationLot] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "declaration_lot"
        ordering = ("-signe_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("delegue", "cle_idempotence"),
                name="declaration_lot_actor_key_uniq",
            ),
            models.CheckConstraint(
                condition=Exact(Length("contenu_hash"), Value(64)),
                name="declaration_lot_content_hash_length",
            ),
            models.CheckConstraint(
                condition=Q(session_reference_hash="")
                | Q(Exact(Length("session_reference_hash"), Value(64))),
                name="declaration_lot_session_hash_length",
            ),
        ]
        indexes = [
            models.Index(fields=("classe", "date"), name="decl_lot_class_date_idx"),
            models.Index(fields=("delegue", "signe_le"), name="decl_lot_actor_signed_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.classe_id}:{self.date}:{self.pk}"


class Declaration(SuiviHorodatages):
    """Immutable signed status for one stable session identity."""

    class Statut(models.TextChoices):
        EFFECTUE = "EFFECTUE", "Effectué"
        NON_EFFECTUE = "NON_EFFECTUE", "Non effectué"
        ANNULE = "ANNULE", "Annulé"
        REPORTE = "REPORTE", "Reporté"
        PARTIEL = "PARTIEL", "Partiellement effectué"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seance = models.ForeignKey(
        "planning.Seance",
        on_delete=models.PROTECT,
        related_name="declarations",
    )
    lot = models.ForeignKey(
        DeclarationLot,
        on_delete=models.PROTECT,
        related_name="declarations",
    )
    statut = models.CharField(max_length=16, choices=Statut.choices)
    observation = models.TextField(blank=True, default="")
    date_report = models.DateField(null=True, blank=True)
    heure_debut_report = models.TimeField(null=True, blank=True)
    heure_fin_report = models.TimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    est_courante = models.BooleanField(default=True)
    tardive = models.BooleanField(default=False)
    rectifie_declaration = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rectifications",
    )
    motif_rectification = models.TextField(blank=True, default="")
    declare_par = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="declarations_signees",
    )
    declare_le = models.DateTimeField(default=timezone.now)
    signature_payload = models.JSONField(default=dict)
    signature_hash = models.CharField(max_length=64)
    signature_schema_version = models.CharField(max_length=24, default="v1")

    objects: ScopedManager[Declaration] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "declaration"
        ordering = ("declare_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("lot", "seance"),
                name="declaration_lot_session_uniq",
            ),
            models.UniqueConstraint(
                fields=("seance",),
                condition=Q(est_courante=True),
                name="declaration_one_current_per_session_uniq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="declaration_version_positive",
            ),
            models.CheckConstraint(
                condition=Q(
                    statut__in=("EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
                ),
                name="declaration_status_allowed",
            ),
            models.CheckConstraint(
                condition=cast(
                    Q,
                    Q(statut__in=("EFFECTUE", "NON_EFFECTUE"))
                    | (
                        Q(statut__in=("ANNULE", "REPORTE", "PARTIEL"))
                        & _non_blank_text_expression("observation")
                    ),
                ),
                name="declaration_observation_required",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        statut="REPORTE",
                        date_report__isnull=True,
                        heure_debut_report__isnull=True,
                        heure_fin_report__isnull=True,
                    )
                    | Q(
                        statut="REPORTE",
                        date_report__isnull=False,
                        heure_debut_report__isnull=False,
                        heure_fin_report__isnull=False,
                        heure_fin_report__gt=models.F("heure_debut_report"),
                    )
                    | Q(
                        statut__in=("EFFECTUE", "NON_EFFECTUE", "ANNULE", "PARTIEL"),
                        date_report__isnull=True,
                        heure_debut_report__isnull=True,
                        heure_fin_report__isnull=True,
                    )
                ),
                name="declaration_report_fields_match_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(heure_debut_report__isnull=True, heure_fin_report__isnull=True)
                    | Q(
                        heure_debut_report__isnull=False,
                        heure_fin_report__isnull=False,
                        heure_fin_report__gt=models.F("heure_debut_report"),
                    )
                ),
                name="declaration_report_slot_valid",
            ),
            models.CheckConstraint(
                condition=cast(
                    Q,
                    Q(
                        rectifie_declaration__isnull=True,
                        version=1,
                        motif_rectification="",
                    )
                    | (
                        Q(rectifie_declaration__isnull=False)
                        & _non_blank_text_expression("motif_rectification")
                    ),
                ),
                name="declaration_rectification_metadata_valid",
            ),
            models.CheckConstraint(
                condition=Exact(Length("signature_hash"), Value(64)),
                name="declaration_signature_hash_length",
            ),
            models.CheckConstraint(
                condition=Q(signature_schema_version__gt=""),
                name="declaration_signature_schema_required",
            ),
        ]
        indexes = [
            models.Index(fields=("seance", "-declare_le"), name="declaration_session_time_idx"),
            models.Index(fields=("declare_par", "-declare_le"), name="declaration_actor_time_idx"),
            models.Index(fields=("statut", "est_courante"), name="declaration_status_current_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.seance_id}:{self.version}:{self.statut}"


class AppendOnlyQuerySet(models.QuerySet[models.Model]):
    """Reject ordinary ORM edits to administrative backfill evidence."""

    def update(self, **kwargs: object) -> int:
        del kwargs
        raise TypeError("Administrative backfill records are append-only.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise TypeError("Administrative backfill records are append-only.")

    def supersede_current(self) -> int:
        """Allow only the current marker transition used by a linked correction."""
        return super().update(est_courante=False, updated_at=timezone.now())


class AppendOnlyScopedManager(ScopedManager.from_queryset(AppendOnlyQuerySet)):
    use_in_migrations = True


class AppendOnlyManager(models.Manager.from_queryset(AppendOnlyQuerySet)):
    use_in_migrations = True


class RattrapageLot(SuiviHorodatages):
    """One audited, idempotent administrative batch of historical session data."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="rattrapages_administratifs",
    )
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rattrapages_administratifs_crees",
    )
    cree_le = models.DateTimeField(default=timezone.now)
    motif = models.CharField(max_length=1000)
    cle_idempotence = models.UUIDField()
    contenu_hash = models.CharField(max_length=64)

    objects: ScopedManager[RattrapageLot] = AppendOnlyScopedManager()  # type: ignore[assignment]
    unscoped = AppendOnlyManager()

    class Meta:
        db_table = "rattrapage_lot"
        ordering = ("-cree_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("cree_par", "cle_idempotence"),
                name="rattrapage_lot_actor_key_uniq",
            ),
            models.CheckConstraint(
                condition=Exact(Length("contenu_hash"), Value(64)),
                name="rattrapage_lot_hash_length",
            ),
            models.CheckConstraint(
                condition=_non_blank_text_expression("motif"),
                name="rattrapage_lot_reason_required",
            ),
        ]
        indexes = [models.Index(fields=("classe", "cree_le"), name="rattrapage_lot_class_time_idx")]

    def __str__(self) -> str:
        return f"{self.classe_id}:{self.cree_le:%Y-%m-%d}:{self.pk}"

    def save(self, *args: object, **kwargs: object) -> None:
        if not self._state.adding:
            raise TypeError("Administrative backfill batches are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        del args, kwargs
        raise TypeError("Administrative backfill batches are append-only.")

class RattrapageAdministratif(SuiviHorodatages):
    """Append-only status evidence entered by a platform administrator for a past session.

    This is intentionally separate from ``Declaration``: it is not a delegate
    signature and is always attributed to the administrator and their stated
    source/reason.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lot = models.ForeignKey(
        RattrapageLot,
        on_delete=models.PROTECT,
        related_name="rattrapages",
    )
    seance = models.ForeignKey(
        "planning.Seance",
        on_delete=models.PROTECT,
        related_name="rattrapages_administratifs",
    )
    statut = models.CharField(max_length=16, choices=Declaration.Statut.choices)
    observation = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=1)
    est_courante = models.BooleanField(default=True)
    rectifie_rattrapage = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rectifications",
    )
    motif_rectification = models.CharField(max_length=1000, blank=True, default="")

    objects: ScopedManager[RattrapageAdministratif] = AppendOnlyScopedManager()  # type: ignore[assignment]
    unscoped = AppendOnlyManager()

    class Meta:
        db_table = "rattrapage_administratif"
        ordering = ("lot__cree_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(fields=("lot", "seance"), name="rattrapage_lot_session_uniq"),
            models.UniqueConstraint(
                fields=("seance",),
                condition=Q(est_courante=True),
                name="rattrapage_one_current_per_session_uniq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="rattrapage_version_positive",
            ),
            models.CheckConstraint(
                condition=Q(
                    statut__in=("EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
                ),
                name="rattrapage_status_allowed",
            ),
            models.CheckConstraint(
                condition=cast(
                    Q,
                    Q(statut__in=("EFFECTUE", "NON_EFFECTUE"))
                    | (
                        Q(statut__in=("ANNULE", "REPORTE", "PARTIEL"))
                        & _non_blank_text_expression("observation")
                    ),
                ),
                name="rattrapage_observation_required",
            ),
            models.CheckConstraint(
                condition=cast(
                    Q,
                    Q(
                        rectifie_rattrapage__isnull=True,
                        version=1,
                        motif_rectification="",
                    )
                    | (
                        Q(rectifie_rattrapage__isnull=False)
                        & _non_blank_text_expression("motif_rectification")
                    ),
                ),
                name="rattrapage_rectification_metadata_valid",
            ),
        ]
        indexes = [
            models.Index(fields=("seance", "version"), name="rattrapage_session_version_idx")
        ]

    def __str__(self) -> str:
        return f"{self.seance_id}:{self.statut}:{self.pk}"

    def save(self, *args: object, **kwargs: object) -> None:
        if not self._state.adding:
            raise TypeError("Administrative backfill records are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        del args, kwargs
        raise TypeError("Administrative backfill records are append-only.")

