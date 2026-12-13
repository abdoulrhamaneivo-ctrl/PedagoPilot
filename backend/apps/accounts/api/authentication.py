"""Session authentication that preserves the API's explicit 401 contract."""

from django.conf import settings
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import SessionAuthentication
from rest_framework.request import Request


class ApiSessionAuthentication(SessionAuthentication):
    """Use Django sessions and CSRF checks, with a 401 challenge for anonymous calls."""

    def authenticate_header(self, request: Request) -> str:
        del request
        return "Session"


class ApiSessionAuthenticationScheme(OpenApiAuthenticationExtension):  # type: ignore[no-untyped-call]
    """Describe the session cookie used by protected API endpoints."""

    target_class = "apps.accounts.api.authentication.ApiSessionAuthentication"
    name = "sessionAuth"

    def get_security_definition(self, auto_schema: object) -> dict[str, str]:
        del auto_schema
        return {
            "type": "apiKey",
            "in": "cookie",
            "name": settings.SESSION_COOKIE_NAME,
            "description": (
                "Django session cookie. State-changing browser requests also require "
                "the X-CSRFToken header."
            ),
        }
