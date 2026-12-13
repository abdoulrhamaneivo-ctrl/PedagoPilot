"""Dashboard read routes."""

from django.urls import path

from apps.dashboard.api.views import (
    DashboardAttentionView,
    DashboardKpisView,
    DashboardSeriesView,
)

urlpatterns = [
    path("dashboard/kpis/", DashboardKpisView.as_view(), name="dashboard-kpis"),
    path("dashboard/series/", DashboardSeriesView.as_view(), name="dashboard-series"),
    path("dashboard/attention/", DashboardAttentionView.as_view(), name="dashboard-attention"),
]
