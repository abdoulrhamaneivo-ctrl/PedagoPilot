from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from unittest.mock import patch
from uuid import UUID

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone
from hypothesis import given
from hypothesis import strategies as st
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.models import Alerte
from apps.audit.models import AuditLog
from apps.planning.domain import (
    PlanningConflict,
    PlanningValidationError,
    SessionInput,
    diff_sessions,
    normalize_session,
    normalize_sessions,
    session_diff_key,
    session_payload,
    touched_old_sessions,
    validate_week,
)
from apps.planning.models import (
    ProgrammationHebdo,
    ProgrammationVersion,
    Seance,
    SeanceVersion,
)
from apps.planning.selectors import lock_seance_identities
from apps.planning.services import (
    _diff_uuid_list,
    confirm_programmation_version,
    prepare_programmation_version,
    validate_programmation_revision,
)
from apps.referentiel.models import AnneeAcademique, Classe, Filiere, Institution

ACADEMIC_START = date(2026, 9, 1)
ACADEMIC_END = date(2027, 8, 31)
MODULE_A = UUID("00000000-0000-4000-8000-000000000001")
MODULE_B = UUID("00000000-0000-4000-8000-000000000002")
TEACHER_A = UUID("00000000-0000-4000-8000-000000000011")
TEACHER_B = UUID("00000000-0000-4000-8000-000000000012")
REQUEST_ID = "00000000-0000-4000-8000-000000000099"
YEAR_START = date(2026, 9, 1)
YEAR_END = date(2027, 8, 31)
TEST_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "planning-ep4-test-cache",
    }
}


def schedule_row(
    *,
    day: date = date(2026, 11, 17),
    start: time = time(9, 0),
    end: time = time(10, 0),
    module_id: UUID | None = MODULE_A,
    teacher_id: UUID | None = TEACHER_A,
    title: str = "Droit du numérique",
) -> dict[str, object]:
    return {
        "date": day,
        "heure_debut": start,
        "heure_fin": end,
        "module_id": module_id,
        "enseignant_id": teacher_id,
        "intitule_source": title,
    }


def service_row(**kwargs: object) -> dict[str, object]:
    """Build a service-ready session without unresolved EP-2 references."""
    kwargs.setdefault("module_id", None)
    kwargs.setdefault("teacher_id", None)
    return schedule_row(**kwargs)


@pytest.mark.rule("RG-11")
@pytest.mark.parametrize("label", ["", "   ", "Pause 10 h 00 – 10 h 15", "PAUSE-Déjeuner"])
def test_empty_cells_and_pause_labels_do_not_produce_sessions(label: str) -> None:
    row = schedule_row(title=label)
    row.pop("date")
    row.pop("heure_debut")
    row.pop("heure_fin")

    assert normalize_session(row) is None


@pytest.mark.rule("RG-11")
def test_normalization_discards_pause_cells_and_keeps_course_cells() -> None:
    sessions = normalize_sessions(
        [
            schedule_row(start=time(10, 0), end=time(10, 15), title="Pause 10 h 00 – 10 h 15"),
            schedule_row(start=time(10, 15), end=time(11, 45)),
        ],
        date_debut=date(2026, 11, 16),
        date_fin=date(2026, 11, 22),
    )

    assert len(sessions) == 1
    assert sessions[0].intitule_source == "Droit du numérique"


@pytest.mark.rule("RG-12")
def test_session_duration_is_computed_from_its_local_times_in_whole_minutes() -> None:
    session = normalize_session(schedule_row(start=time(11, 50), end=time(12, 35)))

    assert session is not None
    assert session.duree_minutes == 45


@pytest.mark.rule("RG-12")
@pytest.mark.parametrize(
    ("start", "end"),
    [(time(10, 0), time(10, 0)), (time(11, 0), time(10, 59))],
)
def test_zero_or_negative_duration_is_rejected(start: time, end: time) -> None:
    with pytest.raises(PlanningValidationError):
        normalize_session(schedule_row(start=start, end=end))


@pytest.mark.rule("RG-12")
@given(
    start_minute=st.integers(min_value=0, max_value=22 * 60),
    duration=st.integers(min_value=1, max_value=60),
)
def test_computed_duration_matches_the_minute_difference(
    start_minute: int,
    duration: int,
) -> None:
    start = time(start_minute // 60, start_minute % 60)
    end_minute = start_minute + duration
    end = time(end_minute // 60, end_minute % 60)
    session = normalize_session(schedule_row(start=start, end=end))

    assert session is not None
    assert session.duree_minutes == duration


@pytest.mark.rule("RG-12")
def test_subminute_or_timezone_aware_times_are_rejected() -> None:
    with pytest.raises(PlanningValidationError):
        normalize_session(schedule_row(start=time(9, 0, 1)))
    with pytest.raises(PlanningValidationError):
        normalize_session(schedule_row(start=time(9, 0, tzinfo=UTC)))


@pytest.mark.rule("RG-19")
@pytest.mark.parametrize("method", [None, ""])
def test_missing_or_empty_match_method_defaults_to_human(method: str | None) -> None:
    row = schedule_row()
    row["match_methode"] = method

    normalized = normalize_session(row)

    assert normalized is not None
    assert normalized.match_methode == "HUMAN"


@pytest.mark.rule("RG-19")
def test_mapping_without_match_method_and_domain_default_use_human() -> None:
    normalized = normalize_session(schedule_row())
    direct_value = SessionInput(
        date=date(2026, 11, 17),
        heure_debut=time(9, 0),
        heure_fin=time(10, 0),
        module_id=MODULE_A,
        intitule_source="Droit du numérique",
    )

    assert normalized is not None
    assert normalized.match_methode == "HUMAN"
    assert direct_value.match_methode == "HUMAN"


@pytest.mark.rule("RG-19")
def test_unsupported_match_method_is_rejected() -> None:
    row = schedule_row()
    row["match_methode"] = "AUTOMATIC"

    with pytest.raises(PlanningValidationError, match="match_methode"):
        normalize_session(row)


@pytest.mark.rule("RG-12")
@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("intitule_source", 7, "intitule_source must be text"),
        ("date", "not-a-date", "date must be an ISO date"),
        ("date", datetime(2026, 11, 17), "date must be a date"),
        ("heure_debut", "not-a-time", "heure_debut must be an ISO time"),
        ("heure_fin", "09:00:30", "heure_fin must have minute precision"),
        ("module_id", "not-a-uuid", "module_id must be a UUID"),
        ("match_confiance", True, "match_confiance must be a number"),
        ("match_confiance", "0.8", "match_confiance must be a number"),
        ("match_confiance", 1.1, "match_confiance must be a number"),
        ("match_confiance", float("nan"), "match_confiance must be a number"),
        ("type_seance", "SPECIAL", "type_seance must be REGULIERE"),
        ("statut_suivi", "SIGNE", "statut_suivi is not supported"),
        ("fin_module_annoncee", "true", "fin_module_annoncee must be boolean"),
        ("enseignant_source", "x" * 256, "enseignant_source exceeds 255 characters"),
    ],
)
def test_normalization_rejects_malformed_session_fields(
    field: str,
    value: object,
    message: str,
) -> None:
    row = service_row()
    row[field] = value

    with pytest.raises(PlanningValidationError, match=message):
        normalize_session(row)


@pytest.mark.rule("RG-12")
def test_normalization_rejects_non_mapping_rows_and_invalid_bounds() -> None:
    with pytest.raises(PlanningValidationError, match="Each session must be an object"):
        normalize_session(["not", "a", "row"])

    with pytest.raises(PlanningValidationError, match="bounds must be dates"):
        normalize_sessions(
            [],
            date_debut="2026-11-16",  # type: ignore[arg-type]
            date_fin=date(2026, 11, 22),
        )

    with pytest.raises(PlanningValidationError, match="date_fin cannot precede"):
        normalize_sessions(
            [],
            date_debut=date(2026, 11, 22),
            date_fin=date(2026, 11, 16),
        )


@pytest.mark.rule("RG-12")
@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("intitule_source", 4, "intitule_source must be text"),
        ("intitule_source", "Pause", None),
        ("date", "2026-11-17", "date must be a date"),
        ("heure_debut", "09:00", "Session times must be local wall-clock times"),
        ("heure_fin", time(10, 0, tzinfo=UTC), "Session times must be local wall-clock times"),
        ("heure_debut", time(9, 0, 1), "heure_debut must have minute precision"),
        ("heure_fin", time(10, 0, 1), "heure_fin must have minute precision"),
        ("module_id", str(MODULE_A), "module_id must be a UUID or null"),
        ("enseignant_id", str(TEACHER_A), "enseignant_id must be a UUID or null"),
        ("origine_seance_id", str(TEACHER_A), "origine_seance_id must be a UUID or null"),
        ("match_methode", "", "match_methode is not supported"),
        ("match_confiance", "0.8", "match_confiance must be a number"),
        ("enseignant_source", 4, "enseignant_source must be text"),
        ("type_seance", "SPECIAL", "type_seance must be REGULIERE"),
        ("statut_suivi", "INCONNU", "statut_suivi is not supported"),
        ("fin_module_annoncee", 1, "fin_module_annoncee must be boolean"),
    ],
)
def test_normalization_validates_prebuilt_domain_sessions(
    field: str,
    value: object,
    message: str | None,
) -> None:
    values: dict[str, object] = {
        "date": date(2026, 11, 17),
        "heure_debut": time(9, 0),
        "heure_fin": time(10, 0),
        "module_id": MODULE_A,
        "intitule_source": "Droit du numérique",
    }
    values[field] = value
    session = SessionInput(**values)  # type: ignore[arg-type]

    if message is None:
        assert normalize_session(session) is None
    else:
        with pytest.raises(PlanningValidationError, match=message):
            normalize_session(session)


@pytest.mark.rule("RG-09")
def test_week_validation_rejects_invalid_academic_bounds_and_date_types() -> None:
    with pytest.raises(PlanningValidationError, match="must be dates"):
        validate_week(
            numero_semaine=1,
            date_debut=datetime(2026, 11, 16),  # type: ignore[arg-type]
            date_fin=date(2026, 11, 22),
            academic_start=ACADEMIC_START,
            academic_end=ACADEMIC_END,
        )

    with pytest.raises(PlanningValidationError, match="academic year end"):
        validate_week(
            numero_semaine=1,
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
            academic_start=ACADEMIC_END,
            academic_end=ACADEMIC_START,
        )


@pytest.mark.rule("RG-19")
def test_diff_marks_exact_matches_unchanged_and_touched_rows_excludes_them() -> None:
    original = schedule_row()
    result = diff_sessions([original], [original])

    assert result["inchangees"][0]["avant"] == result["inchangees"][0]["apres"]
    assert touched_old_sessions(result) == ()


@pytest.mark.rule("RG-19")
def test_session_payload_normalizes_pause_mapping_for_diff_consumers() -> None:
    pause = schedule_row(title="Pause déjeuner")

    assert session_payload(pause)["date"] == ""
    assert session_payload(pause)["intitule_source"] == ""


@pytest.mark.rule("RG-09")
def test_week_number_is_explicit_and_not_inferred_from_iso_dates() -> None:
    # The supplied week number 1 is accepted for these dates even though they
    # are not ISO week 1. The contract carries the number and dates explicitly.
    validate_week(
        numero_semaine=1,
        date_debut=date(2026, 11, 16),
        date_fin=date(2026, 11, 22),
        academic_start=ACADEMIC_START,
        academic_end=ACADEMIC_END,
    )
    validate_week(
        numero_semaine=53,
        date_debut=date(2027, 8, 25),
        date_fin=date(2027, 8, 31),
        academic_start=ACADEMIC_START,
        academic_end=ACADEMIC_END,
    )


@pytest.mark.rule("RG-09")
@pytest.mark.parametrize("week_number", [0, 54, True, 1.5])
def test_week_number_rejects_values_outside_the_provisional_range(week_number: object) -> None:
    with pytest.raises(PlanningValidationError):
        validate_week(
            numero_semaine=week_number,  # type: ignore[arg-type]
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
            academic_start=ACADEMIC_START,
            academic_end=ACADEMIC_END,
        )


@pytest.mark.rule("RG-09")
@pytest.mark.parametrize(
    ("date_debut", "date_fin"),
    [
        (date(2026, 11, 20), date(2026, 11, 19)),
        (date(2026, 8, 31), date(2026, 9, 6)),
        (date(2027, 8, 30), date(2027, 9, 1)),
    ],
)
def test_week_bounds_must_be_ordered_and_inside_the_academic_year(
    date_debut: date,
    date_fin: date,
) -> None:
    with pytest.raises(PlanningValidationError):
        validate_week(
            numero_semaine=12,
            date_debut=date_debut,
            date_fin=date_fin,
            academic_start=ACADEMIC_START,
            academic_end=ACADEMIC_END,
        )


@pytest.mark.rule("RG-12")
def test_sessions_must_fall_inside_week_bounds_and_not_overlap() -> None:
    with pytest.raises(PlanningValidationError, match="within the programme bounds"):
        normalize_sessions(
            [schedule_row(day=date(2026, 11, 23))],
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
        )

    with pytest.raises(PlanningValidationError, match="cannot overlap"):
        normalize_sessions(
            [
                schedule_row(start=time(9, 0), end=time(10, 0)),
                schedule_row(start=time(9, 45), end=time(10, 30), module_id=MODULE_B),
            ],
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
        )


@pytest.mark.rule("RG-12")
def test_duplicate_diff_keys_are_rejected_but_adjacent_sessions_are_allowed() -> None:
    same_key = schedule_row()
    duplicate = dict(same_key)
    with pytest.raises(PlanningValidationError, match="duplicate session diff keys"):
        normalize_sessions(
            [same_key, duplicate],
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
        )

    normalized = normalize_sessions(
        [
            schedule_row(start=time(10, 0), end=time(11, 0), module_id=MODULE_B),
            schedule_row(start=time(9, 0), end=time(10, 0)),
        ],
        date_debut=date(2026, 11, 16),
        date_fin=date(2026, 11, 22),
    )
    assert [item.heure_debut for item in normalized] == [time(9, 0), time(10, 0)]


@pytest.mark.rule("RG-19")
def test_diff_reports_added_and_removed_sessions_deterministically() -> None:
    removed = schedule_row()
    added = schedule_row(start=time(10, 0), end=time(11, 0), module_id=MODULE_B)

    result = diff_sessions([removed], [added])

    assert result["supprimees"] == [
        {
            "date": "2026-11-17",
            "heure_debut": "09:00",
            "heure_fin": "10:00",
            "module_id": str(MODULE_A),
            "enseignant_id": str(TEACHER_A),
            "enseignant_source": "",
            "intitule_source": "Droit du numérique",
        }
    ]
    assert result["ajoutees"][0]["module_id"] == str(MODULE_B)
    assert result["modifiees"] == []


@pytest.mark.rule("RG-19")
@pytest.mark.parametrize(
    ("updated", "expected_change"),
    [
        (schedule_row(day=date(2026, 11, 18)), "CHANGEMENT_JOUR"),
        (schedule_row(start=time(10, 0), end=time(11, 0)), "CHANGEMENT_HORAIRE"),
        (schedule_row(module_id=MODULE_B), "CHANGEMENT_MODULE"),
        (schedule_row(teacher_id=TEACHER_B), "CHANGEMENT_ENSEIGNANT"),
    ],
)
def test_diff_classifies_declared_schedule_changes(
    updated: dict[str, object],
    expected_change: str,
) -> None:
    result = diff_sessions([schedule_row()], [updated])

    assert result["ajoutees"] == []
    assert result["supprimees"] == []
    assert result["modifiees"][0]["type"] == [expected_change]


@pytest.mark.rule("RG-19")
def test_diff_key_uses_day_times_and_module_but_not_teacher() -> None:
    original = schedule_row()
    same_key = schedule_row(teacher_id=TEACHER_B)

    assert session_diff_key(original) == session_diff_key(same_key)


@pytest.mark.rule("RG-19")
def test_diff_result_is_independent_of_input_order() -> None:
    old_rows = [
        schedule_row(start=time(11, 0), end=time(12, 0), module_id=MODULE_B),
        schedule_row(start=time(9, 0), end=time(10, 0)),
    ]
    new_rows = [
        schedule_row(start=time(12, 0), end=time(13, 0), module_id=MODULE_B),
        schedule_row(start=time(10, 0), end=time(11, 0)),
    ]

    assert diff_sessions(old_rows, new_rows) == diff_sessions(
        list(reversed(old_rows)), list(reversed(new_rows))
    )


@pytest.mark.rule("RG-12")
def test_normalization_keeps_exact_duration_on_half_open_adjacent_slots() -> None:
    first = SessionInput(
        date=date(2026, 11, 17),
        heure_debut=time(9, 0),
        heure_fin=time(10, 30),
        module_id=MODULE_A,
        intitule_source="Cours A",
    )
    second = SessionInput(
        date=date(2026, 11, 17),
        heure_debut=time(10, 30),
        heure_fin=time(12, 0),
        module_id=MODULE_B,
        intitule_source="Cours B",
    )

    assert normalize_sessions(
        [first, second],
        date_debut=date(2026, 11, 16),
        date_fin=date(2026, 11, 22),
    ) == (first, second)


def make_user(
    email: str,
    role: str = Utilisateur.Role.ADMIN_PLATEFORME,
) -> Utilisateur:
    return Utilisateur.objects.create_user(
        email=email,
        password="Correct-Horse-29!",
        nom="Compte EP-4 test",
        role=role,
    )


def make_class(suffix: str, *, active: bool = True) -> Classe:
    institution = Institution.unscoped.create(nom=f"Institution {suffix}")
    filiere = Filiere.unscoped.create(institution=institution, nom=f"Filière {suffix}")
    year = AnneeAcademique.unscoped.create(
        libelle=f"ep4-{uuid.uuid4().hex[:12]}",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
    )
    return Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L3,
        promotion="2026-2027",
        nom=f"Groupe {suffix}",
        annee_academique=year,
        est_active=active,
        active_depuis=YEAR_START if active else None,
    )


def make_director_for_class(classe: Classe, suffix: str) -> Utilisateur:
    director = make_user(f"director-{suffix}@example.test", Utilisateur.Role.DIRECTEUR)
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=classe.filiere_id,
        date_debut=date(2000, 1, 1),
    )
    return director


def make_delegate_for_class(classe: Classe, suffix: str) -> Utilisateur:
    delegate = make_user(f"delegate-{suffix}@example.test", Utilisateur.Role.DELEGUE)
    Affectation.unscoped.create(
        utilisateur=delegate,
        role=Affectation.Role.DELEGUE,
        classe=classe,
        date_debut=date(2000, 1, 1),
    )
    return delegate


def prepare_version(
    actor: Utilisateur,
    classe: Classe,
    sessions: list[dict[str, object]],
    *,
    week: int = 12,
    week_start: date = date(2026, 11, 16),
    week_end: date = date(2026, 11, 22),
    source_document_id: UUID | None = None,
    declared_session_checker=None,
) -> ProgrammationVersion:
    return prepare_programmation_version(
        actor=actor,
        classe_id=classe.pk,
        annee_academique_id=classe.annee_academique_id,
        numero_semaine=week,
        date_debut=week_start,
        date_fin=week_end,
        sessions=sessions,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
        source_document_id=source_document_id,
        declared_session_checker=declared_session_checker,
    )


def confirm_version(actor: Utilisateur, version: ProgrammationVersion) -> ProgrammationVersion:
    return confirm_programmation_version(
        actor=actor,
        programmation_id=version.programmation_id,
        version_id=version.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
    )


def version_occurrences(version: ProgrammationVersion):
    """Use an explicit unscoped manager only for fixture assertions."""
    return SeanceVersion.unscoped.filter(version=version).order_by("date", "heure_debut", "id")


def planning_rest_framework_rates(**rates: str) -> dict[str, object]:
    configuration = dict(settings.REST_FRAMEWORK)
    throttle_rates = dict(configuration["DEFAULT_THROTTLE_RATES"])
    throttle_rates.update(rates)
    configuration["DEFAULT_THROTTLE_RATES"] = throttle_rates
    return configuration


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-05")
def test_inactive_class_cannot_receive_a_programme() -> None:
    actor = make_user("inactive-class-admin@example.test")
    classe = make_class("inactive", active=False)

    with pytest.raises(PlanningValidationError, match="CLASS_NOT_ACTIVE"):
        prepare_version(actor, classe, [service_row()])

    assert not ProgrammationHebdo.unscoped.filter(classe=classe).exists()


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-02")
def test_planning_service_rejects_inactive_or_unassigned_actor_and_missing_request_id() -> None:
    classe = make_class("actor-guard")
    inactive = make_user("inactive-planning-actor@example.test")
    inactive.est_actif = False
    inactive.save(update_fields=("est_actif",))
    unassigned_director = make_user(
        "unassigned-planning-director@example.test", Utilisateur.Role.DIRECTEUR
    )
    assigned_admin = make_user("empty-request-admin@example.test")

    with pytest.raises(PolicyViolation, match="active actor"):
        prepare_version(inactive, classe, [service_row()])
    with pytest.raises(PolicyViolation, match="active assignment"):
        prepare_version(unassigned_director, classe, [service_row()])
    with pytest.raises(PlanningValidationError, match="request_id is required"):
        prepare_programmation_version(
            actor=assigned_admin,
            classe_id=classe.pk,
            annee_academique_id=classe.annee_academique_id,
            numero_semaine=12,
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
            sessions=[service_row()],
            request_id="   ",
            ip=None,
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-12")
def test_prepare_rejects_invalid_document_teacher_module_and_origin_references() -> None:
    actor = make_user("invalid-references-admin@example.test")
    classe = make_class("invalid-references")

    with pytest.raises(PlanningValidationError, match="source_document_id"):
        prepare_programmation_version(
            actor=actor,
            classe_id=classe.pk,
            annee_academique_id=classe.annee_academique_id,
            numero_semaine=12,
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
            sessions=[service_row()],
            request_id=REQUEST_ID,
            ip=None,
            source_document_id="not-a-uuid",  # type: ignore[arg-type]
        )

    for reference_field in ("enseignant_id", "module_id", "origine_seance_id"):
        invalid_row = service_row()
        invalid_row[reference_field] = uuid.uuid4()
        with pytest.raises(PlanningValidationError):
            prepare_version(actor, classe, [invalid_row])


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-19")
def test_prepare_rejects_reused_document_with_changed_payload_and_pending_revision() -> None:
    actor = make_user("revision-collision-admin@example.test")
    classe = make_class("revision-collision")
    source_document_id = uuid.uuid4()
    prepare_version(actor, classe, [service_row()], source_document_id=source_document_id)

    with pytest.raises(PlanningConflict, match="different content"):
        prepare_version(
            actor,
            classe,
            [service_row(day=date(2026, 11, 18))],
            source_document_id=source_document_id,
        )

    with pytest.raises(PlanningConflict, match="already awaiting confirmation"):
        prepare_version(actor, classe, [service_row(day=date(2026, 11, 19))])


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-09")
def test_prepare_rejects_changed_week_bounds_for_an_existing_week_key() -> None:
    actor = make_user("week-bounds-conflict-admin@example.test")
    classe = make_class("week-bounds-conflict")
    prepare_version(actor, classe, [service_row()])

    with pytest.raises(PlanningConflict, match="bounds cannot change"):
        prepare_version(
            actor,
            classe,
            [service_row(day=date(2026, 11, 18))],
            week_start=date(2026, 11, 17),
            week_end=date(2026, 11, 23),
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-09")
def test_prepare_normalizes_invalid_date_inputs_and_structured_iterable_errors() -> None:
    actor = make_user("invalid-date-admin@example.test")
    classe = make_class("invalid-date")
    base = {
        "actor": actor,
        "classe_id": classe.pk,
        "annee_academique_id": classe.annee_academique_id,
        "numero_semaine": 12,
        "date_debut": date(2026, 11, 16),
        "date_fin": date(2026, 11, 22),
        "sessions": [service_row()],
        "request_id": REQUEST_ID,
        "ip": None,
    }

    with pytest.raises(PlanningValidationError, match="date_debut must be an ISO date"):
        prepare_programmation_version(**(base | {"date_debut": "bad-date"}))
    with pytest.raises(PlanningValidationError, match="date_debut must be a date"):
        prepare_programmation_version(**(base | {"date_debut": 17}))

    def broken_rows():
        raise TypeError("broken structured iterator")
        yield service_row()

    with pytest.raises(PlanningValidationError, match="structured programme is invalid"):
        prepare_programmation_version(**(base | {"sessions": broken_rows()}))


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-19")
def test_revision_reuses_session_identity_when_diff_key_is_unchanged() -> None:
    actor = make_user("identity-reuse-admin@example.test")
    classe = make_class("identity-reuse")
    official = confirm_version(actor, prepare_version(actor, classe, [service_row()]))
    old_occurrence = version_occurrences(official).get()

    revision = prepare_version(
        actor,
        classe,
        [service_row(title="Droit numérique")],
    )
    new_occurrence = version_occurrences(revision).get()

    assert revision.statut == ProgrammationVersion.Statut.BROUILLON
    assert new_occurrence.seance_id == old_occurrence.seance_id


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_checker_protocol_and_unavailable_checker_fail_closed() -> None:
    class NoDeclarationChecker:
        def has_signed_declaration(self, session_id: UUID) -> bool:
            assert isinstance(session_id, UUID)
            return False

    class UnavailableChecker:
        def has_signed_declaration(self, session_id: UUID) -> bool:
            del session_id
            raise RuntimeError("EP-5 unavailable")

    for suffix, checker, expected_status in (
        ("protocol", NoDeclarationChecker(), ProgrammationVersion.Statut.BROUILLON),
        ("unavailable", UnavailableChecker(), ProgrammationVersion.Statut.A_VALIDER),
        ("invalid", lambda _session_id: 1, ProgrammationVersion.Statut.A_VALIDER),
    ):
        actor = make_user(f"checker-{suffix}-admin@example.test")
        classe = make_class(f"checker-{suffix}")
        confirm_version(actor, prepare_version(actor, classe, [service_row()]))

        revision = prepare_version(
            actor,
            classe,
            [service_row(day=date(2026, 11, 18))],
            declared_session_checker=checker,
        )

        assert revision.statut == expected_status


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_revision_prepare_fails_if_a_touched_session_identity_cannot_be_locked() -> None:
    actor = make_user("missing-lock-admin@example.test")
    classe = make_class("missing-lock")
    confirm_version(actor, prepare_version(actor, classe, [service_row()]))

    with (
        patch("apps.planning.services.lock_seance_identities", return_value=()),
        pytest.raises(PlanningConflict, match="could not be locked"),
    ):
        prepare_version(
            actor,
            classe,
            [service_row(day=date(2026, 11, 18))],
            declared_session_checker=lambda _session_id: False,
        )


@pytest.mark.rule("RG-21")
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"ids": None}, "record is invalid"),
        ({"ids": "not-list"}, "record is invalid"),
        ({"ids": ["not-a-uuid"]}, "record is invalid"),
    ],
)
def test_revision_occurrence_id_lists_are_validated(
    payload: dict[str, object], message: str
) -> None:
    with pytest.raises(PlanningConflict, match=message):
        _diff_uuid_list(payload, "ids")


@pytest.mark.rule("RG-21")
def test_revision_occurrence_id_lists_reject_duplicate_identities() -> None:
    duplicate = str(uuid.uuid4())

    with pytest.raises(PlanningConflict, match="contains duplicates"):
        _diff_uuid_list({"ids": [duplicate, duplicate]}, "ids")


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-09")
def test_identical_prepare_replay_is_idempotent_and_week_key_is_unique() -> None:
    actor = make_user("idempotent-admin@example.test")
    classe = make_class("idempotent")
    source_id = UUID("00000000-0000-4000-8000-000000000321")

    first = prepare_version(actor, classe, [service_row()], source_document_id=source_id)
    replay = prepare_version(actor, classe, [service_row()], source_document_id=source_id)

    assert replay.pk == first.pk
    assert ProgrammationHebdo.unscoped.filter(classe=classe).count() == 1
    assert ProgrammationVersion.unscoped.filter(programmation=first.programmation).count() == 1

    with pytest.raises(IntegrityError), transaction.atomic():
        ProgrammationHebdo.unscoped.create(
            classe=classe,
            annee_academique_id=classe.annee_academique_id,
            numero_semaine=12,
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 22),
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-10")
def test_only_explicit_confirmation_makes_first_version_official() -> None:
    actor = make_user("confirmation-admin@example.test")
    classe = make_class("confirm")
    draft = prepare_version(actor, classe, [service_row()])

    assert draft.statut == ProgrammationVersion.Statut.BROUILLON
    assert draft.programmation.version_courante_id is None

    official = confirm_version(actor, draft)

    assert official.statut == ProgrammationVersion.Statut.OFFICIELLE
    current_programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    assert current_programming.version_courante_id == official.pk
    assert AuditLog.objects.filter(
        action="PROGRAMMATION_VERSION_OFFICIELLE", entity_id=official.pk
    ).exists()
    audit_count = AuditLog.objects.count()
    replay = confirm_version(actor, official)
    assert replay.pk == official.pk
    assert replay.statut == ProgrammationVersion.Statut.OFFICIELLE
    assert AuditLog.objects.count() == audit_count


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-09")
def test_database_allows_only_one_official_version_for_a_programme() -> None:
    actor = make_user("unique-official-admin@example.test")
    classe = make_class("official-constraint")
    first = prepare_version(actor, classe, [service_row()])
    confirm_version(actor, first)

    candidate = ProgrammationVersion.unscoped.create(
        programmation_id=first.programmation_id,
        numero_version=first.numero_version + 1,
        statut=ProgrammationVersion.Statut.BROUILLON,
        cree_par=actor,
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        ProgrammationVersion.unscoped.filter(pk=candidate.pk).update(
            statut=ProgrammationVersion.Statut.OFFICIELLE,
            valide_par=actor,
            valide_le=timezone.now(),
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-10")
def test_database_rejects_direct_official_version_insert() -> None:
    actor = make_user("direct-official-admin@example.test")
    classe = make_class("direct-official")
    draft = prepare_version(actor, classe, [service_row()])

    with pytest.raises(DatabaseError), transaction.atomic():
        ProgrammationVersion.unscoped.create(
            programmation_id=draft.programmation_id,
            numero_version=draft.numero_version + 1,
            statut=ProgrammationVersion.Statut.OFFICIELLE,
            cree_par=actor,
            valide_par=actor,
            valide_le=timezone.now(),
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-12")
def test_database_rejects_duration_that_does_not_match_session_times() -> None:
    actor = make_user("duration-guard-admin@example.test")
    classe = make_class("duration-guard")
    version = prepare_version(actor, classe, [service_row()])
    identity = Seance.unscoped.create(classe=classe)

    with pytest.raises(DatabaseError), transaction.atomic():
        SeanceVersion.unscoped.create(
            version=version,
            seance=identity,
            date=date(2026, 11, 17),
            heure_debut=time(11, 0),
            heure_fin=time(12, 0),
            duree_minutes=59,
            intitule_source="Durée incohérente",
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-20")
def test_unknown_declaration_state_holds_revision_for_director_and_keeps_conflict() -> None:
    admin = make_user("revision-admin@example.test")
    classe = make_class("revision")
    director = make_director_for_class(classe, "revision")
    first = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    old_occurrence = version_occurrences(first).get()

    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
    )

    old_occurrence.refresh_from_db()
    assert revision.statut == ProgrammationVersion.Statut.A_VALIDER
    assert old_occurrence.conflit_revision is False
    assert version_occurrences(revision).get().seance_id != old_occurrence.seance_id

    with pytest.raises(PolicyViolation):
        validate_programmation_revision(
            actor=admin,
            programmation_id=revision.programmation_id,
            version_id=revision.pk,
            request_id=REQUEST_ID,
            ip="192.0.2.10",
        )

    published = validate_programmation_revision(
        actor=director,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
    )

    first.refresh_from_db()
    old_occurrence.refresh_from_db()
    assert published.statut == ProgrammationVersion.Statut.OFFICIELLE
    assert first.statut == ProgrammationVersion.Statut.REMPLACEE
    assert old_occurrence.conflit_revision is True
    assert AuditLog.objects.filter(
        action="PROGRAMMATION_REVISION_VALIDEE", entity_id=revision.pk
    ).exists()
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS seance_version_historical_conflict_guard IMMEDIATE")


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-20")
def test_checker_false_does_not_mark_conflict_or_require_director() -> None:
    admin = make_user("revision-no-signature-admin@example.test")
    classe = make_class("revision-no-signature")
    first = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    old_occurrence = version_occurrences(first).get()

    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: False,
    )

    old_occurrence.refresh_from_db()
    assert revision.statut == ProgrammationVersion.Statut.BROUILLON
    assert old_occurrence.conflit_revision is False


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_confirmation_rechecks_unknown_declaration_state_and_stays_pending() -> None:
    admin = make_user("revision-confirm-unknown-admin@example.test")
    classe = make_class("revision-confirm-unknown")
    official = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    old_occurrence = version_occurrences(official).get()
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: False,
    )

    result = confirm_programmation_version(
        actor=admin,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
    )

    audit_count = AuditLog.objects.count()

    def unexpected_checker(_session_id):
        raise AssertionError("an A_VALIDER retry must not repeat declaration checks")

    retry = confirm_programmation_version(
        actor=admin,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
        declared_session_checker=unexpected_checker,
    )

    current_programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    old_occurrence.refresh_from_db()
    assert result.statut == ProgrammationVersion.Statut.A_VALIDER
    assert retry.pk == result.pk
    assert AuditLog.objects.count() == audit_count
    assert current_programming.version_courante_id == official.pk
    assert old_occurrence.conflit_revision is False


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_confirmation_rejects_a_draft_whose_base_version_changed() -> None:
    actor = make_user("stale-base-admin@example.test")
    classe = make_class("stale-base")
    official = confirm_version(actor, prepare_version(actor, classe, [service_row()]))
    revision = prepare_version(
        actor,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: False,
    )
    programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    programming.version_courante = None
    programming.save(update_fields=("version_courante", "updated_at"))

    with pytest.raises(PlanningConflict, match="changed after this draft"):
        confirm_programmation_version(
            actor=actor,
            programmation_id=revision.programmation_id,
            version_id=revision.pk,
            request_id=REQUEST_ID,
            ip=None,
            declared_session_checker=lambda _session_id: False,
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-05")
def test_confirmation_rejects_class_deactivated_after_draft_creation() -> None:
    actor = make_user("deactivated-confirm-admin@example.test")
    classe = make_class("deactivated-confirm")
    draft = prepare_version(actor, classe, [service_row()])
    classe.est_active = False
    classe.save(update_fields=("est_active", "updated_at"))

    with pytest.raises(PlanningValidationError, match="CLASS_NOT_ACTIVE"):
        confirm_programmation_version(
            actor=actor,
            programmation_id=draft.programmation_id,
            version_id=draft.pk,
            request_id=REQUEST_ID,
            ip=None,
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_director_revision_validation_publishes_clear_revision_and_is_idempotent() -> None:
    admin = make_user("clear-director-revision-admin@example.test")
    classe = make_class("clear-director-revision")
    director = make_director_for_class(classe, "clear-director-revision")
    old_version = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    old_occurrence = version_occurrences(old_version).get()
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
    )

    published = validate_programmation_revision(
        actor=director,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip=None,
        declared_session_checker=lambda _session_id: False,
    )
    audit_count = AuditLog.objects.count()
    replay = validate_programmation_revision(
        actor=director,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip=None,
    )
    old_occurrence.refresh_from_db()

    assert published.statut == ProgrammationVersion.Statut.OFFICIELLE
    assert replay.pk == published.pk
    assert AuditLog.objects.count() == audit_count
    assert old_occurrence.conflit_revision is False


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_director_cannot_validate_a_first_version_or_an_unchanged_draft() -> None:
    admin = make_user("invalid-director-validation-admin@example.test")
    classe = make_class("invalid-director-validation")
    director = make_director_for_class(classe, "invalid-director-validation")
    first_draft = prepare_version(admin, classe, [service_row()])
    first_draft.statut = ProgrammationVersion.Statut.A_VALIDER
    first_draft.save(update_fields=("statut", "updated_at"))

    with pytest.raises(PlanningConflict, match="replace an official version"):
        validate_programmation_revision(
            actor=director,
            programmation_id=first_draft.programmation_id,
            version_id=first_draft.pk,
            request_id=REQUEST_ID,
            ip=None,
        )

    # A fresh class keeps the first pending version isolated; a synthetic
    # director-review state with no touched sessions is rejected explicitly.
    other_class = make_class("empty-review")
    official = confirm_version(admin, prepare_version(admin, other_class, [service_row()]))
    unchanged_draft = prepare_version(
        admin,
        other_class,
        [service_row(title="Droit du numérique (source mise à jour)")],
    )
    unchanged_draft.statut = ProgrammationVersion.Statut.A_VALIDER
    unchanged_draft.save(update_fields=("statut", "updated_at"))
    director_assignment = Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        filiere_id=other_class.filiere_id,
        date_debut=date(2000, 1, 1),
    )
    del director_assignment

    with pytest.raises(PlanningConflict, match="conflict record is invalid"):
        validate_programmation_revision(
            actor=director,
            programmation_id=unchanged_draft.programmation_id,
            version_id=unchanged_draft.pk,
            request_id=REQUEST_ID,
            ip=None,
        )
    assert official.statut == ProgrammationVersion.Statut.OFFICIELLE


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_confirmation_rechecks_a_signature_that_appeared_after_prepare() -> None:
    admin = make_user("revision-confirm-signed-admin@example.test")
    classe = make_class("revision-confirm-signed")
    official = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: False,
    )

    result = confirm_programmation_version(
        actor=admin,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
        declared_session_checker=lambda _session_id: True,
    )

    current_programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    assert result.statut == ProgrammationVersion.Statut.A_VALIDER
    assert current_programming.version_courante_id == official.pk


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-21")
def test_confirmation_with_no_signed_declarations_publishes_the_locked_revision() -> None:
    admin = make_user("revision-confirm-clear-admin@example.test")
    classe = make_class("revision-confirm-clear")
    official = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: False,
    )

    locked_queries = []

    def capture_lock(scope, session_ids):
        query = lock_seance_identities(scope, session_ids)
        locked_queries.append(query)
        return query

    def no_signature(_session_id):
        assert connection.in_atomic_block
        assert len(locked_queries) == 1
        assert locked_queries[0]._result_cache is not None
        return False

    with patch("apps.planning.services.lock_seance_identities", side_effect=capture_lock):
        result = confirm_programmation_version(
            actor=admin,
            programmation_id=revision.programmation_id,
            version_id=revision.pk,
            request_id=REQUEST_ID,
            ip="192.0.2.10",
            declared_session_checker=no_signature,
        )

    current_programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    official.refresh_from_db()
    assert result.statut == ProgrammationVersion.Statut.OFFICIELLE
    assert len(locked_queries) == 1
    assert locked_queries[0].query.select_for_update is True
    assert current_programming.version_courante_id == revision.pk
    assert official.statut == ProgrammationVersion.Statut.REMPLACEE


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-20")
def test_database_rejects_overlapping_occurrences_within_one_version() -> None:
    actor = make_user("overlap-admin@example.test")
    classe = make_class("overlap")
    version = confirm_version(actor, prepare_version(actor, classe, [service_row()]))
    first_occurrence = version_occurrences(version).get()
    identity = Seance.unscoped.create(classe=classe)

    with pytest.raises(IntegrityError), transaction.atomic():
        SeanceVersion.unscoped.create(
            version=version,
            seance=identity,
            date=first_occurrence.date,
            heure_debut=time(9, 30),
            heure_fin=time(10, 30),
            duree_minutes=60,
            intitule_source="Cours chevauchant",
        )


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-20")
def test_snapshot_trigger_blocks_edits_and_deletes_but_allows_tracking_status() -> None:
    actor = make_user("snapshot-guard-admin@example.test")
    classe = make_class("snapshot-guard")
    version = confirm_version(actor, prepare_version(actor, classe, [service_row()]))
    occurrence = version_occurrences(version).get()

    with pytest.raises(DatabaseError), transaction.atomic():
        SeanceVersion.unscoped.filter(pk=occurrence.pk).update(intitule_source="Contenu altéré")

    with pytest.raises(DatabaseError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM seance_version WHERE id = %s", [str(occurrence.pk)])

    with pytest.raises(DatabaseError), transaction.atomic():
        ProgrammationVersion.unscoped.filter(pk=version.pk).update(motif_revision="altéré")

    with pytest.raises(DatabaseError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM programmation_version WHERE id = %s", [str(version.pk)])

    assert SeanceVersion.unscoped.filter(pk=occurrence.pk).update(statut_suivi="EFFECTUE") == 1
    occurrence.refresh_from_db()
    assert occurrence.statut_suivi == SeanceVersion.StatutSuivi.EFFECTUE

    with pytest.raises(DatabaseError):
        with transaction.atomic():
            SeanceVersion.unscoped.filter(pk=occurrence.pk).update(conflit_revision=True)
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS seance_version_historical_conflict_guard IMMEDIATE")

    occurrence.refresh_from_db()
    assert occurrence.conflit_revision is False


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-19")
@override_settings(CACHES=TEST_CACHE)
def test_reading_version_history_does_not_change_occurrences_or_audit() -> None:
    cache.clear()
    actor = make_user("history-admin@example.test")
    classe = make_class("history")
    version = confirm_version(actor, prepare_version(actor, classe, [service_row()]))
    occurrence = version_occurrences(version).get()
    before = (occurrence.conflit_revision, occurrence.updated_at)
    audit_count = AuditLog.objects.count()
    client = APIClient()
    client.force_authenticate(actor)

    response = client.get(f"/api/v1/programmations/{version.programmation_id}/versions/")

    assert response.status_code == 200
    occurrence.refresh_from_db()
    assert (occurrence.conflit_revision, occurrence.updated_at) == before
    assert AuditLog.objects.count() == audit_count


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-38")
def test_programme_creation_and_audit_roll_back_together() -> None:
    actor = make_user("planning-atomic-admin@example.test")
    classe = make_class("atomic")

    with (
        patch("apps.planning.services.write_audit_entry", side_effect=RuntimeError("audit down")),
        pytest.raises(RuntimeError, match="audit down"),
    ):
        prepare_version(actor, classe, [service_row()])

    assert not ProgrammationHebdo.unscoped.filter(classe=classe).exists()
    assert not ProgrammationVersion.unscoped.filter(programmation__classe=classe).exists()
    assert not AuditLog.objects.filter(entity="programmation_hebdo").exists()


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-38")
def test_audit_log_trigger_rejects_truncate() -> None:
    with pytest.raises(DatabaseError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE TABLE audit_log")


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-02")
@pytest.mark.rule("RG-04")
@override_settings(CACHES=TEST_CACHE)
def test_planning_routes_filter_lists_and_hide_cross_scope_objects() -> None:
    cache.clear()
    admin = make_user("planning-api-admin@example.test")
    class_a = make_class("api-a")
    class_b = make_class("api-b")
    delegate_a = make_delegate_for_class(class_a, "api-a")
    director_a = make_director_for_class(class_a, "api-a")

    version_a = confirm_version(admin, prepare_version(admin, class_a, [service_row()]))
    revision_a = prepare_version(
        admin,
        class_a,
        [service_row(day=date(2026, 11, 18))],
    )
    version_b = confirm_version(admin, prepare_version(admin, class_b, [service_row()]))
    revision_b = prepare_version(
        admin,
        class_b,
        [service_row(day=date(2026, 11, 18))],
    )

    client = APIClient()
    client.force_authenticate(delegate_a)

    listed = client.get("/api/v1/programmations/")
    assert listed.status_code == 200
    assert {item["id"] for item in listed.data} == {str(version_a.programmation_id)}

    own_diff = client.get(
        f"/api/v1/programmations/{version_a.programmation_id}/diff/",
        {"a": str(version_a.pk), "b": str(revision_a.pk)},
    )
    assert own_diff.status_code == 200
    assert len(own_diff.data["ajoutees"]) == 1
    assert len(own_diff.data["supprimees"]) == 1

    other_versions = client.get(f"/api/v1/programmations/{version_b.programmation_id}/versions/")
    assert other_versions.status_code == 404

    other_diff = client.get(
        f"/api/v1/programmations/{version_b.programmation_id}/diff/",
        {"a": str(version_b.pk), "b": str(revision_b.pk)},
    )
    assert other_diff.status_code == 404

    other_sessions = client.get("/api/v1/seances/", {"classe": str(class_b.pk)})
    assert other_sessions.status_code == 200
    assert other_sessions.data == []

    other_day = client.get(f"/api/v1/classes/{class_b.pk}/jour/2026-11-17/")
    assert other_day.status_code == 404

    client.force_authenticate(admin)
    cross_programme_diff = client.get(
        f"/api/v1/programmations/{version_a.programmation_id}/diff/",
        {"a": str(version_a.pk), "b": str(version_b.pk)},
    )
    assert cross_programme_diff.status_code == 404

    client.force_authenticate(delegate_a)
    own_day = client.get(f"/api/v1/classes/{class_a.pk}/jour/2026-11-17/")
    assert own_day.status_code == 200
    assert len(own_day.data) == 1

    unsupported_role = make_user("unsupported-planning-role@example.test", "OBSERVATEUR")
    client.force_authenticate(unsupported_role)
    forbidden_read_routes = [
        client.get("/api/v1/programmations/"),
        client.get(f"/api/v1/programmations/{version_a.programmation_id}/versions/"),
        client.get(
            f"/api/v1/programmations/{version_a.programmation_id}/diff/",
            {"a": str(version_a.pk), "b": str(revision_a.pk)},
        ),
        client.get("/api/v1/seances/"),
    ]
    assert [response.status_code for response in forbidden_read_routes] == [403, 403, 403, 403]

    client.force_authenticate(director_a)
    forbidden_day = client.get(f"/api/v1/classes/{class_a.pk}/jour/2026-11-17/")
    assert forbidden_day.status_code == 403

    cross_scope_validate = client.post(
        f"/api/v1/programmations/{revision_b.programmation_id}/versions/{revision_b.pk}/validate/",
        {},
        format="json",
    )
    assert cross_scope_validate.status_code == 404

    client.force_authenticate(delegate_a)
    forbidden_validate = client.post(
        f"/api/v1/programmations/{revision_a.programmation_id}/versions/{revision_a.pk}/validate/",
        {},
        format="json",
    )
    assert forbidden_validate.status_code == 403


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("RG-02")
@override_settings(CACHES=TEST_CACHE)
def test_planning_throttles_enforce_user_ip_and_validation_scopes() -> None:
    class_a = make_class("throttle-a")
    class_b = make_class("throttle-b")
    delegate_a = make_delegate_for_class(class_a, "throttle-a")
    delegate_b = make_delegate_for_class(class_b, "throttle-b")

    user_limited_settings = planning_rest_framework_rates(
        planning_read="1/hour",
        planning_ip="100/hour",
    )
    with (
        override_settings(REST_FRAMEWORK=user_limited_settings),
        patch.object(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            user_limited_settings["DEFAULT_THROTTLE_RATES"],
        ),
    ):
        cache.clear()
        client = APIClient()
        client.force_authenticate(delegate_a)
        assert client.get("/api/v1/programmations/").status_code == 200
        assert client.get("/api/v1/programmations/").status_code == 429

    ip_limited_settings = planning_rest_framework_rates(
        planning_read="100/hour",
        planning_ip="1/hour",
    )
    with (
        override_settings(REST_FRAMEWORK=ip_limited_settings),
        patch.object(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            ip_limited_settings["DEFAULT_THROTTLE_RATES"],
        ),
    ):
        cache.clear()
        client_a = APIClient()
        client_a.force_authenticate(delegate_a)
        client_b = APIClient()
        client_b.force_authenticate(delegate_b)
        assert client_a.get("/api/v1/programmations/").status_code == 200
        assert client_b.get("/api/v1/programmations/").status_code == 429

    admin = make_user("throttle-validation-admin@example.test")
    classe = make_class("throttle-validation")
    director = make_director_for_class(classe, "throttle-validation")
    confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
    )
    validation_limited_settings = planning_rest_framework_rates(
        planning_read="100/hour",
        planning_validate="1/hour",
        planning_ip="100/hour",
    )
    with (
        override_settings(REST_FRAMEWORK=validation_limited_settings),
        patch.object(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            validation_limited_settings["DEFAULT_THROTTLE_RATES"],
        ),
    ):
        cache.clear()
        client = APIClient()
        client.force_authenticate(director)
        path = (
            f"/api/v1/programmations/{revision.programmation_id}/versions/{revision.pk}/validate/"
        )
        assert client.post(path, {}, format="json").status_code == 200
        assert client.post(path, {}, format="json").status_code == 429


@pytest.mark.django_db
@pytest.mark.integration
@pytest.mark.rule("EP4-Q2")
def test_director_lists_and_resolves_revision_conflict_with_audit_and_delegate_alert() -> None:
    admin = make_user("conflict-resolution-admin@example.test")
    classe = make_class("conflict-resolution")
    director = make_director_for_class(classe, "conflict-resolution")
    delegate = make_delegate_for_class(classe, "conflict-resolution")
    official = confirm_version(admin, prepare_version(admin, classe, [service_row()]))
    old_occurrence = version_occurrences(official).get()
    revision = prepare_version(
        admin,
        classe,
        [service_row(day=date(2026, 11, 18))],
        declared_session_checker=lambda _session_id: True,
    )
    assert revision.statut == ProgrammationVersion.Statut.A_VALIDER

    published = validate_programmation_revision(
        actor=director,
        programmation_id=revision.programmation_id,
        version_id=revision.pk,
        request_id=REQUEST_ID,
        ip="192.0.2.10",
        declared_session_checker=lambda _session_id: True,
    )
    assert published.statut == ProgrammationVersion.Statut.OFFICIELLE
    old_occurrence.refresh_from_db()
    assert old_occurrence.conflit_revision is True

    with pytest.raises(DatabaseError), transaction.atomic():
        SeanceVersion.unscoped.filter(pk=old_occurrence.pk).update(conflit_revision=False)

    client = APIClient()
    client.force_authenticate(director)
    conflicts = client.get(f"/api/v1/classes/{classe.pk}/conflits-revision/")
    assert conflicts.status_code == 200
    assert [row["id"] for row in conflicts.data] == [str(old_occurrence.pk)]

    response = client.post(
        f"/api/v1/seances/{old_occurrence.seance_id}/resoudre-conflit-revision/",
        {},
        format="json",
    )
    assert response.status_code == 200
    assert response.data["count"] == 1
    old_occurrence.refresh_from_db()
    assert old_occurrence.conflit_revision is False
    assert AuditLog.objects.filter(
        action="PROGRAMMATION_CONFLIT_RESOLU",
        entity="seance_version",
        entity_id=old_occurrence.pk,
        actor_id=director.pk,
    ).exists()
    assert AuditLog.objects.filter(
        action="PROGRAMMATION_CONFLIT_RESOLUTION_CLOTUREE",
        entity_id=old_occurrence.seance_id,
        actor_id=director.pk,
    ).exists()
    assert Alerte.unscoped.filter(
        destinataire=delegate,
        type=Alerte.Type.CONFLIT_REVISION_RESOLU,
        seance_id=old_occurrence.seance_id,
    ).exists()

    retry = client.post(
        f"/api/v1/seances/{old_occurrence.seance_id}/resoudre-conflit-revision/",
        {},
        format="json",
    )
    assert retry.status_code == 200
    assert retry.data["count"] == 0
