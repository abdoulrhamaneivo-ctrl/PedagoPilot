"""In-memory renderers for private PDF, XLSX, and CSV report artifacts."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from math import isfinite
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import reportlab
from openpyxl import Workbook
from openpyxl.drawing.image import Image as WorkbookImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as ReportImage
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_SIGNATURE_NOTICE = "signé électroniquement par confirmation authentifiée"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FILTER_JSON_LIMIT = 20_000
SpreadsheetValue = str | int | float | bool | Decimal | date | datetime | None
_ALLOWED_FORMATS: dict[str, frozenset[str]] = {
    "BILAN_HEBDOMADAIRE": frozenset({"PDF", "XLSX"}),
    "BILAN_PERIODE": frozenset({"PDF", "XLSX"}),
    "FICHE_MODULE": frozenset({"PDF", "XLSX"}),
    "RAPPORT_ENSEIGNANT": frozenset({"PDF", "XLSX"}),
    "HEURES_NON_DISPENSEES": frozenset({"PDF", "XLSX", "CSV"}),
    "JOURNAL_DECLARATIONS": frozenset({"PDF", "CSV"}),
    "COMPARAISON": frozenset({"PDF"}),
}


def _plain_text(value: object) -> str:
    """Convert a report value to a bounded, stable textual representation."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Oui" if value else "Non"
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        normalized = format(value.normalize(), "f")
        return normalized.replace(".", ",")
    if isinstance(value, float):
        if not isfinite(value):
            return str(value)
        normalized = format(Decimal(str(value)).normalize(), "f")
        return normalized.replace(".", ",")
    if isinstance(value, (str, int)):
        return str(value)
    if isinstance(value, Mapping):
        return _json_text(value)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return ", ".join(_plain_text(item) for item in value)
    return str(value)


def _json_text(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=_plain_text)
    if len(text) > _FILTER_JSON_LIMIT:
        return text[: _FILTER_JSON_LIMIT - 1] + "…"
    return text


def _spreadsheet_text(value: object) -> SpreadsheetValue:
    """Keep typed numeric cells while neutralizing formula-looking text values."""
    if value is None or isinstance(value, (bool, int, float, Decimal, date, datetime)):
        return value
    text = _plain_text(value)
    if text.startswith(_FORMULA_PREFIXES) or text.lstrip(" \t\r\n").startswith(
        ("=", "+", "-", "@")
    ):
        return f"'{text}"
    return text


def _safe_pdf_text(value: object) -> str:
    """Escape untrusted data before placing it in ReportLab's paragraph markup."""
    text = _plain_text(value)
    # XML 1.0 excludes several control characters. Replace them before escaping.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "�", text)
    return escape(text).replace("\n", "<br/>")


def _metadata_rows(metadata: Mapping[str, object]) -> list[tuple[str, str]]:
    generated = metadata.get("genere_le", metadata.get("generated_at", ""))
    author = metadata.get("auteur", metadata.get("author", ""))
    filters = metadata.get("filtres", metadata.get("filters", {}))
    version = metadata.get(
        "version_application", metadata.get("app_version", metadata.get("version", ""))
    )
    return [
        ("Date de génération", _plain_text(generated)),
        ("Auteur", _plain_text(author)),
        ("Filtres", _json_text(filters)),
        ("Version de l’application", _plain_text(version)),
        ("Mention de signature", _SIGNATURE_NOTICE),
    ]


def _human_datetime(value: object) -> str:
    """Format export timestamps for people instead of exposing ISO/API syntax."""
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = _plain_text(value)
        if not raw:
            return ""
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(ZoneInfo("Africa/Abidjan"))
    return parsed.strftime("%d/%m/%Y à %H:%M")


def _human_date(value: object) -> str:
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    raw = _plain_text(value)
    if not raw:
        return ""
    try:
        return date.fromisoformat(raw).strftime("%d/%m/%Y")
    except ValueError:
        return raw


def _xlsx_bytes(
    *,
    titre: str,
    metadata: Mapping[str, object],
    colonnes: Sequence[str],
    lignes: Sequence[Mapping[str, object]],
) -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    if worksheet is None:
        raise RuntimeError("Workbook did not create an active worksheet.")
    worksheet.title = "Rapport"
    worksheet.sheet_view.showGridLines = False

    worksheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, len(colonnes)))
    title_cell = worksheet.cell(row=1, column=1, value=_spreadsheet_text(titre))
    title_cell.font = Font(name="Calibri", size=16, bold=True, color="17365D")
    title_cell.alignment = Alignment(vertical="center")
    worksheet.row_dimensions[1].height = 26

    for row_number, (label, value) in enumerate(_metadata_rows(metadata), start=3):
        worksheet.cell(row=row_number, column=1, value=label).font = Font(bold=True, color="17365D")
        worksheet.cell(row=row_number, column=2, value=_spreadsheet_text(value))
        worksheet.cell(row=row_number, column=2).alignment = Alignment(
            wrap_text=True, vertical="top"
        )

    header_row = len(_metadata_rows(metadata)) + 4
    header_fill = PatternFill(fill_type="solid", fgColor="17365D")
    for column_number, label in enumerate(colonnes, start=1):
        cell = worksheet.cell(row=header_row, column=column_number, value=_spreadsheet_text(label))
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")

    for row_number, row in enumerate(lignes, start=header_row + 1):
        for column_number, label in enumerate(colonnes, start=1):
            cell_value = _spreadsheet_text(row.get(label))
            cell = worksheet.cell(row=row_number, column=column_number, value=cell_value)
            if isinstance(cell_value, str):
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            elif isinstance(cell_value, Decimal):
                cell.number_format = "0.##"
            elif isinstance(cell_value, float) and isfinite(cell_value):
                cell.number_format = "0.##"

    worksheet.freeze_panes = f"A{header_row + 1}"
    if colonnes:
        last_column = get_column_letter(len(colonnes))
        last_row = max(header_row, header_row + len(lignes))
        worksheet.auto_filter.ref = f"A{header_row}:{last_column}{last_row}"

    for column_number, label in enumerate(colonnes, start=1):
        values = [label, *(_plain_text(row.get(label)) for row in lignes[:250])]
        width = min(max(max((len(value) for value in values), default=12) + 2, 12), 48)
        worksheet.column_dimensions[get_column_letter(column_number)].width = width
    worksheet.column_dimensions["A"].width = max(worksheet.column_dimensions["A"].width or 12, 24)
    worksheet.column_dimensions["B"].width = max(worksheet.column_dimensions["B"].width or 12, 36)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _bilan_period_xlsx_bytes(
    *,
    titre: str,
    metadata: Mapping[str, object],
    lignes: Sequence[Mapping[str, object]],
) -> bytes:
    """Create a branded workbook with a global view and one useful sheet per class."""
    workbook = Workbook()
    summary = workbook.active
    if summary is None:
        raise RuntimeError("Workbook did not create an active worksheet.")
    summary.title = "Synthèse globale"
    module_rows = [row for row in lignes if row.get("Type de ligne") == "MODULE"]
    period_rows = [row for row in lignes if row.get("Type de ligne") != "MODULE"]
    class_metadata = metadata.get("classes", [])
    classes = (
        [item for item in class_metadata if isinstance(item, Mapping)]
        if isinstance(class_metadata, list)
        else []
    )
    classes.sort(
        key=lambda item: (
            _plain_text(item.get("nom")).casefold(),
            _plain_text(item.get("filiere")).casefold(),
            _plain_text(item.get("promotion")).casefold(),
            _plain_text(item.get("id")),
        )
    )

    modules_by_class: dict[str, list[Mapping[str, object]]] = {}
    for row in module_rows:
        key = _plain_text(row.get("Identifiant classe"))
        modules_by_class.setdefault(key, []).append(row)

    class_title_by_id: dict[str, str] = {}
    for item in classes:
        class_id = _plain_text(item.get("id"))
        class_title_by_id[class_id] = " · ".join(
            part
            for part in (
                _plain_text(item.get("filiere")),
                _plain_text(item.get("nom")),
                _plain_text(item.get("promotion")),
                _plain_text(item.get("annee")),
            )
            if part
        )
    if not classes:
        for row in module_rows:
            class_id = _plain_text(row.get("Identifiant classe"))
            class_title_by_id.setdefault(class_id, _plain_text(row.get("Classe")))

    headers = [
        "Classe",
        "Module",
        "Volume officiel (h)",
        "Heures effectuées",
        "Heures restantes",
        "Statut",
        "Professeur(s)",
        "Évaluation",
    ]
    green = "07553F"
    green_light = "EAF3EE"
    gold = "A87300"
    muted = "64746D"
    rule = "DCE6E0"
    header_fill = PatternFill("solid", fgColor=green)
    alternate_fill = PatternFill("solid", fgColor="F6F9F7")
    pale_fill = PatternFill("solid", fgColor=green_light)
    thin_rule = Border(bottom=Side(style="hair", color=rule))

    def setup_sheet(sheet: Any, sheet_title: str, subtitle: str) -> None:
        sheet.sheet_view.showGridLines = False
        sheet.freeze_panes = "A13"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.page_margins.left = 0.25
        sheet.page_margins.right = 0.25
        logo_path = Path(__file__).parent / "assets" / "pedago-pilot-logo.png"
        if logo_path.is_file():
            logo = WorkbookImage(str(logo_path))
            logo.width, logo.height = 112, 79
            sheet.add_image(logo, "A1")
        sheet.merge_cells(start_row=1, start_column=2, end_row=1, end_column=8)
        title_cell = sheet.cell(row=1, column=2, value=_spreadsheet_text(sheet_title))
        title_cell.font = Font(name="Calibri", size=16, bold=True, color=green)
        title_cell.alignment = Alignment(vertical="center")
        sheet.row_dimensions[1].height = 58
        sheet.merge_cells(start_row=2, start_column=2, end_row=2, end_column=8)
        subtitle_cell = sheet.cell(row=2, column=2, value=_spreadsheet_text(subtitle))
        subtitle_cell.font = Font(name="Calibri", size=10, color=muted)
        subtitle_cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[2].height = 30
        generated = _human_datetime(metadata.get("genere_le", ""))
        author = _plain_text(metadata.get("auteur", ""))
        filters = metadata.get("filtres", {})
        period = ""
        if isinstance(filters, Mapping):
            start = _plain_text(filters.get("du", ""))
            end = _plain_text(filters.get("au", ""))
            if start or end:
                period = (
                    f"Période des séances : {_human_date(start)} au {_human_date(end)} · "
                    "les heures par module restent cumulées."
                )
        sheet.cell(row=4, column=1, value="Généré le").font = Font(bold=True, color=green)
        sheet.cell(row=4, column=2, value=_spreadsheet_text(generated)).font = Font(color=muted)
        sheet.cell(row=5, column=1, value="Préparé par").font = Font(bold=True, color=green)
        sheet.cell(row=5, column=2, value=_spreadsheet_text(author)).font = Font(color=muted)
        sheet.merge_cells(start_row=6, start_column=1, end_row=6, end_column=8)
        note = sheet.cell(row=6, column=1, value=_spreadsheet_text(period))
        note.font = Font(size=9, italic=True, color=muted)
        note.alignment = Alignment(wrap_text=True)
        sheet.row_dimensions[6].height = 22

    def add_kpis(sheet: Any, rows: Sequence[Mapping[str, object]], start_row: int = 8) -> None:
        statuses = [_plain_text(row.get("Statut")) for row in rows]
        official = sum((row.get("Heures officielles") or 0 for row in rows), 0)
        done = sum((row.get("Heures effectuées") or 0 for row in rows), 0)
        remaining = sum((row.get("Heures restantes") or 0 for row in rows), 0)
        composed = sum(_plain_text(row.get("Évaluation")) == "Composé" for row in rows)
        items: list[tuple[str, object]] = [
            ("Modules", len(rows)),
            ("Terminés", sum(status == "TERMINE" for status in statuses)),
            (
                "Heures réalisées / officielles",
                f"{_plain_text(done)} / {_plain_text(official)} h",
            ),
            (
                "Heures restantes",
                f"{_plain_text(remaining)} h · {composed} "
                f"{'examen composé' if composed == 1 else 'examens composés'}",
            ),
        ]
        spans = ((1, 2), (3, 4), (5, 6), (7, 8))
        for (label, value), (left, right) in zip(items, spans, strict=True):
            sheet.merge_cells(
                start_row=start_row, start_column=left, end_row=start_row, end_column=right
            )
            sheet.merge_cells(
                start_row=start_row + 1, start_column=left, end_row=start_row + 1, end_column=right
            )
            label_cell = sheet.cell(row=start_row, column=left, value=label)
            label_cell.font = Font(size=9, color=muted)
            value_cell = sheet.cell(row=start_row + 1, column=left, value=_spreadsheet_text(value))
            value_cell.font = Font(size=12, bold=True, color=green)
            for row_index in (start_row, start_row + 1):
                for column_index in range(left, right + 1):
                    sheet.cell(row=row_index, column=column_index).fill = pale_fill
                    sheet.cell(row=row_index, column=column_index).border = Border(
                        bottom=Side(style="thin", color=rule)
                    )
        sheet.row_dimensions[start_row].height = 20
        sheet.row_dimensions[start_row + 1].height = 24

    def write_module_table(
        sheet: Any,
        rows: Sequence[Mapping[str, object]],
        start_row: int = 13,
        *,
        include_class: bool = True,
    ) -> int:
        actual_headers = headers if include_class else headers[1:]
        for col_index, label in enumerate(actual_headers, start=1):
            cell = sheet.cell(row=start_row, column=col_index, value=label)
            cell.font = Font(bold=True, color="FFFFFF", size=10)
            cell.fill = header_fill
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.row_dimensions[start_row].height = 32
        for row_index, row in enumerate(rows, start=start_row + 1):
            raw_values: list[object] = [
                _plain_text(row.get("Classe")),
                _plain_text(row.get("Module")),
                row.get("Heures officielles"),
                row.get("Heures effectuées"),
                row.get("Heures restantes"),
                _plain_text(row.get("Statut")),
                _plain_text(row.get("Professeur(s)")),
                _plain_text(row.get("Évaluation")),
            ]
            if not include_class:
                raw_values = raw_values[1:]
            for col_index, value in enumerate(raw_values, start=1):
                cell_value = _spreadsheet_text(value)
                cell = sheet.cell(row=row_index, column=col_index, value=cell_value)
                cell.border = thin_rule
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if (row_index - start_row) % 2 == 0:
                    cell.fill = alternate_fill
                if col_index in ({3, 4, 5} if include_class else {2, 3, 4}):
                    cell.number_format = "0.##"
                    cell.alignment = Alignment(horizontal="right", vertical="top")
            sheet.row_dimensions[row_index].height = 29
            status_col = 6 if include_class else 5
            exam_col = 8 if include_class else 7
            status_cell = sheet.cell(row=row_index, column=status_col)
            if status_cell.value == "TERMINE":
                status_cell.value = "Terminé"
                status_cell.font = Font(bold=True, color=green)
            elif status_cell.value == "CLOTURE_EXCEPTIONNEL":
                status_cell.value = "Clôturé exceptionnellement"
                status_cell.font = Font(color=gold)
            elif status_cell.value == "EN_COURS":
                status_cell.value = "En cours"
            elif status_cell.value == "NON_COMMENCE":
                status_cell.value = "À commencer"
            exam_cell = sheet.cell(row=row_index, column=exam_col)
            if exam_cell.value == "Composé":
                exam_cell.font = Font(bold=True, color=green)
            elif isinstance(exam_cell.value, str) and (
                "Programmé" in exam_cell.value or "Reprogrammé" in exam_cell.value
            ):
                exam_cell.font = Font(bold=True, color="B42318")
        last_row = start_row + len(rows)
        if rows:
            sheet.auto_filter.ref = (
                f"A{start_row}:{get_column_letter(len(actual_headers))}{last_row}"
            )
        sheet.freeze_panes = f"A{start_row + 1}"
        return last_row

    setup_sheet(
        summary,
        titre,
        "Synthèse pédagogique · modules, heures cumulées et examens des classes autorisées.",
    )
    add_kpis(summary, module_rows)
    last_module_row = write_module_table(summary, module_rows)
    current_period_rows = [
        row
        for row in period_rows
        if _plain_text(row.get("Type de ligne")) == "INDICATEUR"
        and _plain_text(row.get("Indicateur")).startswith("PERIODE_COURANTE · ")
        and bool(row.get("Nombre") or row.get("Minutes"))
    ]
    if current_period_rows:
        section_row = last_module_row + 3
        summary.merge_cells(
            start_row=section_row, start_column=1, end_row=section_row, end_column=5
        )
        section = summary.cell(row=section_row, column=1, value="Séances sur la période")
        section.font = Font(size=12, bold=True, color=green)
        period_headers = ("État", "Nombre de séances", "Durée programmée (h)")
        for col_index, label in enumerate(period_headers, start=1):
            cell = summary.cell(row=section_row + 1, column=col_index, value=label)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
        for row_index, row in enumerate(current_period_rows, start=section_row + 2):
            minutes = row.get("Minutes") or 0
            values = (
                _pdf_friendly(row.get("Statut")),
                row.get("Nombre", 0),
                (Decimal(str(minutes)) / Decimal(60)).quantize(Decimal("0.01")),
            )
            for col_index, value in enumerate(values, start=1):
                cell = summary.cell(row=row_index, column=col_index, value=_spreadsheet_text(value))
                cell.border = thin_rule
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if (row_index - section_row) % 2 == 0:
                    cell.fill = alternate_fill
            summary.cell(row=row_index, column=3).number_format = "0.##"

    for class_index, item in enumerate(classes, start=1):
        class_id = _plain_text(item.get("id"))
        class_rows = modules_by_class.get(class_id, [])
        safe_name = (
            re.sub(r"[\\/*?:\[\]]", " ", _plain_text(item.get("nom"))).strip()
            or f"Classe {class_index}"
        )
        base_name = safe_name[:31]
        candidate = base_name
        suffix = 2
        while candidate in workbook.sheetnames:
            suffix_text = f" {suffix}"
            candidate = f"{base_name[: 31 - len(suffix_text)]}{suffix_text}"
            suffix += 1
        sheet = workbook.create_sheet(candidate)
        setup_sheet(
            sheet,
            class_title_by_id.get(class_id, safe_name),
            "Progression cumulée de la classe · cours issus du planning officiel courant.",
        )
        add_kpis(sheet, class_rows)
        write_module_table(sheet, class_rows, include_class=False)

    widths = (22, 40, 18, 18, 18, 27, 32, 28)
    for sheet in workbook.worksheets:
        for column_index, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(column_index)].width = width
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.print_title_rows = "12:13"
        sheet.sheet_view.zoomScale = 90
        sheet.oddFooter.center.text = "PÉDAGO PILOT · EMSP · Rapport pédagogique"
        sheet.oddFooter.right.text = "Page &[Page] / &[Pages]"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _csv_bytes(
    *,
    titre: str,
    metadata: Mapping[str, object],
    colonnes: Sequence[str],
    lignes: Sequence[Mapping[str, object]],
) -> bytes:
    text_buffer = io.StringIO(newline="")
    writer = csv.writer(text_buffer, dialect="excel", lineterminator="\r\n")
    writer.writerow([_spreadsheet_text(titre)])
    for label, value in _metadata_rows(metadata):
        writer.writerow([label, _spreadsheet_text(value)])
    writer.writerow([])
    writer.writerow([_spreadsheet_text(label) for label in colonnes])
    for row in lignes:
        writer.writerow([_spreadsheet_text(row.get(label)) for label in colonnes])
    return text_buffer.getvalue().encode("utf-8-sig")


def _register_pdf_fonts() -> tuple[str, str]:
    """Use a bundled/system Unicode font for French text when available."""
    candidates = (
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ),
        (
            Path(str(reportlab.__file__)).parent / "fonts" / "Vera.ttf",
            Path(str(reportlab.__file__)).parent / "fonts" / "VeraBd.ttf",
        ),
    )
    for regular_path, bold_path in candidates:
        if not regular_path.is_file() or not bold_path.is_file():
            continue
        regular_name = "PedaGoSans"
        bold_name = "PedaGoSans-Bold"
        registered = set(pdfmetrics.getRegisteredFontNames())
        if regular_name not in registered:
            pdfmetrics.registerFont(TTFont(regular_name, str(regular_path)))
        if bold_name not in registered:
            pdfmetrics.registerFont(TTFont(bold_name, str(bold_path)))
        return regular_name, bold_name
    return "Helvetica", "Helvetica-Bold"


_PDF_STATUS_LABELS = {
    "EFFECTUE": "Effectué",
    "ANNULE": "Annulée",
    "REPORTE": "Reportée",
    "NON_EFFECTUE": "Non effectué",
    "PARTIEL": "Partiellement effectué",
    "NON_RENSEIGNE": "À renseigner",
    "TERMINE": "Terminé",
    "CLOTURE_EXCEPTIONNEL": "Clôturé exceptionnellement",
    "NON_COMMENCE": "Non commencé",
    "EN_COURS": "En cours",
    "VOLUME_ATTEINT": "Volume atteint · fin à signaler",
    "SIGNATURE": "Déclaration signée",
    "SEANCE": "Séance",
    "MODULE": "Progression du module",
    "INDICATEUR": "Synthèse",
    "VARIATION": "Évolution",
    "MODULE_A_SURVEILLER": "Module à surveiller",
    "EVENEMENT_MODULE": "Événement du module",
    "AJOUTEE": "Ajoutée",
    "SUPPRIMEE": "Supprimée",
    "MODIFIEE": "Modifiée",
}


def _pdf_minutes(value: object) -> str:
    try:
        minutes = int(value)  # Report service emits whole-minute values.
    except (TypeError, ValueError):
        return _plain_text(value)
    hours = (Decimal(abs(minutes)) / Decimal(60)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    rendered = format(hours.normalize(), "f").replace(".", ",")
    return f"{'−' if minutes < 0 else ''}{rendered} h"


def _pdf_hour_value(value: object) -> str:
    if value in (None, ""):
        return "—"
    try:
        hours = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return _plain_text(value)
    rendered = format(hours.normalize(), "f").replace(".", ",")
    return f"{rendered} h"


def _period_pdf_bytes(
    *, titre: str, metadata: Mapping[str, object], lignes: Sequence[Mapping[str, object]]
) -> bytes:
    """Render a director-ready period summary without raw filters or comparison noise."""
    buffer = io.BytesIO()
    page_size = landscape(A4)
    margin = 32
    document = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=30,
        bottomMargin=42,
        title=_plain_text(titre),
        author=_plain_text(metadata.get("auteur", metadata.get("author", "PÉDAGO PILOT"))),
        subject="Bilan pédagogique PÉDAGO PILOT",
    )
    regular_font, bold_font = _register_pdf_fonts()
    green = colors.HexColor("#07553f")
    green_light = colors.HexColor("#edf5f0")
    muted = colors.HexColor("#596b62")
    rule = colors.HexColor("#d8e2dc")
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "PeriodReportTitle", parent=styles["Title"], fontName=bold_font,
        fontSize=17, leading=21, alignment=TA_LEFT, textColor=green, spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "PeriodReportSubtitle", parent=styles["BodyText"], fontName=regular_font,
        fontSize=8.5, leading=12, textColor=muted,
    )
    section_style = ParagraphStyle(
        "PeriodReportSection", parent=styles["Heading2"], fontName=bold_font,
        fontSize=10.5, leading=13, textColor=green, spaceBefore=10, spaceAfter=5,
    )
    label_style = ParagraphStyle(
        "PeriodReportKpiLabel", parent=styles["BodyText"], fontName=regular_font,
        fontSize=7.5, leading=9, textColor=muted, alignment=TA_LEFT,
    )
    value_style = ParagraphStyle(
        "PeriodReportKpiValue", parent=styles["BodyText"], fontName=bold_font,
        fontSize=12, leading=15, textColor=green, alignment=TA_LEFT,
    )
    header_style = ParagraphStyle(
        "PeriodReportHeader", parent=styles["BodyText"], fontName=bold_font,
        fontSize=8, leading=10, textColor=colors.white, wordWrap="CJK",
    )
    cell_style = ParagraphStyle(
        "PeriodReportCell", parent=styles["BodyText"], fontName=regular_font,
        fontSize=8, leading=10, textColor=colors.HexColor("#202b25"), wordWrap="CJK",
    )
    small_style = ParagraphStyle(
        "PeriodReportSmall", parent=styles["BodyText"], fontName=regular_font,
        fontSize=7.5, leading=10, textColor=muted,
    )

    module_rows = [row for row in lignes if _plain_text(row.get("Type de ligne")) == "MODULE"]
    class_names = list(dict.fromkeys(_plain_text(row.get("Classe")) for row in module_rows if row.get("Classe")))
    metadata_classes = metadata.get("classes", [])
    if not class_names and isinstance(metadata_classes, list):
        for item in metadata_classes:
            if isinstance(item, Mapping):
                name = _plain_text(item.get("nom"))
                if name and name not in class_names:
                    class_names.append(name)
    filters = metadata.get("filtres", {})
    start = end = ""
    if isinstance(filters, Mapping):
        start = _human_date(filters.get("du"))
        end = _human_date(filters.get("au"))
    period = f"Séances du {start} au {end}" if start and end else "Bilan de la période sélectionnée"
    class_label = ", ".join(class_names) if class_names else "Classes autorisées"
    generated = _human_datetime(metadata.get("genere_le", ""))
    author = _plain_text(metadata.get("auteur", ""))

    title_content: Any = Paragraph(_safe_pdf_text(titre), title_style)
    logo_path = Path(__file__).parent / "assets" / "pedago-pilot-logo.png"
    if logo_path.is_file():
        title_content = Table(
            [[ReportImage(str(logo_path), width=55, height=39), title_content]],
            colWidths=[65, document.width - 65],
            style=TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]),
        )
    story: list[Any] = [
        title_content,
        Paragraph(
            _safe_pdf_text(f"{class_label}  ·  {period}  ·  Généré le {generated}"
                           + (f"  ·  Préparé par {author}" if author else "")),
            subtitle_style,
        ),
        Spacer(1, 10),
    ]

    def number(row: Mapping[str, object], key: str) -> Decimal:
        try:
            return Decimal(str(row.get(key) or 0))
        except Exception:
            return Decimal(0)

    statuses = [_plain_text(row.get("Statut")) for row in module_rows]
    total_official = sum((number(row, "Heures officielles") for row in module_rows), Decimal(0))
    total_done = sum((number(row, "Heures effectuées") for row in module_rows), Decimal(0))
    total_remaining = sum((number(row, "Heures restantes") for row in module_rows), Decimal(0))
    composed = sum(_plain_text(row.get("Évaluation")) == "Composé" for row in module_rows)
    kpis = [
        ("Modules suivis", str(len(module_rows))),
        ("Modules terminés", str(statuses.count("TERMINE"))),
        ("Heures effectuées / officielles", f"{_pdf_hour_value(total_done)} / {_pdf_hour_value(total_official)}"),
        ("Heures restantes", _pdf_hour_value(total_remaining)),
        ("Examens composés", str(composed)),
    ]
    card_width = document.width / len(kpis)
    kpi_table = Table(
        [
            [Paragraph(_safe_pdf_text(label), label_style) for label, _ in kpis],
            [Paragraph(_safe_pdf_text(value), value_style) for _, value in kpis],
        ],
        colWidths=[card_width] * len(kpis),
        rowHeights=[20, 25],
    )
    kpi_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), green_light),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.5, rule),
        ("BOX", (0, 0), (-1, -1), 0.5, rule),
    ]))
    story.extend([kpi_table, Paragraph("Progression des modules", section_style)])
    multi_class = len(class_names) > 1
    module_headers = (["Classe"] if multi_class else []) + [
        "Module", "Volume officiel", "Effectué", "Restant", "Statut", "Professeur(s)", "Examen",
    ]
    module_data: list[list[Any]] = [[Paragraph(_safe_pdf_text(value), header_style) for value in module_headers]]
    for row in module_rows:
        values: list[object] = ([row.get("Classe")] if multi_class else []) + [
            row.get("Module"), _pdf_hour_value(row.get("Heures officielles")),
            _pdf_hour_value(row.get("Heures effectuées")),
            _pdf_hour_value(row.get("Heures restantes")),
            _pdf_friendly(row.get("Statut")), row.get("Professeur(s)"), row.get("Évaluation"),
        ]
        module_data.append([Paragraph(_safe_pdf_text(value), cell_style) for value in values])
    if len(module_data) == 1:
        module_data.append([Paragraph("Aucun module ne correspond à ce rapport.", cell_style)]
                           + [Paragraph("", cell_style) for _ in module_headers[1:]])
    module_weights = ([1.0] if multi_class else []) + [2.3, 0.9, 0.8, 0.8, 1.25, 1.5, 1.15]
    module_table = LongTable(
        module_data,
        colWidths=[document.width * weight / sum(module_weights) for weight in module_weights],
        repeatRows=1,
        splitByRow=1,
    )
    module_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), green),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, green),
        ("LINEBELOW", (0, 1), (-1, -1), 0.35, rule),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8f6")]),
    ]))
    story.append(module_table)

    period_rows = []
    for row in lignes:
        if _plain_text(row.get("Type de ligne")) != "INDICATEUR":
            continue
        indicator = _plain_text(row.get("Indicateur"))
        if not indicator.startswith("PERIODE_COURANTE · "):
            continue
        if not row.get("Nombre") and not row.get("Minutes"):
            continue
        status_code = indicator.split(" · ", maxsplit=1)[1]
        period_rows.append((status_code, row.get("Nombre") or 0, row.get("Minutes") or 0))
    status_order = {
        "EFFECTUE": 0,
        "PARTIEL": 1,
        "NON_EFFECTUE": 2,
        "NON_RENSEIGNE": 3,
        "REPORTE": 4,
        "ANNULE": 5,
    }
    period_rows.sort(key=lambda item: (status_order.get(item[0], 99), item[0]))
    story.append(Paragraph("Séances de la période", section_style))
    if period_rows:
        activity_headers = ["État", "Nombre de séances", "Durée programmée"]
        activity_data = [[Paragraph(_safe_pdf_text(value), header_style) for value in activity_headers]]
        for status, count, minutes in period_rows:
            activity_data.append([
                Paragraph(_safe_pdf_text(_pdf_friendly(status)), cell_style),
                Paragraph(_safe_pdf_text(count), cell_style),
                Paragraph(_safe_pdf_text(_pdf_minutes(minutes)), cell_style),
            ])
        activity_table = Table(activity_data, colWidths=[document.width * 0.55, document.width * 0.2, document.width * 0.25], repeatRows=1)
        activity_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), green),
            ("LINEBELOW", (0, 1), (-1, -1), 0.35, rule),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8f6")]),
        ]))
        story.append(activity_table)
    else:
        story.append(Paragraph("Aucune séance n’est enregistrée pour cette période.", small_style))
    story.extend([
        Spacer(1, 7),
        Paragraph(
            "Les heures de progression sont cumulées depuis le début du calendrier officiel. "
            "La période choisie filtre uniquement le tableau des séances.",
            small_style,
        ),
    ])

    def draw_footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(regular_font, 7)
        canvas.setFillColor(muted)
        canvas.drawString(margin, 22, _SIGNATURE_NOTICE)
        canvas.drawRightString(page_size[0] - margin, 22, f"Page {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buffer.getvalue()


def _pdf_friendly(value: object) -> str:
    text = _plain_text(value)
    if text in _PDF_STATUS_LABELS:
        return _PDF_STATUS_LABELS[text]
    if isinstance(value, (date, datetime)):
        return value.strftime("%d/%m/%Y %H:%M" if isinstance(value, datetime) else "%d/%m/%Y")
    if isinstance(value, str):
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            try:
                parsed_datetime = datetime.fromisoformat(value)
            except ValueError:
                pass
            else:
                return parsed_datetime.strftime("%d/%m/%Y %H:%M")
        else:
            return parsed_date.strftime("%d/%m/%Y")
    return text.replace("_", " ").capitalize() if re.fullmatch(r"[A-Z][A-Z0-9_]+", text) else text


def _pdf_indicator(value: object) -> str:
    text = _plain_text(value)
    if " · " in text:
        prefix, suffix = text.split(" · ", maxsplit=1)
        prefix = {
            "SEMAINE": "Semaine",
            "ENSEIGNANT": "Enseignant",
            "PERIODE_COURANTE": "Période sélectionnée",
            "PERIODE_PRECEDENTE": "Période précédente",
        }.get(prefix, _pdf_friendly(prefix))
        return f"{prefix} · {_pdf_friendly(suffix)}"
    return {
        "TOTAL_MINUTES_PROGRAMMEES": "Durée totale programmée",
        "VARIATION_MINUTES": "Évolution de la durée",
        "PROGRESSION_CUMULEE": "Progression cumulée",
        "MODULE_A_SURVEILLER": "Module à surveiller",
    }.get(text, _pdf_friendly(value))


def _row_value(row: Mapping[str, object], key: str) -> object:
    """Read one report field from the localized row produced by report services."""
    return row.get(key)


def _period_pdf_rows(
    rows: Sequence[Mapping[str, object]],
) -> tuple[list[str], list[dict[str, object]]]:
    """Turn the mixed period summary and cumulative module rows into a readable director table."""
    columns = ["Classe", "Élément", "État", "Séances", "Durée", "Volume officiel", "Reste à faire"]
    rendered: list[dict[str, object]] = []
    period_labels = {
        "PERIODE_COURANTE": "Période sélectionnée",
        "PERIODE_PRECEDENTE": "Période précédente",
    }
    for row in rows:
        kind = str(_row_value(row, "Type de ligne") or "")
        raw_indicator = str(_row_value(row, "Indicateur") or "")
        if kind == "MODULE":
            reason = str(_row_value(row, "Motif / détail") or "")
            remaining_match = re.search(r"restant=(-?\d+)", reason)
            rendered.append(
                {
                    "Classe": _row_value(row, "Classe"),
                    "Élément": _row_value(row, "Module"),
                    "État": _pdf_friendly(_row_value(row, "Statut")),
                    "Séances": "—",
                    "Durée": _pdf_minutes(_row_value(row, "Minutes")),
                    "Volume officiel": _pdf_minutes(_row_value(row, "Variation")),
                    "Reste à faire": _pdf_minutes(remaining_match.group(1))
                    if remaining_match
                    else "—",
                }
            )
            continue

        if kind == "VARIATION":
            status = _pdf_friendly(raw_indicator)
            rendered.append(
                {
                    "Classe": "",
                    "Élément": f"Évolution · {status}",
                    "État": "vs période précédente",
                    "Séances": _row_value(row, "Variation"),
                    "Durée": _pdf_minutes(_row_value(row, "Minutes")),
                    "Volume officiel": "—",
                    "Reste à faire": "—",
                }
            )
            continue

        parts = raw_indicator.split(" · ", maxsplit=1)
        period = period_labels.get(parts[0], _pdf_friendly(parts[0])) if parts else "Période"
        status = (
            _pdf_friendly(parts[1]) if len(parts) > 1 else _pdf_friendly(_row_value(row, "Statut"))
        )
        rendered.append(
            {
                "Classe": "",
                "Élément": f"{period} · {status}",
                "État": status,
                "Séances": _row_value(row, "Nombre"),
                "Durée": _pdf_minutes(_row_value(row, "Minutes")),
                "Volume officiel": "—",
                "Reste à faire": "—",
            }
        )
    return columns, rendered


def _pdf_report_rows(
    type_rapport: str,
    rows: Sequence[Mapping[str, object]],
) -> tuple[list[str], list[dict[str, object]]]:
    """Choose a concise human-facing PDF table; XLSX/CSV retain the full export fields."""
    if type_rapport == "BILAN_PERIODE":
        return _period_pdf_rows(rows)

    layouts: dict[str, list[tuple[str, str]]] = {
        "BILAN_HEBDOMADAIRE": [
            ("Type", "Type de ligne"),
            ("Classe", "Classe"),
            ("Date", "Date"),
            ("Cours / indicateur", "Séance"),
            ("Enseignant", "Enseignant"),
            ("État", "Statut"),
            ("Séances", "Nombre"),
            ("Durée / restant", "Minutes"),
            ("Note", "Motif / détail"),
        ],
        "FICHE_MODULE": [
            ("Date", "Date"),
            ("Cours", "Séance"),
            ("Enseignant", "Enseignant"),
            ("État", "Statut"),
            ("Durée", "Minutes"),
            ("Événement / remarque", "Motif / détail"),
        ],
        "RAPPORT_ENSEIGNANT": [
            ("Date", "Date"),
            ("Classe", "Classe"),
            ("Cours", "Séance"),
            ("Module", "Module"),
            ("État", "Statut"),
            ("Séances", "Nombre"),
            ("Durée", "Minutes"),
            ("Observation", "Observation"),
        ],
        "HEURES_NON_DISPENSEES": [
            ("Date", "Date"),
            ("Classe", "Classe"),
            ("Cours", "Séance"),
            ("Module", "Module"),
            ("Enseignant", "Enseignant"),
            ("État", "Statut"),
            ("Durée", "Minutes"),
            ("Observation", "Observation"),
        ],
        "JOURNAL_DECLARATIONS": [
            ("Date", "Date"),
            ("Classe", "Classe"),
            ("Séance", "Séance"),
            ("État", "Statut"),
            ("Version", "Version"),
            ("Déclarant", "Acteur"),
            ("Rectification", "Rectification"),
        ],
        "COMPARAISON": [
            ("Changement", "Type de ligne"),
            ("Date", "Date"),
            ("Classe", "Classe"),
            ("Cours", "Module"),
            ("Enseignant", "Enseignant"),
            ("État", "Statut"),
            ("Séances", "Nombre"),
            ("Durée", "Minutes"),
            ("Détail", "Motif / détail"),
        ],
    }
    layout = layouts.get(type_rapport)
    if layout is None:
        return list(rows[0].keys()) if rows else [], [dict(row) for row in rows]

    columns = [label for label, _key in layout]
    rendered: list[dict[str, object]] = []
    for row in rows:
        item: dict[str, object] = {}
        for label, key in layout:
            value = _row_value(row, key)
            if key == "Minutes":
                value = _pdf_minutes(value)
            elif key in {"Statut", "Type de ligne"}:
                value = _pdf_friendly(value)
            elif key == "Date":
                value = _pdf_friendly(value)
            elif key == "Indicateur":
                value = _pdf_indicator(value)
            if key == "Séance" and value in (None, "") and row.get("Indicateur"):
                value = _pdf_indicator(row.get("Indicateur"))
            if key == "Séance" and value in (None, "") and row.get("Module"):
                value = row.get("Module")
            if (
                type_rapport == "BILAN_HEBDOMADAIRE"
                and label == "Cours / indicateur"
                and row.get("Type de ligne") == "SEANCE"
            ):
                module = _plain_text(row.get("Module"))
                session = _plain_text(row.get("Séance"))
                value = (
                    f"{module} — {session}"
                    if module and session and module != session
                    else module or session
                )
            if type_rapport == "COMPARAISON" and label == "Changement":
                if row.get("Type de ligne") == "INDICATEUR":
                    value = _pdf_indicator(row.get("Indicateur"))
                elif row.get("Type de ligne") == "VARIATION":
                    value = _pdf_indicator(row.get("Indicateur"))
            item[label] = value
        rendered.append(item)
    return columns, rendered


def _pdf_bytes(
    *,
    type_rapport: str,
    titre: str,
    metadata: Mapping[str, object],
    colonnes: Sequence[str],
    lignes: Sequence[Mapping[str, object]],
) -> bytes:
    if type_rapport == "BILAN_PERIODE":
        return _period_pdf_bytes(titre=titre, metadata=metadata, lignes=lignes)
    colonnes, lignes = _pdf_report_rows(type_rapport, lignes)
    buffer = io.BytesIO()
    page_size = landscape(A4)
    margin = 32
    document = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=34,
        bottomMargin=42,
        title=_plain_text(titre),
        author=_plain_text(metadata.get("auteur", metadata.get("author", "PÉDAGO PILOT"))),
        subject="Export PÉDAGO PILOT",
    )
    regular_font, bold_font = _register_pdf_fonts()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        fontName=bold_font,
        fontSize=16,
        leading=20,
        alignment=TA_LEFT,
        textColor=colors.HexColor("#07553f"),
        spaceAfter=10,
    )
    meta_label_style = ParagraphStyle(
        "ReportMetaLabel",
        parent=styles["BodyText"],
        fontName=bold_font,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#07553f"),
    )
    meta_value_style = ParagraphStyle(
        "ReportMetaValue",
        parent=styles["BodyText"],
        fontName=regular_font,
        fontSize=8,
        leading=10,
        wordWrap="CJK",
    )
    table_header_style = ParagraphStyle(
        "ReportTableHeader",
        parent=styles["BodyText"],
        fontName=bold_font,
        fontSize=8,
        leading=10,
        textColor=colors.white,
        wordWrap="CJK",
    )
    table_cell_style = ParagraphStyle(
        "ReportTableCell",
        parent=styles["BodyText"],
        fontName=regular_font,
        fontSize=8,
        leading=10,
        wordWrap="CJK",
    )

    logo_path = Path(__file__).parent / "assets" / "pedago-pilot-logo.png"
    title_content: Any = Paragraph(_safe_pdf_text(titre), title_style)
    if logo_path.is_file():
        logo = ReportImage(str(logo_path), width=58, height=41)
        title_content = Table(
            [[logo, title_content]],
            colWidths=[68, document.width - 68],
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            ),
        )
    story: list[Any] = [title_content, Spacer(1, 8)]
    meta_data = [
        [
            Paragraph(_safe_pdf_text(label), meta_label_style),
            Paragraph(_safe_pdf_text(value), meta_value_style),
        ]
        for label, value in _metadata_rows(metadata)
    ]
    label_width = 170
    meta_table = LongTable(
        meta_data,
        colWidths=[label_width, document.width - label_width],
        repeatRows=0,
    )
    meta_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, colors.HexColor("#f3f6fa")]),
            ]
        )
    )
    story.extend([meta_table, Spacer(1, 12)])

    header = [Paragraph(_safe_pdf_text(label), table_header_style) for label in colonnes]
    data: list[list[Any]] = [header]
    for row in lignes:
        data.append(
            [Paragraph(_safe_pdf_text(row.get(label)), table_cell_style) for label in colonnes]
        )
    if not colonnes:
        data = [[Paragraph("Aucune donnée à afficher.", table_cell_style)]]
    elif not lignes:
        data.append(
            [Paragraph("Aucune ligne pour les filtres sélectionnés.", table_cell_style)]
            + [Paragraph("", table_cell_style) for _ in colonnes[1:]]
        )

    def column_weight(label: str) -> float:
        normalized = label.casefold()
        if any(
            token in normalized
            for token in ("note", "observation", "remarque", "détail", "rectification")
        ):
            return 2.2
        if any(
            token in normalized for token in ("cours", "module", "séance", "enseignant", "élément")
        ):
            return 1.65
        if any(
            token in normalized
            for token in ("date", "état", "type", "classe", "séances", "version")
        ):
            return 1.05
        return 1.25

    weights = [column_weight(label) for label in colonnes] or [1.0]
    weight_sum = sum(weights)
    table = LongTable(
        data,
        colWidths=[document.width * weight / weight_sum for weight in weights],
        repeatRows=1,
        splitByRow=1,
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#07553f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor("#07553f")),
                ("LINEBELOW", (0, 1), (-1, -1), 0.35, colors.HexColor("#d7e0da")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f7f4")]),
            ]
        )
    )
    story.append(table)

    def draw_footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(regular_font, 7)
        canvas.setFillColor(colors.HexColor("#4b5563"))
        canvas.drawString(margin, 22, _SIGNATURE_NOTICE)
        canvas.drawRightString(page_size[0] - margin, 22, f"Page {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buffer.getvalue()


def rendre_rapport(
    *,
    type_rapport: str,
    format_rapport: str,
    titre: str,
    metadata: dict[str, object],
    colonnes: list[str],
    lignes: list[dict[str, object]],
) -> bytes:
    """Render a report artifact entirely in memory without touching the filesystem."""
    if format_rapport not in _ALLOWED_FORMATS.get(type_rapport, frozenset()):
        raise ValueError("Unsupported report type/format combination.")
    if format_rapport == "PDF":
        return _pdf_bytes(
            type_rapport=type_rapport,
            titre=titre,
            metadata=metadata,
            colonnes=colonnes,
            lignes=lignes,
        )
    if format_rapport == "XLSX" and type_rapport == "BILAN_PERIODE":
        return _bilan_period_xlsx_bytes(
            titre=titre,
            metadata=metadata,
            lignes=lignes,
        )
    if format_rapport == "XLSX":
        return _xlsx_bytes(titre=titre, metadata=metadata, colonnes=colonnes, lignes=lignes)
    if format_rapport == "CSV":
        return _csv_bytes(titre=titre, metadata=metadata, colonnes=colonnes, lignes=lignes)
    raise ValueError("Unsupported report format.")
