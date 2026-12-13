from __future__ import annotations

from typing import Any, NoReturn, Protocol, TypeVar

from django.db import models
from django.db.models import Model, QuerySet

ModelT = TypeVar("ModelT", bound=Model)


class ScopeFilter(Protocol[ModelT]):
    """Object that applies access-scope filters to a model queryset."""

    def filter_queryset(
        self,
        model: type[ModelT],
        queryset: QuerySet[ModelT],
    ) -> QuerySet[ModelT]: ...


class ScopedManagerError(RuntimeError):
    """Raised when a scoped model is queried without an explicit scope."""


class ScopedManager(models.Manager[ModelT]):
    """Require an explicit scope before querying a scoped model."""

    use_in_migrations = True

    def for_scope(self, scope: ScopeFilter[ModelT]) -> QuerySet[ModelT]:
        if scope is None:
            raise ScopedManagerError("A non-None scope is required; use .for_scope(scope).")

        filter_queryset = getattr(scope, "filter_queryset", None)
        if not callable(filter_queryset):
            raise TypeError("scope must provide filter_queryset(model, queryset).")

        queryset = models.Manager.get_queryset(self)
        scoped_queryset = filter_queryset(self.model, queryset)
        if not isinstance(scoped_queryset, QuerySet):
            raise TypeError("scope.filter_queryset(model, queryset) must return a QuerySet.")
        if scoped_queryset.model is not self.model:
            raise TypeError(
                "scope.filter_queryset(model, queryset) must return a QuerySet for this model."
            )
        return scoped_queryset

    def get_queryset(self) -> QuerySet[ModelT]:
        raise ScopedManagerError("Use .for_scope(scope) to query this model manager.")

    def all(self) -> QuerySet[ModelT]:
        raise ScopedManagerError("Use .for_scope(scope).all() to query this model manager.")

    def filter(self, *args: Any, **kwargs: Any) -> QuerySet[ModelT]:
        raise ScopedManagerError("Use .for_scope(scope).filter(...) to query this model manager.")

    def get(self, *args: Any, **kwargs: Any) -> ModelT:
        raise ScopedManagerError("Use .for_scope(scope).get(...) to query this model manager.")

    def raw(
        self,
        raw_query: str,
        params: Any = (),
        translations: Any = None,
        using: str | None = None,
    ) -> NoReturn:
        raise ScopedManagerError(
            "Raw SQL is disabled on scoped managers; use a selector with an explicit scope."
        )
