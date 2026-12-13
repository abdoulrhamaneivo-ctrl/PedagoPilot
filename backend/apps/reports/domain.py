"""Pure report request validation and normalization."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from apps.dashboard.domain import DashboardValidationError, normaliser_filtres
from apps.reports.models import Rapport


class ReportValidationError(ValueError):
    """A report request does not match its type and format contract."""


class ReportConflictError(ValueError):
    """An idempotency key was reused with different request contents."""


class ReportNotFoundError(LookupError):
    """A report is absent or outside the actor's current scope."""


_FILTER_NAMES = frozenset(
    {
        "annee",
        "semestre",
        "mois",
        "semaine",
        "du",
        "au",
        "filiere",
        "promotion",
        "classe",
        "module",
        "enseignant",
        "statut",
        "statut_module",
        "q",
    }
)

_ALLOWED_FORMATS: dict[str, frozenset[str]] = {
    Rapport.Type.BILAN_HEBDOMADAIRE: frozenset({Rapport.Format.PDF, Rapport.Format.XLSX}),
    Rapport.Type.BILAN_PERIODE: frozenset({Rapport.Format.PDF, Rapport.Format.XLSX}),
    Rapport.Type.FICHE_MODULE: frozenset({Rapport.Format.PDF, Rapport.Format.XLSX}),
    Rapport.Type.RAPPORT_ENSEIGNANT: frozenset({Rapport.Format.PDF, Rapport.Format.XLSX}),
    Rapport.Type.HEURES_NON_DISPENSEES: frozenset(
        {Rapport.Format.PDF, Rapport.Format.XLSX, Rapport.Format.CSV}
    ),
    Rapport.Type.JOURNAL_DECLARATIONS: frozenset({Rapport.Format.PDF, Rapport.Format.CSV}),
    Rapport.Type.COMPARAISON: frozenset({Rapport.Format.PDF}),
}


def _uuid_text(value: object, field_name: str) -> str:
    if not isinstance(value, (str, UUID)):
        raise ReportValidationError(f"{field_name} doit être un UUID.")
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError) as exc:
        raise ReportValidationError(f"{field_name} doit être un UUID.") from exc


def _week_number(value: object, field_name: str) -> int:
    if isinstance(value, bool):
        raise ReportValidationError(f"{field_name} doit être une semaine explicite entre 1 et 53.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value)
        except ValueError as exc:
            raise ReportValidationError(
                f"{field_name} doit être une semaine explicite entre 1 et 53."
            ) from exc
        if str(parsed) != value.strip():
            raise ReportValidationError(
                f"{field_name} doit être une semaine explicite entre 1 et 53."
            )
    else:
        raise ReportValidationError(f"{field_name} doit être une semaine explicite entre 1 et 53.")
    if not 1 <= parsed <= 53:
        raise ReportValidationError(f"{field_name} doit être une semaine explicite entre 1 et 53.")
    return parsed


def normaliser_parametres(
    type_rapport: str,
    format_rapport: str,
    raw: Mapping[str, object],
) -> dict[str, Any]:
    """Validate allowlisted filters and the additional fields for one report.

    Week numbers are always explicit ``ProgrammationHebdo.numero_semaine``
    values. This function never derives a week from an ISO calendar or dates.
    The returned dictionary is stable, JSON-safe data suitable for persistence.
    """
    if not isinstance(raw, Mapping):
        raise ReportValidationError("Les paramètres du rapport doivent être un objet.")
    if type_rapport not in _ALLOWED_FORMATS:
        raise ReportValidationError("Le type de rapport n'est pas pris en charge.")
    if format_rapport not in _ALLOWED_FORMATS[type_rapport]:
        raise ReportValidationError("Ce format n'est pas disponible pour le rapport demandé.")

    extras_by_type: dict[str, frozenset[str]] = {
        Rapport.Type.COMPARAISON: frozenset(
            {
                "mode_comparaison",
                "semaine_a",
                "semaine_b",
                "version_a",
                "version_b",
            }
        ),
    }
    allowed_names = _FILTER_NAMES | extras_by_type.get(type_rapport, frozenset())
    if set(raw) - allowed_names:
        raise ReportValidationError("Un ou plusieurs paramètres sont inconnus.")

    common_raw = {key: value for key, value in raw.items() if key in _FILTER_NAMES}
    try:
        filters = normaliser_filtres(common_raw)
    except DashboardValidationError as exc:
        raise ReportValidationError(str(exc)) from exc
    result: dict[str, Any] = filters.as_json()

    if type_rapport == Rapport.Type.BILAN_HEBDOMADAIRE:
        if filters.classe is None or filters.annee is None or filters.semaine is None:
            raise ReportValidationError("Un bilan hebdomadaire exige classe, annee et semaine.")
    elif type_rapport in {
        Rapport.Type.BILAN_PERIODE,
        Rapport.Type.HEURES_NON_DISPENSEES,
        Rapport.Type.JOURNAL_DECLARATIONS,
    }:
        if filters.du is None or filters.au is None:
            raise ReportValidationError("Ce rapport exige une période complète avec du et au.")
    elif type_rapport == Rapport.Type.FICHE_MODULE:
        if filters.module is None:
            raise ReportValidationError("Une fiche module exige le filtre module.")
    elif type_rapport == Rapport.Type.RAPPORT_ENSEIGNANT:
        if filters.enseignant is None:
            raise ReportValidationError("Un rapport enseignant exige le filtre enseignant.")
    elif type_rapport == Rapport.Type.COMPARAISON:
        mode = raw.get("mode_comparaison")
        if mode == "SEMAINES":
            if filters.classe is None or filters.annee is None:
                raise ReportValidationError("Comparer des semaines exige classe et annee.")
            semaine_a = _week_number(raw.get("semaine_a"), "semaine_a")
            semaine_b = _week_number(raw.get("semaine_b"), "semaine_b")
            if semaine_a == semaine_b:
                raise ReportValidationError("Les deux semaines à comparer doivent être distinctes.")
            if raw.get("version_a") is not None or raw.get("version_b") is not None:
                raise ReportValidationError(
                    "Les paramètres de comparaison ne peuvent pas être mêlés."
                )
            result.update(
                mode_comparaison=mode,
                semaine_a=semaine_a,
                semaine_b=semaine_b,
            )
        elif mode == "VERSIONS":
            version_a = _uuid_text(raw.get("version_a"), "version_a")
            version_b = _uuid_text(raw.get("version_b"), "version_b")
            if version_a == version_b:
                raise ReportValidationError("Les deux versions à comparer doivent être distinctes.")
            if raw.get("semaine_a") is not None or raw.get("semaine_b") is not None:
                raise ReportValidationError(
                    "Les paramètres de comparaison ne peuvent pas être mêlés."
                )
            result.update(
                mode_comparaison=mode,
                version_a=version_a,
                version_b=version_b,
            )
        else:
            raise ReportValidationError("Le mode de comparaison doit être SEMAINES ou VERSIONS.")

    return result
