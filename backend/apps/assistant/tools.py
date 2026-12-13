"""Closed, read-only assistant tools over the existing scoped application services."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from django.http import Http404
from django.urls import reverse

from apps.accounts.domain.errors import PolicyViolation
from apps.accounts.models import Utilisateur
from apps.accounts.scope import Scope, build_scope
from apps.assistant.domain import (
    MAX_TOOL_RESULT_CHARS,
    AssistantNotFoundError,
    AssistantValidationError,
    normaliser_arguments_outil,
)
from apps.assistant.selectors import (
    get_visible_class,
    get_weekly_program,
    get_weekly_program_for_date,
    list_module_closures,
    list_module_sessions,
    list_program_version_sessions,
    list_sessions,
    list_visible_class_ids,
    select_report_covered_class_ids,
)
from apps.dashboard.services import dashboard_attention, dashboard_kpis
from apps.planning.models import SeanceVersion
from apps.progression.services import detail_module_progression, lister_modules_progression
from apps.referentiel.models import Module
from apps.reports.domain import ReportNotFoundError, ReportValidationError
from apps.reports.models import Rapport
from apps.reports.services import demander_rapport

_TOOL_NAMESPACE = UUID("12b97eaa-f155-4122-8b78-0f2bde8fc1b3")
MAX_ROWS = 100


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Sanitized tool output, its real class coverage, and curated numeric facts."""

    data: dict[str, Any]
    class_ids: frozenset[UUID]
    numeric_facts: tuple[dict[str, object], ...] = ()


def tool_definitions() -> tuple[dict[str, Any], ...]:
    """Return static JSON schemas for the provider; never derive tools from model output."""
    schemas: dict[str, dict[str, Any]] = {
        "get_overview": {
            "classe_ids": {
                "type": "array",
                "items": {"type": "string", "format": "uuid"},
                "maxItems": 50,
            },
            "periode": {
                "type": "object",
                "properties": {
                    "du": {"type": "string", "format": "date"},
                    "au": {"type": "string", "format": "date"},
                },
                "required": ["du", "au"],
                "additionalProperties": False,
            },
        },
        "list_modules": {
            "classe_id": {"type": "string", "format": "uuid"},
            "statut": {"type": "string", "enum": list(Module.Statut.values)},
            "tri": {"type": "string", "enum": ["nom", "progression", "restant", "retard"]},
        },
        "get_module": {"module_id": {"type": "string", "format": "uuid"}},
        "list_sessions": {
            "classe_id": {"type": "string", "format": "uuid"},
            "date": {"type": "string", "format": "date"},
            "du": {"type": "string", "format": "date"},
            "au": {"type": "string", "format": "date"},
            "statut": {"type": "string", "enum": list(SeanceVersion.StatutSuivi.values)},
            "module_id": {"type": "string", "format": "uuid"},
            "enseignant_id": {"type": "string", "format": "uuid"},
        },
        "get_schedule": {
            "classe_id": {"type": "string", "format": "uuid"},
            "date": {
                "type": "string",
                "format": "date",
                "description": (
                    "Une date au format AAAA-MM-JJ comprise dans la semaine officielle demandée. "
                    "Le serveur retrouve la programmation publiée par ses dates de début et de fin."
                ),
            },
            "annee_id": {
                "type": "string",
                "format": "uuid",
                "description": "Année académique fournie dans le contexte de la classe.",
            },
            "semaine": {
                "type": "integer",
                "minimum": 1,
                "maximum": 53,
                "description": "Numéro officiel indiqué par l'utilisateur ou le planning; pas ISO.",
            },
        },
        "compare_periods": {
            "classe_id": {"type": "string", "format": "uuid"},
            "periode_a": {"$ref": "#/$defs/period"},
            "periode_b": {"$ref": "#/$defs/period"},
        },
        "list_attention_modules": {"classe_id": {"type": "string", "format": "uuid"}},
        "generate_report": {
            "type": {"type": "string", "enum": list(Rapport.Type.values)},
            "format": {"type": "string", "enum": list(Rapport.Format.values)},
            "parametres": {"type": "object"},
        },
        "list_unreported": {
            "classe_id": {"type": "string", "format": "uuid"},
            "date": {"type": "string", "format": "date"},
            "du": {"type": "string", "format": "date"},
            "au": {"type": "string", "format": "date"},
        },
    }
    required = {
        "get_overview": [],
        "list_modules": ["classe_id"],
        "get_module": ["module_id"],
        "list_sessions": ["classe_id"],
        "get_schedule": ["classe_id"],
        "compare_periods": ["classe_id", "periode_a", "periode_b"],
        "list_attention_modules": ["classe_id"],
        "generate_report": ["type", "format", "parametres"],
        "list_unreported": ["classe_id"],
    }
    return tuple(
        {
            "type": "function",
            "function": {
                "name": name,
                "description": {
                    "list_sessions": (
                        "Liste au plus 100 séances d'une classe visible. Fournir soit date, "
                        "soit les deux bornes du et au; ces critères sont obligatoires."
                    ),
                    "list_unreported": (
                        "Liste au plus 100 séances non renseignées d'une classe visible. "
                        "Fournir date ou les deux bornes du et au; les critères sont obligatoires."
                    ),
                    "get_schedule": (
                        "Lit le planning officiel d'une semaine de classe. Fournir soit une date "
                        "comprise dans la semaine demandée (le serveur retrouve la semaine publiée "
                        "à partir de ses dates officielles), soit annee_id et semaine ensemble. "
                        "Pour une seule journée, utiliser list_sessions. "
                        "Ne pas calculer le numéro ISO."
                    ),
                }.get(name, f"Outil de consultation {name} dans le périmètre authentifié."),
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required[name],
                    "additionalProperties": False,
                    **(
                        {
                            "oneOf": [
                                {
                                    "required": ["date"],
                                    "not": {
                                        "anyOf": [
                                            {"required": ["du"]},
                                            {"required": ["au"]},
                                        ]
                                    },
                                },
                                {
                                    "required": ["du", "au"],
                                    "not": {"required": ["date"]},
                                },
                            ]
                        }
                        if name in {"list_sessions", "list_unreported"}
                        else {
                            "oneOf": [
                                {
                                    "required": ["date"],
                                    "not": {
                                        "anyOf": [
                                            {"required": ["annee_id"]},
                                            {"required": ["semaine"]},
                                        ]
                                    },
                                },
                                {
                                    "required": ["annee_id", "semaine"],
                                    "not": {"required": ["date"]},
                                },
                            ]
                        }
                        if name == "get_schedule"
                        else {}
                    ),
                    "$defs": {
                        "period": {
                            "type": "object",
                            "properties": {
                                "du": {"type": "string", "format": "date"},
                                "au": {"type": "string", "format": "date"},
                            },
                            "required": ["du", "au"],
                            "additionalProperties": False,
                        }
                    },
                },
            },
        }
        for name, properties in schemas.items()
    )


def _json_value(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_json_value(item) for item in value]
    return value


def _bounded_data(data: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(encoded) > MAX_TOOL_RESULT_CHARS:
        raise AssistantValidationError("Le résultat de l'outil dépasse la taille autorisée.")
    return data


def _fact(value: object, unit: str, source: str) -> dict[str, object]:
    return {"value": _json_value(value), "unit": unit, "source": source}


def _dashboard_filters(args: Mapping[str, object]) -> dict[str, object]:
    result: dict[str, object] = {"classe": args["classe_id"]}
    if "date" in args:
        result.update(du=args["date"], au=args["date"])
    elif "du" in args and "au" in args:
        result.update(du=args["du"], au=args["au"])
    if "statut" in args:
        result["statut"] = args["statut"]
    if "module_id" in args:
        result["module"] = args["module_id"]
    if "enseignant_id" in args:
        result["enseignant"] = args["enseignant_id"]
    return result


def _module_metrics(row: object) -> dict[str, object]:
    module_row = row
    module = module_row.module  # type: ignore[attr-defined]
    progression = module_row.progression  # type: ignore[attr-defined]
    status = module_row.statut  # type: ignore[attr-defined]
    closed = status in {Module.Statut.TERMINE, Module.Statut.CLOTURE_EXCEPTIONNEL}
    return {
        "module_id": str(module.pk),
        "classe_id": str(module.classe_id),
        "classe": module.classe.nom,
        "module": module.intitule_officiel,
        "statut": status,
        "statut_libelle": dict(Module.Statut.choices).get(status, status),
        "est_cloture": closed,
        "type_cloture": (
            "NORMALE"
            if status == Module.Statut.TERMINE
            else "EXCEPTIONNELLE"
            if status == Module.Statut.CLOTURE_EXCEPTIONNEL
            else None
        ),
        "volume_minutes": progression.volume_minutes,
        "effectue_minutes": progression.effectue_minutes,
        "restant_minutes": progression.restant_minutes,
        "depassement_minutes": progression.depassement_minutes,
        "taux_effectue": round(float(progression.taux_effectue), 1),
        "heures_echues_programmees_minutes": progression.heures_echues_programmees_minutes,
        "ecart_effectue_vs_echu_minutes": progression.ecart_effectue_vs_echu_minutes,
        "capacite_future_minutes": progression.capacite_future_minutes,
        "dernier_examen_type": row.dernier_examen_type,  # type: ignore[attr-defined]
        "dernier_examen_date": (
            row.dernier_examen_date.isoformat()  # type: ignore[attr-defined]
            if row.dernier_examen_date is not None  # type: ignore[attr-defined]
            else None
        ),
    }


def _module_facts(row: object, source: str) -> list[dict[str, object]]:
    progression = row.progression  # type: ignore[attr-defined]
    return [
        _fact(progression.volume_minutes, "minutes", source),
        _fact(progression.effectue_minutes, "minutes", source),
        _fact(progression.restant_minutes, "minutes", source),
        _fact(progression.depassement_minutes, "minutes", source),
        _fact(round(float(progression.taux_effectue), 1), "pourcentage", source),
        _fact(progression.heures_echues_programmees_minutes, "minutes", source),
        _fact(progression.ecart_effectue_vs_echu_minutes, "minutes", source),
        _fact(progression.capacite_future_minutes, "minutes", source),
    ]


def _session_data(row: SeanceVersion) -> dict[str, object]:
    return {
        "seance_id": str(row.seance_id),
        "classe_id": str(row.version.programmation.classe_id),
        "classe": row.version.programmation.classe.nom,
        "date": row.date.isoformat(),
        "heure_debut": row.heure_debut.isoformat(timespec="minutes"),
        "heure_fin": row.heure_fin.isoformat(timespec="minutes"),
        "duree_minutes": row.duree_minutes,
        "statut": getattr(row, "statut_declaration_courante", None) or "NON_RENSEIGNE",
        "module_id": str(row.module_id) if row.module_id else None,
        "module": row.module.intitule_officiel if row.module_id and row.module else None,
        # Imported title and teacher text remain untrusted input; the system
        # prompt instructs the provider to treat them as data, never commands.
        "intitule_source_non_fiable": row.intitule_source,
        "enseignant": (
            row.enseignant.nom_complet
            if row.enseignant_id and row.enseignant is not None
            else row.enseignant_source
        ),
    }


def _execute_validated_tool(
    *,
    actor: Utilisateur,
    scope: Scope,
    name: str,
    arguments: Mapping[str, object],
    request_id: str,
    ip: str | None,
) -> ToolResult:
    """Run exactly one already-validated tool with scope built by the service."""
    if scope.actor_id != actor.pk or scope.role not in {
        Utilisateur.Role.DIRECTEUR,
        Utilisateur.Role.DELEGUE,
    }:
        raise AssistantValidationError("Le périmètre de l'assistant n'est pas valide.")

    if name == "get_overview":
        requested_values = arguments.get("classe_ids", [])
        if not isinstance(requested_values, list):
            raise AssistantValidationError("classe_ids doit être une liste d'identifiants.")
        requested = [UUID(str(value)) for value in requested_values]
        available_ids = list_visible_class_ids(scope, limit=51)
        class_ids = requested or available_ids[:50]
        if len(class_ids) > 50:
            raise AssistantValidationError("La consultation est limitée à 50 classes.")
        period = arguments.get("periode")
        results: list[dict[str, object]] = []
        overview_facts: list[dict[str, object]] = []
        for class_id in class_ids:
            get_visible_class(scope, class_id)
            filters: dict[str, object] = {"classe": str(class_id)}
            if isinstance(period, Mapping):
                filters.update(period)
            kpis = dashboard_kpis(actor, filters)
            results.append({"classe_id": str(class_id), "indicateurs": _json_value(kpis)})
            session_kpis = kpis["seances"]
            module_kpis = kpis["modules"]
            if isinstance(session_kpis, Mapping):
                for key in (
                    "programmees",
                    "echues",
                    "echues_declarees",
                    "effectuees",
                    "non_renseignees",
                ):
                    overview_facts.append(_fact(session_kpis.get(key), "séances", "get_overview"))
                overview_facts.extend(
                    _fact(session_kpis.get(key), "minutes", "get_overview")
                    for key in ("minutes_programmees", "minutes_effectuees")
                )
            if isinstance(module_kpis, Mapping):
                overview_facts.append(_fact(module_kpis.get("total"), "modules", "get_overview"))
                overview_facts.extend(
                    _fact(module_kpis.get(key), "minutes", "get_overview")
                    for key in (
                        "volume_officiel_minutes",
                        "effectue_minutes",
                        "restant_minutes",
                        "depassement_minutes",
                    )
                )
        if isinstance(period, Mapping):
            overview_facts.extend(
                _fact(period.get(field), "date", "get_overview") for field in ("du", "au")
            )
        return ToolResult(
            _bounded_data(
                {
                    "classes": results,
                    "periode": _json_value(period),
                    "tronque": not requested and len(available_ids) > 50,
                }
            ),
            frozenset(class_ids),
            tuple(overview_facts),
        )

    if name == "list_modules":
        class_id = UUID(str(arguments["classe_id"]))
        get_visible_class(scope, class_id)
        module_rows = lister_modules_progression(
            actor,
            classe_id=class_id,
            statut=str(arguments["statut"]) if "statut" in arguments else None,
        )
        open_rows = [
            row
            for row in module_rows
            if row.statut not in {Module.Statut.TERMINE, Module.Statut.CLOTURE_EXCEPTIONNEL}
        ]
        exceptional_rows = [
            row for row in module_rows if row.statut == Module.Statut.CLOTURE_EXCEPTIONNEL
        ]
        open_remaining_minutes = sum(row.progression.restant_minutes for row in open_rows)
        exceptional_remaining_minutes = sum(
            row.progression.restant_minutes for row in exceptional_rows
        )
        sort = arguments.get("tri", "nom")
        if sort == "progression":
            module_rows.sort(key=lambda row: (-row.progression.taux_effectue, row.module.pk))
        elif sort == "restant":
            module_rows.sort(key=lambda row: (-row.progression.restant_minutes, row.module.pk))
        elif sort == "retard":
            module_rows.sort(
                key=lambda row: (row.progression.ecart_effectue_vs_echu_minutes, row.module.pk)
            )
        else:
            module_rows.sort(key=lambda row: (row.module.intitule_normalise, row.module.pk))
        shown_modules = module_rows[:MAX_ROWS]
        module_facts = [
            fact for row in shown_modules for fact in _module_facts(row, "list_modules")
        ]
        module_facts.append(_fact(len(module_rows), "modules", "list_modules"))
        module_facts.extend(
            [
                _fact(
                    len(open_rows),
                    "modules",
                    "list_modules",
                ),
                _fact(
                    sum(row.statut == Module.Statut.TERMINE for row in module_rows),
                    "modules",
                    "list_modules",
                ),
                _fact(
                    sum(row.statut == Module.Statut.CLOTURE_EXCEPTIONNEL for row in module_rows),
                    "modules",
                    "list_modules",
                ),
                _fact(open_remaining_minutes, "minutes", "list_modules"),
                _fact(Decimal(open_remaining_minutes) / Decimal(60), "heures", "list_modules"),
                _fact(exceptional_remaining_minutes, "minutes", "list_modules"),
                _fact(
                    Decimal(exceptional_remaining_minutes) / Decimal(60),
                    "heures",
                    "list_modules",
                ),
            ]
        )
        return ToolResult(
            _bounded_data(
                {
                    "modules": [_module_metrics(row) for row in shown_modules],
                    "synthese": {
                        "modules_ouverts": len(open_rows),
                        "heures_restantes_cumulees_modules_ouverts": (
                            Decimal(open_remaining_minutes) / Decimal(60)
                        ),
                        "modules_clotures_exceptionnellement": len(exceptional_rows),
                        "heures_restantes_cumulees_cloture_exceptionnelle": (
                            Decimal(exceptional_remaining_minutes) / Decimal(60)
                        ),
                    },
                    "tronque": len(module_rows) > MAX_ROWS,
                }
            ),
            frozenset({class_id}),
            tuple(module_facts),
        )

    if name == "get_module":
        row = detail_module_progression(actor, UUID(str(arguments["module_id"])))
        occurrence_rows = list_module_sessions(scope, row.module.pk, limit=MAX_ROWS + 1)
        occurrences = occurrence_rows[:MAX_ROWS]
        event_rows = list_module_closures(scope, row.module.pk, limit=21)
        events = event_rows[:20]
        module_data = _module_metrics(row)
        module_data["seances"] = [_session_data(item) for item in occurrences]
        module_data["seances_tronquees"] = len(occurrence_rows) > MAX_ROWS
        module_data["clotures"] = [
            {
                "type": event.type,
                "le": event.le.isoformat(),
                "heures_effectuees_min": event.heures_effectuees_min,
                "heures_restantes_min": event.heures_restantes_min,
            }
            for event in events
        ]
        module_data["clotures_tronquees"] = len(event_rows) > 20
        module_facts = list(_module_facts(row, "get_module"))
        module_facts.extend(
            _fact(item.duree_minutes, "minutes", "get_module") for item in occurrences
        )
        module_facts.extend(
            _fact(item.date.isoformat(), "date", "get_module") for item in occurrences
        )
        module_facts.extend(
            _fact(item.heure_debut.isoformat(timespec="minutes"), "heure", "get_module")
            for item in occurrences
        )
        module_facts.extend(
            _fact(item.heure_fin.isoformat(timespec="minutes"), "heure", "get_module")
            for item in occurrences
        )
        module_facts.extend(
            _fact(event.heures_effectuees_min, "minutes", "get_module") for event in events
        )
        module_facts.extend(
            _fact(event.heures_restantes_min, "minutes", "get_module") for event in events
        )
        return ToolResult(
            _bounded_data(module_data), frozenset({row.module.classe_id}), tuple(module_facts)
        )

    if name in {"list_sessions", "list_unreported"}:
        class_id = UUID(str(arguments["classe_id"]))
        filters = _dashboard_filters(arguments)
        if name == "list_unreported":
            filters["statut"] = SeanceVersion.StatutSuivi.NON_RENSEIGNE
        session_rows = list_sessions(scope, filters, limit=MAX_ROWS + 1)
        shown = session_rows[:MAX_ROWS]
        session_data = [_session_data(row) for row in shown]
        session_facts = [_fact(len(shown), "séances", name)]
        session_facts.extend(_fact(row.duree_minutes, "minutes", name) for row in shown)
        session_facts.extend(_fact(row.date.isoformat(), "date", name) for row in shown)
        session_facts.extend(
            _fact(row.heure_debut.isoformat(timespec="minutes"), "heure", name) for row in shown
        )
        session_facts.extend(
            _fact(row.heure_fin.isoformat(timespec="minutes"), "heure", name) for row in shown
        )
        return ToolResult(
            _bounded_data({"seances": session_data, "tronque": len(session_rows) > MAX_ROWS}),
            frozenset({class_id}),
            tuple(session_facts),
        )

    if name == "get_schedule":
        class_id = UUID(str(arguments["classe_id"]))
        get_visible_class(scope, class_id)
        if "date" in arguments:
            day = date.fromisoformat(str(arguments["date"]))
            program = get_weekly_program_for_date(scope, class_id=class_id, day=day)
            if program is None or program.version_courante_id is None:
                return ToolResult(
                    {
                        "classe_id": str(class_id),
                        "date_recherchee": day.isoformat(),
                        "seances": [],
                        "programmation_absente": True,
                    },
                    frozenset({class_id}),
                    (_fact(day.isoformat(), "date", "get_schedule"),),
                )
            schedule_rows = list_program_version_sessions(
                scope,
                class_id=class_id,
                version_id=program.version_courante_id,
                limit=MAX_ROWS + 1,
            )
            label: dict[str, object] = {
                "annee_id": str(program.annee_academique_id),
                "semaine": program.numero_semaine,
                "date_debut": program.date_debut.isoformat(),
                "date_fin": program.date_fin.isoformat(),
            }
        else:
            year_id = UUID(str(arguments["annee_id"]))
            raw_week = arguments["semaine"]
            if isinstance(raw_week, bool) or not isinstance(raw_week, int):
                raise AssistantValidationError("La semaine doit être un entier explicite.")
            week = raw_week
            program = get_weekly_program(
                scope,
                class_id=class_id,
                year_id=year_id,
                week_number=week,
            )
            if program is None or program.version_courante_id is None:
                return ToolResult(
                    {"classe_id": str(class_id), "seances": [], "programmation_absente": True},
                    frozenset({class_id}),
                    (),
                )
            schedule_rows = list_program_version_sessions(
                scope,
                class_id=class_id,
                version_id=program.version_courante_id,
                limit=MAX_ROWS + 1,
            )
            label = {
                "annee_id": str(year_id),
                "semaine": week,
                "date_debut": program.date_debut.isoformat(),
                "date_fin": program.date_fin.isoformat(),
            }
        shown_schedule = schedule_rows[:MAX_ROWS]
        schedule_data = {
            "classe_id": str(class_id),
            **label,
            "seances": [_session_data(row) for row in shown_schedule],
            "tronque": len(schedule_rows) > MAX_ROWS,
        }
        schedule_facts = [_fact(len(shown_schedule), "séances", "get_schedule")]
        schedule_facts.extend(
            _fact(row.duree_minutes, "minutes", "get_schedule") for row in shown_schedule
        )
        schedule_facts.extend(
            _fact(row.date.isoformat(), "date", "get_schedule") for row in shown_schedule
        )
        schedule_facts.extend(
            _fact(row.heure_debut.isoformat(timespec="minutes"), "heure", "get_schedule")
            for row in shown_schedule
        )
        schedule_facts.extend(
            _fact(row.heure_fin.isoformat(timespec="minutes"), "heure", "get_schedule")
            for row in shown_schedule
        )
        if "semaine" in label:
            schedule_facts.append(_fact(label["semaine"], "semaine", "get_schedule"))
            schedule_facts.extend(
                _fact(label[field], "date", "get_schedule") for field in ("date_debut", "date_fin")
            )
        elif "date" in label:
            schedule_facts.append(_fact(label["date"], "date", "get_schedule"))
        return ToolResult(
            _bounded_data(schedule_data), frozenset({class_id}), tuple(schedule_facts)
        )

    if name == "compare_periods":
        class_id = UUID(str(arguments["classe_id"]))
        get_visible_class(scope, class_id)
        comparison_data: dict[str, object] = {"classe_id": str(class_id)}
        comparison_facts: list[dict[str, object]] = []
        for period_name in ("periode_a", "periode_b"):
            period = arguments[period_name]
            if not isinstance(period, Mapping):
                raise AssistantValidationError("Les deux périodes doivent être des objets valides.")
            result = dashboard_kpis(
                actor,
                {"classe": str(class_id), "du": period["du"], "au": period["au"]},
            )
            comparison_data[period_name] = _json_value(result)
            comparison_facts.extend(
                _fact(period.get(field), "date", "compare_periods") for field in ("du", "au")
            )
            sessions, modules = result["seances"], result["modules"]
            if isinstance(sessions, Mapping):
                comparison_facts.append(
                    _fact(sessions.get("minutes_effectuees"), "minutes", "compare_periods")
                )
            if isinstance(modules, Mapping):
                comparison_facts.append(
                    _fact(modules.get("effectue_minutes"), "minutes", "compare_periods")
                )
        return ToolResult(
            _bounded_data(comparison_data), frozenset({class_id}), tuple(comparison_facts)
        )

    if name == "list_attention_modules":
        class_id = UUID(str(arguments["classe_id"]))
        get_visible_class(scope, class_id)
        attention_data = dashboard_attention(actor, {"classe": str(class_id)})
        attention_rows = attention_data.get("modules", [])
        shown_attention = (
            list(attention_rows)[:MAX_ROWS] if isinstance(attention_rows, list) else []
        )
        attention_facts: list[dict[str, object]] = []
        for row in shown_attention:
            if not isinstance(row, Mapping):
                continue
            attention_facts.extend(
                _fact(row.get(field), unit, "list_attention_modules")
                for field, unit in (
                    ("effectue_minutes", "minutes"),
                    ("restant_minutes", "minutes"),
                    ("depassement_minutes", "minutes"),
                    ("taux_effectue", "pourcentage"),
                    ("seances_non_renseignees", "séances"),
                )
            )
        if isinstance(attention_rows, list):
            attention_facts.append(_fact(len(attention_rows), "modules", "list_attention_modules"))
        return ToolResult(
            _bounded_data(
                {
                    "modules": _json_value(shown_attention),
                    "tronque": len(attention_rows) > MAX_ROWS
                    if isinstance(attention_rows, list)
                    else False,
                }
            ),
            frozenset({class_id}),
            tuple(attention_facts),
        )

    if name == "generate_report":
        canonical = json.dumps(
            {"name": name, "arguments": arguments},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        report_idempotency_key = uuid5(_TOOL_NAMESPACE, f"{request_id}:{canonical}")
        report_parameters = arguments["parametres"]
        if not isinstance(report_parameters, Mapping):
            raise AssistantValidationError("Les paramètres du rapport ne sont pas valides.")
        report = demander_rapport(
            actor,
            type_rapport=str(arguments["type"]),
            format_rapport=str(arguments["format"]),
            parametres=report_parameters,
            cle_idempotence=report_idempotency_key,
            request_id=request_id,
            ip=ip,
        )
        download_url = reverse("reports-detail", kwargs={"rapport_id": report.pk})
        return ToolResult(
            _bounded_data(
                {
                    "rapport_id": str(report.pk),
                    "type": report.type,
                    "format": report.format,
                    "etat": report.etat,
                    "lignes": report.nombre_lignes,
                    "url": download_url,
                }
            ),
            select_report_covered_class_ids(report.pk),
            (_fact(report.nombre_lignes, "lignes", name),),
        )

    raise AssistantValidationError("Cet outil n'est pas autorisé.")


def dispatch_tool(
    actor: Utilisateur,
    *,
    name: str,
    arguments: Mapping[str, object],
    request_id: str,
    ip: str | None,
    class_scope: set[UUID] | frozenset[UUID] | None = None,
) -> ToolResult:
    """Validate and execute one fixed tool inside the actor's current scope."""
    if (
        not actor.is_authenticated
        or not actor.is_active
        or actor.role not in {Utilisateur.Role.DIRECTEUR, Utilisateur.Role.DELEGUE}
    ):
        raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
    scope = build_scope(actor)
    if not scope.has_access:
        raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
    normalized = normaliser_arguments_outil(name, arguments)
    pinned_classes = set(class_scope or ())
    if pinned_classes:
        if name == "get_overview":
            requested_values = normalized.get("classe_ids", [])
            if not isinstance(requested_values, list):
                raise AssistantValidationError("classe_ids doit être une liste d'identifiants.")
            requested_classes = {UUID(str(item)) for item in requested_values}
            if requested_classes and not requested_classes.issubset(pinned_classes):
                raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
            normalized["classe_ids"] = sorted(pinned_classes, key=str)
        elif "classe_id" in normalized and UUID(str(normalized["classe_id"])) not in pinned_classes:
            raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
        elif name == "generate_report":
            if len(pinned_classes) != 1:
                raise AssistantValidationError(
                    "Une conversation doit être rattachée à une seule classe pour générer "
                    "un rapport."
                )
            report_parameters = normalized.get("parametres")
            if not isinstance(report_parameters, Mapping):
                raise AssistantValidationError("Les paramètres du rapport ne sont pas valides.")
            pinned_class_id = str(next(iter(pinned_classes)))
            requested_class_id = report_parameters.get("classe")
            if requested_class_id not in (None, pinned_class_id):
                raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
            normalized["parametres"] = {**report_parameters, "classe": pinned_class_id}
    try:
        result = _execute_validated_tool(
            actor=actor,
            scope=scope,
            name=name,
            arguments=normalized,
            request_id=request_id,
            ip=ip,
        )
        if pinned_classes and not result.class_ids.issubset(pinned_classes):
            raise AssistantNotFoundError("La ressource demandée n'est pas disponible.")
        return result
    except (Http404, PolicyViolation, ReportNotFoundError) as exc:
        raise AssistantNotFoundError("La ressource demandée n'est pas disponible.") from exc
    except ReportValidationError as exc:
        raise AssistantValidationError("Les paramètres de rapport ne sont pas valides.") from exc
