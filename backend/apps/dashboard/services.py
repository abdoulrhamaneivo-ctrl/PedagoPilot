"""Read-only dashboard use cases for an authenticated user's current scope."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from itertools import groupby
from typing import Any
from uuid import UUID

from django.db.models import Count, Q, QuerySet, Sum
from django.utils import timezone

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.dashboard.domain import (
    RAISONS_ATTENTION,
    STATUTS_NON_DISPENSES,
    DashboardFilters,
    normaliser_filtres,
    taux_pourcentage,
)
from apps.dashboard.selectors import (
    select_dashboard_calendar_rows,
    select_dashboard_latest_events,
    select_dashboard_modules,
    select_dashboard_occurrences,
    select_dashboard_progression_occurrences,
    validate_dashboard_filter_entities,
)
from apps.planning.models import SeanceVersion
from apps.progression.domain import OccurrenceProgression, ProgressionCalculee, calculer_progression
from apps.progression.models import FinModule
from apps.referentiel.models import Module
from apps.suivi.domain import BUSINESS_TIME_ZONE

MAX_SERIES_DATES = 366
MAX_SERIES_WEEKS = 104
MAX_MODULE_ROWS = 100
SESSION_STATUS_ORDER = (
    "NON_RENSEIGNE",
    "EFFECTUE",
    "NON_EFFECTUE",
    "ANNULE",
    "REPORTE",
    "PARTIEL",
)


def _scope_for_dashboard(actor: Utilisateur) -> Scope:
    """Build a server-derived scope and fail closed for unsupported actors."""
    if not actor.is_authenticated or not actor.is_active:
        raise PolicyViolation("Un utilisateur actif est requis.")
    if actor.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}:
        raise PolicyViolation("Ce tableau de bord n'est pas disponible pour ce rôle.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise PolicyViolation("Aucune affectation active ne donne accès au tableau de bord.")
    return scope


def _prepare(
    actor: Utilisateur,
    filters: Mapping[str, object] | DashboardFilters | None,
) -> tuple[Scope, DashboardFilters, datetime]:
    scope = _scope_for_dashboard(actor)
    normalized = normaliser_filtres(filters)
    validate_dashboard_filter_entities(scope, normalized)
    return scope, normalized, timezone.now()


def _aware_boundary(day: date, clock: time) -> datetime:
    """Build occurrence boundaries in the configured business timezone."""
    return datetime.combine(day, clock, tzinfo=BUSINESS_TIME_ZONE)


def _occurrence_progression(row: SeanceVersion) -> OccurrenceProgression:
    return OccurrenceProgression(
        duree_minutes=row.duree_minutes,
        statut_declaration=getattr(row, "statut_declaration_courante", None),
        debut=_aware_boundary(row.date, row.heure_debut),
        fin=_aware_boundary(row.date, row.heure_fin),
        type_seance=row.type_seance,
        fin_module_annoncee=row.fin_module_annoncee,
    )


def _latest_events(scope: Scope, module_ids: set[UUID]) -> dict[UUID, FinModule]:
    latest: dict[UUID, FinModule] = {}
    for event in select_dashboard_latest_events(scope, module_ids).iterator(chunk_size=1000):
        latest.setdefault(event.module_id, event)
    return latest


def _module_status(metrics: ProgressionCalculee, event: FinModule | None) -> str:
    """Map append-only FIN/REOUVERTURE history without updating Module.statut."""
    if event is not None:
        if event.type == FinModule.Type.FIN_NORMALE:
            return Module.Statut.TERMINE
        if event.type == FinModule.Type.FIN_ANTICIPEE:
            return Module.Statut.CLOTURE_EXCEPTIONNEL
        if event.type in {FinModule.Type.REOUVERTURE, FinModule.Type.REOUVERTURE_AUTO}:
            # A reopened course remains EN_COURS until one new effective
            # minute has accumulated after the snapshot recorded by the event.
            if metrics.effectue_minutes <= event.heures_effectuees_min:
                return Module.Statut.EN_COURS
    return metrics.statut_calcule


def _module_progressions(
    scope: Scope,
    filters: DashboardFilters,
    *,
    now: datetime,
) -> list[tuple[Module, ProgressionCalculee, str]]:
    modules = tuple(select_dashboard_modules(scope, filters))
    module_ids = {module.pk for module in modules}
    modules_by_id = {module.pk: module for module in modules}
    progressions: dict[UUID, ProgressionCalculee] = {}
    occurrence_rows = select_dashboard_progression_occurrences(scope, module_ids).iterator(
        chunk_size=1000
    )
    for module_id, module_occurrences in groupby(occurrence_rows, key=lambda row: row.module_id):
        module = modules_by_id.get(module_id)
        if module is None:
            continue
        progressions[module_id] = calculer_progression(
            module.volume_minutes,
            (_occurrence_progression(row) for row in module_occurrences),
            maintenant=now,
        )
    events = _latest_events(scope, module_ids)

    result: list[tuple[Module, ProgressionCalculee, str]] = []
    for module in modules:
        metrics = progressions.get(module.pk)
        if metrics is None:
            metrics = calculer_progression(module.volume_minutes, (), maintenant=now)
        event = events.get(module.pk)
        status = _module_status(metrics, event)
        if filters.statut_module is None or status == filters.statut_module:
            result.append((module, metrics, status))
    return result


def _session_rows(
    scope: Scope,
    filters: DashboardFilters,
    *,
    selected_module_ids: set[UUID],
) -> QuerySet[SeanceVersion]:
    rows = select_dashboard_occurrences(scope, filters)
    if filters.statut_module is not None:
        rows = rows.filter(module_id__in=selected_module_ids)
    return rows


def _metadata(filters: DashboardFilters, now: datetime) -> dict[str, object]:
    return {"filtres": filters.as_json(), "genere_le": now.isoformat()}


def _module_kpi(modules: list[tuple[Module, ProgressionCalculee, str]]) -> dict[str, Any]:
    status_counts = dict.fromkeys((status for status, _label in Module.Statut.choices), 0)
    non_dispensed = dict.fromkeys(STATUTS_NON_DISPENSES, 0)
    totals = {
        "volume_officiel_minutes": 0,
        "effectue_minutes": 0,
        "restant_minutes": 0,
        "depassement_minutes": 0,
        "heures_echues_programmees_minutes": 0,
        "ecart_effectue_vs_echu_minutes": 0,
        "capacite_future_minutes": 0,
    }
    for _module, metrics, status in modules:
        status_counts[status] += 1
        totals["volume_officiel_minutes"] += metrics.volume_minutes
        totals["effectue_minutes"] += metrics.effectue_minutes
        totals["restant_minutes"] += metrics.restant_minutes
        totals["depassement_minutes"] += metrics.depassement_minutes
        totals["heures_echues_programmees_minutes"] += metrics.heures_echues_programmees_minutes
        totals["ecart_effectue_vs_echu_minutes"] += metrics.ecart_effectue_vs_echu_minutes
        totals["capacite_future_minutes"] += metrics.capacite_future_minutes
        for status_key in non_dispensed:
            non_dispensed[status_key] += metrics.heures_non_dispensees_minutes_par_statut[
                status_key
            ]
    return {
        "total": len(modules),
        "par_statut": status_counts,
        **totals,
        "minutes_non_dispensees": non_dispensed,
    }


def _expired_filter(now: datetime) -> Q:
    local_now = timezone.localtime(now, BUSINESS_TIME_ZONE)
    # Occurrences store a local date/time pair; compare both components in
    # Africa/Abidjan rather than relying on the server's calendar timezone.
    return Q(date__lt=local_now.date()) | Q(
        date=local_now.date(), heure_fin__lte=local_now.time().replace(tzinfo=None)
    )


def _session_kpi(rows: QuerySet[SeanceVersion], *, now: datetime) -> dict[str, Any]:
    """Aggregate session counters and minutes in SQL for the AC-15 oracle."""
    expired = _expired_filter(now)
    aggregate = rows.aggregate(
        programmees=Count("pk"),
        echues=Count("pk", filter=expired),
        echues_declarees=Count("pk", filter=expired & Q(statut_declaration_courante__isnull=False)),
        effectuees=Count(
            "pk", filter=Q(statut_declaration_courante=SeanceVersion.StatutSuivi.EFFECTUE)
        ),
        non_renseignees=Count("pk", filter=expired & Q(statut_declaration_courante__isnull=True)),
        minutes_programmees=Sum("duree_minutes"),
        minutes_effectuees=Sum(
            "duree_minutes",
            filter=Q(statut_declaration_courante=SeanceVersion.StatutSuivi.EFFECTUE),
        ),
        **{
            f"minutes_{status.lower()}": Sum(
                "duree_minutes",
                filter=expired & Q(statut_declaration_courante=status),
            )
            for status in STATUTS_NON_DISPENSES
        },
    )
    expired_count = aggregate["echues"] or 0
    return {
        "programmees": aggregate["programmees"] or 0,
        "echues": expired_count,
        "echues_declarees": aggregate["echues_declarees"] or 0,
        "effectuees": aggregate["effectuees"] or 0,
        "non_renseignees": aggregate["non_renseignees"] or 0,
        "taux_declaration": (
            taux_pourcentage(aggregate["echues_declarees"] or 0, expired_count)
            if expired_count
            else None
        ),
        "minutes_programmees": aggregate["minutes_programmees"] or 0,
        "minutes_effectuees": aggregate["minutes_effectuees"] or 0,
        "minutes_non_dispensees": {
            status: aggregate[f"minutes_{status.lower()}"] or 0 for status in STATUTS_NON_DISPENSES
        },
    }


def dashboard_kpis(
    actor: Utilisateur,
    filters: Mapping[str, object] | DashboardFilters | None,
) -> dict[str, object]:
    """Return filtered session indicators and whole-course module aggregates."""
    scope, normalized, now = _prepare(actor, filters)
    modules = _module_progressions(scope, normalized, now=now)
    module_ids = {module.pk for module, _metrics, _status in modules}
    sessions = select_dashboard_occurrences(scope, normalized)
    if normalized.statut_module is not None:
        sessions = sessions.filter(module_id__in=module_ids)
    return {
        **_metadata(normalized, now),
        "seances": _session_kpi(sessions, now=now),
        "modules": _module_kpi(modules),
    }


def _series_modules(
    modules: list[tuple[Module, ProgressionCalculee, str]],
) -> list[dict[str, object]]:
    return [
        {
            "module_id": str(module.pk),
            "module": module.intitule_officiel,
            "classe_id": str(module.classe_id),
            "effectue_minutes": metrics.effectue_minutes,
            "volume_minutes": metrics.volume_minutes,
            "taux_effectue": taux_pourcentage(metrics.effectue_minutes, metrics.volume_minutes),
            "statut": status,
        }
        for module, metrics, status in modules[:MAX_MODULE_ROWS]
    ]


def _session_series(
    rows: QuerySet[SeanceVersion],
    *,
    now: datetime,
) -> dict[str, object]:
    """Build compact SQL-grouped series with bounded result transfer."""
    status_counts = dict.fromkeys(SESSION_STATUS_ORDER, 0)
    status_groups = rows.order_by().values("statut_declaration_courante")  # type: ignore[misc]
    status_groups = status_groups.annotate(nombre=Count("pk"))
    for item in status_groups.iterator(chunk_size=1000):
        status = item["statut_declaration_courante"] or "NON_RENSEIGNE"
        status_counts[status] += item["nombre"]

    non_dispensed = dict.fromkeys(STATUTS_NON_DISPENSES, 0)
    expired = _expired_filter(now)
    non_dispensed_groups = (
        rows.filter(expired)  # type: ignore[misc]  # selector annotates the current declaration
        .order_by()
        .values("statut_declaration_courante")
        .annotate(minutes=Sum("duree_minutes"))
    )
    for item in non_dispensed_groups.iterator(chunk_size=1000):
        status = item["statut_declaration_courante"]
        if status in non_dispensed:
            non_dispensed[status] += item["minutes"] or 0

    hour_groups = (
        rows.values("date")
        .annotate(
            minutes_programmees=Sum("duree_minutes"),
            minutes_effectuees=Sum(
                "duree_minutes", filter=Q(statut_declaration_courante="EFFECTUE")
            ),
        )
        .order_by("-date")
    )
    hour_rows = list(hour_groups[: MAX_SERIES_DATES + 1])
    hours_truncated = len(hour_rows) > MAX_SERIES_DATES
    hour_rows = list(reversed(hour_rows[:MAX_SERIES_DATES]))

    week_groups = (
        rows.values(
            "version__programmation__annee_academique_id",
            "version__programmation__annee_academique__libelle",
            "version__programmation__numero_semaine",
            "version__programmation__date_debut",
        )
        .annotate(
            minutes_programmees=Sum("duree_minutes"),
            minutes_effectuees=Sum(
                "duree_minutes", filter=Q(statut_declaration_courante="EFFECTUE")
            ),
        )
        .order_by(
            "-version__programmation__date_debut",
            "-version__programmation__annee_academique_id",
            "-version__programmation__numero_semaine",
        )
    )
    week_rows = list(week_groups[: MAX_SERIES_WEEKS + 1])
    weeks_truncated = len(week_rows) > MAX_SERIES_WEEKS
    week_rows = list(reversed(week_rows[:MAX_SERIES_WEEKS]))
    return {
        "heures": [
            {
                "date": item["date"].isoformat(),
                "minutes_programmees": item["minutes_programmees"] or 0,
                "minutes_effectuees": item["minutes_effectuees"] or 0,
            }
            for item in hour_rows
        ],
        "statuts": [
            {"statut": status, "nombre": status_counts[status]} for status in SESSION_STATUS_ORDER
        ],
        "heures_non_dispensees": [
            {"statut": status, "minutes": non_dispensed[status]} for status in STATUTS_NON_DISPENSES
        ],
        "evolution_hebdomadaire": [
            {
                "annee_id": str(item["version__programmation__annee_academique_id"]),
                "annee": item["version__programmation__annee_academique__libelle"],
                "semaine": item["version__programmation__numero_semaine"],
                "date_debut": item["version__programmation__date_debut"].isoformat(),
                "minutes_programmees": item["minutes_programmees"] or 0,
                "minutes_effectuees": item["minutes_effectuees"] or 0,
            }
            for item in week_rows
        ],
        "series_tronquee": hours_truncated or weeks_truncated,
    }


def dashboard_series(
    actor: Utilisateur,
    filters: Mapping[str, object] | DashboardFilters | None,
) -> dict[str, object]:
    """Return bounded, deterministic time series and whole-course module rows."""
    scope, normalized, now = _prepare(actor, filters)
    modules = _module_progressions(scope, normalized, now=now)
    module_ids = {module.pk for module, _metrics, _status in modules}
    sessions = _session_rows(scope, normalized, selected_module_ids=module_ids)
    return {
        **_metadata(normalized, now),
        **_session_series(sessions, now=now),
        "progression_modules": _series_modules(modules),
        "progression_modules_tronquee": len(modules) > MAX_MODULE_ROWS,
    }


def _attention_unreported(
    rows: QuerySet[SeanceVersion],
    *,
    cutoff: datetime,
) -> dict[UUID, tuple[int, datetime]]:
    by_module: dict[UUID, tuple[int, datetime]] = {}
    for row in rows.iterator(chunk_size=1000):
        if row.module_id is None or getattr(row, "statut_declaration_courante", None) is not None:
            continue
        finish = _aware_boundary(row.date, row.heure_fin)
        if finish < cutoff:
            previous = by_module.get(row.module_id)
            if previous is None:
                by_module[row.module_id] = (1, finish)
            else:
                by_module[row.module_id] = (previous[0] + 1, min(previous[1], finish))
    return by_module


def dashboard_attention(
    actor: Utilisateur,
    filters: Mapping[str, object] | DashboardFilters | None,
) -> dict[str, object]:
    """Return modules meeting configured attention conditions, read-only."""
    scope, normalized, now = _prepare(actor, filters)
    modules = _module_progressions(scope, normalized, now=now)
    module_ids = {module.pk for module, _metrics, _status in modules}
    session_rows = _session_rows(scope, normalized, selected_module_ids=module_ids)
    from apps.alerts.thresholds import get_alert_thresholds

    thresholds = get_alert_thresholds()
    delay_threshold = thresholds["ecart_progression_minutes"]
    unreported_hours = thresholds["sans_declaration_heures"]
    delayed_unreported = _attention_unreported(
        session_rows,
        cutoff=now - timedelta(hours=unreported_hours),
    )

    # D12: the under-capacity risk is unavailable until an administrator has
    # configured the class/semester academic calendar. No week number or end
    # date is inferred from schedule dates or from ISO-week conventions.
    calendars = {
        (calendar.classe_id, calendar.semestre): calendar
        for calendar in select_dashboard_calendar_rows(scope, module_ids)
    }
    capacity_in_semester: dict[UUID, int] = defaultdict(int)
    for occurrence in select_dashboard_progression_occurrences(scope, module_ids).iterator(
        chunk_size=1000
    ):
        if occurrence.module_id is None or occurrence.module is None:
            continue
        calendar = calendars.get(
            (occurrence.version.programmation.classe_id, occurrence.module.semestre)
        )
        if calendar is None:
            continue
        if occurrence.date < calendar.date_debut or (
            calendar.date_fin is not None and occurrence.date > calendar.date_fin
        ):
            continue
        if occurrence.date in calendar.jours_feries or occurrence.date in calendar.jours_sans_cours:
            continue
        if _aware_boundary(occurrence.date, occurrence.heure_debut) > now:
            capacity_in_semester[occurrence.module_id] += occurrence.duree_minutes

    rows: list[dict[str, object]] = []
    for module, metrics, status in modules:
        semester_capacity = (
            capacity_in_semester.get(module.pk, 0)
            if (module.classe_id, module.semestre) in calendars
            else None
        )
        reasons: list[str] = []
        if metrics.ecart_effectue_vs_echu_minutes <= -delay_threshold:
            reasons.append("RETARD_SUR_CALENDRIER")
        if semester_capacity is not None and metrics.restant_minutes > semester_capacity:
            reasons.append("RISQUE_NON_ACHEVEMENT")
        old_unreported = delayed_unreported.get(module.pk)
        old_unreported_count = old_unreported[0] if old_unreported is not None else 0
        oldest_finish = old_unreported[1] if old_unreported is not None else None
        if old_unreported_count:
            reasons.append("SEANCE_NON_RENSEIGNEE")
        if not reasons:
            continue

        rows.append(
            {
                "module_id": str(module.pk),
                "module": module.intitule_officiel,
                "classe_id": str(module.classe_id),
                "classe": module.classe.nom,
                "semestre": module.semestre,
                "volume_officiel_minutes": metrics.volume_minutes,
                "effectue_minutes": metrics.effectue_minutes,
                "restant_minutes": metrics.restant_minutes,
                "depassement_minutes": metrics.depassement_minutes,
                "ecart_effectue_vs_echu_minutes": metrics.ecart_effectue_vs_echu_minutes,
                "capacite_future_minutes": metrics.capacite_future_minutes,
                "capacite_future_semestre_minutes": semester_capacity,
                "taux_effectue": taux_pourcentage(metrics.effectue_minutes, metrics.volume_minutes),
                "statut": status,
                "raison_codes": [reason for reason in RAISONS_ATTENTION if reason in reasons],
                "seances_non_renseignees": old_unreported_count,
                "plus_ancienne_seance_non_renseignee_fin": (
                    oldest_finish.isoformat() if oldest_finish is not None else None
                ),
            }
        )

    # Selector ordering is deterministic; keep that order when bounding output.
    return {
        **_metadata(normalized, now),
        "seuil_retard_minutes": delay_threshold,
        "seuil_non_renseigne_heures": unreported_hours,
        "modules": rows[:MAX_MODULE_ROWS],
        "modules_tronques": len(rows) > MAX_MODULE_ROWS,
    }
