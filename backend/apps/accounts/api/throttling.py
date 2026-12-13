"""More restrictive request limits for authentication endpoints."""

import uuid

from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac
from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.audit.services import write_audit_entry


class LoginRateThrottle(SimpleRateThrottle):
    """Limit login attempts per source IP, including authenticated sessions."""

    scope = "auth_login"
    duration: int

    def allow_request(self, request: Request, view: APIView) -> bool:
        allowed = super().allow_request(request, view)
        if not allowed:
            self._audit_throttled_attempt(request)
        return allowed

    def get_cache_key(self, request: Request, view: APIView) -> str:
        del view
        address = request.META.get("REMOTE_ADDR", "unknown")
        return str(self.cache_format % {"scope": self.scope, "ident": address})

    def _audit_throttled_attempt(self, request: Request) -> None:
        address = request.META.get("REMOTE_ADDR", "")
        digest = salted_hmac(
            "accounts.login.throttled-audit",
            address,
            secret=settings.SECRET_KEY,
        ).hexdigest()
        audit_key = f"auth:login:throttled-audit:{digest}"
        if not cache.add(audit_key, True, timeout=self.duration):
            return
        request_id = getattr(request, "request_id", "")
        write_audit_entry(
            action="AUTH_LOGIN_THROTTLED",
            entity="authentification",
            entity_id=uuid.UUID(hex=digest[:32]),
            request_id=request_id if isinstance(request_id, str) else "",
            ip=address or None,
            after={"result": "THROTTLED"},
        )


class ReauthenticationRateThrottle(UserRateThrottle):
    """Limit password reauthentication attempts per authenticated user."""

    scope = "auth_reauth"


class PasswordResetRateThrottle(SimpleRateThrottle):
    """Limit anonymous reset-link requests by source address."""

    scope = "auth_password_reset"

    def get_cache_key(self, request: Request, view: APIView) -> str:
        del view
        address = request.META.get("REMOTE_ADDR", "unknown")
        return str(self.cache_format % {"scope": self.scope, "ident": address})


class PasswordChangeRateThrottle(UserRateThrottle):
    """Limit signed-in password replacement attempts per account."""

    scope = "auth_password_change"
