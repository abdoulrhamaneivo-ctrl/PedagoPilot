from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from django.http import Http404
from django.test import override_settings

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope
from apps.imports import services
from apps.imports.domain import (
    AnomalySeverity,
    ClassCandidate,
    ClassIdentification,
    ImportAnomaly,
    ImportValidationError,
    MatchMethod,
    ModuleCandidate,
)
from apps.imports.models import ImportDocument
from apps.imports.services import (
    MAX_CANONICAL_JSON_BYTES,
    ImportConflict,
    ImportFileRejected,
    ImportPolicyViolation,
    ImportScannerUnavailable,
    _actor_scope,
    _audit_import,
    _canonical_payload,
    _create_review_alias_if_useful,
    _enqueue_analysis,
    _enqueue_or_mark_failed,
    _merge_review_decisions,
    _normalize_planning_error,
    _parse_uuid,
    _private_pdf_bytes,
    _read_upload,
    _request_id,
    _resolve_target_class,
    _review_decisions_snapshot,
    _state_snapshot,
    scan_with_clamav,
)
from apps.imports.tests.test_domain import PDF_SHA256, canonical_result
from apps.planning.domain import PlanningConflict, PlanningValidationError


def test_canonical_result_hash_is_owned_by_server() -> None:
    payload = canonical_result()
    payload["document"]["source_sha256"] = "b" * 64

    canonical = _canonical_payload(payload, sha256=PDF_SHA256)

    assert canonical["document"]["source_sha256"] == PDF_SHA256


def test_canonical_payload_rejects_oversized_text_before_json_copy() -> None:
    payload = canonical_result()
    payload["header"]["institution_raw"] = "x" * (MAX_CANONICAL_JSON_BYTES + 1)

    with pytest.raises(ValueError, match="JSON size limit"):
        _canonical_payload(payload, sha256=PDF_SHA256)


def test_canonical_payload_rejects_too_many_json_nodes() -> None:
    payload = canonical_result()
    payload["header"]["institution_raw"] = "a"
    payload["anomalies"] = [{"x": "y"}] * 10_001

    with pytest.raises(ValueError, match="too many JSON values"):
        _canonical_payload(payload, sha256=PDF_SHA256)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (PlanningConflict("conflict"), ImportConflict),
        (PlanningValidationError("invalid"), ImportValidationError),
        (PolicyViolation("policy"), ImportPolicyViolation),
    ],
)
def test_ep4_errors_are_normalized_for_import_api(failure, expected) -> None:
    assert isinstance(_normalize_planning_error(failure), expected)


def test_unrecognized_ep4_error_is_preserved() -> None:
    error = RuntimeError("unexpected")
    assert _normalize_planning_error(error) is error


def test_empty_normalized_review_alias_is_skipped(monkeypatch) -> None:
    create_alias = Mock()
    monkeypatch.setattr(
        "apps.referentiel.services.create_module_alias_from_import_review",
        create_alias,
    )

    created = _create_review_alias_if_useful(
        actor=SimpleNamespace(),  # type: ignore[arg-type]
        module_id=UUID(int=210),
        alias_text="!!!",
        official_name="Module officiel",
        request_id="request-1",
        ip=None,
    )

    assert created is False
    create_alias.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("policy", ImportValidationError),
        ("not_found", Http404),
        ("conflict", ImportConflict),
    ],
)
def test_review_alias_domain_errors_are_normalized(monkeypatch, failure, expected) -> None:
    from apps.accounts.domain.errors import EntityNotFound, PolicyViolation
    from apps.referentiel.domain import ReferentielConflict

    exception = {
        "policy": PolicyViolation,
        "not_found": EntityNotFound,
        "conflict": ReferentielConflict,
    }[failure]
    monkeypatch.setattr(
        "apps.referentiel.services.create_module_alias_from_import_review",
        Mock(side_effect=exception("invalid alias")),
    )

    with pytest.raises(expected):
        _create_review_alias_if_useful(
            actor=SimpleNamespace(),  # type: ignore[arg-type]
            module_id=UUID(int=211),
            alias_text="Unknown alias",
            official_name="Official module",
            request_id="request-1",
            ip=None,
        )


def test_review_audit_snapshot_records_decisions_without_pdf_content() -> None:
    class_id = UUID(int=201)
    module_id = UUID(int=202)
    decisions = {
        "classe_id": str(class_id),
        "modules": {"Module extrait": str(module_id)},
        "enseignants": {},
        "libelles_modules": {"2026-11-16:S1": "Module corrigé"},
        "revue_effectuee": True,
    }

    snapshot = _review_decisions_snapshot(decisions)

    assert snapshot == {
        "classe_id": str(class_id),
        "modules": {"Module extrait": str(module_id)},
        "enseignants": {},
        "libelles_modules": {"2026-11-16:S1": "Module corrigé"},
    }
    assert "revue_effectuee" not in snapshot
    assert "pdf" not in snapshot


def test_changing_review_target_clears_old_entity_ids_and_labels() -> None:
    old_class_id = UUID(int=301)
    new_class_id = UUID(int=302)
    new_module_id = UUID(int=303)
    canonical = canonical_result()
    existing = {
        "classe_id": str(old_class_id),
        "modules": {"Ancien module": str(UUID(int=304))},
        "enseignants": {"Ancien enseignant": str(UUID(int=305))},
        "libelles_modules": {"2026-11-16:S1": "Ancien libellé"},
        "revue_effectuee": True,
    }

    merged = _merge_review_decisions(
        existing,
        previous_target_id=old_class_id,
        target_id=new_class_id,
        module_decisions={"Gestion de projet en marketing": str(new_module_id)},
        teacher_decisions={},
        corrected_labels={},
        canonical=canonical,
    )

    assert merged == {
        "classe_id": str(new_class_id),
        "modules": {"Gestion de projet en marketing": str(new_module_id)},
        "enseignants": {},
        "libelles_modules": {},
        "revue_effectuee": True,
    }

    preserved = _merge_review_decisions(
        {
            "modules": {"Gestion de projet en marketing": str(UUID(int=304))},
            "enseignants": {},
            "libelles_modules": {"2026-11-16:S1": "Projet corrigé"},
        },
        previous_target_id=old_class_id,
        target_id=old_class_id,
        module_decisions={},
        teacher_decisions={},
        corrected_labels={},
        canonical=canonical,
    )
    assert preserved["modules"]["Projet corrigé"] == str(UUID(int=304))


def test_same_target_review_rejects_conflicting_corrected_module_selection() -> None:
    canonical = canonical_result()
    target_id = UUID(int=310)
    with pytest.raises(ImportValidationError, match="conflicting human selections"):
        _merge_review_decisions(
            {
                "modules": {
                    "Gestion de projet en marketing": str(UUID(int=311)),
                    "Projet corrigé": str(UUID(int=312)),
                },
                "enseignants": {},
                "libelles_modules": {"2026-11-16:S1": "Projet corrigé"},
            },
            previous_target_id=target_id,
            target_id=target_id,
            module_decisions={},
            teacher_decisions={},
            corrected_labels={},
            canonical=canonical,
        )


def test_actor_scope_rejects_inactive_and_non_import_roles(monkeypatch) -> None:
    scope = Scope(
        actor_id=UUID(int=401), role=Utilisateur.Role.DIRECTEUR, classe_ids=frozenset({UUID(int=1)})
    )
    admin_scope = Scope(
        actor_id=UUID(int=402), role=Utilisateur.Role.ADMIN_PLATEFORME, unrestricted=True
    )
    monkeypatch.setattr(
        services,
        "build_scope",
        lambda actor: admin_scope if actor.role == Utilisateur.Role.ADMIN_PLATEFORME else scope,
    )

    actor = SimpleNamespace(is_active=True, role=Utilisateur.Role.DIRECTEUR)
    assert _actor_scope(actor) is scope

    with pytest.raises(ImportPolicyViolation):
        _actor_scope(SimpleNamespace(is_active=False, role=Utilisateur.Role.DIRECTEUR))
    admin = SimpleNamespace(is_active=True, role=Utilisateur.Role.ADMIN_PLATEFORME)
    assert _actor_scope(admin) is admin_scope
    with pytest.raises(ImportPolicyViolation):
        _actor_scope(SimpleNamespace(is_active=True, role="OBSERVATEUR"))

    monkeypatch.setattr(services, "build_scope", lambda _actor: Scope(None, None))
    with pytest.raises(ImportPolicyViolation):
        _actor_scope(actor)


def test_uuid_request_id_and_target_class_validation(monkeypatch) -> None:
    class_id = UUID(int=402)
    assert _parse_uuid(class_id, "id") == class_id
    assert _parse_uuid(str(class_id), "id") == class_id
    assert _parse_uuid(None, "id") is None
    with pytest.raises(ValueError, match="UUID"):
        _parse_uuid("bad", "id")
    with pytest.raises(ValueError, match="UUID"):
        _parse_uuid(42, "id")  # type: ignore[arg-type]

    assert _request_id(" req-1 ") == "req-1"
    for invalid in ("", "  ", "x" * 129):
        with pytest.raises(ValueError, match="request_id"):
            _request_id(invalid)

    scope = Scope(
        actor_id=UUID(int=403), role=Utilisateur.Role.DIRECTEUR, classe_ids=frozenset({class_id})
    )
    target = SimpleNamespace(pk=class_id, est_active=True)
    get_class = Mock(return_value=target)
    monkeypatch.setattr(services, "get_class", get_class)
    director = SimpleNamespace(role=Utilisateur.Role.DIRECTEUR)
    assert _resolve_target_class(director, scope, str(class_id)) is target
    assert _resolve_target_class(director, scope, None) is None
    target.est_active = False
    with pytest.raises(ImportFileRejected):
        _resolve_target_class(director, scope, str(class_id))
    target.est_active = True

    delegate = SimpleNamespace(role=Utilisateur.Role.DELEGUE)
    assert _resolve_target_class(delegate, scope, None) is target
    with pytest.raises(Http404):
        _resolve_target_class(delegate, scope, str(UUID(int=404)))
    multi_scope = Scope(
        actor_id=UUID(int=403),
        role=Utilisateur.Role.DELEGUE,
        classe_ids=frozenset({class_id, UUID(int=405)}),
    )
    with pytest.raises(ImportPolicyViolation):
        _resolve_target_class(delegate, multi_scope, None)


def test_read_upload_enforces_binary_size_and_nonempty_content() -> None:
    assert _read_upload(b"pdf") == b"pdf"
    assert _read_upload(io.BytesIO(b"pdf")) == b"pdf"
    with pytest.raises(ImportFileRejected) as empty:
        _read_upload(b"")
    assert empty.value.code == "INVALID_PDF"
    with pytest.raises(ImportFileRejected) as oversized:
        _read_upload(b"x" * (10 * 1024 * 1024 + 1))
    assert oversized.value.code == "PDF_TOO_LARGE"
    with pytest.raises(ImportFileRejected):
        _read_upload(SimpleNamespace(read=lambda _limit: "not bytes"))


class _FakeClamSocket:
    def __init__(self, response: bytes) -> None:
        self.response = response
        self.sent: list[bytes] = []
        self.read = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def settimeout(self, _timeout: float) -> None:
        pass

    def sendall(self, chunk: bytes) -> None:
        self.sent.append(chunk)

    def recv(self, _size: int) -> bytes:
        if self.read:
            return b""
        self.read = True
        return self.response


@override_settings(CLAMAV_HOST="clamav", CLAMAV_PORT=3310, CLAMAV_TIMEOUT_SECONDS=5)
def test_clamav_instream_scans_chunks_and_fails_closed(monkeypatch) -> None:
    connection = _FakeClamSocket(b"stream: OK\0")
    monkeypatch.setattr(services.socket, "create_connection", lambda *_args, **_kwargs: connection)

    scan_with_clamav(b"pdf bytes")

    assert connection.sent[0] == b"zINSTREAM\0"
    assert connection.sent[1] == (9).to_bytes(4, "big")
    assert connection.sent[2] == b"pdf bytes"
    assert connection.sent[-1] == b"\0\0\0\0"

    monkeypatch.setattr(
        services.socket,
        "create_connection",
        lambda *_args, **_kwargs: _FakeClamSocket(b"stream: Eicar FOUND\0"),
    )
    with pytest.raises(ImportFileRejected) as infected:
        scan_with_clamav(b"infected")
    assert infected.value.code == "PDF_MALWARE_DETECTED"

    monkeypatch.setattr(
        services.socket,
        "create_connection",
        lambda *_args, **_kwargs: _FakeClamSocket(b"bad result"),
    )
    with pytest.raises(ImportScannerUnavailable):
        scan_with_clamav(b"pdf bytes")


def test_clamav_missing_or_unreachable_scanner_is_rejected(monkeypatch) -> None:
    with override_settings(CLAMAV_HOST=""):
        with pytest.raises(ImportScannerUnavailable):
            scan_with_clamav(b"pdf bytes")
    monkeypatch.setattr(
        services.socket,
        "create_connection",
        Mock(side_effect=OSError("offline")),
    )
    with override_settings(CLAMAV_HOST="clamav"):
        with pytest.raises(ImportScannerUnavailable):
            scan_with_clamav(b"pdf bytes")
    with override_settings(CLAMAV_HOST="clamav", CLAMAV_PORT=70_000):
        with pytest.raises(ImportScannerUnavailable):
            scan_with_clamav(b"pdf bytes")


def test_service_entrypoints_require_import_ids(monkeypatch) -> None:
    scope = Scope(actor_id=UUID(int=409), role=Utilisateur.Role.DIRECTEUR, classe_ids=frozenset())
    monkeypatch.setattr(services, "_actor_scope", lambda _actor: scope)
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.obtenir_import(SimpleNamespace(), None)
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.analyser_import(None)
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.relancer_import(
            SimpleNamespace(), None, request_id="req", ip=None
        )
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.revoir_import(
            SimpleNamespace(), None, {}, request_id="req", ip=None
        )
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.confirmer_import(SimpleNamespace(), None, request_id="req", ip=None)
    with pytest.raises(ImportValidationError, match="import_id is required"):
        services.abandonner_import(SimpleNamespace(), None, request_id="req", ip=None)


def test_audit_snapshots_and_enqueue_failure_are_safe(monkeypatch) -> None:
    document = ImportDocument(
        id=UUID(int=406),
        sha256=PDF_SHA256,
        etat=ImportDocument.Etat.NEEDS_REVIEW,
        classe_cible_id=UUID(int=407),
        anomalies_json=[{"code": "V06"}],
    )
    assert _state_snapshot(document) == {
        "etat": ImportDocument.Etat.NEEDS_REVIEW,
        "sha256": PDF_SHA256,
        "classe_cible_id": str(UUID(int=407)),
        "anomalies_count": 1,
    }
    audit = Mock()
    monkeypatch.setattr(services, "write_audit_entry", audit)
    actor = SimpleNamespace(pk=UUID(int=408))
    _audit_import(
        actor=actor,
        action="IMPORT_REVIEWED",
        document=document,
        request_id="req-audit",
        ip="127.0.0.1",
        after={"etat": "NEEDS_REVIEW"},
    )
    assert audit.call_args.kwargs["actor_id"] == actor.pk
    assert audit.call_args.kwargs["entity_id"] == document.pk

    task = Mock()
    monkeypatch.setattr("apps.imports.tasks.analyze_import_task.delay", task)
    _enqueue_analysis(document.pk)
    task.assert_called_once_with(str(document.pk))
    enqueue = Mock(side_effect=RuntimeError("broker unavailable"))
    failure = Mock()
    monkeypatch.setattr(services, "_enqueue_analysis", enqueue)
    monkeypatch.setattr(services, "_system_failure", failure)
    _enqueue_or_mark_failed(document.pk)
    failure.assert_called_once_with(document.pk, code="ANALYSIS_QUEUE_UNAVAILABLE")


def test_private_pdf_storage_bytes_are_hash_checked(monkeypatch) -> None:
    from hashlib import sha256

    class FakeStorage:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def open(self, _name: str, _mode: str):
            return io.BytesIO(self.data)

    data = b"private-pdf"
    document = SimpleNamespace(
        fichier_chemin="opaque/path.pdf",
        sha256=sha256(data).hexdigest(),
    )
    monkeypatch.setattr(services, "_storage", lambda: FakeStorage(data))
    assert _private_pdf_bytes(document) == data

    document.sha256 = "0" * 64
    with pytest.raises(ImportFileRejected) as mismatch:
        _private_pdf_bytes(document)
    assert mismatch.value.code == "PRIVATE_FILE_HASH_MISMATCH"


def test_private_storage_rejects_public_roots_and_private_reads_fail_closed(
    monkeypatch, tmp_path
) -> None:
    private_root = tmp_path / "public" / "nested"
    with override_settings(
        PRIVATE_IMPORT_ROOT=private_root,
        MEDIA_ROOT=tmp_path / "public",
        STATIC_ROOT="",
    ):
        with pytest.raises(ImportPolicyViolation, match="outside public roots"):
            services._storage()

    document = SimpleNamespace(fichier_chemin="missing.pdf", sha256=PDF_SHA256)

    class MissingStorage:
        def open(self, _name: str, _mode: str):
            raise OSError("storage unavailable")

    monkeypatch.setattr(services, "_storage", MissingStorage)
    with pytest.raises(ImportFileRejected) as unavailable:
        _private_pdf_bytes(document)
    assert unavailable.value.code == "PRIVATE_FILE_UNAVAILABLE"

    class InvalidStorage:
        def __init__(self, data):
            self.data = data

        def open(self, _name: str, _mode: str):
            if isinstance(self.data, str):
                return io.StringIO(self.data)
            return io.BytesIO(self.data)

    for data in (b"", "not-bytes", b"x" * (10 * 1024 * 1024 + 1)):
        monkeypatch.setattr(services, "_storage", lambda data=data: InvalidStorage(data))
        with pytest.raises(ImportFileRejected) as invalid:
            _private_pdf_bytes(document)
        assert invalid.value.code == "PRIVATE_FILE_INVALID"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "JSON object"),
        ({1: "bad key"}, "keys must be text"),
        ({"text": "\ud800"}, "invalid Unicode"),
        ({"number": 2**5000}, "oversized number"),
        ({"number": float("nan")}, "non-finite"),
        ({"value": object()}, "not valid JSON"),
    ],
)
def test_bounded_json_rejects_values_outside_the_json_contract(payload, message) -> None:
    with pytest.raises(ImportValidationError, match=message):
        services._bounded_json_chunks(payload)

    deeply_nested: object = 0
    for _ in range(services.MAX_CANONICAL_JSON_DEPTH + 2):
        deeply_nested = [deeply_nested]
    with pytest.raises(ImportValidationError, match="nested too deeply"):
        services._bounded_json_chunks({"nested": deeply_nested})


def test_review_decision_snapshot_and_validator_reject_malformed_values() -> None:
    assert _review_decisions_snapshot(None) == {
        "classe_id": None,
        "modules": {},
        "enseignants": {},
        "libelles_modules": {},
    }
    assert _review_decisions_snapshot(
        {"classe_id": 1, "modules": "not-map", "enseignants": {2: "x"}}
    ) == {
        "classe_id": "1",
        "modules": {},
        "enseignants": {"2": "x"},
        "libelles_modules": {},
    }

    canonical = canonical_result()
    invalid_decisions = [
        (None, "must be an object"),
        ({"unsupported": {}}, "unsupported decision fields"),
        ({"modules": []}, "maps must be objects"),
        ({"libelles_modules": {"unknown-cell": "Name"}}, "unknown cell"),
        ({"libelles_modules": {"2026-11-16:S1": 5}}, "must be text"),
        ({"libelles_modules": {"2026-11-16:S1": "  "}}, "1 to 255"),
        ({"modules": {"unknown": str(UUID(int=501))}}, "unknown source value"),
        ({"modules": {"Gestion de projet en marketing": "bad"}}, "must be a UUID"),
        ({"enseignants": {"Dr N'DRI": None}}, "requires a UUID"),
    ]
    for decisions, message in invalid_decisions:
        with pytest.raises(ImportValidationError, match=message):
            services._validate_review_decisions(decisions, canonical)

    modules, teachers, labels = services._validate_review_decisions(
        {
            "modules": {"Gestion de projet en marketing": str(UUID(int=502))},
            "enseignants": {"Dr N'DRI": str(UUID(int=503))},
            "libelles_modules": {"2026-11-16:S1": "  Projet   marketing  "},
        },
        canonical,
    )
    assert modules == {"Gestion de projet en marketing": str(UUID(int=502))}
    assert teachers == {"Dr N'DRI": str(UUID(int=503))}
    assert labels == {"2026-11-16:S1": "Projet marketing"}

    malformed = ImportDocument(decisions_humaines_json={"modules": [], "enseignants": {}})
    assert services._decision_maps(malformed) == ({}, {})
    assert services._human_module_labels(
        SimpleNamespace(decisions_humaines_json={"libelles_modules": []}), canonical
    ) == {}
    assert services._human_module_labels(
        SimpleNamespace(
            decisions_humaines_json={
                "libelles_modules": {
                    "2026-11-16:S1": "valid label",
                    "2026-11-17:S1": "not a canonical cell",
                }
            }
        ),
        canonical,
    ) == {"2026-11-16:S1": "valid label"}


def test_class_selection_handles_target_conflicts_and_human_resolution(monkeypatch) -> None:
    class_id = UUID(int=510)
    candidate = ClassCandidate(
        id=class_id,
        name="Digitalisation des services 3",
        aliases=(),
        level="L3",
        semester_numbers=(5, 6),
        academic_year="2026-2027",
        faculty_codes=(),
        institution_names=(),
        active=True,
    )
    target = SimpleNamespace(pk=class_id, est_active=True)
    scope = Scope(
        actor_id=UUID(int=511),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    actor = SimpleNamespace(role=Utilisateur.Role.DIRECTEUR)
    document = SimpleNamespace(classe_cible_id=None, decisions_humaines_json={})
    canonical = {"header": {}}
    monkeypatch.setattr(services, "select_class_candidates", lambda _scope: (candidate,))
    monkeypatch.setattr(services, "get_class", lambda _scope, _class_id: target)

    certain = ClassIdentification("CERTAIN", class_id, 0.99)
    monkeypatch.setattr(services, "identify_class", lambda _header, _candidates: certain)
    selected = services._class_selection(actor, scope, document, canonical)
    assert selected == (target, candidate, certain)

    document.classe_cible_id = UUID(int=512)
    monkeypatch.setattr(
        services,
        "get_class",
        lambda _scope, requested_id: SimpleNamespace(pk=requested_id, est_active=True),
    )
    assert services._class_selection(actor, scope, document, canonical) == (
        SimpleNamespace(pk=UUID(int=512), est_active=True),
        None,
        certain,
    )

    document.classe_cible_id = class_id
    unknown = ClassIdentification("INCONNU", None, None, blocked_reason="unknown")
    monkeypatch.setattr(services, "identify_class", lambda _header, _candidates: unknown)
    assert services._class_selection(actor, scope, document, canonical)[1] == candidate

    document.decisions_humaines_json = {"classe_id": str(class_id)}
    monkeypatch.setattr(services, "get_class", lambda _scope, _class_id: target)
    assert services._class_selection(actor, scope, document, canonical) == (
        target,
        candidate,
        unknown,
    )

    document.decisions_humaines_json = {"classe_id": str(UUID(int=513))}
    with pytest.raises(Http404):
        services._class_selection(actor, scope, document, canonical)


def test_class_selection_handles_delegate_ambiguity_low_scores_and_inactive_targets(
    monkeypatch,
) -> None:
    class_id = UUID(int=520)
    candidate = ClassCandidate(
        id=class_id,
        name="Class",
        aliases=(),
        level="L3",
        semester_numbers=(5,),
        academic_year="2026-2027",
        faculty_codes=(),
        institution_names=(),
        active=True,
    )
    identification = ClassIdentification("AMBIGU", class_id, 0.65, candidates=((class_id, 0.65),))
    monkeypatch.setattr(services, "select_class_candidates", lambda _scope: (candidate,))
    monkeypatch.setattr(services, "identify_class", lambda _header, _candidates: identification)
    monkeypatch.setattr(
        services,
        "get_class",
        lambda _scope, requested_id: SimpleNamespace(pk=requested_id, est_active=True),
    )
    scope = Scope(
        actor_id=UUID(int=521),
        role=Utilisateur.Role.DELEGUE,
        classe_ids=frozenset({class_id, UUID(int=522)}),
    )
    delegate = SimpleNamespace(role=Utilisateur.Role.DELEGUE)
    document = SimpleNamespace(classe_cible_id=None, decisions_humaines_json={})
    canonical = {"header": {}}
    assert services._class_selection(delegate, scope, document, canonical) == (
        None,
        None,
        identification,
    )

    director_scope = Scope(
        actor_id=UUID(int=523),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    document.classe_cible_id = class_id
    target, selected_candidate, result = services._class_selection(
        SimpleNamespace(role=Utilisateur.Role.DIRECTEUR),
        director_scope,
        document,
        canonical,
    )
    assert target.pk == class_id
    assert selected_candidate == candidate
    assert result is identification

    identification = ClassIdentification(
        "AMBIGU", class_id, 0.8, candidates=((class_id, 0.8),)
    )
    monkeypatch.setattr(services, "identify_class", lambda _header, _candidates: identification)
    monkeypatch.setattr(
        services,
        "get_class",
        lambda _scope, requested_id: SimpleNamespace(pk=requested_id, est_active=False),
    )
    inactive_target, selected_candidate, _ = services._class_selection(
        SimpleNamespace(role=Utilisateur.Role.DIRECTEUR),
        director_scope,
        document,
        canonical,
    )
    assert inactive_target.est_active is False
    assert selected_candidate is None

    monkeypatch.setattr(
        services,
        "get_class",
        lambda _scope, requested_id: SimpleNamespace(pk=requested_id, est_active=True),
    )
    missing_candidate = UUID(int=524)
    document.classe_cible_id = missing_candidate
    identification = ClassIdentification(
        "AMBIGU", missing_candidate, 0.8, candidates=((missing_candidate, 0.8),)
    )
    monkeypatch.setattr(services, "identify_class", lambda _header, _candidates: identification)
    with pytest.raises(Http404):
        services._class_selection(
            SimpleNamespace(role=Utilisateur.Role.DIRECTEUR),
            director_scope,
            document,
            canonical,
        )


def test_evaluate_canonical_blocks_unknown_class_and_schedule_blockers(monkeypatch) -> None:
    canonical = canonical_result()
    scope = Scope(
        actor_id=UUID(int=530),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset(),
    )
    actor = SimpleNamespace(role=Utilisateur.Role.DIRECTEUR)
    document = SimpleNamespace(
        classe_cible_id=None,
        decisions_humaines_json={},
    )
    unknown = ClassIdentification("INCONNU", None, None, blocked_reason="IMPORT_UNKNOWN_CLASS")
    monkeypatch.setattr(
        services,
        "_class_selection",
        lambda *_args: (None, None, unknown),
    )
    blocked = services._evaluate_canonical(actor, scope, document, canonical, ())
    assert blocked[0] == ImportDocument.Etat.BLOCKED
    assert blocked[-1][0]["code"] == "IMPORT_UNKNOWN_CLASS"

    ambiguous = ClassIdentification("AMBIGU", None, None)
    monkeypatch.setattr(
        services,
        "_class_selection",
        lambda *_args: (None, None, ambiguous),
    )
    blocker = ImportAnomaly(
        "SCHEDULE_BLOCKER",
        AnomalySeverity.BLOCKING,
        "A blocking schedule issue.",
    )
    monkeypatch.setattr(
        services,
        "analyze_canonical_schedule",
        lambda *_args, **_kwargs: SimpleNamespace(anomalies=(blocker,)),
    )
    needs_review = services._evaluate_canonical(actor, scope, document, canonical, ())
    assert needs_review[0] == ImportDocument.Etat.BLOCKED
    assert {item["code"] for item in needs_review[-1]} == {
        "IMPORT_CLASS_NEEDS_REVIEW",
        "SCHEDULE_BLOCKER",
    }


def test_session_inputs_honors_human_matches_and_skips_empty_or_break_cells(monkeypatch) -> None:
    class_id = UUID(int=540)
    module_id = UUID(int=541)
    teacher_id = UUID(int=542)
    scope = Scope(
        actor_id=UUID(int=543),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    target = SimpleNamespace(pk=class_id)
    module = ModuleCandidate(id=module_id, name="Official Module", aliases=())
    teacher = SimpleNamespace(pk=teacher_id, nom_normalise="dr n'dri")
    monkeypatch.setattr(services, "select_module_candidates", lambda *_args, **_kwargs: (module,))
    monkeypatch.setattr(
        services,
        "get_visible_module_ids",
        lambda *_args, **_kwargs: {module_id},
    )
    monkeypatch.setattr(
        services,
        "select_class_module_teachers",
        lambda *_args, **_kwargs: (teacher,),
    )
    document = SimpleNamespace(
        decisions_humaines_json={
            "modules": {"Gestion de projet en marketing": str(module_id)},
            "enseignants": {"Dr N'DRI": str(teacher_id)},
        }
    )
    sessions = services._session_inputs(scope, document, canonical_result(), target)
    assert len(sessions) == 1
    assert sessions[0].module_id == module_id
    assert sessions[0].match_methode == MatchMethod.HUMAN.value
    assert sessions[0].enseignant_id == teacher_id

    canonical = canonical_result()
    canonical["cells"] = [
        {"empty": True, "date": "2026-11-16", "slot_id": "S1"},
        canonical["cells"][0],
    ]
    canonical["slots"][0]["kind"] = "BREAK"
    no_sessions = services._session_inputs(
        scope,
        SimpleNamespace(decisions_humaines_json={}),
        canonical,
        target,
    )
    assert no_sessions == ()


def test_pdf_teacher_names_are_auto_registered_after_review(monkeypatch) -> None:
    class_id = UUID(int=548)
    scope = Scope(
        actor_id=UUID(int=549),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    monkeypatch.setattr(services, "select_module_candidates", lambda *_args, **_kwargs: ())
    monkeypatch.setattr(services, "get_visible_module_ids", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(services, "select_class_module_teachers", lambda *_args, **_kwargs: ())

    _module_matches, teacher_matches, _needs_human_module = services._module_and_teacher_matches(
        scope,
        SimpleNamespace(decisions_humaines_json={}),
        canonical_result(),
        SimpleNamespace(pk=class_id),
    )

    assert teacher_matches["Dr N'DRI"] is True


def test_session_inputs_uses_catalog_matches_and_requires_corrected_titles(monkeypatch) -> None:
    class_id = UUID(int=550)
    module_id = UUID(int=551)
    teacher_id = UUID(int=552)
    scope = Scope(
        actor_id=UUID(int=553),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    target = SimpleNamespace(pk=class_id)
    module = ModuleCandidate(
        id=module_id,
        name="Gestion de projet en marketing",
        aliases=(),
    )
    teacher = SimpleNamespace(pk=teacher_id, nom_normalise="dr n'dri")
    monkeypatch.setattr(services, "select_module_candidates", lambda *_args, **_kwargs: (module,))
    monkeypatch.setattr(
        services,
        "select_class_module_teachers",
        lambda *_args, **_kwargs: (teacher,),
    )
    document = SimpleNamespace(decisions_humaines_json={})
    session = services._session_inputs(scope, document, canonical_result(), target)[0]
    assert session.module_id == module_id
    assert session.match_methode == MatchMethod.EXACT.value
    assert session.enseignant_id == teacher_id

    canonical = canonical_result()
    canonical["cells"][0]["module_raw"] = "  "
    with pytest.raises(ImportConflict, match="human-corrected"):
        services._session_inputs(scope, document, canonical, target)


def test_session_inputs_rejects_hidden_ids_and_unverified_times(monkeypatch) -> None:
    class_id = UUID(int=560)
    module_id = UUID(int=561)
    teacher_id = UUID(int=562)
    scope = Scope(
        actor_id=UUID(int=563),
        role=Utilisateur.Role.DIRECTEUR,
        classe_ids=frozenset({class_id}),
    )
    target = SimpleNamespace(pk=class_id)
    module = ModuleCandidate(id=module_id, name="Official", aliases=())
    teacher = SimpleNamespace(pk=teacher_id, nom_normalise="")
    monkeypatch.setattr(services, "select_module_candidates", lambda *_args, **_kwargs: (module,))
    monkeypatch.setattr(
        services,
        "get_visible_module_ids",
        lambda *_args, **_kwargs: set(),
    )
    monkeypatch.setattr(
        services,
        "select_class_module_teachers",
        lambda *_args, **_kwargs: (teacher,),
    )
    canonical = canonical_result()

    invalid_module_choice = SimpleNamespace(
        decisions_humaines_json={
            "modules": {"Gestion de projet en marketing": str(UUID(int=564))}
        }
    )
    with pytest.raises(Http404):
        services._session_inputs(scope, invalid_module_choice, canonical, target)

    invalid_teacher_choice = SimpleNamespace(
        decisions_humaines_json={
            "enseignants": {"Dr N'DRI": str(UUID(int=565))}
        }
    )
    with pytest.raises(Http404):
        services._session_inputs(scope, invalid_teacher_choice, canonical, target)

    monkeypatch.setattr(services, "select_module_candidates", lambda *_args, **_kwargs: ())
    no_match = services._session_inputs(
        scope,
        SimpleNamespace(decisions_humaines_json={}),
        canonical,
        target,
    )[0]
    assert no_match.module_id is None
    assert no_match.match_methode == MatchMethod.HUMAN.value
    assert no_match.enseignant_id is None

    canonical["slots"][0]["start"] = None
    with pytest.raises(ImportConflict, match="no verified times"):
        services._session_inputs(
            scope,
            SimpleNamespace(decisions_humaines_json={}),
            canonical,
            target,
        )
