"""Pure calculation rules for module progression (minutes are the source unit)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType

STATUTS_DECLARATION = frozenset(
    {"EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL"}
)
STATUTS_NON_DISPENSES = ("NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
STATUTS_MODULE_OUVERTS = ("NON_COMMENCE", "EN_COURS", "VOLUME_ATTEINT")
TYPES_SEANCE = frozenset({"REGULIERE", "RATTRAPAGE"})


class ProgressionValidationError(ValueError):
    """Raised when calculation inputs violate the progression domain contract."""


def _positive_minutes(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ProgressionValidationError(f"{field_name} must be a positive integer.")


def _nonnegative_minutes(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProgressionValidationError(f"{field_name} must be a non-negative integer.")


def _aware_datetime(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ProgressionValidationError(f"{field_name} must be timezone-aware.")


@dataclass(frozen=True, slots=True)
class OccurrenceProgression:
    """Input row for one occurrence in the module's current official schedule.

    The selector supplying these rows is responsible for excluding other
    modules and non-current/non-official schedule versions. ``statut_declaration``
    is the current EP-5 declaration, or ``None`` when the occurrence has no
    declaration. The announcement marker is carried for completeness but never
    changes a calculation or closes a module.
    """

    duree_minutes: int
    statut_declaration: str | None
    debut: datetime
    fin: datetime
    type_seance: str = "REGULIERE"
    fin_module_annoncee: bool = False

    def __post_init__(self) -> None:
        _positive_minutes(self.duree_minutes, "duree_minutes")
        if (
            self.statut_declaration is not None
            and self.statut_declaration not in STATUTS_DECLARATION
        ):
            raise ProgressionValidationError("statut_declaration is not supported.")
        _aware_datetime(self.debut, "debut")
        _aware_datetime(self.fin, "fin")
        if self.fin <= self.debut:
            raise ProgressionValidationError("fin must follow debut.")
        if self.type_seance not in TYPES_SEANCE:
            raise ProgressionValidationError("type_seance is not supported.")
        if not isinstance(self.fin_module_annoncee, bool):
            raise ProgressionValidationError("fin_module_annoncee must be a boolean.")


@dataclass(frozen=True, slots=True)
class ProgressionCalculee:
    """Recomputed module metrics, with no persisted or manually signalled state.

    ``statut_calcule`` is only the system-derived open progression state. A
    service must preserve a ``TERMINE`` or ``CLOTURE_EXCEPTIONNEL`` state when
    the append-only event history says the module was explicitly closed.
    """

    volume_minutes: int
    effectue_minutes: int
    restant_minutes: int
    depassement_minutes: int
    taux_effectue: Decimal
    statut_calcule: str
    heures_echues_programmees_minutes: int
    ecart_effectue_vs_echu_minutes: int
    capacite_future_minutes: int
    heures_non_dispensees_minutes_par_statut: Mapping[str, int]


def calculer_progression(
    volume_minutes: int,
    occurrences: Iterable[OccurrenceProgression],
    *,
    maintenant: datetime,
) -> ProgressionCalculee:
    """Compute module metrics from official occurrences and current declarations.

    ``E`` includes only occurrences currently declared ``EFFECTUE``. Expired
    planned hours use the source's explicit end-time rule (``fin <= maintenant``);
    future capacity includes only sessions whose start is strictly after now.
    An occurrence in progress belongs to neither calendar bucket. Future
    occurrences are not reported as undelivered, regardless of their status.
    """
    _positive_minutes(volume_minutes, "volume_minutes")
    _aware_datetime(maintenant, "maintenant")

    effectue = 0
    echues = 0
    capacite_future = 0
    non_dispensees = dict.fromkeys(STATUTS_NON_DISPENSES, 0)

    for occurrence in occurrences:
        if not isinstance(occurrence, OccurrenceProgression):
            raise ProgressionValidationError(
                "occurrences must contain OccurrenceProgression values."
            )
        if occurrence.statut_declaration == "EFFECTUE":
            effectue += occurrence.duree_minutes

        if occurrence.fin <= maintenant:
            echues += occurrence.duree_minutes
            statut = occurrence.statut_declaration
            if statut in non_dispensees:
                non_dispensees[statut] += occurrence.duree_minutes
        elif occurrence.debut > maintenant:
            capacite_future += occurrence.duree_minutes

    restant = max(0, volume_minutes - effectue)
    depassement = max(0, effectue - volume_minutes)
    if effectue == 0:
        statut_calcule = "NON_COMMENCE"
    elif effectue < volume_minutes:
        statut_calcule = "EN_COURS"
    else:
        statut_calcule = "VOLUME_ATTEINT"

    taux = Decimal(effectue) * Decimal(100) / Decimal(volume_minutes)
    return ProgressionCalculee(
        volume_minutes=volume_minutes,
        effectue_minutes=effectue,
        restant_minutes=restant,
        depassement_minutes=depassement,
        taux_effectue=taux,
        statut_calcule=statut_calcule,
        heures_echues_programmees_minutes=echues,
        ecart_effectue_vs_echu_minutes=effectue - echues,
        capacite_future_minutes=capacite_future,
        heures_non_dispensees_minutes_par_statut=MappingProxyType(non_dispensees),
    )


def peut_signaler_apres_reouverture(
    effectue_minutes_actuels: int,
    snapshot_effectue_minutes: int,
) -> bool:
    """Require at least one newly effective minute after the latest reopening."""
    _nonnegative_minutes(effectue_minutes_actuels, "effectue_minutes_actuels")
    _nonnegative_minutes(snapshot_effectue_minutes, "snapshot_effectue_minutes")
    return effectue_minutes_actuels > snapshot_effectue_minutes
