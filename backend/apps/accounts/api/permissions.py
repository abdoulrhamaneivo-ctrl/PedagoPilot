"""Fail-closed role and object-scope permission for account APIs."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rest_framework.exceptions import NotAuthenticated, NotFound, PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope


class RoleNotAllowed(PermissionDenied):
    default_detail = "Cette fonction n’est pas accessible avec le rôle de votre compte."
    default_code = "ROLE_NOT_ALLOWED"


class ActiveAssignmentRequired(PermissionDenied):
    default_detail = "Votre compte n’a pas d’affectation active. Contactez l’administrateur."
    default_code = "ACTIVE_ASSIGNMENT_REQUIRED"


class PasswordChangeRequired(PermissionDenied):
    default_detail = "Changez votre mot de passe provisoire pour continuer."
    default_code = "PASSWORD_CHANGE_REQUIRED"


class HasScopePermission(BasePermission):
    """Require an active actor, a server-derived scope, and explicit view roles."""

    message = "You do not have permission to perform this action."

    def has_permission(self, request: Request, view: APIView) -> bool:
        actor: Any = getattr(request, "user", None)
        if actor is None or not actor.is_authenticated:
            raise NotAuthenticated("Authentication is required.")
        if not actor.is_active:
            raise NotAuthenticated("This account is inactive.")

        scope = build_scope(actor)
        request.__dict__["scope"] = scope
        allowed_roles = self._required_roles(view)
        if not allowed_roles or scope.role not in allowed_roles:
            raise RoleNotAllowed()
        if getattr(actor, "must_change_password", False) and not getattr(
            view, "allow_password_change_pending", False
        ):
            raise PasswordChangeRequired()
        if not scope.has_access:
            if getattr(view, "allow_empty_scope", False):
                return True
            raise ActiveAssignmentRequired()
        return True

    def has_object_permission(self, request: Request, view: APIView, obj: object) -> bool:
        del view
        scope = getattr(request, "scope", None)
        if not isinstance(scope, Scope) or not scope.has_access:
            raise NotFound("The requested resource was not found.")
        if scope.unrestricted:
            return scope.role == Utilisateur.Role.ADMIN_PLATEFORME

        manager = getattr(type(obj), "objects", None)
        scoped_query = getattr(manager, "for_scope", None)
        object_id = getattr(obj, "pk", None)
        if not callable(scoped_query) or object_id is None:
            return False
        try:
            is_visible = bool(scoped_query(scope).filter(pk=object_id).exists())
        except (TypeError, RuntimeError):
            return False
        if not is_visible:
            raise NotFound("The requested resource was not found.")
        return True

    @staticmethod
    def _required_roles(view: APIView) -> frozenset[str]:
        roles: object = getattr(view, "required_roles", None)
        if isinstance(roles, str):
            return frozenset((roles,))
        if not isinstance(roles, Iterable):
            return frozenset()
        return frozenset(role for role in roles if isinstance(role, str))
