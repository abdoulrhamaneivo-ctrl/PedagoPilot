"""Durable report requests and private export state."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.common.managers import ScopedManager


class Rapport(models.Model):
    """A report request and its generated private artifact.

    ``fichier_cle`` is an application-generated key below the configured private
    report root. It is never a client-provided path or a public URL. The
    ``classes_scope`` relation records every class covered by the generated
    artifact so a service can re-check the creator's current scope before each
    download.
    """

    class Type(models.TextChoices):
        BILAN_HEBDOMADAIRE = "BILAN_HEBDOMADAIRE", "Bilan hebdomadaire"
        BILAN_PERIODE = "BILAN_PERIODE", "Bilan de période"
        FICHE_MODULE = "FICHE_MODULE", "Fiche module"
        RAPPORT_ENSEIGNANT = "RAPPORT_ENSEIGNANT", "Rapport enseignant"
        HEURES_NON_DISPENSEES = "HEURES_NON_DISPENSEES", "Heures non dispensées"
        JOURNAL_DECLARATIONS = "JOURNAL_DECLARATIONS", "Journal des déclarations signées"
        COMPARAISON = "COMPARAISON", "Comparaison de semaines ou versions"

    class Format(models.TextChoices):
        PDF = "PDF", "PDF"
        XLSX = "XLSX", "XLSX"
        CSV = "CSV", "CSV"

    class Etat(models.TextChoices):
        EN_ATTENTE = "EN_ATTENTE", "En attente"
        EN_COURS = "EN_COURS", "En cours"
        TERMINE = "TERMINE", "Terminé"
        ECHEC = "ECHEC", "Échec"
        EXPIRE = "EXPIRE", "Expiré"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    genere_par = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rapports_generes",
    )
    classes_scope = models.ManyToManyField(
        "referentiel.Classe",
        related_name="rapports_scope",
        blank=True,
    )
    type = models.CharField(max_length=32, choices=Type.choices)
    format = models.CharField(max_length=8, choices=Format.choices)
    etat = models.CharField(max_length=12, choices=Etat.choices, default=Etat.EN_ATTENTE)
    # Only validated, allowlisted filter/report parameters belong here. The API
    # layer owns that validation; the DB also rejects non-object JSON values.
    parametres = models.JSONField(default=dict)
    cle_idempotence = models.UUIDField()
    hash_requete = models.CharField(max_length=64)
    # A generated opaque object key, e.g. "<uuid>.pdf"; never a filesystem path.
    fichier_cle = models.CharField(max_length=96, blank=True, default="")
    nombre_lignes = models.PositiveIntegerField(default=0)
    code_erreur = models.CharField(max_length=40, blank=True, default="")
    cree_le = models.DateTimeField(default=timezone.now, editable=False)
    modifie_le = models.DateTimeField(auto_now=True)
    genere_le = models.DateTimeField(null=True, blank=True)
    expire_le = models.DateTimeField(null=True, blank=True)

    objects: ScopedManager[Rapport] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "rapport"
        ordering = ("-cree_le", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    type__in=(
                        "BILAN_HEBDOMADAIRE",
                        "BILAN_PERIODE",
                        "FICHE_MODULE",
                        "RAPPORT_ENSEIGNANT",
                        "HEURES_NON_DISPENSEES",
                        "JOURNAL_DECLARATIONS",
                        "COMPARAISON",
                    )
                ),
                name="rapport_type_allowed",
            ),
            models.CheckConstraint(
                condition=Q(format__in=("PDF", "XLSX", "CSV")),
                name="rapport_format_allowed",
            ),
            models.CheckConstraint(
                condition=Q(etat__in=("EN_ATTENTE", "EN_COURS", "TERMINE", "ECHEC", "EXPIRE")),
                name="rapport_state_allowed",
            ),
            models.CheckConstraint(
                condition=Q(fichier_cle="")
                | Q(fichier_cle__regex=r"^[0-9a-f-]{36}\.(pdf|xlsx|csv)$"),
                name="rapport_file_key_safe",
            ),
            models.CheckConstraint(
                condition=Q(hash_requete__regex=r"^[0-9a-f]{64}$"),
                name="rapport_request_hash_valid",
            ),
            models.CheckConstraint(
                condition=Q(code_erreur="") | Q(code_erreur__regex=r"^[A-Z][A-Z0-9_]{0,39}$"),
                name="rapport_error_code_safe",
            ),
            models.CheckConstraint(
                condition=Q(parametres__isnull=False),
                name="rapport_parameters_present",
            ),
            models.CheckConstraint(
                condition=Q(genere_le__isnull=True) | Q(genere_le__gte=models.F("cree_le")),
                name="rapport_generated_after_creation",
            ),
            models.CheckConstraint(
                condition=Q(expire_le__isnull=True)
                | Q(genere_le__isnull=False, expire_le__gt=models.F("genere_le")),
                name="rapport_expiry_after_generation",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        etat="TERMINE",
                        fichier_cle__gt="",
                        genere_le__isnull=False,
                        code_erreur="",
                    )
                    | Q(
                        etat__in=("EN_ATTENTE", "EN_COURS"),
                        fichier_cle="",
                        genere_le__isnull=True,
                        expire_le__isnull=True,
                        code_erreur="",
                    )
                    | Q(
                        etat="ECHEC",
                        fichier_cle="",
                        genere_le__isnull=True,
                        expire_le__isnull=True,
                        code_erreur__gt="",
                    )
                    | Q(
                        etat="EXPIRE",
                        fichier_cle="",
                        genere_le__isnull=False,
                        expire_le__isnull=False,
                        code_erreur="",
                    )
                ),
                name="rapport_generated_artifact_consistent",
            ),
            models.UniqueConstraint(
                fields=("genere_par", "cle_idempotence"),
                name="rapport_creator_idempotency_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=("genere_par", "-cree_le"), name="rapport_creator_time_idx"),
            models.Index(fields=("etat", "cree_le"), name="rapport_state_time_idx"),
            models.Index(fields=("expire_le",), name="rapport_expiry_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.type}:{self.etat}:{self.pk}"
