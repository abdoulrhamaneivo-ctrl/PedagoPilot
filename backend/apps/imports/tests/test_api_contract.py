"""HTTP response contract tests for private import download links."""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from django.core.signing import TimestampSigner
from django.test import RequestFactory, override_settings

from apps.imports.api.serializers import ImportDocumentResponseSerializer
from apps.imports.models import ImportDocument


@override_settings(IMPORT_DOWNLOAD_URL_TTL_SECONDS=300)
def test_document_response_contains_actor_bound_short_lived_download_route() -> None:
    actor_id = uuid4()
    import_id = uuid4()
    actor = SimpleNamespace(pk=actor_id, is_authenticated=True)
    request = RequestFactory().get("/api/v1/imports/")
    request.user = actor  # type: ignore[attr-defined]
    document = ImportDocument(id=import_id, fichier_chemin="must-never-be-exposed.pdf")

    response = ImportDocumentResponseSerializer(document, context={"request": request}).data

    download_url = urlparse(str(response["fichier_url"]))
    query = parse_qs(download_url.query)
    token = query["token"][0]
    assert download_url.path == f"/api/v1/imports/{import_id}/fichier/"
    assert TimestampSigner(salt="apps.imports.private-download.v1").unsign(
        token,
        max_age=300,
    ) == f"{actor_id}:{import_id}"
    assert response["fichier_url_expire_dans_secondes"] == 300
    assert "fichier_chemin" not in response
    assert "must-never-be-exposed.pdf" not in str(response)
