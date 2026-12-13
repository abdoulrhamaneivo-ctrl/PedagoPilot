"""Transactional creation, rendering, delivery, and purge of scoped reports."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.audit.models import AuditLog
from apps.audit.services import write_audit_entry
from apps.dashboard.domain import (
    RAISONS_ATTENTION,
    STATUTS_NON_DISPENSES,
    DashboardFilters,
    normaliser_filtres,
    taux_pourcentage,
)
from apps.dashboard.selectors import select_dashboard_calendar_rows
from apps.planning.models import SeanceVersion
from apps.progression.domain import OccurrenceProgression, ProgressionCalculee, calculer_progression
from apps.progression.models import ExamenEvenement, FinModule
from apps.progression.selectors import select_exam_events_for_modules
from apps.referentiel.models import Classe, Module
from apps.referentiel.selectors import select_classes
from apps.reports.domain import (
    ReportConflictError,
    ReportNotFoundError,
    ReportValidationError,
    normaliser_parametres,
)
from apps.reports.models import Rapport
from apps.reports.renderers import rendre_rapport
from apps.reports.selectors import (
    select_report_declarations,
    select_report_latest_module_events,
    select_report_modules,
    select_report_occurrences,
    select_report_progression_occurrences,
    select_report_scope_classes,
    select_report_version,
)
from apps.suivi.domain import BUSINESS_TIME_ZONE
from apps.suivi.selectors import annotate_followup_state, select_declarations, select_rattrapages

REPORT_SYNC_ROW_LIMIT = 2000
SIGNATURE_NOTICE = (
    "Les signatures des Délégués et les saisies administratives sont distinguées dans les lignes."
)
REPORT_TITLES = {
    Rapport.Type.BILAN_HEBDOMADAIRE: "Bilan hebdomadaire",
    Rapport.Type.BILAN_PERIODE: "Bilan de période",
    Rapport.Type.FICHE_MODULE: "Fiche module",
    Rapport.Type.RAPPORT_ENSEIGNANT: "Rapport enseignant",
    Rapport.Type.HEURES_NON_DISPENSEES: "Rapport des heures non dispensées",
    Rapport.Type.JOURNAL_DECLARATIONS: "Journal des déclarations signées",
    Rapport.Type.COMPARAISON: "Comparaison de semaines ou de versions",
}
SESSION_COLUMNS = [
    "ligne_type",
    "date",
    "semaine",
    "classe",
    "module",
    "enseignant",
    "seance",
    "heure_debut",
    "heure_fin",
    "statut",
    "origine_suivi",
    "nombre",
    "minutes",
    "observation",
    "indicateur",
    "valeur",
    "variation",
    "raison",
    "version",
    "signature_hash",
    "rectification",
    "acteur",
]
_COLUMN_LABELS = {
    "ligne_type": "Type de ligne",
    "date": "Date",
    "semaine": "Semaine",
    "classe": "Classe",
    "classe_id": "Identifiant classe",
    "module": "Module",
    "enseignant": "Enseignant",
    "seance": "Séance",
    "heure_debut": "Heure de début",
    "heure_fin": "Heure de fin",
    "statut": "Statut",
    "origine_suivi": "Origine du suivi",
    "nombre": "Nombre",
    "minutes": "Minutes",
    "observation": "Observation",
    "indicateur": "Indicateur",
    "valeur": "Valeur",
    "variation": "Variation",
    "heures_officielles": "Heures officielles",
    "heures_effectuees": "Heures effectuées",
    "heures_restantes": "Heures restantes",
    "professeurs": "Professeur(s)",
    "evaluation": "Évaluation",
    "raison": "Motif / détail",
    "version": "Version",
    "signature_hash": "Empreinte de signature",
    "rectification": "Rectification",
    "acteur": "Acteur",
}
_REPORT_COLUMNS = {
    Rapport.Type.BILAN_HEBDOMADAIRE: [
        "ligne_type",
        "date",
        "semaine",
        "classe",
        "module",
        "enseignant",
        "seance",
        "statut",
        "origine_suivi",
        "nombre",
        "minutes",
        "observation",
        "indicateur",
        "raison",
    ],
    Rapport.Type.BILAN_PERIODE: [
        "ligne_type",
        "classe",
        "module",
        "statut",
        "heures_officielles",
        "heures_effectuees",
        "heures_restantes",
        "professeurs",
        "evaluation",
        "nombre",
        "minutes",
        "indicateur",
        "valeur",
        "variation",
        "raison",
    ],
    Rapport.Type.FICHE_MODULE: [
        "ligne_type",
        "date",
        "classe",
        "module",
        "seance",
        "enseignant",
        "statut",
        "origine_suivi",
        "version",
        "minutes",
        "variation",
        "indicateur",
        "raison",
        "acteur",
    ],
    Rapport.Type.RAPPORT_ENSEIGNANT: [
        "ligne_type",
        "date",
        "semaine",
        "classe",
        "module",
        "enseignant",
        "seance",
        "heure_debut",
        "heure_fin",
        "statut",
        "origine_suivi",
        "nombre",
        "minutes",
        "indicateur",
    ],
    Rapport.Type.HEURES_NON_DISPENSEES: [
        "date",
        "classe",
        "module",
        "enseignant",
        "seance",
        "heure_debut",
        "heure_fin",
        "statut",
        "origine_suivi",
        "minutes",
        "observation",
    ],
    Rapport.Type.JOURNAL_DECLARATIONS: [
        "date",
        "classe",
        "seance",
        "statut",
        "nombre",
        "signature_hash",
        "rectification",
        "acteur",
    ],
    Rapport.Type.COMPARAISON: [
        "ligne_type",
        "date",
        "semaine",
        "classe",
        "module",
        "seance",
        "statut",
        "origine_suivi",
        "nombre",
        "minutes",
        "indicateur",
        "valeur",
        "variation",
        "raison",
        "version",
    ],
}


def _scope_for_actor(actor: Utilisateur) -> Scope:
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
    ):
        raise PolicyViolation("Un Directeur ou un Délégué actif est requis pour ce rapport.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("Aucune affectation active ne donne accès au rapport.")
    return scope


def _classes_for_request(
    scope: Scope,
    type_rapport: str,
    parametres: dict[str, Any],
) -> list[Classe]:
    if (
        type_rapport == Rapport.Type.COMPARAISON
        and parametres.get("mode_comparaison") == "VERSIONS"
    ):
        version_a, _ = select_report_version(scope, UUID(parametres["version_a"]))
        version_b, _ = select_report_version(scope, UUID(parametres["version_b"]))
        class_a = version_a.programmation.classe_id
        class_b = version_b.programmation.classe_id
        if class_a != class_b:
            raise ReportValidationError("Les deux versions doivent appartenir à la même classe.")
        if parametres.get("classe") not in (None, str(class_a)):
            raise ReportValidationError(
                "Le filtre classe ne correspond pas aux versions sélectionnées."
            )
        return [version_a.programmation.classe]

    classes = list(select_report_scope_classes(scope, parametres))
    if not classes:
        raise PolicyViolation("Aucune classe autorisée ne correspond aux filtres du rapport.")
    return classes


def _verify_complete_scope(scope: Scope, report: Rapport) -> None:
    saved_ids = _saved_report_class_ids(report)
    if not saved_ids:
        raise ReportNotFoundError
    authorized_ids = set(
        select_classes(scope).filter(pk__in=saved_ids).values_list("pk", flat=True)
    )
    if saved_ids != authorized_ids:
        raise ReportNotFoundError


def _saved_report_class_ids(report: Rapport) -> set[UUID]:
    """Read report class coverage through the unscoped auto-created join model."""
    relation = Rapport.classes_scope.through
    return set(relation.objects.filter(rapport_id=report.pk).values_list("classe_id", flat=True))


def lister_rapports(
    actor: Utilisateur,
    *,
    class_id: UUID | None = None,
    limit: int = 50,
) -> tuple[Rapport, ...]:
    """List recent reports created by this actor within their complete current scope."""
    scope = _scope_for_actor(actor)
    if class_id is not None and not select_classes(scope).filter(pk=class_id).exists():
        raise Http404

    query = Rapport.unscoped.filter(genere_par_id=actor.pk)
    if class_id is not None:
        query = query.filter(classes_scope__pk=class_id)
    reports = list(query.distinct().order_by("-cree_le", "id")[: min(max(limit, 1), 50)])
    if not reports:
        return ()

    relation = Rapport.classes_scope.through
    saved_by_id: dict[UUID, set[UUID]] = {report.pk: set() for report in reports}
    saved_class_rows = relation.objects.filter(rapport_id__in=saved_by_id).values_list(
        "rapport_id", "classe_id"
    )
    for report_id, saved_class_id in saved_class_rows:
        saved_by_id[report_id].add(saved_class_id)
    covered_ids = set().union(*saved_by_id.values())
    visible_ids = set(select_classes(scope).filter(pk__in=covered_ids).values_list("pk", flat=True))
    return tuple(
        report
        for report in reports
        if saved_by_id[report.pk]
        and saved_by_id[report.pk] == (saved_by_id[report.pk] & visible_ids)
    )


def _save_report_class_ids(report: Rapport, class_ids: Iterable[UUID]) -> None:
    """Persist the already-authorized scope snapshot without invoking Classe's scoped manager."""
    relation = Rapport.classes_scope.through
    relation.objects.bulk_create(
        [relation(rapport_id=report.pk, classe_id=class_id) for class_id in class_ids]
    )


def _request_hash(type_rapport: str, format_rapport: str, params: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"type": type_rapport, "format": format_rapport, "parametres": params},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _audit(
    *,
    actor_id: UUID | None,
    action: str,
    report: Rapport,
    request_id: str,
    ip: str | None,
    after: dict[str, Any],
) -> None:
    write_audit_entry(
        action=action,
        entity="rapport",
        entity_id=report.pk,
        request_id=request_id[:128] or f"report:{report.pk}",
        actor_id=actor_id,
        actor_type=AuditLog.ActorType.USER if actor_id is not None else AuditLog.ActorType.SYSTEM,
        after=after,
        ip=ip,
    )


def demander_rapport(
    actor: Utilisateur,
    *,
    type_rapport: str,
    format_rapport: str,
    parametres: Mapping[str, object],
    cle_idempotence: UUID,
    request_id: str,
    ip: str | None,
) -> Rapport:
    """Create an idempotent export request and render or enqueue it by row count."""
    scope = _scope_for_actor(actor)
    normalized = normaliser_parametres(type_rapport, format_rapport, parametres)
    class_ids = _classes_for_request(scope, type_rapport, normalized)
    payload_hash = _request_hash(type_rapport, format_rapport, normalized)

    existing = Rapport.unscoped.filter(
        genere_par_id=actor.pk, cle_idempotence=cle_idempotence
    ).first()
    if existing is not None:
        if existing.hash_requete != payload_hash:
            raise ReportConflictError
        _verify_complete_scope(scope, existing)
        return existing

    try:
        with transaction.atomic():
            report = Rapport.unscoped.create(
                genere_par=actor,
                type=type_rapport,
                format=format_rapport,
                parametres=normalized,
                cle_idempotence=cle_idempotence,
                hash_requete=payload_hash,
            )
            _save_report_class_ids(report, (classe.pk for classe in class_ids))
            _audit(
                actor_id=actor.pk,
                action="RAPPORT_DEMANDE",
                report=report,
                request_id=request_id,
                ip=ip,
                after={"type": type_rapport, "format": format_rapport, "classes": len(class_ids)},
            )
    except IntegrityError:
        existing = Rapport.unscoped.filter(
            genere_par_id=actor.pk,
            cle_idempotence=cle_idempotence,
        ).first()
        if existing is None:
            raise
        if existing.hash_requete != payload_hash:
            raise ReportConflictError from None
        _verify_complete_scope(scope, existing)
        return existing

    try:
        row_count = _count_report_rows(scope, report)
    except Exception:
        _mark_report_failed(report.pk, "GENERATION_ECHEC", request_id=request_id)
        return Rapport.unscoped.get(pk=report.pk)
    if row_count > REPORT_SYNC_ROW_LIMIT:
        Rapport.unscoped.filter(pk=report.pk).update(nombre_lignes=row_count)
        report.nombre_lignes = row_count
        transaction.on_commit(lambda: _enqueue_report(report.pk))
        return report

    _generate_report_for_report(report, scope, actor=actor, request_id=request_id, ip=ip)
    return Rapport.unscoped.get(pk=report.pk)


def _enqueue_report(report_id: UUID) -> None:
    from apps.reports.tasks import generate_report

    try:
        generate_report.delay(str(report_id))
    except Exception:
        # Do not log exception text; it can include transport configuration.
        _mark_report_failed(report_id, "GENERATION_ECHEC", request_id=f"report:{report_id}")


def _mark_report_failed(report_id: UUID, code: str, *, request_id: str) -> None:
    """Store a fixed failure code and an audit row without exception contents."""
    with transaction.atomic():
        report = Rapport.unscoped.select_for_update().filter(pk=report_id).first()
        if report is None or report.etat in {Rapport.Etat.TERMINE, Rapport.Etat.EXPIRE}:
            return
        report.etat = Rapport.Etat.ECHEC
        report.fichier_cle = ""
        report.genere_le = None
        report.expire_le = None
        report.code_erreur = code
        report.save(
            update_fields=(
                "etat",
                "fichier_cle",
                "genere_le",
                "expire_le",
                "code_erreur",
                "modifie_le",
            )
        )
        _audit(
            actor_id=None,
            action="RAPPORT_ECHEC_GENERATION",
            report=report,
            request_id=request_id,
            ip=None,
            after={"etat": report.etat, "code_erreur": code},
        )


def obtenir_rapport(
    actor: Utilisateur,
    rapport_id: UUID,
    *,
    request_id: str,
    ip: str | None,
) -> tuple[Rapport, Path | None]:
    """Return status or an authorized private-file path for the creator."""
    scope = _scope_for_actor(actor)
    report = Rapport.objects.for_scope(scope).filter(pk=rapport_id, genere_par_id=actor.pk).first()
    if report is None:
        raise ReportNotFoundError
    _verify_complete_scope(scope, report)
    if report.etat != Rapport.Etat.TERMINE:
        return report, None

    path = _report_path(report)
    if not path.is_file():
        raise ReportNotFoundError
    _audit(
        actor_id=actor.pk,
        action="RAPPORT_TELECHARGEMENT",
        report=report,
        request_id=request_id,
        ip=ip,
        after={"type": report.type, "format": report.format},
    )
    return report, path


def _report_root() -> Path:
    root = Path(settings.REPORTS_ROOT).expanduser().resolve()
    base = Path(settings.BASE_DIR).resolve()
    if root == base or base in root.parents:
        raise ImproperlyConfigured("REPORTS_ROOT must be outside the application/web root.")
    return root


def _report_path(report: Rapport) -> Path:
    if report.etat != Rapport.Etat.TERMINE or not report.fichier_cle:
        raise ReportNotFoundError
    # Database checks constrain this key to an opaque UUID and fixed extension.
    root = _report_root()
    path = (root / report.fichier_cle).resolve()
    if path.parent != root:
        raise ReportNotFoundError
    return path


def _write_private_artifact(report: Rapport, content: bytes) -> str:
    root = _report_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    extension = report.format.lower()
    final_key = f"{report.pk}.{extension}"
    fd, temp_name = tempfile.mkstemp(prefix=f".{report.pk}.", suffix=".tmp", dir=root)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, root / final_key)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return final_key


def _occurrence_count(scope: Scope, report: Rapport) -> int:
    params = report.parametres
    occurrences = select_report_occurrences(scope, params)
    if report.type == Rapport.Type.HEURES_NON_DISPENSEES:
        occurrences = cast(Any, occurrences).filter(
            statut_declaration_courante__in=STATUTS_NON_DISPENSES
        )
    return occurrences.count()


def _count_report_rows(scope: Scope, report: Rapport) -> int:
    report_type = report.type
    params = report.parametres
    if report_type == Rapport.Type.JOURNAL_DECLARATIONS:
        return select_report_declarations(scope, report).count()
    if report_type == Rapport.Type.FICHE_MODULE:
        module_id = UUID(params["module"])
        occurrences = select_report_progression_occurrences(scope, {module_id}).count()
        events = select_report_latest_module_events(scope, {module_id}).count()
        return occurrences + events + 1
    if report_type == Rapport.Type.COMPARAISON:
        if params["mode_comparaison"] == "SEMAINES":
            base = dict(params)
            base["semaine"] = params["semaine_a"]
            count_a = select_report_occurrences(scope, base).count()
            base["semaine"] = params["semaine_b"]
            return count_a + select_report_occurrences(scope, base).count()
        _, occurrences_a = select_report_version(scope, UUID(params["version_a"]))
        _, occurrences_b = select_report_version(scope, UUID(params["version_b"]))
        return occurrences_a.count() + occurrences_b.count() + 3
    count = _occurrence_count(scope, report)
    if report_type == Rapport.Type.BILAN_HEBDOMADAIRE:
        return count + len(_module_attention_rows(scope, params)) + 7
    if report_type == Rapport.Type.BILAN_PERIODE:
        return len(_period_summary(scope, params)[0]) + len(_module_progression_rows(scope, params))
    if report_type == Rapport.Type.RAPPORT_ENSEIGNANT:
        return count + 7
    return count


def _aware_boundary(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, tzinfo=BUSINESS_TIME_ZONE)


def _current_followup_details(
    scope: Scope,
    rows: list[SeanceVersion],
) -> dict[UUID, dict[str, str]]:
    """Describe the effective source separately from a Délégué's signature."""
    session_ids = {row.seance_id for row in rows}
    if not session_ids:
        return {}
    details: dict[UUID, dict[str, str]] = {}
    declarations = select_declarations(scope).filter(
        est_courante=True,
        seance_id__in=session_ids,
    )
    for item in declarations:
        details[item.seance_id] = {
            "observation": item.observation,
            "origine_suivi": "SIGNATURE_DELEGUE",
            "acteur": item.declare_par.nom,
        }
    for item in select_rattrapages(scope, seance_ids=session_ids).filter(est_courante=True):
        details[item.seance_id] = {
            "observation": item.observation,
            "origine_suivi": "RATTRAPAGE_ADMINISTRATIF",
            "acteur": item.lot.cree_par.nom,
        }
    return details


def _occurrence_row(
    row: SeanceVersion,
    details: Mapping[UUID, Mapping[str, str]] | None = None,
) -> dict[str, object]:
    status = getattr(row, "statut_declaration_courante", row.statut_suivi)
    followup = details.get(row.seance_id, {}) if details is not None else {}
    return {
        "ligne_type": "SEANCE",
        "date": row.date,
        "semaine": row.version.programmation.numero_semaine,
        "classe": row.version.programmation.classe.nom,
        "module": row.module.intitule_officiel if row.module_id is not None and row.module else "",
        "enseignant": row.enseignant.nom_complet
        if row.enseignant_id is not None and row.enseignant
        else row.enseignant_source,
        "seance": row.intitule_source,
        "heure_debut": row.heure_debut,
        "heure_fin": row.heure_fin,
        "statut": status or "NON_RENSEIGNE",
        "origine_suivi": followup.get(
            "origine_suivi",
            getattr(row, "origine_suivi_courant", "NON_RENSEIGNE"),
        ),
        "nombre": 1,
        "minutes": row.duree_minutes,
        "observation": followup.get("observation", ""),
        "version": row.version.numero_version,
        "acteur": followup.get("acteur", ""),
    }


def _summary_rows(rows: Iterable[dict[str, object]], label: str) -> list[dict[str, object]]:
    counts: Counter[str] = Counter()
    minutes: Counter[str] = Counter()
    total = 0
    for row in rows:
        status = str(row.get("statut", "NON_RENSEIGNE"))
        counts[status] += 1
        row_minutes = _as_integer(row.get("minutes"))
        minutes[status] += row_minutes
        total += row_minutes
    result = [
        {
            "ligne_type": "INDICATEUR",
            "indicateur": f"{label} · {status}",
            "statut": status,
            "nombre": counts[status],
            "minutes": minutes[status],
        }
        for status in ("EFFECTUE", "ANNULE", "REPORTE", "NON_EFFECTUE", "PARTIEL", "NON_RENSEIGNE")
    ]
    result.append(
        {
            "ligne_type": "INDICATEUR",
            "indicateur": f"{label} · TOTAL_MINUTES_PROGRAMMEES",
            "nombre": sum(counts.values()),
            "minutes": total,
        }
    )
    return result


def _as_integer(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _progression_for_module(
    scope: Scope,
    module: Module,
    *,
    now: datetime,
) -> tuple[ProgressionCalculee, str, list[FinModule]]:
    rows = select_report_progression_occurrences(scope, {module.pk})
    metrics = calculer_progression(
        module.volume_minutes,
        (
            OccurrenceProgression(
                duree_minutes=row.duree_minutes,
                statut_declaration=getattr(row, "statut_declaration_courante", None),
                debut=_aware_boundary(row.date, row.heure_debut),
                fin=_aware_boundary(row.date, row.heure_fin),
                type_seance=row.type_seance,
                fin_module_annoncee=row.fin_module_annoncee,
            )
            for row in rows
        ),
        maintenant=now,
    )
    events = list(
        select_report_latest_module_events(scope, {module.pk})
        .select_related("acteur")
        .order_by("le", "id")
    )
    status = metrics.statut_calcule
    if events:
        latest = events[-1]
        if latest.type == FinModule.Type.FIN_NORMALE:
            status = Module.Statut.TERMINE
        elif latest.type == FinModule.Type.FIN_ANTICIPEE:
            status = Module.Statut.CLOTURE_EXCEPTIONNEL
        elif latest.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}:
            status = (
                Module.Statut.EN_COURS
                if metrics.effectue_minutes <= latest.heures_effectuees_min
                else metrics.statut_calcule
            )
    return metrics, status, events


def _module_progression_rows(scope: Scope, params: dict[str, Any]) -> list[dict[str, object]]:
    now = timezone.now()
    module_dimensions = {
        key: params[key]
        for key in ("classe", "annee", "semestre", "filiere", "promotion", "module")
        if key in params
    }
    # Period bounds select the activity rows below, not the module catalogue:
    # reported progress stays cumulative on the current official schedule.
    modules = list(select_report_modules(scope, module_dimensions).select_related("classe"))
    module_ids = {module.pk for module in modules}
    teacher_names: dict[UUID, set[str]] = defaultdict(set)
    for occurrence in select_report_progression_occurrences(scope, module_ids).select_related(
        "enseignant"
    ):
        if occurrence.module_id and occurrence.enseignant_id and occurrence.enseignant:
            name = occurrence.enseignant.nom_complet.strip()
            if name:
                teacher_names[occurrence.module_id].add(name)
    latest_exam_by_module: dict[UUID, ExamenEvenement] = {}
    for event in select_exam_events_for_modules(scope, module_ids):
        latest_exam_by_module[event.module_id] = event
    result: list[dict[str, object]] = []
    for module in modules:
        metrics, status, _events = _progression_for_module(scope, module, now=now)
        latest_exam = latest_exam_by_module.get(module.pk)
        evaluation = "Non programmé"
        if latest_exam is not None:
            evaluation = {
                ExamenEvenement.Type.PROGRAMME: f"Programmé le {latest_exam.date:%d/%m/%Y}",
                ExamenEvenement.Type.REPROGRAMME: f"Reprogrammé le {latest_exam.date:%d/%m/%Y}",
                ExamenEvenement.Type.COMPOSE: "Composé",
                ExamenEvenement.Type.ANNULE: "Annulé",
            }[latest_exam.type]
        result.append(
            {
                "ligne_type": "MODULE",
                "classe": module.classe.nom,
                "classe_id": str(module.classe_id),
                "module": module.intitule_officiel,
                "indicateur": "PROGRESSION_CUMULEE",
                "valeur": status,
                "statut": status,
                "nombre": metrics.effectue_minutes,
                "minutes": metrics.effectue_minutes,
                "variation": metrics.volume_minutes,
                "heures_officielles": (Decimal(metrics.volume_minutes) / Decimal(60)).quantize(
                    Decimal("0.01")
                ),
                "heures_effectuees": (Decimal(metrics.effectue_minutes) / Decimal(60)).quantize(
                    Decimal("0.01")
                ),
                "heures_restantes": (Decimal(metrics.restant_minutes) / Decimal(60)).quantize(
                    Decimal("0.01")
                ),
                "professeurs": ", ".join(
                    sorted(teacher_names.get(module.pk, set()), key=str.casefold)
                )
                or "Non renseigné",
                "evaluation": evaluation,
                "raison": (
                    f"restant={metrics.restant_minutes}; dépassement={metrics.depassement_minutes}"
                ),
            }
        )
    return result


def _module_attention_rows(scope: Scope, params: dict[str, Any]) -> list[dict[str, object]]:
    """Recompute dashboard attention indicators from scoped selectors and domain rules."""
    now = timezone.now()
    from apps.alerts.thresholds import get_alert_thresholds

    thresholds = get_alert_thresholds()
    delay_threshold = thresholds["ecart_progression_minutes"]
    unreported_cutoff = now - timedelta(hours=thresholds["sans_declaration_heures"])
    result: list[dict[str, object]] = []
    modules = list(select_report_modules(scope, params).select_related("classe"))
    module_ids = {module.pk for module in modules}
    unreported_by_module: dict[UUID, list[SeanceVersion]] = defaultdict(list)
    selected_occurrences = select_report_occurrences(scope, params).filter(module_id__in=module_ids)
    for occurrence in selected_occurrences:
        finish = _aware_boundary(occurrence.date, occurrence.heure_fin)
        if (
            getattr(occurrence, "statut_declaration_courante", None) is None
            and finish < unreported_cutoff
            and occurrence.module_id is not None
        ):
            unreported_by_module[occurrence.module_id].append(occurrence)

    calendars = {
        (calendar.classe_id, calendar.semestre): calendar
        for calendar in select_dashboard_calendar_rows(scope, module_ids)
    }
    future_capacity: dict[UUID, int] = defaultdict(int)
    for occurrence in select_report_progression_occurrences(scope, module_ids):
        if occurrence.module_id is None or occurrence.module is None:
            continue
        calendar = calendars.get(
            (occurrence.version.programmation.classe_id, occurrence.module.semestre)
        )
        if (
            calendar is None
            or occurrence.date < calendar.date_debut
            or (calendar.date_fin is not None and occurrence.date > calendar.date_fin)
        ):
            continue
        if occurrence.date in calendar.jours_feries or occurrence.date in calendar.jours_sans_cours:
            continue
        if _aware_boundary(occurrence.date, occurrence.heure_debut) > now:
            future_capacity[occurrence.module_id] += occurrence.duree_minutes

    for module in modules:
        metrics, status, _events = _progression_for_module(scope, module, now=now)
        reasons: list[str] = []
        if metrics.ecart_effectue_vs_echu_minutes <= -delay_threshold:
            reasons.append("RETARD_SUR_CALENDRIER")
        unreported = unreported_by_module.get(module.pk, [])
        calendar = calendars.get((module.classe_id, module.semestre))
        semester_capacity = future_capacity.get(module.pk, 0) if calendar is not None else None
        if semester_capacity is not None and metrics.restant_minutes > semester_capacity:
            reasons.append("RISQUE_NON_ACHEVEMENT")
        if unreported:
            reasons.append("SEANCE_NON_RENSEIGNEE")
        if not reasons:
            continue
        result.append(
            {
                "ligne_type": "MODULE_A_SURVEILLER",
                "classe": module.classe.nom,
                "module": module.intitule_officiel,
                "statut": status,
                "minutes": metrics.restant_minutes,
                "variation": semester_capacity,
                "indicateur": "MODULE_A_SURVEILLER",
                "raison": [reason for reason in RAISONS_ATTENTION if reason in reasons],
                "nombre": len(unreported),
                "valeur": taux_pourcentage(metrics.effectue_minutes, metrics.volume_minutes),
            }
        )
    return result


def _week_comparison_rows(scope: Scope, params: dict[str, Any]) -> list[dict[str, object]]:
    query_a = dict(params)
    query_a["semaine"] = params["semaine_a"]
    query_b = dict(params)
    query_b["semaine"] = params["semaine_b"]
    rows_a = list(
        select_report_occurrences(scope, query_a).select_related("version__programmation__classe")
    )
    rows_b = list(
        select_report_occurrences(scope, query_b).select_related("version__programmation__classe")
    )
    details = _current_followup_details(scope, [*rows_a, *rows_b])
    return _compare_occurrence_sets(
        rows_a,
        rows_b,
        label_a=f"S{params['semaine_a']}",
        label_b=f"S{params['semaine_b']}",
        details=details,
    )


def _version_comparison_rows(scope: Scope, params: dict[str, Any]) -> list[dict[str, object]]:
    version_a, query_a = select_report_version(scope, UUID(params["version_a"]))
    version_b, query_b = select_report_version(scope, UUID(params["version_b"]))
    if version_a.programmation.classe_id != version_b.programmation.classe_id:
        raise ValueError("Les deux versions doivent appartenir à la même classe.")
    rows_a = list(
        annotate_followup_state(scope, query_a).select_related("version__programmation__classe")
    )
    rows_b = list(
        annotate_followup_state(scope, query_b).select_related("version__programmation__classe")
    )
    details = _current_followup_details(scope, [*rows_a, *rows_b])
    return _compare_occurrence_sets(
        rows_a,
        rows_b,
        label_a=f"v{version_a.numero_version}",
        label_b=f"v{version_b.numero_version}",
        details=details,
    )


def _compare_occurrence_sets(
    rows_a: list[SeanceVersion],
    rows_b: list[SeanceVersion],
    *,
    label_a: str,
    label_b: str,
    details: Mapping[UUID, Mapping[str, str]] | None = None,
) -> list[dict[str, object]]:
    by_id_a = {row.seance_id: row for row in rows_a}
    by_id_b = {row.seance_id: row for row in rows_b}
    result: list[dict[str, object]] = []
    total_a = sum(row.duree_minutes for row in rows_a)
    total_b = sum(row.duree_minutes for row in rows_b)
    for label, value in ((label_a, total_a), (label_b, total_b)):
        result.append(
            {
                "ligne_type": "INDICATEUR",
                "indicateur": f"{label} · MINUTES_PROGRAMMEES",
                "valeur": value,
                "minutes": value,
                "nombre": len(rows_a) if label == label_a else len(rows_b),
            }
        )
    result.append(
        {
            "ligne_type": "INDICATEUR",
            "indicateur": "VARIATION_MINUTES",
            "valeur": total_b - total_a,
            "variation": total_b - total_a,
            "minutes": total_b - total_a,
        }
    )
    for session_id in sorted(by_id_a.keys() | by_id_b.keys(), key=str):
        left = by_id_a.get(session_id)
        right = by_id_b.get(session_id)
        if left is None:
            kind, shown = "AJOUTEE", right
        elif right is None:
            kind, shown = "SUPPRIMEE", left
        elif _occurrence_signature(left) != _occurrence_signature(right):
            kind, shown = "MODIFIEE", right
        else:
            continue
        if shown is None:
            continue
        row = _occurrence_row(shown, details)
        row["ligne_type"] = kind
        row["raison"] = f"{label_a} → {label_b}"
        result.append(row)
    return result


def _occurrence_signature(row: SeanceVersion) -> tuple[object, ...]:
    return (
        row.date,
        row.heure_debut,
        row.heure_fin,
        row.module_id,
        row.enseignant_id,
        row.intitule_source,
        row.duree_minutes,
    )


def _period_filters(params: dict[str, Any], start: date, end: date) -> DashboardFilters:
    values = {
        key: value
        for key, value in params.items()
        if key not in {"mode_comparaison", "semaine_a", "semaine_b", "version_a", "version_b"}
    }
    values["du"] = start.isoformat()
    values["au"] = end.isoformat()
    return normaliser_filtres(values)


def _period_summary(scope: Scope, params: dict[str, Any]) -> tuple[list[dict[str, object]], int]:
    start = date.fromisoformat(params["du"])
    end = date.fromisoformat(params["au"])
    days = (end - start).days + 1
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=days - 1)
    current_params = dict(params)
    current_filters = _period_filters(current_params, start, end)
    previous_filters = _period_filters(current_params, previous_start, previous_end)
    current_query = select_report_occurrences(scope, current_filters.as_json())
    previous_query = select_report_occurrences(scope, previous_filters.as_json())
    current_summary = _aggregate_by_status(current_query)
    previous_summary = _aggregate_by_status(previous_query)
    result: list[dict[str, object]] = []
    for label, summary in (
        ("PERIODE_COURANTE", current_summary),
        ("PERIODE_PRECEDENTE", previous_summary),
    ):
        for status, (count, minutes) in summary.items():
            result.append(
                {
                    "ligne_type": "INDICATEUR",
                    "indicateur": f"{label} · {status}",
                    "statut": status,
                    "nombre": count,
                    "minutes": minutes,
                }
            )
    for status in current_summary.keys() | previous_summary.keys():
        count_delta = (
            current_summary.get(status, (0, 0))[0] - previous_summary.get(status, (0, 0))[0]
        )
        minute_delta = (
            current_summary.get(status, (0, 0))[1] - previous_summary.get(status, (0, 0))[1]
        )
        result.append(
            {
                "ligne_type": "VARIATION",
                "indicateur": status,
                "variation": count_delta,
                "minutes": minute_delta,
            }
        )
    return result, current_query.count()


def _aggregate_by_status(
    queryset: Any,
) -> dict[str, tuple[int, int]]:
    """Aggregate one filtered period in SQL; E/R module metrics stay cumulative elsewhere."""
    aggregate_fields: dict[str, Any] = {"total": Count("pk")}
    for status in ("EFFECTUE", "ANNULE", "REPORTE", "NON_EFFECTUE", "PARTIEL"):
        predicate = Q(statut_declaration_courante=status)
        aggregate_fields[f"count_{status}"] = Count("pk", filter=predicate)
        aggregate_fields[f"minutes_{status}"] = Sum("duree_minutes", filter=predicate)
    aggregate_fields["count_NON_RENSEIGNE"] = Count(
        "pk", filter=Q(statut_declaration_courante__isnull=True)
    )
    aggregate_fields["minutes_NON_RENSEIGNE"] = Sum(
        "duree_minutes", filter=Q(statut_declaration_courante__isnull=True)
    )
    values = queryset.aggregate(**aggregate_fields)
    return {
        status: (
            values[f"count_{status}"] or 0,
            values[f"minutes_{status}"] or 0,
        )
        for status in (*STATUTS_NON_DISPENSES, "EFFECTUE", "NON_RENSEIGNE")
    }


def _build_report_rows(
    scope: Scope,
    report: Rapport,
    actor: Utilisateur,
) -> tuple[list[str], list[dict[str, object]]]:
    params = report.parametres
    report_type = report.type
    if report_type == Rapport.Type.JOURNAL_DECLARATIONS:
        declaration_rows: list[dict[str, object]] = []
        for declaration in select_report_declarations(scope, report):
            declaration_rows.append(
                {
                    "ligne_type": "SIGNATURE",
                    "date": timezone.localtime(declaration.declare_le, BUSINESS_TIME_ZONE),
                    "classe": declaration.lot.classe.nom,
                    "seance": str(declaration.seance_id),
                    "statut": declaration.statut,
                    "nombre": declaration.version,
                    "signature_hash": declaration.signature_hash,
                    "rectification": (
                        f"{declaration.rectifie_declaration_id}: {declaration.motif_rectification}"
                        if declaration.rectifie_declaration_id
                        else ""
                    ),
                    "acteur": declaration.declare_par.nom,
                }
            )
        columns = [
            "date",
            "classe",
            "seance",
            "statut",
            "nombre",
            "signature_hash",
            "rectification",
            "acteur",
        ]
        return columns, declaration_rows

    if report_type == Rapport.Type.FICHE_MODULE:
        module_id = UUID(params["module"])
        module = next(iter(select_report_modules(scope, params).select_related("classe")), None)
        if module is None or module.pk != module_id:
            raise ReportNotFoundError
        metrics, module_status, events = _progression_for_module(scope, module, now=timezone.now())
        module_rows: list[dict[str, object]] = [
            {
                "ligne_type": "SYNTHESE_MODULE",
                "classe": module.classe.nom,
                "module": module.intitule_officiel,
                "statut": module_status,
                "indicateur": "VOLUME_OFFICIEL_MINUTES",
                "valeur": metrics.volume_minutes,
                "minutes": metrics.effectue_minutes,
                "variation": metrics.restant_minutes,
                "raison": f"dépassement={metrics.depassement_minutes}",
            }
        ]
        occurrences = list(
            select_report_progression_occurrences(scope, {module_id}).select_related(
                "version__programmation__classe", "module", "enseignant"
            )
        )
        details = _current_followup_details(scope, occurrences)
        for occurrence in occurrences:
            module_rows.append(_occurrence_row(occurrence, details))
        for event in events:
            module_rows.append(
                {
                    "ligne_type": "EVENEMENT_MODULE",
                    "date": event.le,
                    "classe": module.classe.nom,
                    "module": module.intitule_officiel,
                    "statut": event.type,
                    "minutes": event.heures_effectuees_min,
                    "variation": event.heures_restantes_min,
                    "raison": event.observation_ou_justification,
                    "acteur": event.acteur.nom if event.acteur_id and event.acteur else "SYSTEME",
                }
            )
        return SESSION_COLUMNS, module_rows

    if report_type == Rapport.Type.COMPARAISON:
        if params["mode_comparaison"] == "SEMAINES":
            return SESSION_COLUMNS, _week_comparison_rows(scope, params)
        return SESSION_COLUMNS, _version_comparison_rows(scope, params)

    if report_type == Rapport.Type.BILAN_PERIODE:
        period_rows, _ = _period_summary(scope, params)
        # Date filters apply to period comparison; module progression remains
        # cumulative over each module's current official calendar (EP-7 decision).
        period_rows.extend(_module_progression_rows(scope, params))
        return SESSION_COLUMNS, period_rows

    occurrence_query = cast(Any, select_report_occurrences(scope, params)).select_related(
        "version__programmation__classe", "module", "enseignant"
    )
    if report_type == Rapport.Type.HEURES_NON_DISPENSEES:
        occurrence_query = occurrence_query.filter(
            statut_declaration_courante__in=STATUTS_NON_DISPENSES
        )
    occurrence_rows: list[SeanceVersion] = list(occurrence_query)
    followup_details = _current_followup_details(scope, occurrence_rows)
    report_rows = [_occurrence_row(row, followup_details) for row in occurrence_rows]

    if report_type == Rapport.Type.BILAN_HEBDOMADAIRE:
        summary_rows = _summary_rows(report_rows, "SEMAINE")
        summary_rows.extend(_module_attention_rows(scope, params))
        report_rows = summary_rows + report_rows
    if report_type == Rapport.Type.RAPPORT_ENSEIGNANT:
        report_rows = _summary_rows(report_rows, "ENSEIGNANT") + report_rows
    return SESSION_COLUMNS, report_rows


def _generate_report_for_report(
    report: Rapport,
    scope: Scope,
    *,
    actor: Utilisateur,
    request_id: str,
    ip: str | None,
) -> bool:
    _verify_complete_scope(scope, report)
    report.etat = Rapport.Etat.EN_COURS
    report.save(update_fields=("etat", "modifie_le"))
    try:
        _columns, rows = _build_report_rows(scope, report, actor)
        columns = _REPORT_COLUMNS[Rapport.Type(report.type)]
        now = timezone.now()
        metadata: dict[str, object] = {
            "genere_le": timezone.localtime(now, BUSINESS_TIME_ZONE).isoformat(timespec="seconds"),
            "auteur": actor.nom,
            "filtres": report.parametres,
            "version_application": settings.SPECTACULAR_SETTINGS.get("VERSION", ""),
            "mention_signature": SIGNATURE_NOTICE,
        }
        if report.type == Rapport.Type.BILAN_PERIODE and report.format == Rapport.Format.XLSX:
            metadata["classes"] = [
                {
                    "id": str(classe.pk),
                    "nom": classe.nom,
                    "promotion": classe.promotion,
                    "filiere": classe.filiere.nom,
                    "annee": classe.annee_academique.libelle,
                }
                for classe in select_report_scope_classes(scope, report.parametres).select_related(
                    "filiere", "annee_academique"
                )
            ]
        title = REPORT_TITLES[Rapport.Type(report.type)]
        localized_columns = [
            _COLUMN_LABELS.get(column, column.replace("_", " ").capitalize()) for column in columns
        ]
        localized_rows = [
            {
                _COLUMN_LABELS.get(column, column.replace("_", " ").capitalize()): value
                for column, value in row.items()
            }
            for row in rows
        ]
        content = rendre_rapport(
            type_rapport=report.type,
            format_rapport=report.format,
            titre=title,
            metadata=metadata,
            colonnes=localized_columns,
            lignes=localized_rows,
        )
        file_key = _write_private_artifact(report, content)
        with transaction.atomic():
            locked = Rapport.unscoped.select_for_update().get(pk=report.pk)
            locked.fichier_cle = file_key
            locked.nombre_lignes = len(rows)
            locked.etat = Rapport.Etat.TERMINE
            locked.code_erreur = ""
            locked.genere_le = now
            # D8 retains all data indefinitely after archival; report files
            # are never assigned an expiry deadline or removed by this worker.
            locked.expire_le = None
            locked.save(
                update_fields=(
                    "fichier_cle",
                    "nombre_lignes",
                    "etat",
                    "code_erreur",
                    "genere_le",
                    "expire_le",
                    "modifie_le",
                )
            )
            _audit(
                actor_id=None,
                action="RAPPORT_GENERE",
                report=locked,
                request_id=request_id,
                ip=None,
                after={"type": locked.type, "format": locked.format, "lignes": len(rows)},
            )
        return True
    except ReportNotFoundError:
        _mark_report_failed(report.pk, "SCOPE_REVOKED", request_id=request_id)
        return False
    except Exception:
        # Keep only a fixed non-sensitive failure code; never log content or exception text.
        _mark_report_failed(report.pk, "GENERATION_ECHEC", request_id=request_id)
        return False


def generer_rapport(rapport_id: UUID | str) -> bool:
    """Regenerate a pending report only while its creator's scope remains valid."""
    try:
        parsed_id = UUID(str(rapport_id))
    except (TypeError, ValueError):
        return False
    with transaction.atomic():
        report = Rapport.unscoped.select_for_update().filter(pk=parsed_id).first()
        if report is None or report.etat != Rapport.Etat.EN_ATTENTE:
            return False
        report.etat = Rapport.Etat.EN_COURS
        report.save(update_fields=("etat", "modifie_le"))
    actor = Utilisateur.objects.filter(pk=report.genere_par_id, est_actif=True).first()
    if actor is None:
        _mark_report_failed(parsed_id, "SCOPE_REVOKED", request_id=f"report:{parsed_id}")
        return False
    try:
        scope = _scope_for_actor(actor)
        _verify_complete_scope(scope, report)
    except (PolicyViolation, ReportNotFoundError):
        _mark_report_failed(parsed_id, "SCOPE_REVOKED", request_id=f"report:{parsed_id}")
        return False
    # _generate_report_for_report transitions through EN_COURS idempotently.
    return _generate_report_for_report(
        report,
        scope,
        actor=actor,
        request_id=f"report:{report.pk}",
        ip=None,
    )


def purger_rapports_expires(*, now: datetime | None = None) -> int:
    """Deprecated retention hook; D8 forbids deleting or expiring reports."""
    del now
    return 0


def _expire_report(report: Rapport, *, request_id: str) -> Rapport:
    """Compatibility shim for old callers; never removes or hides a report."""
    del request_id
    return report
