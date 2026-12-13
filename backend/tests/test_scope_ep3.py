from __future__ import annotations

import uuid
from datetime import date

import pytest

from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import build_scope, system_scope
from apps.imports.models import ImportDocument
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution


def make_user(email: str, role: str, *, active: bool = True) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom="Compte de test",
        role=role,
        est_actif=active,
    )


def make_class(suffix: str) -> Classe:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    year = AnneeAcademique.unscoped.create(
        libelle=f"2026-{uuid.uuid4().hex[:8]}",
        date_debut=date(2026, 9, 1),
        date_fin=date(2027, 8, 31),
    )
    return Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L2,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=year,
    )


def make_import(
    actor: Utilisateur,
    suffix: str,
    *,
    target: Classe | None = None,
    detected: Classe | None = None,
) -> ImportDocument:
    return ImportDocument.unscoped.create(
        importe_par=actor,
        classe_cible=target,
        classe_detectee=detected,
        fichier_chemin=f"imports/{suffix}-{uuid.uuid4().hex}.pdf",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
    )


@pytest.mark.django_db
def test_import_scope_limits_director_and_delegate_to_active_classes() -> None:
    class_a = make_class("scope-a")
    class_b = make_class("scope-b")
    director = make_user("scope-ep3-director@example.test", Utilisateur.Role.DIRECTEUR)
    delegate = make_user("scope-ep3-delegate@example.test", Utilisateur.Role.DELEGUE)
    outsider = make_user("scope-ep3-outsider@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        institution_id=class_a.filiere.institution_id,
        date_debut=date(2000, 1, 1),
    )
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=class_a,
        date_debut=date(2000, 1, 1),
    )
    Affectation.unscoped.create(
        utilisateur=outsider,
        role=Affectation.Role.DELEGUE,
        classe=class_b,
        date_debut=date(2000, 1, 1),
    )

    target_a = make_import(delegate, "target-a", target=class_a)
    detected_a = make_import(delegate, "detected-a", detected=class_a)
    target_b = make_import(delegate, "target-b", target=class_b)
    mixed_scope = make_import(delegate, "mixed", target=class_a, detected=class_b)
    pending = make_import(delegate, "pending")

    director_ids = set(
        ImportDocument.objects.for_scope(build_scope(director)).values_list("pk", flat=True)
    )
    delegate_ids = set(
        ImportDocument.objects.for_scope(build_scope(delegate)).values_list("pk", flat=True)
    )
    outsider_ids = set(
        ImportDocument.objects.for_scope(build_scope(outsider)).values_list("pk", flat=True)
    )

    assert director_ids == {target_a.pk, detected_a.pk}
    assert delegate_ids == {target_a.pk, detected_a.pk, pending.pk}
    assert target_b.pk not in delegate_ids
    assert mixed_scope.pk not in delegate_ids
    assert outsider_ids == {target_b.pk}


@pytest.mark.django_db
def test_import_pending_rows_are_owner_private_and_require_active_domain_scope() -> None:
    class_a = make_class("pending-a")
    director = make_user("scope-ep3-pending-director@example.test", Utilisateur.Role.DIRECTEUR)
    other = make_user("scope-ep3-pending-other@example.test", Utilisateur.Role.DIRECTEUR)
    empty_scope = make_user("scope-ep3-pending-empty@example.test", Utilisateur.Role.DIRECTEUR)
    inactive = make_user(
        "scope-ep3-pending-inactive@example.test",
        Utilisateur.Role.DIRECTEUR,
        active=False,
    )
    for actor in (director, other):
        Affectation.unscoped.create(
            utilisateur=actor,
            role=Affectation.Role.DIRECTEUR,
            classe=class_a,
            date_debut=date(2000, 1, 1),
        )

    owned = make_import(director, "pending-owned")
    class_import = make_import(director, "pending-class", target=class_a)

    visible_ids = set(
        ImportDocument.objects.for_scope(build_scope(director)).values_list("pk", flat=True)
    )
    other_ids = set(
        ImportDocument.objects.for_scope(build_scope(other)).values_list("pk", flat=True)
    )
    no_scope_ids = set(
        ImportDocument.objects.for_scope(build_scope(empty_scope)).values_list("pk", flat=True)
    )
    inactive_ids = set(
        ImportDocument.objects.for_scope(build_scope(inactive)).values_list("pk", flat=True)
    )

    assert visible_ids == {owned.pk, class_import.pk}
    assert other_ids == {class_import.pk}
    assert not no_scope_ids
    assert not inactive_ids


@pytest.mark.django_db
def test_import_scope_denies_admin_but_allows_explicit_internal_worker_scope() -> None:
    class_a = make_class("admin-worker")
    admin = make_user("scope-ep3-admin@example.test", Utilisateur.Role.ADMIN_PLATEFORME)
    owner = make_user("scope-ep3-owner@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=owner,
        role=Affectation.Role.DELEGUE,
        classe=class_a,
        date_debut=date(2000, 1, 1),
    )
    pending = make_import(owner, "admin-worker-pending")
    scoped = make_import(owner, "admin-worker-scoped", target=class_a)

    admin_ids = set(
        ImportDocument.objects.for_scope(build_scope(admin)).values_list("pk", flat=True)
    )
    system_ids = set(
        ImportDocument.objects.for_scope(system_scope()).values_list("pk", flat=True)
    )

    assert not admin_ids
    assert system_ids == {pending.pk, scoped.pk}
