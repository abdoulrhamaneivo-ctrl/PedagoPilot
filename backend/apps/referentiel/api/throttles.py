"""Rate limits for reference-data API traffic."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class ReferentielIPThrottle(SimpleRateThrottle):
    """Apply a shared per-IP ceiling to reference-data routes."""

    scope = "referentiel_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


REFERENCE_THROTTLE_CLASSES = (ScopedRateThrottle, ReferentielIPThrottle)
