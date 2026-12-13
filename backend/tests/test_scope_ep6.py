from __future__ import annotations

import uuid
from datetime import date

import pytest

from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import Scope, build_scope, system_scope
from apps.alerts.models import Alerte
from apps.progression.models import FinModule
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution, Module


def make_user(email: str, role: str, *, active: bool = True) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom="Compte de test",
        role=role,
        est_actif=active,
    )


def make_class(suffix: str) -> tuple[Institution, Classe]:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    year = AnneeAcademique.unscoped.create(
        libelle=f"2026-{uuid.uuid4().hex[:8]}",
        date_debut=date(2026, 9, 1),
        date_fin=date(2027, 8, 31),
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=year,
    )
    return institution, classe


def make_module(classe: Classe, suffix: str) -> Module:
    return Module.unscoped.create(
        classe=classe,
        semestre=1,
        intitule_officiel=f"Module {suffix}",
        intitule_normalise=f"module {suffix}",
        volume_minutes=120,
    )


def make_fin_event(module: Module, actor: Utilisateur) -> FinModule:
    return FinModule.unscoped.create(
        module=module,
        type=FinModule.Type.FIN_NORMALE,
        heures_effectuees_min=120,
        heures_restantes_min=0,
        acteur_type=FinModule.ActorType.USER,
        acteur=actor,
        signature_hash="a" * 64,
    )


def make_alert(module: Module, recipient: Utilisateur, suffix: str) -> Alerte:
    return Alerte.unscoped.create(
        destinataire=recipient,
        module=module,
        type=Alerte.Type.VOLUME_ATTEINT,
        payload={"heures_effectuees_min": 120},
        cle_dedup=f"{recipient.pk}:{suffix}",
    )


@pytest.mark.django_db
def test_fin_module_scope_follows_module_class_for_director_delegate_and_admin() -> None:
    institution_a, class_a = make_class("scope-a")
    _, class_b = make_class("scope-b")
    module_a = make_module(class_a, "scope-a")
    module_b = make_module(class_b, "scope-b")
    admin = make_user("scope-ep6-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    director = make_user("scope-ep6-director@example.test", Utilisateur.Role.DIRECTEUR)
    delegate = make_user("scope-ep6-delegate@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        institution=institution_a,
        date_debut=date(2000, 1, 1),
    )
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=class_a,
        date_debut=date(2000, 1, 1),
    )
    event_a = make_fin_event(module_a, admin)
    event_b = make_fin_event(module_b, admin)

    director_events = FinModule.objects.for_scope(build_scope(director))
    delegate_events = FinModule.objects.for_scope(build_scope(delegate))
    admin_events = FinModule.objects.for_scope(build_scope(admin))

    assert list(director_events.values_list("pk", flat=True)) == [event_a.pk]
    assert list(delegate_events.values_list("pk", flat=True)) == [event_a.pk]
    assert set(admin_events.values_list("pk", flat=True)) == {event_a.pk, event_b.pk}


@pytest.mark.django_db
def test_alert_scope_is_recipient_only_even_for_unrestricted_admin() -> None:
    _, classe = make_class("alert-recipient")
    module = make_module(classe, "alert-recipient")
    admin = make_user("scope-alert-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    other = make_user("scope-alert-other@example.test", Utilisateur.Role.DELEGUE)
    own_alert = make_alert(module, admin, "own")
    make_alert(module, other, "other")

    visible = Alerte.objects.for_scope(build_scope(admin))

    assert list(visible.values_list("pk", flat=True)) == [own_alert.pk]


@pytest.mark.django_db
def test_alert_scope_requires_an_actor_and_nonempty_access() -> None:
    _, classe = make_class("alert-empty-scope")
    module = make_module(classe, "alert-empty-scope")
    delegate = make_user("scope-alert-delegate@example.test", Utilisateur.Role.DELEGUE)
    make_alert(module, delegate, "delegate")
    inactive = make_user(
        "scope-alert-inactive@example.test",
        Utilisateur.Role.DELEGUE,
        active=False,
    )
    no_class_access = Scope(actor_id=delegate.pk, role=Utilisateur.Role.DELEGUE)

    assert not Alerte.objects.for_scope(build_scope(None)).exists()
    assert not Alerte.objects.for_scope(build_scope(inactive)).exists()
    assert not Alerte.objects.for_scope(system_scope()).exists()
    assert not Alerte.objects.for_scope(no_class_access).exists()
    assert not FinModule.objects.for_scope(no_class_access).exists()
