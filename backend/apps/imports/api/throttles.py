"""Per-user and per-IP limits for import operations."""

from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle


class ImportIPThrottle(SimpleRateThrottle):
    """Apply a shared per-source-IP limit across import routes."""

    scope = "imports_ip"

    def get_cache_key(self, request: Request, view: object) -> str:
        del view
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


IMPORT_THROTTLE_CLASSES = (ScopedRateThrottle, ImportIPThrottle)
