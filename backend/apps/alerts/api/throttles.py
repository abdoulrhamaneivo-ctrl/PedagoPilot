"""Per-user and per-IP rate limits for recipient alert endpoints."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class AlertsIPThrottle(SimpleRateThrottle):
    """Apply a shared per-source-IP ceiling across alert endpoints."""

    scope = "alerts_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


ALERTS_THROTTLE_CLASSES = (ScopedRateThrottle, AlertsIPThrottle)
