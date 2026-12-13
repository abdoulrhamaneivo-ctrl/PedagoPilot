"""EP-1 account and authentication routes."""

from django.urls import path

from apps.accounts.api.views import (
    AssignmentEndView,
    AssignmentListCreateView,
    AssignmentReopenView,
    CsrfTokenView,
    LoginView,
    LogoutView,
    MeView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    ReauthenticationView,
    UserDetailView,
    UserListCreateView,
    UserPasswordResetView,
    UserReactivateView,
)

urlpatterns = [
    path("auth/csrf/", CsrfTokenView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/reauth/", ReauthenticationView.as_view(), name="auth-reauth"),
    path("auth/password/change/", PasswordChangeView.as_view(), name="auth-password-change"),
    path("auth/password/reset/", PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path(
        "auth/password/reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("me/", MeView.as_view(), name="me"),
    path("admin/utilisateurs/", UserListCreateView.as_view(), name="admin-utilisateurs"),
    path(
        "admin/utilisateurs/<uuid:user_id>/",
        UserDetailView.as_view(),
        name="admin-utilisateur-detail",
    ),
    path(
        "admin/utilisateurs/<uuid:user_id>/reactivate/",
        UserReactivateView.as_view(),
        name="admin-utilisateur-reactivate",
    ),
    path(
        "admin/utilisateurs/<uuid:user_id>/reset-password/",
        UserPasswordResetView.as_view(),
        name="admin-utilisateur-reset-password",
    ),
    path("admin/affectations/", AssignmentListCreateView.as_view(), name="admin-affectations"),
    path(
        "admin/affectations/<uuid:assignment_id>/end/",
        AssignmentEndView.as_view(),
        name="admin-affectation-end",
    ),
    path(
        "admin/affectations/<uuid:assignment_id>/reopen/",
        AssignmentReopenView.as_view(),
        name="admin-affectation-reopen",
    ),
]
