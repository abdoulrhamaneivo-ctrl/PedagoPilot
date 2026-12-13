"""Authenticated routes for uploading, reviewing, and confirming imports."""

from django.urls import path

from apps.imports.api.views import (
    ImportConfirmView,
    ImportDetailView,
    ImportDiscardView,
    ImportDownloadView,
    ImportListCreateView,
    ImportRetryView,
    ImportReviewView,
)

urlpatterns = [
    path("imports/", ImportListCreateView.as_view(), name="imports-list"),
    path("imports/<uuid:import_id>/", ImportDetailView.as_view(), name="imports-detail"),
    path(
        "imports/<uuid:import_id>/fichier/",
        ImportDownloadView.as_view(),
        name="imports-download",
    ),
    path(
        "imports/<uuid:import_id>/review/",
        ImportReviewView.as_view(),
        name="imports-review",
    ),
    path(
        "imports/<uuid:import_id>/confirm/",
        ImportConfirmView.as_view(),
        name="imports-confirm",
    ),
    path(
        "imports/<uuid:import_id>/discard/",
        ImportDiscardView.as_view(),
        name="imports-discard",
    ),
    path(
        "imports/<uuid:import_id>/retry/",
        ImportRetryView.as_view(),
        name="imports-retry",
    ),
]
