"""Versioned weekly timetables and stable session identities."""

from __future__ import annotations

import uuid

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.expressions import CombinedExpression, Func

from apps.common.managers import ScopedManager


class Horodatages(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class ProgrammationHebdo(Horodatages):
    """A class/week key whose versions preserve every published schedule."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="programmations_hebdo",
    )
    annee_academique = models.ForeignKey(
        "referentiel.AnneeAcademique",
        on_delete=models.PROTECT,
        related_name="programmations_hebdo",
    )
    numero_semaine = models.PositiveSmallIntegerField()
    date_debut = models.DateField()
    date_fin = models.DateField()
    version_courante = models.ForeignKey(
        "planning.ProgrammationVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="programmations_courantes",
    )

    objects: ScopedManager[ProgrammationHebdo] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "programmation_hebdo"
        ordering = ("classe_id", "annee_academique_id", "numero_semaine", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("classe", "annee_academique", "numero_semaine"),
                name="programmation_week_class_year_uniq",
            ),
            models.CheckConstraint(
                condition=Q(numero_semaine__gte=1, numero_semaine__lte=53),
                name="programmation_week_number_valid",
            ),
            models.CheckConstraint(
                condition=Q(date_fin__gte=F("date_debut")),
                name="programmation_date_range_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("classe", "date_debut"),
                name="planning_week_class_start_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.classe_id}:{self.annee_academique_id}:S{self.numero_semaine}"


class ProgrammationVersion(Horodatages):
    """An immutable schedule snapshot with a controlled lifecycle state."""

    class Statut(models.TextChoices):
        BROUILLON = "BROUILLON", "Brouillon"
        A_VALIDER = "A_VALIDER", "À valider"
        OFFICIELLE = "OFFICIELLE", "Officielle"
        REMPLACEE = "REMPLACEE", "Remplacée"
        ANNULEE = "ANNULEE", "Annulée"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programmation = models.ForeignKey(
        ProgrammationHebdo,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    numero_version = models.PositiveIntegerField()
    source_document_id = models.UUIDField(null=True, blank=True)
    statut = models.CharField(max_length=12, choices=Statut.choices, default=Statut.BROUILLON)
    diff_json = models.JSONField(default=dict, blank=True)
    cree_par = models.ForeignKey(
        "accounts.Utilisateur",
        on_delete=models.PROTECT,
        related_name="programmations_versions_creees",
    )
    valide_par = models.ForeignKey(
        "accounts.Utilisateur",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="programmations_versions_validees",
    )
    valide_le = models.DateTimeField(null=True, blank=True)
    motif_revision = models.TextField(blank=True, default="")

    objects: ScopedManager[ProgrammationVersion] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "programmation_version"
        ordering = ("programmation_id", "numero_version")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("programmation", "numero_version"),
                name="program_version_number_uniq",
            ),
            models.UniqueConstraint(
                fields=("programmation",),
                condition=Q(statut="OFFICIELLE"),
                name="program_one_official_version_uniq",
            ),
            models.CheckConstraint(
                condition=Q(numero_version__gte=1),
                name="program_version_number_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(valide_par__isnull=True, valide_le__isnull=True)
                    | Q(valide_par__isnull=False, valide_le__isnull=False)
                ),
                name="program_version_validator_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(statut="OFFICIELLE") | Q(valide_par__isnull=False, valide_le__isnull=False)
                ),
                name="program_official_requires_validator",
            ),
        ]
        indexes = [models.Index(fields=("statut", "programmation"), name="prog_ver_state_idx")]

    def __str__(self) -> str:
        return f"{self.programmation_id}:v{self.numero_version}:{self.statut}"


class Seance(Horodatages):
    """Stable identity reused only when the diff key is unchanged."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        "referentiel.Classe",
        on_delete=models.PROTECT,
        related_name="seances",
    )

    objects: ScopedManager[Seance] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "seance"
        ordering = ("classe_id", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        indexes = [models.Index(fields=("classe", "id"), name="seance_class_idx")]

    def __str__(self) -> str:
        return str(self.pk)


class SeanceVersion(Horodatages):
    """The occurrence and timetable data for one stable identity in one version."""

    class MethodeRapprochement(models.TextChoices):
        EXACT = "EXACT", "Exact"
        ALIAS = "ALIAS", "Alias"
        FUZZY = "FUZZY", "Approché"
        HUMAN = "HUMAN", "Décision humaine"

    class TypeSeance(models.TextChoices):
        REGULIERE = "REGULIERE", "Régulière"
        RATTRAPAGE = "RATTRAPAGE", "Rattrapage"

    class StatutSuivi(models.TextChoices):
        NON_RENSEIGNE = "NON_RENSEIGNE", "Non renseigné"
        EFFECTUE = "EFFECTUE", "Effectué"
        NON_EFFECTUE = "NON_EFFECTUE", "Non effectué"
        ANNULE = "ANNULE", "Annulé"
        REPORTE = "REPORTE", "Reporté"
        PARTIEL = "PARTIEL", "Partiellement effectué"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        ProgrammationVersion,
        on_delete=models.PROTECT,
        related_name="occurrences",
    )
    seance = models.ForeignKey(
        Seance,
        on_delete=models.PROTECT,
        related_name="occurrences",
    )
    date = models.DateField()
    heure_debut = models.TimeField()
    heure_fin = models.TimeField()
    duree_minutes = models.PositiveIntegerField()
    module = models.ForeignKey(
        "referentiel.Module",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="occurrences_seances",
    )
    intitule_source = models.CharField(max_length=255)
    match_methode = models.CharField(
        max_length=8,
        choices=MethodeRapprochement.choices,
        blank=True,
        default="",
    )
    match_confiance = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    enseignant = models.ForeignKey(
        "referentiel.Enseignant",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="occurrences_seances",
    )
    enseignant_source = models.CharField(max_length=255, blank=True, default="")
    type_seance = models.CharField(
        max_length=12,
        choices=TypeSeance.choices,
        default=TypeSeance.REGULIERE,
    )
    origine_seance = models.ForeignKey(
        Seance,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rattrapages",
    )
    conflit_revision = models.BooleanField(default=False)
    statut_suivi = models.CharField(
        max_length=16,
        choices=StatutSuivi.choices,
        default=StatutSuivi.NON_RENSEIGNE,
    )
    fin_module_annoncee = models.BooleanField(default=False)

    objects: ScopedManager[SeanceVersion] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "seance_version"
        ordering = ("date", "heure_debut", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("version", "seance"),
                name="session_identity_version_uniq",
            ),
            models.CheckConstraint(
                condition=Q(heure_fin__gt=F("heure_debut")),
                name="session_time_range_valid",
            ),
            models.CheckConstraint(
                condition=Q(duree_minutes__gt=0),
                name="session_duration_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(match_confiance__isnull=True)
                    | Q(match_confiance__gte=0, match_confiance__lte=1)
                ),
                name="session_match_confidence_valid",
            ),
            ExclusionConstraint(
                name="session_no_overlap_per_version",
                expressions=[
                    ("version", RangeOperators.EQUAL),
                    (
                        Func(
                            CombinedExpression(
                                F("date"),
                                "+",
                                F("heure_debut"),
                                output_field=models.DateTimeField(),
                            ),
                            CombinedExpression(
                                F("date"), "+", F("heure_fin"), output_field=models.DateTimeField()
                            ),
                            Value("[)"),
                            function="tsrange",
                            output_field=DateTimeRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ]
        indexes = [
            models.Index(fields=("date", "heure_debut"), name="session_date_start_idx"),
            models.Index(fields=("module", "date"), name="session_module_date_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.seance_id}:{self.date}:{self.heure_debut}"
