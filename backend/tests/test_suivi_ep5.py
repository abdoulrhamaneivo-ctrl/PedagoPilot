from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from typing import Any

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.models import Alerte
from apps.audit.models import AuditLog
from apps.audit.services import write_audit_entry
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution
from apps.suivi.models import Declaration, DeclarationLot

SESSION_DATE = date(2026, 11, 17)
REQUEST_ID = "00000000-0000-4000-8000-000000000099"
SIGN_URL = "/api/v1/declarations/lots/"


def make_user(email: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom=f"Compte {role}",
        role=role,
    )


def make_class(suffix: str) -> Classe:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    year = AnneeAcademique.unscoped.create(
        libelle=f"ep5-{uuid.uuid4().hex[:12]}",
        date_debut=date(2026, 9, 1),
        date_fin=date(2027, 8, 31),
    )
    return Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=year,
        est_active=True,
        active_depuis=date(2026, 9, 1),
    )


def make_delegate(classe: Classe, suffix: str) -> Utilisateur:
    actor = make_user(f"delegate-{suffix}@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )
    return actor


def make_director(classe: Classe, suffix: str) -> Utilisateur:
    actor = make_user(f"director-{suffix}@example.test", Utilisateur.Role.DIRECTEUR)
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=classe.filiere_id,
        date_debut=date(2000, 1, 1),
    )
    return actor


def make_official_session(
    classe: Classe,
    suffix: str,
    *,
    session_date: date = SESSION_DATE,
    start_time: time = time(9, 0),
    end_time: time = time(10, 0),
) -> tuple[ProgrammationVersion, SeanceVersion]:
    planner = make_user(f"planner-{suffix}@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    version = prepare_programmation_version(
        actor=planner,
        classe_id=classe.pk,
        annee_academique_id=classe.annee_academique_id,
        numero_semaine=12,
        date_debut=session_date - timedelta(days=session_date.weekday()),
        date_fin=session_date + timedelta(days=6 - session_date.weekday()),
        sessions=[
            {
                "date": session_date,
                "heure_debut": start_time,
                "heure_fin": end_time,
                "intitule_source": "Droit du numérique",
                "module_id": None,
                "enseignant_id": None,
            },
            {
                "date": session_date,
                "heure_debut": time(11, 0),
                "heure_fin": time(12, 0),
                "intitule_source": "Méthodologie",
                "module_id": None,
                "enseignant_id": None,
            },
        ],
        request_id=REQUEST_ID,
        ip="192.0.2.10",
    )
    official = confirm_programmation_version(
        actor=planner,
        programmation_id=version.programmation_id,
        version_id=version.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
    )
    occurrence = SeanceVersion.unscoped.filter(version=official).order_by("heure_debut").first()
    assert occurrence is not None
    return official, occurrence


def session_fixture(
    suffix: str = "main",
    *,
    session_date: date = SESSION_DATE,
    start_time: time = time(9, 0),
    end_time: time = time(10, 0),
) -> dict[str, object]:
    classe = make_class(suffix)
    delegate = make_delegate(classe, suffix)
    director = make_director(classe, suffix)
    version, occurrence = make_official_session(
        classe,
        suffix,
        session_date=session_date,
        start_time=start_time,
        end_time=end_time,
    )
    client = APIClient()
    client.force_login(delegate)
    return {
        "classe": classe,
        "delegate": delegate,
        "director": director,
        "version": version,
        "occurrence": occurrence,
        "client": client,
        "session_date": session_date,
    }


def get_reauth_token(client: APIClient) -> str:
    response = client.post(
        "/api/v1/auth/reauth/",
        {"password": "Correct-Horse-29!"},
        format="json",
    )
    assert response.status_code == 200
    assert 1 <= response.data["expires_in"] <= 300
    return str(response.data["token"])


def lot_payload(
    classe: Classe,
    occurrence: SeanceVersion,
    *,
    token: str,
    session_date: date = SESSION_DATE,
    key: uuid.UUID | None = None,
    status: str = "EFFECTUE",
    observation: str = "",
) -> dict[str, object]:
    return {
        "classe_id": str(classe.pk),
        "date": session_date.isoformat(),
        "cle_idempotence": str(key or uuid.uuid4()),
        "reauth_token": token,
        "declarations": [
            {
                "seance_id": str(occurrence.seance_id),
                "statut": status,
                "observation": observation,
            }
        ],
    }


@pytest.mark.django_db
@pytest.mark.integration
def test_director_can_backfill_only_sessions_inside_assigned_classes() -> None:
    env = session_fixture("director-backfill")
    classe = env["classe"]
    director = env["director"]
    occurrence = env["occurrence"]
    classe.annee_academique.est_courante = True
    classe.annee_academique.save(update_fields=("est_courante",))

    director_client = APIClient()
    director_client.force_login(director)
    query = {
        "classe_id": str(classe.pk),
        "du": occurrence.date.isoformat(),
        "au": occurrence.date.isoformat(),
    }
    candidates = director_client.get("/api/v1/admin/rattrapages/disponibles/", query)

    assert candidates.status_code == 200
    assert any(
        item["seance_id"] == str(occurrence.seance_id) for item in candidates.data["results"]
    )

    saved = director_client.post(
        "/api/v1/admin/rattrapages/",
        {
            "classe_id": str(classe.pk),
            "motif": "Relevé pédagogique vérifié par la Direction",
            "cle_idempotence": str(uuid.uuid4()),
            "declarations": [
                {
                    "seance_id": str(occurrence.seance_id),
                    "statut": "EFFECTUE",
                }
            ],
        },
        format="json",
    )

    assert saved.status_code == 201
    assert saved.data["cree_par_id"] == str(director.pk)
    assert saved.data["rattrapages"][0]["seance_id"] == str(occurrence.seance_id)

    delegate_client = env["client"]
    denied = delegate_client.get("/api/v1/admin/rattrapages/disponibles/", query)
    assert denied.status_code == 403


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-23")
@pytest.mark.rule("RG-24")
@pytest.mark.rule("RG-29")
@pytest.mark.rule("RG-30")
def test_signed_lot_is_scoped_idempotent_and_exposes_no_private_snapshot() -> None:
    env = session_fixture()
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    token = get_reauth_token(client)
    key = uuid.uuid4()
    payload = lot_payload(classe, occurrence, token=token, key=key)

    first = client.post(SIGN_URL, payload, format="json")
    replay = client.post(SIGN_URL, payload, format="json")
    changed_item = {**payload["declarations"][0], "statut": "NON_EFFECTUE"}
    changed = {**payload, "declarations": [changed_item]}
    conflict = client.post(SIGN_URL, changed, format="json")

    assert first.status_code == 201
    assert replay.status_code == 201
    assert first.data["id"] == replay.data["id"]
    assert conflict.status_code == 409
    assert DeclarationLot.unscoped.count() == 1
    declaration = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    occurrence.refresh_from_db()
    assert declaration.est_courante is True
    assert occurrence.statut_suivi == "EFFECTUE"
    assert declaration.signature_payload["declaration"]["statut"] == "EFFECTUE"
    assert "reauth_token" not in str(declaration.signature_payload)
    assert first.data["declarations"][0]["signature_hash"] == declaration.signature_hash
    assert "signature_payload" not in first.data["declarations"][0]
    assert "session_reference_hash" not in first.data["declarations"][0]
    assert "ip" not in first.data["declarations"][0]
    day_view = client.get(f"/api/v1/classes/{classe.pk}/jour/{SESSION_DATE.isoformat()}/")
    assert day_view.status_code == 200
    assert day_view.data[0]["statut_suivi"] == "EFFECTUE"
    assert "signature_hash" not in day_view.data[0]
    assert "signature_payload" not in day_view.data[0]
    assert AuditLog.objects.filter(action="DECLARATION_LOT_SIGNE").count() == 1
    signed_alerts = Alerte.unscoped.filter(
        type=Alerte.Type.DECLARATION_LOT_SIGNEE,
        destinataire=env["director"],
        classe=classe,
    )
    assert signed_alerts.count() == 1
    assert signed_alerts.get().payload == {
        "date_reference": SESSION_DATE.isoformat(),
        "nombre_seances": 1,
    }
    assert signed_alerts.get().canal == Alerte.Canal.IN_APP
    director_client = APIClient()
    director_client.force_login(env["director"])
    director_inbox = director_client.get("/api/v1/alertes/")
    assert director_inbox.status_code == 200
    director_alert = next(
        item for item in director_inbox.data["results"] if item["id"] == str(signed_alerts.get().pk)
    )
    assert director_alert["type"] == Alerte.Type.DECLARATION_LOT_SIGNEE
    assert director_alert["sujet_type"] == "classe"
    assert str(director_alert["sujet_id"]) == str(classe.pk)


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-23")
@pytest.mark.rule("RG-24")
def test_signing_rejects_future_session_missing_observation_and_bad_reauthentication() -> None:
    future_day = date.today() + timedelta(days=1)
    env = session_fixture(
        "validation",
        session_date=future_day,
        start_time=time(23, 0),
        end_time=time(23, 59),
    )
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    session_date = env["session_date"]
    assert isinstance(session_date, date)
    token = get_reauth_token(client)

    future_payload = lot_payload(
        classe,
        occurrence,
        token=token,
        session_date=session_date,
    )
    future = client.post(SIGN_URL, future_payload, format="json")
    assert future.status_code == 422
    assert future.data["code"] == "SESSION_IN_FUTURE"

    missing_observation = client.post(
        SIGN_URL,
        lot_payload(
            classe,
            occurrence,
            token=token,
            status="ANNULE",
            session_date=session_date,
        ),
        format="json",
    )
    assert missing_observation.status_code == 422

    invalid_env = session_fixture("invalid-reauth")
    invalid_client = invalid_env["client"]
    invalid_classe = invalid_env["classe"]
    invalid_occurrence = invalid_env["occurrence"]
    assert isinstance(invalid_client, APIClient)
    assert isinstance(invalid_classe, Classe)
    assert isinstance(invalid_occurrence, SeanceVersion)
    invalid_reauth = invalid_client.post(
        SIGN_URL,
        lot_payload(
            invalid_classe,
            invalid_occurrence,
            token="invalid-token",
        ),
        format="json",
    )
    assert invalid_reauth.status_code == 401
    assert invalid_reauth.data["code"] == "REAUTH_REQUIRED"
    assert DeclarationLot.unscoped.count() == 0
    assert Declaration.unscoped.count() == 0


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-28")
def test_declaration_made_after_threshold_is_allowed_and_marked_late() -> None:
    env = session_fixture("late")
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    payload = lot_payload(classe, occurrence, token=get_reauth_token(client))

    response = client.post(SIGN_URL, payload, format="json")

    assert response.status_code == 201
    assert response.data["declarations"][0]["tardive"] is True
    declaration = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    assert declaration.tardive is True
    assert declaration.signature_payload["declaration"]["tardive"] is True


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
@pytest.mark.rule("RG-30")
def test_rectification_appends_current_version_and_database_blocks_signed_edits() -> None:
    env = session_fixture("rectify")
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    token = get_reauth_token(client)
    original_response = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=token),
        format="json",
    )
    assert original_response.status_code == 201
    original = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    original_hash = original.signature_hash

    rectify_payload = {
        "statut": "NON_EFFECTUE",
        "observation": "Le cours n’a pas eu lieu.",
        "motif_rectification": "Correction après vérification du registre.",
        "cle_idempotence": str(uuid.uuid4()),
        "reauth_token": token,
    }
    corrected_response = client.post(
        f"/api/v1/declarations/{original.pk}/rectifier/",
        rectify_payload,
        format="json",
    )

    assert corrected_response.status_code == 200
    original.refresh_from_db()
    corrected = Declaration.unscoped.get(pk=corrected_response.data["id"])
    occurrence.refresh_from_db()
    assert original.est_courante is False
    assert original.signature_hash == original_hash
    assert original.statut == "EFFECTUE"
    assert corrected.est_courante is True
    assert corrected.rectifie_declaration_id == original.pk
    assert corrected.version == original.version + 1
    assert corrected.motif_rectification == rectify_payload["motif_rectification"]
    assert occurrence.statut_suivi == "NON_EFFECTUE"
    day_view = client.get(f"/api/v1/classes/{classe.pk}/jour/{SESSION_DATE.isoformat()}/")
    assert day_view.status_code == 200
    assert day_view.data[0]["statut_suivi"] == "NON_EFFECTUE"
    assert AuditLog.objects.filter(action="DECLARATION_RECTIFIEE").count() == 1

    if connection.vendor != "postgresql":
        pytest.skip("The append-only trigger contract requires PostgreSQL.")
    with pytest.raises(DatabaseError), transaction.atomic():
        Declaration.unscoped.filter(pk=original.pk).update(statut="ANNULE")
    with pytest.raises(DatabaseError), transaction.atomic():
        Declaration.unscoped.filter(pk=corrected.pk).delete()


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
def test_database_rejects_demotion_without_linked_replacement() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("The deferred append-only trigger contract requires PostgreSQL.")
    env = session_fixture("demotion")
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    response = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(client)),
        format="json",
    )
    assert response.status_code == 201
    declaration = Declaration.unscoped.get(seance_id=occurrence.seance_id)

    with pytest.raises(IntegrityError), transaction.atomic():
        Declaration.unscoped.filter(pk=declaration.pk).update(est_courante=False)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS declaration_replacement_required IMMEDIATE")


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-24")
def test_database_checks_status_observation_and_report_fields() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("The declaration database checks are validated on PostgreSQL.")
    env = session_fixture("db-checks")
    client = env["client"]
    classe = env["classe"]
    delegate = env["delegate"]
    version = env["version"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(delegate, Utilisateur)
    assert isinstance(version, ProgrammationVersion)
    assert isinstance(occurrence, SeanceVersion)
    signed = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(client)),
        format="json",
    )
    assert signed.status_code == 201
    lot = DeclarationLot.unscoped.get(pk=signed.data["id"])
    untouched = SeanceVersion.unscoped.filter(version=version).exclude(pk=occurrence.pk).get()
    base = {
        "seance_id": untouched.seance_id,
        "lot": lot,
        "statut": "EFFECTUE",
        "observation": "",
        "version": 1,
        "est_courante": True,
        "tardive": False,
        "declare_par": delegate,
        "signature_payload": {},
        "signature_hash": "a" * 64,
        "signature_schema_version": "v1",
    }
    invalid_rows = [
        (
            {"statut": "INCONNU"},
            {
                "declaration_observation_required",
                "declaration_status_allowed",
            },
        ),
        (
            {"statut": "ANNULE", "observation": " \t\n"},
            {"declaration_observation_required"},
        ),
        (
            {"statut": "EFFECTUE", "date_report": SESSION_DATE},
            {"declaration_report_fields_match_status"},
        ),
        (
            {
                "statut": "REPORTE",
                "observation": "Report à fixer",
                "date_report": SESSION_DATE,
                "heure_debut_report": time(15, 0),
            },
            {"declaration_report_fields_match_status"},
        ),
    ]

    for overrides, expected_constraints in invalid_rows:
        with pytest.raises(IntegrityError) as error:
            with transaction.atomic():
                Declaration.unscoped.create(**{**base, **overrides})
        cause = error.value.__cause__
        assert cause is not None
        constraint_name = getattr(getattr(cause, "diag", None), "constraint_name", None)
        assert constraint_name in expected_constraints


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
def test_database_rejects_rectification_with_wrong_lot_date_or_version() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Rectification guard triggers are validated on PostgreSQL.")
    env = session_fixture("db-rectification-guard")
    client = env["client"]
    classe = env["classe"]
    delegate = env["delegate"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(delegate, Utilisateur)
    assert isinstance(occurrence, SeanceVersion)
    signed = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(client)),
        format="json",
    )
    assert signed.status_code == 201
    original = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    wrong_class = make_class("db-rectification-wrong-class")

    invalid_rectifications = [
        (classe, original.lot.date + timedelta(days=1), original.version + 1, "Raison valide."),
        (wrong_class, original.lot.date, original.version + 1, "Raison valide."),
        (classe, original.lot.date, original.version + 2, "Raison valide."),
        (classe, original.lot.date, original.version + 1, " \t\n"),
    ]
    for lot_class, lot_date, version, reason in invalid_rectifications:
        error_message = "invalid rectification version"
        with pytest.raises(IntegrityError, match=error_message):
            with transaction.atomic():
                lot = DeclarationLot.unscoped.create(
                    classe=lot_class,
                    date=lot_date,
                    delegue=delegate,
                    signe_le=timezone.now(),
                    methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
                    cle_idempotence=uuid.uuid4(),
                    contenu_hash="b" * 64,
                    session_reference_hash="",
                )
                Declaration.unscoped.create(
                    seance_id=occurrence.seance_id,
                    lot=lot,
                    statut="NON_EFFECTUE",
                    observation="Contrôle de contrainte.",
                    version=version,
                    est_courante=True,
                    rectifie_declaration=original,
                    motif_rectification=reason,
                    declare_par=delegate,
                    signature_payload={},
                    signature_hash="c" * 64,
                    signature_schema_version="v1",
                )
    assert DeclarationLot.unscoped.count() == 1
    assert Declaration.unscoped.count() == 1


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
def test_database_rejects_initial_declarations_with_noninitial_metadata() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Declaration insert guards are validated on PostgreSQL.")
    env = session_fixture("db-initial-metadata")
    client = env["client"]
    delegate = env["delegate"]
    classe = env["classe"]
    version = env["version"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(delegate, Utilisateur)
    assert isinstance(classe, Classe)
    assert isinstance(version, ProgrammationVersion)
    assert isinstance(occurrence, SeanceVersion)
    signed = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(client)),
        format="json",
    )
    assert signed.status_code == 201
    unused_occurrence = (
        SeanceVersion.unscoped.filter(version=version).exclude(pk=occurrence.pk).get()
    )

    for declaration_version, reason in ((2, ""), (1, "Motif sans rectification"), (1, " \t\n")):
        with pytest.raises(
            IntegrityError,
            match="initial declarations must be version one without correction metadata",
        ):
            with transaction.atomic():
                lot = DeclarationLot.unscoped.create(
                    classe=classe,
                    date=SESSION_DATE,
                    delegue=delegate,
                    signe_le=timezone.now(),
                    methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
                    cle_idempotence=uuid.uuid4(),
                    contenu_hash="d" * 64,
                    session_reference_hash="",
                )
                Declaration.unscoped.create(
                    seance_id=unused_occurrence.seance_id,
                    lot=lot,
                    statut="EFFECTUE",
                    observation="",
                    version=declaration_version,
                    est_courante=True,
                    motif_rectification=reason,
                    declare_par=delegate,
                    signature_payload={},
                    signature_hash="e" * 64,
                    signature_schema_version="v1",
                )
    assert DeclarationLot.unscoped.count() == 1
    assert Declaration.unscoped.count() == 1


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
def test_database_rectification_checks_previous_lot_class_and_date() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Rectification insert guards are validated on PostgreSQL.")
    env = session_fixture("db-previous-lot-mismatch")
    client = env["client"]
    delegate = env["delegate"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(delegate, Utilisateur)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    malformed_previous: list[Declaration] = []
    malformed_cases = (
        (make_class("db-previous-lot-class"), SESSION_DATE),
        (classe, SESSION_DATE + timedelta(days=1)),
    )
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE declaration DISABLE TRIGGER declaration_insert_guard")
    for index, (previous_class, previous_date) in enumerate(malformed_cases):
        previous_lot = DeclarationLot.unscoped.create(
            classe=previous_class,
            date=previous_date,
            delegue=delegate,
            signe_le=timezone.now(),
            methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
            cle_idempotence=uuid.uuid4(),
            contenu_hash=f"{index + 1}" * 64,
            session_reference_hash="",
        )
        malformed_previous.append(
            Declaration.unscoped.create(
                seance_id=occurrence.seance_id,
                lot=previous_lot,
                statut="EFFECTUE",
                observation="",
                version=1,
                est_courante=False,
                declare_par=delegate,
                signature_payload={},
                signature_hash=f"{index + 3}" * 64,
                signature_schema_version="v1",
            )
        )
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("ALTER TABLE declaration ENABLE TRIGGER declaration_insert_guard")

    signed = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(client)),
        format="json",
    )
    assert signed.status_code == 201
    current = Declaration.unscoped.get(seance_id=occurrence.seance_id, est_courante=True)

    for previous in malformed_previous:
        with pytest.raises(IntegrityError, match="invalid rectification version"):
            with transaction.atomic():
                correction_lot = DeclarationLot.unscoped.create(
                    classe=classe,
                    date=SESSION_DATE,
                    delegue=delegate,
                    signe_le=timezone.now(),
                    methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
                    cle_idempotence=uuid.uuid4(),
                    contenu_hash="f" * 64,
                    session_reference_hash="",
                )
                Declaration.unscoped.create(
                    seance_id=occurrence.seance_id,
                    lot=correction_lot,
                    statut="NON_EFFECTUE",
                    observation="Correction contrôlée.",
                    version=current.version + 1,
                    est_courante=True,
                    rectifie_declaration=previous,
                    motif_rectification="Motif de contrôle valide.",
                    declare_par=delegate,
                    signature_payload={},
                    signature_hash="3" * 64,
                    signature_schema_version="v1",
                )
    assert DeclarationLot.unscoped.count() == 3
    assert Declaration.unscoped.count() == 3


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-27")
@pytest.mark.rule("RG-38")
def test_director_rectification_request_is_audited_without_changing_declaration() -> None:
    env = session_fixture("request")
    delegate = env["delegate"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(delegate, Utilisateur)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    delegate_client = APIClient()
    delegate_client.force_login(delegate)
    signed = delegate_client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=get_reauth_token(delegate_client)),
        format="json",
    )
    assert signed.status_code == 201
    declaration = Declaration.unscoped.get(seance_id=occurrence.seance_id)
    before_hash = declaration.signature_hash

    director = env["director"]
    assert isinstance(director, Utilisateur)
    director_client = APIClient()
    director_client.force_login(director)
    requested = director_client.post(
        f"/api/v1/declarations/{declaration.pk}/demande-rectification/",
        {"motif": "Merci de vérifier le statut déclaré."},
        format="json",
    )

    assert requested.status_code == 202
    declaration.refresh_from_db()
    assert declaration.est_courante is True
    assert declaration.signature_hash == before_hash
    event = AuditLog.objects.get(action="DEMANDE_RECTIFICATION_DECLARATION")
    assert event.actor_id == director.pk
    assert event.entity_id == declaration.pk
    assert event.after["demande"] == "RECTIFICATION"
    assert event.after["motif"] == "Merci de vérifier le statut déclaré."


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-29")
def test_history_and_all_write_endpoints_hide_cross_scope_and_reject_roles() -> None:
    env_a = session_fixture("scope-a")
    classe_a = env_a["classe"]
    assert isinstance(classe_a, Classe)
    classe_b = make_class("scope-b")
    delegate_b = make_delegate(classe_b, "scope-b")
    _, occurrence_b = make_official_session(classe_b, "scope-b")
    client_b = APIClient()
    client_b.force_login(delegate_b)
    signed_b = client_b.post(
        SIGN_URL,
        lot_payload(classe_b, occurrence_b, token=get_reauth_token(client_b)),
        format="json",
    )
    assert signed_b.status_code == 201
    declaration_b = Declaration.unscoped.get(seance_id=occurrence_b.seance_id)

    client_a = env_a["client"]
    delegate_a = env_a["delegate"]
    director_a = env_a["director"]
    occurrence_a = env_a["occurrence"]
    assert isinstance(client_a, APIClient)
    assert isinstance(delegate_a, Utilisateur)
    assert isinstance(director_a, Utilisateur)
    assert isinstance(occurrence_a, SeanceVersion)
    cross_lot = client_a.post(
        SIGN_URL,
        lot_payload(classe_b, occurrence_b, token=get_reauth_token(client_a)),
        format="json",
    )
    cross_rectify = client_a.post(
        f"/api/v1/declarations/{declaration_b.pk}/rectifier/",
        {
            "statut": "NON_EFFECTUE",
            "motif_rectification": "Tentative hors périmètre.",
            "cle_idempotence": str(uuid.uuid4()),
            "reauth_token": get_reauth_token(client_a),
        },
        format="json",
    )
    cross_request = APIClient()
    cross_request.force_login(make_director(classe_a, "scope-director"))
    requested_cross = cross_request.post(
        f"/api/v1/declarations/{declaration_b.pk}/demande-rectification/",
        {},
        format="json",
    )
    cross_history = client_a.get(f"/api/v1/seances/{occurrence_b.seance_id}/historique/")
    cross_statuses = [
        cross_lot.status_code,
        cross_rectify.status_code,
        requested_cross.status_code,
        cross_history.status_code,
    ]
    assert cross_statuses == [404, 404, 404, 404]
    assert AuditLog.objects.filter(
        action="ACCES_REFUSE",
        actor_id=delegate_a.pk,
        entity_id=occurrence_b.seance_id,
    ).exists()

    own_signed = client_a.post(
        SIGN_URL,
        lot_payload(classe_a, occurrence_a, token=get_reauth_token(client_a)),
        format="json",
    )
    assert own_signed.status_code == 201
    own_history = client_a.get(f"/api/v1/seances/{occurrence_a.seance_id}/historique/")
    assert own_history.status_code == 200
    assert len(own_history.data["results"]) == 1
    assert "signature_payload" not in own_history.data["results"][0]
    assert "user_agent" not in own_history.data["results"][0]

    # A newly assigned delegate in the same class must not inherit the former
    # delegate's signed declaration history.
    prior_assignment = Affectation.unscoped.get(
        utilisateur=delegate_a,
        role=Affectation.Role.DELEGUE,
        classe=classe_a,
        date_fin__isnull=True,
    )
    prior_assignment.date_fin = timezone.localdate()
    prior_assignment.save(update_fields=("date_fin", "updated_at"))
    replacement = make_delegate(classe_a, "scope-a-replacement")
    replacement_client = APIClient()
    replacement_client.force_login(replacement)
    replacement_history = replacement_client.get(
        f"/api/v1/seances/{occurrence_a.seance_id}/historique/"
    )
    assert replacement_history.status_code == 200
    assert replacement_history.data["count"] == 0
    assert replacement_history.data["results"] == []

    director_client = APIClient()
    director_client.force_login(director_a)
    forbidden_sign = director_client.post(
        SIGN_URL,
        lot_payload(classe_a, occurrence_a, token="unused"),
        format="json",
    )
    forbidden_rectify = director_client.post(
        f"/api/v1/declarations/{own_signed.data['declarations'][0]['id']}/rectifier/",
        {
            "statut": "NON_EFFECTUE",
            "motif_rectification": "Interdit au directeur.",
            "cle_idempotence": str(uuid.uuid4()),
            "reauth_token": "unused",
        },
        format="json",
    )
    delegate_request = client_a.post(
        f"/api/v1/declarations/{own_signed.data['declarations'][0]['id']}/demande-rectification/",
        {},
        format="json",
    )
    observer = make_user("observer-scope@example.test", "OBSERVATEUR")
    observer_client = APIClient()
    observer_client.force_login(observer)
    forbidden_history = observer_client.get(f"/api/v1/seances/{occurrence_a.seance_id}/historique/")
    forbidden_statuses = [
        forbidden_sign.status_code,
        forbidden_rectify.status_code,
        delegate_request.status_code,
        forbidden_history.status_code,
    ]
    assert forbidden_statuses == [403, 403, 403, 403]


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-24")
@pytest.mark.rule("RG-38")
def test_declaration_and_audit_roll_back_together_if_audit_write_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = session_fixture("rollback")
    client = env["client"]
    classe = env["classe"]
    occurrence = env["occurrence"]
    assert isinstance(client, APIClient)
    assert isinstance(classe, Classe)
    assert isinstance(occurrence, SeanceVersion)
    original_status = occurrence.statut_suivi
    token = get_reauth_token(client)

    def write_then_fail(**kwargs: Any) -> None:
        write_audit_entry(**kwargs)
        raise RuntimeError("simulated audit storage failure")

    monkeypatch.setattr("apps.suivi.services.write_audit_entry", write_then_fail)
    response = client.post(
        SIGN_URL,
        lot_payload(classe, occurrence, token=token),
        format="json",
    )
    assert response.status_code == 500

    occurrence.refresh_from_db()
    assert DeclarationLot.unscoped.count() == 0
    assert Declaration.unscoped.count() == 0
    assert occurrence.statut_suivi == original_status
    assert AuditLog.objects.filter(action="DECLARATION_LOT_SIGNE").count() == 0
