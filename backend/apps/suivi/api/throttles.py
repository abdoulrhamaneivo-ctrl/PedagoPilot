"""Rate limits for declaration reads and sensitive follow-up writes."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class SuiviIPThrottle(SimpleRateThrottle):
    """Apply one shared per-source-IP ceiling across follow-up endpoints."""

    scope = "suivi_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


SUIVI_THROTTLE_CLASSES = (ScopedRateThrottle, SuiviIPThrottle)
