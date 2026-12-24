"""Text extraction from uploads."""

import io
from pathlib import PurePath

from docx import Document as Docx
from openpyxl import load_workbook
from pypdf import PdfReader

SUPPORTED = {".pdf", ".docx", ".xlsx", ".txt", ".md", ".csv"}


class UnreadableDocument(ValueError):
    pass


def extract_text(name: str, data: bytes) -> str:
    suffix = PurePath(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise UnreadableDocument(f"Unsupported file type. Use one of: {', '.join(sorted(SUPPORTED))}")
    try:
        text = _extract(suffix, data)
    except Exception as e:  # parsers raise many unrelated types on corrupt files
        raise UnreadableDocument("This file could not be read. It may be damaged or password-protected.") from e
    if not text.strip():
        raise UnreadableDocument("No text found. Scanned documents need OCR first, which is not built yet.")
    return text


def _extract(suffix: str, data: bytes) -> str:
    if suffix == ".pdf":
        pages = [(i, page.extract_text()) for i, page in enumerate(PdfReader(io.BytesIO(data)).pages, 1)]
        return "\n\n".join(f"[Page {i}]\n{text}" for i, text in pages if text.strip())
    if suffix == ".docx":
        parts = []
        for block in Docx(io.BytesIO(data)).iter_inner_content():
            if hasattr(block, "rows"):
                parts += [" | ".join(cell.text for cell in row.cells) for row in block.rows]
            else:
                parts.append(block.text)
        return "\n".join(parts)
    if suffix == ".xlsx":
        lines = []
        for ws in load_workbook(io.BytesIO(data), read_only=True, data_only=True):
            lines.append(f"[Sheet {ws.title}]")
            for row in ws.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    lines.append(" | ".join("" if v is None else str(v) for v in row))
        return "\n".join(lines) if len(lines) > 1 else ""
    return data.decode("utf-8", errors="replace")
