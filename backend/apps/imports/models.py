"""Private, auditable source documents for timetable imports."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.common.managers import ScopedManager


class Horodatages(models.Model):
    """Common creation and update timestamps."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class ImportDocument(Horodatages):
    """A source PDF and its human-reviewed extraction lifecycle."""

    class Etat(models.TextChoices):
        UPLOADED = "UPLOADED", "Téléversé"
        ANALYSING = "ANALYSING", "Analyse en cours"
        ANALYSED = "ANALYSED", "Analysé"
        READY_FOR_REVIEW = "READY_FOR_REVIEW", "Prêt à vérifier"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Vérification requise"
        BLOCKED = "BLOCKED", "Bloqué"
        FAILED = "FAILED", "Échec relançable"
        CONFIRMED = "CONFIRMED", "Confirmé"
        DISCARDED = "DISCARDED", "Abandonné"

    class Identification(models.TextChoices):
        CERTAIN = "CERTAIN", "Certain"
        AMBIGU = "AMBIGU", "Ambigu"
        INCONNU = "INCONNU", "Inconnu ou contradictoire"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    importe_par = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="imports_documents",
    )
    classe_detectee = models.ForeignKey(
        "referentiel.Classe",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="imports_detectes",
    )
    classe_cible = models.ForeignKey(
        "referentiel.Classe",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="imports_cibles",
    )
    # This is a private storage key, never a URL. The corresponding storage
    # object is written once by the service and is kept outside the web root.
    fichier_chemin = models.CharField(max_length=512, editable=False, unique=True)
    sha256 = models.CharField(max_length=64, editable=False)
    etat = models.CharField(max_length=20, choices=Etat.choices, default=Etat.UPLOADED)
    resultat_json = models.JSONField(null=True, blank=True)
    # Human-selected entity IDs and corrections live separately from the
    # canonical model output so an LLM can never introduce database IDs.
    decisions_humaines_json = models.JSONField(default=dict, blank=True)
    identification = models.CharField(
        max_length=8,
        choices=Identification.choices,
        blank=True,
        default="",
    )
    score = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    anomalies_json = models.JSONField(default=list, blank=True)
    modele_llm = models.CharField(max_length=120, blank=True, default="")
    version_prompt = models.CharField(max_length=40, blank=True, default="")
    cout_estime = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    tentatives_analyse = models.PositiveSmallIntegerField(default=0)
    code_erreur = models.CharField(max_length=64, blank=True, default="")
    analyse_commencee_le = models.DateTimeField(null=True, blank=True)
    analyse_terminee_le = models.DateTimeField(null=True, blank=True)
    confirmee_le = models.DateTimeField(null=True, blank=True)
    abandonnee_le = models.DateTimeField(null=True, blank=True)

    objects: ScopedManager[ImportDocument] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "import_document"
        ordering = ("-created_at", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    etat__in=(
                        "UPLOADED",
                        "ANALYSING",
                        "ANALYSED",
                        "READY_FOR_REVIEW",
                        "NEEDS_REVIEW",
                        "BLOCKED",
                        "FAILED",
                        "CONFIRMED",
                        "DISCARDED",
                    )
                ),
                name="import_state_allowed",
            ),
            models.CheckConstraint(
                condition=Q(identification__in=("", "CERTAIN", "AMBIGU", "INCONNU")),
                name="import_identification_allowed",
            ),
            models.CheckConstraint(
                condition=Q(score__isnull=True) | Q(score__gte=0, score__lte=1),
                name="import_score_between_zero_one",
            ),
            models.CheckConstraint(
                condition=Q(cout_estime__isnull=True) | Q(cout_estime__gte=0),
                name="import_cost_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(tentatives_analyse__gte=0, tentatives_analyse__lte=3),
                name="import_attempts_limited",
            ),
            models.CheckConstraint(
                condition=Q(fichier_chemin__gt=""),
                name="import_private_storage_key_required",
            ),
            models.CheckConstraint(
                condition=Q(sha256__regex=r"^[a-f0-9]{64}$"),
                name="import_sha256_hex_valid",
            ),
            models.CheckConstraint(
                condition=~Q(
                    etat__in=(
                        "ANALYSED",
                        "READY_FOR_REVIEW",
                        "NEEDS_REVIEW",
                        "CONFIRMED",
                    )
                )
                | Q(resultat_json__isnull=False),
                name="import_analysed_result_required",
            ),
        ]
        indexes = [
            models.Index(fields=("etat", "created_at"), name="import_state_created_idx"),
            models.Index(fields=("classe_cible", "created_at"), name="import_target_created_idx"),
            models.Index(fields=("sha256",), name="import_sha256_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.pk}:{self.etat}"
