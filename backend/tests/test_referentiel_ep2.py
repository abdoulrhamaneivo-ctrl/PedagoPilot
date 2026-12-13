from __future__ import annotations

import uuid
from datetime import date
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.accounts.scope import build_scope
from apps.audit.models import AuditLog
from apps.common.managers import ScopedManagerError
from apps.referentiel.domain import (
    ReferentielConflict,
    ReferentielValidationError,
    clean_aliases,
    clean_optional_text,
    clean_text,
    normalize_text,
    validate_calendar_dates,
    validate_level_semester,
    validate_module_dates,
    validate_positive_minutes,
    validate_semester,
)
from apps.referentiel.models import (
    AnneeAcademique,
    CalendrierSemestre,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
    ModuleEnseignant,
)
from apps.referentiel.selectors import (
    select_calendriers_semestre,
    select_enseignants,
    select_module_aliases,
    select_modules,
)
from apps.referentiel.services import (
    close_calendrier_semestre,
    create_annee,
    create_calendrier_semestre,
    create_classe,
    create_enseignant,
    create_filiere,
    create_institution,
    create_module,
    create_module_alias,
    create_module_alias_from_import_review,
    create_teacher_candidate,
    set_class_active,
    update_annee,
    update_calendrier_semestre,
    update_classe,
    update_enseignant,
    update_filiere,
    update_institution,
    update_module,
)

YEAR_START = date(2026, 9, 1)
YEAR_END = date(2027, 8, 31)
REQUEST_ID = "00000000-0000-4000-8000-000000000001"


def make_user(
    email: str,
    role: str = Utilisateur.Role.ADMIN_PLATEFORME,
) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom="Compte de test",
        role=role,
    )


def make_class(suffix: str, *, niveau: str = Classe.Niveau.L3) -> Classe:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(
        institution=institution,
        nom=f"Filière {suffix}",
    )
    annee = AnneeAcademique.unscoped.create(
        libelle=f"demo-{uuid.uuid4().hex[:12]}",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
    )
    return Classe.unscoped.create(
        filiere=filiere,
        niveau=niveau,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=annee,
    )


def make_director_for_class(classe: Classe, suffix: str) -> Utilisateur:
    director = make_user(
        f"director-{suffix}@example.test",
        Utilisateur.Role.DIRECTEUR,
    )
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=classe.filiere_id,
        date_debut=YEAR_START,
    )
    return director


def make_teacher(suffix: str = "one") -> Enseignant:
    return Enseignant.objects.create(
        titre="Dr",
        nom_complet=f"Enseignant {suffix}",
        nom_normalise=f"enseignant {suffix}",
        aliases=[],
        statut=Enseignant.Statut.CONFIRME,
    )


@pytest.mark.django_db
def test_only_one_academic_year_can_be_current_globally() -> None:
    AnneeAcademique.unscoped.create(
        libelle="current-a",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
        est_courante=True,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        AnneeAcademique.unscoped.create(
            libelle="current-b",
            date_debut=YEAR_START,
            date_fin=YEAR_END,
            est_courante=True,
        )


@pytest.mark.django_db
def test_director_can_read_global_teacher_catalog_but_cannot_write() -> None:
    classe = make_class("global-teacher-read")
    director = make_director_for_class(classe, "global-teacher-read")
    teacher = make_teacher("global-catalog")
    client = APIClient()
    client.force_authenticate(director)

    response = client.get("/api/v1/admin/enseignants/")
    assert response.status_code == 200
    assert str(teacher.pk) in [row["id"] for row in response.data["results"]]
    assert (
        client.post(
            "/api/v1/admin/enseignants/",
            {"nom_complet": "Director cannot create globally"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/admin/enseignants/{teacher.pk}/",
            {"statut": Enseignant.Statut.A_CONFIRMER},
            format="json",
        ).status_code
        == 403
    )


@pytest.mark.django_db
def test_director_can_list_classes_from_institution_assignment_only() -> None:
    visible_class = make_class("director-institution-visible")
    hidden_class = make_class("director-institution-hidden")
    director = make_user(
        "director-institution-list@example.test",
        Utilisateur.Role.DIRECTEUR,
    )
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        institution_id=visible_class.filiere.institution_id,
        date_debut=YEAR_START,
    )

    client = APIClient()
    client.force_authenticate(director)
    response = client.get("/api/v1/referentiel/classes/?page_size=100")

    assert response.status_code == 200
    ids = {row["id"] for row in response.data["results"]}
    assert str(visible_class.pk) in ids
    assert str(hidden_class.pk) not in ids
    assert client.post("/api/v1/referentiel/classes/", {}, format="json").status_code == 405

    delegate = make_user("delegate-institution-list@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe_id=visible_class.pk,
        date_debut=YEAR_START,
    )
    client.force_authenticate(delegate)
    delegate_response = client.get("/api/v1/referentiel/classes/?page_size=100")
    assert delegate_response.status_code == 200
    assert {row["id"] for row in delegate_response.data["results"]} == {str(visible_class.pk)}


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-04")
@pytest.mark.django_db
def test_director_can_create_module_in_scope_and_retry_is_idempotent() -> None:
    classe = make_class("director-module-create")
    director = make_director_for_class(classe, "director-module-create")
    client = APIClient()
    client.force_authenticate(director)
    payload = {
        "classe_id": str(classe.pk),
        "semestre": 5,
        "intitule_officiel": "Gestion de projet en marketing",
        "volume_minutes": 1800,
    }

    first = client.post("/api/v1/referentiel/modules/", payload, format="json")
    assert first.status_code == 201, first.data
    assert first.data["volume_minutes"] == 1800
    assert first.data["volume_minutes"] == 1800

    retry = client.post("/api/v1/referentiel/modules/", payload, format="json")
    assert retry.status_code == 201, retry.data
    assert retry.data["id"] == first.data["id"]
    assert Module.unscoped.filter(classe=classe).count() == 1
    assert AuditLog.objects.filter(action="MODULE_CREATED", entity_id=first.data["id"]).count() == 1

    outside_class = make_class("director-module-create-outside")
    forbidden = client.post(
        "/api/v1/referentiel/modules/",
        {
            **payload,
            "classe_id": str(outside_class.pk),
            "intitule_officiel": "Module hors périmètre",
        },
        format="json",
    )
    assert forbidden.status_code == 404


@pytest.mark.django_db
def test_visible_classes_endpoint_rejects_empty_scope_and_writes() -> None:
    unassigned_director = make_user(
        "director-without-assignment@example.test",
        Utilisateur.Role.DIRECTEUR,
    )
    client = APIClient()
    client.force_authenticate(unassigned_director)

    assert client.get("/api/v1/referentiel/classes/").status_code == 403
    assert client.post("/api/v1/referentiel/classes/", {}, format="json").status_code == 403

    client.force_authenticate(make_user("admin-cannot-use-scoped-classes@example.test"))
    assert client.get("/api/v1/referentiel/classes/").status_code == 403


@pytest.mark.django_db
def test_archive_patch_is_reversible_and_archived_references_leave_selectors() -> None:
    admin = make_user("archive-admin@example.test")
    teacher = make_teacher("archive-target")
    client = APIClient()
    client.force_authenticate(admin)
    url = f"/api/v1/admin/referentiels/enseignants/{teacher.pk}/archive/"

    archived = client.patch(url, {"est_archive": True}, format="json")
    assert archived.status_code == 200
    assert archived.data["est_archive"] is True
    assert not select_enseignants().filter(pk=teacher.pk).exists()
    assert Enseignant._base_manager.filter(pk=teacher.pk).exists()
    assert client.get("/api/v1/admin/enseignants/").data["count"] == 0

    restored = client.patch(url, {"est_archive": False}, format="json")
    assert restored.status_code == 200
    assert restored.data["est_archive"] is False
    assert select_enseignants().filter(pk=teacher.pk).exists()


@pytest.mark.rule("RG-17")
def test_normalization_folds_accents_apostrophes_and_whitespace() -> None:
    assert normalize_text("  GÉSTION   DE\nPROJET en MARKETING  ") == (
        "gestion de projet en marketing"
    )
    assert normalize_text("N’DRI") == "n'dri"
    assert normalize_text("N'DRI") == normalize_text("N’DRI")


@pytest.mark.rule("RG-31")
@pytest.mark.parametrize("semester", [0, 11, True])
def test_semester_validator_rejects_values_outside_one_to_ten(semester: int) -> None:
    with pytest.raises(ReferentielValidationError):
        validate_semester(semester)


@pytest.mark.rule("RG-31")
def test_semesters_five_and_six_are_reserved_for_l3() -> None:
    validate_level_semester(niveau=Classe.Niveau.L3, semestre=5)
    validate_level_semester(niveau=Classe.Niveau.L3, semestre=6)
    with pytest.raises(ReferentielValidationError):
        validate_level_semester(niveau=Classe.Niveau.L2, semestre=5)


@pytest.mark.rule("RG-31")
@pytest.mark.parametrize("minutes", [0, -1, True])
def test_module_volume_must_be_a_positive_integer_of_minutes(minutes: int) -> None:
    with pytest.raises(ReferentielValidationError):
        validate_positive_minutes(minutes)


@pytest.mark.rule("RG-31")
def test_semester_calendar_requires_in_range_unique_holidays() -> None:
    holidays = [date(2027, 1, 1), date(2026, 12, 25)]
    result = validate_calendar_dates(
        academic_start=YEAR_START,
        academic_end=YEAR_END,
        date_debut=date(2026, 12, 1),
        date_fin=date(2027, 2, 1),
        jours_feries=holidays,
    )
    assert result == sorted(holidays)

    open_ended = validate_calendar_dates(
        academic_start=YEAR_START,
        academic_end=None,
        date_debut=date(2026, 12, 1),
        date_fin=None,
        jours_feries=[date(2027, 1, 1)],
        jours_sans_cours=[date(2027, 1, 15)],
    )
    assert open_ended == [date(2027, 1, 1)]

    with pytest.raises(ReferentielValidationError):
        validate_calendar_dates(
            academic_start=YEAR_START,
            academic_end=YEAR_END,
            date_debut=date(2026, 12, 1),
            date_fin=date(2027, 2, 1),
            jours_feries=[date(2027, 1, 1), date(2027, 1, 1)],
        )
    with pytest.raises(ReferentielValidationError):
        validate_calendar_dates(
            academic_start=YEAR_START,
            academic_end=YEAR_END,
            date_debut=date(2026, 12, 1),
            date_fin=date(2027, 2, 1),
            jours_feries=[date(2027, 3, 1)],
        )


@pytest.mark.rule("RG-31")
@pytest.mark.django_db
def test_calendar_db_constraint_enforces_one_row_per_class_and_semester() -> None:
    classe = make_class("calendar-unique")
    CalendrierSemestre.unscoped.create(
        classe=classe,
        semestre=5,
        date_debut=date(2026, 12, 1),
        date_fin=date(2027, 2, 1),
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        CalendrierSemestre.unscoped.create(
            classe=classe,
            semestre=5,
            date_debut=date(2026, 12, 2),
            date_fin=date(2027, 2, 2),
        )


@pytest.mark.rule("RG-31")
@pytest.mark.django_db
def test_teacher_normalized_name_is_unique_in_the_database() -> None:
    make_teacher("unique-normalized")
    with pytest.raises(IntegrityError), transaction.atomic():
        Enseignant.objects.create(
            titre="M.",
            nom_complet="Autre présentation",
            nom_normalise="enseignant unique-normalized",
            aliases=[],
            statut=Enseignant.Statut.A_CONFIRMER,
        )


@pytest.mark.rule("RG-31")
@pytest.mark.django_db
def test_module_db_constraints_cover_volume_title_code_and_teacher_links() -> None:
    admin = make_user("module-constraint-admin@example.test")
    classe = make_class("module-constraints")
    teacher = make_teacher("constraints")
    module = Module.unscoped.create(
        classe=classe,
        semestre=5,
        code="DEMO-MOD-1",
        intitule_officiel="Module original",
        intitule_normalise="module original",
        volume_minutes=1800,
    )
    ModuleEnseignant.objects.create(module=module, enseignant=teacher)

    with pytest.raises(IntegrityError), transaction.atomic():
        Module.unscoped.create(
            classe=classe,
            semestre=5,
            code="DEMO-MOD-2",
            intitule_officiel="Autre titre",
            intitule_normalise="module original",
            volume_minutes=600,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        Module.unscoped.create(
            classe=classe,
            semestre=5,
            code="DEMO-MOD-1",
            intitule_officiel="Encore un autre titre",
            intitule_normalise="encore un autre titre",
            volume_minutes=600,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        Module.unscoped.create(
            classe=classe,
            semestre=5,
            code="DEMO-ZERO",
            intitule_officiel="Volume nul",
            intitule_normalise="volume nul",
            volume_minutes=0,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        ModuleEnseignant.objects.create(module=module, enseignant=teacher)

    alias = ModuleAlias.unscoped.create(
        module=module,
        texte_normalise="module source",
        cree_par=admin,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        ModuleAlias.unscoped.create(
            module=module,
            texte_normalise="module source",
            cree_par=admin,
        )
    assert alias.module_id == module.pk


@pytest.mark.rule("RG-05")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_class_activation_is_explicit_idempotent_and_audited() -> None:
    admin = make_user("class-activation-admin@example.test")
    classe = make_class("activation")
    assert not classe.est_active
    assert classe.active_depuis is None

    activated = set_class_active(
        actor=admin,
        class_id=classe.pk,
        est_active=True,
        active_depuis=YEAR_START,
        request_id=REQUEST_ID,
    )
    assert activated.est_active
    assert activated.active_depuis == YEAR_START
    assert (
        AuditLog.objects.filter(
            action="CLASS_ACTIVATED",
            entity_id=classe.pk,
        ).count()
        == 1
    )

    # Repeating the same state does not generate duplicate audit events.
    set_class_active(
        actor=admin,
        class_id=classe.pk,
        est_active=True,
        active_depuis=YEAR_START,
        request_id=REQUEST_ID,
    )
    assert (
        AuditLog.objects.filter(
            action="CLASS_ACTIVATED",
            entity_id=classe.pk,
        ).count()
        == 1
    )

    deactivated = set_class_active(
        actor=admin,
        class_id=classe.pk,
        est_active=False,
        request_id=REQUEST_ID,
    )
    assert not deactivated.est_active
    assert deactivated.active_depuis is None
    assert (
        AuditLog.objects.filter(
            action="CLASS_DEACTIVATED",
            entity_id=classe.pk,
        ).count()
        == 1
    )

    with pytest.raises(PolicyViolation):
        set_class_active(
            actor=admin,
            class_id=classe.pk,
            est_active="oui",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        set_class_active(
            actor=admin,
            class_id=classe.pk,
            est_active=True,
            active_depuis=date(2027, 1, 1),
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        set_class_active(
            actor=admin,
            class_id=classe.pk,
            est_active=False,
            active_depuis=YEAR_START,
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        set_class_active(
            actor=admin,
            class_id=uuid.uuid4(),
            est_active=False,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        set_class_active(
            actor=make_user("activation-director@example.test", Utilisateur.Role.DIRECTEUR),
            class_id=classe.pk,
            est_active=True,
            request_id=REQUEST_ID,
        )


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_module_creation_is_idempotent_and_writes_audit_once() -> None:
    admin = make_user("module-service-admin@example.test")
    classe = make_class("module-service")
    teacher = make_teacher("service")
    params = {
        "actor": admin,
        "class_id": classe.pk,
        "semestre": 5,
        "intitule_officiel": "Gestion de projet en marketing",
        "volume_minutes": 3600,
        "code": "DEMO-GPM-S5",
        "enseignant_ids": [teacher.pk],
        "request_id": REQUEST_ID,
    }

    first = create_module(**params)
    retry = create_module(**params)

    assert first.pk == retry.pk
    assert first.intitule_normalise == "gestion de projet en marketing"
    assert first.volume_minutes == 3600
    assert list(first.enseignants.values_list("pk", flat=True)) == [teacher.pk]
    assert AuditLog.objects.filter(action="MODULE_CREATED", entity_id=first.pk).count() == 1


@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_module_creation_rolls_back_if_audit_write_fails() -> None:
    admin = make_user("module-atomic-admin@example.test")
    classe = make_class("module-atomic")

    with patch(
        "apps.referentiel.services.write_audit_entry",
        side_effect=RuntimeError("audit store unavailable"),
    ):
        with pytest.raises(RuntimeError):
            create_module(
                actor=admin,
                class_id=classe.pk,
                semestre=5,
                intitule_officiel="Module transactionnel",
                volume_minutes=1200,
                request_id=REQUEST_ID,
            )

    assert not Module.unscoped.filter(classe=classe).exists()


@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_module_alias_is_normalized_idempotent_and_audited_once() -> None:
    admin = make_user("module-alias-admin@example.test")
    classe = make_class("module-alias")
    module = create_module(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        intitule_officiel="Gestion de projet en marketing",
        volume_minutes=3600,
        request_id=REQUEST_ID,
    )

    first = create_module_alias(
        actor=admin,
        module_id=module.pk,
        texte="  Gestion   de projet marketing  ",
        request_id=REQUEST_ID,
    )
    retry = create_module_alias(
        actor=admin,
        module_id=module.pk,
        texte="GESTION DE PROJET MARKETING",
        request_id=REQUEST_ID,
    )

    assert first.pk == retry.pk
    assert first.texte_normalise == "gestion de projet marketing"
    assert AuditLog.objects.filter(action="MODULE_ALIAS_CREATED", entity_id=first.pk).count() == 1
    with pytest.raises(PolicyViolation):
        create_module_alias(
            actor=admin,
            module_id=module.pk,
            texte="  ",
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        create_module_alias(
            actor=admin,
            module_id=uuid.uuid4(),
            texte="Alias sans module",
            request_id=REQUEST_ID,
        )


@pytest.mark.rule("RG-17")
@pytest.mark.django_db
def test_import_review_alias_is_scoped_and_audited() -> None:
    admin = make_user("module-review-alias-admin@example.test")
    classe = make_class("module-review-alias")
    classe = set_class_active(
        actor=admin,
        class_id=classe.pk,
        est_active=True,
        active_depuis=YEAR_START,
        request_id=REQUEST_ID,
    )
    director = make_director_for_class(classe, "module-review-alias")
    module = create_module(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        intitule_officiel="Gestion de projet en marketing",
        volume_minutes=3600,
        request_id=REQUEST_ID,
    )

    alias = create_module_alias_from_import_review(
        actor=director,
        module_id=module.pk,
        texte="Gestion de projet marketing",
        request_id=REQUEST_ID,
    )

    assert alias.module_id == module.pk
    assert alias.texte_normalise == "gestion de projet marketing"
    assert alias.cree_par_id == director.pk
    assert (
        AuditLog.objects.filter(
            action="MODULE_ALIAS_CREATED_FROM_IMPORT_REVIEW",
            entity_id=alias.pk,
            actor_id=director.pk,
        ).count()
        == 1
    )
    with pytest.raises(PolicyViolation):
        create_module_alias_from_import_review(
            actor=admin,
            module_id=module.pk,
            texte="Alias admin interdit ici",
            request_id=REQUEST_ID,
        )


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_teacher_candidate_requires_scoped_director_and_stays_unconfirmed() -> None:
    classe = make_class("teacher-candidate")
    director = make_director_for_class(classe, "candidate")
    create_teacher_candidate(
        actor=director,
        titre="Dr",
        nom_complet="N’DRI",
        aliases=["N'DRI", "N’DRI"],
        request_id=REQUEST_ID,
    )
    candidate = Enseignant.objects.get(nom_normalise="n'dri")
    assert candidate.statut == Enseignant.Statut.A_CONFIRMER
    assert candidate.nom_normalise == "n'dri"
    assert len(candidate.aliases) == 1
    entry = AuditLog.objects.get(
        action="TEACHER_CANDIDATE_CREATED", entity_id=candidate.pk, actor_id=director.pk
    )
    assert entry.after == {"statut": Enseignant.Statut.A_CONFIRMER}
    assert "N’DRI" not in str(entry.after)
    create_teacher_candidate(
        actor=director,
        titre="Dr",
        nom_complet="N’DRI",
        aliases=["N'DRI", "N’DRI"],
        request_id=REQUEST_ID,
    )
    assert Enseignant.objects.filter(nom_normalise="n'dri").count() == 1

    unassigned = make_user(
        "director-empty-scope@example.test",
        Utilisateur.Role.DIRECTEUR,
    )
    with pytest.raises(PolicyViolation):
        create_teacher_candidate(
            actor=unassigned,
            nom_complet="Autre enseignant",
            request_id=REQUEST_ID,
        )

    admin = make_user("teacher-candidate-catalog-admin@example.test")
    create_enseignant(
        actor=admin,
        nom_complet="Private Catalog Name",
        request_id=REQUEST_ID,
    )
    with patch(
        "apps.referentiel.services.select_enseignants",
        side_effect=AssertionError("director candidate intake must not query the catalog"),
    ):
        create_teacher_candidate(
            actor=director,
            nom_complet="Private Catalog Name",
            request_id=REQUEST_ID,
        )
    assert Enseignant.objects.filter(nom_normalise="private catalog name").count() == 1


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-03")
@pytest.mark.rule("RG-04")
@pytest.mark.django_db
def test_new_scoped_managers_and_selectors_isolate_calendar_module_and_alias() -> None:
    admin = make_user("scope-ep2-admin@example.test")
    class_a = make_class("scope-a")
    class_b = make_class("scope-b")
    director = make_director_for_class(class_a, "scope-a")
    scope = build_scope(director)
    module_a = create_module(
        actor=admin,
        class_id=class_a.pk,
        semestre=5,
        intitule_officiel="Module A",
        volume_minutes=1200,
        request_id=REQUEST_ID,
    )
    module_b = create_module(
        actor=admin,
        class_id=class_b.pk,
        semestre=5,
        intitule_officiel="Module B",
        volume_minutes=1200,
        request_id=REQUEST_ID,
    )
    alias_a = create_module_alias(
        actor=admin,
        module_id=module_a.pk,
        texte="Alias A",
        request_id=REQUEST_ID,
    )
    alias_b = create_module_alias(
        actor=admin,
        module_id=module_b.pk,
        texte="Alias B",
        request_id=REQUEST_ID,
    )
    calendar_a = CalendrierSemestre.unscoped.create(
        classe=class_a,
        semestre=5,
        date_debut=date(2026, 12, 1),
        date_fin=date(2027, 2, 1),
    )
    calendar_b = CalendrierSemestre.unscoped.create(
        classe=class_b,
        semestre=5,
        date_debut=date(2026, 12, 1),
        date_fin=date(2027, 2, 1),
    )

    assert list(select_modules(scope).values_list("pk", flat=True)) == [module_a.pk]
    assert list(select_module_aliases(scope).values_list("pk", flat=True)) == [alias_a.pk]
    assert list(select_calendriers_semestre(scope).values_list("pk", flat=True)) == [calendar_a.pk]
    assert module_b.pk not in set(select_modules(scope).values_list("pk", flat=True))
    assert alias_b.pk not in set(select_module_aliases(scope).values_list("pk", flat=True))
    assert calendar_b.pk not in set(select_calendriers_semestre(scope).values_list("pk", flat=True))

    with pytest.raises(ScopedManagerError):
        list(Module.objects.all())
    with pytest.raises(ScopedManagerError):
        list(ModuleAlias.objects.all())
    with pytest.raises(ScopedManagerError):
        list(CalendrierSemestre.objects.all())


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-04")
@pytest.mark.rule("RG-05")
@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-31")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_referential_admin_api_supports_scoped_creates_reads_and_updates() -> None:
    admin = make_user("referentiel-api-admin@example.test")
    client = APIClient()
    client.force_authenticate(admin)

    response = client.post(
        "/api/v1/admin/institutions/",
        {"nom": "Overposted institution", "unrestricted": True},
        format="json",
    )
    assert response.status_code == 400
    assert not Institution.unscoped.filter(nom="Overposted institution").exists()

    response = client.post(
        "/api/v1/admin/institutions/",
        {"nom": "EMSP", "code": "EMSP", "aliases": ["École EMSP"]},
        format="json",
    )
    assert response.status_code == 201
    institution_id = response.data["id"]

    response = client.post(
        "/api/v1/admin/filieres/",
        {
            "institution_id": institution_id,
            "nom": "Digitalisation des services",
            "code_faculte": "FS MENUM",
        },
        format="json",
    )
    assert response.status_code == 201
    filiere_id = response.data["id"]

    response = client.post(
        "/api/v1/admin/annees-academiques/",
        {
            "libelle": "2026-2027",
            "date_debut": YEAR_START.isoformat(),
            "date_fin": YEAR_END.isoformat(),
        },
        format="json",
    )
    assert response.status_code == 201
    annee_id = response.data["id"]

    response = client.post(
        "/api/v1/admin/classes/",
        {
            "filiere_id": filiere_id,
            "niveau": "L3",
            "promotion": "2026-2027",
            "nom": "Digitalisation des services 3",
            "annee_academique_id": annee_id,
            "aliases": ["DSER 3"],
        },
        format="json",
    )
    assert response.status_code == 201
    classe_id = response.data["id"]
    assert response.data["est_active"] is False

    response = client.post(
        f"/api/v1/admin/classes/{classe_id}/activation/",
        {"est_active": True, "active_depuis": YEAR_START.isoformat()},
        format="json",
    )
    assert response.status_code == 200
    assert response.data["est_active"] is True

    rejected_calendar = client.post(
        "/api/v1/admin/calendrier/",
        {
            "classe_id": classe_id,
            "semestre": 5,
            "date_debut": "2026-12-01",
            "date_fin": "2027-02-01",
        },
        format="json",
    )
    assert rejected_calendar.status_code == 400

    response = client.post(
        "/api/v1/admin/calendrier/",
        {
            "classe_id": classe_id,
            "semestre": 5,
            "date_debut": "2026-12-01",
            "jours_feries": ["2026-12-25"],
            "jours_sans_cours": ["2027-01-12"],
        },
        format="json",
    )
    assert response.status_code == 201
    assert response.data["date_fin"] is None
    assert response.data["jours_sans_cours"] == ["2027-01-12"]
    calendar_id = response.data["id"]
    response = client.patch(
        f"/api/v1/admin/calendrier/{calendar_id}/",
        {"jours_feries": ["2026-12-25", "2027-01-01"]},
        format="json",
    )
    assert response.status_code == 200
    assert len(response.data["jours_feries"]) == 2
    with patch("apps.referentiel.services.timezone.localdate", return_value=date(2027, 2, 1)):
        response = client.post(
            f"/api/v1/admin/calendrier/{calendar_id}/cloture/",
            {},
            format="json",
        )
    assert response.status_code == 200
    assert response.data["date_fin"] == "2027-02-01"

    response = client.post(
        "/api/v1/admin/enseignants/",
        {"titre": "Dr", "nom_complet": "N'DRI", "aliases": ["N’DRI"]},
        format="json",
    )
    assert response.status_code == 201
    teacher_id = response.data["id"]
    response = client.post(
        "/api/v1/admin/modules/",
        {
            "classe_id": classe_id,
            "semestre": 5,
            "code": "DEMO-GPM-S5",
            "intitule_officiel": "Gestion de projet en marketing",
            "volume_minutes": 3600,
            "enseignant_ids": [teacher_id],
        },
        format="json",
    )
    assert response.status_code == 201
    module_id = response.data["id"]
    assert response.data["statut"] == Module.Statut.NON_COMMENCE

    response = client.patch(
        f"/api/v1/admin/modules/{module_id}/",
        {"volume_minutes": 4200},
        format="json",
    )
    assert response.status_code == 200
    assert response.data["volume_minutes"] == 4200

    response = client.post(
        "/api/v1/admin/module-aliases/",
        {"module_id": module_id, "texte": "Gestion de projet marketing"},
        format="json",
    )
    assert response.status_code == 201
    assert response.data["texte_normalise"] == "gestion de projet marketing"

    response = client.post(
        "/api/v1/admin/modules/",
        {
            "classe_id": str(uuid.uuid4()),
            "semestre": 5,
            "intitule_officiel": "Module hors référentiel",
            "volume_minutes": 600,
        },
        format="json",
    )
    assert response.status_code == 404

    for route in (
        "/api/v1/admin/institutions/",
        "/api/v1/admin/filieres/",
        "/api/v1/admin/annees-academiques/",
        "/api/v1/admin/classes/",
        "/api/v1/admin/calendrier/",
        "/api/v1/admin/enseignants/",
        "/api/v1/admin/modules/",
        "/api/v1/admin/module-aliases/",
    ):
        assert client.get(route).status_code == 200


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-04")
@pytest.mark.django_db
def test_referential_admin_routes_are_denied_to_non_admins_and_missing_ids_are_404() -> None:
    classe = make_class("api-deny")
    director = make_director_for_class(classe, "api-deny")
    client = APIClient()
    client.force_authenticate(director)

    response = client.get("/api/v1/admin/modules/")
    assert response.status_code == 403

    client.force_authenticate(make_user("api-deny-admin@example.test"))
    response = client.get(f"/api/v1/admin/modules/{uuid.uuid4()}/")
    assert response.status_code == 404


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_director_candidate_endpoint_never_confirms_teacher() -> None:
    classe = make_class("api-candidate")
    director = make_director_for_class(classe, "api-candidate")
    admin = make_user("candidate-endpoint-catalog-admin@example.test")
    create_enseignant(
        actor=admin,
        nom_complet="Private Catalog Teacher",
        request_id=REQUEST_ID,
    )
    client = APIClient()
    client.force_authenticate(director)

    response = client.post(
        "/api/v1/referentiel/enseignants/candidats/",
        {"titre": "M.", "nom_complet": "SISSOKO O."},
        format="json",
    )
    assert response.status_code == 202
    assert response.data == {
        "accepted": True,
        "message": "Votre proposition a été reçue pour vérification.",
    }
    duplicate_response = client.post(
        "/api/v1/referentiel/enseignants/candidats/",
        {"nom_complet": "Private Catalog Teacher"},
        format="json",
    )
    assert duplicate_response.status_code == 202
    assert duplicate_response.data == response.data

    with (
        patch("rest_framework.throttling.ScopedRateThrottle.allow_request", return_value=False),
        patch("rest_framework.throttling.ScopedRateThrottle.wait", return_value=60),
    ):
        throttled_response = client.post(
            "/api/v1/referentiel/enseignants/candidats/",
            {"nom_complet": "Throttled Candidate"},
            format="json",
        )
    assert throttled_response.status_code == 429
    with (
        patch(
            "apps.referentiel.api.throttles.ReferentielIPThrottle.allow_request", return_value=False
        ),
        patch("apps.referentiel.api.throttles.ReferentielIPThrottle.wait", return_value=60),
    ):
        ip_throttled_response = client.post(
            "/api/v1/referentiel/enseignants/candidats/",
            {"nom_complet": "IP throttled candidate"},
            format="json",
        )
    assert ip_throttled_response.status_code == 429

    client.force_authenticate(make_user("candidate-endpoint-admin@example.test"))
    response = client.post(
        "/api/v1/referentiel/enseignants/candidats/",
        {"nom_complet": "Un enseignant"},
        format="json",
    )
    assert response.status_code == 403


@pytest.mark.rule("RG-38")
@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_demo_seed_is_repeatable_and_never_invents_calendar_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PEDAGO_DEMO_ADMIN_PASSWORD", "Demo-admin-seed-X91!pT46")
    monkeypatch.setenv("PEDAGO_DEMO_DIRECTOR_PASSWORD", "Demo-director-seed-C62!mR84")
    monkeypatch.setenv("PEDAGO_DEMO_DELEGATE_L2_PASSWORD", "Demo-delegate-l2-B37!vK50")
    monkeypatch.setenv("PEDAGO_DEMO_DELEGATE_L3_PASSWORD", "Demo-delegate-l3-D48!qS61")
    output = StringIO()
    options = {
        "year_start": "2026-09-01",
        "year_end": "2027-08-31",
        "stdout": output,
    }

    call_command("seed_demo", **options)
    call_command("seed_demo", **options)

    assert Utilisateur.objects.count() == 4
    assert Affectation.unscoped.count() == 3
    assert Institution.unscoped.count() == 1
    assert Filiere.unscoped.count() == 1
    assert AnneeAcademique.unscoped.count() == 1
    assert Classe.unscoped.count() == 2
    demo_modules = list(Module.unscoped.order_by("code"))
    assert len(demo_modules) == 2
    assert all(module.code.startswith("DEMO-") for module in demo_modules)
    assert all(not module.classe.est_active for module in demo_modules)
    assert CalendrierSemestre.unscoped.count() == 0


@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-31")
def test_domain_cleaners_reject_invalid_text_and_module_date_ranges() -> None:
    assert clean_text("  Une   filière\nDS  ", field_name="nom", max_length=30) == (
        "Une filière DS"
    )
    assert clean_optional_text(None, field_name="code", max_length=10) == ""
    assert clean_optional_text("  ", field_name="code", max_length=10) == ""
    assert clean_aliases(["N’DRI", "N'DRI", " Autre alias "]) == ["N’DRI", "Autre alias"]

    with pytest.raises(ReferentielValidationError):
        clean_text("  ", field_name="nom", max_length=30)
    with pytest.raises(ReferentielValidationError):
        clean_text(5, field_name="nom", max_length=30)  # type: ignore[arg-type]
    with pytest.raises(ReferentielValidationError):
        clean_optional_text(4, field_name="code", max_length=10)  # type: ignore[arg-type]
    with pytest.raises(ReferentielValidationError):
        clean_optional_text("trop long", field_name="code", max_length=3)
    with pytest.raises(ReferentielValidationError):
        clean_aliases([" "])
    with pytest.raises(ReferentielValidationError):
        normalize_text(None)  # type: ignore[arg-type]
    with pytest.raises(ReferentielValidationError):
        validate_module_dates(date_debut=date(2027, 2, 1), date_cloture=date(2027, 1, 31))


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_institution_and_filiere_services_cover_retries_updates_and_conflicts() -> None:
    admin = make_user("institution-filiere-lifecycle@example.test")
    create_kwargs = {
        "actor": admin,
        "nom": "  EMSP  ",
        "code": " EMSP ",
        "aliases": ["École EMSP", " ECOLE   EMSP "],
        "request_id": REQUEST_ID,
    }
    institution = create_institution(**create_kwargs)
    assert institution.nom == "EMSP"
    assert institution.code == "EMSP"
    assert institution.aliases == ["École EMSP"]
    assert create_institution(**create_kwargs).pk == institution.pk
    with pytest.raises(ReferentielConflict):
        create_institution(
            actor=admin,
            nom="emsp",
            code="emsp",
            aliases=["Alias différent"],
            request_id=REQUEST_ID,
        )

    changed_institution = update_institution(
        actor=admin,
        institution_id=institution.pk,
        nom="EMSP Abidjan",
        aliases=["École supérieure"],
        request_id=REQUEST_ID,
    )
    assert changed_institution.nom == "EMSP Abidjan"
    update_institution(
        actor=admin,
        institution_id=institution.pk,
        nom="EMSP Abidjan",
        aliases=["École supérieure"],
        request_id=REQUEST_ID,
    )
    assert AuditLog.objects.filter(entity="institution", entity_id=institution.pk).count() == 2

    other_institution = create_institution(
        actor=admin,
        nom="Autre institution",
        request_id=REQUEST_ID,
    )
    with pytest.raises(ReferentielConflict):
        update_institution(
            actor=admin,
            institution_id=other_institution.pk,
            nom=" emsp   abidjan ",
            code="EMSP",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_institution(
            actor=admin,
            institution_id=institution.pk,
            unknown="non autorisé",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_institution(actor=admin, nom="  ", request_id=REQUEST_ID)
    with pytest.raises(PolicyViolation):
        create_institution(actor=admin, nom="Autre", aliases="pas une liste", request_id=REQUEST_ID)
    with pytest.raises(EntityNotFound):
        update_institution(
            actor=admin,
            institution_id=uuid.uuid4(),
            nom="Absent",
            request_id=REQUEST_ID,
        )

    filiere_kwargs = {
        "actor": admin,
        "institution_id": institution.pk,
        "nom": "Digitalisation des services",
        "code_faculte": "FS MENUM",
        "aliases": ["DSER", " dser "],
        "request_id": REQUEST_ID,
    }
    filiere = create_filiere(**filiere_kwargs)
    assert filiere.aliases == ["DSER"]
    assert create_filiere(**filiere_kwargs).pk == filiere.pk
    with pytest.raises(ReferentielConflict):
        create_filiere(
            actor=admin,
            institution_id=institution.pk,
            nom="digitalisation des services",
            code_faculte="fs menum",
            aliases=["Alias différent"],
            request_id=REQUEST_ID,
        )

    updated_filiere = update_filiere(
        actor=admin,
        filiere_id=filiere.pk,
        institution_id=other_institution.pk,
        nom="Digitalisation et services",
        code_faculte="FS MENUM V2",
        aliases=["DS"],
        request_id=REQUEST_ID,
    )
    assert updated_filiere.institution_id == other_institution.pk
    assert updated_filiere.nom == "Digitalisation et services"
    assert AuditLog.objects.filter(entity="filiere", entity_id=filiere.pk).count() == 2
    competing_filiere = create_filiere(
        actor=admin,
        institution_id=other_institution.pk,
        nom="Autre filière",
        code_faculte="AUTRE",
        request_id=REQUEST_ID,
    )
    with pytest.raises(ReferentielConflict):
        update_filiere(
            actor=admin,
            filiere_id=competing_filiere.pk,
            nom="digitalisation et services",
            code_faculte="FS MENUM V2",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_filiere(
            actor=admin,
            filiere_id=filiere.pk,
            invalid=True,
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        create_filiere(
            actor=admin,
            institution_id=uuid.uuid4(),
            nom="Sans parent",
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_filiere(
            actor=admin,
            filiere_id=filiere.pk,
            institution_id=uuid.uuid4(),
            request_id=REQUEST_ID,
        )


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-05")
@pytest.mark.rule("RG-31")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_academic_year_and_class_services_validate_references_and_audit_changes() -> None:
    admin = make_user("year-class-lifecycle@example.test")
    year_kwargs = {
        "actor": admin,
        "libelle": "2026-2027",
        "date_debut": YEAR_START,
        "date_fin": YEAR_END,
        "request_id": REQUEST_ID,
    }
    year = create_annee(**year_kwargs)
    assert create_annee(**year_kwargs).pk == year.pk
    with pytest.raises(ReferentielConflict):
        create_annee(
            actor=admin,
            libelle="2026-2027",
            date_debut=YEAR_START,
            date_fin=date(2027, 8, 30),
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_annee(
            actor=admin,
            libelle="2027-2028",
            date_debut=YEAR_END,
            date_fin=YEAR_START,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_annee(
            actor=admin,
            libelle="2027-2028",
            date_debut=YEAR_START,
            date_fin=YEAR_END,
            est_courante=1,
            request_id=REQUEST_ID,
        )

    other_year = create_annee(
        actor=admin,
        libelle="2027-2028",
        date_debut=date(2027, 9, 1),
        date_fin=date(2028, 8, 31),
        request_id=REQUEST_ID,
    )
    with pytest.raises(ReferentielConflict):
        update_annee(
            actor=admin,
            annee_id=other_year.pk,
            libelle="2026-2027",
            request_id=REQUEST_ID,
        )
    updated_year = update_annee(
        actor=admin,
        annee_id=year.pk,
        libelle="  Année 2026-2027  ",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
        est_courante=True,
        request_id=REQUEST_ID,
    )
    assert updated_year.libelle == "Année 2026-2027"
    assert updated_year.est_courante is True
    with pytest.raises(PolicyViolation):
        update_annee(actor=admin, annee_id=year.pk, est_courante="oui", request_id=REQUEST_ID)
    with pytest.raises(PolicyViolation):
        update_annee(actor=admin, annee_id=year.pk, unsupported="x", request_id=REQUEST_ID)
    with pytest.raises(EntityNotFound):
        update_annee(actor=admin, annee_id=uuid.uuid4(), libelle="Absent", request_id=REQUEST_ID)

    institution = create_institution(
        actor=admin,
        nom="Institution classes",
        request_id=REQUEST_ID,
    )
    filiere = create_filiere(
        actor=admin,
        institution_id=institution.pk,
        nom="Filière classes",
        request_id=REQUEST_ID,
    )
    class_kwargs = {
        "actor": admin,
        "filiere_id": filiere.pk,
        "annee_academique_id": year.pk,
        "niveau": Classe.Niveau.L3,
        "promotion": "2026-2027",
        "nom": "DSER 3",
        "aliases": [" DS3 ", "ds3"],
        "request_id": REQUEST_ID,
    }
    classe = create_classe(**class_kwargs)
    assert not classe.est_active
    assert classe.aliases == ["DS3"]
    assert create_classe(**class_kwargs).pk == classe.pk
    with pytest.raises(ReferentielConflict):
        create_classe(**{**class_kwargs, "promotion": "Autre promotion"})
    with pytest.raises(PolicyViolation):
        create_classe(**{**class_kwargs, "niveau": "X9", "nom": "Niveau invalide"})
    with pytest.raises(EntityNotFound):
        create_classe(**{**class_kwargs, "filiere_id": uuid.uuid4()})
    with pytest.raises(EntityNotFound):
        create_classe(**{**class_kwargs, "annee_academique_id": uuid.uuid4()})

    module = create_module(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        intitule_officiel="Module qui fixe le niveau minimum",
        volume_minutes=900,
        request_id=REQUEST_ID,
    )
    updated_class = update_classe(
        actor=admin,
        classe_id=classe.pk,
        nom="DSER troisième année",
        aliases=["DS3", "DSER 3"],
        request_id=REQUEST_ID,
    )
    assert updated_class.nom == "DSER troisième année"
    assert AuditLog.objects.filter(entity="classe", entity_id=classe.pk).count() == 2
    with pytest.raises(PolicyViolation):
        update_classe(
            actor=admin,
            classe_id=classe.pk,
            niveau=Classe.Niveau.L2,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_classe(actor=admin, classe_id=classe.pk, est_active=True, request_id=REQUEST_ID)
    with pytest.raises(PolicyViolation):
        update_classe(
            actor=admin,
            classe_id=classe.pk,
            niveau="X9",
            request_id=REQUEST_ID,
        )
    classe_calendar = create_calendrier_semestre(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        date_debut=date(2026, 12, 1),
        request_id=REQUEST_ID,
    )
    with pytest.raises(PolicyViolation):
        update_classe(
            actor=admin,
            classe_id=classe.pk,
            annee_academique_id=other_year.pk,
            request_id=REQUEST_ID,
        )
    other_class = create_classe(
        actor=admin,
        filiere_id=filiere.pk,
        annee_academique_id=year.pk,
        niveau=Classe.Niveau.L3,
        promotion="2026-2027",
        nom="Autre classe",
        request_id=REQUEST_ID,
    )
    with pytest.raises(ReferentielConflict):
        update_classe(
            actor=admin,
            classe_id=other_class.pk,
            nom="dser troisième année",
            request_id=REQUEST_ID,
        )
    assert module.classe_id == classe.pk
    target_year = create_annee(
        actor=admin,
        libelle="2026-2027 bis",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
        request_id=REQUEST_ID,
    )
    target_institution = create_institution(
        actor=admin,
        nom="Institution cible",
        request_id=REQUEST_ID,
    )
    target_filiere = create_filiere(
        actor=admin,
        institution_id=target_institution.pk,
        nom="Filière cible",
        request_id=REQUEST_ID,
    )
    moved_class = update_classe(
        actor=admin,
        classe_id=classe.pk,
        filiere_id=target_filiere.pk,
        annee_academique_id=target_year.pk,
        request_id=REQUEST_ID,
    )
    assert moved_class.filiere_id == target_filiere.pk
    assert moved_class.annee_academique_id == target_year.pk
    assert classe_calendar.classe_id == classe.pk


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-31")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_calendar_services_cover_date_bounds_retry_update_and_conflicts() -> None:
    admin = make_user("calendar-service-lifecycle@example.test")
    classe = make_class("calendar-service-a")
    other_class = make_class("calendar-service-b")
    calendar_kwargs = {
        "actor": admin,
        "class_id": classe.pk,
        "semestre": 5,
        "date_debut": date(2026, 12, 1),
        "jours_feries": [date(2027, 1, 1), date(2026, 12, 25)],
        "jours_sans_cours": [date(2027, 1, 12)],
        "request_id": REQUEST_ID,
    }
    calendar = create_calendrier_semestre(**calendar_kwargs)
    assert calendar.jours_feries == [date(2026, 12, 25), date(2027, 1, 1)]
    assert calendar.jours_sans_cours == [date(2027, 1, 12)]
    assert calendar.date_fin is None
    assert create_calendrier_semestre(**calendar_kwargs).pk == calendar.pk
    with pytest.raises(ReferentielConflict):
        create_calendrier_semestre(**{**calendar_kwargs, "date_debut": date(2026, 12, 2)})
    with pytest.raises(PolicyViolation):
        create_calendrier_semestre(
            **{**calendar_kwargs, "semestre": 0, "date_debut": date(2026, 12, 1)}
        )
    with pytest.raises(PolicyViolation):
        create_calendrier_semestre(**{**calendar_kwargs, "date_debut": date(2026, 8, 31)})
    with pytest.raises(PolicyViolation):
        create_calendrier_semestre(**{**calendar_kwargs, "jours_feries": [date(2026, 11, 30)]})
    with pytest.raises(EntityNotFound):
        create_calendrier_semestre(**{**calendar_kwargs, "class_id": uuid.uuid4()})

    changed = update_calendrier_semestre(
        actor=admin,
        calendrier_id=calendar.pk,
        jours_feries=[date(2027, 1, 1)],
        jours_sans_cours=[date(2027, 1, 20)],
        request_id=REQUEST_ID,
    )
    assert changed.date_fin is None
    assert changed.jours_feries == [date(2027, 1, 1)]
    assert changed.jours_sans_cours == [date(2027, 1, 20)]
    with pytest.raises(PolicyViolation):
        update_annee(
            actor=admin,
            annee_id=classe.annee_academique_id,
            date_fin=date(2026, 10, 1),
            request_id=REQUEST_ID,
        )
    duplicate = create_calendrier_semestre(
        actor=admin,
        class_id=classe.pk,
        semestre=6,
        date_debut=date(2027, 3, 1),
        request_id=REQUEST_ID,
    )
    with pytest.raises(ReferentielConflict):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            semestre=6,
            request_id=REQUEST_ID,
        )
    moved = update_calendrier_semestre(
        actor=admin,
        calendrier_id=calendar.pk,
        class_id=other_class.pk,
        semestre=6,
        request_id=REQUEST_ID,
    )
    assert moved.classe_id == other_class.pk
    assert moved.semestre == 6
    assert moved.date_fin is None
    assert duplicate.classe_id == classe.pk
    with pytest.raises(PolicyViolation):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            date_fin=date(2027, 2, 1),
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            unsupported="x",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            semestre=11,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            jours_feries=[date(2027, 9, 1)],
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            class_id=uuid.uuid4(),
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=uuid.uuid4(),
            request_id=REQUEST_ID,
        )
    closure_day = date(2027, 2, 1)
    with patch("apps.referentiel.services.timezone.localdate", return_value=closure_day):
        closed = close_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            request_id=REQUEST_ID,
        )
    assert closed.date_fin == closure_day
    with pytest.raises(ReferentielConflict):
        close_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            request_id=REQUEST_ID,
        )
    with pytest.raises(ReferentielConflict):
        update_calendrier_semestre(
            actor=admin,
            calendrier_id=calendar.pk,
            jours_feries=[],
            request_id=REQUEST_ID,
        )


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_teacher_services_cover_global_catalog_normalization_and_review_conflicts() -> None:
    admin = make_user("teacher-service-lifecycle@example.test")
    teacher_kwargs = {
        "actor": admin,
        "titre": " Dr ",
        "nom_complet": "N’DRI  Kouassi",
        "aliases": ["N'DRI", "n’Dri"],
        "request_id": REQUEST_ID,
    }
    teacher = create_enseignant(**teacher_kwargs)
    assert teacher.titre == "Dr"
    assert teacher.nom_complet == "N’DRI Kouassi"
    assert teacher.nom_normalise == "n'dri kouassi"
    assert teacher.aliases == ["N'DRI"]
    assert create_enseignant(**teacher_kwargs).pk == teacher.pk
    with pytest.raises(ReferentielConflict):
        create_enseignant(
            actor=admin,
            nom_complet="N'DRI KOUASSI",
            aliases=["Alias incompatible"],
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_enseignant(
            actor=admin,
            nom_complet="Enseignant invalide",
            statut="INCONNU",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_enseignant(actor=admin, nom_complet=" ", request_id=REQUEST_ID)
    with pytest.raises(PolicyViolation):
        create_enseignant(
            actor=admin,
            nom_complet="Alias scalaire",
            aliases="pas une liste",
            request_id=REQUEST_ID,
        )

    new_teacher = create_enseignant(
        actor=admin,
        nom_complet="Autre enseignant",
        request_id=REQUEST_ID,
    )
    changed = update_enseignant(
        actor=admin,
        enseignant_id=teacher.pk,
        titre="Prof.",
        nom_complet="N'DRI Kouassi",
        aliases=["N'DRI", "Kouassi"],
        statut=Enseignant.Statut.CONFIRME,
        request_id=REQUEST_ID,
    )
    assert changed.nom_normalise == "n'dri kouassi"
    assert changed.titre == "Prof."
    teacher_update = AuditLog.objects.get(action="TEACHER_UPDATED", entity_id=teacher.pk)
    assert "N'DRI" not in str(teacher_update.before)
    assert "N'DRI" not in str(teacher_update.after)
    assert teacher_update.after["fields_changed"] == [
        "aliases",
        "nom_complet",
        "titre",
    ]
    with pytest.raises(ReferentielConflict):
        update_enseignant(
            actor=admin,
            enseignant_id=teacher.pk,
            nom_complet=new_teacher.nom_complet,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_enseignant(
            actor=admin,
            enseignant_id=teacher.pk,
            unsupported="x",
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_enseignant(
            actor=admin,
            enseignant_id=teacher.pk,
            statut="INCONNU",
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_enseignant(
            actor=admin,
            enseignant_id=uuid.uuid4(),
            nom_complet="Absent",
            request_id=REQUEST_ID,
        )

    director = make_user("teacher-service-director@example.test", Utilisateur.Role.DIRECTEUR)
    with pytest.raises(PolicyViolation):
        create_enseignant(
            actor=director,
            nom_complet="Directeur ne confirme pas",
            request_id=REQUEST_ID,
        )
    inactive_admin = make_user("inactive-referentiel-admin@example.test")
    inactive_admin.is_active = False
    inactive_admin.save(update_fields=("est_actif",))
    with pytest.raises(PolicyViolation):
        create_enseignant(
            actor=inactive_admin,
            nom_complet="Compte désactivé",
            request_id=REQUEST_ID,
        )

    with (
        patch(
            "apps.referentiel.services.write_audit_entry",
            side_effect=RuntimeError("audit store unavailable"),
        ),
        pytest.raises(RuntimeError),
    ):
        create_enseignant(
            actor=admin,
            nom_complet="Nouveau professeur transactionnel",
            request_id=REQUEST_ID,
        )
    assert not Enseignant.objects.filter(nom_normalise="nouveau professeur transactionnel").exists()


@pytest.mark.rule("RG-01")
@pytest.mark.rule("RG-31")
@pytest.mark.rule("RG-38")
@pytest.mark.django_db
def test_module_services_cover_update_relations_validations_and_conflicts() -> None:
    admin = make_user("module-update-lifecycle@example.test")
    classe = make_class("module-update-a")
    other_class = make_class("module-update-b")
    teacher_a = make_teacher("update-a")
    teacher_b = make_teacher("update-b")
    module_a = create_module(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        intitule_officiel="Module alpha",
        volume_minutes=600,
        code="MOD-ALPHA",
        request_id=REQUEST_ID,
    )
    module_b = create_module(
        actor=admin,
        class_id=classe.pk,
        semestre=5,
        intitule_officiel="Module bêta",
        volume_minutes=900,
        code="MOD-BETA",
        request_id=REQUEST_ID,
    )
    module_c = create_module(
        actor=admin,
        class_id=other_class.pk,
        semestre=6,
        intitule_officiel="Module gamma",
        volume_minutes=300,
        code="MOD-GAMMA",
        request_id=REQUEST_ID,
    )

    changed = update_module(
        actor=admin,
        module_id=module_a.pk,
        class_id=other_class.pk,
        semestre=6,
        intitule_officiel="  Module alpha révisé ",
        volume_minutes=1200,
        code="MOD-ALPHA-2",
        enseignant_ids=[teacher_b.pk, teacher_a.pk, teacher_b.pk],
        date_debut=date(2027, 1, 10),
        date_cloture=date(2027, 2, 10),
        request_id=REQUEST_ID,
    )
    assert changed.classe_id == other_class.pk
    assert changed.semestre == 6
    assert changed.intitule_normalise == "module alpha revise"
    assert changed.volume_minutes == 1200
    assert set(changed.enseignants.values_list("pk", flat=True)) == {teacher_a.pk, teacher_b.pk}
    update_module(
        actor=admin,
        module_id=module_a.pk,
        enseignant_ids=[teacher_a.pk, teacher_b.pk],
        request_id=REQUEST_ID,
    )
    assert AuditLog.objects.filter(action="MODULE_UPDATED", entity_id=module_a.pk).count() == 1

    with pytest.raises(ReferentielConflict):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            class_id=classe.pk,
            semestre=5,
            intitule_officiel=module_b.intitule_officiel,
            request_id=REQUEST_ID,
        )
    with pytest.raises(ReferentielConflict):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            intitule_officiel=module_c.intitule_officiel,
            request_id=REQUEST_ID,
        )
    with pytest.raises(ReferentielConflict):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            code=module_c.code,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_module(actor=admin, module_id=module_a.pk, semestre=0, request_id=REQUEST_ID)
    with pytest.raises(PolicyViolation):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            volume_minutes=0,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            date_debut=date(2027, 3, 1),
            date_cloture=date(2027, 2, 1),
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            enseignant_ids=[uuid.uuid4()],
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            unsupported="x",
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        update_module(
            actor=admin,
            module_id=uuid.uuid4(),
            code="ABSENT",
            request_id=REQUEST_ID,
        )

    l2 = make_class("module-l2", niveau=Classe.Niveau.L2)
    with pytest.raises(PolicyViolation):
        create_module(
            actor=admin,
            class_id=l2.pk,
            semestre=5,
            intitule_officiel="Semestre réservé",
            volume_minutes=600,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_module(
            actor=admin,
            class_id=classe.pk,
            semestre=5,
            intitule_officiel="Volume invalide",
            volume_minutes=True,
            request_id=REQUEST_ID,
        )
    with pytest.raises(PolicyViolation):
        create_module(
            actor=admin,
            class_id=classe.pk,
            semestre=5,
            intitule_officiel="Dates inversées",
            volume_minutes=600,
            date_debut=date(2027, 3, 1),
            date_cloture=date(2027, 2, 1),
            request_id=REQUEST_ID,
        )
    with pytest.raises(EntityNotFound):
        create_module(
            actor=admin,
            class_id=classe.pk,
            semestre=5,
            intitule_officiel="Enseignant inconnu",
            volume_minutes=600,
            enseignant_ids=[uuid.uuid4()],
            request_id=REQUEST_ID,
        )
    with pytest.raises(ReferentielConflict):
        create_module(
            actor=admin,
            class_id=classe.pk,
            semestre=5,
            intitule_officiel="Module gamma",
            volume_minutes=300,
            code="MOD-BETA",
            request_id=REQUEST_ID,
        )

    with (
        patch(
            "apps.referentiel.services.write_audit_entry",
            side_effect=RuntimeError("audit store unavailable"),
        ),
        pytest.raises(RuntimeError),
    ):
        update_module(
            actor=admin,
            module_id=module_a.pk,
            volume_minutes=1800,
            request_id=REQUEST_ID,
        )
    module_a.refresh_from_db()
    assert module_a.volume_minutes == 1200
