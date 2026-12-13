"""Audit routes."""

from django.urls import path

from apps.audit.api.views import AuditLogListView

urlpatterns = [
    path("admin/audit/", AuditLogListView.as_view(), name="admin-audit-list"),
]
