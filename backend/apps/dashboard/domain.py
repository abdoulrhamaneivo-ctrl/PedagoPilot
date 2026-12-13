"""Pure validation and serialization helpers for dashboard filter contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import date, datetime
from uuid import UUID


class DashboardValidationError(ValueError):
    """Raised when a dashboard filter is malformed or outside its contract."""


STATUTS_SESSION = frozenset(
    {"NON_RENSEIGNE", "EFFECTUE", "NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL"}
)
STATUTS_MODULE = frozenset(
    {"NON_COMMENCE", "EN_COURS", "VOLUME_ATTEINT", "TERMINE", "CLOTURE_EXCEPTIONNEL"}
)
STATUTS_NON_DISPENSES = ("NON_EFFECTUE", "ANNULE", "REPORTE", "PARTIEL")
RAISONS_ATTENTION = (
    "RETARD_SUR_CALENDRIER",
    "RISQUE_NON_ACHEVEMENT",
    "SEANCE_NON_RENSEIGNEE",
)


@dataclass(frozen=True, slots=True)
class DashboardFilters:
    """Validated common dashboard filter values; IDs and dates are typed."""

    annee: UUID | None = None
    semestre: int | None = None
    mois: int | None = None
    semaine: int | None = None
    du: date | None = None
    au: date | None = None
    filiere: UUID | None = None
    promotion: str | None = None
    classe: UUID | None = None
    module: UUID | None = None
    enseignant: UUID | None = None
    statut: str | None = None
    statut_module: str | None = None
    q: str | None = None

    def as_json(self) -> dict[str, str | int | None]:
        """Return every common key in stable order, with absent values as null."""
        return {
            "annee": str(self.annee) if self.annee is not None else None,
            "semestre": self.semestre,
            "mois": self.mois,
            "semaine": self.semaine,
            "du": self.du.isoformat() if self.du is not None else None,
            "au": self.au.isoformat() if self.au is not None else None,
            "filiere": str(self.filiere) if self.filiere is not None else None,
            "promotion": self.promotion,
            "classe": str(self.classe) if self.classe is not None else None,
            "module": str(self.module) if self.module is not None else None,
            "enseignant": str(self.enseignant) if self.enseignant is not None else None,
            "statut": self.statut,
            "statut_module": self.statut_module,
            "q": self.q,
        }


_FILTER_FIELDS = frozenset(field.name for field in fields(DashboardFilters))


def _as_uuid(value: object, field_name: str) -> UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str):
        raise DashboardValidationError(f"{field_name} doit être un UUID.")
    try:
        return UUID(value)
    except (ValueError, AttributeError) as exc:
        raise DashboardValidationError(f"{field_name} doit être un UUID.") from exc


def _as_int(value: object, field_name: str, minimum: int, maximum: int) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise DashboardValidationError(f"{field_name} doit être un entier.")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str):
        try:
            result = int(value)
        except ValueError as exc:
            raise DashboardValidationError(f"{field_name} doit être un entier.") from exc
        if str(result) != value.strip():
            raise DashboardValidationError(f"{field_name} doit être un entier.")
    else:
        raise DashboardValidationError(f"{field_name} doit être un entier.")
    if not minimum <= result <= maximum:
        raise DashboardValidationError(
            f"{field_name} doit être compris entre {minimum} et {maximum}."
        )
    return result


def _as_date(value: object, field_name: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        raise DashboardValidationError(f"{field_name} doit être une date, sans heure.")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise DashboardValidationError(f"{field_name} doit être au format AAAA-MM-JJ.") from exc
    raise DashboardValidationError(f"{field_name} doit être une date.")


def normaliser_filtres(filters: Mapping[str, object] | DashboardFilters | None) -> DashboardFilters:
    """Validate the shared query contract and return its typed representation."""
    if isinstance(filters, DashboardFilters):
        return filters
    if filters is None:
        raw: Mapping[str, object] = {}
    elif isinstance(filters, Mapping):
        raw = filters
    else:
        raise DashboardValidationError("Les filtres doivent être un objet.")

    unknown = set(raw) - _FILTER_FIELDS
    if unknown:
        raise DashboardValidationError("Un ou plusieurs filtres sont inconnus.")

    promotion: str | None = None
    if raw.get("promotion") not in (None, ""):
        if not isinstance(raw["promotion"], str):
            raise DashboardValidationError("promotion doit être du texte.")
        promotion = raw["promotion"].strip()
        if len(promotion) > 40:
            raise DashboardValidationError("promotion ne peut pas dépasser 40 caractères.")

    query: str | None = None
    if raw.get("q") not in (None, ""):
        if not isinstance(raw["q"], str):
            raise DashboardValidationError("q doit être du texte.")
        query = raw["q"].strip()
        if len(query) > 120:
            raise DashboardValidationError("q ne peut pas dépasser 120 caractères.")
        query = query or None

    statut = raw.get("statut")
    if statut not in (None, "") and (not isinstance(statut, str) or statut not in STATUTS_SESSION):
        raise DashboardValidationError("statut n'est pas pris en charge.")
    statut_module = raw.get("statut_module")
    if statut_module not in (None, "") and (
        not isinstance(statut_module, str) or statut_module not in STATUTS_MODULE
    ):
        raise DashboardValidationError("statut_module n'est pas pris en charge.")

    debut = _as_date(raw.get("du"), "du")
    fin = _as_date(raw.get("au"), "au")
    if (debut is None) != (fin is None):
        raise DashboardValidationError("du et au doivent être fournis ensemble.")
    if debut is not None and fin is not None and fin < debut:
        raise DashboardValidationError("au doit être postérieur ou égal à du.")

    return DashboardFilters(
        annee=_as_uuid(raw.get("annee"), "annee"),
        semestre=_as_int(raw.get("semestre"), "semestre", 1, 10),
        mois=_as_int(raw.get("mois"), "mois", 1, 12),
        semaine=_as_int(raw.get("semaine"), "semaine", 1, 53),
        du=debut,
        au=fin,
        filiere=_as_uuid(raw.get("filiere"), "filiere"),
        promotion=promotion or None,
        classe=_as_uuid(raw.get("classe"), "classe"),
        module=_as_uuid(raw.get("module"), "module"),
        enseignant=_as_uuid(raw.get("enseignant"), "enseignant"),
        statut=statut if isinstance(statut, str) and statut else None,
        statut_module=statut_module if isinstance(statut_module, str) and statut_module else None,
        q=query,
    )


def taux_pourcentage(effectue_minutes: int, volume_minutes: int) -> float:
    """Convert minutes to a stable, JSON-safe percentage rounded to two places."""
    if volume_minutes <= 0:
        return 0.0
    return round(effectue_minutes * 100 / volume_minutes, 2)
