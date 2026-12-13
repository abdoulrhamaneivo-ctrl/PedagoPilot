from __future__ import annotations

import time as clock_time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.core.signing import TimestampSigner
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.models import Alerte
from apps.planning.models import (
    ProgrammationVersion,
    SeanceVersion,
)
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.progression.domain import OccurrenceProgression, calculer_progression
from apps.progression.models import ExamenEvenement, FinModule
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution, Module
from apps.suivi.domain import BUSINESS_TIME_ZONE
from apps.suivi.models import Declaration, DeclarationLot

SIGN_URL = "/api/v1/declarations/lots/"
REAUTH_URL = "/api/v1/auth/reauth/"
REAUTH_SALT = "pedago-pilot.auth.reauthentication.v1"


@dataclass(frozen=True)
class Scenario:
    classe: Classe
    module: Module
    delegate: Utilisateur
    director: Utilisateur
    planner: Utilisateur
    delegate_client: APIClient
    director_client: APIClient


def make_user(email_label: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=f"{email_label}-{uuid.uuid4().hex[:10]}@example.test",
        password="Correct-Horse-29!",
        nom=f"Compte {email_label}",
        role=role,
    )


def make_class(suffix: str) -> Classe:
    today = date.today()
    academic_start = date(today.year - 1, 1, 1)
    academic_end = date(today.year + 2, 12, 31)
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    year = AnneeAcademique.unscoped.create(
        libelle=f"ep6-{uuid.uuid4().hex[:12]}",
        date_debut=academic_start,
        date_fin=academic_end,
    )
    return Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion=f"{today.year}-{today.year + 1}",
        nom=f"Groupe {suffix}",
        annee_academique=year,
        est_active=True,
        active_depuis=academic_start,
    )


def make_module(classe: Classe, suffix: str, volume_minutes: int) -> Module:
    title = f"Module {suffix}"
    return Module.unscoped.create(
        classe=classe,
        semestre=1,
        code=f"EP6-{uuid.uuid4().hex[:8]}",
        intitule_officiel=title,
        intitule_normalise=title.casefold(),
        volume_minutes=volume_minutes,
        statut=Module.Statut.NON_COMMENCE,
    )


def assign_user(actor: Utilisateur, *, role: str, classe: Classe) -> Affectation:
    return Affectation.unscoped.create(
        utilisateur=actor,
        role=role,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )


def make_scenario(suffix: str, *, volume_minutes: int = 120) -> Scenario:
    classe = make_class(suffix)
    module = make_module(classe, suffix, volume_minutes)
    delegate = make_user(f"delegate-{suffix}", Utilisateur.Role.DELEGUE)
    director = make_user(f"director-{suffix}", Utilisateur.Role.DIRECTEUR)
    planner = make_user(f"planner-{suffix}", Utilisateur.Role.ADMIN_PLATEFORME)
    assign_user(delegate, role=Affectation.Role.DELEGUE, classe=classe)
    assign_user(director, role=Affectation.Role.DIRECTEUR, classe=classe)
    delegate_client = APIClient()
    delegate_client.force_login(delegate)
    director_client = APIClient()
    director_client.force_login(director)
    return Scenario(
        classe=classe,
        module=module,
        delegate=delegate,
        director=director,
        planner=planner,
        delegate_client=delegate_client,
        director_client=director_client,
    )


def make_session(
    module: Module,
    *,
    day: date,
    start: time,
    duration_minutes: int,
    end_announced: bool = False,
    session_type: str = "REGULIERE",
) -> dict[str, object]:
    start_minutes = start.hour * 60 + start.minute
    end_minutes = start_minutes + duration_minutes
    if end_minutes >= 24 * 60:
        raise ValueError("Test session must end before midnight.")
    return {
        "date": day,
        "heure_debut": start,
        "heure_fin": time(end_minutes // 60, end_minutes % 60),
        "module_id": module.pk,
        "intitule_source": module.intitule_officiel,
        "type_seance": session_type,
        "fin_module_annoncee": end_announced,
    }


def publish_week(
    scenario: Scenario,
    sessions: list[dict[str, object]],
) -> tuple[ProgrammationVersion, list[SeanceVersion]]:
    session_days = [item["date"] for item in sessions]
    first_day = min(day for day in session_days if isinstance(day, date))
    week_start = first_day - timedelta(days=first_day.weekday())
    week_end = week_start + timedelta(days=6)
    draft = prepare_programmation_version(
        actor=scenario.planner,
        classe_id=scenario.classe.pk,
        annee_academique_id=scenario.classe.annee_academique_id,
        numero_semaine=week_start.isocalendar().week,
        date_debut=week_start,
        date_fin=week_end,
        sessions=sessions,
        request_id=f"ep6-plan-{uuid.uuid4()}",
        ip="192.0.2.50",
    )
    official = confirm_programmation_version(
        actor=scenario.planner,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"ep6-publish-{uuid.uuid4()}",
        ip="192.0.2.50",
    )
    occurrences = list(
        SeanceVersion.unscoped.filter(version=official)
        .select_related("seance")
        .order_by("date", "heure_debut", "pk")
    )
    return official, occurrences


def get_reauth_token(client: APIClient) -> str:
    response = client.post(REAUTH_URL, {"password": "Correct-Horse-29!"}, format="json")
    assert response.status_code == 200, response.data
    assert 1 <= response.data["expires_in"] <= 300
    return str(response.data["token"])


def signed_lot_payload(
    scenario: Scenario,
    occurrences: list[SeanceVersion],
    *,
    reauth_token: str,
    key: uuid.UUID | None = None,
    statuses: list[str] | None = None,
) -> dict[str, object]:
    if statuses is None:
        statuses = ["EFFECTUE"] * len(occurrences)
    declarations: list[dict[str, str]] = []
    for occurrence, status in zip(occurrences, statuses, strict=True):
        item = {"seance_id": str(occurrence.seance_id), "statut": status}
        if status in {"ANNULE", "REPORTE", "PARTIEL"}:
            item["observation"] = f"Observation {status.lower()}"
        declarations.append(item)
    return {
        "classe_id": str(scenario.classe.pk),
        "date": occurrences[0].date.isoformat(),
        "cle_idempotence": str(key or uuid.uuid4()),
        "reauth_token": reauth_token,
        "declarations": declarations,
    }


def post_signal(
    client: APIClient,
    module: Module,
    *,
    token: str | None,
    key: uuid.UUID,
    observation: str | None = None,
):
    body: dict[str, str] = {}
    if token is not None:
        body["reauth_token"] = token
    if observation is not None:
        body["observation"] = observation
    return client.post(
        f"/api/v1/modules/{module.pk}/signaler-fin/",
        body,
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(key),
    )


def post_reopen(
    client: APIClient,
    module: Module,
    *,
    token: str,
    key: uuid.UUID,
    justification: str = "Vérification pédagogique requise.",
):
    return client.post(
        f"/api/v1/modules/{module.pk}/rouvrir/",
        {"reauth_token": token, "justification": justification},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(key),
    )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-11")
@pytest.mark.rule("S1")
@pytest.mark.rule("S2")
@pytest.mark.rule("S3")
@pytest.mark.rule("S4")
@pytest.mark.rule("S5")
@pytest.mark.rule("S6")
@pytest.mark.rule("S7")
@pytest.mark.rule("S8")
@pytest.mark.rule("S9")
@pytest.mark.rule("S10")
def test_progression_routes_and_alert_inbox_conceal_cross_class_resources() -> None:
    first = make_scenario("scope-a")
    second = make_scenario("scope-b")
    today = date.today()
    _, own_occurrences = publish_week(
        first,
        [make_session(first.module, day=today, start=time(9), duration_minutes=60)],
    )
    _, second_occurrences = publish_week(
        second,
        [make_session(second.module, day=today, start=time(9), duration_minutes=60)],
    )
    alert = Alerte.unscoped.create(
        destinataire=second.delegate,
        module=second.module,
        type=Alerte.Type.VOLUME_ATTEINT,
        payload={"heures_effectuees_min": 60, "heures_restantes_min": 0},
        cle_dedup=f"scope-test:{uuid.uuid4()}",
    )
    delegate_token = get_reauth_token(first.delegate_client)
    director_token = get_reauth_token(first.director_client)

    filtered_list = first.delegate_client.get(f"/api/v1/modules/?classe={second.classe.pk}")
    own_detail = first.delegate_client.get(f"/api/v1/modules/{first.module.pk}/")
    cross_detail = first.delegate_client.get(f"/api/v1/modules/{second.module.pk}/")
    cross_signal = post_signal(
        first.delegate_client,
        second.module,
        token=delegate_token,
        key=uuid.uuid4(),
        observation="Tentative hors classe.",
    )
    cross_reopen = post_reopen(
        first.director_client,
        second.module,
        token=director_token,
        key=uuid.uuid4(),
    )
    inbox = first.delegate_client.get("/api/v1/alertes/")
    cross_mark_read = first.delegate_client.patch(
        f"/api/v1/alertes/{alert.pk}/lue/",
        {},
        format="json",
    )

    assert filtered_list.status_code == 404
    assert own_detail.status_code == 200, own_detail.data
    assert own_detail.data["id"] == str(first.module.pk)
    assert cross_detail.status_code == 404
    assert cross_signal.status_code == 404
    assert cross_reopen.status_code == 404
    assert inbox.status_code == 200
    assert all(row["id"] != str(alert.pk) for row in inbox.data["results"])
    assert cross_mark_read.status_code == 404
    assert len(own_occurrences) == 1
    assert len(second_occurrences) == 1

    director_signal = post_signal(
        first.director_client,
        first.module,
        token=director_token,
        key=uuid.uuid4(),
        observation="Un rôle non autorisé.",
    )
    delegate_reopen = post_reopen(
        first.delegate_client,
        first.module,
        token=delegate_token,
        key=uuid.uuid4(),
    )
    assert director_signal.status_code == 403
    assert delegate_reopen.status_code == 403


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-11")
@pytest.mark.rule("AC-12")
@pytest.mark.rule("RG-47")
def test_normal_close_manual_reopen_requires_new_effective_minutes_and_is_idempotent() -> None:
    scenario = make_scenario("manual-reopen", volume_minutes=60)
    session_day = date.today() - timedelta(days=5)
    _, occurrences = publish_week(
        scenario,
        [
            make_session(scenario.module, day=session_day, start=time(9), duration_minutes=60),
            make_session(scenario.module, day=session_day, start=time(11), duration_minutes=60),
        ],
    )
    delegate_token = get_reauth_token(scenario.delegate_client)
    signed_first = scenario.delegate_client.post(
        SIGN_URL,
        signed_lot_payload(scenario, occurrences[:1], reauth_token=delegate_token),
        format="json",
    )
    assert signed_first.status_code == 201

    signal_key = uuid.uuid4()
    close = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=signal_key,
    )
    replay = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=signal_key,
    )
    changed_body = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=signal_key,
        observation="Contenu différent.",
    )
    assert close.status_code == 201
    assert close.data["type"] == FinModule.Type.FIN_NORMALE
    assert close.data["heures_effectuees_min"] == 60
    assert close.data["heures_restantes_min"] == 0
    assert replay.status_code == 201
    assert replay.data["id"] == close.data["id"]
    assert changed_body.status_code == 409
    closed_detail = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    assert closed_detail.data["statut"] == Module.Statut.TERMINE

    director_token = get_reauth_token(scenario.director_client)
    reopen_key = uuid.uuid4()
    reopened = post_reopen(
        scenario.director_client,
        scenario.module,
        token=director_token,
        key=reopen_key,
    )
    reopened_replay = post_reopen(
        scenario.director_client,
        scenario.module,
        token=director_token,
        key=reopen_key,
    )
    assert reopened.status_code == 201
    assert reopened.data["type"] == FinModule.Type.REOUVERTURE
    assert reopened_replay.data["id"] == reopened.data["id"]
    reopened_detail = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    assert reopened_detail.data["statut"] == Module.Statut.EN_COURS

    before_new_minutes = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=uuid.uuid4(),
    )
    assert before_new_minutes.status_code == 409

    signed_second = scenario.delegate_client.post(
        SIGN_URL,
        signed_lot_payload(scenario, occurrences[1:], reauth_token=delegate_token),
        format="json",
    )
    assert signed_second.status_code == 201
    resumed_close = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=uuid.uuid4(),
    )
    assert resumed_close.status_code == 201
    assert resumed_close.data["type"] == FinModule.Type.FIN_NORMALE
    assert resumed_close.data["heures_effectuees_min"] == 120
    assert FinModule.unscoped.filter(module=scenario.module).count() == 3


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-11")
@pytest.mark.rule("AC-12")
def test_exceptional_close_requires_observation_and_alert_read_is_private_and_idempotent() -> None:
    scenario = make_scenario("exceptional-api", volume_minutes=120)
    session_day = date.today() - timedelta(days=2)
    _, occurrences = publish_week(
        scenario,
        [make_session(scenario.module, day=session_day, start=time(9), duration_minutes=60)],
    )
    token = get_reauth_token(scenario.delegate_client)
    signed = scenario.delegate_client.post(
        SIGN_URL,
        signed_lot_payload(scenario, occurrences, reauth_token=token),
        format="json",
    )
    assert signed.status_code == 201

    missing_observation = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=token,
        key=uuid.uuid4(),
    )
    closed = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=token,
        key=uuid.uuid4(),
        observation="Le module prend fin avant le volume prévu.",
    )
    assert missing_observation.status_code == 422
    assert closed.status_code == 201
    assert closed.data["type"] == FinModule.Type.FIN_ANTICIPEE
    assert closed.data["heures_restantes_min"] == 60

    own_alert = Alerte.unscoped.create(
        destinataire=scenario.delegate,
        module=scenario.module,
        type=Alerte.Type.VOLUME_ATTEINT,
        payload={"heures_effectuees_min": 60, "heures_restantes_min": 60},
        cle_dedup=f"exceptional-read:{uuid.uuid4()}",
    )
    other_scenario = make_scenario("alert-recipient-other")
    other = other_scenario.delegate
    other_client = APIClient()
    other_client.force_login(other)
    assert scenario.delegate_client.get("/api/v1/alertes/").status_code == 200

    first_read = scenario.delegate_client.patch(
        f"/api/v1/alertes/{own_alert.pk}/lue/",
        {},
        format="json",
    )
    replay_read = scenario.delegate_client.patch(
        f"/api/v1/alertes/{own_alert.pk}/lue/",
        {},
        format="json",
    )
    foreign_read = other_client.patch(
        f"/api/v1/alertes/{own_alert.pk}/lue/",
        {},
        format="json",
    )
    assert first_read.status_code == 200
    assert first_read.data["lue_le"] is not None
    assert replay_read.status_code == 200
    assert replay_read.data["lue_le"] == first_read.data["lue_le"]
    assert foreign_read.status_code == 404


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("S3")
def test_fin_module_postgresql_guards_reject_update_delete_and_truncate() -> None:
    scenario = make_scenario("append-only-guards")
    event = FinModule.unscoped.create(
        module=scenario.module,
        type=FinModule.Type.FIN_NORMALE,
        heures_effectuees_min=120,
        heures_restantes_min=0,
        acteur_type=FinModule.ActorType.USER,
        acteur=scenario.delegate,
        signature_hash="d" * 64,
    )

    operations = (
        ("UPDATE fin_module SET heures_effectuees_min = 121 WHERE id = %s", [event.pk]),
        ("DELETE FROM fin_module WHERE id = %s", [event.pk]),
        ("TRUNCATE fin_module", []),
    )
    for sql, params in operations:
        with pytest.raises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
    assert FinModule.unscoped.filter(pk=event.pk).exists()


@pytest.mark.django_db
@pytest.mark.integration
def test_alert_postgresql_payload_check_rejects_text_and_unknown_fields() -> None:
    scenario = make_scenario("alert-payload-check")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Alerte.unscoped.create(
                destinataire=scenario.delegate,
                module=scenario.module,
                type=Alerte.Type.VOLUME_ATTEINT,
                payload={"observation": "PII/text is forbidden"},
                cle_dedup=f"invalid-payload:{uuid.uuid4()}",
            )
    for invalid_payload in (
        {"heures_effectuees_min": 1.5},
        {"heures_restantes_min": 0.25},
    ):
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Alerte.unscoped.create(
                    destinataire=scenario.delegate,
                    module=scenario.module,
                    type=Alerte.Type.VOLUME_ATTEINT,
                    payload=invalid_payload,
                    cle_dedup=f"invalid-fraction:{uuid.uuid4()}",
                )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-12")
def test_exceptional_close_requires_observation_and_reauthentication_is_bound() -> None:
    scenario = make_scenario("exceptional-close", volume_minutes=120)
    session_day = date.today() - timedelta(days=5)
    _, occurrences = publish_week(
        scenario,
        [make_session(scenario.module, day=session_day, start=time(9), duration_minutes=30)],
    )
    missing_reauth = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=None,
        key=uuid.uuid4(),
        observation="Clôture anticipée.",
    )
    assert missing_reauth.status_code == 400

    session_key = scenario.delegate_client.session.session_key
    assert session_key is not None
    expired_payload = {
        "actor_id": str(scenario.delegate.pk),
        "session_key": session_key,
        "purpose": "sensitive_action",
    }
    with mock.patch(
        "django.core.signing.time.time",
        return_value=clock_time.time() - 301,
    ):
        expired_token = TimestampSigner(salt=REAUTH_SALT).sign_object(expired_payload)
    expired = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=expired_token,
        key=uuid.uuid4(),
        observation="Clôture anticipée.",
    )
    assert expired.status_code == 401
    assert expired.data["code"] == "REAUTH_REQUIRED"

    other_scenario = make_scenario("other-delegate")
    other_delegate = other_scenario.delegate
    other_client = APIClient()
    other_client.force_login(other_delegate)
    wrong_actor_token = get_reauth_token(other_client)
    wrong_actor = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=wrong_actor_token,
        key=uuid.uuid4(),
        observation="Clôture anticipée.",
    )
    assert wrong_actor.status_code == 401
    assert wrong_actor.data["code"] == "REAUTH_REQUIRED"

    valid_token = get_reauth_token(scenario.delegate_client)
    missing_observation = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=valid_token,
        key=uuid.uuid4(),
    )
    assert missing_observation.status_code == 422
    closed = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=valid_token,
        key=uuid.uuid4(),
        observation="Le volume restant sera repris au prochain semestre.",
    )
    assert closed.status_code == 201
    assert closed.data["type"] == FinModule.Type.FIN_ANTICIPEE
    assert closed.data["heures_effectuees_min"] == 0
    assert closed.data["heures_restantes_min"] == 120
    detail = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    assert detail.data["statut"] == Module.Statut.CLOTURE_EXCEPTIONNEL
    assert len(occurrences) == 1


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-11")
@pytest.mark.rule("AC-15")
def test_progression_metrics_cover_effective_remaining_overage_rate_and_statuses() -> None:
    scenario = make_scenario("metrics", volume_minutes=100)
    over_module = make_module(scenario.classe, "metrics-over", volume_minutes=60)
    empty_module = make_module(scenario.classe, "metrics-empty", volume_minutes=100)
    session_day = date.today() - timedelta(days=5)
    _, occurrences = publish_week(
        scenario,
        [
            make_session(scenario.module, day=session_day, start=time(8), duration_minutes=80),
            make_session(scenario.module, day=session_day, start=time(10), duration_minutes=20),
            make_session(scenario.module, day=session_day, start=time(12), duration_minutes=15),
            make_session(over_module, day=session_day, start=time(14), duration_minutes=90),
            make_session(empty_module, day=session_day, start=time(16), duration_minutes=60),
        ],
    )
    token = get_reauth_token(scenario.delegate_client)
    payload = signed_lot_payload(
        scenario,
        occurrences[:4],
        reauth_token=token,
        statuses=["EFFECTUE", "NON_EFFECTUE", "ANNULE", "EFFECTUE"],
    )
    signed = scenario.delegate_client.post(SIGN_URL, payload, format="json")
    assert signed.status_code == 201

    below = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    over = scenario.delegate_client.get(f"/api/v1/modules/{over_module.pk}/")
    empty = scenario.delegate_client.get(f"/api/v1/modules/{empty_module.pk}/")
    assert below.status_code == 200
    assert below.data["heures_effectuees_min"] == 80
    assert below.data["heures_restantes_min"] == 20
    assert below.data["depassement_min"] == 0
    assert Decimal(str(below.data["taux_effectue"])) == Decimal(80)
    assert below.data["statut"] == Module.Statut.EN_COURS
    assert below.data["heures_non_dispensees_min_par_statut"]["NON_EFFECTUE"] == 20
    assert below.data["heures_non_dispensees_min_par_statut"]["ANNULE"] == 15
    assert over.status_code == 200
    assert over.data["heures_effectuees_min"] == 90
    assert over.data["heures_restantes_min"] == 0
    assert over.data["depassement_min"] == 30
    assert Decimal(str(over.data["taux_effectue"])) == Decimal(150)
    assert over.data["statut"] == Module.Statut.VOLUME_ATTEINT
    assert empty.status_code == 200
    assert empty.data["statut"] == Module.Statut.NON_COMMENCE


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-15")
def test_1000_current_occurrences_sql_aggregate_matches_domain_recalculation() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("The direct SQL performance aggregate is validated on PostgreSQL.")
    scenario = make_scenario("ac15-thousand", volume_minutes=25_000)
    session_day = date.today() - timedelta(days=2)
    sessions: list[dict[str, object]] = []
    for index in range(1000):
        start_minute = index
        sessions.append(
            make_session(
                scenario.module,
                day=session_day,
                start=time(start_minute // 60, start_minute % 60),
                duration_minutes=1,
                session_type=("RATTRAPAGE" if index % 11 == 0 else "REGULIERE"),
            )
        )
    version, occurrences = publish_week(scenario, sessions)
    assert len(occurrences) == 1000

    status_cycle = ("EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
    statuses = [status_cycle[index % len(status_cycle)] for index in range(1000)]
    lot = DeclarationLot.unscoped.create(
        classe=scenario.classe,
        date=session_day,
        delegue=scenario.delegate,
        signe_le=timezone.now(),
        methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        cle_idempotence=uuid.uuid4(),
        contenu_hash="a" * 64,
        session_reference_hash="",
    )
    Declaration.unscoped.bulk_create(
        [
            Declaration(
                seance_id=occurrence.seance_id,
                lot=lot,
                statut=status,
                observation=(
                    f"Contrôle {index}" if status in {"ANNULE", "REPORTE", "PARTIEL"} else ""
                ),
                version=1,
                est_courante=True,
                declare_par=scenario.delegate,
                signature_payload={"test": "AC-15"},
                signature_hash=f"{index + 1:064x}"[-64:],
                signature_schema_version="v1",
            )
            for index, (occurrence, status) in enumerate(zip(occurrences, statuses, strict=True))
        ],
        batch_size=200,
    )

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*),
                   COALESCE(SUM(occ.duree_minutes) FILTER (WHERE dec.statut = 'EFFECTUE'), 0),
                   COALESCE(SUM(occ.duree_minutes) FILTER (WHERE dec.statut = 'NON_EFFECTUE'), 0),
                   COALESCE(SUM(occ.duree_minutes) FILTER (WHERE dec.statut = 'ANNULE'), 0),
                   COALESCE(SUM(occ.duree_minutes) FILTER (WHERE dec.statut = 'REPORTE'), 0),
                   COALESCE(SUM(occ.duree_minutes) FILTER (WHERE dec.statut = 'PARTIEL'), 0)
              FROM seance_version AS occ
              JOIN programmation_version AS ver
                ON ver.id = occ.version_id AND ver.statut = 'OFFICIELLE'
              JOIN programmation_hebdo AS prog
                ON prog.id = ver.programmation_id AND prog.version_courante_id = ver.id
              LEFT JOIN declaration AS dec
                ON dec.seance_id = occ.seance_id AND dec.est_courante = TRUE
             WHERE occ.module_id = %s
            """,
            [scenario.module.pk],
        )
        aggregate = cursor.fetchone()
    assert aggregate is not None

    current_declarations = {
        row.seance_id: row.statut
        for row in Declaration.unscoped.filter(
            seance_id__in=[occurrence.seance_id for occurrence in occurrences],
            est_courante=True,
        )
    }
    python_occurrences = [
        OccurrenceProgression(
            duree_minutes=occurrence.duree_minutes,
            statut_declaration=current_declarations.get(occurrence.seance_id),
            debut=datetime.combine(
                occurrence.date,
                occurrence.heure_debut,
                tzinfo=BUSINESS_TIME_ZONE,
            ),
            fin=datetime.combine(
                occurrence.date,
                occurrence.heure_fin,
                tzinfo=BUSINESS_TIME_ZONE,
            ),
            type_seance=occurrence.type_seance,
            fin_module_annoncee=occurrence.fin_module_annoncee,
        )
        for occurrence in occurrences
    ]
    recalculated = calculer_progression(
        scenario.module.volume_minutes,
        python_occurrences,
        maintenant=timezone.now(),
    )
    assert aggregate[0] == 1000
    assert aggregate[1] == recalculated.effectue_minutes
    assert aggregate[2] == recalculated.heures_non_dispensees_minutes_par_statut["NON_EFFECTUE"]
    assert aggregate[3] == recalculated.heures_non_dispensees_minutes_par_statut["ANNULE"]
    assert aggregate[4] == recalculated.heures_non_dispensees_minutes_par_statut["REPORTE"]
    assert aggregate[5] == recalculated.heures_non_dispensees_minutes_par_statut["PARTIEL"]
    assert isinstance(recalculated.taux_effectue, Decimal)
    assert version.statut == ProgrammationVersion.Statut.OFFICIELLE

    client_detail = scenario.delegate_client.get(f"/api/v1/modules/{scenario.module.pk}/")
    assert client_detail.status_code == 200
    assert client_detail.data["heures_effectuees_min"] == recalculated.effectue_minutes
    assert client_detail.data["heures_restantes_min"] == recalculated.restant_minutes
    assert client_detail.data["depassement_min"] == recalculated.depassement_minutes
    assert Decimal(str(client_detail.data["taux_effectue"])) == recalculated.taux_effectue


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("AC-11")
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "exam-flow-test",
        }
    }
)
def test_director_exam_flow_is_scoped_idempotent_and_keeps_module_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = make_scenario("exam-flow", volume_minutes=60)
    session_day = date.today() - timedelta(days=2)
    _, occurrences = publish_week(
        scenario,
        [make_session(scenario.module, day=session_day, start=time(9), duration_minutes=60)],
    )
    delegate_token = get_reauth_token(scenario.delegate_client)
    signed = scenario.delegate_client.post(
        SIGN_URL,
        signed_lot_payload(scenario, occurrences, reauth_token=delegate_token),
        format="json",
    )
    assert signed.status_code == 201, signed.data
    closed = post_signal(
        scenario.delegate_client,
        scenario.module,
        token=delegate_token,
        key=uuid.uuid4(),
    )
    assert closed.status_code == 201, closed.data

    exam_date = date.today() + timedelta(days=1)
    schedule_url = "/api/v1/examens/"
    delegate_schedule = scenario.delegate_client.post(
        schedule_url,
        {
            "module_id": str(scenario.module.pk),
            "date": exam_date.isoformat(),
            "heure_debut": "09:00",
            "heure_fin": "10:00",
            "reauth_token": delegate_token,
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert delegate_schedule.status_code == 403

    director_token = get_reauth_token(scenario.director_client)
    schedule_key = uuid.uuid4()
    schedule_payload = {
        "module_id": str(scenario.module.pk),
        "date": exam_date.isoformat(),
        "heure_debut": "09:00",
        "heure_fin": "10:00",
        "lieu": "Salle 4",
        "reauth_token": director_token,
    }
    scheduled = scenario.director_client.post(
        schedule_url,
        schedule_payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(schedule_key),
    )
    replay = scenario.director_client.post(
        schedule_url,
        schedule_payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(schedule_key),
    )
    assert scheduled.status_code == 201, scheduled.data
    assert replay.status_code == 201, replay.data
    assert replay.data["id"] == scheduled.data["id"]
    assert "signature_hash" not in scheduled.data
    scheduled_list = scenario.director_client.get(
        f"{schedule_url}?classe={scenario.classe.pk}&du={exam_date}&au={exam_date}"
    )
    assert scheduled_list.status_code == 200, scheduled_list.data
    assert len(scheduled_list.data) == 1
    assert scheduled_list.data[0]["type"] == ExamenEvenement.Type.PROGRAMME

    before_end = scenario.director_client.post(
        f"/api/v1/examens/{scheduled.data['examen_id']}/composer/",
        {"reauth_token": director_token},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert before_end.status_code == 422

    later = datetime.combine(exam_date, time(11), tzinfo=BUSINESS_TIME_ZONE)
    monkeypatch.setattr("apps.progression.services._exam_current_time", lambda: later)
    composed = scenario.director_client.post(
        f"/api/v1/examens/{scheduled.data['examen_id']}/composer/",
        {"reauth_token": director_token},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert composed.status_code == 201, composed.data
    assert composed.data["type"] == ExamenEvenement.Type.COMPOSE
    composed_list = scenario.director_client.get(
        f"{schedule_url}?classe={scenario.classe.pk}&du={exam_date}&au={exam_date}"
    )
    assert composed_list.status_code == 200, composed_list.data
    assert len(composed_list.data) == 1
    assert composed_list.data[0]["type"] == ExamenEvenement.Type.COMPOSE

    module_state = scenario.director_client.get(
        f"/api/v1/modules/?classe={scenario.classe.pk}&statut=TERMINE"
    )
    assert module_state.status_code == 200, module_state.data
    assert module_state.data[0]["statut"] == Module.Statut.TERMINE
    assert module_state.data[0]["dernier_examen_type"] == ExamenEvenement.Type.COMPOSE
    assert ExamenEvenement.unscoped.filter(examen_id=scheduled.data["examen_id"]).count() == 2
