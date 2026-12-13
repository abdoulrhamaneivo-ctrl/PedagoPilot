"""Enforce sliding idle and absolute limits for authenticated sessions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse
from django.utils import timezone


class SessionActivityMiddleware:
    """Expire a session after inactivity or its absolute lifetime."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user: Any = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = timezone.now().timestamp()
            session = request.session
            started_at = self._timestamp(session.get("_auth_started_at"))
            last_seen_at = self._timestamp(session.get("_auth_last_seen_at"))

            # Login signals normally set these. Initializing missing values from
            # the first authenticated request also fails closed for old sessions.
            started_at = started_at if started_at is not None else now
            last_seen_at = last_seen_at if last_seen_at is not None else started_at
            absolute_limit = settings.AUTH_SESSION_ABSOLUTE_TIMEOUT_SECONDS
            idle_limit = settings.AUTH_SESSION_IDLE_TIMEOUT_SECONDS

            if now - started_at >= absolute_limit or now - last_seen_at >= idle_limit:
                logout(request)
            else:
                session["_auth_started_at"] = started_at
                session["_auth_last_seen_at"] = now
                session.set_expiry(idle_limit)
                session.modified = True

        return self.get_response(request)

    @staticmethod
    def _timestamp(value: object) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            return None
        return float(value)
