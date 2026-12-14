"""Stable, non-sensitive REST error envelopes."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from django.http import HttpRequest
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


def _safe_stack_summary(exc: Exception) -> str:
    """Log code locations for unexpected failures without logging values or SQL."""
    frames = traceback.extract_tb(exc.__traceback__)[-8:]
    return " > ".join(
        f"{frame.filename.rsplit('/', maxsplit=1)[-1]}:{frame.lineno}:{frame.name}"
        for frame in frames
    )

_SAFE_MESSAGES: dict[int, str] = {
    400: "The request is invalid.",
    401: "Authentication is required or invalid.",
    403: "You do not have permission to perform this action.",
    404: "The requested resource was not found.",
    405: "This method is not allowed.",
    409: "The request conflicts with the current state.",
    422: "The request could not be processed.",
    429: "Too many requests.",
    500: "Une erreur interne est survenue pendant le traitement de la demande.",
}


def _safe_request_id(request: HttpRequest | None) -> str:
    request_id = getattr(request, "request_id", None)
    if isinstance(request_id, str) and request_id:
        return request_id
    return str(uuid4())


def _error_code(exc: Exception, status_code: int) -> str:
    if isinstance(exc, ValidationError):
        return "VALIDATION_ERROR"
    if isinstance(exc, APIException):
        code = getattr(exc, "default_code", None)
        if isinstance(code, str) and code:
            return code.upper()
    return f"HTTP_{status_code}"


def _message(exc: Exception, status_code: int) -> str:
    if isinstance(exc, APIException) and not isinstance(exc, ValidationError):
        detail = exc.detail
        if isinstance(detail, str):
            return detail
    return _SAFE_MESSAGES.get(status_code, "The request could not be completed.")


def _details(data: Any) -> Any:
    """Return JSON-serializable client error details without wrapping them."""
    if isinstance(data, Mapping) and set(data) == {"detail"}:
        return data["detail"]
    return data


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """Convert DRF and unexpected view exceptions to the common error shape.

    Unexpected exceptions intentionally return no exception text or traceback in
    the body. The log records only the exception class and request ID, avoiding
    accidental PII disclosure through log messages.
    """
    request = context.get("request")
    request_id = _safe_request_id(request)
    response = exception_handler(exc, context)

    if response is None:
        status_code = 500
        data: Any = None
        # Do not log `str(exc)` or traceback data here; these can contain input.
        logger.error(
            "Unhandled API exception request_id=%s exception_type=%s method=%s path=%s stack=%s",
            request_id,
            type(exc).__name__,
            getattr(request, "method", ""),
            getattr(request, "path", ""),
            _safe_stack_summary(exc),
        )
        headers: dict[str, str] = {}
    else:
        status_code = response.status_code
        data = response.data
        headers = dict(response.headers)

    payload = {
        "code": _error_code(exc, status_code),
        "message": _message(exc, status_code),
        "details": _details(data),
        "request_id": request_id,
    }
    result = Response(payload, status=status_code, headers=headers)
    result["X-Request-ID"] = request_id
    return result
