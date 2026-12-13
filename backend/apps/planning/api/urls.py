"""Routes for versioned weekly programs and their sessions."""

from django.urls import path

from apps.planning.api.views import (
    ClasseJourView,
    ProgrammationDiffView,
    ProgrammationListView,
    ProgrammationRevisionCreateView,
    ProgrammationVersionConfirmView,
    ProgrammationVersionsView,
    ProgrammationVersionValidateView,
    RevisionConflictResolveView,
    RevisionConflictsView,
    SeanceListView,
)

urlpatterns = [
    path("programmations/", ProgrammationListView.as_view(), name="programmations-list"),
    path(
        "programmations/<uuid:programmation_id>/versions/",
        ProgrammationVersionsView.as_view(),
        name="programmation-versions",
    ),
    path(
        "programmations/<uuid:programmation_id>/revisions/",
        ProgrammationRevisionCreateView.as_view(),
        name="programmation-revisions-create",
    ),
    path(
        "programmations/<uuid:programmation_id>/diff/",
        ProgrammationDiffView.as_view(),
        name="programmation-diff",
    ),
    path(
        "programmations/<uuid:programmation_id>/versions/<uuid:version_id>/validate/",
        ProgrammationVersionValidateView.as_view(),
        name="programmation-version-validate",
    ),
    path(
        "programmations/<uuid:programmation_id>/versions/<uuid:version_id>/confirm/",
        ProgrammationVersionConfirmView.as_view(),
        name="programmation-version-confirm",
    ),
    path("seances/", SeanceListView.as_view(), name="seances-list"),
    path(
        "classes/<uuid:classe_id>/conflits-revision/",
        RevisionConflictsView.as_view(),
        name="classe-revision-conflicts",
    ),
    path(
        "seances/<uuid:seance_id>/resoudre-conflit-revision/",
        RevisionConflictResolveView.as_view(),
        name="seance-revision-conflict-resolve",
    ),
    path(
        "classes/<uuid:classe_id>/jour/<str:date>/",
        ClasseJourView.as_view(),
        name="classe-seances-jour",
    ),
]
