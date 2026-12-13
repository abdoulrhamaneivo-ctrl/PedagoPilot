from __future__ import annotations

import uuid

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q

from apps.common.managers import ScopedManager


class Horodatages(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Reference rows are retained for historical relations; archived rows are
    # excluded from new operational choices by the selectors.
    est_archive = models.BooleanField(default=False, db_index=True)

    class Meta:
        abstract = True


class Institution(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nom = models.CharField(max_length=255)
    code = models.CharField(max_length=40, blank=True)
    aliases = models.JSONField(default=list, blank=True)

    objects: ScopedManager[Institution] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "institution"
        ordering = ("nom", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"

    def __str__(self) -> str:
        return self.nom


class Filiere(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey(
        Institution,
        on_delete=models.PROTECT,
        related_name="filieres",
    )
    nom = models.CharField(max_length=255)
    code_faculte = models.CharField(max_length=40, blank=True)
    aliases = models.JSONField(default=list, blank=True)

    objects: ScopedManager[Filiere] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "filiere"
        ordering = ("nom", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"

    def __str__(self) -> str:
        return self.nom


class AnneeAcademique(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    libelle = models.CharField(max_length=20, unique=True)
    date_debut = models.DateField()
    date_fin = models.DateField(null=True, blank=True)
    est_courante = models.BooleanField(default=False)

    objects: ScopedManager[AnneeAcademique] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "annee_academique"
        ordering = ("-date_debut", "libelle")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("est_courante",),
                condition=Q(est_courante=True),
                name="annee_academique_single_current_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(date_fin__isnull=True)
                    | models.Q(date_fin__gte=models.F("date_debut"))
                ),
                name="annee_academique_date_range_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.libelle


class Classe(Horodatages):
    class Niveau(models.TextChoices):
        L1 = "L1", "Licence 1"
        L2 = "L2", "Licence 2"
        L3 = "L3", "Licence 3"
        M1 = "M1", "Master 1"
        M2 = "M2", "Master 2"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    filiere = models.ForeignKey(
        Filiere,
        on_delete=models.PROTECT,
        related_name="classes",
    )
    niveau = models.CharField(max_length=2, choices=Niveau.choices)
    promotion = models.CharField(max_length=40)
    nom = models.CharField(max_length=255)
    annee_academique = models.ForeignKey(
        AnneeAcademique,
        on_delete=models.PROTECT,
        related_name="classes",
    )
    est_active = models.BooleanField(default=False)
    active_depuis = models.DateField(null=True, blank=True)
    aliases = models.JSONField(default=list, blank=True)

    objects: ScopedManager[Classe] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "classe"
        ordering = ("filiere__nom", "niveau", "nom", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("filiere", "niveau", "nom", "annee_academique"),
                name="classe_filiere_level_name_year_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=("filiere", "est_active"), name="classe_filiere_active_idx"),
            models.Index(fields=("annee_academique", "est_active"), name="classe_year_active_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.niveau} {self.nom}"


class CalendrierSemestre(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        Classe,
        on_delete=models.PROTECT,
        related_name="calendriers_semestre",
    )
    semestre = models.PositiveSmallIntegerField()
    date_debut = models.DateField()
    date_fin = models.DateField(null=True, blank=True)
    jours_feries = ArrayField(models.DateField(), default=list, blank=True)
    jours_sans_cours = ArrayField(models.DateField(), default=list, blank=True)

    objects: ScopedManager[CalendrierSemestre] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "calendrier_semestre"
        ordering = ("classe_id", "semestre", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("classe", "semestre"),
                name="calendar_class_semester_uniq",
            ),
            models.CheckConstraint(
                condition=Q(semestre__gte=1, semestre__lte=10),
                name="calendar_semester_range_valid",
            ),
            models.CheckConstraint(
                condition=Q(date_fin__isnull=True) | Q(date_fin__gte=F("date_debut")),
                name="calendar_date_range_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.classe_id} — semestre {self.semestre}"


class Enseignant(Horodatages):
    class Statut(models.TextChoices):
        CONFIRME = "CONFIRME", "Confirmé"
        A_CONFIRMER = "A_CONFIRMER", "À confirmer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    titre = models.CharField(max_length=80, blank=True)
    nom_complet = models.CharField(max_length=255)
    nom_normalise = models.CharField(max_length=255, db_index=True)
    aliases = models.JSONField(default=list, blank=True)
    statut = models.CharField(
        max_length=12,
        choices=Statut.choices,
        default=Statut.CONFIRME,
    )

    class Meta:
        db_table = "enseignant"
        ordering = ("nom_normalise", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("nom_normalise",),
                name="teacher_normalized_name_uniq",
            ),
        ]

    def __str__(self) -> str:
        return self.nom_complet


class Module(Horodatages):
    class Statut(models.TextChoices):
        NON_COMMENCE = "NON_COMMENCE", "Non commencé"
        EN_COURS = "EN_COURS", "En cours"
        VOLUME_ATTEINT = "VOLUME_ATTEINT", "Volume atteint"
        TERMINE = "TERMINE", "Terminé"
        CLOTURE_EXCEPTIONNEL = "CLOTURE_EXCEPTIONNEL", "Clôturé exceptionnellement"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classe = models.ForeignKey(
        Classe,
        on_delete=models.PROTECT,
        related_name="modules",
    )
    semestre = models.PositiveSmallIntegerField()
    code = models.CharField(max_length=40, blank=True, default="")
    intitule_officiel = models.CharField(max_length=255)
    intitule_normalise = models.CharField(max_length=255)
    volume_minutes = models.PositiveIntegerField()
    statut = models.CharField(
        max_length=24,
        choices=Statut.choices,
        default=Statut.NON_COMMENCE,
    )
    date_debut = models.DateField(null=True, blank=True)
    date_cloture = models.DateField(null=True, blank=True)
    enseignants: models.ManyToManyField[Enseignant, ModuleEnseignant] = models.ManyToManyField(
        Enseignant,
        through="ModuleEnseignant",
        related_name="modules",
        blank=True,
    )

    objects: ScopedManager[Module] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "module"
        ordering = ("classe_id", "semestre", "intitule_normalise", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("classe", "semestre", "intitule_normalise"),
                name="module_class_sem_title_uniq",
            ),
            models.UniqueConstraint(
                fields=("classe", "semestre", "code"),
                condition=~Q(code=""),
                name="module_class_sem_code_uniq",
            ),
            models.CheckConstraint(
                condition=Q(semestre__gte=1, semestre__lte=10),
                name="module_semester_range_valid",
            ),
            models.CheckConstraint(
                condition=Q(volume_minutes__gt=0),
                name="module_volume_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(date_debut__isnull=True)
                    | Q(date_cloture__isnull=True)
                    | Q(date_cloture__gte=F("date_debut"))
                ),
                name="module_date_range_valid",
            ),
        ]
        indexes = [
            models.Index(fields=("classe", "statut"), name="module_class_status_idx"),
        ]

    def __str__(self) -> str:
        return self.intitule_officiel


class ModuleAlias(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    module = models.ForeignKey(
        Module,
        on_delete=models.PROTECT,
        related_name="aliases",
    )
    texte_normalise = models.CharField(max_length=255)
    cree_par = models.ForeignKey(
        "accounts.Utilisateur",
        on_delete=models.PROTECT,
        related_name="aliases_modules_crees",
    )

    objects: ScopedManager[ModuleAlias] = ScopedManager()  # type: ignore[assignment]
    unscoped = models.Manager()

    class Meta:
        db_table = "module_alias"
        ordering = ("module_id", "texte_normalise", "id")
        default_manager_name = "objects"
        base_manager_name = "unscoped"
        constraints = [
            models.UniqueConstraint(
                fields=("module", "texte_normalise"),
                name="module_alias_module_text_uniq",
            ),
        ]

    def __str__(self) -> str:
        return self.texte_normalise


class ModuleEnseignant(Horodatages):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    module = models.ForeignKey(
        Module,
        on_delete=models.PROTECT,
        related_name="module_enseignants",
    )
    enseignant = models.ForeignKey(
        Enseignant,
        on_delete=models.PROTECT,
        related_name="module_enseignants",
    )

    class Meta:
        db_table = "module_enseignant"
        constraints = [
            models.UniqueConstraint(
                fields=("module", "enseignant"),
                name="module_teacher_pair_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.module_id}:{self.enseignant_id}"
