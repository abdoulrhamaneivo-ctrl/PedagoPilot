"""Pure validation and evidence checks for the assistant tool contract."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID

from apps.planning.models import SeanceVersion
from apps.referentiel.models import Module

ALLOWED_TOOLS = frozenset(
    {
        "get_overview",
        "list_modules",
        "get_module",
        "list_sessions",
        "get_schedule",
        "compare_periods",
        "list_attention_modules",
        "generate_report",
        "list_unreported",
    }
)
MAX_QUESTION_CHARS = 3000
MAX_TOOL_CALLS = 4
MAX_TOOL_RESULT_CHARS = 20_000
MAX_HISTORY_MESSAGES = 20
MAX_OUTPUT_CHARS = 8000


class AssistantValidationError(ValueError):
    """A user question, tool name, or tool argument is outside the strict contract."""


class AssistantNotFoundError(LookupError):
    """A conversation, module, class, or other object is absent from current scope."""


class AssistantConflictError(RuntimeError):
    """An idempotency key is already being processed or has conflicting content."""


def normaliser_question(raw: object) -> str:
    """Bound and normalize one natural-language request before it is stored."""
    if not isinstance(raw, str):
        raise AssistantValidationError("Le message doit être du texte.")
    value = "".join(char for char in raw if char in "\n\t" or ord(char) >= 32).strip()
    if not value:
        raise AssistantValidationError("Le message ne peut pas être vide.")
    if len(value) > MAX_QUESTION_CHARS:
        raise AssistantValidationError("Le message dépasse la taille maximale autorisée.")
    return value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise AssistantValidationError(f"{label} doit être un objet JSON.")
    return value


def _strict(raw: object, allowed: set[str], required: set[str], label: str) -> dict[str, object]:
    values = _mapping(raw, label)
    unknown = set(values) - allowed
    missing = required - set(values)
    if unknown:
        raise AssistantValidationError(f"Paramètres inconnus pour {label}.")
    if missing:
        raise AssistantValidationError(f"Paramètres obligatoires absents pour {label}.")
    return dict(values)


def _uuid(value: object, label: str) -> str:
    if not isinstance(value, (str, UUID)):
        raise AssistantValidationError(f"{label} doit être un UUID.")
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError) as exc:
        raise AssistantValidationError(f"{label} doit être un UUID.") from exc


def _date(value: object, label: str) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise AssistantValidationError(f"{label} doit être une date AAAA-MM-JJ.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise AssistantValidationError(f"{label} doit être une date AAAA-MM-JJ.") from exc


def _period(value: object, label: str, *, required: bool) -> dict[str, str] | None:
    if value is None and not required:
        return None
    raw = _strict(value, {"du", "au"}, {"du", "au"}, label)
    start, end = _date(raw["du"], f"{label}.du"), _date(raw["au"], f"{label}.au")
    if end < start:
        raise AssistantValidationError(f"{label}.au doit être égal ou postérieur à .du.")
    return {"du": start, "au": end}


def _common_period(raw: Mapping[str, object], label: str) -> dict[str, str] | None:
    has_start, has_end = "du" in raw, "au" in raw
    if has_start != has_end:
        raise AssistantValidationError("du et au doivent être fournis ensemble.")
    if not has_start:
        return None
    return _period({"du": raw["du"], "au": raw["au"]}, label, required=True)


def normaliser_arguments_outil(name: object, raw: object) -> dict[str, object]:
    """Validate one function call against a closed, type-specific allowlist."""
    if not isinstance(name, str) or name not in ALLOWED_TOOLS:
        raise AssistantValidationError("Cet outil n'est pas autorisé.")
    values = _mapping(raw, f"arguments {name}")

    if name == "get_overview":
        result = _strict(values, {"classe_ids", "periode"}, set(), name)
        class_ids = result.get("classe_ids", [])
        if not isinstance(class_ids, list) or len(class_ids) > 50:
            raise AssistantValidationError("classe_ids doit contenir au plus 50 UUID.")
        result["classe_ids"] = [_uuid(item, "classe_ids") for item in class_ids]
        period = _period(result.get("periode"), "periode", required=False)
        if period is not None:
            result["periode"] = period
        else:
            result.pop("periode", None)
        return result

    if name == "list_modules":
        result = _strict(values, {"classe_id", "statut", "tri"}, {"classe_id"}, name)
        result["classe_id"] = _uuid(result["classe_id"], "classe_id")
        if "statut" in result and result["statut"] not in Module.Statut.values:
            raise AssistantValidationError("statut de module non pris en charge.")
        if "tri" in result and result["tri"] not in {"nom", "progression", "restant", "retard"}:
            raise AssistantValidationError("tri non pris en charge.")
        return result

    if name == "get_module":
        result = _strict(values, {"module_id"}, {"module_id"}, name)
        result["module_id"] = _uuid(result["module_id"], "module_id")
        return result

    if name in {"list_sessions", "list_unreported"}:
        allowed = {"classe_id", "date", "du", "au"}
        required = {"classe_id"}
        if name == "list_sessions":
            allowed |= {"statut", "module_id", "enseignant_id"}
        result = _strict(values, allowed, required, name)
        result["classe_id"] = _uuid(result["classe_id"], "classe_id")
        if "date" in result:
            if "du" in result or "au" in result:
                raise AssistantValidationError("date ne peut pas être combinée avec du/au.")
            result["date"] = _date(result["date"], "date")
        else:
            period = _common_period(result, name)
            if period is not None:
                result.update(period)
            if period is None:
                raise AssistantValidationError("Une date ou une période bornée est requise.")
        for field in ("module_id", "enseignant_id"):
            if field in result:
                result[field] = _uuid(result[field], field)
        if "statut" in result and result["statut"] not in SeanceVersion.StatutSuivi.values:
            raise AssistantValidationError("statut de séance non pris en charge.")
        return result

    if name == "get_schedule":
        result = _strict(values, {"classe_id", "date", "annee_id", "semaine"}, {"classe_id"}, name)
        result["classe_id"] = _uuid(result["classe_id"], "classe_id")
        has_date = "date" in result
        has_week = "annee_id" in result or "semaine" in result
        if has_date == has_week:
            raise AssistantValidationError(
                "Fournir soit une date, soit une année et une semaine explicites."
            )
        if has_date:
            result["date"] = _date(result["date"], "date")
        else:
            if not {"annee_id", "semaine"} <= set(result):
                raise AssistantValidationError("annee_id et semaine sont requis ensemble.")
            result["annee_id"] = _uuid(result["annee_id"], "annee_id")
            week = result["semaine"]
            if isinstance(week, bool) or not isinstance(week, int) or not 1 <= week <= 53:
                raise AssistantValidationError("semaine doit être comprise entre 1 et 53.")
        return result

    if name == "compare_periods":
        result = _strict(
            values,
            {"classe_id", "periode_a", "periode_b"},
            {"classe_id", "periode_a", "periode_b"},
            name,
        )
        result["classe_id"] = _uuid(result["classe_id"], "classe_id")
        result["periode_a"] = _period(result["periode_a"], "periode_a", required=True)
        result["periode_b"] = _period(result["periode_b"], "periode_b", required=True)
        return result

    if name == "list_attention_modules":
        result = _strict(values, {"classe_id"}, {"classe_id"}, name)
        result["classe_id"] = _uuid(result["classe_id"], "classe_id")
        return result

    if name == "generate_report":
        result = _strict(
            values,
            {"type", "format", "parametres"},
            {"type", "format", "parametres"},
            name,
        )
        if not isinstance(result["type"], str) or not isinstance(result["format"], str):
            raise AssistantValidationError("type et format de rapport doivent être du texte.")
        params = _mapping(result["parametres"], "parametres")
        from apps.reports.domain import ReportValidationError, normaliser_parametres

        try:
            result["parametres"] = normaliser_parametres(result["type"], result["format"], params)
        except ReportValidationError as exc:
            raise AssistantValidationError(str(exc)) from exc
        return result

    raise AssistantValidationError("Cet outil n'est pas autorisé.")


_NUMBER_RE = re.compile(r"(?<![\w])[-+]?\d+(?:[.,]\d+)?(?![\w])")
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_PRESENTED_DATE_RE = re.compile(r"(?<!\d)\d{4}/\d{1,2}/\d{1,2}(?!\d)")
_FRENCH_DATE_RE = re.compile(
    r"(?<!\d)(?P<day>\d{1,2})\s+(?P<month>janvier|février|fevrier|mars|avril|mai|"
    r"juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)"
    r"(?:\s+(?P<year>20\d{2}))?(?!\d)",
    re.IGNORECASE,
)
_PRESENTED_TIME_RE = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)")
_COMPACT_TIME_RE = re.compile(r"(?<!\w)(\d{1,2})h(\d{2})(?!\w)", re.IGNORECASE)
_HOUR_SUFFIX_RE = re.compile(r"(?<!\w)(\d{1,2})\s*h(?!\w)", re.IGNORECASE)
_UNIT_RE = re.compile(r"^\s*(%|[a-zà-ÿ]+)(?![\w])", re.IGNORECASE)
_UNIT_SEPARATOR_RE = re.compile(r"^\s*[,;:]\s*")
_UNIT_BEFORE_NUMBER_RE = re.compile(
    r"(?:^|[^\w])(%|minutes?|heures?|séances?|seances?|modules?)"
    r"[^.;\n]{0,48}[:=]\s*[-+]?\d+(?:[.,]\d+)?\s*$",
    re.IGNORECASE,
)
_WRITTEN_NUMBER_RE = re.compile(
    r"\b(?:zéro|zero|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|"
    r"onze|douze|treize|quatorze|quinze|seize|vingt|trente|quarante|cinquante|"
    r"soixante|quatre-vingt|quatre-vingts|cent|cents|mille|million|millions|"
    r"milliard|milliards)\b",
    re.IGNORECASE,
)
_COUNT_NOUNS = (
    "classe|classes|module|modules|séance|séances|seance|seances|heure|heures|"
    "minute|minutes|jour|jours|semaine|semaines|enseignant|enseignants|"
    "étudiant|étudiants|etudiant|etudiants|élève|élèves|eleve|eleves|"
    "ligne|lignes|rapport|rapports|cours|groupe|groupes|filière|filières|"
    "filiere|filieres|point|points|absence|absences|retard|retards|taux|"
    "pourcentage|pourcent|nombre|nombres|chiffre|chiffres|fois|dizaine|douzaine|"
    "centaine|millier|milliers|tiers|moitié"
)
_ARTICLE_NUMBER_RE = re.compile(
    rf"\b(?:il\s+(?:y\s+a|reste|manque|existe|compte)|exactement|seulement|au\s+total)"
    rf"\s+(?:un|une)\s+(?:(?:seul|seule|unique)\s+)?(?:{_COUNT_NOUNS})\b"
    rf"|\b(?:un|une)\s+(?:seul|seule|unique)\s+(?:{_COUNT_NOUNS})\b"
    rf"|\b(?:un|une)\s+(?:{_COUNT_NOUNS})\s+(?:reste|manque|existe|compte)\b",
    re.IGNORECASE,
)
_NON_METRIC_CARDINAL_CONTEXT_RE = re.compile(
    r"^\s+(?:façons?|manières?|approches?|étapes?|options?|volets?|axes?|exemples?|"
    r"parties?|points\s+de\s+vue)\b",
    re.IGNORECASE,
)

_FRENCH_CARDINAL_TOKEN_RE = re.compile(
    r"^(?:zero|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|"
    r"treize|quatorze|quinze|seize|vingt|vingts|trente|quarante|cinquante|"
    r"soixante|cent|cents|et)$"
)
_WRITTEN_COUNT_RE = re.compile(
    rf"\b(?P<number>(?:zéro|zero|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|"
    rf"dix|onze|douze|treize|quatorze|quinze|seize|vingt|vingts|trente|quarante|"
    rf"cinquante|soixante|cent|cents|et)(?:[\s-]+(?:zéro|zero|un|une|deux|trois|"
    rf"quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|seize|"
    rf"vingt|vingts|trente|quarante|cinquante|soixante|cent|cents|et))*)"
    rf"(?:[\s-]+(?:seul|seule|unique))?\s+(?P<unit>{_COUNT_NOUNS})\b",
    re.IGNORECASE,
)

_UNIT_ALIASES = {
    "minute": "minutes",
    "minutes": "minutes",
    "min": "minutes",
    "mn": "minutes",
    "heure": "heures",
    "heures": "heures",
    "h": "heures",
    "module": "modules",
    "modules": "modules",
    "seance": "séances",
    "séance": "séances",
    "seances": "séances",
    "séances": "séances",
    "%": "pourcentage",
    "pourcent": "pourcentage",
    "pourcents": "pourcentage",
    "pourcentage": "pourcentage",
    "pourcentages": "pourcentage",
    "jour": "jours",
    "jours": "jours",
    "semaine": "semaines",
    "semaines": "semaines",
    "ligne": "lignes",
    "lignes": "lignes",
    "cours": "séances",
}
_FRENCH_MONTH_NUMBERS = {
    "janvier": 1,
    "février": 2,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
    "decembre": 12,
}

_DURATION_MINUTES_RE = re.compile(
    r"(?<!\w)(-?\d(?:[ \u00a0]*\d)*(?:[.,]\d+)?)\s*(?:minutes?|mins?|mn)\b",
    re.IGNORECASE,
)


def exprimer_durees_en_heures(response: str) -> str:
    """Convert numeric duration claims from minutes to readable decimal hours."""
    def convert(match: re.Match[str]) -> str:
        raw = match.group(1).replace(" ", "").replace("\u00a0", "").replace(",", ".")
        try:
            hours = (Decimal(raw) / Decimal(60)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        except InvalidOperation:
            return match.group(0)
        rendered = format(hours.normalize(), "f").replace(".", ",")
        return f"{rendered} h"

    return _DURATION_MINUTES_RE.sub(convert, response)


def _numbers(value: object) -> set[str]:
    rendered = _ISO_DATE_RE.sub(r"\1/\2/\3", str(value))
    rendered = _COMPACT_TIME_RE.sub(r"\1:\2", rendered)
    rendered = _HOUR_SUFFIX_RE.sub(r"\1 h", rendered)
    normalized: set[str] = set()
    for match in _NUMBER_RE.finditer(rendered):
        try:
            number = Decimal(match.group(0).replace(",", "."))
        except InvalidOperation:
            normalized.add(match.group(0).replace(",", "."))
            continue
        normalized.add(format(number.normalize(), "f") if number else "0")
    return normalized


def _canonical_unit(value: object) -> str:
    if not isinstance(value, str):
        return ""
    normalized = value.strip().casefold()
    return _UNIT_ALIASES.get(normalized, normalized)


def _claim_unit(response: str, end: int) -> str:
    following_text = _UNIT_SEPARATOR_RE.sub("", response[end:], count=1)
    match = _UNIT_RE.match(following_text)
    if match is not None:
        unit = _UNIT_ALIASES.get(match.group(1).casefold(), "")
        if unit:
            return unit
    previous_text = response[:end]
    match = _UNIT_BEFORE_NUMBER_RE.search(previous_text)
    if match is None:
        return ""
    return _UNIT_ALIASES.get(match.group(1).casefold(), "")


def _contextual_claim_unit(response: str, match: re.Match[str]) -> str:
    """Recognize date and clock tokens before considering their numeric values."""
    start, end = match.span()
    for date_match in _PRESENTED_DATE_RE.finditer(response):
        if date_match.start() <= start and end <= date_match.end():
            return "date"
    for time_match in _PRESENTED_TIME_RE.finditer(response):
        if time_match.start() <= start and end <= time_match.end():
            return "heures"
    return _claim_unit(response, end)


def _parse_french_cardinal(value: str) -> int | None:
    """Parse common French cardinals (0–99) used in grounded prose claims."""
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    tokens = [token for token in re.split(r"[\s-]+", normalized) if token and token != "et"]
    if not tokens or any(_FRENCH_CARDINAL_TOKEN_RE.fullmatch(token) is None for token in tokens):
        return None

    units = {
        "zero": 0,
        "un": 1,
        "une": 1,
        "deux": 2,
        "trois": 3,
        "quatre": 4,
        "cinq": 5,
        "six": 6,
        "sept": 7,
        "huit": 8,
        "neuf": 9,
        "dix": 10,
        "onze": 11,
        "douze": 12,
        "treize": 13,
        "quatorze": 14,
        "quinze": 15,
        "seize": 16,
    }
    tens = {"vingt": 20, "vingts": 20, "trente": 30, "quarante": 40, "cinquante": 50}

    if len(tokens) == 1:
        return units.get(tokens[0], tens.get(tokens[0], 60 if tokens[0] == "soixante" else None))

    first, *rest = tokens
    if first == "soixante":
        base = 60
    elif first == "quatre" and rest and rest[0] in {"vingt", "vingts"}:
        base = 80
        rest = rest[1:]
    elif first in tens:
        base = tens[first]
    elif first == "dix":
        if len(rest) == 1 and rest[0] in units and 1 <= units[rest[0]] <= 9:
            return 10 + units[rest[0]]
        return None
    else:
        return None

    if not rest:
        return base
    if len(rest) == 1 and rest[0] in units and units[rest[0]] <= 16 and base in {60, 80}:
        return base + units[rest[0]]
    if len(rest) == 1 and rest[0] in units and units[rest[0]] < 10 and base < 60:
        return base + units[rest[0]]
    if len(rest) == 1 and rest[0] == "dix" and base in {60, 80}:
        return base + 10
    if (
        len(rest) == 2
        and rest[0] == "dix"
        and rest[1] in units
        and 1 <= units[rest[1]] <= 9
        and base in {60, 80}
    ):
        return base + 10 + units[rest[1]]
    return None


def _normaliser_nombres_ecrits(response: str) -> str:
    """Turn written counts immediately attached to measurable nouns into digits."""

    def replace(match: re.Match[str]) -> str:
        number = _parse_french_cardinal(match.group("number"))
        if number is None:
            return match.group(0)
        normalized_number = _normalise_word(match.group("number"))
        number_end = match.end("number") - match.start()
        suffix = match.group(0)[number_end:]
        explicit_single = bool(re.match(r"[\s-]+(?:seul|seule|unique)\b", suffix, re.IGNORECASE))
        count_prefix = response[max(0, match.start() - 40) : match.start()]
        explicit_count = re.search(
            r"\b(?:il\s+(?:y\s+a|reste|manque|existe|compte)|exactement|seulement|au\s+total)\s*$",
            count_prefix,
            re.IGNORECASE,
        ) is not None
        if normalized_number in {"un", "une"} and not (explicit_single or explicit_count):
            return match.group(0)
        return f"{number} {match.group('unit')}"

    return _WRITTEN_COUNT_RE.sub(replace, response)


def _normalise_word(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _has_written_number_claim(response: str) -> bool:
    # Articles un/une are common in French prose; treat them as quantities when
    # attached to a countable noun. Numbers that only organize an explanation
    # ("de deux façons") are not class-data claims and should not block a chat reply.
    if _ARTICLE_NUMBER_RE.search(response) is not None:
        return True
    for match in _WRITTEN_NUMBER_RE.finditer(response):
        if match.group(0).casefold() in {"un", "une"}:
            continue
        if _NON_METRIC_CARDINAL_CONTEXT_RE.match(response[match.end() :]):
            continue
        return True
    return False


def reponse_numerique_etayee(
    response: str,
    tool_evidence: object,
    *,
    labels_non_numeriques: tuple[str, ...] = (),
) -> bool:
    """Require every Arabic-number claim to match curated, unit-bearing tool facts.

    Callers pass facts as ``[{"value": 120, "unit": "minutes"}, ...]``. Other
    numeric fields (UUID fragments, week IDs, row IDs) are deliberately ignored.
    """
    if isinstance(tool_evidence, Mapping):
        facts = tool_evidence.get("faits_numeriques", [])
    else:
        facts = tool_evidence
    checked_response = response
    labels = sorted(
        {item.strip() for item in labels_non_numeriques if item.strip()},
        key=len,
        reverse=True,
    )
    for label in labels:
        checked_response = re.sub(re.escape(label), " ", checked_response, flags=re.IGNORECASE)
    checked_response = _COMPACT_TIME_RE.sub(r"\1:\2", checked_response)
    checked_response = _HOUR_SUFFIX_RE.sub(r"\1 h", checked_response)
    if not isinstance(facts, (list, tuple)):
        return False
    evidence: list[tuple[set[str], str, Decimal | None]] = []
    evidence_dates: set[date] = set()
    for fact in facts:
        if not isinstance(fact, Mapping):
            continue
        if "value" not in fact or not isinstance(fact.get("source"), str) or not fact.get("source"):
            continue
        unit = _canonical_unit(fact.get("unit"))
        if unit == "date":
            try:
                evidence_dates.add(date.fromisoformat(str(fact["value"])))
            except ValueError:
                pass
        if unit:
            try:
                numeric_value = Decimal(str(fact["value"]))
            except (InvalidOperation, ValueError):
                numeric_value = None
            evidence.append((_numbers(fact["value"]), unit, numeric_value))

    invalid_date_claim = False

    def replace_iso_date(match: re.Match[str]) -> str:
        nonlocal invalid_date_claim
        try:
            claimed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            invalid_date_claim = True
            return " "
        if claimed not in evidence_dates:
            invalid_date_claim = True
        return " "

    def replace_french_date(match: re.Match[str]) -> str:
        nonlocal invalid_date_claim
        month = _FRENCH_MONTH_NUMBERS[match.group("month").casefold()]
        day = int(match.group("day"))
        year_text = match.group("year")
        if year_text:
            try:
                claimed = date(int(year_text), month, day)
            except ValueError:
                invalid_date_claim = True
                return " "
            if claimed not in evidence_dates:
                invalid_date_claim = True
        elif not any(item.month == month and item.day == day for item in evidence_dates):
            invalid_date_claim = True
        return " "

    # Dates are unit-bearing facts too. Remove a complete human-readable date
    # only after verifying it against the date facts, so its day and year are
    # not mistaken for unrelated counts or durations.
    checked_response = _ISO_DATE_RE.sub(replace_iso_date, checked_response)
    checked_response = _FRENCH_DATE_RE.sub(replace_french_date, checked_response)
    if invalid_date_claim:
        return False
    checked_response = _ISO_DATE_RE.sub(r"\1/\2/\3", checked_response)
    checked_response = _normaliser_nombres_ecrits(checked_response)

    if _has_written_number_claim(checked_response):
        return False

    for match in _NUMBER_RE.finditer(checked_response):
        number = next(iter(_numbers(match.group(0))), match.group(0).replace(",", "."))
        claim_unit = _contextual_claim_unit(checked_response, match)
        candidates = [unit for values, unit, _value in evidence if number in values]
        # Minutes and hours are the same official duration. Allow an exact
        # conversion so ordinary follow-ups such as “en heures ?” can use the
        # preceding tool result without inventing or rounding a value.
        if claim_unit == "heures":
            try:
                claimed_hours = Decimal(number)
            except InvalidOperation:
                claimed_hours = None
            if claimed_hours is not None and any(
                unit == "minutes" and value is not None and value / Decimal(60) == claimed_hours
                for _values, unit, value in evidence
            ):
                candidates.append("heures")
        elif claim_unit == "minutes":
            try:
                claimed_minutes = Decimal(number)
            except InvalidOperation:
                claimed_minutes = None
            if claimed_minutes is not None and any(
                unit == "heures" and value is not None and value * Decimal(60) == claimed_minutes
                for _values, unit, value in evidence
            ):
                candidates.append("minutes")
        if not candidates:
            return False
        if claim_unit and claim_unit not in candidates:
            return False
        if not claim_unit and len(set(candidates)) > 1:
            # A bare number with several meanings is ambiguous: require its unit.
            return False
    return True
