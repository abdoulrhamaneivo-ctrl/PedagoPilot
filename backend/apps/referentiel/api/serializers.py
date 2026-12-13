"""Request and response schemas for EP-2 reference data."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from rest_framework import serializers

from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
)


class ScopeResponseSerializer(serializers.Serializer[Any]):
    """Server-derived access boundary, never accepted from a client."""

    unrestricted = serializers.BooleanField()
    institution_ids = serializers.ListField(child=serializers.UUIDField())
    filiere_ids = serializers.ListField(child=serializers.UUIDField())
    classe_ids = serializers.ListField(child=serializers.UUIDField())


class StrictRequestSerializer(serializers.Serializer[Any]):
    """Reject unknown fields instead of silently ignoring attempted overposting."""

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown_fields = set(data) - set(self.fields)
            if unknown_fields:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown_fields)}
                )
        return super().to_internal_value(data)


class InstitutionRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit an institution."""

    nom = serializers.CharField(max_length=255)
    code = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    aliases = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, default=list
    )


class InstitutionResponseSerializer(serializers.ModelSerializer[Institution]):
    class Meta:
        model = Institution
        fields = ("id", "nom", "code", "aliases", "created_at", "updated_at")
        read_only_fields = fields


class FiliereRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit a study track."""

    institution_id = serializers.UUIDField()
    nom = serializers.CharField(max_length=255)
    code_faculte = serializers.CharField(
        max_length=40, allow_blank=True, required=False, default=""
    )
    aliases = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, default=list
    )


class FiliereResponseSerializer(serializers.ModelSerializer[Filiere]):
    institution_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Filiere
        fields = (
            "id",
            "institution_id",
            "nom",
            "code_faculte",
            "aliases",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class AnneeAcademiqueRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit an academic year."""

    libelle = serializers.CharField(max_length=20)
    date_debut = serializers.DateField()
    date_fin = serializers.DateField(required=False, allow_null=True, default=None)
    est_courante = serializers.BooleanField(required=False, default=False)


class AnneeAcademiqueResponseSerializer(serializers.ModelSerializer[AnneeAcademique]):
    # DRF otherwise builds its UniqueConstraint validator from the deliberately
    # fail-closed ScopedManager, even though this field is read-only.
    est_courante = serializers.BooleanField(read_only=True)

    class Meta:
        model = AnneeAcademique
        fields = (
            "id",
            "libelle",
            "date_debut",
            "date_fin",
            "est_courante",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ClasseRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit a class; activation is a separate action."""

    filiere_id = serializers.UUIDField()
    niveau = serializers.ChoiceField(choices=Classe.Niveau.choices)
    promotion = serializers.CharField(max_length=40)
    nom = serializers.CharField(max_length=255)
    annee_academique_id = serializers.UUIDField()
    aliases = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, default=list
    )


class ClasseActivationRequestSerializer(StrictRequestSerializer):
    """Explicit state change and effective date for a class."""

    est_active = serializers.BooleanField()
    active_depuis = serializers.DateField(required=False, allow_null=True)


class ClasseResponseSerializer(serializers.ModelSerializer[Classe]):
    filiere_id = serializers.UUIDField(read_only=True)
    annee_academique_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Classe
        fields = (
            "id",
            "filiere_id",
            "niveau",
            "promotion",
            "nom",
            "annee_academique_id",
            "est_active",
            "active_depuis",
            "aliases",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class CalendrierSemestreRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit a class semester calendar."""

    classe_id = serializers.UUIDField()
    semestre = serializers.IntegerField(min_value=1, max_value=10)
    date_debut = serializers.DateField()
    jours_feries = serializers.ListField(
        child=serializers.DateField(), required=False, default=list
    )
    jours_sans_cours = serializers.ListField(
        child=serializers.DateField(), required=False, default=list
    )


class CalendrierSemestreResponseSerializer(serializers.ModelSerializer[CalendrierSemestre]):
    classe_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = CalendrierSemestre
        fields = (
            "id",
            "classe_id",
            "semestre",
            "date_debut",
            "date_fin",
            "jours_feries",
            "jours_sans_cours",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class EnseignantRequestSerializer(StrictRequestSerializer):
    """Administrative fields to create or edit a confirmed/candidate teacher."""

    titre = serializers.CharField(max_length=80, allow_blank=True, required=False, default="")
    nom_complet = serializers.CharField(max_length=255)
    aliases = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, default=list
    )
    statut = serializers.ChoiceField(
        choices=Enseignant.Statut.choices,
        required=False,
    )


class EnseignantCandidateRequestSerializer(StrictRequestSerializer):
    """Minimal fields a director may submit when a timetable teacher is unknown."""

    titre = serializers.CharField(max_length=80, allow_blank=True, required=False, default="")
    nom_complet = serializers.CharField(max_length=255)
    aliases = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, default=list
    )


class EnseignantCandidateAcceptedSerializer(serializers.Serializer[Any]):
    """Generic acknowledgment that does not reveal catalog matches."""

    accepted = serializers.BooleanField()
    message = serializers.CharField()


class EnseignantResponseSerializer(serializers.ModelSerializer[Enseignant]):
    class Meta:
        model = Enseignant
        fields = (
            "id",
            "titre",
            "nom_complet",
            "nom_normalise",
            "aliases",
            "statut",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ModuleRequestSerializer(StrictRequestSerializer):
    """Fields accepted to create or edit a module reference."""

    classe_id = serializers.UUIDField()
    semestre = serializers.IntegerField(min_value=1, max_value=10)
    code = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    intitule_officiel = serializers.CharField(max_length=255)
    volume_minutes = serializers.IntegerField(min_value=1)
    enseignant_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list
    )
    date_debut = serializers.DateField(required=False, allow_null=True)
    date_cloture = serializers.DateField(required=False, allow_null=True)


class ModuleResponseSerializer(serializers.ModelSerializer[Module]):
    classe_id = serializers.UUIDField(read_only=True)
    enseignant_ids = serializers.SerializerMethodField()

    class Meta:
        model = Module
        fields = (
            "id",
            "classe_id",
            "semestre",
            "code",
            "intitule_officiel",
            "intitule_normalise",
            "volume_minutes",
            "statut",
            "date_debut",
            "date_cloture",
            "enseignant_ids",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_enseignant_ids(self, obj: Module) -> list[UUID]:
        return [teacher.pk for teacher in obj.enseignants.all()]


class ModuleAliasRequestSerializer(StrictRequestSerializer):
    """Raw source text whose normalized alias will be stored against a module."""

    module_id = serializers.UUIDField()
    texte = serializers.CharField(max_length=255)


class ModuleAliasResponseSerializer(serializers.ModelSerializer[ModuleAlias]):
    module_id = serializers.UUIDField(read_only=True)
    cree_par_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = ModuleAlias
        fields = ("id", "module_id", "texte_normalise", "cree_par_id", "created_at")
        read_only_fields = fields


class PaginatedInstitutionsSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = InstitutionResponseSerializer(many=True)


class PaginatedFilieresSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = FiliereResponseSerializer(many=True)


class PaginatedAnneesSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = AnneeAcademiqueResponseSerializer(many=True)


class PaginatedClassesSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ClasseResponseSerializer(many=True)


class PaginatedCalendriersSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = CalendrierSemestreResponseSerializer(many=True)


class PaginatedEnseignantsSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = EnseignantResponseSerializer(many=True)


class PaginatedModulesSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ModuleResponseSerializer(many=True)


class PaginatedModuleAliasesSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ModuleAliasResponseSerializer(many=True)
