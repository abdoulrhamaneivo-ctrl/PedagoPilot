"""Per-user and per-IP limits for assistant conversations and messages."""

from __future__ import annotations

import ipaddress

from django.conf import settings
from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class AssistantIPThrottle(SimpleRateThrottle):
    """Apply a shared IP ceiling without putting request content in the key."""

    scope = "assistant_ip"

    def get_ident(self, request: Request) -> str:
        """Use REMOTE_ADDR unless it is an explicitly trusted forwarding proxy."""
        remote_addr = _normalize_ip(request.META.get("REMOTE_ADDR", ""))
        if remote_addr is None:
            return "unknown"

        trusted_proxies = frozenset(settings.ASSISTANT_TRUSTED_PROXY_IPS)
        if remote_addr not in trusted_proxies:
            # Ignore X-Forwarded-For entirely for direct/untrusted connections.
            return remote_addr

        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if not forwarded:
            return remote_addr
        parts = [part.strip() for part in forwarded.split(",")]
        if len(parts) > 32:
            return remote_addr
        chain = [_normalize_ip(part) for part in parts]
        if not chain or any(part is None for part in chain):
            # Malformed chains do not select an attacker-supplied cache key.
            return remote_addr

        # The trusted proxy list is exact-IP based. Include the direct peer so
        # the right-to-left walk removes proxies even if XFF omits REMOTE_ADDR.
        addresses = [part for part in chain if part is not None] + [remote_addr]
        while addresses and addresses[-1] in trusted_proxies:
            addresses.pop()
        return addresses[-1] if addresses else remote_addr

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


def _normalize_ip(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


ASSISTANT_THROTTLE_CLASSES = (ScopedRateThrottle, AssistantIPThrottle)
