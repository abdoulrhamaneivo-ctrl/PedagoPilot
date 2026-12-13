"""Request correlation middleware for the REST API."""

from __future__ import annotations

import re
from collections.abc import Callable
from uuid import UUID, uuid4

from django.conf import settings
from django.http import HttpRequest, HttpResponse

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _request_id(candidate: str | None) -> str:
    """Return a safe canonical UUID, replacing malformed client values."""
    if candidate is not None and _UUID_RE.fullmatch(candidate):
        try:
            return str(UUID(candidate))
        except ValueError:
            # Kept as a defensive fallback if UUID parsing changes behavior.
            pass
    return str(uuid4())


class RequestIdMiddleware:
    """Attach a validated request ID to the request and response.

    Only canonical UUID-shaped values are accepted from ``X-Request-ID``. This
    prevents response header injection and keeps the identifier opaque; invalid
    or absent values are replaced with a server-generated UUID.
    """

    header_name = "X-Request-ID"
    meta_name = "HTTP_X_REQUEST_ID"

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request_id = _request_id(request.META.get(self.meta_name))
        request.request_id = request_id  # type: ignore[attr-defined]

        response = self.get_response(request)
        response[self.header_name] = request_id
        return response


class TrustedForwardedProtoMiddleware:
    """Accept X-Forwarded-Proto only from explicitly trusted direct peers."""

    header_name = "HTTP_X_FORWARDED_PROTO"

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.trusted_proxy_ips = frozenset(settings.SECURE_TRUSTED_PROXY_IPS)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.META.get("REMOTE_ADDR") not in self.trusted_proxy_ips:
            request.META.pop(self.header_name, None)
        return self.get_response(request)
