from __future__ import annotations

import uuid
from datetime import date, time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.assistant.domain import AssistantNotFoundError, AssistantValidationError
from apps.assistant.tools import dispatch_tool, tool_definitions
from apps.progression.domain import ProgressionCalculee
from apps.referentiel.models import Module
from apps.reports.models import Rapport
from tests.test_dashboard_ep7 import _make_context


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_tool_dispatch_hides_classes_outside_actor_scope() -> None:
    actor_context = _make_context("assistant-scope-a")
    foreign_context = _make_context("assistant-scope-b")

    with pytest.raises(AssistantNotFoundError):
        dispatch_tool(
            actor_context.director,
            name="list_modules",
            arguments={"classe_id": str(foreign_context.classe.pk)},
            request_id="assistant-scope-cross-test",
            ip="192.0.2.80",
        )


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_tool_dispatch_keeps_a_conversation_inside_its_selected_class() -> None:
    actor_context = _make_context("assistant-selected-scope-a")
    foreign_context = _make_context("assistant-selected-scope-b")

    with pytest.raises(AssistantNotFoundError):
        dispatch_tool(
            actor_context.director,
            name="list_modules",
            arguments={"classe_id": str(foreign_context.classe.pk)},
            request_id="assistant-selected-scope-test",
            ip=None,
            class_scope={actor_context.classe.pk},
        )


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_overview_accepts_the_exact_class_pinned_to_a_conversation() -> None:
    context = _make_context("assistant-overview-pinned-class")

    result = dispatch_tool(
        context.director,
        name="get_overview",
        arguments={"classe_ids": [str(context.classe.pk)]},
        request_id="assistant-overview-pinned-class-test",
        ip=None,
        class_scope={context.classe.pk},
    )

    assert result.class_ids == frozenset({context.classe.pk})
    assert len(result.data["classes"]) == 1


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_tool_dispatch_denies_admin_and_unsupported_tools() -> None:
    context = _make_context("assistant-admin")

    with pytest.raises(AssistantNotFoundError):
        dispatch_tool(
            context.admin,
            name="list_modules",
            arguments={"classe_id": str(context.classe.pk)},
            request_id="assistant-admin-test",
            ip=None,
        )

    with pytest.raises(AssistantValidationError):
        dispatch_tool(
            context.director,
            name="execute_sql",
            arguments={"query": "select 1"},
            request_id="assistant-sql-test",
            ip=None,
        )

    with pytest.raises(AssistantValidationError):
        dispatch_tool(
            context.director,
            name="list_modules",
            arguments={"classe_id": str(context.classe.pk), "sql": "select 1"},
            request_id="assistant-extra-argument-test",
            ip=None,
        )


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_empty_module_list_keeps_the_class_in_conversation_coverage() -> None:
    context = _make_context("assistant-empty-modules")

    result = dispatch_tool(
        context.delegate,
        name="list_modules",
        arguments={
            "classe_id": str(context.classe.pk),
            "statut": Module.Statut.TERMINE,
        },
        request_id="assistant-empty-modules-test",
        ip=None,
    )

    assert result.data["modules"] == []
    assert result.class_ids == frozenset({context.classe.pk})


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_module_tool_distinguishes_completed_exam_from_module_completion() -> None:
    context = _make_context("assistant-exam-state")
    metrics = ProgressionCalculee(
        volume_minutes=60,
        effectue_minutes=60,
        restant_minutes=0,
        depassement_minutes=0,
        taux_effectue=Decimal("100"),
        statut_calcule=Module.Statut.VOLUME_ATTEINT,
        heures_echues_programmees_minutes=60,
        ecart_effectue_vs_echu_minutes=0,
        capacite_future_minutes=0,
        heures_non_dispensees_minutes_par_statut={},
    )
    row = SimpleNamespace(
        module=context.module,
        progression=metrics,
        statut=Module.Statut.TERMINE,
        dernier_examen_type="COMPOSE",
        dernier_examen_date=date(2026, 12, 10),
    )

    with patch("apps.assistant.tools.lister_modules_progression", return_value=[row]):
        result = dispatch_tool(
            context.director,
            name="list_modules",
            arguments={"classe_id": str(context.classe.pk)},
            request_id="assistant-exam-state-test",
            ip=None,
        )

    module = result.data["modules"][0]
    assert module["statut"] == Module.Statut.TERMINE
    assert module["dernier_examen_type"] == "COMPOSE"
    assert module["dernier_examen_date"] == "2026-12-10"


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_session_tools_require_bounded_dates_and_return_bounded_coverage() -> None:
    context = _make_context("assistant-sessions")

    with pytest.raises(AssistantValidationError):
        dispatch_tool(
            context.director,
            name="list_unreported",
            arguments={"classe_id": str(context.classe.pk)},
            request_id="assistant-unbounded-list-test",
            ip=None,
        )

    result = dispatch_tool(
        context.director,
        name="list_sessions",
        arguments={
            "classe_id": str(context.classe.pk),
            "date": date(2026, 1, 15).isoformat(),
        },
        request_id="assistant-bounded-list-test",
        ip=None,
    )

    assert result.data["seances"] == []
    assert result.data["tronque"] is False
    assert result.class_ids == frozenset({context.classe.pk})


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_session_tool_limits_rows_and_reports_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _make_context("assistant-bounded-rows")
    monkeypatch.setattr("apps.assistant.tools.MAX_ROWS", 2)
    classe = SimpleNamespace(pk=context.classe.pk, nom=context.classe.nom)
    programming = SimpleNamespace(classe_id=context.classe.pk, classe=classe)
    version = SimpleNamespace(programmation=programming)
    sessions = [
        SimpleNamespace(
            seance_id=uuid.uuid4(),
            version=version,
            date=date(2026, 1, day),
            heure_debut=time(8, 0),
            heure_fin=time(9, 0),
            duree_minutes=60,
            statut_declaration_courante="NON_RENSEIGNE",
            module_id=None,
            module=None,
            intitule_source="Titre importé",
            enseignant_id=None,
            enseignant=None,
            enseignant_source="Prof source",
        )
        for day in (1, 2, 3)
    ]

    with patch("apps.assistant.tools.list_sessions", return_value=sessions):
        result = dispatch_tool(
            context.director,
            name="list_sessions",
            arguments={
                "classe_id": str(context.classe.pk),
                "du": "2026-01-01",
                "au": "2026-01-03",
            },
            request_id="assistant-truncated-rows-test",
            ip=None,
        )

    assert len(result.data["seances"]) == 2
    assert result.data["tronque"] is True
    assert result.class_ids == frozenset({context.classe.pk})


def test_tool_definitions_expose_exactly_the_nine_documented_read_tools() -> None:
    definitions = tool_definitions()
    names = {item["function"]["name"] for item in definitions}

    assert names == {
        "get_overview",
        "list_modules",
        "get_module",
        "list_sessions",
        "get_schedule",
        "compare_periods",
        "list_attention_modules",
        "generate_report",
        "list_unreported",
    }
    assert len(definitions) == 9
    assert "execute_sql" not in names
    assert "sign_declaration" not in names
    definitions_by_name = {item["function"]["name"]: item["function"] for item in definitions}
    assert "oneOf" in definitions_by_name["list_sessions"]["parameters"]
    assert "oneOf" in definitions_by_name["list_unreported"]["parameters"]
    assert "oneOf" in definitions_by_name["get_schedule"]["parameters"]


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_generate_report_delegates_to_report_service_with_stable_private_idempotency() -> None:
    context = _make_context("assistant-report")
    report_id = uuid.uuid4()
    fake_report = SimpleNamespace(
        pk=report_id,
        type=Rapport.Type.BILAN_PERIODE,
        format=Rapport.Format.PDF,
        etat=Rapport.Etat.EN_ATTENTE,
        nombre_lignes=8,
    )
    arguments = {
        "type": Rapport.Type.BILAN_PERIODE,
        "format": Rapport.Format.PDF,
        "parametres": {
            "du": "2026-01-01",
            "au": "2026-01-31",
            "classe": str(context.classe.pk),
        },
    }

    with (
        patch("apps.assistant.tools.demander_rapport", return_value=fake_report) as create_report,
        patch(
            "apps.assistant.tools.select_report_covered_class_ids",
            return_value=frozenset({context.classe.pk}),
        ),
    ):
        first = dispatch_tool(
            context.director,
            name="generate_report",
            arguments=arguments,
            request_id="assistant-report-stable-request",
            ip="192.0.2.81",
        )
        first_key = create_report.call_args.kwargs["cle_idempotence"]
        second = dispatch_tool(
            context.director,
            name="generate_report",
            arguments=arguments,
            request_id="assistant-report-stable-request",
            ip="192.0.2.81",
        )
        second_key = create_report.call_args.kwargs["cle_idempotence"]

    assert first_key == second_key
    assert isinstance(first_key, uuid.UUID)
    assert first.class_ids == second.class_ids == frozenset({context.classe.pk})
    assert first.data["rapport_id"] == second.data["rapport_id"] == str(report_id)
    assert first.data["url"] == f"/api/v1/reports/{report_id}/"
    assert create_report.call_args.kwargs["ip"] == "192.0.2.81"
