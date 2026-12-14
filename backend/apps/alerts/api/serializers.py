"""Strict request and privacy-limited response serializers for alerts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.alerts.models import Alerte


class EmptyRequestSerializer(serializers.Serializer[Any]):
    """Accept only an empty object on the mark-read endpoint."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if data is None or (isinstance(data, Mapping) and not data):
            return {}
        raise serializers.ValidationError({"unknown_fields": "This operation accepts no body."})


class AlertQuerySerializer(serializers.Serializer[Any]):
    page = serializers.IntegerField(required=False, min_value=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=100)

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


@extend_schema_field(OpenApiTypes.OBJECT)
class AlertPayloadField(serializers.JSONField):
    """Pass the validated machine payload through as arbitrary JSON object data."""


class AlertResponseSerializer(serializers.ModelSerializer[Alerte]):
    sujet_type = serializers.SerializerMethodField()
    sujet_id = serializers.SerializerMethodField()
    classe_id = serializers.SerializerMethodField()
    module_id = serializers.UUIDField(read_only=True, allow_null=True)
    module_intitule = serializers.CharField(
        source="module.intitule_officiel",
        read_only=True,
        allow_null=True,
    )
    payload = AlertPayloadField(read_only=True)

    _SUBJECT_FIELDS = (
        "module",
        "import_document",
        "programmation_version",
        "seance",
        "declaration",
        "classe",
    )

    @classmethod
    def _subject_type(cls, obj: Alerte) -> str | None:
        return next(
            (field for field in cls._SUBJECT_FIELDS if getattr(obj, f"{field}_id") is not None),
            None,
        )

    @extend_schema_field(serializers.CharField())
    def get_sujet_type(self, obj: Alerte) -> str | None:
        return self._subject_type(obj)

    @extend_schema_field(serializers.UUIDField())
    def get_sujet_id(self, obj: Alerte) -> Any:
        subject_type = self._subject_type(obj)
        return getattr(obj, f"{subject_type}_id") if subject_type is not None else None

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_classe_id(self, obj: Alerte) -> Any:
        """Expose only the class identifier when this subject resolves to one."""
        if obj.classe_id is not None:
            return obj.classe_id
        if obj.module_id is not None:
            module = getattr(obj, "module", None)
            return module.classe_id if module is not None else None
        if obj.programmation_version_id is not None:
            version = getattr(obj, "programmation_version", None)
            if version is None:
                return None
            return version.programmation.classe_id
        if obj.seance_id is not None:
            seance = getattr(obj, "seance", None)
            return seance.classe_id if seance is not None else None
        if obj.declaration_id is not None:
            declaration = getattr(obj, "declaration", None)
            if declaration is None or declaration.seance_id is None:
                return None
            return declaration.seance.classe_id
        return None

    class Meta:
        model = Alerte
        fields = (
            "id",
            "sujet_type",
            "sujet_id",
            "module_id",
            "classe_id",
            "module_intitule",
            "type",
            "canal",
            "payload",
            "cree_le",
            "lue_le",
        )
        read_only_fields = fields


class PaginatedAlertsResponseSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    unread_count = serializers.IntegerField(min_value=0)
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = AlertResponseSerializer(many=True)


class AlertMarkAllReadResponseSerializer(serializers.Serializer[Any]):
    modifiees = serializers.IntegerField(min_value=0)


class AlertThresholdRequestSerializer(serializers.Serializer[Any]):
    ecart_progression_minutes = serializers.IntegerField(min_value=1, max_value=10080)
    sans_declaration_heures = serializers.IntegerField(min_value=1, max_value=10080)
    report_sans_rattrapage_jours = serializers.IntegerField(min_value=1, max_value=3650)

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class AlertThresholdResponseSerializer(serializers.Serializer[Any]):
    ecart_progression_minutes = serializers.IntegerField()
    sans_declaration_heures = serializers.IntegerField()
    report_sans_rattrapage_jours = serializers.IntegerField()
