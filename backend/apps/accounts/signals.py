"""Initialize authenticated session lifetime markers on login."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.http import HttpRequest
from django.utils import timezone


@receiver(user_logged_in)
def mark_session_authenticated(
    sender: type[object],
    request: HttpRequest | None,
    user: object,
    **kwargs: object,
) -> None:
    """Start an idle/absolute session clock after Django rotates the session key."""
    del sender, user, kwargs
    if request is None:
        return
    now = timezone.now().timestamp()
    request.session["_auth_started_at"] = now
    request.session["_auth_last_seen_at"] = now
    request.session.set_expiry(settings.AUTH_SESSION_IDLE_TIMEOUT_SECONDS)
