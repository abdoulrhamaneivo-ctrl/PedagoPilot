from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import Http404
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.domain import is_due_after, monday_for, stable_deduplication_key
from apps.alerts.models import Alerte, AlerteEmail
from apps.alerts.services import (
    AlerteValidationError,
    _alerter_modules_a_surveiller,
    _claim_email_delivery,
    _finish_email_failure,
    _mark_outbox_configuration_missing,
    creer_alerte,
    evaluer_alertes_periodiques,
    livrer_email_alerte,
    marquer_alerte_lue,
    notifier_demande_rectification,
    notifier_import,
    notifier_revision_a_valider,
    relancer_outbox_email,
)
from apps.audit.models import AuditLog
from apps.imports.models import ImportDocument
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Filiere,
    Institution,
    Module,
)
from apps.suivi.domain import BUSINESS_TIME_ZONE
from apps.suivi.models import Declaration, DeclarationLot

ALERT_TEST_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "alerts-ep8-test-cache",
    }
}


def _make_user(label: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=f"{label}-{uuid.uuid4().hex[:10]}@example.test",
        password="Correct-Horse-29!",
        nom=f"Compte {label}",
        role=role,
    )


def _make_context(
    label: str,
    *,
    current_year: bool = False,
    academic_year: AnneeAcademique | None = None,
):
    institution = Institution.unscoped.create(nom=f"Institution {label}-{uuid.uuid4().hex[:5]}")
    filiere = Filiere.unscoped.create(
        institution=institution,
        nom=f"Filière {label}-{uuid.uuid4().hex[:5]}",
    )
    year = academic_year or AnneeAcademique.unscoped.create(
        libelle=f"ep8-{uuid.uuid4().hex[:12]}",
        date_debut=date(2020, 1, 1),
        date_fin=date(2030, 12, 31),
        est_courante=current_year,
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion="2026-2027",
        nom=f"Groupe {label}-{uuid.uuid4().hex[:5]}",
        annee_academique=year,
        est_active=True,
        active_depuis=date(2020, 1, 1),
    )
    module = Module.unscoped.create(
        classe=classe,
        semestre=1,
        intitule_officiel=f"Module {label}",
        intitule_normalise=f"module {label}".casefold(),
        volume_minutes=180,
        statut=Module.Statut.NON_COMMENCE,
    )
    delegate = _make_user(f"delegate-{label}", Utilisateur.Role.DELEGUE)
    director = _make_user(f"director-{label}", Utilisateur.Role.DIRECTEUR)
    admin = _make_user(f"admin-{label}", Utilisateur.Role.ADMIN_PLATEFORME)
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )
    return institution, filiere, year, classe, module, delegate, director, admin


def _publish_week(
    context,
    *,
    day: date,
    start: time = time(9, 0),
    duration_minutes: int = 60,
    week_number: int = 48,
    end_announced: bool = False,
):
    _institution, _filiere, year, classe, module, _delegate, _director, admin = context
    week_start = day - timedelta(days=day.weekday())
    week_end = week_start + timedelta(days=6)
    start_minutes = start.hour * 60 + start.minute
    end_minutes = start_minutes + duration_minutes
    draft = prepare_programmation_version(
        actor=admin,
        classe_id=classe.pk,
        annee_academique_id=year.pk,
        numero_semaine=week_number,
        date_debut=week_start,
        date_fin=week_end,
        sessions=[
            {
                "date": day,
                "heure_debut": start,
                "heure_fin": time(end_minutes // 60, end_minutes % 60),
                "module_id": module.pk,
                "intitule_source": module.intitule_officiel,
                "fin_module_annoncee": end_announced,
            }
        ],
        request_id=f"ep8-prepare-{uuid.uuid4()}",
        ip="192.0.2.18",
    )
    official = confirm_programmation_version(
        actor=admin,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id=f"ep8-confirm-{uuid.uuid4()}",
        ip="192.0.2.18",
    )
    occurrence = SeanceVersion.unscoped.get(version=official)
    return official, occurrence


def _make_declaration(
    context,
    occurrence: SeanceVersion,
    *,
    status: str = Declaration.Statut.EFFECTUE,
    declared_at: datetime | None = None,
) -> Declaration:
    _institution, _filiere, _year, classe, _module, delegate, _director, _admin = context
    lot = DeclarationLot.unscoped.create(
        classe=classe,
        date=occurrence.date,
        delegue=delegate,
        methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        cle_idempotence=uuid.uuid4(),
        contenu_hash="a" * 64,
    )
    return Declaration.unscoped.create(
        seance=occurrence.seance,
        lot=lot,
        statut=status,
        observation="Report demandé" if status == Declaration.Statut.REPORTE else "",
        declare_par=delegate,
        declare_le=declared_at or timezone.now(),
        signature_hash="b" * 64,
    )


def _make_email_delivery(
    delegate: Utilisateur,
    *,
    state: str = AlerteEmail.Etat.EN_ATTENTE,
    attempts: int = 0,
    retry_at: datetime | None = None,
    lease_until: datetime | None = None,
) -> AlerteEmail:
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=ImportDocument.Etat.NEEDS_REVIEW,
        resultat_json={},
    )
    alert = Alerte.unscoped.create(
        destinataire=delegate,
        import_document=document,
        type=Alerte.Type.IMPORT_A_VERIFIER,
        cle_dedup=f"outbox-matrix:{uuid.uuid4()}",
    )
    now = timezone.now()
    return AlerteEmail.objects.create(
        alerte=alert,
        etat=state,
        tentatives=attempts,
        dernier_essai_le=now if attempts else None,
        prochaine_tentative_le=retry_at,
        verrou_jusqua=lease_until,
        envoyee_le=now if state == AlerteEmail.Etat.ENVOYEE else None,
    )


@pytest.mark.django_db
@pytest.mark.rule("S4")
def test_alert_domain_normalizes_keys_and_rejects_untrusted_payloads() -> None:
    event_id = uuid.uuid4()
    key = stable_deduplication_key(Alerte.Type.IMPORT_A_VERIFIER, event_id, "recipient")
    assert key == stable_deduplication_key(Alerte.Type.IMPORT_A_VERIFIER, event_id, "recipient")
    assert str(event_id) not in key
    assert monday_for(date(2026, 11, 26)) == date(2026, 11, 23)
    session_end = datetime(2026, 11, 25, 12, tzinfo=BUSINESS_TIME_ZONE)
    due_time = datetime(2026, 11, 26, 12, tzinfo=BUSINESS_TIME_ZONE)
    assert not is_due_after(session_end, now=due_time, delay=timedelta(hours=24))
    assert is_due_after(
        session_end,
        now=due_time + timedelta(microseconds=1),
        delay=timedelta(hours=24),
    )

    context = _make_context("payload-validation")
    _institution, _filiere, _year, classe, module, delegate, *_ = context
    args = {
        "destinataire_id": delegate.pk,
        "type_alerte": Alerte.Type.MODULE_A_SURVEILLER,
        "cle_dedup": f"validation:{uuid.uuid4()}",
        "module_id": module.pk,
    }
    for invalid_payload in (
        {"observation": "free text is forbidden"},
        {"date_reference": "2026-02-31"},
        {"date_reference": date(2026, 11, 26)},
        {"numero_semaine": 54},
        {"heures_restantes_min": True},
    ):
        with pytest.raises(AlerteValidationError):
            creer_alerte(**args, payload=invalid_payload)
    with pytest.raises(AlerteValidationError, match="exactly one"):
        creer_alerte(
            **{**args, "classe_id": classe.pk},
            payload={},
        )
    with pytest.raises(AlerteValidationError, match="Unsupported alert type"):
        creer_alerte(
            **{**args, "type_alerte": "UNKNOWN"},
            payload={},
        )
    with pytest.raises(AlerteValidationError, match="does not match"):
        creer_alerte(
            **{**args, "type_alerte": Alerte.Type.IMPORT_BLOQUE},
            payload={},
        )
    with pytest.raises(AlerteValidationError, match="does not match"):
        creer_alerte(
            **{**args, "type_alerte": Alerte.Type.SEANCES_JOUR_NON_DECLAREES},
            payload={},
        )
    with pytest.raises(AlerteValidationError, match="Email is not an allowed channel"):
        creer_alerte(**args, payload={}, email=True)
    with pytest.raises(AlerteValidationError, match="ISO date"):
        creer_alerte(
            **args,
            payload={"date_reference": "20261126"},
        )


@pytest.mark.django_db
@pytest.mark.rule("RG-13")
@pytest.mark.rule("S10")
@pytest.mark.parametrize(
    ("state", "expected_type"),
    [
        (ImportDocument.Etat.NEEDS_REVIEW, Alerte.Type.IMPORT_A_VERIFIER),
        (ImportDocument.Etat.BLOCKED, Alerte.Type.IMPORT_BLOQUE),
    ],
)
def test_import_alerts_are_idempotent_private_and_wait_for_email_configuration(
    state: str,
    expected_type: str,
) -> None:
    context = _make_context(f"import-{state}")
    *_, delegate, _director, _admin = context
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=state,
        resultat_json={},
    )

    with override_settings(ALERT_EMAIL_ENABLED=False):
        first = notifier_import(document)
        replay = notifier_import(document)

    assert len(first) == len(replay) == 1
    assert first[0].pk == replay[0].pk
    assert first[0].destinataire_id == delegate.pk
    assert first[0].type == expected_type
    assert first[0].import_document_id == document.pk
    assert first[0].payload == {}
    outbox = AlerteEmail.objects.get(alerte=first[0])
    assert outbox.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION
    assert "destinataire" not in {field.name for field in AlerteEmail._meta.fields}
    assert "email" not in {field.name for field in AlerteEmail._meta.fields}
    assert "corps" not in {field.name for field in AlerteEmail._meta.fields}
    assert delegate.email not in str(outbox)
    unsupported = document
    unsupported.etat = ImportDocument.Etat.READY_FOR_REVIEW
    assert notifier_import(unsupported) == ()
    unsupported.importe_par.is_active = False
    unsupported.etat = ImportDocument.Etat.BLOCKED
    assert notifier_import(unsupported) == ()


@pytest.mark.django_db
@pytest.mark.rule("EP6-Q2")
def test_unmatched_official_module_import_alerts_platform_admin_without_source_text() -> None:
    context = _make_context("unmatched-module-admin-alert")
    delegate = context[5]
    admin = context[7]
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=ImportDocument.Etat.NEEDS_REVIEW,
        resultat_json={},
        anomalies_json=[
            {
                "code": "V05_UNMATCHED_MODULE",
                "severity": "WARNING",
                "description": "Raw source title excluded from notification",
                "evidence": "Original PDF text",
                "cell_id": "2026-11-25:slot-1",
            }
        ],
    )

    alerts = notifier_import(document)

    assert len(alerts) == 2
    admin_alert = next(alert for alert in alerts if alert.destinataire_id == admin.pk)
    assert admin_alert.type == Alerte.Type.IMPORT_A_VERIFIER
    assert admin_alert.payload == {}
    assert "Raw source title" not in str(admin_alert.payload)


@pytest.mark.django_db
@pytest.mark.rule("RG-21")
@pytest.mark.rule("RG-42")
def test_official_new_week_and_revision_waiting_for_review_notify_the_right_roles() -> None:
    context = _make_context("programming-events")
    _institution, _filiere, year, classe, module, delegate, director, admin = context
    day = date(2026, 11, 24)
    official, occurrence = _publish_week(context, day=day, week_number=48)

    new_week_alerts = Alerte.unscoped.filter(
        type=Alerte.Type.NOUVELLE_SEMAINE,
        programmation_version=official,
    )
    assert set(new_week_alerts.values_list("destinataire_id", flat=True)) == {
        delegate.pk,
        director.pk,
    }
    assert notifier_revision_a_valider(official) == ()

    _make_declaration(context, occurrence)
    revision = prepare_programmation_version(
        actor=admin,
        classe_id=classe.pk,
        annee_academique_id=year.pk,
        numero_semaine=48,
        date_debut=day - timedelta(days=day.weekday()),
        date_fin=day - timedelta(days=day.weekday()) + timedelta(days=6),
        sessions=[
            {
                "date": day,
                "heure_debut": time(11, 0),
                "heure_fin": time(12, 0),
                "module_id": module.pk,
                "intitule_source": module.intitule_officiel,
            }
        ],
        request_id=f"ep8-revision-{uuid.uuid4()}",
        ip="192.0.2.19",
    )
    assert revision.statut == ProgrammationVersion.Statut.A_VALIDER
    revision_alerts = Alerte.unscoped.filter(
        type=Alerte.Type.REVISION_A_VALIDER,
        programmation_version=revision,
    )
    assert list(revision_alerts.values_list("destinataire_id", flat=True)) == [director.pk]
    assert revision_alerts.get().payload["numero_semaine"] == 48


@pytest.mark.django_db
@pytest.mark.rule("RG-20")
@pytest.mark.rule("S10")
def test_official_end_marker_and_rectification_request_notify_delegate_without_reason() -> None:
    context = _make_context("end-and-rectification")
    _institution, _filiere, _year, _classe, _module, delegate, director, _admin = context
    _official, occurrence = _publish_week(
        context,
        day=date(2026, 11, 24),
        week_number=49,
        end_announced=True,
    )
    module = context[4]
    marker_alert = Alerte.unscoped.get(
        type=Alerte.Type.FIN_MODULE_A_SIGNALER,
        module=module,
    )
    assert marker_alert.destinataire_id == delegate.pk
    assert marker_alert.destinataire_id != director.pk

    declaration = _make_declaration(context, occurrence)
    with mock.patch.object(declaration, "motif_rectification", "Motif privé", create=True):
        alerts = notifier_demande_rectification(declaration)
    assert len(alerts) == 1
    assert alerts[0].destinataire_id == delegate.pk
    assert alerts[0].type == Alerte.Type.DEMANDE_RECTIFICATION
    assert "Motif privé" not in str(alerts[0].payload)
    assert alerts[0].payload == {"date_reference": declaration.declare_le.date().isoformat()}


@pytest.mark.django_db
@pytest.mark.rule("RG-28")
@pytest.mark.rule("RG-42")
def test_periodic_overdue_alerts_use_48_hour_threshold_and_are_idempotent() -> None:
    context = _make_context("overdue")
    now = datetime(2026, 11, 27, 18, 0, tzinfo=BUSINESS_TIME_ZONE)
    session_day = now.date() - timedelta(days=2)
    _publish_week(context, day=session_day, start=time(9, 0), week_number=50)

    with override_settings(
        DASHBOARD_UNREPORTED_AFTER_HOURS=48,
    ):
        evaluer_alertes_periodiques(now=now)
        evaluer_alertes_periodiques(now=now)

    _institution, _filiere, _year, _classe, _module, delegate, director, _admin = context
    overdue = Alerte.unscoped.filter(
        type=Alerte.Type.DECLARATION_EN_RETARD,
        seance__isnull=False,
    )
    assert overdue.count() == 2
    assert set(overdue.values_list("destinataire_id", flat=True)) == {
        delegate.pk,
        director.pk,
    }
    assert Alerte.unscoped.filter(type=Alerte.Type.MODULE_A_SURVEILLER).count() == 1
    assert all(row.payload["date_reference"] == session_day.isoformat() for row in overdue)


@pytest.mark.django_db
@pytest.mark.rule("RG-24")
def test_daily_end_reminder_runs_at_six_pm_for_today_and_targets_delegate_only() -> None:
    context = _make_context("daily-reminder")
    today = timezone.localdate(timezone=BUSINESS_TIME_ZONE)
    before_reminder_time = datetime.combine(today, time(17, 59), tzinfo=BUSINESS_TIME_ZONE)
    at_reminder_time = datetime.combine(today, time(18, 0), tzinfo=BUSINESS_TIME_ZONE)
    _publish_week(context, day=today, start=time(9, 0), week_number=51)

    evaluer_alertes_periodiques(now=before_reminder_time)
    assert not Alerte.unscoped.filter(type=Alerte.Type.SEANCES_JOUR_NON_DECLAREES).exists()

    evaluer_alertes_periodiques(now=at_reminder_time)
    evaluer_alertes_periodiques(now=at_reminder_time)

    _institution, _filiere, _year, _classe, _module, delegate, director, _admin = context
    reminders = Alerte.unscoped.filter(type=Alerte.Type.SEANCES_JOUR_NON_DECLAREES)
    assert reminders.count() == 1
    reminder = reminders.get()
    assert reminder.destinataire_id == delegate.pk
    assert reminder.destinataire_id != director.pk
    assert reminder.payload == {"nombre_seances": 1, "date_reference": today.isoformat()}
    assert AlerteEmail.objects.filter(
        alerte=reminder,
        etat=AlerteEmail.Etat.ATTENTE_CONFIGURATION,
    ).exists()


@pytest.mark.django_db
@pytest.mark.rule("EP6-Q3")
def test_report_without_makeup_alerts_both_assigned_roles_after_configured_seven_days() -> None:
    context = _make_context("report-seven-days")
    now = datetime(2026, 11, 26, 12, 0, tzinfo=BUSINESS_TIME_ZONE)
    report_day = now.date() - timedelta(days=10)
    _official, occurrence = _publish_week(context, day=report_day, week_number=52)
    report_time = now - timedelta(days=8)
    report = _make_declaration(
        context,
        occurrence,
        status=Declaration.Statut.REPORTE,
        declared_at=report_time,
    )

    with override_settings(ALERT_REPORT_NO_MAKEUP_AFTER_DAYS=7):
        evaluer_alertes_periodiques(now=now)
        evaluer_alertes_periodiques(now=now)

    _institution, _filiere, _year, _classe, _module, delegate, director, _admin = context
    alerts = Alerte.unscoped.filter(
        type=Alerte.Type.REPORT_SANS_NOUVELLE_DATE,
        declaration=report,
    )
    assert set(alerts.values_list("destinataire_id", flat=True)) == {delegate.pk, director.pk}
    assert alerts.count() == 2
    assert all(row.payload["date_reference"] == report_time.date().isoformat() for row in alerts)


@pytest.mark.django_db
@pytest.mark.rule("EP4-Q1")
def test_no_programming_alert_requires_explicit_current_calendar_and_deduplicates() -> None:
    context = _make_context("week-without-programming", current_year=True)
    _institution, _filiere, _year, classe, _module, delegate, director, _admin = context
    monday = date(2026, 11, 30)
    sunday = monday + timedelta(days=6)
    CalendrierSemestre.unscoped.create(
        classe=classe,
        semestre=1,
        date_debut=monday,
        date_fin=sunday,
        jours_feries=[],
    )
    now = datetime.combine(monday, time(10, 0), tzinfo=BUSINESS_TIME_ZONE)

    evaluer_alertes_periodiques(now=now)
    evaluer_alertes_periodiques(now=now)

    alerts = Alerte.unscoped.filter(type=Alerte.Type.SEMAINE_SANS_PROGRAMMATION)
    assert set(alerts.values_list("destinataire_id", flat=True)) == {delegate.pk, director.pk}
    assert alerts.count() == 2
    assert all(row.payload == {"date_reference": monday.isoformat()} for row in alerts)
    assert all("numero_semaine" not in row.payload for row in alerts)


@pytest.mark.django_db
@pytest.mark.rule("S2")
@pytest.mark.rule("S10")
def test_alert_inbox_serializes_non_module_subject_and_hides_foreign_alerts() -> None:
    context = _make_context("inbox")
    _institution, _filiere, _year, classe, _module, delegate, _director, _admin = context
    other_context = _make_context("inbox-other")
    other_delegate = other_context[5]
    own_alert = creer_alerte(
        destinataire_id=delegate.pk,
        type_alerte=Alerte.Type.SEANCES_JOUR_NON_DECLAREES,
        payload={"nombre_seances": 2, "date_reference": "2026-11-25"},
        cle_dedup=f"inbox:{uuid.uuid4()}",
        classe_id=classe.pk,
    )
    foreign_alert = creer_alerte(
        destinataire_id=other_delegate.pk,
        type_alerte=Alerte.Type.SEANCES_JOUR_NON_DECLAREES,
        payload={"nombre_seances": 1, "date_reference": "2026-11-25"},
        cle_dedup=f"inbox:{uuid.uuid4()}",
        classe_id=other_context[3].pk,
    )
    own_client, foreign_client = APIClient(), APIClient()
    own_client.force_login(delegate)
    foreign_client.force_login(other_delegate)

    response = own_client.get("/api/v1/alertes/")
    assert response.status_code == 200
    result_rows = response.json()["results"]
    own_row = next(row for row in result_rows if row["id"] == str(own_alert.pk))
    assert own_row["sujet_type"] == "classe"
    assert own_row["sujet_id"] == str(classe.pk)
    assert own_row["classe_id"] == str(classe.pk)
    assert own_row["module_id"] is None
    assert own_row["payload"]["date_reference"] == "2026-11-25"
    assert all(row["id"] != str(foreign_alert.pk) for row in result_rows)

    cross_read = foreign_client.patch(
        f"/api/v1/alertes/{own_alert.pk}/lue/",
        {},
        format="json",
    )
    assert cross_read.status_code == 404


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_email_outbox_retries_with_generic_errors_then_sends_without_storing_address() -> None:
    context = _make_context("email-delivery")
    delegate = context[5]
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=ImportDocument.Etat.BLOCKED,
        resultat_json={},
    )
    alert = Alerte.unscoped.create(
        destinataire=delegate,
        import_document=document,
        type=Alerte.Type.IMPORT_BLOQUE,
        cle_dedup=f"email:{uuid.uuid4()}",
    )
    delivery = AlerteEmail.objects.create(
        alerte=alert,
        etat=AlerteEmail.Etat.EN_ATTENTE,
    )

    with override_settings(
        ALERT_EMAIL_ENABLED=True,
        ALERT_EMAIL_MAX_ATTEMPTS=2,
        DEFAULT_FROM_EMAIL="no-reply@example.test",
    ):
        with mock.patch(
            "apps.alerts.services.send_mail", side_effect=RuntimeError("private error")
        ):
            assert not livrer_email_alerte(delivery.pk)
        delivery.refresh_from_db()
        assert delivery.etat == AlerteEmail.Etat.EN_ATTENTE
        assert delivery.tentatives == 1
        assert delivery.code_erreur == "EMAIL_TRANSPORT_ERROR"
        assert delegate.email not in delivery.code_erreur

        delivery.prochaine_tentative_le = None
        delivery.save(update_fields=("prochaine_tentative_le",))
        with mock.patch("apps.alerts.services.send_mail", return_value=1) as send_mail:
            assert livrer_email_alerte(delivery.pk)
        send_mail.assert_called_once()
        assert send_mail.call_args.kwargs["recipient_list"] == [delegate.email]
        assert "Nouvelle notification" in send_mail.call_args.kwargs["subject"]
        delivery.refresh_from_db()
        assert delivery.etat == AlerteEmail.Etat.ENVOYEE
        assert delivery.tentatives == 2
        assert delivery.envoyee_le is not None


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_email_outbox_dispatch_is_disabled_until_configured_and_limits_retries() -> None:
    context = _make_context("email-outbox")
    delegate = context[5]
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=ImportDocument.Etat.NEEDS_REVIEW,
        resultat_json={},
    )
    alert = Alerte.unscoped.create(
        destinataire=delegate,
        import_document=document,
        type=Alerte.Type.IMPORT_A_VERIFIER,
        cle_dedup=f"email-outbox:{uuid.uuid4()}",
    )
    delivery = AlerteEmail.objects.create(alerte=alert, etat=AlerteEmail.Etat.EN_ATTENTE)

    with override_settings(ALERT_EMAIL_ENABLED=False):
        assert relancer_outbox_email() == 0

    with override_settings(
        ALERT_EMAIL_ENABLED=True,
        ALERT_EMAIL_MAX_ATTEMPTS=1,
        DEFAULT_FROM_EMAIL="no-reply@example.test",
    ):
        with mock.patch("apps.alerts.services._enqueue_email") as enqueue:
            assert relancer_outbox_email() == 1
        enqueue.assert_called_once_with(delivery.pk)
        with mock.patch("apps.alerts.services.send_mail", side_effect=OSError("smtp details")):
            assert not livrer_email_alerte(delivery.pk)
        delivery.refresh_from_db()
        assert delivery.etat == AlerteEmail.Etat.ECHEC
        assert delivery.tentatives == 1
        assert delivery.code_erreur == "EMAIL_TRANSPORT_ERROR"
        assert "smtp details" not in delivery.code_erreur


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_outbox_claims_cover_terminal_inactive_unconfigured_expired_and_deferred_rows() -> None:
    delegate = _make_user("outbox-claim", Utilisateur.Role.DELEGUE)
    future = timezone.now() + timedelta(hours=1)
    with override_settings(ALERT_EMAIL_ENABLED=True, DEFAULT_FROM_EMAIL="no-reply@example.test"):
        assert _claim_email_delivery(uuid.uuid4()) is None

        sent = _make_email_delivery(delegate, state=AlerteEmail.Etat.ENVOYEE, attempts=1)
        failed = _make_email_delivery(delegate, state=AlerteEmail.Etat.ECHEC)
        assert _claim_email_delivery(sent.pk) is None
        assert _claim_email_delivery(failed.pk) is None

        delegate.is_active = False
        delegate.save(update_fields=("est_actif",))
        inactive = _make_email_delivery(delegate)
        assert _claim_email_delivery(inactive.pk) is None
        inactive.refresh_from_db()
        assert inactive.etat == AlerteEmail.Etat.ECHEC
        assert inactive.code_erreur == "RECIPIENT_INACTIVE"

        delegate.is_active = True
        delegate.save(update_fields=("est_actif",))
        no_address = _make_email_delivery(delegate)
        delegate.email = ""
        delegate.save(update_fields=("email",))
        assert _claim_email_delivery(no_address.pk) is None
        no_address.refresh_from_db()
        assert no_address.code_erreur == "RECIPIENT_ADDRESS_UNAVAILABLE"
        delegate.email = f"restored-{uuid.uuid4().hex[:10]}@example.test"
        delegate.save(update_fields=("email",))

        retry_limit = _make_email_delivery(delegate, attempts=1)
        with override_settings(ALERT_EMAIL_MAX_ATTEMPTS=1):
            assert _claim_email_delivery(retry_limit.pk) is None
        retry_limit.refresh_from_db()
        assert retry_limit.etat == AlerteEmail.Etat.ECHEC
        assert retry_limit.code_erreur == "EMAIL_RETRY_LIMIT_REACHED"

        lease = _make_email_delivery(
            delegate,
            state=AlerteEmail.Etat.EN_COURS,
            attempts=1,
            lease_until=future,
        )
        deferred = _make_email_delivery(delegate, retry_at=future)
        assert _claim_email_delivery(lease.pk) is None
        assert _claim_email_delivery(deferred.pk) is None

        waiting_for_config = _make_email_delivery(
            delegate,
            state=AlerteEmail.Etat.ATTENTE_CONFIGURATION,
        )
        assert _claim_email_delivery(waiting_for_config.pk) is None
        waiting_for_config.refresh_from_db()
        assert waiting_for_config.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION
        assert waiting_for_config.tentatives == 0

    without_config = _make_email_delivery(delegate)
    with override_settings(ALERT_EMAIL_ENABLED=False):
        assert _claim_email_delivery(without_config.pk) is None
    without_config.refresh_from_db()
    assert without_config.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_outbox_recovery_and_send_rejection_keep_errors_generic() -> None:
    delegate = _make_user("outbox-recovery", Utilisateur.Role.DELEGUE)
    pending = _make_email_delivery(delegate, state=AlerteEmail.Etat.EN_ATTENTE)
    leased = _make_email_delivery(
        delegate,
        state=AlerteEmail.Etat.EN_COURS,
        attempts=1,
        lease_until=timezone.now() - timedelta(minutes=1),
    )
    waiting = _make_email_delivery(delegate, state=AlerteEmail.Etat.ATTENTE_CONFIGURATION)
    with override_settings(ALERT_EMAIL_ENABLED=True, DEFAULT_FROM_EMAIL="no-reply@example.test"):
        with mock.patch("apps.alerts.services._enqueue_email") as enqueue:
            assert relancer_outbox_email(limit=3) == 2
            assert enqueue.call_count == 2
            assert set(call.args[0] for call in enqueue.call_args_list) == {
                pending.pk,
                leased.pk,
            }
        waiting.refresh_from_db()
        assert waiting.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION

        rejected = _make_email_delivery(delegate)
        with mock.patch("apps.alerts.services.send_mail", return_value=0):
            assert not livrer_email_alerte(rejected.pk)
        rejected.refresh_from_db()
        assert rejected.etat == AlerteEmail.Etat.EN_ATTENTE
        assert rejected.code_erreur == "EMAIL_TRANSPORT_ERROR"

        missing_recipient = _make_email_delivery(delegate)
        with (
            mock.patch(
                "apps.alerts.services._claim_email_delivery",
                return_value=(missing_recipient, ""),
            ),
            mock.patch("apps.alerts.services._finish_email_failure") as finish,
        ):
            assert not livrer_email_alerte(missing_recipient.pk)
        finish.assert_called_once_with(
            missing_recipient.pk,
            code="RECIPIENT_ADDRESS_UNAVAILABLE",
        )


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_outbox_configuration_recovery_noops_for_missing_or_terminal_rows() -> None:
    delegate = _make_user("outbox-config", Utilisateur.Role.DELEGUE)
    sent = _make_email_delivery(delegate, state=AlerteEmail.Etat.ENVOYEE, attempts=1)
    failed = _make_email_delivery(delegate, state=AlerteEmail.Etat.ECHEC)
    pending = _make_email_delivery(
        delegate,
        state=AlerteEmail.Etat.EN_COURS,
        attempts=1,
        lease_until=timezone.now() + timedelta(minutes=5),
    )
    _mark_outbox_configuration_missing(uuid.uuid4())
    _mark_outbox_configuration_missing(sent.pk)
    _mark_outbox_configuration_missing(failed.pk)
    _mark_outbox_configuration_missing(pending.pk)
    sent.refresh_from_db()
    failed.refresh_from_db()
    pending.refresh_from_db()
    assert sent.etat == AlerteEmail.Etat.ENVOYEE
    assert failed.etat == AlerteEmail.Etat.ECHEC
    assert pending.etat == AlerteEmail.Etat.ATTENTE_CONFIGURATION
    assert pending.verrou_jusqua is None
    with mock.patch("apps.alerts.services.lock_email_delivery", side_effect=Http404):
        _finish_email_failure(uuid.uuid4(), code="EMAIL_TRANSPORT_ERROR")


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_alert_creation_dispatches_email_only_after_commit_and_swallows_broker_errors() -> None:
    context = _make_context("email-on-commit")
    delegate = context[5]
    document = ImportDocument.unscoped.create(
        importe_par=delegate,
        fichier_chemin=f"private/{uuid.uuid4()}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        etat=ImportDocument.Etat.BLOCKED,
        resultat_json={},
    )
    with override_settings(ALERT_EMAIL_ENABLED=True, DEFAULT_FROM_EMAIL="no-reply@example.test"):
        callbacks = []
        with mock.patch(
            "apps.alerts.services.transaction.on_commit",
            side_effect=callbacks.append,
        ):
            created = notifier_import(document)
        assert len(callbacks) == 1
        with mock.patch(
            "apps.alerts.tasks.deliver_alert_email.delay",
            side_effect=RuntimeError("broker secret"),
        ) as delay:
            callbacks[0]()
        assert len(created) == 1
        delay.assert_called_once()
    delivery = AlerteEmail.objects.get(alerte=created[0])
    assert delivery.etat == AlerteEmail.Etat.EN_ATTENTE
    assert "broker secret" not in delivery.code_erreur


@pytest.mark.django_db
@pytest.mark.rule("S2")
def test_mark_read_is_idempotent_and_rejects_inactive_or_foreign_actors() -> None:
    context = _make_context("mark-read")
    delegate = context[5]
    other_delegate = _make_context("mark-read-other")[5]
    alert = creer_alerte(
        destinataire_id=delegate.pk,
        type_alerte=Alerte.Type.SEANCES_JOUR_NON_DECLAREES,
        payload={},
        cle_dedup=f"mark-read:{uuid.uuid4()}",
        classe_id=context[3].pk,
    )
    first = marquer_alerte_lue(delegate, alert.pk)
    first_read_at = first.lue_le
    second = marquer_alerte_lue(delegate, alert.pk)
    assert second.lue_le == first_read_at

    delegate.is_active = False
    with pytest.raises(Http404):
        marquer_alerte_lue(delegate, alert.pk)
    delegate.is_active = True
    with mock.patch("apps.alerts.services.lock_alerte", return_value=alert):
        with pytest.raises(Http404):
            marquer_alerte_lue(other_delegate, alert.pk)


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_module_attention_skips_malformed_rows_and_uses_fallback_after_truncation() -> None:
    context = _make_context("module-attention-fallback")
    _institution, _filiere, _year, _classe, module, _delegate, director, _admin = context
    bad_rows = [
        None,
        {"module_id": 7, "raison_codes": []},
        {"module_id": "not-a-uuid", "raison_codes": []},
        {"module_id": str(uuid.uuid4()), "raison_codes": "not-a-list"},
        {"module_id": str(uuid.uuid4()), "raison_codes": []},
        {
            "module_id": str(uuid.uuid4()),
            "raison_codes": [],
            "effectue_minutes": True,
            "restant_minutes": 2,
        },
        {
            "module_id": str(uuid.uuid4()),
            "raison_codes": [],
            "effectue_minutes": 2,
            "restant_minutes": False,
        },
    ]
    fallback_row = {
        "module_id": str(module.pk),
        "raison_codes": ["PROGRESSION_LENTE"],
        "effectue_minutes": 30,
        "restant_minutes": 150,
    }
    with (
        mock.patch(
            "apps.alerts.services.timezone.now",
            return_value=datetime(2026, 11, 27, 18, 0, tzinfo=BUSINESS_TIME_ZONE),
        ),
        mock.patch(
            "apps.dashboard.services.dashboard_attention",
            side_effect=[
                {"modules": bad_rows, "modules_tronques": True},
                {"modules": [fallback_row]},
            ],
        ) as attention,
    ):
        assert _alerter_modules_a_surveiller() == 1
    assert attention.call_count == 2
    alert = Alerte.unscoped.get(type=Alerte.Type.MODULE_A_SURVEILLER, module=module)
    assert alert.destinataire_id == director.pk
    assert alert.payload == {
        "heures_effectuees_min": 30,
        "heures_restantes_min": 150,
        "periode_debut": "2026-11-21",
        "periode_fin": "2026-11-27",
    }


@pytest.mark.django_db
@pytest.mark.rule("S10")
def test_module_attention_ignores_directors_without_scope_and_non_list_dashboard_payloads() -> None:
    director = _make_user("module-no-scope", Utilisateur.Role.DIRECTEUR)
    with mock.patch(
        "apps.alerts.services.build_scope",
        return_value=SimpleNamespace(has_access=False),
    ):
        assert _alerter_modules_a_surveiller() == 0

    context = _make_context("module-bad-payload")
    scope_director = context[6]
    with (
        mock.patch(
            "apps.alerts.services.build_scope",
            return_value=SimpleNamespace(has_access=True),
        ),
        mock.patch(
            "apps.dashboard.services.dashboard_attention",
            return_value={"modules": None},
        ),
    ):
        assert _alerter_modules_a_surveiller() == 0
    assert director.pk != scope_director.pk


@pytest.mark.django_db
@pytest.mark.rule("EP4-Q1")
def test_week_without_programming_skips_holidays_and_official_programming() -> None:
    monday = date(2026, 11, 30)
    now = datetime.combine(monday, time(10, 0), tzinfo=BUSINESS_TIME_ZONE)
    holiday_context = _make_context("week-holiday", current_year=True)
    holiday_class = holiday_context[3]
    CalendrierSemestre.unscoped.create(
        classe=holiday_class,
        semestre=1,
        date_debut=monday,
        date_fin=monday + timedelta(days=6),
        jours_feries=[monday.isoformat()],
    )
    programmed_context = _make_context(
        "week-programmed",
        academic_year=holiday_context[2],
    )
    programmed_class = programmed_context[3]
    CalendrierSemestre.unscoped.create(
        classe=programmed_class,
        semestre=1,
        date_debut=monday,
        date_fin=monday + timedelta(days=6),
        jours_feries=[],
    )
    _publish_week(programmed_context, day=monday, week_number=49)

    with override_settings(ALERT_DAILY_END_DELAY_MINUTES=None):
        emitted = evaluer_alertes_periodiques(now=now)
    assert emitted["semaines"] == 0
    assert not Alerte.unscoped.filter(
        type=Alerte.Type.SEMAINE_SANS_PROGRAMMATION,
        classe_id__in=(holiday_class.pk, programmed_class.pk),
    ).exists()


@pytest.mark.django_db
@pytest.mark.rule("S4")
def test_database_rejects_alert_week_number_above_53() -> None:
    context = _make_context("week-number-db-constraint")
    _institution, _filiere, _year, _classe, module, delegate, _director, _admin = context
    accepted = creer_alerte(
        destinataire_id=delegate.pk,
        type_alerte=Alerte.Type.MODULE_A_SURVEILLER,
        payload={"numero_semaine": 53},
        cle_dedup=f"week-number-53:{uuid.uuid4()}",
        module_id=module.pk,
    )
    assert accepted.payload == {"numero_semaine": 53}

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Alerte.unscoped.create(
                destinataire=delegate,
                module=module,
                type=Alerte.Type.MODULE_A_SURVEILLER,
                payload={"numero_semaine": 54},
                cle_dedup=f"week-number-54:{uuid.uuid4()}",
            )


@pytest.mark.django_db
@pytest.mark.rule("RG-38")
def test_admin_alert_threshold_api_is_scoped_audited_and_updates_one_value() -> None:
    _institution, _filiere, _year, _classe, _module, _delegate, director, admin = _make_context(
        "threshold-api"
    )
    client = APIClient()
    client.force_authenticate(admin)

    with override_settings(CACHES=ALERT_TEST_CACHE):
        cache.clear()
        current = client.get("/api/v1/admin/alertes/seuils/")
        assert current.status_code == 200
        assert current.data == {
            "ecart_progression_minutes": 240,
            "sans_declaration_heures": 48,
            "report_sans_rattrapage_jours": 7,
        }

        updated = client.patch(
            "/api/v1/admin/alertes/seuils/",
            {"ecart_progression_minutes": 360},
            format="json",
        )
        assert updated.status_code == 200
        assert updated.data == {
            "ecart_progression_minutes": 360,
            "sans_declaration_heures": 48,
            "report_sans_rattrapage_jours": 7,
        }

        director_client = APIClient()
        director_client.force_authenticate(director)
        forbidden = director_client.patch(
            "/api/v1/admin/alertes/seuils/",
            {"sans_declaration_heures": 72},
            format="json",
        )
        assert forbidden.status_code == 403

    entry = AuditLog.objects.get(action="ALERT_THRESHOLDS_UPDATED")
    assert entry.actor_id == admin.pk
    assert entry.before["ecart_progression_minutes"] == 240
    assert entry.after["ecart_progression_minutes"] == 360
