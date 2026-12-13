"""Request and response serializers for timetable imports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast
from urllib.parse import urlencode

from django.conf import settings
from django.core.signing import TimestampSigner
from django.urls import reverse
from rest_framework import serializers

from apps.imports.models import ImportDocument


class StrictRequestSerializer(serializers.Serializer[Any]):
    """Reject misspelled or unsupported fields in write requests."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return cast(dict[str, Any], super().to_internal_value(data))


class ImportUploadRequestSerializer(StrictRequestSerializer):
    fichier = serializers.FileField(write_only=True)
    classe_cible_id = serializers.UUIDField(required=False, allow_null=True)


class ImportListQuerySerializer(StrictRequestSerializer):
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    classe = serializers.UUIDField(required=False)


class ImportReviewRequestSerializer(StrictRequestSerializer):
    decisions_humaines = serializers.JSONField()
    classe_cible_id = serializers.UUIDField(required=False, allow_null=True)


class EmptyImportRequestSerializer(StrictRequestSerializer):
    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if data is None or (isinstance(data, Mapping) and not data):
            return {}
        raise serializers.ValidationError({"unknown_fields": "This operation accepts no body."})


class ImportConfirmationRequestSerializer(StrictRequestSerializer):
    """Optional audited reason supplied when replacing a published week."""

    motif_revision = serializers.CharField(
        required=False,
        allow_blank=False,
        min_length=5,
        max_length=500,
        trim_whitespace=True,
    )


class ImportDocumentResponseSerializer(serializers.ModelSerializer[ImportDocument]):
    fichier_url = serializers.SerializerMethodField()
    fichier_url_expire_dans_secondes = serializers.SerializerMethodField()
    classe_cible_id = serializers.UUIDField(read_only=True, allow_null=True)
    classe_detectee_id = serializers.UUIDField(read_only=True, allow_null=True)

    def get_fichier_url(self, obj: ImportDocument) -> str:
        """Return a short-lived, actor-bound URL to the scoped streaming route."""
        request = self.context.get("request")
        actor = getattr(request, "user", None)
        if request is None or actor is None or not getattr(actor, "is_authenticated", False):
            return ""
        signer = TimestampSigner(salt="apps.imports.private-download.v1")
        token = signer.sign(f"{actor.pk}:{obj.pk}")
        path = reverse("imports-download", kwargs={"import_id": obj.pk})
        url = f"{path}?{urlencode({'token': token})}"
        return cast(str, request.build_absolute_uri(url))

    @staticmethod
    def get_fichier_url_expire_dans_secondes(obj: ImportDocument) -> int:
        del obj
        return int(getattr(settings, "IMPORT_DOWNLOAD_URL_TTL_SECONDS", 300))

    class Meta:
        model = ImportDocument
        fields = (
            "id",
            "classe_cible_id",
            "classe_detectee_id",
            "etat",
            "sha256",
            "resultat_json",
            "decisions_humaines_json",
            "identification",
            "score",
            "anomalies_json",
            "modele_llm",
            "version_prompt",
            "cout_estime",
            "tentatives_analyse",
            "code_erreur",
            "analyse_commencee_le",
            "analyse_terminee_le",
            "confirmee_le",
            "abandonnee_le",
            "fichier_url",
            "fichier_url_expire_dans_secondes",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ImportConfirmationResponseSerializer(serializers.Serializer[Any]):
    document = ImportDocumentResponseSerializer()
    programmation_version_id = serializers.UUIDField()
    programmation_id = serializers.UUIDField()
    programmation_version_numero = serializers.IntegerField()
    programmation_version_statut = serializers.CharField()


class ImportPageResponseSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ImportDocumentResponseSerializer(many=True)
