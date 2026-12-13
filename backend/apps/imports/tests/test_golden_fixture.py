from __future__ import annotations

from pathlib import Path

import pytest

from apps.imports.pdf import inspect_pdf


@pytest.mark.rule("RG-13")
@pytest.mark.rule("RG-14")
def test_golden_01_is_a_searchable_single_page_schedule_fixture() -> None:
    fixture = (
        Path(__file__).resolve().parents[3]
        / "tests"
        / "fixtures"
        / "imports"
        / "GOLDEN-01.pdf"
    )

    document = inspect_pdf(fixture.read_bytes())
    text = document.extracted_text_by_page[0]

    assert document.page_count == 1
    assert document.has_text_layer is True
    assert document.table_rows_by_page[0]
    assert document.positioned_words_by_page[0]
    assert "FS MENUM LICENCE 3 - SEMESTRE 5" in text
    assert "DIGITALISATION DES SERVICES 3" in text
    assert "Du lundi 16/11/26" in text
    assert "au samedi 21/11/26" in text
    assert "GESTION DE" in text
    assert "DROIT DU" in text
