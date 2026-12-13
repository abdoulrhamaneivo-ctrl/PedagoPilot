"""Strict query and response serializers for dashboard endpoints."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from apps.planning.models import SeanceVersion
from apps.referentiel.models import Module


class StrictQuerySerializer(serializers.Serializer[Any]):
    """Reject unknown query parameters instead of silently ignoring them."""

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class DashboardQuerySerializer(StrictQuerySerializer):
    """Shared dashboard filters; `semaine` is ProgrammationHebdo.numero_semaine."""

    annee = serializers.UUIDField(required=False)
    semestre = serializers.IntegerField(required=False, min_value=1, max_value=10)
    mois = serializers.IntegerField(required=False, min_value=1, max_value=12)
    semaine = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=53,
        help_text="ProgrammationHebdo.numero_semaine (not an ISO week number).",
    )
    du = serializers.DateField(
        required=False, help_text="Start of the inclusive date range; pair with au."
    )
    au = serializers.DateField(
        required=False, help_text="End of the inclusive date range; pair with du."
    )
    filiere = serializers.UUIDField(required=False)
    promotion = serializers.CharField(required=False, allow_blank=True, max_length=40)
    classe = serializers.UUIDField(required=False)
    module = serializers.UUIDField(required=False)
    enseignant = serializers.UUIDField(required=False)
    statut = serializers.ChoiceField(
        choices=SeanceVersion.StatutSuivi.choices,
        required=False,
    )
    statut_module = serializers.ChoiceField(
        choices=Module.Statut.choices,
        required=False,
    )
    q = serializers.CharField(required=False, allow_blank=True, max_length=120)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if ("du" in attrs) != ("au" in attrs):
            raise serializers.ValidationError("du and au must be supplied together.")
        if "du" in attrs and attrs["au"] < attrs["du"]:
            raise serializers.ValidationError({"au": "au must be on or after du."})
        return attrs


class DashboardFilterSnapshotSerializer(serializers.Serializer[Any]):
    """Normalized filter echo shared by all dashboard service responses."""

    annee = serializers.UUIDField(allow_null=True)
    semestre = serializers.IntegerField(allow_null=True)
    mois = serializers.IntegerField(allow_null=True)
    semaine = serializers.IntegerField(allow_null=True)
    du = serializers.DateField(allow_null=True)
    au = serializers.DateField(allow_null=True)
    filiere = serializers.UUIDField(allow_null=True)
    promotion = serializers.CharField(allow_null=True, allow_blank=True)
    classe = serializers.UUIDField(allow_null=True)
    module = serializers.UUIDField(allow_null=True)
    enseignant = serializers.UUIDField(allow_null=True)
    statut = serializers.ChoiceField(choices=SeanceVersion.StatutSuivi.choices, allow_null=True)
    statut_module = serializers.ChoiceField(choices=Module.Statut.choices, allow_null=True)
    q = serializers.CharField(allow_null=True, allow_blank=True)


class DashboardResponseSerializer(serializers.Serializer[Any]):
    """Common response metadata returned by dashboard service functions."""

    filtres = DashboardFilterSnapshotSerializer()
    genere_le = serializers.DateTimeField()


class DashboardKpiSessionsSerializer(serializers.Serializer[Any]):
    programmees = serializers.IntegerField(min_value=0)
    echues = serializers.IntegerField(min_value=0)
    echues_declarees = serializers.IntegerField(min_value=0)
    effectuees = serializers.IntegerField(min_value=0)
    non_renseignees = serializers.IntegerField(min_value=0)
    taux_declaration = serializers.FloatField(min_value=0, allow_null=True)
    minutes_programmees = serializers.IntegerField(min_value=0)
    minutes_effectuees = serializers.IntegerField(min_value=0)
    minutes_non_dispensees = serializers.DictField(child=serializers.IntegerField(min_value=0))


class DashboardKpiModulesSerializer(serializers.Serializer[Any]):
    total = serializers.IntegerField(min_value=0)
    par_statut = serializers.DictField(child=serializers.IntegerField(min_value=0))
    volume_officiel_minutes = serializers.IntegerField(min_value=0)
    minutes_non_dispensees = serializers.DictField(child=serializers.IntegerField(min_value=0))
    effectue_minutes = serializers.IntegerField(min_value=0)
    restant_minutes = serializers.IntegerField(min_value=0)
    depassement_minutes = serializers.IntegerField(min_value=0)
    heures_echues_programmees_minutes = serializers.IntegerField(min_value=0)
    ecart_effectue_vs_echu_minutes = serializers.IntegerField()
    capacite_future_minutes = serializers.IntegerField(min_value=0)


class DashboardKpisResponseSerializer(DashboardResponseSerializer):
    seances = DashboardKpiSessionsSerializer()
    modules = DashboardKpiModulesSerializer()


class DashboardHoursSeriesItemSerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    minutes_programmees = serializers.IntegerField(min_value=0)
    minutes_effectuees = serializers.IntegerField(min_value=0)


class DashboardStatusSeriesItemSerializer(serializers.Serializer[Any]):
    statut = serializers.ChoiceField(choices=SeanceVersion.StatutSuivi.choices)
    nombre = serializers.IntegerField(min_value=0)


class DashboardModuleProgressSeriesItemSerializer(serializers.Serializer[Any]):
    module_id = serializers.UUIDField()
    module = serializers.CharField()
    classe_id = serializers.UUIDField()
    effectue_minutes = serializers.IntegerField(min_value=0)
    volume_minutes = serializers.IntegerField(min_value=0)
    taux_effectue = serializers.FloatField(min_value=0)
    statut = serializers.ChoiceField(choices=Module.Statut.choices)


class DashboardUnservedHoursItemSerializer(serializers.Serializer[Any]):
    statut = serializers.ChoiceField(choices=SeanceVersion.StatutSuivi.choices)
    minutes = serializers.IntegerField(min_value=0)


class DashboardWeeklySeriesItemSerializer(serializers.Serializer[Any]):
    annee_id = serializers.UUIDField()
    annee = serializers.CharField()
    semaine = serializers.IntegerField(min_value=1, max_value=53)
    date_debut = serializers.DateField()
    minutes_programmees = serializers.IntegerField(min_value=0)
    minutes_effectuees = serializers.IntegerField(min_value=0)


class DashboardSeriesResponseSerializer(DashboardResponseSerializer):
    heures = DashboardHoursSeriesItemSerializer(many=True)
    statuts = DashboardStatusSeriesItemSerializer(many=True)
    progression_modules = DashboardModuleProgressSeriesItemSerializer(many=True)
    progression_modules_tronquee = serializers.BooleanField()
    series_tronquee = serializers.BooleanField()
    heures_non_dispensees = DashboardUnservedHoursItemSerializer(many=True)
    evolution_hebdomadaire = DashboardWeeklySeriesItemSerializer(many=True)


class DashboardAttentionModuleSerializer(serializers.Serializer[Any]):
    module_id = serializers.UUIDField()
    module = serializers.CharField()
    classe_id = serializers.UUIDField()
    classe = serializers.CharField()
    semestre = serializers.IntegerField(min_value=1, max_value=10)
    volume_officiel_minutes = serializers.IntegerField(min_value=0)
    effectue_minutes = serializers.IntegerField(min_value=0)
    restant_minutes = serializers.IntegerField(min_value=0)
    depassement_minutes = serializers.IntegerField(min_value=0)
    ecart_effectue_vs_echu_minutes = serializers.IntegerField()
    capacite_future_minutes = serializers.IntegerField(min_value=0)
    capacite_future_semestre_minutes = serializers.IntegerField(min_value=0, allow_null=True)
    taux_effectue = serializers.FloatField(min_value=0)
    statut = serializers.ChoiceField(choices=Module.Statut.choices)
    raison_codes = serializers.ListField(
        child=serializers.ChoiceField(
            choices=(
                "RETARD_SUR_CALENDRIER",
                "RISQUE_NON_ACHEVEMENT",
                "SEANCE_NON_RENSEIGNEE",
            )
        )
    )
    seances_non_renseignees = serializers.IntegerField(min_value=0)
    plus_ancienne_seance_non_renseignee_fin = serializers.DateTimeField(allow_null=True)


class DashboardAttentionResponseSerializer(DashboardResponseSerializer):
    seuil_retard_minutes = serializers.IntegerField(min_value=0)
    seuil_non_renseigne_heures = serializers.IntegerField(min_value=0)
    modules = DashboardAttentionModuleSerializer(many=True)
    modules_tronques = serializers.BooleanField()
