"""Strict request and privacy-limited assistant response serializers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from rest_framework import serializers

from apps.assistant.models import Conversation


class StrictSerializer(serializers.Serializer[Any]):
    """Reject fields that are not part of the documented assistant contract."""

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(
                    {"unknown_fields": sorted(str(field) for field in unknown)}
                )
        return super().to_internal_value(data)


class ConversationCreateSerializer(StrictSerializer):
    """Accept an empty JSON object when opening a new web conversation."""

    classe_id = serializers.UUIDField(required=False)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if data is None or (isinstance(data, Mapping) and not data):
            return {}
        return cast(dict[str, Any], super().to_internal_value(data))


class AssistantMessageCreateSerializer(StrictSerializer):
    """Validate one bounded natural-language question."""

    message = serializers.CharField(trim_whitespace=False, max_length=3000)


class AssistantIdempotencyKeySerializer(serializers.Serializer[Any]):
    """Parse the required Idempotency-Key UUID header."""

    key = serializers.UUIDField()


class ConversationResponseSerializer(serializers.ModelSerializer[Conversation]):
    """Expose conversation identity and creation time, never transcript internals."""

    class Meta:
        model = Conversation
        fields = ("id", "canal", "cree_le")
        read_only_fields = fields


class ConversationListQuerySerializer(StrictSerializer):
    """Require an explicit class scope for the recent-conversation list."""

    classe_id = serializers.UUIDField()


class ConversationSummarySerializer(serializers.Serializer[Any]):
    """Private conversation metadata for its owner and one authorized class."""

    id = serializers.UUIDField()
    canal = serializers.CharField()
    cree_le = serializers.DateTimeField()
    modifie_le = serializers.DateTimeField()
    classe_ids = serializers.ListField(child=serializers.UUIDField())
    titre = serializers.CharField()


class AssistantHistoryMessageSerializer(serializers.Serializer[Any]):
    """Only user-visible messages; internal tool payloads are never serialized."""

    id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=("user", "assistant"))
    contenu = serializers.CharField()
    cree_le = serializers.DateTimeField()
    sources = serializers.ListField(child=serializers.CharField())


class AssistantHistorySerializer(serializers.Serializer[Any]):
    """Owner-scoped transcript response with no tool arguments or raw tool data."""

    id = serializers.UUIDField()
    canal = serializers.CharField()
    cree_le = serializers.DateTimeField()
    modifie_le = serializers.DateTimeField()
    classe_ids = serializers.ListField(child=serializers.UUIDField())
    messages = AssistantHistoryMessageSerializer(many=True)
