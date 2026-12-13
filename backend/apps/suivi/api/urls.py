"""EP-5 declaration and historical-read routes."""

from django.urls import path

from apps.suivi.api.views import (
    DeclarationLotCreateView,
    DeclarationRectificationRequestView,
    DeclarationRectifyView,
    RattrapageCandidatesView,
    RattrapageCreateView,
    SeanceDeclarationHistoryView,
)

urlpatterns = [
    path(
        "admin/rattrapages/disponibles/",
        RattrapageCandidatesView.as_view(),
        name="admin-rattrapages-disponibles",
    ),
    path("admin/rattrapages/", RattrapageCreateView.as_view(), name="admin-rattrapages-create"),
    path("declarations/lots/", DeclarationLotCreateView.as_view(), name="declarations-lot-create"),
    path(
        "declarations/<uuid:declaration_id>/rectifier/",
        DeclarationRectifyView.as_view(),
        name="declarations-rectifier",
    ),
    path(
        "declarations/<uuid:declaration_id>/demande-rectification/",
        DeclarationRectificationRequestView.as_view(),
        name="declarations-demande-rectification",
    ),
    path(
        "seances/<uuid:seance_id>/historique/",
        SeanceDeclarationHistoryView.as_view(),
        name="seances-historique-declarations",
    ),
]
