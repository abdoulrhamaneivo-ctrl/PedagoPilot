from __future__ import annotations

import csv
import io
import re

import openpyxl
import pdfplumber
import pytest

from apps.reports.renderers import rendre_rapport

SIGNATURE_NOTICE = "signé électroniquement par confirmation authentifiée"
METADATA = {
    "genere_le": "2026-11-26T12:00:00+00:00",
    "auteur": "Directeur Exemple",
    "filtres": {"classe": "L2", "semaine": 53},
    "version_application": "1.0.0",
}


def _render(fmt: str, rows: list[dict[str, object]]) -> bytes:
    return rendre_rapport(
        type_rapport="HEURES_NON_DISPENSEES",
        format_rapport=fmt,
        titre="Rapport de test",
        metadata=METADATA,
        colonnes=["Valeur"],
        lignes=rows,
    )


@pytest.mark.parametrize("fmt", ["PDF", "XLSX", "CSV"])
def test_exports_include_traceability_metadata_and_signature_notice(fmt: str) -> None:
    artifact = _render(fmt, [{"Valeur": "ANNULE"}])

    assert artifact
    if fmt == "PDF":
        assert artifact.startswith(b"%PDF-")
        with pdfplumber.open(io.BytesIO(artifact)) as pdf:
            text = " ".join(page.extract_text() or "" for page in pdf.pages)
        text = re.sub(r"\s+", " ", text)
        assert SIGNATURE_NOTICE in text
        assert "Directeur Exemple" in text
        assert "Version de" in text and "l’application" in text and "1.0.0" in text
    elif fmt == "XLSX":
        workbook = openpyxl.load_workbook(io.BytesIO(artifact), read_only=True, data_only=False)
        values = [cell for row in workbook.active.iter_rows() for cell in row]
        text = " ".join(str(cell.value or "") for cell in values)
        assert SIGNATURE_NOTICE in text
        assert "Directeur Exemple" in text
        assert "Version de l’application" in text
    else:
        text = artifact.decode("utf-8-sig")
        assert SIGNATURE_NOTICE in text
        assert "Directeur Exemple" in text
        assert "Version de l’application" in text


@pytest.mark.parametrize("fmt", ["XLSX", "CSV"])
def test_spreadsheet_exports_escape_formula_like_text_but_keep_numbers(fmt: str) -> None:
    artifact = _render(fmt, [{"Valeur": '=HYPERLINK("https://example.test")'}])

    if fmt == "XLSX":
        workbook = openpyxl.load_workbook(io.BytesIO(artifact), data_only=False)
        worksheet = workbook.active
        value = worksheet.cell(row=10, column=1).value
        assert value == '\'=HYPERLINK("https://example.test")'
        assert worksheet.cell(row=10, column=1).data_type == "s"
    else:
        rows = list(csv.reader(io.StringIO(artifact.decode("utf-8-sig"))))
        assert rows[-1] == ['\'=HYPERLINK("https://example.test")']

    numeric_artifact = _render(fmt, [{"Valeur": -12}])
    if fmt == "XLSX":
        workbook = openpyxl.load_workbook(io.BytesIO(numeric_artifact), data_only=False)
        assert workbook.active.cell(row=10, column=1).value == -12
        assert workbook.active.cell(row=10, column=1).data_type == "n"
    else:
        rows = list(csv.reader(io.StringIO(numeric_artifact.decode("utf-8-sig"))))
        assert rows[-1] == ["-12"]


def test_period_pdf_uses_a_readable_progress_table_and_french_values() -> None:
    artifact = rendre_rapport(
        type_rapport="BILAN_PERIODE",
        format_rapport="PDF",
        titre="Bilan de période",
        metadata=METADATA,
        colonnes=[
            "Type de ligne",
            "Module",
            "Statut",
            "Nombre",
            "Minutes",
            "Indicateur",
            "Variation",
            "Motif / détail",
        ],
        lignes=[
            {
                "Type de ligne": "INDICATEUR",
                "Indicateur": "PERIODE_COURANTE · EFFECTUE",
                "Statut": "EFFECTUE",
                "Nombre": 2,
                "Minutes": 150,
            },
            {
                "Type de ligne": "MODULE",
                "Module": "UML",
                "Statut": "EN_COURS",
                "Nombre": 120,
                "Minutes": 120,
                "Variation": 1800,
                "Heures officielles": 30,
                "Heures effectuées": 2,
                "Heures restantes": 28,
                "Professeur(s)": "Mme Exemple",
                "Évaluation": "Non programmé",
                "Motif / détail": "restant=1680; dépassement=0",
            },
        ],
    )

    with pdfplumber.open(io.BytesIO(artifact)) as pdf:
        text = " ".join(page.extract_text() or "" for page in pdf.pages)
    text = re.sub(r"\s+", " ", text)

    assert "Période sélectionnée" in text
    assert "Effectué" in text
    assert "2,5 h" in text
    assert "UML" in text and "En cours" in text
    assert "30 h" in text and "28 h" in text
    assert "PERIODE_COURANTE" not in text
    assert "EN_COURS" not in text
    assert "minutes" not in text.casefold()
    assert "Période précédente" not in text


def test_period_xlsx_is_branded_and_has_one_sheet_per_class() -> None:
    artifact = rendre_rapport(
        type_rapport="BILAN_PERIODE",
        format_rapport="XLSX",
        titre="Bilan pédagogique de période",
        metadata={
            **METADATA,
            "classes": [
                {
                    "id": "class-a",
                    "nom": "DSER 3",
                    "promotion": "2026-2027",
                    "filiere": "DSER",
                    "annee": "2026-2027",
                },
                {
                    "id": "class-b",
                    "nom": "DSER 4",
                    "promotion": "2026-2027",
                    "filiere": "DSER",
                    "annee": "2026-2027",
                },
            ],
        },
        colonnes=["Type de ligne", "Classe", "Identifiant classe", "Module", "Statut"],
        lignes=[
            {
                "Type de ligne": "MODULE",
                "Classe": "DSER 3",
                "Identifiant classe": "class-a",
                "Module": "Gestion de projet",
                "Statut": "TERMINE",
                "Heures officielles": 30,
                "Heures effectuées": 30,
                "Heures restantes": 0,
                "Professeur(s)": "Mme Exemple",
                "Évaluation": "Composé",
            }
        ],
    )

    workbook = openpyxl.load_workbook(io.BytesIO(artifact), data_only=False)
    assert workbook.sheetnames == ["Synthèse globale", "DSER 3", "DSER 4"]
    summary, class_sheet, empty_class_sheet = (workbook[name] for name in workbook.sheetnames)
    assert summary._images
    assert class_sheet._images
    header_values = [class_sheet.cell(row=13, column=column).value for column in range(1, 8)]
    assert header_values == [
        "Module",
        "Volume officiel (h)",
        "Heures effectuées",
        "Heures restantes",
        "Statut",
        "Professeur(s)",
        "Évaluation",
    ]
    assert class_sheet.cell(row=14, column=1).value == "Gestion de projet"
    assert class_sheet.cell(row=14, column=5).value == "Terminé"
    assert class_sheet.cell(row=14, column=7).value == "Composé"
    assert empty_class_sheet.cell(row=14, column=1).value is None


def test_weekly_pdf_keeps_the_summary_and_explains_technical_rows() -> None:
    artifact = rendre_rapport(
        type_rapport="BILAN_HEBDOMADAIRE",
        format_rapport="PDF",
        titre="Bilan hebdomadaire",
        metadata=METADATA,
        colonnes=[
            "Type de ligne",
            "Date",
            "Classe",
            "Module",
            "Enseignant",
            "Séance",
            "Statut",
            "Nombre",
            "Minutes",
            "Indicateur",
            "Motif / détail",
        ],
        lignes=[
            {
                "Type de ligne": "INDICATEUR",
                "Indicateur": "SEMAINE · EFFECTUE",
                "Statut": "EFFECTUE",
                "Nombre": 1,
                "Minutes": 120,
            },
            {
                "Type de ligne": "SEANCE",
                "Date": "2026-12-07",
                "Classe": "L3 DSER 3",
                "Module": "UML",
                "Enseignant": "Mme Exemple",
                "Séance": "Diagrammes de classes",
                "Statut": "NON_RENSEIGNE",
                "Nombre": 1,
                "Minutes": 120,
            },
        ],
    )

    with pdfplumber.open(io.BytesIO(artifact)) as pdf:
        text = " ".join(page.extract_text() or "" for page in pdf.pages)
    text = re.sub(r"\s+", " ", text)

    assert "Synthèse" in text and "Semaine" in text
    assert "07/12/2026" in text
    assert "UML" in text and "Diagrammes" in text and "classes" in text
    assert "À renseigner" in text
    assert "2 h" in text
    assert "INDICATEUR" not in text
