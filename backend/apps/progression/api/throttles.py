"""Per-user and per-IP rate limits for progression actions and reads."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class ProgressionIPThrottle(SimpleRateThrottle):
    """Apply a shared source-IP ceiling across progression endpoints."""

    scope = "progression_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


PROGRESSION_THROTTLE_CLASSES = (ScopedRateThrottle, ProgressionIPThrottle)
