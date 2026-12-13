"""Strict request and privacy-limited response serializers for reports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from apps.reports.domain import ReportValidationError, normaliser_parametres
from apps.reports.models import Rapport


class RapportCreateSerializer(serializers.Serializer[Any]):
    """Validate the report contract and reject unknown top-level fields."""

    type = serializers.ChoiceField(choices=Rapport.Type.choices)
    format = serializers.ChoiceField(choices=Rapport.Format.choices)
    parametres = serializers.DictField(required=False, default=dict)

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        try:
            attrs["parametres"] = normaliser_parametres(
                attrs["type"], attrs["format"], attrs["parametres"]
            )
        except ReportValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return attrs


class RapportListQuerySerializer(serializers.Serializer[Any]):
    """Optional class filter for the authenticated actor's report history."""

    classe_id = serializers.UUIDField(required=False)

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class RapportResponseSerializer(serializers.ModelSerializer[Rapport]):
    """Expose report status without filesystem paths or internal request data."""

    download_url = serializers.SerializerMethodField()

    def get_download_url(self, obj: Rapport) -> str | None:
        if obj.etat != Rapport.Etat.TERMINE:
            return None
        from django.urls import reverse

        request = self.context.get("request")
        url = reverse("reports-detail", kwargs={"rapport_id": obj.pk})
        return request.build_absolute_uri(url) if request is not None else url

    class Meta:
        model = Rapport
        fields = (
            "id",
            "type",
            "format",
            "etat",
            "nombre_lignes",
            "cree_le",
            "genere_le",
            "expire_le",
            "code_erreur",
            "download_url",
        )
        read_only_fields = fields
