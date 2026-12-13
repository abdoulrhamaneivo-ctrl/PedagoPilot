from __future__ import annotations

import hashlib
import time
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.signing import TimestampSigner
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import Affectation, Utilisateur
from apps.imports.models import ImportDocument
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution

TTL = 300
SIGNER = TimestampSigner(salt="apps.imports.private-download.v1")


def make_director_and_class(suffix: str) -> tuple[Utilisateur, Classe]:
    institution = Institution.unscoped.create(nom=f"Ecole {suffix}", aliases=[])
    filiere = Filiere.unscoped.create(
        institution=institution,
        nom=f"Filiere {suffix}",
        code_faculte=f"FS-{suffix}",
    )
    year = AnneeAcademique.unscoped.create(
        libelle=f"26-27-{suffix}",
        date_debut=date(2026, 9, 1),
        date_fin=date(2027, 8, 31),
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L3,
        promotion="2026-2027",
        nom=f"Classe {suffix}",
        aliases=[],
        annee_academique=year,
        est_active=True,
    )
    actor = Utilisateur.objects.create_user(
        email=f"director-{suffix}@example.test",
        password="Correct-Horse-29!",
        nom=f"Director {suffix}",
        role=Utilisateur.Role.DIRECTEUR,
    )
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DIRECTEUR,
        filiere=filiere,
        date_debut=date(2020, 1, 1),
    )
    return actor, classe


def make_import(actor: Utilisateur, classe: Classe) -> ImportDocument:
    digest = hashlib.sha256(uuid4().bytes).hexdigest()
    return ImportDocument.unscoped.create(
        importe_par=actor,
        classe_cible=classe,
        fichier_chemin=f"{uuid4().hex}/{digest}.pdf",
        sha256=digest,
    )


def object_route_requests(import_id: str, actor_id: str) -> tuple[tuple[str, str, dict], ...]:
    signed = SIGNER.sign(f"{actor_id}:{import_id}")
    return (
        ("get", f"/api/v1/imports/{import_id}/", {}),
        (
            "get",
            f"/api/v1/imports/{import_id}/fichier/?{urlencode({'token': signed})}",
            {},
        ),
        ("patch", f"/api/v1/imports/{import_id}/review/", {"decisions_humaines": {}}),
        ("post", f"/api/v1/imports/{import_id}/confirm/", {}),
        ("post", f"/api/v1/imports/{import_id}/discard/", {}),
        ("post", f"/api/v1/imports/{import_id}/retry/", {}),
    )


@pytest.mark.rule("RG-08")
@pytest.mark.rule("RG-16")
@pytest.mark.parametrize("access", ["cross_scope", "admin"])
@pytest.mark.django_db
def test_every_import_object_route_denies_admin_and_conceals_other_scope(access: str) -> None:
    owner, _owner_class = make_director_and_class("owner")
    other, other_class = make_director_and_class("other")
    document = make_import(other, other_class)
    if access == "cross_scope":
        actor = owner
        expected_status = 404
    else:
        actor = Utilisateur.objects.create_user(
            email="platform-admin@example.test",
            password="Correct-Horse-29!",
            nom="Platform Admin",
            role=Utilisateur.Role.ADMIN_PLATEFORME,
        )
        expected_status = 403

    client = APIClient()
    client.force_authenticate(actor)
    for method, url, data in object_route_requests(str(document.pk), str(actor.pk)):
        response = getattr(client, method)(url, data, format="json")
        assert response.status_code == expected_status, (method, url, response.data)


@pytest.mark.rule("RG-16")
@pytest.mark.django_db
def test_import_list_contains_only_current_scope_and_signed_download_links() -> None:
    actor, own_class = make_director_and_class("list-own")
    foreign, foreign_class = make_director_and_class("list-foreign")
    own_document = make_import(actor, own_class)
    make_import(foreign, foreign_class)

    client = APIClient()
    client.force_authenticate(actor)
    response = client.get("/api/v1/imports/")

    assert response.status_code == 200
    assert response.data["count"] == 1
    result = response.data["results"][0]
    assert result["id"] == str(own_document.pk)
    assert result["fichier_url"].startswith("http")
    assert result["fichier_url_expire_dans_secondes"] == TTL
    token = parse_qs(urlparse(result["fichier_url"]).query)["token"][0]
    assert SIGNER.unsign(token, max_age=TTL) == f"{actor.pk}:{own_document.pk}"


@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_signed_download_streams_only_after_token_and_scope_checks(tmp_path: Path) -> None:
    actor, classe = make_director_and_class("download")
    root = tmp_path / "private"
    storage = FileSystemStorage(location=root)
    key = storage.save("object/source.pdf", ContentFile(b"private PDF bytes"))
    digest = hashlib.sha256(b"private PDF bytes").hexdigest()
    document = ImportDocument.unscoped.create(
        importe_par=actor,
        classe_cible=classe,
        fichier_chemin=key,
        sha256=digest,
    )
    client = APIClient()
    client.force_authenticate(actor)

    with override_settings(PRIVATE_IMPORT_ROOT=root, IMPORT_DOWNLOAD_URL_TTL_SECONDS=TTL):
        token = SIGNER.sign(f"{actor.pk}:{document.pk}")
        response = client.get(
            f"/api/v1/imports/{document.pk}/fichier/?{urlencode({'token': token})}"
        )
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == b"private PDF bytes"
        assert response["Content-Type"] == "application/pdf"
        assert response["Cache-Control"] == "private, no-store"
        assert response["X-Content-Type-Options"] == "nosniff"

        mismatched = SIGNER.sign(f"{uuid4()}:{document.pk}")
        expired: str
        current_timestamp = time.time()
        with patch(
            "django.core.signing.time.time",
            return_value=current_timestamp - TTL - 5,
        ):
            expired = SIGNER.sign(f"{actor.pk}:{document.pk}")
        for token_value in (None, "not-a-signature", mismatched, expired):
            query = "" if token_value is None else f"?{urlencode({'token': token_value})}"
            denied = client.get(f"/api/v1/imports/{document.pk}/fichier/{query}")
            assert denied.status_code == 404
