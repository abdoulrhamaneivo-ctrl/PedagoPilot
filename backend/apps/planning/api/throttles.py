"""Rate limits for weekly programming reads and revision validation."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class PlanningIPThrottle(SimpleRateThrottle):
    """Apply a shared per-source-IP ceiling across planning endpoints."""

    scope = "planning_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


PLANNING_THROTTLE_CLASSES = (ScopedRateThrottle, PlanningIPThrottle)
