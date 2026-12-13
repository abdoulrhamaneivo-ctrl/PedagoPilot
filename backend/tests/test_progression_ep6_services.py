from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import IntegrityError
from django.http import Http404, HttpRequest, HttpResponse
from django.test import RequestFactory

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import build_scope
from apps.accounts.services.authentication import reauthenticate
from apps.alerts.models import Alerte
from apps.alerts.services import (
    AlerteValidationError,
    creer_alerte,
    lister_alertes,
    marquer_alerte_lue,
)
from apps.audit.models import AuditLog
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.progression.domain import ProgressionValidationError
from apps.progression.models import FinModule
from apps.progression.services import (
    ProgressionConflict,
    detail_module_progression,
    lister_modules_progression,
    recalculer_modules_apres_declaration,
    reouvrir_modules_auto,
    rouvrir_module,
    signaler_fin_module,
)
from apps.referentiel.domain import ReferentielConflict
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution, Module
from apps.referentiel.services import update_module
from apps.suivi.domain import ReauthenticationRequired
from apps.suivi.models import Declaration, DeclarationLot
from apps.suivi.services import sign_declaration_lot

REQUEST_ID = "00000000-0000-4000-8000-000000000099"


def _empty_response(_request: HttpRequest) -> HttpResponse:
    return HttpResponse()


def make_user(email: str, role: str) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom=f"Compte {role}",
        role=role,
    )


def make_context(suffix: str, *, volume: int = 60) -> dict[str, Any]:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    annee = AnneeAcademique.unscoped.create(
        libelle=f"ep6-{uuid.uuid4().hex[:12]}",
        date_debut=date(2026, 9, 1),
        date_fin=date(2027, 8, 31),
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=annee,
        est_active=True,
        active_depuis=date(2026, 9, 1),
    )
    delegate = make_user(f"delegate-{suffix}@example.test", Utilisateur.Role.DELEGUE)
    director = make_user(f"director-{suffix}@example.test", Utilisateur.Role.DIRECTEUR)
    admin = make_user(f"admin-{suffix}@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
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
    module = Module.unscoped.create(
        classe=classe,
        semestre=1,
        code=f"EP6-{uuid.uuid4().hex[:8]}",
        intitule_officiel=f"Module {suffix}",
        intitule_normalise=f"module {suffix}".casefold(),
        volume_minutes=volume,
        statut=Module.Statut.NON_COMMENCE,
    )
    return {
        "filiere": filiere,
        "annee": annee,
        "classe": classe,
        "delegate": delegate,
        "director": director,
        "admin": admin,
        "module": module,
    }


def make_official_occurrence(
    env: dict[str, Any],
    *,
    day: date,
    week_number: int,
    start: time = time(9, 0),
    end: time = time(10, 0),
    end_announced: bool = False,
) -> SeanceVersion:
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    version = prepare_programmation_version(
        actor=env["admin"],
        classe_id=env["classe"].pk,
        annee_academique_id=env["annee"].pk,
        numero_semaine=week_number,
        date_debut=monday,
        date_fin=sunday,
        sessions=[
            {
                "date": day,
                "heure_debut": start,
                "heure_fin": end,
                "module_id": env["module"].pk,
                "enseignant_id": None,
                "intitule_source": "Module EP-6",
                "fin_module_annoncee": end_announced,
            }
        ],
        request_id=REQUEST_ID,
        ip="192.0.2.20",
    )
    official = confirm_programmation_version(
        actor=env["admin"],
        programmation_id=version.programmation_id,
        version_id=version.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.20",
    )
    assert official.statut == ProgrammationVersion.Statut.OFFICIELLE
    return SeanceVersion.unscoped.get(version=official)


def make_current_effective_declaration(
    env: dict[str, Any],
    occurrence: SeanceVersion,
) -> Declaration:
    lot = DeclarationLot.unscoped.create(
        classe=env["classe"],
        date=occurrence.date,
        delegue=env["delegate"],
        methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
        cle_idempotence=uuid.uuid4(),
        contenu_hash="a" * 64,
    )
    return Declaration.unscoped.create(
        seance=occurrence.seance,
        lot=lot,
        statut=Declaration.Statut.EFFECTUE,
        version=1,
        est_courante=True,
        declare_par=env["delegate"],
        signature_payload={"test": True},
        signature_hash="b" * 64,
    )


def reauthenticated_request(actor: Utilisateur) -> tuple[Any, str]:
    request = RequestFactory().post("/api/v1/test/")
    middleware = SessionMiddleware(_empty_response)
    middleware.process_request(request)
    request.session.save()
    request.user = actor
    request.__dict__["request_id"] = REQUEST_ID
    request.META["REMOTE_ADDR"] = "192.0.2.30"
    token = reauthenticate(request, "Correct-Horse-29!")
    assert token is not None
    return request, token


@pytest.mark.django_db
@pytest.mark.integration
def test_fin_normale_is_reauthentifiee_append_only_idempotent_and_audited() -> None:
    env = make_context("normal")
    occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, occurrence)
    request, token = reauthenticated_request(env["delegate"])
    key = uuid.uuid4()

    event = signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        cle_idempotence=key,
        reauth_token=token,
        reauth_request=request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )
    replay = signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        cle_idempotence=key,
        reauth_token=token,
        reauth_request=request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )

    env["module"].refresh_from_db()
    assert event.pk == replay.pk
    assert event.type == FinModule.Type.FIN_NORMALE
    assert len(event.signature_hash) == 64
    assert event.heures_effectuees_min == 60
    assert event.heures_restantes_min == 0
    assert env["module"].statut == Module.Statut.TERMINE
    assert env["module"].date_cloture is not None
    assert AuditLog.objects.filter(
        action="MODULE_FIN_SIGNALEE",
        entity_id=env["module"].pk,
    ).exists()
    recalculer_modules_apres_declaration(
        actor=env["delegate"],
        scope=build_scope(env["delegate"]),
        classe=env["classe"],
        module_ids={env["module"].pk},
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )
    env["module"].refresh_from_db()
    assert env["module"].statut == Module.Statut.TERMINE
    with pytest.raises(ProgressionConflict, match="idempotency key"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            observation="autre contenu",
            cle_idempotence=key,
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip="192.0.2.30",
        )


@pytest.mark.django_db
@pytest.mark.integration
def test_reauth_failure_and_exceptional_finish_require_observation() -> None:
    env = make_context("exceptional", volume=120)
    occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, occurrence)
    request, token = reauthenticated_request(env["delegate"])

    with pytest.raises(ReauthenticationRequired):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            observation="Cours arrêté",
            cle_idempotence=uuid.uuid4(),
            reauth_token="expired-or-invalid",
            reauth_request=request,
            request_id=REQUEST_ID,
            ip="192.0.2.30",
        )
    with pytest.raises(ProgressionValidationError, match="observation"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip="192.0.2.30",
        )

    event = signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        observation="Cours interrompu avant le volume prévu",
        cle_idempotence=uuid.uuid4(),
        reauth_token=token,
        reauth_request=request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )

    assert event.type == FinModule.Type.FIN_ANTICIPEE
    assert event.heures_effectuees_min == 60
    assert event.heures_restantes_min == 60
    recalculer_modules_apres_declaration(
        actor=env["delegate"],
        scope=build_scope(env["delegate"]),
        classe=env["classe"],
        module_ids={env["module"].pk},
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )
    env["module"].refresh_from_db()
    assert env["module"].statut == Module.Statut.CLOTURE_EXCEPTIONNEL


@pytest.mark.django_db
@pytest.mark.integration
def test_signing_effective_declaration_recalculates_module_in_same_operation() -> None:
    env = make_context("declaration-recalc")
    occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    request, token = reauthenticated_request(env["delegate"])

    sign_declaration_lot(
        env["delegate"],
        classe_id=env["classe"].pk,
        date=occurrence.date,
        declarations=[{"seance_id": occurrence.seance_id, "statut": "EFFECTUE"}],
        cle_idempotence=uuid.uuid4(),
        reauth_token=token,
        reauth_request=request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )

    env["module"].refresh_from_db()
    assert env["module"].statut == Module.Statut.VOLUME_ATTEINT
    result = detail_module_progression(env["delegate"], env["module"].pk)
    assert result.progression.effectue_minutes == 60
    recalculer_modules_apres_declaration(
        actor=env["delegate"],
        scope=build_scope(env["delegate"]),
        classe=env["classe"],
        module_ids={env["module"].pk},
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-36")
@pytest.mark.rule("RG-47")
def test_manual_reopening_stays_en_cours_until_a_new_effective_minute() -> None:
    env = make_context("manual-reopen")
    first = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, first)
    delegate_request, delegate_token = reauthenticated_request(env["delegate"])
    close = signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        cle_idempotence=uuid.uuid4(),
        reauth_token=delegate_token,
        reauth_request=delegate_request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )
    director_request, director_token = reauthenticated_request(env["director"])
    reopen_key = uuid.uuid4()
    reopen = rouvrir_module(
        env["director"],
        env["module"].pk,
        justification="Une séance supplémentaire a été ajoutée",
        cle_idempotence=reopen_key,
        reauth_token=director_token,
        reauth_request=director_request,
        request_id=REQUEST_ID,
        ip="192.0.2.31",
    )
    reopen_replay = rouvrir_module(
        env["director"],
        env["module"].pk,
        justification="Une séance supplémentaire a été ajoutée",
        cle_idempotence=reopen_key,
        reauth_token=director_token,
        reauth_request=director_request,
        request_id=REQUEST_ID,
        ip="192.0.2.31",
    )
    env["module"].refresh_from_db()

    assert close.type == FinModule.Type.FIN_NORMALE
    assert reopen.type == FinModule.Type.REOUVERTURE
    assert reopen.pk == reopen_replay.pk
    assert len(reopen.signature_hash) == 64
    with pytest.raises(ProgressionConflict, match="idempotency key"):
        rouvrir_module(
            env["director"],
            env["module"].pk,
            justification="Autre motif",
            cle_idempotence=reopen_key,
            reauth_token=director_token,
            reauth_request=director_request,
            request_id=REQUEST_ID,
            ip="192.0.2.31",
        )
    assert env["module"].statut == Module.Statut.EN_COURS
    assert detail_module_progression(env["delegate"], env["module"].pk).statut == (
        Module.Statut.EN_COURS
    )
    recalculer_modules_apres_declaration(
        actor=env["director"],
        scope=build_scope(env["director"]),
        classe=env["classe"],
        module_ids={env["module"].pk},
        request_id=REQUEST_ID,
        ip="192.0.2.31",
    )
    with pytest.raises(ProgressionConflict, match="new effective minute"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            cle_idempotence=uuid.uuid4(),
            reauth_token=delegate_token,
            reauth_request=delegate_request,
            request_id=REQUEST_ID,
            ip="192.0.2.30",
        )

    second = make_official_occurrence(
        env,
        day=date(2026, 11, 25),
        week_number=13,
        start=time(11, 0),
        end=time(12, 0),
    )
    make_current_effective_declaration(env, second)
    event = signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        cle_idempotence=uuid.uuid4(),
        reauth_token=delegate_token,
        reauth_request=delegate_request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )
    assert event.type == FinModule.Type.FIN_NORMALE
    assert event.heures_effectuees_min == 120


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-47")
def test_new_official_occurrence_auto_reopens_and_end_marker_only_alerts() -> None:
    env = make_context("auto-reopen")
    first = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, first)
    request, token = reauthenticated_request(env["delegate"])
    signaler_fin_module(
        env["delegate"],
        env["module"].pk,
        cle_idempotence=uuid.uuid4(),
        reauth_token=token,
        reauth_request=request,
        request_id=REQUEST_ID,
        ip="192.0.2.30",
    )

    second = make_official_occurrence(
        env,
        day=date(2026, 11, 25),
        week_number=13,
        start=time(11, 0),
        end=time(12, 0),
        end_announced=True,
    )
    env["module"].refresh_from_db()
    auto_event = (
        FinModule.objects.for_scope(build_scope(env["admin"]))
        .filter(
            module=env["module"],
            type=FinModule.Type.REOUVERTURE_AUTO,
        )
        .get()
    )
    end_marker_alert = Alerte.unscoped.filter(
        module=env["module"],
        destinataire=env["delegate"],
        type=Alerte.Type.FIN_MODULE_A_SIGNALER,
    ).first()

    assert auto_event.acteur_type == FinModule.ActorType.SYSTEME
    assert auto_event.acteur_id is None
    assert env["module"].statut == Module.Statut.EN_COURS
    assert detail_module_progression(env["delegate"], env["module"].pk).statut == (
        Module.Statut.EN_COURS
    )
    assert end_marker_alert is not None
    assert second.fin_module_annoncee is True


@pytest.mark.django_db
@pytest.mark.integration
def test_end_marker_alert_does_not_close_an_open_module() -> None:
    env = make_context("end-marker")
    _occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
        end_announced=True,
    )
    env["module"].refresh_from_db()

    alert = Alerte.unscoped.filter(
        module=env["module"],
        destinataire=env["delegate"],
        type=Alerte.Type.FIN_MODULE_A_SIGNALER,
    ).first()

    assert env["module"].statut == Module.Statut.NON_COMMENCE
    assert alert is not None
    assert alert in list(lister_alertes(env["delegate"]))
    read = marquer_alerte_lue(env["delegate"], alert.pk)
    original_read_at = read.lue_le
    replay_read = marquer_alerte_lue(env["delegate"], alert.pk)
    assert original_read_at is not None
    assert replay_read.lue_le == original_read_at


@pytest.mark.django_db
@pytest.mark.integration
def test_module_volume_change_is_blocked_after_declaration_or_fin_event() -> None:
    for suffix, reason in (("q8-declaration", "declaration"), ("q8-event", "event")):
        env = make_context(suffix)
        occurrence = make_official_occurrence(
            env,
            day=date(2026, 11, 17),
            week_number=12,
        )
        if reason == "declaration":
            make_current_effective_declaration(env, occurrence)
        else:
            FinModule.unscoped.create(
                module=env["module"],
                type=FinModule.Type.FIN_NORMALE,
                observation_ou_justification="",
                heures_effectuees_min=60,
                heures_restantes_min=0,
                acteur_type=FinModule.ActorType.USER,
                acteur=env["delegate"],
                signature_hash="c" * 64,
                cle_idempotence=uuid.uuid4(),
            )

        with pytest.raises(ReferentielConflict, match="volume cannot change"):
            update_module(
                actor=env["admin"],
                module_id=env["module"].pk,
                volume_minutes=120,
                request_id=REQUEST_ID,
            )


@pytest.mark.django_db
@pytest.mark.integration
def test_alert_service_validates_payload_key_and_idempotent_content() -> None:
    env = make_context("alert-service-validation")
    args = {
        "destinataire_id": env["delegate"].pk,
        "module_id": env["module"].pk,
        "type_alerte": Alerte.Type.VOLUME_ATTEINT,
    }
    with pytest.raises(AlerteValidationError, match="unsupported fields"):
        creer_alerte(**args, payload={"observation": "motif"}, cle_dedup="bad-payload")
    for payload in ({"heures_effectuees_min": True}, {"heures_restantes_min": -1}):
        with pytest.raises(AlerteValidationError, match="non-negative integer"):
            creer_alerte(**args, payload=payload, cle_dedup=f"bad-counter:{uuid.uuid4()}")
    for key in ("", " " * 4, "x" * 181):
        with pytest.raises(AlerteValidationError, match="cle_dedup"):
            creer_alerte(**args, payload={}, cle_dedup=key)

    original = creer_alerte(
        **args,
        payload={"heures_effectuees_min": 60},
        cle_dedup="same-alert-content",
    )
    with pytest.raises(AlerteValidationError, match="other content"):
        creer_alerte(
            **args,
            payload={"heures_effectuees_min": 75},
            cle_dedup="same-alert-content",
        )
    original.refresh_from_db()
    assert original.payload == {"heures_effectuees_min": 60}
    with pytest.raises(AlerteValidationError, match="other content"):
        creer_alerte(
            **{**args, "type_alerte": Alerte.Type.DEPASSEMENT_VOLUME},
            payload={"heures_effectuees_min": 60},
            cle_dedup="same-alert-content",
        )


@pytest.mark.django_db
@pytest.mark.integration
def test_alert_service_handles_failed_insert_and_inactive_actor() -> None:
    env = make_context("alert-service-inactive")
    with patch("apps.alerts.services.Alerte.unscoped.create", side_effect=IntegrityError):
        with pytest.raises(IntegrityError):
            creer_alerte(
                destinataire_id=env["delegate"].pk,
                module_id=env["module"].pk,
                type_alerte=Alerte.Type.VOLUME_ATTEINT,
                payload={},
                cle_dedup="synthetic-insert-race",
            )
    inactive = make_user("inactive-alert", Utilisateur.Role.DELEGUE)
    inactive.est_actif = False
    inactive.save(update_fields=("est_actif",))
    with pytest.raises(Http404):
        lister_alertes(inactive)
    with pytest.raises(Http404):
        marquer_alerte_lue(inactive, uuid.uuid4())


@pytest.mark.django_db
@pytest.mark.integration
def test_progression_list_recalculates_and_rejects_invalid_scope_or_filters() -> None:
    env = make_context("list-and-scope")
    occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, occurrence)
    visible = lister_modules_progression(env["delegate"])
    assert [row.module.pk for row in visible] == [env["module"].pk]
    assert (
        lister_modules_progression(
            env["delegate"],
            classe_id=env["classe"].pk,
            statut=Module.Statut.VOLUME_ATTEINT,
        )
        == visible
    )
    assert (
        reouvrir_modules_auto(
            scope=build_scope(env["admin"]),
            module_ids=(),
            programmation_version_id=uuid.uuid4(),
            request_id=REQUEST_ID,
            ip=None,
        )
        == ()
    )
    with pytest.raises(ProgressionValidationError, match="statut"):
        lister_modules_progression(env["delegate"], statut="UNKNOWN")
    with pytest.raises(Http404):
        detail_module_progression(env["delegate"], uuid.uuid4())
    no_assignment = make_user("no-progression-scope", Utilisateur.Role.DELEGUE)
    with pytest.raises(PolicyViolation, match="no active assignment"):
        lister_modules_progression(no_assignment)
    inactive = make_user("inactive-progression-scope", Utilisateur.Role.DELEGUE)
    inactive.est_actif = False
    inactive.save(update_fields=("est_actif",))
    with pytest.raises(PolicyViolation, match="role"):
        lister_modules_progression(inactive)


@pytest.mark.django_db
@pytest.mark.integration
def test_sensitive_progression_validates_inputs_and_audit_failure_rolls_back_event() -> None:
    env = make_context("atomic-audit", volume=60)
    occurrence = make_official_occurrence(
        env,
        day=date(2026, 11, 17),
        week_number=12,
    )
    make_current_effective_declaration(env, occurrence)
    request, token = reauthenticated_request(env["delegate"])

    with pytest.raises(ProgressionValidationError, match="request_id"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=" ",
            ip=None,
        )
    with pytest.raises(ProgressionValidationError, match="module_id"):
        signaler_fin_module(
            env["delegate"],
            "not-a-uuid",
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip=None,
        )
    with pytest.raises(ProgressionValidationError, match="module_id"):
        signaler_fin_module(
            env["delegate"],
            None,  # type: ignore[arg-type]
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip=None,
        )
    with pytest.raises(ProgressionValidationError, match="observation must be text"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            observation=True,  # type: ignore[arg-type]
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip=None,
        )
    with pytest.raises(ProgressionValidationError, match="observation exceeds"):
        signaler_fin_module(
            env["delegate"],
            env["module"].pk,
            observation="x" * 1001,
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip=None,
        )
    with pytest.raises(PolicyViolation, match="role"):
        signaler_fin_module(
            env["director"],
            env["module"].pk,
            cle_idempotence=uuid.uuid4(),
            reauth_token=token,
            reauth_request=request,
            request_id=REQUEST_ID,
            ip=None,
        )

    with patch("apps.progression.services.write_audit_entry", side_effect=RuntimeError):
        with pytest.raises(RuntimeError):
            signaler_fin_module(
                env["delegate"],
                env["module"].pk,
                cle_idempotence=uuid.uuid4(),
                reauth_token=token,
                reauth_request=request,
                request_id=REQUEST_ID,
                ip=None,
            )
    env["module"].refresh_from_db()
    assert env["module"].statut == Module.Statut.NON_COMMENCE
    assert not FinModule.unscoped.filter(module=env["module"]).exists()
