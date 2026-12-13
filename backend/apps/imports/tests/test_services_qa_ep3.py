from __future__ import annotations

import hashlib
from copy import deepcopy
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import IntegrityError
from django.http import Http404
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Affectation, Utilisateur
from apps.audit.models import AuditLog
from apps.imports.domain import ImportValidationError
from apps.imports.llm import LLMResult
from apps.imports.models import ImportDocument
from apps.imports.services import (
    ImportConflict,
    ImportFileRejected,
    ImportPolicyViolation,
    ImportRetryableError,
    ImportScannerUnavailable,
    _evaluate_canonical,
    _llm_cost,
    _metadata_text,
    _storage,
    _system_failure,
    abandonner_import,
    analyser_import,
    confirmer_import,
    creer_import,
    relancer_import,
    revoir_import,
)
from apps.imports.tests.test_domain import canonical_result
from apps.planning.domain import PlanningConflict, PlanningValidationError
from apps.planning.models import ProgrammationVersion, SeanceVersion
from apps.planning.services import (
    SessionInput,
    confirm_programmation_version,
    prepare_programmation_version,
)
from apps.referentiel.domain import normalize_text
from apps.referentiel.models import (
    AnneeAcademique,
    Classe,
    Enseignant,
    Filiere,
    Institution,
    Module,
    ModuleAlias,
    ModuleEnseignant,
)
from apps.suivi.models import Declaration, DeclarationLot

FIXTURE_PDF = (
    Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "imports" / "GOLDEN-01.pdf"
)
REQUEST_ID = "qa-ep3-request"
YEAR_START = date(2026, 9, 1)
YEAR_END = date(2027, 8, 31)


def make_director(
    *, suffix: str = "one", academic_year_label: str | None = None
) -> tuple[Utilisateur, Classe]:
    institution = Institution.unscoped.create(
        nom="Ecole des Postes",
        aliases=["EMSP"],
    )
    filiere = Filiere.unscoped.create(
        institution=institution,
        nom="Digitalisation des services",
        code_faculte="FS MENUM",
    )
    academic_year = AnneeAcademique.unscoped.create(
        libelle=academic_year_label or f"2026-{uuid4().hex[:8]}",
        date_debut=YEAR_START,
        date_fin=YEAR_END,
    )
    classe = Classe.unscoped.create(
        filiere=filiere,
        niveau=Classe.Niveau.L3,
        promotion="2026-2027",
        nom="Digitalisation des services 3",
        aliases=["DSER 3"],
        annee_academique=academic_year,
        est_active=True,
    )
    director = Utilisateur.objects.create_user(
        email=f"director-{suffix}@example.test",
        password="Correct-Horse-29!",
        nom="Directeur QA",
        role=Utilisateur.Role.DIRECTEUR,
    )
    Affectation.unscoped.create(
        utilisateur=director,
        role=Affectation.Role.DIRECTEUR,
        filiere=filiere,
        date_debut=date(2020, 1, 1),
    )
    return director, classe


def store_import(
    *,
    actor: Utilisateur,
    classe: Classe,
    root: Path,
    state: str = ImportDocument.Etat.UPLOADED,
    canonical: dict[str, object] | None = None,
    decisions: dict[str, object] | None = None,
    anomalies: list[dict[str, str]] | None = None,
    source_bytes: bytes | None = None,
) -> ImportDocument:
    data = source_bytes if source_bytes is not None else FIXTURE_PDF.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    storage = FileSystemStorage(location=root)
    key = storage.save(f"qa/{uuid4().hex}.pdf", ContentFile(data))
    result = deepcopy(canonical) if canonical is not None else None
    if isinstance(result, dict):
        result["document"]["source_sha256"] = digest
    return ImportDocument.unscoped.create(
        importe_par=actor,
        classe_cible=classe,
        classe_detectee=classe if result else None,
        fichier_chemin=key,
        sha256=digest,
        etat=state,
        resultat_json=result,
        decisions_humaines_json=decisions or {},
        anomalies_json=anomalies or [],
    )


def private_settings(root: Path):
    return override_settings(
        PRIVATE_IMPORT_ROOT=root,
        MEDIA_ROOT=root.parent / "media",
        STATIC_ROOT=root.parent / "static",
        IMPORT_DOWNLOAD_URL_TTL_SECONDS=300,
    )


@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_upload_is_private_scanned_audited_and_idempotent(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="upload")
    data = FIXTURE_PDF.read_bytes()
    root = tmp_path / "private"

    with private_settings(root):
        with (
            patch("apps.imports.services.scan_with_clamav") as scanner,
            patch("apps.imports.services._enqueue_analysis") as enqueue,
            patch(
                "apps.imports.services.transaction.on_commit",
                side_effect=lambda callback: callback(),
            ),
        ):
            first = creer_import(
                actor,
                data,
                classe_cible_id=classe.pk,
                request_id=REQUEST_ID,
                ip="192.0.2.10",
            )
            duplicate = creer_import(
                actor,
                data,
                classe_cible_id=classe.pk,
                request_id="duplicate-request",
                ip="192.0.2.10",
            )

        storage = FileSystemStorage(location=root)
        assert first.pk == duplicate.pk
        assert first.etat == ImportDocument.Etat.UPLOADED
        assert storage.exists(first.fichier_chemin)
        assert Path(storage.path(first.fichier_chemin)).stat().st_mode & 0o777 == 0o600
        assert first.sha256 == hashlib.sha256(data).hexdigest()
        assert scanner.call_count == 2
        enqueue.assert_called_once_with(first.pk)
        with pytest.raises(ImportPolicyViolation):
            _storage().url(first.fichier_chemin)

        audit = AuditLog.objects.get(action="IMPORT_UPLOADED", entity_id=first.pk)
        assert audit.actor_id == actor.pk
        assert audit.request_id == REQUEST_ID
        assert audit.after == {
            "etat": ImportDocument.Etat.UPLOADED,
            "sha256": first.sha256,
            "classe_cible_id": str(classe.pk),
        }


@pytest.mark.django_db
def test_upload_deduplicates_per_authorized_class_across_actors(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="dedupe-owner")
    colleague = Utilisateur.objects.create_user(
        email="director-dedupe-colleague@example.test",
        password="Correct-Horse-29!",
        nom="Directeur collègue",
        role=Utilisateur.Role.DIRECTEUR,
    )
    Affectation.unscoped.create(
        utilisateur=colleague,
        role=Affectation.Role.DIRECTEUR,
        filiere=classe.filiere,
        date_debut=date(2020, 1, 1),
    )
    data = FIXTURE_PDF.read_bytes()

    with (
        private_settings(tmp_path / "private"),
        patch("apps.imports.services.scan_with_clamav"),
        patch("apps.imports.services._enqueue_analysis") as enqueue,
        patch(
            "apps.imports.services.transaction.on_commit",
            side_effect=lambda callback: callback(),
        ),
    ):
        original = creer_import(actor, data, classe_cible_id=classe.pk, request_id="owner", ip=None)
        duplicate = creer_import(
            colleague, data, classe_cible_id=classe.pk, request_id="colleague", ip=None
        )

    assert duplicate.pk == original.pk
    assert original.importe_par_id == actor.pk
    enqueue.assert_called_once_with(original.pk)


@pytest.mark.django_db
def test_same_pdf_is_separate_for_another_class_and_unknown_target(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="dedupe-classes")
    other_class = Classe.unscoped.create(
        filiere=classe.filiere,
        niveau=classe.niveau,
        promotion=classe.promotion,
        nom="Digitalisation des services 3B",
        aliases=[],
        annee_academique=classe.annee_academique,
        est_active=True,
    )
    data = FIXTURE_PDF.read_bytes()

    with (
        private_settings(tmp_path / "private"),
        patch("apps.imports.services.scan_with_clamav"),
        patch("apps.imports.services._enqueue_analysis"),
        patch("apps.imports.services.transaction.on_commit", side_effect=lambda callback: None),
    ):
        targeted = creer_import(
            actor, data, classe_cible_id=classe.pk, request_id="class-a", ip=None
        )
        other_target = creer_import(
            actor, data, classe_cible_id=other_class.pk, request_id="class-b", ip=None
        )
        unknown_target = creer_import(
            actor, data, classe_cible_id=None, request_id="unknown", ip=None
        )

    assert len({targeted.pk, other_target.pk, unknown_target.pk}) == 3


@pytest.mark.django_db
def test_out_of_scope_class_duplicate_is_concealed(tmp_path: Path) -> None:
    owner, classe = make_director(suffix="dedupe-scope-owner")
    outsider, outsider_class = make_director(suffix="dedupe-scope-outsider")
    data = FIXTURE_PDF.read_bytes()

    with (
        private_settings(tmp_path / "private"),
        patch("apps.imports.services.scan_with_clamav"),
        patch("apps.imports.services._enqueue_analysis"),
        patch("apps.imports.services.transaction.on_commit", side_effect=lambda callback: None),
    ):
        existing = creer_import(owner, data, classe_cible_id=classe.pk, request_id="owner", ip=None)
        with pytest.raises(Http404):
            creer_import(
                outsider,
                data,
                classe_cible_id=classe.pk,
                request_id="outsider",
                ip=None,
            )

    assert ImportDocument.unscoped.filter(sha256=existing.sha256).count() == 1
    assert outsider_class.pk != classe.pk


@pytest.mark.rule("RG-08")
@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_upload_rejects_platform_admin_and_fails_closed_without_clamav(
    tmp_path: Path,
) -> None:
    admin = Utilisateur.objects.create_user(
        email="admin-import@example.test",
        password="Correct-Horse-29!",
        nom="Admin",
        role=Utilisateur.Role.ADMIN_PLATEFORME,
    )
    with pytest.raises(ImportPolicyViolation):
        creer_import(
            admin,
            FIXTURE_PDF.read_bytes(),
            classe_cible_id=None,
            request_id=REQUEST_ID,
            ip=None,
        )

    actor, classe = make_director(suffix="scanner")
    with (
        private_settings(tmp_path / "private"),
        override_settings(CLAMAV_HOST=""),
        patch("apps.imports.services._enqueue_analysis") as enqueue,
    ):
        with pytest.raises(ImportScannerUnavailable):
            creer_import(
                actor,
                FIXTURE_PDF.read_bytes(),
                classe_cible_id=classe.pk,
                request_id=REQUEST_ID,
                ip=None,
            )
    enqueue.assert_not_called()
    assert not ImportDocument.unscoped.exists()


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
@override_settings(IMPORT_LLM_PROVIDER="disabled")
def test_analysis_fails_closed_without_provider_then_retries_invalid_json(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="llm-failure")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)

        first = analyser_import(document.pk)
        assert first.etat == ImportDocument.Etat.FAILED
        assert first.code_erreur == "LLM_PROVIDER_UNCONFIGURED"
        assert first.tentatives_analyse == 1

        with (
            patch("apps.imports.services._enqueue_analysis") as enqueue,
            patch(
                "apps.imports.services.transaction.on_commit",
                side_effect=lambda callback: callback(),
            ),
        ):
            retried = relancer_import(
                actor,
                document.pk,
                request_id=REQUEST_ID,
                ip=None,
            )
        assert retried.etat == ImportDocument.Etat.UPLOADED
        enqueue.assert_called_once_with(document.pk)

        class InvalidClient:
            def extract(self, _document):
                return LLMResult(payload={"schema_version": "99"})

        failed = analyser_import(document.pk, llm_client=InvalidClient())

        assert failed.etat == ImportDocument.Etat.FAILED
        assert failed.code_erreur == "INVALID_LLM_RESULT"
        assert failed.tentatives_analyse == 2
        assert (
            AuditLog.objects.filter(action="IMPORT_ANALYSIS_FAILED", entity_id=document.pk).count()
            == 2
        )


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_success_uses_server_hash_and_stays_reviewable(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="llm-success", academic_year_label="2026-2027")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)
        payload = canonical_result()
        payload["document"]["source_sha256"] = "0" * 64

        class StubClient:
            def extract(self, pdf_document):
                assert pdf_document.page_count == 1
                return LLMResult(payload=payload, model="stub-model", prompt_version="ex-1.0")

        analyzed = analyser_import(document.pk, llm_client=StubClient())

        assert analyzed.etat == ImportDocument.Etat.NEEDS_REVIEW
        assert analyzed.resultat_json["document"]["source_sha256"] == document.sha256
        assert analyzed.modele_llm == "stub-model"
        assert analyzed.version_prompt == "ex-1.0"
        assert analyzed.tentatives_analyse == 1
        assert analyzed.etat not in {ImportDocument.Etat.CONFIRMED, ImportDocument.Etat.DISCARDED}
        assert AuditLog.objects.filter(
            action="IMPORT_ANALYSIS_STARTED", entity_id=document.pk
        ).exists()
        assert AuditLog.objects.filter(
            action="IMPORT_ANALYSIS_COMPLETED", entity_id=document.pk
        ).exists()


@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_upload_scans_before_pdf_parser_and_rejects_invalid_document(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="upload-invalid")
    with (
        private_settings(tmp_path / "private"),
        patch("apps.imports.services.scan_with_clamav") as scanner,
    ):
        with pytest.raises(ImportFileRejected) as rejected:
            creer_import(
                actor,
                b"not a PDF",
                classe_cible_id=classe.pk,
                request_id=REQUEST_ID,
                ip=None,
            )

    assert rejected.value.code == "INVALID_PDF"
    scanner.assert_called_once_with(b"not a PDF")
    assert not ImportDocument.unscoped.exists()


@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_upload_cleans_private_file_after_concurrent_database_conflict(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="upload-conflict")
    root = tmp_path / "private"
    storage = FileSystemStorage(location=root)
    with (
        private_settings(root),
        patch("apps.imports.services.scan_with_clamav"),
        patch("apps.imports.services._storage", return_value=storage),
        patch.object(ImportDocument.unscoped, "create", side_effect=IntegrityError("race")),
    ):
        with pytest.raises(ImportConflict, match="concurrent write"):
            creer_import(
                actor,
                FIXTURE_PDF.read_bytes(),
                classe_cible_id=classe.pk,
                request_id=REQUEST_ID,
                ip=None,
            )

    assert not list(root.rglob("*.pdf"))
    assert not ImportDocument.unscoped.exists()


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
@pytest.mark.parametrize(("prior_attempts", "retry_expected"), [(0, True), (2, False)])
def test_temporary_analysis_failure_obeys_bounded_retry_budget(
    tmp_path: Path,
    prior_attempts: int,
    retry_expected: bool,
) -> None:
    actor, classe = make_director(suffix=f"temporary-{prior_attempts}")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)
        if prior_attempts:
            document.tentatives_analyse = prior_attempts
            document.save(update_fields=("tentatives_analyse",))

        class TemporaryClient:
            def extract(self, _document):
                raise OSError("provider temporarily unavailable")

        if retry_expected:
            with pytest.raises(ImportRetryableError):
                analyser_import(document.pk, llm_client=TemporaryClient())
        else:
            result = analyser_import(document.pk, llm_client=TemporaryClient())
            assert result.etat == ImportDocument.Etat.FAILED
        document.refresh_from_db()
        assert document.etat == ImportDocument.Etat.FAILED
        assert document.tentatives_analyse == prior_attempts + 1
        assert document.code_erreur == "ANALYSIS_TEMPORARY_FAILURE"


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_blocks_an_inactive_class_without_calling_the_llm(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="analysis-inactive-class")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)
        classe.est_active = False
        classe.save(update_fields=("est_active",))

        class UnexpectedClient:
            def extract(self, _document):
                raise AssertionError("an inactive class must be blocked before LLM extraction")

        result = analyser_import(document.pk, llm_client=UnexpectedClient())

        assert result.etat == ImportDocument.Etat.BLOCKED
        assert result.anomalies_json[0]["code"] == "CLASS_NOT_ACTIVE"
        assert result.tentatives_analyse == 0


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_marks_revoked_actor_scope_inactive_actor_and_corrupt_file_failed(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="analysis-scope-revoked")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)
        assignment = Affectation.unscoped.get(utilisateur=actor)
        assignment.date_fin = date(2020, 1, 2)
        assignment.save(update_fields=("date_fin",))
        revoked = analyser_import(document.pk)
        assert revoked.etat == ImportDocument.Etat.FAILED
        assert revoked.code_erreur == "IMPORT_SCOPE_REVOKED"

        assignment.date_fin = None
        assignment.save(update_fields=("date_fin",))
        document.etat = ImportDocument.Etat.UPLOADED
        document.tentatives_analyse = 0
        document.save(update_fields=("etat", "tentatives_analyse"))
        actor.est_actif = False
        actor.save(update_fields=("est_actif",))
        inactive = analyser_import(document.pk)
        assert inactive.etat == ImportDocument.Etat.FAILED
        assert inactive.code_erreur == "IMPORT_ACTOR_INACTIVE"

        actor.est_actif = True
        actor.save(update_fields=("est_actif",))
        document.etat = ImportDocument.Etat.UPLOADED
        document.tentatives_analyse = 0
        document.save(update_fields=("etat", "tentatives_analyse"))
        Path(FileSystemStorage(location=root).path(document.fichier_chemin)).write_bytes(
            b"tampered"
        )
        corrupt = analyser_import(document.pk)
        assert corrupt.etat == ImportDocument.Etat.FAILED
        assert corrupt.code_erreur == "PRIVATE_FILE_HASH_MISMATCH"


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_rejects_hash_valid_invalid_pdf_and_enforces_attempt_ceiling(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="analysis-invalid-pdf")
    root = tmp_path / "private"
    with private_settings(root):
        invalid_pdf = store_import(
            actor=actor,
            classe=classe,
            root=root,
            source_bytes=b"not a PDF but matching hash",
        )
        rejected = analyser_import(invalid_pdf.pk)
        assert rejected.etat == ImportDocument.Etat.FAILED
        assert rejected.code_erreur == "INVALID_PDF"

        exhausted = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.FAILED,
            source_bytes=b"different exhausted upload",
        )
        exhausted.tentatives_analyse = 3
        exhausted.save(update_fields=("tentatives_analyse",))
        with pytest.raises(ImportConflict, match="maximum number"):
            analyser_import(exhausted.pk)

        discarded = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.DISCARDED,
            source_bytes=b"different discarded upload",
        )
        assert analyser_import(discarded.pk).etat == ImportDocument.Etat.DISCARDED


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_does_not_overwrite_a_concurrent_discard(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="analysis-concurrent-discard")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)

        class ConcurrentDiscardClient:
            def extract(self, _pdf_document):
                ImportDocument.unscoped.filter(pk=document.pk).update(
                    etat=ImportDocument.Etat.DISCARDED
                )
                return LLMResult(payload=canonical_result())

        result = analyser_import(document.pk, llm_client=ConcurrentDiscardClient())
        assert result.etat == ImportDocument.Etat.DISCARDED


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("metadata", "suffix"),
    [
        ("missing-cost", "missing-cost"),
        ("invalid-cost", "invalid-cost"),
        ("empty-prompt", "empty-prompt"),
    ],
)
def test_analysis_rejects_incomplete_llm_metadata(
    tmp_path: Path,
    metadata: str,
    suffix: str,
) -> None:
    actor, classe = make_director(suffix=f"analysis-metadata-{suffix}")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)

        class MetadataClient:
            def extract(self, _pdf_document):
                if metadata == "missing-cost":
                    return SimpleNamespace(
                        payload=canonical_result(),
                        model="test-model",
                        prompt_version="test-prompt",
                    )
                if metadata == "invalid-cost":
                    return LLMResult(
                        payload=canonical_result(),
                        model="test-model",
                        prompt_version="test-prompt",
                        estimated_cost="NaN",  # type: ignore[arg-type]
                    )
                return LLMResult(
                    payload=canonical_result(),
                    model="test-model",
                    prompt_version="  ",
                )

        result = analyser_import(document.pk, llm_client=MetadataClient())
        assert result.etat == ImportDocument.Etat.FAILED
        assert result.code_erreur == "INVALID_LLM_RESULT"


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_blocks_class_deactivated_before_result_commit(
    monkeypatch,
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="analysis-deactivation-race")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)

        def deactivate_after_evaluation(*args, **kwargs):
            result = _evaluate_canonical(*args, **kwargs)
            classe.est_active = False
            classe.save(update_fields=("est_active",))
            return result

        monkeypatch.setattr(
            "apps.imports.services._evaluate_canonical",
            deactivate_after_evaluation,
        )

        class StubClient:
            def extract(self, _pdf_document):
                return LLMResult(payload=canonical_result())

        result = analyser_import(document.pk, llm_client=StubClient())
        assert result.etat == ImportDocument.Etat.BLOCKED
        assert "CLASS_NOT_ACTIVE" in {item["code"] for item in result.anomalies_json}


@pytest.mark.rule("RG-14")
@pytest.mark.django_db
def test_analysis_marks_class_deactivated_during_extraction_unavailable(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="analysis-target-unavailable")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(actor=actor, classe=classe, root=root)

        class DeactivatingClient:
            def extract(self, _pdf_document):
                classe.est_active = False
                classe.save(update_fields=("est_active",))
                return LLMResult(payload=canonical_result())

        result = analyser_import(document.pk, llm_client=DeactivatingClient())
        assert result.etat == ImportDocument.Etat.FAILED
        assert result.code_erreur == "IMPORT_TARGET_UNAVAILABLE"


@pytest.mark.django_db
def test_system_failure_does_not_rewrite_a_terminal_import(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="system-failure-terminal")
    document = store_import(
        actor=actor,
        classe=classe,
        root=tmp_path / "private",
        state=ImportDocument.Etat.CONFIRMED,
        canonical=canonical_result(),
    )
    _system_failure(document.pk, code="SHOULD_NOT_OVERWRITE")
    document.refresh_from_db()
    assert document.etat == ImportDocument.Etat.CONFIRMED
    assert document.code_erreur == ""
    assert not AuditLog.objects.filter(
        action="IMPORT_ANALYSIS_FAILED",
        entity_id=document.pk,
        after__code_erreur="SHOULD_NOT_OVERWRITE",
    ).exists()


def test_llm_cost_and_metadata_are_validated_and_bounded() -> None:
    assert _llm_cost("0.125") == Decimal("0.125000")
    assert _llm_cost(None) is None
    for invalid in ("-1", "NaN", "not-a-number"):
        with pytest.raises(ValueError):
            _llm_cost(invalid)

    assert _metadata_text(None, max_length=5) == ""
    assert _metadata_text("  model-name ", max_length=5) == "model"
    with pytest.raises(ValueError):
        _metadata_text(123, max_length=5)


@pytest.mark.rule("RG-17")
@pytest.mark.rule("RG-18")
@pytest.mark.django_db
def test_review_saves_scoped_module_decision_alias_and_before_after_audit(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="review-alias")
    module = Module.unscoped.create(
        classe=classe,
        semestre=5,
        code="MOD-REVIEW",
        intitule_officiel="Marketing pilotage stratégique",
        intitule_normalise="marketing pilotage strategique",
        volume_minutes=1800,
    )
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.NEEDS_REVIEW,
            canonical=canonical_result(),
        )

        reviewed = revoir_import(
            actor,
            document.pk,
            {"modules": {"Gestion de projet en marketing": str(module.pk)}},
            request_id=REQUEST_ID,
            ip="192.0.2.11",
        )

        assert reviewed.decisions_humaines_json["revue_effectuee"] is True
        assert reviewed.decisions_humaines_json["modules"] == {
            "Gestion de projet en marketing": str(module.pk)
        }
        assert ModuleAlias.unscoped.filter(
            module=module,
            texte_normalise="gestion de projet en marketing",
        ).exists()
        audit = AuditLog.objects.get(action="IMPORT_REVIEWED", entity_id=document.pk)
        assert audit.before["decisions_humaines"]["modules"] == {}
        assert audit.after["decisions_humaines"]["modules"] == {
            "Gestion de projet en marketing": str(module.pk)
        }
        assert "fichier_chemin" not in audit.after


@pytest.mark.django_db
def test_review_rejects_unavailable_imports_and_conflicting_label_correction(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="review-conflicts")
    root = tmp_path / "private"
    uploaded = store_import(actor=actor, classe=classe, root=root)
    with pytest.raises(ImportConflict, match="not available for review"):
        revoir_import(
            actor,
            uploaded.pk,
            {},
            request_id=REQUEST_ID,
            ip=None,
        )

    no_canonical = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.BLOCKED,
        source_bytes=b"blocked without canonical result",
    )
    with pytest.raises(ImportConflict, match="not available for review"):
        revoir_import(
            actor,
            no_canonical.pk,
            {},
            request_id=REQUEST_ID,
            ip=None,
        )

    corrected = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.NEEDS_REVIEW,
        canonical=canonical_result(),
        source_bytes=b"corrected label conflict",
    )
    with pytest.raises(ImportValidationError, match="conflicting human selections"):
        revoir_import(
            actor,
            corrected.pk,
            {
                "modules": {
                    "Gestion de projet en marketing": str(uuid4()),
                    "Projet corrigé": str(uuid4()),
                },
                "libelles_modules": {"2026-11-16:S1": "Projet corrigé"},
            },
            request_id=REQUEST_ID,
            ip=None,
        )


@pytest.mark.rule("RG-13")
@pytest.mark.django_db
def test_retry_budget_and_discard_are_audited_without_deleting_source(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="retry-discard")
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.FAILED,
        )
        not_failed = store_import(
            actor=actor,
            classe=classe,
            root=root,
            source_bytes=b"uploaded imports cannot retry",
        )
        not_failed.classe_cible = None
        not_failed.save(update_fields=("classe_cible",))
        with pytest.raises(ImportConflict, match="Only a failed import"):
            relancer_import(actor, not_failed.pk, request_id=REQUEST_ID, ip=None)

        document.tentatives_analyse = 3
        document.save(update_fields=("tentatives_analyse",))

        with pytest.raises(ImportConflict, match="maximum number"):
            relancer_import(actor, document.pk, request_id=REQUEST_ID, ip=None)

        document.tentatives_analyse = 1
        document.save(update_fields=("tentatives_analyse",))
        discarded = abandonner_import(actor, document.pk, request_id=REQUEST_ID, ip=None)

        assert discarded.etat == ImportDocument.Etat.DISCARDED
        assert FileSystemStorage(location=root).exists(document.fichier_chemin)
        assert AuditLog.objects.filter(action="IMPORT_DISCARDED", entity_id=document.pk).exists()
        with pytest.raises(ImportConflict):
            abandonner_import(actor, document.pk, request_id=REQUEST_ID, ip=None)


@pytest.mark.rule("RG-10")
@pytest.mark.django_db
def test_import_confirmation_links_and_publishes_new_ep4_draft(tmp_path: Path) -> None:
    actor, classe = make_director(suffix="confirm-draft")
    client = APIClient()
    client.force_authenticate(actor)
    module_response = client.post(
        "/api/v1/referentiel/modules/",
        {
            "classe_id": str(classe.pk),
            "semestre": 5,
            "intitule_officiel": "Gestion de projet en marketing",
            "volume_minutes": 1800,
        },
        format="json",
    )
    assert module_response.status_code == 201, module_response.data
    module = Module.unscoped.get(pk=module_response.data["id"])
    root = tmp_path / "private"
    with private_settings(root):
        document = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.NEEDS_REVIEW,
            canonical=canonical_result(),
        )

        reviewed = revoir_import(
            actor,
            document.pk,
            {"modules": {"Gestion de projet en marketing": str(module.pk)}},
            request_id=REQUEST_ID,
            ip=None,
        )
        assert reviewed.decisions_humaines_json["revue_effectuee"] is True

        confirmed = confirmer_import(actor, document.pk, request_id=REQUEST_ID, ip=None)

        assert confirmed.document.etat == ImportDocument.Etat.CONFIRMED
        assert confirmed.programmation_version.source_document_id == document.pk
        assert confirmed.programmation_version.statut == ProgrammationVersion.Statut.OFFICIELLE
        assert confirmed.programmation_version.valide_par_id == actor.pk
        assert AuditLog.objects.filter(action="IMPORT_CONFIRMED", entity_id=document.pk).exists()
        teacher = Enseignant.objects.get(nom_normalise=normalize_text("N'DRI"))
        assert teacher.titre == "Dr"
        assert teacher.nom_complet == "N'DRI"
        assert teacher.statut == Enseignant.Statut.A_CONFIRMER
        assert ModuleEnseignant.objects.filter(
            module=module,
            enseignant=teacher,
            est_archive=False,
        ).exists()
        occurrence = SeanceVersion.unscoped.get(version=confirmed.programmation_version)
        assert occurrence.module_id == module.pk
        assert occurrence.enseignant_id == teacher.pk
        assert AuditLog.objects.filter(
            action="TEACHER_CANDIDATE_IMPORTED",
            entity="enseignant",
            entity_id=teacher.pk,
        ).exists()


@pytest.mark.rule("RG-21")
@pytest.mark.django_db
def test_import_confirmation_keeps_signed_schedule_revision_pending_director(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="confirm-revision")
    root = tmp_path / "private"
    with private_settings(root):
        previous = prepare_programmation_version(
            actor=actor,
            classe_id=classe.pk,
            annee_academique_id=classe.annee_academique_id,
            numero_semaine=1,
            date_debut=date(2026, 11, 16),
            date_fin=date(2026, 11, 21),
            sessions=(
                SessionInput(
                    date=date(2026, 11, 16),
                    heure_debut=time(9, 0),
                    heure_fin=time(10, 0),
                    module_id=None,
                    intitule_source="Ancien horaire",
                ),
            ),
            request_id=REQUEST_ID,
            ip=None,
        )
        previous = confirm_programmation_version(
            actor=actor,
            programmation_id=previous.programmation_id,
            version_id=previous.pk,
            request_id=REQUEST_ID,
            ip=None,
        )
        assert previous.statut == ProgrammationVersion.Statut.OFFICIELLE

        delegate = Utilisateur.objects.create_user(
            email="delegate-confirm-revision@example.test",
            password="Correct-Horse-29!",
            nom="Délégué QA",
            role=Utilisateur.Role.DELEGUE,
        )
        Affectation.unscoped.create(
            utilisateur=delegate,
            role=Affectation.Role.DELEGUE,
            classe=classe,
            date_debut=date(2020, 1, 1),
        )
        old_occurrence = SeanceVersion.unscoped.get(version=previous)
        signed_lot = DeclarationLot.unscoped.create(
            classe=classe,
            date=old_occurrence.date,
            delegue=delegate,
            methode_auth=DeclarationLot.MethodeAuth.MOT_DE_PASSE,
            cle_idempotence=uuid4(),
            contenu_hash="a" * 64,
        )
        Declaration.unscoped.create(
            seance_id=old_occurrence.seance_id,
            lot=signed_lot,
            statut=Declaration.Statut.NON_EFFECTUE,
            declare_par=delegate,
            signature_payload={"test": "signed revision guard"},
            signature_hash="b" * 64,
        )

        document = store_import(
            actor=actor,
            classe=classe,
            root=root,
            state=ImportDocument.Etat.NEEDS_REVIEW,
            canonical=canonical_result(),
            decisions={"revue_effectuee": True, "classe_id": str(classe.pk)},
        )
        confirmed = confirmer_import(actor, document.pk, request_id=REQUEST_ID, ip=None)

        assert confirmed.document.etat == ImportDocument.Etat.CONFIRMED
        assert confirmed.programmation_version.statut == ProgrammationVersion.Statut.A_VALIDER
        assert confirmed.programmation_version.source_document_id == document.pk
        assert confirmed.programmation_version.valide_par_id is None


@pytest.mark.django_db
def test_confirmation_rejects_missing_review_target_and_blocking_anomalies(
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix="confirm-preconditions")
    root = tmp_path / "private"
    missing_target = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.READY_FOR_REVIEW,
        canonical=canonical_result(),
        decisions={"revue_effectuee": True},
        source_bytes=b"missing target pdf",
    )
    missing_target.classe_cible = None
    missing_target.save(update_fields=("classe_cible",))
    with pytest.raises(ImportConflict, match="target class and canonical"):
        confirmer_import(actor, missing_target.pk, request_id=REQUEST_ID, ip=None)

    not_reviewed = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.READY_FOR_REVIEW,
        canonical=canonical_result(),
        source_bytes=b"not reviewed pdf",
    )
    with pytest.raises(ImportConflict, match="explicit human review"):
        confirmer_import(actor, not_reviewed.pk, request_id=REQUEST_ID, ip=None)

    blocked = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.NEEDS_REVIEW,
        canonical=canonical_result(),
        decisions={"revue_effectuee": True, "classe_id": str(classe.pk)},
        anomalies=[{"severity": "BLOQUANTE", "code": "V03"}],
        source_bytes=b"blocking anomaly pdf",
    )
    with pytest.raises(ImportConflict, match="Blocking schedule anomalies"):
        confirmer_import(actor, blocked.pk, request_id=REQUEST_ID, ip=None)

    unmatched_module = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.NEEDS_REVIEW,
        canonical=canonical_result(),
        decisions={"revue_effectuee": True, "classe_id": str(classe.pk)},
        anomalies=[{"severity": "ALERTE", "code": "V05_UNMATCHED_MODULE"}],
        source_bytes=b"unmatched official module pdf",
    )
    with pytest.raises(ImportConflict, match="Unmatched official modules"):
        confirmer_import(actor, unmatched_module.pk, request_id=REQUEST_ID, ip=None)

    inactive = store_import(
        actor=actor,
        classe=classe,
        root=root,
        state=ImportDocument.Etat.NEEDS_REVIEW,
        canonical=canonical_result(),
        decisions={"revue_effectuee": True, "classe_id": str(classe.pk)},
        source_bytes=b"inactive target pdf",
    )
    classe.est_active = False
    classe.save(update_fields=("est_active",))
    with pytest.raises(ImportConflict, match="target class is inactive"):
        confirmer_import(actor, inactive.pk, request_id=REQUEST_ID, ip=None)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (PlanningConflict("schedule conflict"), ImportConflict),
        (PlanningValidationError("invalid schedule"), ImportValidationError),
        (PolicyViolation("actor not allowed"), ImportPolicyViolation),
    ],
)
def test_confirmation_normalizes_ep4_service_failures(
    failure,
    expected,
    tmp_path: Path,
) -> None:
    actor, classe = make_director(suffix=f"confirm-error-{type(failure).__name__}")
    document = store_import(
        actor=actor,
        classe=classe,
        root=tmp_path / "private",
        state=ImportDocument.Etat.NEEDS_REVIEW,
        canonical=canonical_result(),
        decisions={"revue_effectuee": True, "classe_id": str(classe.pk)},
        source_bytes=f"planning error {type(failure).__name__}".encode(),
    )
    with patch("apps.imports.services.prepare_programmation_version", side_effect=failure):
        with pytest.raises(expected):
            confirmer_import(actor, document.pk, request_id=REQUEST_ID, ip=None)
