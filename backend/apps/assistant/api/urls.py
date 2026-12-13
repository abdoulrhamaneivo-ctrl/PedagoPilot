"""Web-assistant conversation routes."""

from django.urls import path

from apps.assistant.api.views import (
    AssistantConversationCreateView,
    AssistantConversationDetailView,
    AssistantMessageCreateView,
)

urlpatterns = [
    path(
        "assistant/conversations/",
        AssistantConversationCreateView.as_view(),
        name="assistant-conversations-create",
    ),
    path(
        "assistant/conversations/<uuid:conversation_id>/messages/",
        AssistantMessageCreateView.as_view(),
        name="assistant-conversation-messages",
    ),
    path(
        "assistant/conversations/<uuid:conversation_id>/",
        AssistantConversationDetailView.as_view(),
        name="assistant-conversation-detail",
    ),
]
