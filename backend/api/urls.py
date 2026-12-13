"""HTTP routes for platform-level API endpoints."""

from django.urls import include, path

from api.views import health

urlpatterns = [
    path("health/", health, name="health"),
    path("api/v1/", include("apps.accounts.api.urls")),
    path("api/v1/", include("apps.audit.api.urls")),
    path("api/v1/", include("apps.referentiel.api.urls")),
    path("api/v1/", include("apps.imports.api.urls")),
    path("api/v1/", include("apps.planning.api.urls")),
    path("api/v1/", include("apps.suivi.api.urls")),
    path("api/v1/", include("apps.progression.api.urls")),
    path("api/v1/", include("apps.alerts.api.urls")),
    path("api/v1/", include("apps.dashboard.api.urls")),
    path("api/v1/", include("apps.reports.api.urls")),
    path("api/v1/", include("apps.assistant.api.urls")),
]
