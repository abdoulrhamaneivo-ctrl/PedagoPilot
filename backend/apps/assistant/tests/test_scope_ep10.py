from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest

from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import build_scope
from apps.assistant.models import Conversation, MessageIA
from apps.referentiel.models import Classe
from tests.test_suivi_ep5 import make_class, make_user, session_fixture


def _message(conversation: Conversation, *, order: int = 1) -> MessageIA:
    return MessageIA.unscoped.create(
        conversation=conversation,
        ordre=order,
        cle_idempotence=uuid.uuid4(),
        role=MessageIA.Role.USER,
        contenu="Une question privée",
    )


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_conversation_and_messages_are_owner_scoped_and_admin_is_denied() -> None:
    env = session_fixture("assistant-scope-owner")
    owner = env["director"]
    other = env["delegate"]
    classe = env["classe"]
    assert isinstance(owner, Utilisateur)
    assert isinstance(other, Utilisateur)
    assert isinstance(classe, Classe)

    conversation = Conversation.unscoped.create(utilisateur=owner)
    relation = Conversation.classes_scope.through
    relation.objects.create(conversation_id=conversation.pk, classe_id=classe.pk)
    message = _message(conversation)

    owner_scope = build_scope(owner)
    other_scope = build_scope(other)
    assert Conversation.objects.for_scope(owner_scope).filter(pk=conversation.pk).exists()
    assert MessageIA.objects.for_scope(owner_scope).filter(pk=message.pk).exists()
    assert not Conversation.objects.for_scope(other_scope).filter(pk=conversation.pk).exists()
    assert not MessageIA.objects.for_scope(other_scope).filter(pk=message.pk).exists()

    admin = make_user("assistant-scope-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    admin_scope = build_scope(admin)
    assert not Conversation.objects.for_scope(admin_scope).filter(pk=conversation.pk).exists()
    assert not MessageIA.objects.for_scope(admin_scope).filter(pk=message.pk).exists()


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_conversation_with_empty_coverage_is_visible_only_to_owner() -> None:
    env = session_fixture("assistant-scope-empty")
    owner = env["director"]
    other = env["delegate"]
    assert isinstance(owner, Utilisateur)
    assert isinstance(other, Utilisateur)
    conversation = Conversation.unscoped.create(utilisateur=owner)

    assert Conversation.objects.for_scope(build_scope(owner)).filter(pk=conversation.pk).exists()
    other_conversation = Conversation.objects.for_scope(build_scope(other))
    assert not other_conversation.filter(pk=conversation.pk).exists()


@pytest.mark.django_db
@pytest.mark.rule("RG-39")
def test_partial_class_revocation_hides_whole_conversation_and_its_messages() -> None:
    env = session_fixture("assistant-scope-revoked")
    owner = env["director"]
    first_class = env["classe"]
    assert isinstance(owner, Utilisateur)
    assert isinstance(first_class, Classe)
    second_class = make_class("assistant-scope-second")
    second_assignment = Affectation.unscoped.create(
        utilisateur=owner,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=second_class.filiere_id,
        date_debut=date(2000, 1, 1),
    )

    conversation = Conversation.unscoped.create(utilisateur=owner)
    relation = Conversation.classes_scope.through
    relation.objects.bulk_create(
        [
            relation(conversation_id=conversation.pk, classe_id=first_class.pk),
            relation(conversation_id=conversation.pk, classe_id=second_class.pk),
        ]
    )
    message = _message(conversation)
    assert Conversation.objects.for_scope(build_scope(owner)).filter(pk=conversation.pk).exists()

    second_assignment.date_fin = date.today() - timedelta(days=1)
    second_assignment.save(update_fields=("date_fin", "updated_at"))
    current_scope = build_scope(owner)
    assert not Conversation.objects.for_scope(current_scope).filter(pk=conversation.pk).exists()
    assert not MessageIA.objects.for_scope(current_scope).filter(pk=message.pk).exists()
