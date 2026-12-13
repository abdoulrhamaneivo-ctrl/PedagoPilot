"""In-app alert routes."""

from django.urls import path

from apps.alerts.api.views import (
    AdminAlertThresholdsView,
    AlertListView,
    AlertMarkReadView,
)

urlpatterns = [
    path(
        "admin/alertes/seuils/",
        AdminAlertThresholdsView.as_view(),
        name="admin-alert-thresholds",
    ),
    path("alertes/", AlertListView.as_view(), name="alertes-list"),
    path("alertes/<uuid:alerte_id>/lue/", AlertMarkReadView.as_view(), name="alertes-mark-read"),
]
