from __future__ import annotations

import hashlib
import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.models import Alerte
from apps.audit.models import AuditLog
from apps.dashboard.services import dashboard_attention, dashboard_kpis, dashboard_series
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.progression.domain import OccurrenceProgression, calculer_progression
from apps.progression.models import FinModule
from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Filiere,
    Institution,
    Module,
)
from apps.suivi.models import Declaration, DeclarationLot

KPI_URL = "/api/v1/dashboard/kpis/"
SERIES_URL = "/api/v1/dashboard/series/"
ATTENTION_URL = "/api/v1/dashboard/attention/"
ENDPOINTS = (KPI_URL, SERIES_URL, ATTENTION_URL)
REQUEST_ID = "dashboard-ep7-test"


@dataclass(frozen=True)
class Scenario:
    institution: Institution
    filiere: Filiere
    annee: AnneeAcademique
    classe: Classe
    module: Module
    delegate: Utilisateur
    director: Utilisateur
    admin: Utilisateur
    delegate_client: APIClient
    director_client: APIClient
    admin_client: APIClient


def _make_user(label: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=f"{label}-{uuid.uuid4().hex[:10]}@example.test",
        password="Correct-Horse-29!",
        nom=f"Compte {label}",
        role=role,
    )


def _make_context(suffix: str, *, volume_minutes: int = 120) -> Scenario:
    today = timezone.localdate()
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    annee = AnneeAcademique.unscoped.create(
        libelle=f"ep7-{uuid.uuid4().hex[:12]}",
        date_debut=today - timedelta(days=365),
        date_fin=today + timedelta(days=365),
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
    module_name = f"Module {suffix}"
    module = Module.unscoped.create(
        classe=classe,
        semestre=1,
        code=f"EP7-{uuid.uuid4().hex[:8]}",
        intitule_officiel=module_name,
        intitule_normalise=module_name.casefold(),
        volume_minutes=volume_minutes,
        statut=Module.Statut.NON_COMMENCE,
    )
    delegate = _make_user(f"delegate-{suffix}", Utilisateur.Role.DELEGUE)
    director = _make_user(f"director-{suffix}", Utilisateur.Role.DIRECTEUR)
    admin = _make_user(f"admin-{suffix}", Utilisateur.Role.ADMIN_PLATEFORME)
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        filiere=filiere,
        date_debut=date(2000, 1, 1),
    )
    delegate_client = APIClient()
    delegate_client.force_login(delegate)
    director_client = APIClient()
    director_client.force_login(director)
    admin_client = APIClient()
    admin_client.force_login(admin)
    return Scenario(
        institution=institution,
        filiere=filiere,
        annee=annee,
        classe=classe,
        module=module,
        delegate=delegate,
        director=director,
        admin=admin,
        delegate_client=delegate_client,
        director_client=director_client,
        admin_client=admin_client,
    )


def _publish_session(
    scenario: Scenario,
    *,
    day: date,
    week_number: int,
    start: time = time(9, 0),
    end: time = time(10, 0),
) -> SeanceVersion:
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    draft = prepare_programmation_version(
        actor=scenario.admin,
        classe_id=scenario.classe.pk,
        annee_academique_id=scenario.annee.pk,
        numero_semaine=week_number,
        date_debut=monday,
        date_fin=sunday,
        sessions=[
            {
                "date": day,
                "heure_debut": start,
                "heure_fin": end,
                "module_id": scenario.module.pk,
                "intitule_source": scenario.module.intitule_officiel,
            }
        ],
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.40",
    )
    official = confirm_programmation_version(
        actor=scenario.admin,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.40",
    )
    assert official.statut == ProgrammationVersion.Statut.OFFICIELLE
    return SeanceVersion.unscoped.get(version=official)


def _current_declaration(
    scenario: Scenario,
    occurrence: SeanceVersion,
    *,
    status: str = Declaration.Statut.EFFECTUE,
) -> Declaration:
    lot = DeclarationLot.unscoped.create(
        classe=scenario.classe,
        date=occurrence.date,
        delegue=scenario.delegate,
        methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        cle_idempotence=uuid.uuid4(),
        contenu_hash="a" * 64,
    )
    return Declaration.unscoped.create(
        seance=occurrence.seance,
        lot=lot,
        statut=status,
        observation="Observation requise" if status in {"ANNULE", "REPORTE", "PARTIEL"} else "",
        version=1,
        est_courante=True,
        declare_par=scenario.delegate,
        signature_payload={"test": True},
        signature_hash="b" * 64,
    )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-42")
def test_all_dashboard_views_deny_administrator_role_and_accept_director_and_delegate() -> None:
    scenario = _make_context("roles")
    for endpoint in ENDPOINTS:
        assert scenario.admin_client.get(endpoint).status_code == 403
        assert scenario.director_client.get(endpoint).status_code == 200
        assert scenario.delegate_client.get(endpoint).status_code == 200


@pytest.mark.django_db
def test_dashboard_services_fail_closed_for_unsupported_inactive_or_unassigned_actors() -> None:
    scenario = _make_context("service-access")
    no_assignment = _make_user("no-assignment", Utilisateur.Role.DELEGUE)

    with pytest.raises(PolicyViolation, match="rôle"):
        dashboard_kpis(scenario.admin, {})
    with pytest.raises(PolicyViolation, match="affectation"):
        dashboard_series(no_assignment, {})
    scenario.delegate.est_actif = False
    scenario.delegate.save(update_fields=("est_actif",))
    with pytest.raises(PolicyViolation, match="actif"):
        dashboard_attention(scenario.delegate, {})


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-42")
def test_dashboard_query_validation_rejects_unknown_and_incomplete_period_filters() -> None:
    scenario = _make_context("query-validation")
    unknown = scenario.director_client.get(KPI_URL, {"ignorer": "true"})
    incomplete_period = scenario.director_client.get(KPI_URL, {"du": "2026-11-01"})
    reversed_period = scenario.director_client.get(
        KPI_URL,
        {"du": "2026-11-30", "au": "2026-11-01"},
    )

    assert unknown.status_code == 400
    assert incomplete_period.status_code == 400
    assert reversed_period.status_code == 400


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-42")
def test_foreign_class_filter_is_concealed_on_each_dashboard_endpoint() -> None:
    scenario = _make_context("scope-a")
    foreign = _make_context("scope-b")

    for endpoint in ENDPOINTS:
        response = scenario.delegate_client.get(endpoint, {"classe": str(foreign.classe.pk)})
        assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-42")
def test_attention_uses_configured_thresholds_and_semester_calendar_only() -> None:
    scenario = _make_context("attention")
    today = timezone.localdate()
    overdue = _publish_session(
        scenario,
        day=today - timedelta(days=3),
        week_number=14,
    )
    additional_overdue = [
        _publish_session(
            scenario,
            day=today - timedelta(days=day_offset),
            week_number=14 + day_offset,
        )
        for day_offset in (4, 5, 6)
    ]
    completed = _publish_session(
        scenario,
        day=today - timedelta(days=7),
        week_number=21,
    )
    _current_declaration(scenario, completed)
    future_day = today + timedelta(days=2)
    _publish_session(scenario, day=future_day, week_number=22)

    without_calendar = scenario.director_client.get(ATTENTION_URL)
    assert without_calendar.status_code == 200
    assert without_calendar.data["seuil_retard_minutes"] == 240
    assert without_calendar.data["seuil_non_renseigne_heures"] == 48
    overdue_row = without_calendar.data["modules"][0]
    assert overdue_row["raison_codes"] == ["RETARD_SUR_CALENDRIER", "SEANCE_NON_RENSEIGNEE"]
    assert overdue_row["seances_non_renseignees"] == 4
    assert overdue_row["plus_ancienne_seance_non_renseignee_fin"] is not None
    assert overdue_row["capacite_future_semestre_minutes"] is None

    CalendrierSemestre.unscoped.create(
        classe=scenario.classe,
        semestre=scenario.module.semestre,
        date_debut=today,
        date_fin=future_day + timedelta(days=30),
        jours_feries=[future_day],
    )
    with_calendar = scenario.director_client.get(ATTENTION_URL)
    assert with_calendar.status_code == 200
    risk_row = with_calendar.data["modules"][0]
    assert risk_row["raison_codes"] == [
        "RETARD_SUR_CALENDRIER",
        "RISQUE_NON_ACHEVEMENT",
        "SEANCE_NON_RENSEIGNEE",
    ]
    assert risk_row["capacite_future_minutes"] == 60
    assert risk_row["capacite_future_semestre_minutes"] == 0
    CalendrierSemestre.unscoped.filter(classe=scenario.classe).update(jours_feries=[])
    regular_day = scenario.director_client.get(ATTENTION_URL)
    assert regular_day.status_code == 200
    assert regular_day.data["modules"][0]["capacite_future_semestre_minutes"] == 60
    assert overdue.date == today - timedelta(days=3)
    assert len(additional_overdue) == 3


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-32")
@pytest.mark.rule("RG-37")
@pytest.mark.rule("RG-42")
def test_combined_filters_are_shared_and_progression_remains_cumulative() -> None:
    scenario = _make_context("combined")
    today = timezone.localdate()
    completed_day = today - timedelta(days=7)
    selected_day = today + timedelta(days=2)
    completed = _publish_session(scenario, day=completed_day, week_number=7)
    selected = _publish_session(scenario, day=selected_day, week_number=1)
    _current_declaration(scenario, completed)
    audit_count = AuditLog.objects.count()
    alert_count = Alerte.unscoped.count()
    module_status = scenario.module.statut

    params = {
        "annee": str(scenario.annee.pk),
        "semestre": "1",
        "mois": str(selected_day.month),
        "semaine": "1",
        "du": selected_day.isoformat(),
        "au": selected_day.isoformat(),
        "filiere": str(scenario.filiere.pk),
        "promotion": scenario.classe.promotion,
        "classe": str(scenario.classe.pk),
        "module": str(scenario.module.pk),
        "statut": "NON_RENSEIGNE",
        "statut_module": "EN_COURS",
        "q": scenario.module.intitule_officiel,
    }
    responses = [scenario.director_client.get(endpoint, params) for endpoint in ENDPOINTS]

    assert all(response.status_code == 200 for response in responses)
    expected_filters = {
        "annee": str(scenario.annee.pk),
        "semestre": 1,
        "mois": selected_day.month,
        "semaine": 1,
        "du": selected_day.isoformat(),
        "au": selected_day.isoformat(),
        "filiere": str(scenario.filiere.pk),
        "promotion": scenario.classe.promotion,
        "classe": str(scenario.classe.pk),
        "module": str(scenario.module.pk),
        "enseignant": None,
        "statut": "NON_RENSEIGNE",
        "statut_module": "EN_COURS",
        "q": scenario.module.intitule_officiel,
    }
    assert [response.data["filtres"] for response in responses] == [expected_filters] * 3
    assert selected.date == selected_day
    kpis, series, _attention = [response.data for response in responses]

    # The selected period contains one unreported upcoming hour; cumulative
    # module progression still includes the declared hour from last week.
    assert kpis["seances"]["programmees"] == 1
    assert kpis["seances"]["echues"] == 0
    assert kpis["seances"]["taux_declaration"] is None
    assert kpis["seances"]["minutes_programmees"] == 60
    assert kpis["modules"]["effectue_minutes"] == 60
    assert kpis["modules"]["restant_minutes"] == scenario.module.volume_minutes - 60
    assert series["heures"] == [
        {"date": selected_day.isoformat(), "minutes_programmees": 60, "minutes_effectuees": 0}
    ]
    assert series["evolution_hebdomadaire"][0]["semaine"] == 1
    assert series["series_tronquee"] is False
    assert series["progression_modules_tronquee"] is False
    assert responses[2].data["modules_tronques"] is False
    filtered_out = scenario.director_client.get(
        KPI_URL,
        {"module": str(scenario.module.pk), "statut_module": "NON_COMMENCE"},
    )
    assert filtered_out.status_code == 200
    assert filtered_out.data["modules"]["total"] == 0
    assert filtered_out.data["seances"]["programmees"] == 0
    scenario.module.refresh_from_db()
    assert scenario.module.statut == module_status
    assert AuditLog.objects.count() == audit_count
    assert Alerte.unscoped.count() == alert_count


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-42")
def test_weekly_series_keeps_same_explicit_week_numbers_on_distinct_dates() -> None:
    scenario = _make_context("same-week-number")
    today = timezone.localdate()
    first_day = today - timedelta(days=14)
    second_day = today - timedelta(days=7)
    _publish_session(scenario, day=first_day, week_number=1)

    second_class = Classe.unscoped.create(
        filiere=scenario.filiere,
        niveau=Classe.Niveau.L3,
        promotion=scenario.classe.promotion,
        nom="Groupe secondaire",
        annee_academique=scenario.annee,
        est_active=True,
        active_depuis=scenario.annee.date_debut,
    )
    second_module = Module.unscoped.create(
        classe=second_class,
        semestre=1,
        code=f"EP7-{uuid.uuid4().hex[:8]}",
        intitule_officiel="Module secondaire",
        intitule_normalise="module secondaire",
        volume_minutes=120,
        statut=Module.Statut.NON_COMMENCE,
    )
    monday = second_day - timedelta(days=second_day.weekday())
    draft = prepare_programmation_version(
        actor=scenario.admin,
        classe_id=second_class.pk,
        annee_academique_id=scenario.annee.pk,
        numero_semaine=1,
        date_debut=monday,
        date_fin=monday + timedelta(days=6),
        sessions=[
            {
                "date": second_day,
                "heure_debut": time(9, 0),
                "heure_fin": time(10, 0),
                "module_id": second_module.pk,
                "intitule_source": second_module.intitule_officiel,
            }
        ],
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.43",
    )
    confirm_programmation_version(
        actor=scenario.admin,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.43",
    )

    response = scenario.director_client.get(SERIES_URL)
    assert response.status_code == 200
    weeks = response.data["evolution_hebdomadaire"]
    assert [item["semaine"] for item in weeks] == [1, 1]
    assert len({item["date_debut"] for item in weeks}) == 2


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-32")
@pytest.mark.rule("RG-37")
def test_dashboard_progression_matches_independent_integer_minute_recalculation() -> None:
    scenario = _make_context("independent", volume_minutes=180)
    today = timezone.localdate()
    occurrences: list[SeanceVersion] = []
    statuses = ["EFFECTUE", "ANNULE", "PARTIEL"]
    for offset, status in enumerate(statuses, start=1):
        occurrence = _publish_session(
            scenario,
            day=today - timedelta(days=offset * 7),
            week_number=offset,
            start=time(8 + offset, 0),
            end=time(8 + offset, 40),
        )
        _current_declaration(scenario, occurrence, status=status)
        occurrences.append(occurrence)

    response = scenario.director_client.get(KPI_URL)
    assert response.status_code == 200
    series_response = scenario.director_client.get(SERIES_URL)
    assert series_response.status_code == 200

    # Independent reference calculation over current declarations and official
    # rows, in whole minutes. The non-delivered categories remain distinct.
    now = timezone.now()
    reference_rows = [
        OccurrenceProgression(
            duree_minutes=row.duree_minutes,
            statut_declaration=status,
            debut=timezone.make_aware(
                datetime.combine(row.date, row.heure_debut), timezone.get_current_timezone()
            ),
            fin=timezone.make_aware(
                datetime.combine(row.date, row.heure_fin), timezone.get_current_timezone()
            ),
            type_seance=row.type_seance,
        )
        for row, status in zip(occurrences, statuses, strict=True)
    ]
    expected = calculer_progression(scenario.module.volume_minutes, reference_rows, maintenant=now)
    modules = response.data["modules"]

    assert modules["volume_officiel_minutes"] == expected.volume_minutes
    assert modules["effectue_minutes"] == expected.effectue_minutes
    assert modules["restant_minutes"] == expected.restant_minutes
    assert modules["depassement_minutes"] == expected.depassement_minutes
    assert modules["minutes_non_dispensees"] == {
        status: expected.heures_non_dispensees_minutes_par_statut[status]
        for status in ("NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
    }
    assert sum(item["nombre"] for item in series_response.data["statuts"]) == len(occurrences)


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-34")
@pytest.mark.rule("RG-36")
def test_dashboard_preserves_append_only_finish_and_reopening_module_statuses() -> None:
    scenario = _make_context("lifecycle", volume_minutes=60)
    occurrence = _publish_session(
        scenario,
        day=timezone.localdate() - timedelta(days=7),
        week_number=24,
    )
    _current_declaration(scenario, occurrence)
    event_time = timezone.now() - timedelta(days=3)

    FinModule.unscoped.create(
        module=scenario.module,
        type=FinModule.Type.FIN_NORMALE,
        heures_effectuees_min=60,
        heures_restantes_min=0,
        acteur_type=FinModule.ActorType.USER,
        acteur=scenario.delegate,
        signature_hash="d" * 64,
        le=event_time,
    )
    normal_finish = scenario.director_client.get(KPI_URL)
    assert normal_finish.data["modules"]["par_statut"]["TERMINE"] == 1

    FinModule.unscoped.create(
        module=scenario.module,
        type=FinModule.Type.REOUVERTURE,
        observation_ou_justification="Rattrapage demandé.",
        heures_effectuees_min=60,
        heures_restantes_min=0,
        acteur_type=FinModule.ActorType.USER,
        acteur=scenario.director,
        signature_hash="e" * 64,
        le=event_time + timedelta(days=1),
    )
    reopened = scenario.director_client.get(KPI_URL)
    assert reopened.data["modules"]["par_statut"]["EN_COURS"] == 1

    FinModule.unscoped.create(
        module=scenario.module,
        type=FinModule.Type.REOUVERTURE_AUTO,
        heures_effectuees_min=0,
        heures_restantes_min=60,
        acteur_type=FinModule.ActorType.SYSTEME,
        acteur=None,
        signature_hash="",
        le=event_time + timedelta(days=2),
    )
    volume_reached = scenario.director_client.get(KPI_URL)
    assert volume_reached.data["modules"]["par_statut"]["VOLUME_ATTEINT"] == 1

    FinModule.unscoped.create(
        module=scenario.module,
        type=FinModule.Type.FIN_ANTICIPEE,
        observation_ou_justification="Clôture anticipée validée.",
        heures_effectuees_min=60,
        heures_restantes_min=1,
        acteur_type=FinModule.ActorType.USER,
        acteur=scenario.director,
        signature_hash="f" * 64,
        le=event_time + timedelta(days=3),
    )
    exceptional_finish = scenario.director_client.get(KPI_URL)
    assert exceptional_finish.data["modules"]["par_statut"]["CLOTURE_EXCEPTIONNEL"] == 1


@pytest.mark.django_db
@pytest.mark.integration
def test_dashboard_series_and_attention_report_result_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = _make_context("truncation", volume_minutes=120)
    second_module = Module.unscoped.create(
        classe=scenario.classe,
        semestre=1,
        code=f"EP7-{uuid.uuid4().hex[:8]}",
        intitule_officiel="Deuxième module",
        intitule_normalise="deuxième module",
        volume_minutes=120,
        statut=Module.Statut.NON_COMMENCE,
    )
    monday = timezone.localdate() - timedelta(days=14)
    monday -= timedelta(days=monday.weekday())
    sunday = monday + timedelta(days=6)
    session_rows = [
        (monday, time(8, 0), scenario.module),
        (monday + timedelta(days=1), time(8, 0), scenario.module),
        (monday + timedelta(days=2), time(8, 0), scenario.module),
        (monday + timedelta(days=2), time(9, 0), second_module),
    ]
    draft = prepare_programmation_version(
        actor=scenario.admin,
        classe_id=scenario.classe.pk,
        annee_academique_id=scenario.annee.pk,
        numero_semaine=33,
        date_debut=monday,
        date_fin=sunday,
        sessions=[
            {
                "date": day,
                "heure_debut": start,
                "heure_fin": (datetime.combine(day, start) + timedelta(hours=1)).time(),
                "module_id": module.pk,
                "intitule_source": module.intitule_officiel,
            }
            for day, start, module in session_rows
        ],
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.42",
    )
    confirm_programmation_version(
        actor=scenario.admin,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.42",
    )
    monkeypatch.setattr("apps.dashboard.services.MAX_SERIES_DATES", 2)
    monkeypatch.setattr("apps.dashboard.services.MAX_MODULE_ROWS", 1)

    series = dashboard_series(scenario.director, {})
    attention = dashboard_attention(scenario.director, {})

    assert series["series_tronquee"] is True
    assert len(series["heures"]) == 2
    assert series["progression_modules_tronquee"] is True
    assert len(series["progression_modules"]) == 1
    assert attention["modules_tronques"] is True
    assert len(attention["modules"]) == 1


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-32")
@pytest.mark.rule("RG-37")
@pytest.mark.rule("AC-15")
def test_sql_dashboard_aggregates_match_python_reference_for_1000_sessions() -> None:
    scenario = _make_context("one-thousand", volume_minutes=500)
    today = timezone.localdate()
    session_day = today - timedelta(days=2)
    monday = session_day - timedelta(days=session_day.weekday())
    sunday = monday + timedelta(days=6)
    rng = random.Random(147)
    statuses = (
        "EFFECTUE",
        "NON_EFFECTUE",
        "ANNULE",
        "REPORTE",
        "PARTIEL",
        "NON_RENSEIGNE",
    )
    generated_statuses = [rng.choice(statuses) for _ in range(1000)]
    sessions: list[dict[str, object]] = []
    for minute in range(1000):
        start = time(minute // 60, minute % 60)
        end_minute = minute + 1
        end = time(end_minute // 60, end_minute % 60)
        sessions.append(
            {
                "date": session_day,
                "heure_debut": start,
                "heure_fin": end,
                "module_id": scenario.module.pk,
                "intitule_source": scenario.module.intitule_officiel,
            }
        )
    draft = prepare_programmation_version(
        actor=scenario.admin,
        classe_id=scenario.classe.pk,
        annee_academique_id=scenario.annee.pk,
        numero_semaine=31,
        date_debut=monday,
        date_fin=sunday,
        sessions=sessions,
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.41",
    )
    official = confirm_programmation_version(
        actor=scenario.admin,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"{REQUEST_ID}-{uuid.uuid4()}",
        ip="192.0.2.41",
    )
    occurrences = list(SeanceVersion.unscoped.filter(version=official).order_by("heure_debut"))
    assert len(occurrences) == 1000

    lot = DeclarationLot.unscoped.create(
        classe=scenario.classe,
        date=session_day,
        delegue=scenario.delegate,
        methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        cle_idempotence=uuid.uuid4(),
        contenu_hash="c" * 64,
    )
    declarations: list[Declaration] = []
    for index, (occurrence, status) in enumerate(zip(occurrences, generated_statuses, strict=True)):
        if status == "NON_RENSEIGNE":
            continue
        declarations.append(
            Declaration(
                seance=occurrence.seance,
                lot=lot,
                statut=status,
                observation=(
                    "Observation de test" if status in {"ANNULE", "REPORTE", "PARTIEL"} else ""
                ),
                version=1,
                est_courante=True,
                declare_par=scenario.delegate,
                signature_payload={"test": True},
                signature_hash=hashlib.sha256(str(index).encode()).hexdigest(),
            )
        )
    Declaration.unscoped.bulk_create(declarations, batch_size=250)

    response = scenario.director_client.get(KPI_URL)
    assert response.status_code == 200
    session_kpis = response.data["seances"]
    module_kpis = response.data["modules"]
    expected_performed = generated_statuses.count("EFFECTUE")
    expected_unreported = generated_statuses.count("NON_RENSEIGNE")
    expected_declared = 1000 - expected_unreported
    expected_non_dispensed = {
        status: generated_statuses.count(status)
        for status in ("NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
    }

    # The endpoint uses SQL conditional Count/Sum. These expected values are
    # recomputed independently from the generated source list in Python.
    assert session_kpis["programmees"] == 1000
    assert session_kpis["echues"] == 1000
    assert session_kpis["echues_declarees"] == expected_declared
    assert session_kpis["effectuees"] == expected_performed
    assert session_kpis["non_renseignees"] == expected_unreported
    assert session_kpis["minutes_programmees"] == 1000
    assert session_kpis["minutes_effectuees"] == expected_performed
    assert session_kpis["minutes_non_dispensees"] == expected_non_dispensed
    assert module_kpis["effectue_minutes"] == expected_performed
    assert module_kpis["restant_minutes"] == max(0, 500 - expected_performed)
    assert module_kpis["depassement_minutes"] == max(0, expected_performed - 500)
    assert module_kpis["minutes_non_dispensees"] == expected_non_dispensed
