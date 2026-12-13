"""Progression metrics and module lifecycle routes."""

from django.urls import path

from apps.progression.api.views import (
    ExamCancelView,
    ExamComposeView,
    ExamListCreateView,
    ModuleDetailView,
    ModuleListView,
    ModuleReopenView,
    ModuleSignalEndView,
)

urlpatterns = [
    path("examens/", ExamListCreateView.as_view(), name="examens-list-create"),
    path(
        "examens/<uuid:exam_id>/composer/",
        ExamComposeView.as_view(),
        name="examens-composer",
    ),
    path(
        "examens/<uuid:exam_id>/annuler/",
        ExamCancelView.as_view(),
        name="examens-annuler",
    ),
    path("modules/", ModuleListView.as_view(), name="modules-progression-list"),
    path(
        "modules/<uuid:module_id>/",
        ModuleDetailView.as_view(),
        name="modules-progression-detail",
    ),
    path(
        "modules/<uuid:module_id>/signaler-fin/",
        ModuleSignalEndView.as_view(),
        name="modules-signaler-fin",
    ),
    path(
        "modules/<uuid:module_id>/rouvrir/",
        ModuleReopenView.as_view(),
        name="modules-rouvrir",
    ),
]
