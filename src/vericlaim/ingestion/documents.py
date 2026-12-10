"""Read TXT and PDF attachments into numbered text lines (M2.4 input stage).

PDF classification (PyMuPDF):

* ``pdf_text``: a text layer is present; lines keep their page number.
* ``pdf_scanned``: no usable text layer but page images exist; up to
  ``max_rendered_pages`` pages are rendered to PNG for AI-assisted reading.
* ``pdf_empty``: neither text nor images.
* Corrupted, password-protected or over-long PDFs raise :class:`DocumentReadError`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import pymupdf

from vericlaim.core.enums import ErrorCode
from vericlaim.ingestion.attachments import AttachmentLimits, FileKind, LoadedAttachment

pymupdf.TOOLS.mupdf_display_errors(False)

MIN_TEXT_CHARS = 20
DocumentKind = Literal["text", "pdf_text", "pdf_scanned", "pdf_empty"]


@dataclass(frozen=True)
class TextLine:
    line: int
    """1-based line number (within the page for PDFs)."""
    text: str
    page: int | None = None
    """1-based page number for PDFs; ``None`` for plain text."""

    def location(self) -> str:
        return f"page={self.page}&line={self.line}" if self.page else f"line={self.line}"


@dataclass(frozen=True)
class DocumentText:
    kind: DocumentKind
    lines: tuple[TextLine, ...]
    page_count: int | None = None
    rendered_pages: tuple[bytes, ...] = field(default=(), repr=False)
    """PNG renderings of scanned pages (bounded by ``max_rendered_pages``)."""

    @property
    def full_text(self) -> str:
        return "\n".join(line.text for line in self.lines)


class DocumentReadError(ValueError):
    def __init__(self, code: ErrorCode, message: str) -> None:
        self.code = code
        super().__init__(message)


def _lines(text: str, page: int | None) -> list[TextLine]:
    result = []
    for number, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        stripped = raw.strip()
        if stripped:
            result.append(TextLine(line=number, text=stripped, page=page))
    return result


def read_document(attachment: LoadedAttachment, limits: AttachmentLimits) -> DocumentText:
    if attachment.kind is FileKind.TEXT:
        text = attachment.data.decode("utf-8-sig")
        return DocumentText(kind="text", lines=tuple(_lines(text, None)))
    if attachment.kind is not FileKind.PDF:
        raise DocumentReadError(
            ErrorCode.INVALID_INPUT, f"{attachment.kind.value} is not a document"
        )
    try:
        doc = pymupdf.open(stream=attachment.data, filetype="pdf")
    except Exception as exc:  # FileDataError and other MuPDF errors
        raise DocumentReadError(
            ErrorCode.EXTRACTION_FAILED, f"corrupted or unreadable PDF ({type(exc).__name__})"
        ) from exc
    with doc:
        if doc.needs_pass:
            raise DocumentReadError(
                ErrorCode.EXTRACTION_FAILED, "password-protected PDF cannot be read"
            )
        if doc.page_count == 0:
            return DocumentText(kind="pdf_empty", lines=(), page_count=0)
        if doc.page_count > limits.max_pdf_pages:
            raise DocumentReadError(
                ErrorCode.INVALID_INPUT,
                f"PDF has {doc.page_count} pages (limit {limits.max_pdf_pages})",
            )
        lines: list[TextLine] = []
        has_images = False
        try:
            for index, page in enumerate(doc, start=1):
                lines.extend(_lines(page.get_text("text"), index))
                has_images = has_images or bool(page.get_images(full=False))
        except Exception as exc:
            raise DocumentReadError(
                ErrorCode.EXTRACTION_FAILED, f"PDF text extraction failed ({type(exc).__name__})"
            ) from exc
        chars = sum(len(line.text.replace(" ", "")) for line in lines)
        if chars >= MIN_TEXT_CHARS:
            return DocumentText(kind="pdf_text", lines=tuple(lines), page_count=doc.page_count)
        if not has_images:
            return DocumentText(kind="pdf_empty", lines=tuple(lines), page_count=doc.page_count)
        rendered: list[bytes] = []
        for page in list(doc)[: limits.max_rendered_pages]:
            side = max(page.rect.width, page.rect.height) or 1
            scale = min(2.0, limits.max_model_image_side / side)
            rendered.append(
                page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
            )
        return DocumentText(
            kind="pdf_scanned",
            lines=tuple(lines),
            page_count=doc.page_count,
            rendered_pages=tuple(rendered),
        )
