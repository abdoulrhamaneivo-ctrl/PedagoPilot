"""Read and query serializers for the planning API."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from apps.planning.models import (
    ProgrammationHebdo,
    ProgrammationVersion,
    SeanceVersion,
)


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


class EmptyRequestSerializer(serializers.Serializer[Any]):
    """Reject a body on action routes whose contract has no client fields."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping) and not data:
            return {}
        if data is None:
            return {}
        raise serializers.ValidationError({"unknown_fields": "This operation accepts no body."})


class StrictBodySerializer(serializers.Serializer[Any]):
    """Reject unexpected fields on write requests."""

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class RevisionSessionRequestSerializer(StrictBodySerializer):
    """One fully specified timetable cell in a director-created revision."""

    date = serializers.DateField()
    heure_debut = serializers.TimeField()
    heure_fin = serializers.TimeField()
    module_id = serializers.UUIDField(required=False, allow_null=True)
    intitule_source = serializers.CharField(max_length=255, allow_blank=False)
    match_methode = serializers.ChoiceField(
        choices=("EXACT", "ALIAS", "FUZZY", "HUMAN"), default="HUMAN"
    )
    match_confiance = serializers.DecimalField(
        max_digits=5, decimal_places=4, min_value=0, max_value=1, required=False, allow_null=True
    )
    enseignant_id = serializers.UUIDField(required=False, allow_null=True)
    enseignant_source = serializers.CharField(max_length=255, allow_blank=True, default="")
    type_seance = serializers.ChoiceField(choices=("REGULIERE", "RATTRAPAGE"), default="REGULIERE")
    origine_seance_id = serializers.UUIDField(required=False, allow_null=True)


class ProgrammationRevisionCreateSerializer(StrictBodySerializer):
    """A new complete weekly snapshot, anchored to the version the director saw."""

    base_version_id = serializers.UUIDField()
    motif_revision = serializers.CharField(min_length=5, max_length=500, trim_whitespace=True)
    seances = RevisionSessionRequestSerializer(many=True, max_length=200)


class ProgrammationListQuerySerializer(StrictQuerySerializer):
    classe = serializers.UUIDField(required=False)
    annee = serializers.UUIDField(required=False)
    semaine = serializers.IntegerField(required=False, min_value=1, max_value=53)


class SeanceListQuerySerializer(StrictQuerySerializer):
    classe = serializers.UUIDField(required=False)
    date = serializers.DateField(required=False)
    du = serializers.DateField(required=False)
    au = serializers.DateField(required=False)
    statut = serializers.ChoiceField(choices=SeanceVersion.StatutSuivi.choices, required=False)
    module = serializers.UUIDField(required=False)
    enseignant = serializers.UUIDField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "date" in attrs and ("du" in attrs or "au" in attrs):
            raise serializers.ValidationError("Use date or the du/au range, not both.")
        if ("du" in attrs) != ("au" in attrs):
            raise serializers.ValidationError("du and au must be supplied together.")
        if "du" in attrs and attrs["au"] < attrs["du"]:
            raise serializers.ValidationError({"au": "au must be on or after du."})
        return attrs


class VersionDiffQuerySerializer(StrictQuerySerializer):
    a = serializers.UUIDField()
    b = serializers.UUIDField()


class ProgrammationResponseSerializer(serializers.ModelSerializer[ProgrammationHebdo]):
    classe_id = serializers.UUIDField(read_only=True)
    annee_academique_id = serializers.UUIDField(read_only=True)
    version_courante_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = ProgrammationHebdo
        fields = (
            "id",
            "classe_id",
            "annee_academique_id",
            "numero_semaine",
            "date_debut",
            "date_fin",
            "version_courante_id",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ProgrammationVersionResponseSerializer(
    serializers.ModelSerializer[ProgrammationVersion]
):
    programmation_id = serializers.UUIDField(read_only=True)
    cree_par_id = serializers.UUIDField(read_only=True)
    valide_par_id = serializers.UUIDField(read_only=True, allow_null=True)
    diff = serializers.SerializerMethodField()

    @staticmethod
    def get_diff(obj: ProgrammationVersion) -> dict[str, Any]:
        """Expose only the public comparison, not internal idempotency metadata."""
        value = obj.diff_json.get("diff", {}) if isinstance(obj.diff_json, dict) else {}
        return value if isinstance(value, dict) else {}

    class Meta:
        model = ProgrammationVersion
        fields = (
            "id",
            "programmation_id",
            "numero_version",
            "source_document_id",
            "statut",
            "diff",
            "cree_par_id",
            "valide_par_id",
            "valide_le",
            "motif_revision",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class SeanceVersionResponseSerializer(serializers.ModelSerializer[SeanceVersion]):
    classe_id = serializers.UUIDField(
        source="version.programmation.classe_id",
        read_only=True,
    )
    version_id = serializers.UUIDField(read_only=True)
    seance_id = serializers.UUIDField(read_only=True)
    module_id = serializers.UUIDField(read_only=True, allow_null=True)
    enseignant_id = serializers.UUIDField(read_only=True, allow_null=True)
    origine_seance_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = SeanceVersion
        fields = (
            "id",
            "classe_id",
            "version_id",
            "seance_id",
            "date",
            "heure_debut",
            "heure_fin",
            "duree_minutes",
            "module_id",
            "intitule_source",
            "match_methode",
            "match_confiance",
            "enseignant_id",
            "enseignant_source",
            "type_seance",
            "origine_seance_id",
            "conflit_revision",
            "statut_suivi",
            "fin_module_annoncee",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class RevisionConflictResolutionResponseSerializer(serializers.Serializer[Any]):
    seance_id = serializers.UUIDField()
    resolved_occurrence_ids = serializers.ListField(child=serializers.UUIDField())
    count = serializers.IntegerField(min_value=0)


class DiffChangeSerializer(serializers.Serializer[Any]):
    type = serializers.ListField(child=serializers.CharField())
    avant = serializers.DictField(child=serializers.JSONField())
    apres = serializers.DictField(child=serializers.JSONField())


class DiffPairSerializer(serializers.Serializer[Any]):
    avant = serializers.DictField(child=serializers.JSONField())
    apres = serializers.DictField(child=serializers.JSONField())


class ProgrammationDiffResponseSerializer(serializers.Serializer[Any]):
    ajoutees = serializers.ListField(child=serializers.DictField(child=serializers.JSONField()))
    supprimees = serializers.ListField(child=serializers.DictField(child=serializers.JSONField()))
    modifiees = DiffChangeSerializer(many=True)
    inchangees = DiffPairSerializer(many=True)
