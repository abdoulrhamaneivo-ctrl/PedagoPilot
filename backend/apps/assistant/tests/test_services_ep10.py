from __future__ import annotations

import json
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from django.db import IntegrityError
from django.http import Http404
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import Affectation, Utilisateur
from apps.assistant.domain import (
    MAX_OUTPUT_CHARS,
    MAX_TOOL_CALLS,
    AssistantConflictError,
    AssistantNotFoundError,
)
from apps.assistant.llm import (
    AssistantLLMResult,
    AssistantProviderError,
    AssistantToolCall,
    ProviderNotConfigured,
)
from apps.assistant.models import Conversation, MessageIA
from apps.assistant.services import (
    _actor_scope,
    _catalog_tool_for_question,
    _find_replay,
    _get_conversation,
    _is_unit_reformulation,
    _persist_final,
    _persist_tool_round,
    _tool_facts,
    _tool_result_payload,
    _transcript,
    creer_conversation,
    lire_conversation,
    traiter_message,
)
from apps.audit.models import AuditLog
from apps.planning.services import confirm_programmation_version, prepare_programmation_version
from apps.referentiel.models import Classe
from tests.test_suivi_ep5 import make_class, make_user, session_fixture


class FakeAssistantClient:
    def __init__(self, *results: AssistantLLMResult) -> None:
        self.results = iter(results)
        self.calls = 0
        self.messages: list[list[dict[str, object]]] = []

    def complete(self, *, messages: Any, tools: Any) -> AssistantLLMResult:
        self.messages.append([dict(message) for message in messages])
        del tools
        self.calls += 1
        return next(self.results)


def _create_conversation(actor: Utilisateur, tag: str) -> Conversation:
    return creer_conversation(
        actor,
        request_id=f"assistant-create-{tag}",
        ip="192.0.2.10",
    )


def test_catalog_questions_route_to_modules_not_the_schedule() -> None:
    classe_id = uuid.uuid4()

    result = _catalog_tool_for_question("quel classe fais le uml", {classe_id})
    assert result is not None
    assert result.nom == "list_modules"
    assert result.arguments == {"classe_id": str(classe_id)}

    assert _catalog_tool_for_question("quels cours pour la semaine prochaine", {classe_id}) is None
    assert (
        _catalog_tool_for_question("quelle classe fait le UML", {classe_id, uuid.uuid4()}) is None
    )


def test_previous_numeric_evidence_is_reused_only_for_unit_reformulation() -> None:
    assert _is_unit_reformulation("en terme d'heure")
    assert _is_unit_reformulation("et en heures ?")
    assert not _is_unit_reformulation("Combien reste-t-il maintenant ?")
    assert not _is_unit_reformulation("et pour la semaine prochaine ?")


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
def test_conversation_tool_result_is_scoped_persisted_and_idempotent() -> None:
    env = session_fixture("assistant-turn")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = _create_conversation(actor, "turn")
    key = uuid.uuid4()
    module_id = uuid.uuid4()
    fake_client = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(AssistantToolCall("get_module", {"module_id": str(module_id)}),),
        ),
        AssistantLLMResult(texte="Il reste 120 minutes.", modele="fake"),
    )
    tool_result = SimpleNamespace(
        data={"module_id": str(module_id), "restant_minutes": 120},
        class_ids=frozenset({classe.pk}),
        numeric_facts=({"value": 120, "unit": "minutes", "source": "get_module"},),
    )

    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch("apps.assistant.services.dispatch_tool", return_value=tool_result) as dispatch,
    ):
        first = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Combien reste-t-il ?",
            cle_idempotence=key,
            request_id="assistant-test-1",
            ip=None,
        )
        replay = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Combien reste-t-il ?",
            cle_idempotence=key,
            request_id="assistant-test-2",
            ip=None,
        )

    assert first.texte == "Il reste 120 minutes."
    assert replay.rejoue is True
    assert replay.texte == first.texte
    assert fake_client.calls == 2
    dispatch.assert_called_once()
    assert MessageIA.unscoped.filter(conversation=conversation).count() == 4
    through = Conversation.classes_scope.through
    saved_class_ids = set(
        through.objects.filter(conversation_id=conversation.pk).values_list("classe_id", flat=True)
    )
    assert saved_class_ids == {classe.pk}


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
def test_single_saved_class_is_sent_as_context_and_its_level_is_not_a_kpi() -> None:
    env = session_fixture("assistant-class-context")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-class-context-create",
        ip=None,
    )
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Je consulte le planning officiel."))

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client):
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Quel est le bilan de la semaine 5 ?",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-class-context-question",
            ip=None,
        )

    assert turn.texte == "Je consulte le planning officiel."
    assert turn.etat == "termine"
    assert fake_client.calls == 1
    system_message = fake_client.messages[0][0]["content"]
    assert str(classe.pk) in str(system_message)
    assert str(classe.annee_academique_id) in str(system_message)
    assert classe.nom in str(system_message)
    assert "ne doit pas être redemandée" in str(system_message)


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
def test_greeting_gets_a_natural_llm_answer_without_numeric_evidence() -> None:
    env = session_fixture("assistant-greeting")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-greeting-create",
        ip=None,
    )
    fake_client = FakeAssistantClient(
        AssistantLLMResult(
            texte=(
                "Salut ! Je peux t'aider de deux façons : consulter les données de ta classe "
                "ou t'expliquer comment utiliser la plateforme."
            )
        )
    )

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client):
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="salut",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-greeting-question",
            ip=None,
        )

    assert turn.texte.startswith("Salut !")
    assert "de deux façons" in turn.texte
    assert turn.etat == "termine"
    assert turn.appels_outils == ()
    assert fake_client.calls == 1
    system_message = str(fake_client.messages[0][0]["content"])
    assert "Réponds normalement aux salutations" in system_message
    assert "N'affirme pas qu'une action a été réalisée" in system_message


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
@pytest.mark.rule("RG-40")
def test_weekly_clarification_after_class_reply_does_not_call_llm() -> None:
    env = session_fixture("assistant-week-clarification")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-week-clarification-create",
        ip=None,
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Quel est le bilan de la semaine ?",
        request_id="assistant-week-clarification-first-question",
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=2,
        role=MessageIA.Role.ASSISTANT,
        contenu="Pouvez-vous préciser la classe ?",
        outils_appeles=[{"assistant_turn": "final", "etat": "termine"}],
        request_id="assistant-week-clarification-first-answer",
    )
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Réponse inutile."))

    turn = traiter_message(
        actor,
        conversation_id=conversation.pk,
        contenu=classe.nom,
        cle_idempotence=uuid.uuid4(),
        request_id="assistant-week-clarification-follow-up",
        ip=None,
        client=fake_client,  # type: ignore[arg-type]
    )

    assert turn.texte == (
        "La classe est déjà sélectionnée. Pour quelle semaine officielle du planning, "
        "ou pour quelles dates exactes de début et de fin, voulez-vous ce bilan ?"
    )
    assert turn.etat == "clarification_requise"
    assert fake_client.calls == 0


@pytest.mark.django_db
def test_new_finished_module_question_does_not_repeat_an_old_week_clarification() -> None:
    env = session_fixture("assistant-week-then-modules")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-week-then-modules-create",
        ip=None,
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Quels sont les cours pour la semaine à venir ?",
        request_id="assistant-week-then-modules-first-question",
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=2,
        role=MessageIA.Role.ASSISTANT,
        contenu=(
            "Pour quel numéro de semaine indiqué sur le planning, ou pour quelles dates exactes "
            "souhaitez-vous ce bilan ?"
        ),
        outils_appeles=[{"assistant_turn": "final", "etat": "clarification_requise"}],
        request_id="assistant-week-then-modules-first-answer",
    )
    fake_client = FakeAssistantClient(
        AssistantLLMResult(texte="Les modules terminés comprennent Droit du numérique.")
    )
    tool_result = SimpleNamespace(
        data={"modules": [{"module": "Droit du numérique", "statut": "TERMINE"}]},
        class_ids=frozenset({classe.pk}),
        numeric_facts=(),
    )

    with patch("apps.assistant.services.dispatch_tool", return_value=tool_result) as dispatch:
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Quel est le module terminé ?",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-week-then-modules-follow-up",
            ip=None,
            client=fake_client,  # type: ignore[arg-type]
        )

    assert "Droit du numérique" in turn.texte
    assert "terminés" in turn.texte
    assert turn.etat == "termine"
    assert fake_client.calls == 1
    dispatch.assert_called_once()


@pytest.mark.django_db
def test_upcoming_week_phrase_uses_next_published_program_then_llm_answers_from_it() -> None:
    env = session_fixture("assistant-upcoming-schedule")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    today = timezone.localdate()
    next_monday = today + timedelta(days=7 - today.weekday())
    draft = prepare_programmation_version(
        actor=actor,
        classe_id=classe.pk,
        annee_academique_id=classe.annee_academique_id,
        numero_semaine=50,
        date_debut=next_monday,
        date_fin=next_monday + timedelta(days=4),
        sessions=[
            {
                "date": next_monday,
                "heure_debut": "08:00",
                "heure_fin": "10:00",
                "module_id": None,
                "intitule_source": "Droit du numérique",
            }
        ],
        request_id="assistant-upcoming-schedule-prepare",
        ip=None,
    )
    official = confirm_programmation_version(
        actor=actor,
        programmation_id=draft.programmation_id,
        version_id=draft.pk,
        request_id="assistant-upcoming-schedule-publish",
        ip=None,
    )
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-upcoming-schedule-create",
        ip=None,
    )
    fake_client = FakeAssistantClient(
        AssistantLLMResult(texte="Semaine 50 : Droit du numérique, lundi de 08:00 à 10:00.")
    )
    tool_result = SimpleNamespace(
        data={
            "semaine": 50,
            "date_debut": next_monday.isoformat(),
            "date_fin": (next_monday + timedelta(days=4)).isoformat(),
            "seances": [
                {
                    "date": next_monday.isoformat(),
                    "heure_debut": "08:00",
                    "heure_fin": "10:00",
                    "module": "Droit du numérique",
                    "enseignant": "M. Sissoko",
                }
            ],
            "tronque": False,
        },
        class_ids=frozenset({classe.pk}),
        numeric_facts=(
            {"value": 50, "unit": "semaine", "source": "get_schedule"},
            {"value": "08:00", "unit": "heure", "source": "get_schedule"},
            {"value": "10:00", "unit": "heure", "source": "get_schedule"},
        ),
    )

    with patch("apps.assistant.services.dispatch_tool", return_value=tool_result) as dispatch:
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Quels cours sont prévus pour la semaine à venir ?",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-upcoming-schedule-question",
            ip=None,
            client=fake_client,  # type: ignore[arg-type]
        )

    assert official.statut == "OFFICIELLE"
    assert "semaine 50" in turn.texte.casefold()
    assert "Droit du numérique" in turn.texte
    assert "08:00 à 10:00" in turn.texte
    assert fake_client.calls == 1
    dispatch.assert_called_once()
    assert dispatch.call_args.kwargs["name"] == "get_schedule"
    assert dispatch.call_args.kwargs["arguments"] == {
        "classe_id": str(classe.pk),
        "date": next_monday.isoformat(),
    }


@pytest.mark.django_db
def test_general_missing_sessions_question_is_not_forced_to_week_clarification() -> None:
    env = session_fixture("assistant-sessions-question")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = creer_conversation(
        actor,
        class_id=classe.pk,
        request_id="assistant-sessions-question-create",
        ip=None,
    )
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Je consulte les séances."))

    turn = traiter_message(
        actor,
        conversation_id=conversation.pk,
        contenu="Quelles séances restent non renseignées ?",
        cle_idempotence=uuid.uuid4(),
        request_id="assistant-sessions-question",
        ip=None,
        client=fake_client,  # type: ignore[arg-type]
    )

    assert turn.texte == "Je consulte les séances."
    assert turn.etat == "termine"
    assert fake_client.calls == 1


@pytest.mark.django_db
@pytest.mark.rule("RG-40")
def test_service_abstains_when_provider_claims_unsupported_number() -> None:
    env = session_fixture("assistant-number")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "number")
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Il reste 99 heures."))

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client):
        result = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Combien reste-t-il ?",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-test-number",
            ip=None,
        )

    assert "99" not in result.texte
    assert result.texte == "Je ne peux pas confirmer ce chiffre à partir des données consultées."


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_conversation_is_owner_private_and_all_prior_classes_must_remain_in_scope() -> None:
    env = session_fixture("assistant-owner-scope")
    actor = env["director"]
    other = env["delegate"]
    first_class = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(other, Utilisateur)
    assert isinstance(first_class, Classe)
    second = make_class("assistant-second-scope")
    assignment = Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=second.filiere_id,
        date_debut=timezone.localdate() - timedelta(days=3650),
    )
    conversation = _create_conversation(actor, "owner-scope")
    through = Conversation.classes_scope.through
    through.objects.bulk_create(
        [
            through(conversation_id=conversation.pk, classe_id=first_class.pk),
            through(conversation_id=conversation.pk, classe_id=second.pk),
        ]
    )

    with pytest.raises(Http404):
        lire_conversation(other, conversation.pk)

    assignment.date_fin = timezone.localdate() - timedelta(days=1)
    assignment.save(update_fields=("date_fin", "updated_at"))
    with pytest.raises(Http404):
        lire_conversation(actor, conversation.pk)


@pytest.mark.django_db
def test_message_idempotency_key_cannot_be_reused_for_different_content() -> None:
    env = session_fixture("assistant-key-conflict")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "key-conflict")
    key = uuid.uuid4()
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Je ne sais pas."))

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client):
        traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Première question",
            cle_idempotence=key,
            request_id="assistant-test-conflict-1",
            ip=None,
        )
        with pytest.raises(AssistantConflictError):
            traiter_message(
                actor,
                conversation_id=conversation.pk,
                contenu="Question différente",
                cle_idempotence=key,
                request_id="assistant-test-conflict-2",
                ip=None,
            )


@pytest.mark.django_db
def test_new_turn_is_rejected_while_previous_user_message_is_unfinished() -> None:
    env = session_fixture("assistant-turn-in-progress")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "turn-in-progress")
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Question en cours",
        cle_idempotence=uuid.uuid4(),
    )
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Ne doit pas être appelé."))

    with pytest.raises(AssistantConflictError):
        traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Question suivante",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-test-overlap",
            ip=None,
            client=fake_client,
        )

    assert fake_client.calls == 0
    assert (
        MessageIA.unscoped.filter(conversation=conversation, role=MessageIA.Role.USER).count() == 1
    )


@pytest.mark.django_db
@pytest.mark.rule("RG-40")
def test_previous_turn_facts_cannot_support_a_new_answer() -> None:
    env = session_fixture("assistant-cross-turn-facts")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = _create_conversation(actor, "cross-turn-facts")
    module_id = uuid.uuid4()
    fake_client = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(AssistantToolCall("get_module", {"module_id": str(module_id)}),),
        ),
        AssistantLLMResult(texte="Il reste 120 minutes."),
        AssistantLLMResult(texte="Il reste 120 minutes."),
        AssistantLLMResult(texte="Il reste 120 minutes."),
    )
    tool_result = SimpleNamespace(
        data={"module_id": str(module_id), "restant_minutes": 120},
        class_ids=frozenset({classe.pk}),
        numeric_facts=({"value": 120, "unit": "minutes", "source": "get_module"},),
    )

    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch("apps.assistant.services.dispatch_tool", return_value=tool_result) as dispatch,
    ):
        first = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Consulte le module.",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-cross-turn-1",
            ip="192.0.2.11",
        )
        second = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Combien reste-t-il maintenant ?",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-cross-turn-2",
            ip="192.0.2.11",
        )

    assert first.texte == "Il reste 120 minutes."
    assert second.texte == "Je ne peux pas confirmer ce chiffre à partir des données consultées."
    assert second.etat == "chiffre_non_etaye"
    dispatch.assert_called_once()


@pytest.mark.django_db
@override_settings(IMPORT_LLM_PROVIDER="disabled")
def test_unavailable_default_provider_fails_before_user_message_persistence() -> None:
    env = session_fixture("assistant-provider-disabled")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "provider-disabled")

    with pytest.raises(ProviderNotConfigured):
        traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Prompt privé à ne pas conserver.",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-provider-disabled",
            ip="192.0.2.12",
        )

    assert not MessageIA.unscoped.filter(conversation=conversation).exists()
    assert not AuditLog.objects.filter(
        entity="assistant_message",
        action="ASSISTANT_USER_MESSAGE_CREATED",
    ).exists()


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_conversation_and_user_message_audit_exclude_prompt_content() -> None:
    env = session_fixture("assistant-audit")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = creer_conversation(
        actor,
        request_id="assistant-audit-create",
        ip="192.0.2.13",
    )
    prompt = "Texte utilisateur privé et unique"
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Je ne sais pas."))

    result = traiter_message(
        actor,
        conversation_id=conversation.pk,
        contenu=prompt,
        cle_idempotence=uuid.uuid4(),
        request_id="assistant-audit-message",
        ip="192.0.2.14",
        client=fake_client,
    )
    user_message = MessageIA.unscoped.get(conversation=conversation, role=MessageIA.Role.USER)
    conversation_audit = AuditLog.objects.get(
        action="ASSISTANT_CONVERSATION_CREATED",
        entity_id=conversation.pk,
    )
    message_audit = AuditLog.objects.get(
        action="ASSISTANT_USER_MESSAGE_CREATED",
        entity_id=user_message.pk,
    )

    assert result.texte == "Je ne sais pas."
    assert conversation_audit.actor_id == actor.pk
    assert conversation_audit.request_id == "assistant-audit-create"
    assert conversation_audit.ip == "192.0.2.13"
    assert conversation_audit.after == {"canal": Conversation.Canal.WEB}
    assert message_audit.actor_id == actor.pk
    assert message_audit.request_id == "assistant-audit-message"
    assert message_audit.ip == "192.0.2.14"
    assert message_audit.after == {
        "conversation_id": str(conversation.pk),
        "role": MessageIA.Role.USER,
    }
    assert prompt not in json.dumps(message_audit.after, ensure_ascii=False)
    response_audit = AuditLog.objects.get(
        action="ASSISTANT_RESPONSE_CREATED",
        entity_id=conversation.pk,
    )
    assert response_audit.request_id == "assistant-audit-message"
    assert response_audit.ip == "192.0.2.14"
    assert response_audit.after == {"etat": "termine"}
    assert prompt not in json.dumps(response_audit.after, ensure_ascii=False)


@pytest.mark.parametrize(
    "value",
    [
        SimpleNamespace(data=None, class_ids=frozenset(), numeric_facts=()),
        SimpleNamespace(data={}, class_ids="not-a-set", numeric_facts=()),
        SimpleNamespace(data={}, class_ids={"not-a-uuid"}, numeric_facts=()),
        SimpleNamespace(data={}, class_ids=set(), numeric_facts="not-a-list"),
        SimpleNamespace(data={}, class_ids=set(), numeric_facts=(42,)),
    ],
)
def test_tool_result_payload_rejects_malformed_provider_values(value: object) -> None:
    with pytest.raises(AssistantProviderError):
        _tool_result_payload(value)


@pytest.mark.django_db
def test_transcript_and_numeric_facts_ignore_malformed_tool_rows() -> None:
    env = session_fixture("assistant-transcript-coverage")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "transcript-coverage")
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Question",
        cle_idempotence=uuid.uuid4(),
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=2,
        role=MessageIA.Role.ASSISTANT,
        contenu="",
        outils_appeles=[{"nom": "get_overview"}],
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=3,
        role=MessageIA.Role.TOOL,
        outil="get_overview",
        contenu=json.dumps({"resultat": {}, "faits_numeriques": [{"value": 5}]}),
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=4,
        role=MessageIA.Role.TOOL,
        outil="get_module",
        contenu="not-json",
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=5,
        role=MessageIA.Role.TOOL,
        outil="get_schedule",
        contenu="[]",
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=6,
        role=MessageIA.Role.TOOL,
        outil="list_sessions",
        contenu=json.dumps({"faits_numeriques": {"value": 10}}),
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=7,
        role=MessageIA.Role.ASSISTANT,
        contenu="Réponse intermédiaire",
        outils_appeles=[],
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=8,
        role=MessageIA.Role.ASSISTANT,
        contenu="Réponse",
        outils_appeles=[{"assistant_turn": "final", "etat": "termine"}],
    )

    rows = _transcript(conversation.pk)
    facts = _tool_facts(conversation.pk, after_order=1)
    assert rows[0] == {"role": "user", "content": "Question"}
    assert json.loads(rows[1]["content"]) == {"appels_outils": [{"nom": "get_overview"}]}
    assert rows[-1] == {"role": "assistant", "content": "Réponse"}
    assert facts == [{"value": 5}]
    assert _tool_facts(conversation.pk, after_order=3) == []


@pytest.mark.django_db
def test_scope_rejects_admin_and_actor_without_active_assignments() -> None:
    admin = make_user("assistant-service-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    unassigned = make_user("assistant-service-unassigned@example.test", Utilisateur.Role.DIRECTEUR)
    with pytest.raises(Http404):
        _actor_scope(admin)
    with pytest.raises(Http404):
        _actor_scope(unassigned)


@pytest.mark.django_db
def test_replay_is_bounded_before_next_turn_and_incomplete_turn_conflicts() -> None:
    env = session_fixture("assistant-replay-bounds")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "replay-bounds")
    first_key, second_key = uuid.uuid4(), uuid.uuid4()
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Première question",
        cle_idempotence=first_key,
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=2,
        role=MessageIA.Role.ASSISTANT,
        contenu="Première réponse",
        outils_appeles=[{"assistant_turn": "final", "etat": "termine"}],
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=3,
        role=MessageIA.Role.USER,
        contenu="Deuxième question",
        cle_idempotence=second_key,
    )
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=4,
        role=MessageIA.Role.ASSISTANT,
        contenu="Deuxième réponse",
        outils_appeles=[{"assistant_turn": "final", "etat": "termine"}],
    )

    replay = _find_replay(actor, conversation.pk, "Première question", first_key)
    assert replay is not None
    assert replay.message.contenu == "Première réponse"
    assert replay.rejoue is True

    incomplete = _create_conversation(actor, "replay-incomplete")
    incomplete_key = uuid.uuid4()
    MessageIA.unscoped.create(
        conversation=incomplete,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Encore en cours",
        cle_idempotence=incomplete_key,
    )
    with pytest.raises(AssistantConflictError):
        _find_replay(actor, incomplete.pk, "Encore en cours", incomplete_key)
    with pytest.raises(AssistantConflictError):
        _find_replay(actor, conversation.pk, "Question différente", first_key)

    malformed_final = _create_conversation(actor, "replay-malformed-final")
    malformed_key = uuid.uuid4()
    MessageIA.unscoped.create(
        conversation=malformed_final,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Question",
        cle_idempotence=malformed_key,
    )
    MessageIA.unscoped.create(
        conversation=malformed_final,
        ordre=2,
        role=MessageIA.Role.ASSISTANT,
        contenu="Réponse",
        outils_appeles=["malformed", {"assistant_turn": "final"}],
    )
    malformed_replay = _find_replay(actor, malformed_final.pk, "Question", malformed_key)
    assert malformed_replay is not None
    assert malformed_replay.etat == "termine"


@pytest.mark.django_db
def test_archived_conversations_remain_readable_and_transcript_reads_ordered() -> None:
    env = session_fixture("assistant-history-coverage")
    actor = env["director"]
    other = env["delegate"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(other, Utilisateur)
    conversation = _create_conversation(actor, "history-coverage")
    MessageIA.unscoped.create(
        conversation=conversation,
        ordre=1,
        role=MessageIA.Role.USER,
        contenu="Historique",
        cle_idempotence=uuid.uuid4(),
    )
    history = lire_conversation(actor, conversation.pk)
    assert [message.ordre for message in history.messages] == [1]

    with pytest.raises(Http404):
        _get_conversation(other, conversation.pk)
    with pytest.raises(Http404):
        _get_conversation(actor, uuid.uuid4())

    Conversation.unscoped.filter(pk=conversation.pk).update(expire_le=timezone.now())
    assert _get_conversation(actor, conversation.pk)[0].pk == conversation.pk
    assert [message.ordre for message in lire_conversation(actor, conversation.pk).messages] == [1]


@pytest.mark.django_db
def test_final_output_is_bounded_to_the_contract_limit() -> None:
    env = session_fixture("assistant-final-bound")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "final-bound")
    final = _persist_final(
        actor,
        conversation.pk,
        texte="x" * (MAX_OUTPUT_CHARS + 10),
        user_request_id="assistant-final-bound",
        ip="192.0.2.20",
        tokens_in=None,
        tokens_out=None,
        modele=None,
        status_code="termine",
    )
    assert len(final.contenu) == MAX_OUTPUT_CHARS
    assert final.contenu.endswith("…")


@pytest.mark.django_db
def test_tool_round_rolls_back_oversized_result_and_keeps_scope_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = session_fixture("assistant-tool-round-bound")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = _create_conversation(actor, "tool-round-bound")
    monkeypatch.setattr("apps.assistant.services.MAX_TOOL_RESULT_CHARS", 1)

    with pytest.raises(AssistantProviderError):
        _persist_tool_round(
            actor,
            conversation.pk,
            assistant_calls=[{"nom": "get_overview"}],
            results=[("get_overview", {"long": "result"}, {classe.pk}, [])],
            request_id="assistant-tool-round-bound",
            ip="192.0.2.21",
        )
    assert MessageIA.unscoped.filter(conversation=conversation).count() == 0
    assert not AuditLog.objects.filter(action="ASSISTANT_TOOL_CALLED").exists()


@pytest.mark.django_db
def test_tool_round_rejects_a_class_outside_current_actor_scope() -> None:
    env = session_fixture("assistant-tool-round-scope")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "tool-round-scope")
    foreign_class = make_class("assistant-tool-round-foreign")

    with pytest.raises(Http404):
        _persist_tool_round(
            actor,
            conversation.pk,
            assistant_calls=[{"nom": "get_overview"}],
            results=[("get_overview", {"classes": []}, {foreign_class.pk}, [])],
            request_id="assistant-tool-round-scope",
            ip=None,
        )
    assert MessageIA.unscoped.filter(conversation=conversation).count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("result", "expected_state"),
    [
        (object(), "erreur_fournisseur"),
        (
            AssistantLLMResult(
                texte="",
                appels_outils=tuple(
                    AssistantToolCall("get_overview", {"classe_ids": []})
                    for _ in range(MAX_TOOL_CALLS + 1)
                ),
            ),
            "limite_outils",
        ),
        (AssistantLLMResult(texte="", appels_outils=("not-a-tool-call",)), "erreur_fournisseur"),
    ],
)
def test_invalid_provider_results_fail_closed_without_leaking_errors(
    result: object,
    expected_state: str,
) -> None:
    env = session_fixture("assistant-invalid-provider")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, f"invalid-provider-{uuid.uuid4()}")
    fake_client = FakeAssistantClient()
    fake_client.results = iter([result])  # type: ignore[arg-type]

    with patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client):
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Question de sécurité",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-invalid-provider",
            ip=None,
        )

    assert turn.etat == expected_state
    if expected_state == "erreur_fournisseur":
        assert turn.texte == "Je ne peux pas répondre de manière fiable pour le moment."
    else:
        assert "outils autorisés" in turn.texte


@pytest.mark.django_db
def test_scope_denial_becomes_a_generic_refusal() -> None:
    env = session_fixture("assistant-refusal")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "refusal")
    fake_client = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(AssistantToolCall("list_modules", {"classe_id": str(uuid.uuid4())}),),
        )
    )

    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch(
            "apps.assistant.services.dispatch_tool",
            side_effect=AssistantNotFoundError("private detail must not leak"),
        ),
    ):
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Consulte une classe",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-refusal",
            ip=None,
        )

    assert turn.texte == "Je ne peux pas consulter cet élément dans votre périmètre."
    assert turn.etat == "refuse"


@pytest.mark.django_db
def test_tool_calls_are_audited_without_prompt_or_result_content() -> None:
    env = session_fixture("assistant-tool-audit")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = _create_conversation(actor, "tool-audit")
    fake_client = FakeAssistantClient(
        AssistantLLMResult(
            texte="",
            appels_outils=(AssistantToolCall("list_modules", {"classe_id": str(classe.pk)}),),
        ),
        AssistantLLMResult(texte="Consultation terminée."),
    )
    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch(
            "apps.assistant.services.dispatch_tool",
            return_value=SimpleNamespace(
                data={"modules": [{"intitule": "private result"}]},
                class_ids=frozenset({classe.pk}),
                numeric_facts=(),
            ),
        ),
    ):
        traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Question privée pour audit",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-tool-audit",
            ip="192.0.2.22",
        )

    tool_audit = AuditLog.objects.get(
        action="ASSISTANT_TOOL_CALLED",
        entity_id=conversation.pk,
    )
    assert tool_audit.actor_id == actor.pk
    assert tool_audit.request_id == "assistant-tool-audit"
    assert tool_audit.ip == "192.0.2.22"
    assert tool_audit.after == {"outil": "list_modules"}
    assert "Question privée" not in json.dumps(tool_audit.after)
    assert "private result" not in json.dumps(tool_audit.after)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider_text", "expected_text"),
    [
        ("", "Je n'ai pas assez d'information pour répondre."),
        ("x" * (MAX_OUTPUT_CHARS + 10), "x" * MAX_OUTPUT_CHARS),
    ],
)
def test_provider_empty_and_long_answers_are_normalized(
    provider_text: str,
    expected_text: str,
) -> None:
    env = session_fixture(f"assistant-answer-normalization-{uuid.uuid4()}")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "answer-normalization")
    fake_client = FakeAssistantClient(AssistantLLMResult(texte=provider_text))
    turn = traiter_message(
        actor,
        conversation_id=conversation.pk,
        contenu="Donne un résumé.",
        cle_idempotence=uuid.uuid4(),
        request_id="assistant-answer-normalization",
        ip=None,
        client=fake_client,
    )
    assert turn.texte == expected_text


@pytest.mark.django_db
def test_tool_call_limit_returns_a_bounded_limit_state() -> None:
    env = session_fixture("assistant-tool-call-limit")
    actor = env["director"]
    classe = env["classe"]
    assert isinstance(actor, Utilisateur)
    assert isinstance(classe, Classe)
    conversation = _create_conversation(actor, "tool-call-limit")
    four_calls = AssistantLLMResult(
        texte="",
        appels_outils=tuple(
            AssistantToolCall("list_modules", {"classe_id": str(classe.pk)})
            for _ in range(MAX_TOOL_CALLS)
        ),
    )
    extra_call = AssistantLLMResult(
        texte="",
        appels_outils=(AssistantToolCall("list_modules", {"classe_id": str(classe.pk)}),),
    )
    fake_client = FakeAssistantClient(four_calls, extra_call)
    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch(
            "apps.assistant.services.dispatch_tool",
            return_value=SimpleNamespace(data={"modules": []}, class_ids=frozenset({classe.pk})),
        ),
    ):
        turn = traiter_message(
            actor,
            conversation_id=conversation.pk,
            contenu="Liste les modules.",
            cle_idempotence=uuid.uuid4(),
            request_id="assistant-tool-call-limit",
            ip=None,
        )
    assert turn.etat == "limite_outils"
    assert "outils autorisés" in turn.texte


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("exception", "expected_state"),
    [
        (ProviderNotConfigured("disabled"), "fournisseur_indisponible"),
        (RuntimeError("private exception"), "erreur_fournisseur"),
    ],
)
def test_provider_runtime_errors_are_sanitized_after_message_audit(
    exception: Exception,
    expected_state: str,
) -> None:
    env = session_fixture(f"assistant-provider-runtime-{uuid.uuid4()}")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "provider-runtime")

    class RaisingAssistantClient:
        def complete(self, *, messages: Any, tools: Any) -> AssistantLLMResult:
            del messages, tools
            raise exception

    turn = traiter_message(
        actor,
        conversation_id=conversation.pk,
        contenu="Texte utilisateur confidentiel",
        cle_idempotence=uuid.uuid4(),
        request_id="assistant-provider-runtime",
        ip=None,
        client=RaisingAssistantClient(),  # type: ignore[arg-type]
    )
    assert turn.etat == expected_state
    assert "private exception" not in turn.texte


@pytest.mark.django_db
def test_idempotency_integrity_race_returns_conflict_without_database_details() -> None:
    env = session_fixture("assistant-integrity-race")
    actor = env["director"]
    assert isinstance(actor, Utilisateur)
    conversation = _create_conversation(actor, "integrity-race")
    fake_client = FakeAssistantClient(AssistantLLMResult(texte="Never reached."))

    with (
        patch("apps.assistant.services.get_assistant_llm_client", return_value=fake_client),
        patch("apps.assistant.services.MessageIA.unscoped.create", side_effect=IntegrityError),
    ):
        with pytest.raises(AssistantConflictError):
            traiter_message(
                actor,
                conversation_id=conversation.pk,
                contenu="Question idempotente",
                cle_idempotence=uuid.uuid4(),
                request_id="assistant-integrity-race",
                ip=None,
            )

    assert fake_client.calls == 0
