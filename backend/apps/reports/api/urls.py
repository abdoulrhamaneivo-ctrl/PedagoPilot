"""Private report endpoints."""

from django.urls import path

from apps.reports.api.views import ReportCreateView, ReportDetailView

urlpatterns = [
    path("reports/", ReportCreateView.as_view(), name="reports-create"),
    path("reports/<uuid:rapport_id>/", ReportDetailView.as_view(), name="reports-detail"),
]
