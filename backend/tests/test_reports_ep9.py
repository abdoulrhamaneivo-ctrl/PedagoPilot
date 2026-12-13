from __future__ import annotations

import io
import uuid
from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

import openpyxl
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Affectation, Utilisateur
from apps.planning.models import ProgrammationHebdo, ProgrammationVersion
from apps.referentiel.models import (
    AnneeAcademique,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleEnseignant,
)
from apps.reports.models import Rapport
from apps.suivi.models import Declaration

REPORTS_URL = "/api/v1/reports/"


def _user(label: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=f"{label}-{uuid.uuid4().hex[:10]}@example.test",
        password="Correct-Horse-29!",
        nom=f"Compte {label}",
        role=role,
    )


def _class(
    suffix: str,
    *,
    institution: Institution | None = None,
    filiere: Filiere | None = None,
    annee: AnneeAcademique | None = None,
) -> dict[str, Any]:
    today = timezone.localdate()
    institution = institution or Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = filiere or Filiere.unscoped.create(
        institution=institution,
        nom=f"Filière {suffix}",
    )
    annee = annee or AnneeAcademique.unscoped.create(
        libelle=f"R{uuid.uuid4().hex[:12]}",
        date_debut=today - timedelta(days=180),
        date_fin=today + timedelta(days=180),
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion=f"{today.year}-{today.year + 1}",
        nom=f"Groupe {suffix}",
        annee_academique=annee,
        est_active=True,
        active_depuis=annee.date_debut,
    )
    module = Module.unscoped.create(
        classe=classe,
        semestre=1,
        code=f"RPT-{uuid.uuid4().hex[:8]}",
        intitule_officiel=f"Module {suffix}",
        intitule_normalise=f"module {suffix}".casefold(),
        volume_minutes=120,
        statut=Module.Statut.NON_COMMENCE,
    )
    return {
        "institution": institution,
        "filiere": filiere,
        "annee": annee,
        "classe": classe,
        "module": module,
    }


def _client(actor: Utilisateur) -> APIClient:
    client = APIClient()
    client.force_login(actor)
    return client


def _assign(actor: Utilisateur, role: str, classe: Classe) -> Affectation:
    return Affectation.unscoped.create(
        utilisateur=actor,
        role=role,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )


def _create_report(
    client: APIClient,
    type_rapport: str,
    format_rapport: str,
    parametres: dict[str, object],
    *,
    key: uuid.UUID | None = None,
) -> Any:
    return client.post(
        REPORTS_URL,
        {"type": type_rapport, "format": format_rapport, "parametres": parametres},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(key or uuid.uuid4()),
    )


@pytest.fixture(autouse=True)
def private_report_root(tmp_path: Any, settings: Any) -> None:
    settings.REPORTS_ROOT = tmp_path / "private-reports"
    settings.REPORTS_RETENTION_DAYS = None


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-44")
def test_director_and_delegate_can_create_scoped_reports_but_admin_cannot() -> None:
    data = _class("roles")
    delegate = _user("delegate", Utilisateur.Role.DELEGUE)
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    admin = _user("admin", Utilisateur.Role.ADMIN_PLATEFORME)
    _assign(delegate, Affectation.Role.DELEGUE, data["classe"])
    _assign(director, Affectation.Role.DIRECTEUR, data["classe"])
    params = {"du": "2026-01-01", "au": "2026-01-31", "classe": str(data["classe"].pk)}

    director_response = _create_report(
        _client(director), Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params
    )
    delegate_response = _create_report(
        _client(delegate), Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params
    )
    admin_response = _create_report(
        _client(admin), Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params
    )

    assert director_response.status_code in {201, 202}
    assert delegate_response.status_code in {201, 202}
    assert admin_response.status_code == 403
    for response, actor in ((director_response, director), (delegate_response, delegate)):
        report = Rapport.unscoped.get(pk=response.data["id"])
        assert report.genere_par_id == actor.pk
        relation = Rapport.classes_scope.through
        assert set(
            relation.objects.filter(rapport_id=report.pk).values_list("classe_id", flat=True)
        ) == {data["classe"].pk}
        assert "fichier_cle" not in response.data


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-44")
def test_director_can_export_all_authorized_classes_to_branded_xlsx() -> None:
    first = _class("all-classes-a")
    second = _class(
        "all-classes-b",
        institution=first["institution"],
        filiere=first["filiere"],
        annee=first["annee"],
    )
    director = _user("director-all-classes", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, first["classe"])
    _assign(director, Affectation.Role.DIRECTEUR, second["classe"])

    created = _create_report(
        _client(director),
        Rapport.Type.BILAN_PERIODE,
        Rapport.Format.XLSX,
        {"du": "2026-01-01", "au": "2026-01-31"},
    )
    assert created.status_code in {201, 202}, created.data
    report = Rapport.unscoped.get(pk=created.data["id"])
    assert report.etat == Rapport.Etat.TERMINE

    downloaded = _client(director).get(f"{REPORTS_URL}{report.pk}/")
    assert downloaded.status_code == 200
    workbook = openpyxl.load_workbook(io.BytesIO(b"".join(downloaded.streaming_content)))
    assert workbook.sheetnames == ["Synthèse globale", first["classe"].nom, second["classe"].nom]
    assert all(sheet._images for sheet in workbook.worksheets)
    assert first["module"].intitule_officiel in " ".join(
        str(cell.value or "") for row in workbook[first["classe"].nom].iter_rows() for cell in row
    )
    assert second["module"].intitule_officiel in " ".join(
        str(cell.value or "") for row in workbook[second["classe"].nom].iter_rows() for cell in row
    )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-44")
def test_report_create_rejects_unknown_filters_and_hides_foreign_class() -> None:
    local = _class("local")
    foreign = _class("foreign")
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, local["classe"])
    client = _client(director)

    unknown = _create_report(
        client,
        Rapport.Type.BILAN_PERIODE,
        Rapport.Format.PDF,
        {"du": "2026-01-01", "au": "2026-01-31", "private": "secret"},
    )
    foreign_class = _create_report(
        client,
        Rapport.Type.BILAN_HEBDOMADAIRE,
        Rapport.Format.PDF,
        {
            "classe": str(foreign["classe"].pk),
            "annee": str(foreign["annee"].pk),
            "semaine": 1,
        },
    )

    assert unknown.status_code == 400
    assert foreign_class.status_code == 404


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-44")
def test_report_idempotency_replays_same_request_and_conflicts_on_changed_content() -> None:
    data = _class("idempotency")
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, data["classe"])
    client = _client(director)
    key = uuid.uuid4()
    params = {"du": "2026-01-01", "au": "2026-01-31", "classe": str(data["classe"].pk)}

    first = _create_report(client, Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params, key=key)
    replay = _create_report(client, Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params, key=key)
    conflict = _create_report(
        client,
        Rapport.Type.BILAN_PERIODE,
        Rapport.Format.PDF,
        {**params, "au": "2026-02-01"},
        key=key,
    )

    assert first.status_code in {201, 202}
    assert replay.status_code in {201, 202}
    assert replay.data["id"] == first.data["id"]
    assert conflict.status_code == 409
    assert Rapport.unscoped.filter(genere_par=director, cle_idempotence=key).count() == 1


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-44")
def test_report_download_is_owner_only_and_rechecks_every_saved_class() -> None:
    first = _class("owner-a")
    second = _class(
        "owner-b",
        institution=first["institution"],
        filiere=first["filiere"],
        annee=first["annee"],
    )
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    other = _user("other-director", Utilisateur.Role.DIRECTEUR)
    assignment_a = _assign(director, Affectation.Role.DIRECTEUR, first["classe"])
    assignment_b = _assign(director, Affectation.Role.DIRECTEUR, second["classe"])
    _assign(other, Affectation.Role.DIRECTEUR, first["classe"])
    params = {"du": "2026-01-01", "au": "2026-01-31"}
    created = _create_report(
        _client(director), Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params
    )
    assert created.status_code in {201, 202}

    report_id = created.data["id"]
    assert _client(other).get(f"{REPORTS_URL}{report_id}/").status_code == 404

    assignment_b.date_fin = timezone.localdate() - timedelta(days=1)
    assignment_b.save(update_fields=("date_fin", "updated_at"))
    assert _client(director).get(f"{REPORTS_URL}{report_id}/").status_code == 404
    assert assignment_a.date_fin is None


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-30")
@pytest.mark.parametrize(
    ("type_rapport", "format_rapport", "extra"),
    [
        (
            Rapport.Type.BILAN_HEBDOMADAIRE,
            Rapport.Format.PDF,
            lambda data, teacher: {
                "classe": str(data["classe"].pk),
                "annee": str(data["annee"].pk),
                "semaine": 53,
            },
        ),
        (
            Rapport.Type.BILAN_PERIODE,
            Rapport.Format.XLSX,
            lambda data, teacher: {"du": "2026-01-01", "au": "2026-01-31"},
        ),
        (
            Rapport.Type.FICHE_MODULE,
            Rapport.Format.PDF,
            lambda data, teacher: {"module": str(data["module"].pk)},
        ),
        (
            Rapport.Type.RAPPORT_ENSEIGNANT,
            Rapport.Format.XLSX,
            lambda data, teacher: {"enseignant": str(teacher.pk)},
        ),
        (
            Rapport.Type.HEURES_NON_DISPENSEES,
            Rapport.Format.CSV,
            lambda data, teacher: {"du": "2026-01-01", "au": "2026-01-31"},
        ),
        (
            Rapport.Type.JOURNAL_DECLARATIONS,
            Rapport.Format.PDF,
            lambda data, teacher: {"du": "2026-01-01", "au": "2026-01-31"},
        ),
        (
            Rapport.Type.COMPARAISON,
            Rapport.Format.PDF,
            lambda data, teacher: {
                "mode_comparaison": "SEMAINES",
                "classe": str(data["classe"].pk),
                "annee": str(data["annee"].pk),
                "semaine_a": 1,
                "semaine_b": 53,
            },
        ),
    ],
)
def test_report_families_generate_private_downloads_with_traceability_metadata(
    type_rapport: str,
    format_rapport: str,
    extra: Any,
) -> None:
    data = _class(f"family-{type_rapport}")
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, data["classe"])
    teacher = Enseignant.objects.create(
        nom_complet=f"Enseignant {uuid.uuid4().hex[:8]}",
        nom_normalise=f"enseignant {uuid.uuid4().hex[:8]}",
    )
    ModuleEnseignant.objects.create(module=data["module"], enseignant=teacher)

    created = _create_report(_client(director), type_rapport, format_rapport, extra(data, teacher))
    assert created.status_code in {201, 202}
    report_id = created.data["id"]
    report = Rapport.unscoped.get(pk=report_id)
    assert report.etat == Rapport.Etat.TERMINE
    assert report.expire_le is None

    downloaded = _client(director).get(f"{REPORTS_URL}{report_id}/")
    assert downloaded.status_code == 200
    assert downloaded["Cache-Control"] == "private, no-store"
    assert downloaded["X-Content-Type-Options"] == "nosniff"
    assert downloaded["Content-Disposition"].startswith("attachment;")
    assert len(b"".join(downloaded.streaming_content)) > 0


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-30")
def test_version_comparison_requires_two_scoped_versions_from_same_class() -> None:
    data = _class("versions")
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, data["classe"])
    programmation = ProgrammationHebdo.unscoped.create(
        classe=data["classe"],
        annee_academique=data["annee"],
        numero_semaine=1,
        date_debut=date(2026, 1, 5),
        date_fin=date(2026, 1, 11),
    )
    version_a = ProgrammationVersion.unscoped.create(
        programmation=programmation,
        numero_version=1,
        cree_par=director,
        statut=ProgrammationVersion.Statut.BROUILLON,
    )
    version_b = ProgrammationVersion.unscoped.create(
        programmation=programmation,
        numero_version=2,
        cree_par=director,
        statut=ProgrammationVersion.Statut.BROUILLON,
    )

    response = _create_report(
        _client(director),
        Rapport.Type.COMPARAISON,
        Rapport.Format.PDF,
        {
            "mode_comparaison": "VERSIONS",
            "version_a": str(version_a.pk),
            "version_b": str(version_b.pk),
        },
    )
    assert response.status_code in {201, 202}
    assert Rapport.unscoped.get(pk=response.data["id"]).etat == Rapport.Etat.TERMINE


@pytest.mark.django_db
@pytest.mark.integration
def test_report_over_two_thousand_rows_is_queued(django_capture_on_commit_callbacks: Any) -> None:
    data = _class("async")
    director = _user("director", Utilisateur.Role.DIRECTEUR)
    _assign(director, Affectation.Role.DIRECTEUR, data["classe"])
    params = {"du": "2026-01-01", "au": "2026-01-31", "classe": str(data["classe"].pk)}

    with (
        patch("apps.reports.services._count_report_rows", return_value=2001),
        patch("apps.reports.services._enqueue_report") as enqueue,
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = _create_report(
            _client(director), Rapport.Type.BILAN_PERIODE, Rapport.Format.PDF, params
        )

    assert response.status_code == 202
    report = Rapport.unscoped.get(pk=response.data["id"])
    assert report.etat == Rapport.Etat.EN_ATTENTE
    assert report.nombre_lignes == 2001
    enqueue.assert_called_once_with(report.pk)


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-30")
def test_signed_declaration_journal_is_read_only() -> None:
    from tests.test_suivi_ep5 import get_reauth_token, lot_payload, session_fixture

    env = session_fixture("signed-journal")
    delegate = env["delegate"]
    client = env["client"]
    data_class = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(delegate, Utilisateur)
    assert isinstance(client, APIClient)
    assert isinstance(data_class, Classe)
    signed_on = env["session_date"]
    token = get_reauth_token(client)
    signed = client.post(
        "/api/v1/declarations/lots/",
        lot_payload(data_class, occurrence, token=token, session_date=signed_on),
        format="json",
    )
    assert signed.status_code == 201
    declaration = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    before = {
        "hash": declaration.signature_hash,
        "status": declaration.statut,
        "version": declaration.version,
        "current": declaration.est_courante,
    }
    signature_day = timezone.localdate(declaration.declare_le)
    params = {
        "du": (signature_day - timedelta(days=1)).isoformat(),
        "au": (signature_day + timedelta(days=1)).isoformat(),
        "classe": str(data_class.pk),
    }

    created = _create_report(
        client,
        Rapport.Type.JOURNAL_DECLARATIONS,
        Rapport.Format.CSV,
        params,
    )
    assert created.status_code in {201, 202}
    report = Rapport.unscoped.get(pk=created.data["id"])
    downloaded = client.get(f"{REPORTS_URL}{report.pk}/")
    assert downloaded.status_code == 200
    report_text = b"".join(downloaded.streaming_content).decode("utf-8-sig")
    assert str(before["hash"]) in report_text
    declaration.refresh_from_db()
    assert {
        "hash": declaration.signature_hash,
        "status": declaration.statut,
        "version": declaration.version,
        "current": declaration.est_courante,
    } == before
