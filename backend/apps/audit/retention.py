"""Logical archival for retained application records (D8)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.db.models import QuerySet
from django.utils import timezone

from apps.accounts.models import Affectation, Utilisateur
from apps.alerts.models import Alerte, AlerteEmail
from apps.assistant.models import Conversation, MessageIA
from apps.audit.models import ArchiveEntry, AuditLog
from apps.imports.models import ImportDocument
from apps.planning.models import ProgrammationHebdo, ProgrammationVersion, Seance, SeanceVersion
from apps.progression.models import FinModule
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
from apps.reports.models import Rapport
from apps.suivi.models import Declaration, DeclarationLot


def _subtract_three_calendar_months(value: datetime) -> datetime:
    """Return a date three calendar months earlier, clamping month-end safely."""
    month_index = value.year * 12 + value.month - 1 - 3
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    next_month = month % 12 + 1
    next_year = year + (month == 12)
    last_day = (datetime(next_year, next_month, 1) - datetime.resolution).day
    return value.replace(year=year, month=month, day=min(value.day, last_day))


def _archive_queryset(
    *,
    category: str,
    queryset: QuerySet[Any],
    timestamp_field: str,
    cutoff: datetime,
    archived_at: datetime,
) -> int:
    """Append logical archive markers for older rows without mutating sources."""
    rows = queryset.filter(**{f"{timestamp_field}__lte": cutoff})
    batch: list[ArchiveEntry] = []
    inserted = 0

    def flush_batch() -> int:
        if not batch:
            return 0
        entity_ids = [entry.entity_id for entry in batch]
        already_archived = set(
            ArchiveEntry.objects.filter(category=category, entity_id__in=entity_ids).values_list(
                "entity_id", flat=True
            )
        )
        pending = [entry for entry in batch if entry.entity_id not in already_archived]
        ArchiveEntry.objects.bulk_create(pending, ignore_conflicts=True, batch_size=1000)
        batch.clear()
        return len(pending)

    for entity_id in rows.order_by().values_list("pk", flat=True).iterator(chunk_size=1000):
        batch.append(
            ArchiveEntry(
                category=category,
                entity_id=entity_id,
                archived_at=archived_at,
            )
        )
        if len(batch) == 1000:
            inserted += flush_batch()
    inserted += flush_batch()
    return inserted


def archiver_donnees_anciennes(*, now: datetime | None = None) -> int:
    """Mark every supported category archived after three months, never delete."""
    archived_at = now or timezone.now()
    cutoff = _subtract_three_calendar_months(archived_at)
    categories: tuple[tuple[str, QuerySet[Any], str], ...] = (
        ("account", Utilisateur.objects.all(), "created_at"),
        ("alert", Alerte.unscoped.all(), "cree_le"),
        ("alert_email", AlerteEmail.objects.all(), "cree_le"),
        ("assistant_conversation", Conversation.unscoped.all(), "modifie_le"),
        (
            "assistant_message",
            MessageIA.unscoped.filter(conversation__modifie_le__lte=cutoff),
            "cree_le",
        ),
        ("audit_log", AuditLog.objects.all(), "created_at"),
        ("academic_year", AnneeAcademique.unscoped.all(), "created_at"),
        ("calendar", CalendrierSemestre.unscoped.all(), "created_at"),
        ("class", Classe.unscoped.all(), "created_at"),
        ("declaration", Declaration.unscoped.all(), "declare_le"),
        ("declaration_lot", DeclarationLot.unscoped.all(), "signe_le"),
        ("institution", Institution.unscoped.all(), "created_at"),
        ("import_document", ImportDocument.unscoped.all(), "created_at"),
        ("module", Module.unscoped.all(), "created_at"),
        ("module_alias", ModuleAlias.unscoped.all(), "created_at"),
        ("module_teacher", ModuleEnseignant.objects.all(), "created_at"),
        ("module_event", FinModule.unscoped.all(), "le"),
        ("planning", ProgrammationHebdo.unscoped.all(), "created_at"),
        ("planning_occurrence", SeanceVersion.unscoped.all(), "created_at"),
        ("planning_version", ProgrammationVersion.unscoped.all(), "created_at"),
        ("report", Rapport.unscoped.all(), "cree_le"),
        ("session_identity", Seance.unscoped.all(), "created_at"),
        ("study_track", Filiere.unscoped.all(), "created_at"),
        ("teacher", Enseignant.objects.all(), "created_at"),
        ("assignment", Affectation.unscoped.all(), "created_at"),
    )
    return sum(
        _archive_queryset(
            category=category,
            queryset=queryset,
            timestamp_field=timestamp_field,
            cutoff=cutoff,
            archived_at=archived_at,
        )
        for category, queryset, timestamp_field in categories
    )
