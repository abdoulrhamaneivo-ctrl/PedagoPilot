"""Routes for platform and class-scoped academic reference data."""

from django.urls import path

from apps.referentiel.api.views import (
    AnneeAcademiqueDetailView,
    AnneeAcademiqueListCreateView,
    CalendrierSemestreCloseView,
    CalendrierSemestreDetailView,
    CalendrierSemestreListCreateView,
    ClasseActivationView,
    ClasseDetailView,
    ClasseListCreateView,
    DirectorModuleListCreateView,
    EnseignantCandidateView,
    EnseignantDetailView,
    EnseignantListCreateView,
    FiliereDetailView,
    FiliereListCreateView,
    InstitutionDetailView,
    InstitutionListCreateView,
    ModuleAliasDetailView,
    ModuleAliasListCreateView,
    ModuleDetailView,
    ModuleListCreateView,
    ReferentielArchiveView,
    VisibleClassListView,
)

urlpatterns = [
    path("referentiel/classes/", VisibleClassListView.as_view(), name="visible-classes"),
    path(
        "admin/referentiels/<str:entity>/<uuid:entity_id>/archive/",
        ReferentielArchiveView.as_view(),
        name="admin-referentiel-archive",
    ),
    path("admin/institutions/", InstitutionListCreateView.as_view(), name="admin-institutions"),
    path(
        "admin/institutions/<uuid:institution_id>/",
        InstitutionDetailView.as_view(),
        name="admin-institution-detail",
    ),
    path("admin/filieres/", FiliereListCreateView.as_view(), name="admin-filieres"),
    path(
        "admin/filieres/<uuid:filiere_id>/",
        FiliereDetailView.as_view(),
        name="admin-filiere-detail",
    ),
    path(
        "admin/annees-academiques/",
        AnneeAcademiqueListCreateView.as_view(),
        name="admin-annees-academiques",
    ),
    path(
        "admin/annees-academiques/<uuid:annee_id>/",
        AnneeAcademiqueDetailView.as_view(),
        name="admin-annee-academique-detail",
    ),
    path("admin/classes/", ClasseListCreateView.as_view(), name="admin-classes"),
    path(
        "admin/classes/<uuid:classe_id>/",
        ClasseDetailView.as_view(),
        name="admin-classe-detail",
    ),
    path(
        "admin/classes/<uuid:classe_id>/activation/",
        ClasseActivationView.as_view(),
        name="admin-classe-activation",
    ),
    path(
        "admin/calendrier/",
        CalendrierSemestreListCreateView.as_view(),
        name="admin-calendrier-semestre",
    ),
    path(
        "admin/calendrier/<uuid:calendrier_id>/",
        CalendrierSemestreDetailView.as_view(),
        name="admin-calendrier-semestre-detail",
    ),
    path(
        "admin/calendrier/<uuid:calendrier_id>/cloture/",
        CalendrierSemestreCloseView.as_view(),
        name="admin-calendrier-semestre-close",
    ),
    path("admin/enseignants/", EnseignantListCreateView.as_view(), name="admin-enseignants"),
    path(
        "admin/enseignants/<uuid:enseignant_id>/",
        EnseignantDetailView.as_view(),
        name="admin-enseignant-detail",
    ),
    path(
        "referentiel/enseignants/candidats/",
        EnseignantCandidateView.as_view(),
        name="referentiel-enseignant-candidat",
    ),
    path("admin/modules/", ModuleListCreateView.as_view(), name="admin-modules"),
    path("referentiel/modules/", DirectorModuleListCreateView.as_view(), name="director-modules"),
    path(
        "admin/modules/<uuid:module_id>/",
        ModuleDetailView.as_view(),
        name="admin-module-detail",
    ),
    path(
        "admin/module-aliases/",
        ModuleAliasListCreateView.as_view(),
        name="admin-module-aliases",
    ),
    path(
        "admin/module-aliases/<uuid:alias_id>/",
        ModuleAliasDetailView.as_view(),
        name="admin-module-alias-detail",
    ),
]
