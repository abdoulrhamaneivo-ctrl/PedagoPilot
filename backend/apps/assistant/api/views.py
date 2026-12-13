"""Authenticated, scoped web-assistant conversation endpoints."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any, cast
from uuid import UUID

from django.http import Http404, StreamingHttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.serializers import ErrorEnvelopeSerializer
from apps.accounts.models import Utilisateur
from apps.assistant.api.serializers import (
    AssistantHistorySerializer,
    AssistantIdempotencyKeySerializer,
    AssistantMessageCreateSerializer,
    ConversationCreateSerializer,
    ConversationListQuerySerializer,
    ConversationResponseSerializer,
    ConversationSummarySerializer,
)
from apps.assistant.api.throttles import ASSISTANT_THROTTLE_CLASSES
from apps.assistant.domain import AssistantConflictError, AssistantValidationError
from apps.assistant.llm import ProviderNotConfigured
from apps.assistant.services import (
    AssistantHistory,
    AssistantTurn,
    creer_conversation,
    lire_conversation,
    lister_conversations,
    traiter_message,
)

ASSISTANT_ROLES = (Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE)


class AssistantConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Cette clé d'idempotence est déjà utilisée ou le message est en cours."
    default_code = "ASSISTANT_CONFLICT"


class AssistantProviderUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "Le service assistant n'est pas disponible actuellement."
    default_code = "ASSISTANT_PROVIDER_UNAVAILABLE"


def _call(callback: Any, **kwargs: Any) -> Any:
    try:
        return callback(**kwargs)
    except Http404 as exc:
        raise NotFound("La conversation demandée est introuvable.") from exc
    except AssistantValidationError as exc:
        raise ValidationError(str(exc)) from exc
    except AssistantConflictError as exc:
        raise AssistantConflict from exc
    except ProviderNotConfigured as exc:
        raise AssistantProviderUnavailable from exc


def _request_id(request: Request) -> str:
    value = getattr(request, "request_id", None)
    return value if isinstance(value, str) else ""


def _request_ip(request: Request) -> str | None:
    value = request.META.get("REMOTE_ADDR")
    return value if isinstance(value, str) and value else None


def _sse_events(turn: AssistantTurn) -> Iterator[bytes]:
    """Serialize only persisted tool outputs and the final user-facing answer."""
    for call in turn.appels_outils:
        event = {
            "outil": call.get("outil", ""),
            "resultat": call.get("resultat", ""),
        }
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        yield f"event: outil\ndata: {encoded}\n\n".encode()

    answer = {
        "texte": turn.texte,
        "sources": list(turn.sources),
        "etat": turn.etat,
    }
    yield (
        "event: reponse\ndata: "
        + json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
        + "\n\n"
    ).encode("utf-8")
    completed = {
        "conversation_id": str(turn.conversation.pk),
        "message_id": str(turn.message.pk),
        "rejoue": turn.rejoue,
    }
    yield (
        "event: termine\ndata: "
        + json.dumps(completed, ensure_ascii=False, separators=(",", ":"))
        + "\n\n"
    ).encode("utf-8")


def _sse_response(turn: AssistantTurn) -> StreamingHttpResponse:
    """Return the already-persisted turn as a private, unbuffered SSE stream."""
    response = StreamingHttpResponse(
        _sse_events(turn),
        content_type="text/event-stream; charset=utf-8",
    )
    response["Cache-Control"] = "private, no-store, no-cache, max-age=0, must-revalidate"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Accel-Buffering"] = "no"
    return response


def _history_payload(history: AssistantHistory) -> dict[str, Any]:
    """Build a transcript from user-visible rows, omitting internal tool messages."""
    visible: list[dict[str, Any]] = []
    pending_sources: set[str] = set()
    for message in history.messages:
        if message.role == "TOOL":
            if message.outil:
                pending_sources.add(message.outil)
            continue
        if message.role == "USER":
            visible.append(
                {
                    "id": message.pk,
                    "role": "user",
                    "contenu": message.contenu,
                    "cree_le": message.cree_le,
                    "sources": [],
                }
            )
            pending_sources.clear()
            continue
        if message.role == "ASSISTANT" and message.contenu.strip():
            visible.append(
                {
                    "id": message.pk,
                    "role": "assistant",
                    "contenu": message.contenu,
                    "cree_le": message.cree_le,
                    "sources": sorted(pending_sources),
                }
            )
            pending_sources.clear()

    conversation = history.conversation
    # Conversation.classes_scope is a related manager backed by ScopedManager.
    # Accessing it directly raises ScopedManagerError; use its through table here
    # because visibility was already checked by lire_conversation().
    scope_relation = type(conversation).classes_scope.through
    return {
        "id": conversation.pk,
        "canal": conversation.canal,
        "cree_le": conversation.cree_le,
        "modifie_le": conversation.modifie_le,
        "classe_ids": sorted(
            scope_relation.objects.filter(conversation_id=conversation.pk).values_list(
                "classe_id", flat=True
            ),
            key=str,
        ),
        "messages": visible,
    }


class AssistantConversationCreateView(APIView):
    permission_classes = (HasScopePermission,)
    parser_classes = (JSONParser,)
    throttle_classes = ASSISTANT_THROTTLE_CLASSES
    throttle_scope = "assistant_conversation_create"
    required_roles = ASSISTANT_ROLES

    def get_throttles(self) -> list[Any]:
        # Opening the page/listing chats is inexpensive and happens on refresh;
        # only creation is charged against the conversation-creation budget.
        self.throttle_scope = (
            "assistant_conversation_read"
            if self.request.method == "GET"
            else "assistant_conversation_create"
        )
        return super().get_throttles()

    @extend_schema(
        operation_id="assistant_conversation_create",
        description="Create a private web-assistant conversation for the authenticated actor.",
        request=ConversationCreateSerializer,
        responses={
            201: ConversationResponseSerializer,
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-request-fields": True,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = ConversationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        conversation = _call(
            creer_conversation,
            actor=cast(Utilisateur, request.user),
            class_id=serializer.validated_data.get("classe_id"),
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        response = Response(
            ConversationResponseSerializer(conversation).data,
            status=status.HTTP_201_CREATED,
        )
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(
        operation_id="assistant_conversation_list",
        description="List the authenticated actor's recent conversations for one visible class.",
        parameters=[
            OpenApiParameter(
                name="classe_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=True,
            )
        ],
        responses={
            200: ConversationSummarySerializer(many=True),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
        },
        extensions={"x-required-roles": ["DIRECTEUR", "DELEGUE"], "x-scope-enforced": True},
    )
    def get(self, request: Request) -> Response:
        query = ConversationListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        summaries = _call(
            lister_conversations,
            actor=cast(Utilisateur, request.user),
            class_id=query.validated_data["classe_id"],
        )
        payload = [
            {
                "id": item.conversation.pk,
                "canal": item.conversation.canal,
                "cree_le": item.conversation.cree_le,
                "modifie_le": item.conversation.modifie_le,
                "classe_ids": item.class_ids,
                "titre": item.title,
            }
            for item in summaries
        ]
        response = Response(ConversationSummarySerializer(payload, many=True).data)
        response["Cache-Control"] = "private, no-store"
        return response


class AssistantConversationDetailView(APIView):
    permission_classes = (HasScopePermission,)
    throttle_classes = ASSISTANT_THROTTLE_CLASSES
    throttle_scope = "assistant_conversation_read"
    required_roles = ASSISTANT_ROLES

    @extend_schema(
        operation_id="assistant_conversation_read",
        description=(
            "Read the authenticated owner's recent user-visible transcript. Tool arguments and "
            "raw tool results are never returned; revoked historical class scopes hide the chat."
        ),
        responses={
            200: AssistantHistorySerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
        extensions={"x-required-roles": ["DIRECTEUR", "DELEGUE"], "x-scope-enforced": True},
    )
    def get(self, request: Request, conversation_id: UUID) -> Response:
        history = _call(
            lire_conversation,
            actor=cast(Utilisateur, request.user),
            conversation_id=conversation_id,
        )
        response = Response(AssistantHistorySerializer(_history_payload(history)).data)
        response["Cache-Control"] = "private, no-store"
        return response


class AssistantMessageCreateView(APIView):
    permission_classes = (HasScopePermission,)
    parser_classes = (JSONParser,)
    throttle_classes = ASSISTANT_THROTTLE_CLASSES
    throttle_scope = "assistant_message_create"
    required_roles = ASSISTANT_ROLES

    @extend_schema(
        operation_id="assistant_message_create",
        description=(
            "Process one bounded user message and return persisted tool, answer and completion "
            "events as a private Server-Sent Events stream. The Idempotency-Key header is required."
        ),
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ],
        request=AssistantMessageCreateSerializer,
        responses={
            (200, "text/event-stream"): OpenApiResponse(
                response=OpenApiTypes.STR,
                description=(
                    "SSE events named outil, reponse and termine. All conversation and tool "
                    "results are persisted before the stream is returned."
                ),
            ),
            400: ErrorEnvelopeSerializer,
            401: ErrorEnvelopeSerializer,
            403: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
        extensions={
            "x-required-roles": ["DIRECTEUR", "DELEGUE"],
            "x-scope-enforced": True,
            "x-strict-request-fields": True,
            "x-idempotency-header": "Idempotency-Key",
        },
    )
    def post(self, request: Request, conversation_id: UUID) -> StreamingHttpResponse:
        serializer = AssistantMessageCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_key = request.headers.get("Idempotency-Key", "")
        key_serializer = AssistantIdempotencyKeySerializer(data={"key": raw_key})
        key_serializer.is_valid(raise_exception=True)
        payload = cast(dict[str, Any], serializer.validated_data)
        idempotency_key = cast(UUID, key_serializer.validated_data["key"])
        turn = _call(
            traiter_message,
            actor=cast(Utilisateur, request.user),
            conversation_id=conversation_id,
            contenu=payload["message"],
            cle_idempotence=idempotency_key,
            request_id=_request_id(request),
            ip=_request_ip(request),
        )
        return _sse_response(cast(AssistantTurn, turn))
