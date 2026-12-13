"""Bounded, in-memory inspection of uploaded timetable PDFs."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from math import sqrt

import pdfplumber

MAX_PDF_BYTES = 10 * 1024 * 1024
MIN_PDF_PAGES = 1
MAX_PDF_PAGES = 3
TARGET_RENDER_DPI = 150
MAX_RENDER_PIXELS_PER_PAGE = 2_000_000
MIN_RENDER_DPI = 36

type CellText = str | None
type PositionedWord = tuple[str, float, float, float, float]


class PdfInspectionError(ValueError):
    """A PDF is unreadable or exceeds the supported upload limits."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class PdfDocument:
    """Non-persistent text, table, position, and raster evidence for one PDF.

    ``page_images`` and extracted text are intentionally held only in memory.
    Callers must not log or serialize these fields into a Celery message.
    """

    page_count: int
    has_text_layer: bool
    extracted_text_by_page: tuple[str, ...]
    table_rows_by_page: tuple[tuple[tuple[CellText, ...], ...], ...]
    positioned_words_by_page: tuple[tuple[PositionedWord, ...], ...]
    page_images: tuple[bytes, ...]


def _render_dpi(width_points: float, height_points: float) -> int:
    """Bound raster allocation while preserving up to 150 dpi for normal pages."""
    if width_points <= 0 or height_points <= 0:
        raise PdfInspectionError("PDF_PAGE_UNREADABLE", "A PDF page has invalid dimensions.")
    allowed_dpi = 72 * sqrt(MAX_RENDER_PIXELS_PER_PAGE / (width_points * height_points))
    dpi = min(TARGET_RENDER_DPI, int(allowed_dpi))
    if dpi < MIN_RENDER_DPI:
        raise PdfInspectionError(
            "PDF_PAGE_UNREADABLE",
            "A PDF page exceeds the supported rendering dimensions.",
        )
    return dpi


def inspect_pdf(data: bytes) -> PdfDocument:
    """Validate an actual PDF and extract bounded page evidence in memory.

    The signature check alone is not treated as MIME validation: pdfplumber must
    parse the complete document and every page must render successfully.
    """
    if not isinstance(data, bytes):
        raise PdfInspectionError("INVALID_PDF", "The uploaded document must be PDF bytes.")
    if len(data) > MAX_PDF_BYTES:
        raise PdfInspectionError("PDF_TOO_LARGE", "PDF files must not exceed 10 MiB.")
    if not data or b"%PDF-" not in data[:1024]:
        raise PdfInspectionError("INVALID_PDF", "The uploaded file is not a PDF document.")

    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            page_count = len(pdf.pages)
            if not MIN_PDF_PAGES <= page_count <= MAX_PDF_PAGES:
                raise PdfInspectionError(
                    "PDF_PAGE_COUNT_INVALID",
                    "PDF files must contain between 1 and 3 pages.",
                )

            text_by_page: list[str] = []
            tables_by_page: list[tuple[tuple[CellText, ...], ...]] = []
            words_by_page: list[tuple[PositionedWord, ...]] = []
            images: list[bytes] = []
            for page in pdf.pages:
                extracted_text = page.extract_text() or ""
                text_by_page.append(extracted_text)

                page_tables: list[tuple[CellText, ...]] = []
                for table in page.extract_tables() or []:
                    for row in table:
                        page_tables.append(
                            tuple(
                                None if cell is None else str(cell).strip()
                                for cell in row
                            )
                        )
                tables_by_page.append(tuple(page_tables))

                positioned = page.extract_words(
                    x_tolerance=2,
                    y_tolerance=2,
                    keep_blank_chars=False,
                )
                words_by_page.append(
                    tuple(
                        (
                            str(word["text"]),
                            round(float(word["x0"]), 3),
                            round(float(word["top"]), 3),
                            round(float(word["x1"]), 3),
                            round(float(word["bottom"]), 3),
                        )
                        for word in positioned
                    )
                )

                dpi = _render_dpi(float(page.width), float(page.height))
                page_image = page.to_image(resolution=dpi).original
                buffer = BytesIO()
                page_image.save(buffer, format="PNG", optimize=False)
                images.append(buffer.getvalue())
    except PdfInspectionError:
        raise
    except Exception as exc:
        # Parser/render details may include input-controlled text or local paths.
        raise PdfInspectionError("INVALID_PDF", "The PDF could not be safely read.") from exc

    texts = tuple(text_by_page)
    return PdfDocument(
        page_count=page_count,
        has_text_layer=any(text.strip() for text in texts),
        extracted_text_by_page=texts,
        table_rows_by_page=tuple(tables_by_page),
        positioned_words_by_page=tuple(words_by_page),
        page_images=tuple(images),
    )
