from __future__ import annotations

import uuid
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.views import APIView

from apps.accounts.api.permissions import HasScopePermission
from apps.accounts.api.throttling import LoginRateThrottle
from apps.accounts.domain.errors import (
    AccountConflict,
    AlreadyInactive,
    AssignmentConflict,
    EntityNotFound,
    PolicyViolation,
)
from apps.accounts.domain.policies import (
    require_platform_administrator,
    validate_account_role,
    validate_assignment,
    validate_assignment_end,
)
from apps.accounts.middleware import SessionActivityMiddleware
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.accounts.selectors import (
    lock_active_assignments_for_class,
    select_active_assignments_for_actor,
)
from apps.accounts.services.assignments import create_assignment, end_assignment
from apps.accounts.services.authentication import (
    AuthenticationServiceUnavailable,
    _login_digest,
    _record_login_failure,
    authenticate_credentials,
    reauthenticate,
    verify_reauth_token,
)
from apps.accounts.services.users import create_user, deactivate_user
from apps.audit.models import AuditLog
from apps.common.managers import ScopedManagerError
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution
from apps.referentiel.selectors import get_class, select_classes


def make_user(
    email: str,
    role: str = Utilisateur.Role.ADMIN_PLATEFORME,
    password: str = "Correct-Horse-29!",
) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password=password,
        nom="Compte de test",
        role=role,
    )


def make_referential(suffix: str) -> tuple[Institution, Filiere, AnneeAcademique, Classe]:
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
    return institution, filiere, year, classe


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-03")
@pytest.mark.rule("RG-04")
@pytest.mark.django_db
def test_scoped_managers_reject_unscoped_reads_and_apply_scope() -> None:
    inst_a, _, _, class_a = make_referential("a")
    _, _, _, class_b = make_referential("b")

    with pytest.raises(ScopedManagerError):
        list(Classe.objects.all())
    with pytest.raises(ScopedManagerError):
        Classe.objects.filter(pk=class_a.pk)
    with pytest.raises(ScopedManagerError):
        Classe.objects.get(pk=class_a.pk)
    with pytest.raises(ScopedManagerError):
        Classe.objects.raw("SELECT * FROM classe")

    scope = Scope(
        actor_id=uuid.uuid4(),
        role=Utilisateur.Role.DIRECTEUR,
        institution_ids=frozenset({inst_a.pk}),
    )
    visible = select_classes(scope)
    assert list(visible.values_list("pk", flat=True)) == [class_a.pk]
    assert visible.get(pk=class_a.pk).filiere.institution.pk == inst_a.pk
    with pytest.raises(Http404):
        get_class(scope, class_b.pk)
    scoped_request = Request(APIRequestFactory().get("/scoped-resource/"))
    scoped_request.__dict__["scope"] = scope
    with pytest.raises(NotFound):
        HasScopePermission().has_object_permission(scoped_request, APIView(), class_b)
    with pytest.raises(NotFound):
        HasScopePermission().has_object_permission(
            Request(APIRequestFactory().get("/unscoped-resource/")),
            APIView(),
            class_a,
        )
    empty_request = Request(APIRequestFactory().get("/empty-scope-resource/"))
    empty_request.__dict__["scope"] = Scope(actor_id=uuid.uuid4(), role=Utilisateur.Role.DIRECTEUR)
    with pytest.raises(NotFound):
        HasScopePermission().has_object_permission(empty_request, APIView(), class_a)


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
def test_scoped_manager_requires_a_scope_and_empty_scope_denies_all() -> None:
    make_referential("empty")
    with pytest.raises(ScopedManagerError):
        Institution.objects.for_scope(None)  # type: ignore[arg-type]
    empty_scope = Scope(actor_id=uuid.uuid4(), role=Utilisateur.Role.DIRECTEUR)
    assert not Institution.objects.for_scope(empty_scope).exists()


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
def test_postgres_constraints_reject_invalid_and_duplicate_active_delegate() -> None:
    institution, _, _, classe = make_referential("constraints")
    user = make_user("delegate-constraints@example.test", Utilisateur.Role.DELEGUE)

    with pytest.raises(IntegrityError), transaction.atomic():
        Affectation(
            utilisateur=user,
            role=Affectation.Role.DELEGUE,
            date_debut=date.today(),
        ).save(force_insert=True)

    first = Affectation.unscoped.create(
        utilisateur=user,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date.today(),
    )
    second_user = make_user("delegate-two@example.test", Utilisateur.Role.DELEGUE)
    with pytest.raises(IntegrityError), transaction.atomic():
        Affectation(
            utilisateur=second_user,
            role=Affectation.Role.DELEGUE,
            classe=classe,
            date_debut=date.today(),
        ).save(force_insert=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        Affectation(
            utilisateur=second_user,
            role=Affectation.Role.DELEGUE,
            classe=classe,
            filiere=classe.filiere,
            date_debut=date.today(),
        ).save(force_insert=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        Affectation(
            utilisateur=make_user("platform-assignment@example.test"),
            role=Affectation.Role.ADMIN_PLATEFORME,
            classe=classe,
            date_debut=date.today(),
        ).save(force_insert=True)
    first.date_fin = date.today()
    first.save(update_fields=("date_fin", "updated_at"))
    Affectation.unscoped.create(
        utilisateur=second_user,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date.today(),
    )
    director = make_user("director-constraints@example.test", Utilisateur.Role.DIRECTEUR)
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        institution=institution,
        date_debut=date.today(),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Affectation(
            utilisateur=director,
            role=Affectation.Role.DIRECTEUR,
            institution=institution,
            date_debut=date.today(),
        ).save(force_insert=True)


@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-03")
@pytest.mark.rule("RG-43")
@pytest.mark.django_db
def test_scope_bootstrap_reads_only_current_own_assignments() -> None:
    _, _, _, class_a = make_referential("scope-current")
    _, _, _, class_b = make_referential("scope-ended")
    actor = make_user("scope-delegate@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=class_a,
        date_debut=date.today(),
    )
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=class_b,
        date_debut=date.today() - timedelta(days=3),
        date_fin=date.today() - timedelta(days=1),
    )
    assert [item.classe_id for item in select_active_assignments_for_actor(actor.pk)] == [
        class_a.pk
    ]
    assert build_scope(actor).classe_ids == frozenset({class_a.pk})


@pytest.mark.rule("RG-02")
@pytest.mark.django_db
def test_lock_active_assignments_for_class_returns_only_effective_delegate_rows() -> None:
    _, _, _, active_class = make_referential("assignment-lock-active")
    _, _, _, ended_class = make_referential("assignment-lock-ended")
    _, _, _, future_class = make_referential("assignment-lock-future")
    actor = make_user("assignment-lock-delegate@example.test", Utilisateur.Role.DELEGUE)
    today = date(2026, 11, 25)
    active = Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=active_class,
        date_debut=today - timedelta(days=2),
    )
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=ended_class,
        date_debut=today - timedelta(days=4),
        date_fin=today - timedelta(days=1),
    )
    Affectation.unscoped.create(
        utilisateur=actor,
        role=Affectation.Role.DELEGUE,
        classe=future_class,
        date_debut=today + timedelta(days=1),
    )

    with transaction.atomic():
        locked = lock_active_assignments_for_class(
            actor_id=actor.pk,
            role=Affectation.Role.DELEGUE,
            classe_id=active_class.pk,
            filiere_id=active_class.filiere_id,
            institution_id=active_class.filiere.institution_id,
            on_date=today,
        )
    assert [row.pk for row in locked] == [active.pk]

    for target_class in (ended_class, future_class):
        with transaction.atomic():
            assert not lock_active_assignments_for_class(
                actor_id=actor.pk,
                role=Affectation.Role.DELEGUE,
                classe_id=target_class.pk,
                filiere_id=target_class.filiere_id,
                institution_id=target_class.filiere.institution_id,
                on_date=today,
            )


@pytest.mark.rule("RG-02")
@pytest.mark.django_db
def test_lock_active_assignments_for_class_honors_director_assignment_levels() -> None:
    institution, filiere, _, classe = make_referential("director-assignment-lock")
    class_director = make_user("class-director-lock@example.test", Utilisateur.Role.DIRECTEUR)
    filiere_director = make_user("filiere-director-lock@example.test", Utilisateur.Role.DIRECTEUR)
    institution_director = make_user(
        "institution-director-lock@example.test",
        Utilisateur.Role.DIRECTEUR,
    )
    today = date(2026, 11, 25)
    expected = (
        Affectation.unscoped.create(
            utilisateur=class_director,
            role=Affectation.Role.DIRECTEUR,
            classe=classe,
            date_debut=today,
        ),
        Affectation.unscoped.create(
            utilisateur=filiere_director,
            role=Affectation.Role.DIRECTEUR,
            filiere=filiere,
            date_debut=today,
        ),
        Affectation.unscoped.create(
            utilisateur=institution_director,
            role=Affectation.Role.DIRECTEUR,
            institution=institution,
            date_debut=today,
        ),
    )

    for actor, assignment in zip(
        (class_director, filiere_director, institution_director),
        expected,
        strict=True,
    ):
        with transaction.atomic():
            locked = lock_active_assignments_for_class(
                actor_id=actor.pk,
                role=Affectation.Role.DIRECTEUR,
                classe_id=classe.pk,
                filiere_id=filiere.pk,
                institution_id=institution.pk,
                on_date=today,
            )
        assert [row.pk for row in locked] == [assignment.pk]


@pytest.mark.rule("RG-02")
@pytest.mark.django_db
def test_lock_active_assignments_for_platform_admin_is_an_assignment_free_bypass() -> None:
    admin = make_user("admin-assignment-lock@example.test")
    with transaction.atomic():
        assert not lock_active_assignments_for_class(
            actor_id=admin.pk,
            role=Affectation.Role.ADMIN_PLATEFORME,
            classe_id=uuid.uuid4(),
            filiere_id=uuid.uuid4(),
            institution_id=uuid.uuid4(),
            on_date=date(2026, 11, 25),
        )


@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_account_services_audit_atomically_without_pii() -> None:
    admin = make_user("root-admin@example.test")
    created = create_user(
        actor=admin,
        email="new-person@example.test",
        nom="Personne Nouvelle",
        telephone="+22501020304",
        role=Utilisateur.Role.DELEGUE,
        password="Not-A-Common-Password-92!",
        request_id=str(uuid.uuid4()),
    )
    entry = AuditLog.objects.get(entity="utilisateur", entity_id=created.pk)
    serialized = str(entry.after)
    assert "new-person@example.test" not in serialized
    assert "Personne Nouvelle" not in serialized
    assert "+22501020304" not in serialized

    with pytest.raises(AccountConflict):
        create_user(
            actor=admin,
            email="NEW-PERSON@example.test",
            nom="Duplicate",
            role=Utilisateur.Role.DELEGUE,
            password="Not-A-Common-Password-92!",
            request_id=str(uuid.uuid4()),
        )

    deactivate_user(actor=admin, user_id=created.pk, request_id=str(uuid.uuid4()))
    created.refresh_from_db()
    assert not created.est_actif
    assert AuditLog.objects.filter(entity="utilisateur", entity_id=created.pk).count() == 2


@pytest.mark.rule("RG-38")
@pytest.mark.rule("RG-43")
@pytest.mark.django_db
def test_assignment_service_enforces_scope_dates_and_audit() -> None:
    admin = make_user("assign-admin@example.test")
    _, _, _, classe = make_referential("assignment")
    delegate = make_user("assign-delegate@example.test", Utilisateur.Role.DELEGUE)
    today = timezone.localdate()

    with pytest.raises(PolicyViolation):
        create_assignment(
            actor=admin,
            user_id=delegate.pk,
            role=Affectation.Role.DELEGUE,
            classe_id=classe.pk,
            date_debut=today + timedelta(days=1),
            request_id=str(uuid.uuid4()),
        )

    assignment = create_assignment(
        actor=admin,
        user_id=delegate.pk,
        role=Affectation.Role.DELEGUE,
        classe_id=classe.pk,
        date_debut=today,
        request_id=str(uuid.uuid4()),
    )
    retried_assignment = create_assignment(
        actor=admin,
        user_id=delegate.pk,
        role=Affectation.Role.DELEGUE,
        classe_id=classe.pk,
        date_debut=today,
        request_id=str(uuid.uuid4()),
    )
    assert retried_assignment.pk == assignment.pk
    assert (
        AuditLog.objects.filter(action="ASSIGNMENT_CREATED", entity_id=assignment.pk).count() == 1
    )
    with pytest.raises(AssignmentConflict):
        create_assignment(
            actor=admin,
            user_id=make_user("assign-delegate-2@example.test", Utilisateur.Role.DELEGUE).pk,
            role=Affectation.Role.DELEGUE,
            classe_id=classe.pk,
            date_debut=today,
            request_id=str(uuid.uuid4()),
        )

    ended = end_assignment(
        actor=admin,
        assignment_id=assignment.pk,
        date_fin=today,
        request_id=str(uuid.uuid4()),
    )
    assert ended.date_fin == today
    logs = AuditLog.objects.filter(entity="affectation", entity_id=assignment.pk)
    assert set(logs.values_list("action", flat=True)) == {
        "ASSIGNMENT_CREATED",
        "ASSIGNMENT_ENDED",
    }
    assert delegate.email not in str(list(logs.values_list("before", "after")))


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-43")
@pytest.mark.django_db
def test_domain_policies_reject_invalid_roles_scopes_and_dates() -> None:
    admin = make_user("policy-admin@example.test")
    director = make_user("policy-director@example.test", Utilisateur.Role.DIRECTEUR)
    today = timezone.localdate()
    some_class = uuid.uuid4()
    some_program = uuid.uuid4()
    some_institution = uuid.uuid4()

    with pytest.raises(PolicyViolation):
        require_platform_administrator(director)
    with pytest.raises(PolicyViolation):
        validate_account_role("UNKNOWN")
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role="UNKNOWN",
            user_role=Utilisateur.Role.DIRECTEUR,
            user_active=True,
            class_id=None,
            filiere_id=None,
            institution_id=None,
            start_date=today,
            end_date=None,
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.DIRECTEUR,
            user_role=Affectation.Role.DELEGUE,
            user_active=True,
            class_id=None,
            filiere_id=None,
            institution_id=some_institution,
            start_date=today,
            end_date=None,
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.DIRECTEUR,
            user_role=Affectation.Role.DIRECTEUR,
            user_active=False,
            class_id=None,
            filiere_id=None,
            institution_id=some_institution,
            start_date=today,
            end_date=None,
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.ADMIN_PLATEFORME,
            user_role=Affectation.Role.ADMIN_PLATEFORME,
            user_active=True,
            class_id=some_class,
            filiere_id=None,
            institution_id=None,
            start_date=today,
            end_date=None,
            today=today,
        )
    for class_id, filiere_id, institution_id in (
        (None, None, None),
        (some_class, some_program, None),
    ):
        with pytest.raises(PolicyViolation):
            validate_assignment(
                role=Affectation.Role.DIRECTEUR,
                user_role=Affectation.Role.DIRECTEUR,
                user_active=True,
                class_id=class_id,
                filiere_id=filiere_id,
                institution_id=institution_id,
                start_date=today,
                end_date=None,
                today=today,
            )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.DELEGUE,
            user_role=Affectation.Role.DELEGUE,
            user_active=True,
            class_id=None,
            filiere_id=some_program,
            institution_id=None,
            start_date=today,
            end_date=None,
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.DIRECTEUR,
            user_role=Affectation.Role.DIRECTEUR,
            user_active=True,
            class_id=None,
            filiere_id=None,
            institution_id=some_institution,
            start_date=today,
            end_date=today + timedelta(days=1),
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment(
            role=Affectation.Role.DIRECTEUR,
            user_role=Affectation.Role.DIRECTEUR,
            user_active=True,
            class_id=None,
            filiere_id=None,
            institution_id=some_institution,
            start_date=today,
            end_date=today - timedelta(days=1),
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment_end(
            start_date=today,
            end_date=today - timedelta(days=1),
            today=today,
        )
    with pytest.raises(PolicyViolation):
        validate_assignment_end(
            start_date=today,
            end_date=today + timedelta(days=1),
            today=today,
        )
    require_platform_administrator(admin)


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_account_services_reject_bad_inputs_and_roll_back_when_audit_fails() -> None:
    admin = make_user("account-validation-admin@example.test")
    for email in (" ", "not-an-email", "x" * 250 + "@example.test"):
        with pytest.raises(PolicyViolation):
            create_user(
                actor=admin,
                email=email,
                nom="Bad input",
                role=Utilisateur.Role.DIRECTEUR,
                password="Not-A-Common-Password-92!",
                request_id=str(uuid.uuid4()),
            )
    with pytest.raises(PolicyViolation):
        create_user(
            actor=admin,
            email="unknown-role@example.test",
            nom="Bad role",
            role="UNKNOWN",
            password="Not-A-Common-Password-92!",
            request_id=str(uuid.uuid4()),
        )

    with patch("apps.accounts.services.users.write_audit_entry", side_effect=RuntimeError):
        with pytest.raises(RuntimeError):
            create_user(
                actor=admin,
                email="audit-failure@example.test",
                nom="Rollback",
                role=Utilisateur.Role.DIRECTEUR,
                password="Not-A-Common-Password-92!",
                request_id=str(uuid.uuid4()),
            )
    assert not Utilisateur.objects.filter(email="audit-failure@example.test").exists()

    with patch.object(Utilisateur, "save", side_effect=IntegrityError("unexpected constraint")):
        with pytest.raises(IntegrityError):
            create_user(
                actor=admin,
                email="unexpected-constraint@example.test",
                nom="Constraint",
                role=Utilisateur.Role.DIRECTEUR,
                password="Not-A-Common-Password-92!",
                request_id=str(uuid.uuid4()),
            )

    with pytest.raises(EntityNotFound):
        deactivate_user(actor=admin, user_id=uuid.uuid4(), request_id=str(uuid.uuid4()))
    inactive = make_user("already-inactive@example.test", Utilisateur.Role.DIRECTEUR)
    inactive.est_actif = False
    inactive.save(update_fields=("est_actif",))
    with pytest.raises(AlreadyInactive):
        deactivate_user(actor=admin, user_id=inactive.pk, request_id=str(uuid.uuid4()))


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
def test_password_policy_requires_six_characters_and_blocks_common_passwords() -> None:
    similar_user = Utilisateur(
        email="pilotxyz@example.test",
        nom="Pilot User",
    )

    # Similarity to the account identifier and digits-only form are allowed by
    # the pilot policy when the password is long enough and not common.
    validate_password("pilotxyz", user=similar_user)
    validate_password("837491", user=similar_user)

    with pytest.raises(ValidationError) as too_short:
        validate_password("Zxqvt", user=similar_user)
    assert any(error.code == "password_too_short" for error in too_short.value.error_list)

    with pytest.raises(ValidationError) as common:
        validate_password("password", user=similar_user)
    assert any(error.code == "password_too_common" for error in common.value.error_list)


@pytest.mark.rule("RG-38")
@pytest.mark.rule("RG-43")
@pytest.mark.django_db
def test_deactivating_an_account_ends_its_active_assignments_atomically() -> None:
    admin = make_user("deactivate-admin@example.test")
    delegate = make_user("deactivate-delegate@example.test", Utilisateur.Role.DELEGUE)
    _, _, _, classe = make_referential("deactivate-assignment")
    assignment = Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=timezone.localdate(),
    )

    deactivate_user(actor=admin, user_id=delegate.pk, request_id=str(uuid.uuid4()))
    assignment.refresh_from_db()
    delegate.refresh_from_db()
    assert not delegate.est_actif
    assert assignment.date_fin == timezone.localdate()
    assert AuditLog.objects.filter(
        entity="affectation",
        entity_id=assignment.pk,
        action="ASSIGNMENT_ENDED_ACCOUNT_DEACTIVATED",
    ).exists()

    replacement = make_user("replacement-delegate@example.test", Utilisateur.Role.DELEGUE)
    reopened = create_assignment(
        actor=admin,
        user_id=replacement.pk,
        role=Affectation.Role.DELEGUE,
        classe_id=classe.pk,
        date_debut=timezone.localdate(),
        request_id=str(uuid.uuid4()),
    )
    assert reopened.utilisateur_id == replacement.pk


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_assignment_services_hide_missing_references_and_ended_assignments() -> None:
    admin = make_user("assignment-edge-admin@example.test")
    delegate = make_user("assignment-edge-delegate@example.test", Utilisateur.Role.DELEGUE)
    director = make_user("assignment-edge-director@example.test", Utilisateur.Role.DIRECTEUR)
    today = timezone.localdate()

    with pytest.raises(EntityNotFound):
        create_assignment(
            actor=admin,
            user_id=uuid.uuid4(),
            role=Affectation.Role.DELEGUE,
            classe_id=uuid.uuid4(),
            date_debut=today,
            request_id=str(uuid.uuid4()),
        )

    _, _, _, classe = make_referential("assignment-edge")
    for target_field in ("classe_id", "filiere_id", "institution_id"):
        with pytest.raises(EntityNotFound):
            create_assignment(
                actor=admin,
                user_id=(delegate.pk if target_field == "classe_id" else director.pk),
                role=(
                    Affectation.Role.DELEGUE
                    if target_field == "classe_id"
                    else Affectation.Role.DIRECTEUR
                ),
                date_debut=today,
                request_id=str(uuid.uuid4()),
                **{target_field: uuid.uuid4()},
            )

    ended = Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=today - timedelta(days=1),
        date_fin=today,
    )
    with pytest.raises(EntityNotFound):
        end_assignment(
            actor=admin,
            assignment_id=uuid.uuid4(),
            date_fin=today,
            request_id=str(uuid.uuid4()),
        )
    with pytest.raises(AlreadyInactive):
        end_assignment(
            actor=admin,
            assignment_id=ended.pk,
            date_fin=today,
            request_id=str(uuid.uuid4()),
        )

    with patch.object(Affectation, "save", side_effect=IntegrityError("unexpected constraint")):
        with pytest.raises(IntegrityError):
            create_assignment(
                actor=admin,
                user_id=make_user(
                    "assignment-edge-other@example.test", Utilisateur.Role.DELEGUE
                ).pk,
                role=Affectation.Role.DELEGUE,
                classe_id=classe.pk,
                date_debut=today,
                request_id=str(uuid.uuid4()),
            )


@pytest.mark.rule("RG-30")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-auth-edge-test",
        }
    }
)
def test_authentication_fails_closed_on_cache_errors_and_reauth_expiry() -> None:
    cache.clear()
    user = make_user("auth-edge@example.test", Utilisateur.Role.DELEGUE)
    request = RequestFactory().post("/api/v1/auth/reauth/")
    request.META["REMOTE_ADDR"] = "192.0.2.7"
    request.user = user
    request.session = _MutableSession()

    request.user = AnonymousUser()
    assert reauthenticate(request, "Correct-Horse-29!") is None
    request.user = user
    assert reauthenticate(request, "wrong-password") is None
    user.est_actif = False
    assert reauthenticate(request, "Correct-Horse-29!") is None
    user.est_actif = True

    with patch("apps.accounts.services.authentication.cache.get", side_effect=RuntimeError):
        with pytest.raises(AuthenticationServiceUnavailable):
            authenticate_credentials(request, user.email, "wrong")

    with patch("apps.accounts.services.authentication.cache.add", return_value=False):
        with patch(
            "apps.accounts.services.authentication.cache.incr",
            side_effect=ValueError,
        ):
            with patch("apps.accounts.services.authentication.cache.set") as cache_set:
                _record_login_failure("fail-key", "lock-key")
    assert cache_set.call_args_list[0].args == ("fail-key", 1)

    with patch("apps.accounts.services.authentication.cache.add", side_effect=RuntimeError):
        with pytest.raises(AuthenticationServiceUnavailable):
            _record_login_failure("fail-key", "lock-key")

    with patch("apps.accounts.services.authentication.cache.delete", side_effect=RuntimeError):
        with pytest.raises(AuthenticationServiceUnavailable):
            authenticate_credentials(request, user.email, "Correct-Horse-29!")

    assert not verify_reauth_token(request, "bad-signature")
    assert not verify_reauth_token(request, "")

    token = reauthenticate(request, "Correct-Horse-29!")
    assert token is not None
    with override_settings(AUTH_REAUTH_MAX_AGE_SECONDS=900):
        with patch("django.core.signing.time.time", return_value=timezone.now().timestamp() + 301):
            assert not verify_reauth_token(request, token)

    cache.clear()
    with override_settings(AUTH_LOGIN_FAILURE_LIMIT=1, AUTH_LOGIN_LOCKOUT_DELAYS_SECONDS=()):
        _record_login_failure("fallback-failure", "fallback-lock")
    assert cache.get("fallback-lock") is True


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-auth-test",
        }
    },
    AUTH_LOGIN_FAILURE_LIMIT=2,
    AUTH_LOGIN_FAILURE_WINDOW_SECONDS=900,
    AUTH_LOGIN_LOCKOUT_DELAYS_SECONDS=(60, 120),
)
def test_login_failures_lock_progressively_and_unknown_accounts_are_generic() -> None:
    cache.clear()
    user = make_user("locked@example.test", Utilisateur.Role.DELEGUE)
    request = HttpRequest()
    request.META["REMOTE_ADDR"] = "192.0.2.1"

    assert authenticate_credentials(request, user.email, "wrong-password") is None
    assert authenticate_credentials(request, "unknown@example.test", "wrong-password") is None
    second_ip = HttpRequest()
    second_ip.META["REMOTE_ADDR"] = "192.0.2.2"
    assert authenticate_credentials(second_ip, user.email, "wrong-password") is None
    account_digest = _login_digest(user.email, "")
    account_lock_key = f"auth:login:account-lock:{account_digest}"
    assert cache.get(account_lock_key) is True

    cache.delete(account_lock_key)
    third_ip = HttpRequest()
    third_ip.META["REMOTE_ADDR"] = "192.0.2.3"
    assert authenticate_credentials(third_ip, user.email, "wrong-password") is None
    assert cache.get(account_lock_key) is True
    assert authenticate_credentials(third_ip, user.email, "Correct-Horse-29!") == user
    assert cache.get(account_lock_key) is None
    assert cache.get(f"auth:login:account-fail:{account_digest}") is None
    source_digest = _login_digest(user.email, "192.0.2.3")
    assert cache.get(f"auth:login:lock:{source_digest}") is None
    assert cache.get(f"auth:login:fail:{source_digest}") is None

    ip_digest = _login_digest(user.email, "192.0.2.3")
    ip_failure_key = f"auth:login:fail:{ip_digest}"
    ip_lock_key = f"auth:login:lock:{ip_digest}"
    account_failure_key = f"auth:login:account-fail:{account_digest}"
    cache.set(ip_failure_key, 4, timeout=900)
    cache.set(ip_lock_key, True, timeout=60)
    cache.set(account_failure_key, 5, timeout=900)

    assert authenticate_credentials(third_ip, user.email, "Correct-Horse-29!") == user
    assert all(
        cache.get(key) is None
        for key in (ip_failure_key, ip_lock_key, account_failure_key, account_lock_key)
    )

    # A subsequent wrong password still counts toward the IP and account limits.
    assert authenticate_credentials(third_ip, user.email, "wrong-password") is None
    assert cache.get(ip_failure_key) == 1
    assert cache.get(account_failure_key) == 1


@pytest.mark.rule("RG-30")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-session-test",
        }
    }
)
def test_session_reauthentication_token_is_bound_to_actor_and_session() -> None:
    cache.clear()
    user = make_user("reauth@example.test", Utilisateur.Role.DELEGUE)
    request = RequestFactory().post("/api/v1/auth/reauth/")
    request.user = user
    request.session = _MutableSession()

    token = reauthenticate(request, "Correct-Horse-29!")
    assert token is not None
    assert verify_reauth_token(request, token)

    other_user = make_user("other-reauth@example.test", Utilisateur.Role.DELEGUE)
    request.user = other_user
    assert not verify_reauth_token(request, token)
    request.user = user
    request.session.session_key = "different-session"
    assert not verify_reauth_token(request, token)


class _MutableSession(dict[str, object]):
    session_key = "session-a"
    modified = False

    def cycle_key(self) -> None:
        self.session_key = "session-b"

    def set_expiry(self, value: int) -> None:
        self["expiry"] = value

    def flush(self) -> None:
        self.clear()


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-03")
@pytest.mark.rule("RG-04")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-api-test",
        }
    }
)
def test_auth_and_account_api_protects_roles_and_supports_empty_scope_profile() -> None:
    admin = make_user("api-admin@example.test")
    director = make_user("api-director@example.test", Utilisateur.Role.DIRECTEUR)
    institution, _, _, _ = make_referential("api-role")
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        institution=institution,
        date_debut=date.today(),
    )

    client = APIClient()
    client.force_authenticate(user=director)
    assert client.get("/api/v1/me/").status_code == 200
    assert client.get("/api/v1/admin/utilisateurs/").status_code == 403
    assert client.post("/api/v1/admin/utilisateurs/", {}).status_code == 403
    assert client.get(f"/api/v1/admin/utilisateurs/{admin.pk}/").status_code == 403
    assert client.delete(f"/api/v1/admin/utilisateurs/{admin.pk}/").status_code == 403
    assert client.get("/api/v1/admin/affectations/").status_code == 403
    assert client.post("/api/v1/admin/affectations/", {}).status_code == 403
    assert (
        client.post(
            f"/api/v1/admin/affectations/{uuid.uuid4()}/end/",
            {},
        ).status_code
        == 403
    )

    client.force_authenticate(user=admin)
    assert client.get("/api/v1/admin/utilisateurs/").status_code == 200
    forbidden = APIClient()
    assert forbidden.get("/api/v1/me/").status_code == 401
    assert forbidden.post("/api/v1/auth/logout/").status_code == 401
    assert forbidden.post("/api/v1/auth/reauth/").status_code == 401


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-csrf-test",
        }
    }
)
def test_login_requires_csrf_and_returns_generic_credential_errors() -> None:
    user = make_user("csrf-login@example.test", Utilisateur.Role.DELEGUE)
    _, _, _, classe = make_referential("login-scope")
    Affectation.unscoped.create(
        utilisateur=user,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=timezone.localdate(),
    )
    client = APIClient(enforce_csrf_checks=True)

    denied = client.post(
        "/api/v1/auth/login/",
        {"email": user.email, "password": "wrong-password"},
        format="json",
    )
    assert denied.status_code == 403

    csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    failures = []
    for email in (user.email, "missing@example.test"):
        response = client.post(
            "/api/v1/auth/login/",
            {"email": email, "password": "wrong-password"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        failures.append((response.status_code, response.json()["code"], response.json()["message"]))
    assert failures[0] == failures[1]

    success = client.post(
        "/api/v1/auth/login/",
        {"email": user.email, "password": "Correct-Horse-29!"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert success.status_code == 200
    assert client.get("/api/v1/me/").status_code == 200

    csrf = client.cookies["csrftoken"].value
    reauth = client.post(
        "/api/v1/auth/reauth/",
        {"password": "Correct-Horse-29!"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert reauth.status_code == 200
    assert 1 <= reauth.json()["expires_in"] <= 300

    csrf = client.cookies["csrftoken"].value
    logout = client.post(
        "/api/v1/auth/logout/",
        {},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert logout.status_code == 200

    events = AuditLog.objects.filter(action__startswith="AUTH_")
    assert set(events.values_list("action", flat=True)) >= {
        "AUTH_LOGIN_FAILED",
        "AUTH_CREDENTIALS_VERIFIED",
        "AUTH_LOGIN_SUCCEEDED",
        "AUTH_REAUTH_SUCCEEDED",
        "AUTH_LOGOUT_SUCCEEDED",
    }
    assert user.email not in str(list(events.values_list("before", "after")))
    assert "Correct-Horse-29!" not in str(list(events.values_list("before", "after")))


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ep1-throttle-test",
        }
    },
    REST_FRAMEWORK={"DEFAULT_THROTTLE_RATES": {"auth_login": "1/minute", "anon": "100/hour"}},
)
def test_login_throttle_applies_to_authenticated_requests_by_ip() -> None:
    throttle = LoginRateThrottle()
    throttle.num_requests = 1
    throttle.duration = 60
    view = type("View", (), {})()
    first = RequestFactory().post("/api/v1/auth/login/")
    first.META["REMOTE_ADDR"] = "198.51.100.7"
    first.user = AnonymousUser()
    second = RequestFactory().post("/api/v1/auth/login/")
    second.META["REMOTE_ADDR"] = "198.51.100.7"
    second.user = make_user("throttle@example.test")
    assert throttle.get_cache_key(first, view) == throttle.get_cache_key(second, view)
    assert throttle.allow_request(first, view)
    assert not throttle.allow_request(second, view)
    assert not throttle.allow_request(second, view)
    assert AuditLog.objects.filter(action="AUTH_LOGIN_THROTTLED").count() == 1


@pytest.mark.rule("RG-01")
@pytest.mark.django_db
def test_session_limits_are_configured_for_idle_and_absolute_expiry() -> None:
    from django.conf import settings

    assert settings.AUTH_SESSION_IDLE_TIMEOUT_SECONDS == 1800
    assert settings.AUTH_SESSION_ABSOLUTE_TIMEOUT_SECONDS == 28800


@pytest.mark.integration
@pytest.mark.django_db
def test_shared_redis_cache_round_trip() -> None:
    key = f"ep1-integration:{uuid.uuid4()}"
    cache.set(key, "reachable", timeout=30)
    assert cache.get(key) == "reachable"
    cache.delete(key)


@pytest.mark.django_db
@pytest.mark.rule("RG-01")
def test_session_middleware_expires_idle_and_absolute_lifetimes() -> None:
    user = make_user("session-expiry@example.test", Utilisateur.Role.DELEGUE)
    now = timezone.now().timestamp()

    idle_request = RequestFactory().get("/api/v1/me/")
    idle_request.user = user
    idle_request.session = _MutableSession(
        _auth_started_at=now - 60,
        _auth_last_seen_at=now - 1801,
    )
    SessionActivityMiddleware(lambda request: HttpResponse())(idle_request)
    assert idle_request.user.is_anonymous
    assert not idle_request.session

    absolute_request = RequestFactory().get("/api/v1/me/")
    absolute_request.user = user
    absolute_request.session = _MutableSession(
        _auth_started_at=now - 28801,
        _auth_last_seen_at=now,
    )
    SessionActivityMiddleware(lambda request: HttpResponse())(absolute_request)
    assert absolute_request.user.is_anonymous
    assert not absolute_request.session
