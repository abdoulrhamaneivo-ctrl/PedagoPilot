"""Strict request and privacy-limited response serializers for EP-5."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from apps.suivi.models import Declaration, DeclarationLot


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


class DeclarationItemRequestSerializer(StrictSerializer):
    """One status and optional effective make-up slot in a signed daily batch."""

    seance_id = serializers.UUIDField()
    statut = serializers.ChoiceField(choices=Declaration.Statut.choices)
    observation = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    date_report = serializers.DateField(required=False, allow_null=True)
    heure_debut_report = serializers.TimeField(required=False, allow_null=True)
    heure_fin_report = serializers.TimeField(required=False, allow_null=True)


class DeclarationLotRequestSerializer(StrictSerializer):
    """Request to confirm and sign one same-class, same-date declaration batch."""

    classe_id = serializers.UUIDField()
    date = serializers.DateField()
    declarations = DeclarationItemRequestSerializer(many=True, allow_empty=False)
    cle_idempotence = serializers.UUIDField()
    reauth_token = serializers.CharField(write_only=True, trim_whitespace=False, max_length=2048)


class DeclarationRectifyRequestSerializer(StrictSerializer):
    """Request for a signed, linked correction to a current declaration."""

    statut = serializers.ChoiceField(choices=Declaration.Statut.choices)
    observation = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    date_report = serializers.DateField(required=False, allow_null=True)
    heure_debut_report = serializers.TimeField(required=False, allow_null=True)
    heure_fin_report = serializers.TimeField(required=False, allow_null=True)
    motif_rectification = serializers.CharField(max_length=1000)
    cle_idempotence = serializers.UUIDField()
    reauth_token = serializers.CharField(write_only=True, trim_whitespace=False, max_length=2048)


class DeclarationCorrectionRequestSerializer(StrictSerializer):
    """Director request that a delegate correct a prior declaration."""

    motif = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class DeclarationHistoryQuerySerializer(StrictSerializer):
    """Bounded pagination controls for one declaration history."""

    page = serializers.IntegerField(required=False, min_value=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=100)


class DeclarationResponseSerializer(serializers.ModelSerializer[Declaration]):
    """Expose signed declaration facts without raw signature snapshots or request metadata."""

    seance_id = serializers.UUIDField(read_only=True)
    lot_id = serializers.UUIDField(read_only=True)
    declare_par_id = serializers.UUIDField(read_only=True)
    rectifie_declaration_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Declaration
        fields = (
            "id",
            "seance_id",
            "lot_id",
            "statut",
            "observation",
            "date_report",
            "heure_debut_report",
            "heure_fin_report",
            "version",
            "est_courante",
            "tardive",
            "rectifie_declaration_id",
            "motif_rectification",
            "declare_par_id",
            "declare_le",
            "signature_hash",
            "signature_schema_version",
        )
        read_only_fields = fields


class DeclarationLotResponseSerializer(serializers.Serializer[Any]):
    """Safe result envelope for an idempotent signing batch."""

    id = serializers.UUIDField()
    classe_id = serializers.UUIDField()
    date = serializers.DateField()
    signe_le = serializers.DateTimeField()
    methode_auth = serializers.ChoiceField(choices=DeclarationLot.MethodeAuth.choices)
    declarations = DeclarationResponseSerializer(many=True)


class DeclarationHistoryResponseSerializer(serializers.Serializer[Any]):
    """Bounded page of history entries for one visible stable session."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = DeclarationResponseSerializer(many=True)


class DeclarationCorrectionAcceptedSerializer(serializers.Serializer[Any]):
    accepted = serializers.BooleanField()
    message = serializers.CharField()


class RattrapageQuerySerializer(StrictSerializer):
    """Bounded period and class selection for the platform-admin backfill screen."""

    classe_id = serializers.UUIDField()
    du = serializers.DateField()
    au = serializers.DateField()
    page = serializers.IntegerField(required=False, min_value=1)
    inclure_saisies = serializers.BooleanField(required=False, default=False)


class RattrapageItemRequestSerializer(StrictSerializer):
    """One past-session status, optionally linked to an immutable correction."""

    seance_id = serializers.UUIDField()
    statut = serializers.ChoiceField(choices=Declaration.Statut.choices)
    observation = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    rectifie_rattrapage_id = serializers.UUIDField(required=False, allow_null=True)


class RattrapageBatchRequestSerializer(StrictSerializer):
    """Admin batch with a required provenance note and an idempotency key."""

    classe_id = serializers.UUIDField()
    motif = serializers.CharField(min_length=10, max_length=1000, trim_whitespace=True)
    declarations = RattrapageItemRequestSerializer(many=True, allow_empty=False)
    cle_idempotence = serializers.UUIDField()


class RattrapageCandidateResponseSerializer(serializers.Serializer[Any]):
    seance_id = serializers.UUIDField()
    date = serializers.DateField()
    heure_debut = serializers.TimeField()
    heure_fin = serializers.TimeField()
    duree_minutes = serializers.IntegerField()
    numero_semaine = serializers.IntegerField()
    module = serializers.CharField()
    enseignant = serializers.CharField()
    statut = serializers.ChoiceField(choices=Declaration.Statut.choices, allow_null=True)
    origine = serializers.CharField()
    rattrapage_id = serializers.UUIDField(allow_null=True)
    cree_le = serializers.DateTimeField(allow_null=True)
    acteur = serializers.CharField()
    observation = serializers.CharField()
    peut_saisir = serializers.BooleanField()


class RattrapageCandidatePageResponseSerializer(serializers.Serializer[Any]):
    """Paginated envelope returned by the historical-session candidate endpoint."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = RattrapageCandidateResponseSerializer(many=True)


class RattrapageEntryResponseSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField()
    seance_id = serializers.UUIDField()
    statut = serializers.ChoiceField(choices=Declaration.Statut.choices)
    observation = serializers.CharField()
    version = serializers.IntegerField()
    est_courante = serializers.BooleanField()
    rectifie_rattrapage_id = serializers.UUIDField(allow_null=True)
    motif_rectification = serializers.CharField()


class RattrapageBatchResponseSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField()
    classe_id = serializers.UUIDField()
    cree_par_id = serializers.UUIDField()
    cree_le = serializers.DateTimeField()
    motif = serializers.CharField()
    rattrapages = RattrapageEntryResponseSerializer(many=True)
