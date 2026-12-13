"""Per-user and per-IP rate limits for report generation and downloads."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class ReportsIPThrottle(SimpleRateThrottle):
    """Apply a shared IP ceiling to report endpoints."""

    scope = "reports_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


REPORTS_THROTTLE_CLASSES = (ScopedRateThrottle, ReportsIPThrottle)
