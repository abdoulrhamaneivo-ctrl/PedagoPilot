from __future__ import annotations

from uuid import UUID

import pytest
from django.test import Client, RequestFactory
from rest_framework.exceptions import ValidationError

from api.exceptions import api_exception_handler


@pytest.mark.django_db
def test_health_returns_ok_with_correlated_request_id() -> None:
    response = Client().get("/health/")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    request_id = UUID(response.json()["request_id"])
    assert str(request_id) == response["X-Request-ID"]


@pytest.mark.django_db
def test_health_preserves_a_valid_request_id() -> None:
    request_id = "8d7802f4-c34e-4ac8-90f5-93cbe2aa746f"

    response = Client().get("/health/", HTTP_X_REQUEST_ID=request_id)

    assert response.status_code == 200
    assert response["X-Request-ID"] == request_id
    assert response.json()["request_id"] == request_id


@pytest.mark.django_db
def test_health_replaces_a_malformed_request_id() -> None:
    response = Client().get("/health/", HTTP_X_REQUEST_ID="not-a-uuid\r\nInjected: yes")

    assert response.status_code == 200
    generated_id = UUID(response["X-Request-ID"])
    assert str(generated_id) == response.json()["request_id"]
    assert response["X-Request-ID"] != "not-a-uuid\r\nInjected: yes"


def test_validation_exception_has_the_normalized_error_shape() -> None:
    request = RequestFactory().post("/api/v1/example/")
    request.request_id = "0da1f78e-f1a0-4f28-b7c4-35fda48c3971"

    response = api_exception_handler(
        ValidationError({"field": ["This field is required."]}),
        {"request": request},
    )

    assert response is not None
    assert response.status_code == 400
    assert set(response.data) == {"code", "message", "details", "request_id"}
    assert response.data["code"] == "VALIDATION_ERROR"
    assert response.data["request_id"] == request.request_id
    assert response["X-Request-ID"] == request.request_id
    assert response.data["details"] == {"field": ["This field is required."]}


def test_unexpected_exception_does_not_leak_exception_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    request = RequestFactory().get("/api/v1/example/")
    request.request_id = "e8b86049-f500-4cba-8ce4-f791d163807d"
    secret_input = "private-personal-data"

    response = api_exception_handler(
        RuntimeError(secret_input),
        {"request": request},
    )

    assert response.status_code == 500
    assert response.data == {
        "code": "HTTP_500",
        "message": "The request could not be completed.",
        "details": None,
        "request_id": request.request_id,
    }
    assert secret_input not in str(response.data)
    assert secret_input not in caplog.text
