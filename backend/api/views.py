"""Platform-level API endpoints."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


class HealthResponseSerializer(serializers.Serializer[Any]):
    """OpenAPI contract for the public health response."""

    status = serializers.ChoiceField(choices=("ok",))
    request_id = serializers.UUIDField()


@extend_schema(responses={200: HealthResponseSerializer})
@api_view(["GET"])
@permission_classes([AllowAny])
@throttle_classes([])
def health(request: Any) -> Response:
    """Report that the HTTP application is initialized and serving requests.

    Dependency checks belong in container health checks so this public endpoint
    never leaks infrastructure names, connection strings, or exception details.
    It is intentionally exempt from DRF throttles because Render probes it every
    few seconds and the anonymous API limit would otherwise mark the service down.
    """
    request_id = getattr(request, "request_id", None) or str(uuid4())
    return Response({"status": "ok", "request_id": request_id})
