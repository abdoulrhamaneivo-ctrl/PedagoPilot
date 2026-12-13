"""Strict request and privacy-limited response serializers for progression."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from apps.progression.models import ExamenEvenement, FinModule
from apps.referentiel.models import Module


class StrictSerializer(serializers.Serializer[Any]):
    """Reject unknown body fields instead of silently dropping them."""

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class StrictQuerySerializer(StrictSerializer):
    """Reject unknown query parameters instead of silently ignoring them."""


class EmptyRequestSerializer(StrictSerializer):
    """Accept only an empty object for actions with no client-supplied fields."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if data is None or (isinstance(data, Mapping) and not data):
            return {}
        raise serializers.ValidationError({"unknown_fields": "This operation accepts no body."})


class ModuleListQuerySerializer(StrictQuerySerializer):
    classe = serializers.UUIDField(required=False)
    statut = serializers.ChoiceField(choices=Module.Statut.choices, required=False)


class ExamListQuerySerializer(StrictQuerySerializer):
    classe = serializers.UUIDField(required=True)
    du = serializers.DateField(required=False)
    au = serializers.DateField(required=False)


class ScheduleExamRequestSerializer(StrictSerializer):
    module_id = serializers.UUIDField()
    date = serializers.DateField()
    heure_debut = serializers.TimeField()
    heure_fin = serializers.TimeField()
    lieu = serializers.CharField(required=False, allow_blank=True, max_length=120)
    reauth_token = serializers.CharField(write_only=True, trim_whitespace=False, max_length=2048)


class ExamActionRequestSerializer(StrictSerializer):
    reauth_token = serializers.CharField(write_only=True, trim_whitespace=False, max_length=2048)


class ExamCancelRequestSerializer(ExamActionRequestSerializer):
    motif = serializers.CharField(max_length=500)


class SignalModuleRequestSerializer(StrictSerializer):
    observation = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    reauth_token = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        max_length=2048,
    )


class ReopenModuleRequestSerializer(StrictSerializer):
    justification = serializers.CharField(max_length=1000)
    reauth_token = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        max_length=2048,
    )


class IdempotencyKeySerializer(serializers.Serializer[Any]):
    key = serializers.UUIDField()


class ModuleProgressionResponseSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField(source="module.pk")
    classe_id = serializers.UUIDField(source="module.classe_id")
    semestre = serializers.IntegerField(source="module.semestre")
    code = serializers.CharField(source="module.code")
    intitule_officiel = serializers.CharField(source="module.intitule_officiel")
    volume_minutes = serializers.IntegerField(source="module.volume_minutes")
    # Resolve the wrapper's property so explicit closed states survive a reopen.
    statut = serializers.CharField()
    date_debut = serializers.DateField(source="module.date_debut", allow_null=True)
    date_cloture = serializers.DateField(source="module.date_cloture", allow_null=True)
    heures_effectuees_min = serializers.IntegerField(source="progression.effectue_minutes")
    heures_restantes_min = serializers.IntegerField(source="progression.restant_minutes")
    depassement_min = serializers.IntegerField(source="progression.depassement_minutes")
    taux_effectue = serializers.DecimalField(
        source="progression.taux_effectue",
        max_digits=20,
        decimal_places=6,
        coerce_to_string=False,
    )
    heures_echues_programmees_min = serializers.IntegerField(
        source="progression.heures_echues_programmees_minutes"
    )
    ecart_effectue_vs_echu_min = serializers.IntegerField(
        source="progression.ecart_effectue_vs_echu_minutes"
    )
    capacite_future_min = serializers.IntegerField(source="progression.capacite_future_minutes")
    heures_non_dispensees_min_par_statut = serializers.DictField(
        source="progression.heures_non_dispensees_minutes_par_statut",
        child=serializers.IntegerField(min_value=0),
    )
    dernier_examen_type = serializers.CharField(allow_null=True, required=False)
    dernier_examen_date = serializers.DateField(allow_null=True, required=False)


class ModuleScheduleEntrySerializer(serializers.Serializer[Any]):
    """A published lesson occurrence, including the schedule revision that owns it."""

    id = serializers.UUIDField()
    date = serializers.DateField()
    heure_debut = serializers.TimeField()
    heure_fin = serializers.TimeField()
    duree_minutes = serializers.IntegerField()
    numero_semaine = serializers.IntegerField(source="version.programmation.numero_semaine")
    numero_version = serializers.IntegerField(source="version.numero_version")
    statut_version = serializers.CharField(source="version.statut")
    intitule_source = serializers.CharField()
    enseignant_source = serializers.CharField()
    enseignant_nom = serializers.CharField(
        source="enseignant.nom_complet",
        allow_null=True,
        default=None,
    )
    est_version_courante = serializers.SerializerMethodField()
    statut_declaration = serializers.SerializerMethodField()

    def get_est_version_courante(self, occurrence: Any) -> bool:
        return occurrence.version.programmation.version_courante_id == occurrence.version_id

    def get_statut_declaration(self, occurrence: Any) -> str | None:
        return getattr(occurrence, "statut_declaration_courante", None)


class ModuleEventHistorySerializer(serializers.ModelSerializer[FinModule]):
    class Meta:
        model = FinModule
        fields = (
            "id",
            "type",
            "observation_ou_justification",
            "heures_effectuees_min",
            "heures_restantes_min",
            "acteur_type",
            "le",
        )
        read_only_fields = fields


class ModuleDetailResponseSerializer(ModuleProgressionResponseSerializer):
    seances_programmees = ModuleScheduleEntrySerializer(many=True)
    historique_programmation = ModuleScheduleEntrySerializer(many=True)
    evenements_fin = ModuleEventHistorySerializer(many=True)


class FinModuleResponseSerializer(serializers.ModelSerializer[FinModule]):
    module_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = FinModule
        fields = (
            "id",
            "module_id",
            "type",
            "heures_effectuees_min",
            "heures_restantes_min",
            "acteur_type",
            "le",
        )
        read_only_fields = fields


class ExamEventResponseSerializer(serializers.ModelSerializer[ExamenEvenement]):
    classe_id = serializers.UUIDField(read_only=True)
    classe_nom = serializers.CharField(source="classe.nom", read_only=True)
    module_id = serializers.UUIDField(read_only=True)
    module_nom = serializers.CharField(source="module.intitule_officiel", read_only=True)
    module_statut = serializers.CharField(source="module.statut", read_only=True)
    acteur_nom = serializers.CharField(source="acteur.nom", read_only=True)

    class Meta:
        model = ExamenEvenement
        fields = (
            "id",
            "examen_id",
            "classe_id",
            "classe_nom",
            "module_id",
            "module_nom",
            "module_statut",
            "type",
            "date",
            "heure_debut",
            "heure_fin",
            "lieu",
            "motif",
            "acteur_nom",
            "le",
        )
        read_only_fields = fields
