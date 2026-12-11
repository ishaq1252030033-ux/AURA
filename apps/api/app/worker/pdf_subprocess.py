"""Isolated subprocess entrypoint for bounded PDF, TXT, and Markdown text extraction."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _extract_pdf(
    path: Path, *, max_pages: int, max_chars: int
) -> dict[str, Any]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path), strict=False)
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "MALFORMED_PDF",
            "error_message": f"Malformed or unreadable PDF: {type(exc).__name__}.",
        }

    if reader.is_encrypted:
        return {
            "ok": False,
            "error_code": "PASSWORD_PROTECTED_PDF",
            "error_message": "Password-protected PDFs are not supported.",
        }

    try:
        pages = reader.pages
        num_pages = len(pages)
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "MALFORMED_PDF",
            "error_message": f"Unable to inspect PDF pages: {type(exc).__name__}.",
        }

    if num_pages == 0:
        return {
            "ok": False,
            "error_code": "MALFORMED_PDF",
            "error_message": "PDF contains zero pages.",
        }

    if num_pages > max_pages:
        return {
            "ok": False,
            "error_code": "PDF_PAGE_LIMIT_EXCEEDED",
            "error_message": f"PDF has {num_pages} pages, exceeding limit of {max_pages}.",
        }

    page_labels: list[str] | None = None
    try:
        labels_raw = getattr(reader, "page_labels", None)
        if isinstance(labels_raw, (list, tuple)) and len(labels_raw) == num_pages:
            page_labels = [str(lbl) for lbl in labels_raw]
    except Exception:
        page_labels = None

    units: list[dict[str, Any]] = []
    total_chars = 0

    for idx in range(num_pages):
        try:
            text = (pages[idx].extract_text() or "").strip()
        except Exception as exc:
            return {
                "ok": False,
                "error_code": "MALFORMED_PDF",
                "error_message": f"Failed extracting page {idx + 1}: {type(exc).__name__}.",
            }
        total_chars += len(text)
        if total_chars > max_chars:
            return {
                "ok": False,
                "error_code": "DOCUMENT_TEXT_LIMIT_EXCEEDED",
                "error_message": (
                    f"Extracted document text exceeds maximum limit ({max_chars} characters)."
                ),
            }
        if text:
            label = page_labels[idx] if page_labels else str(idx + 1)
            units.append(
                {
                    "text": text,
                    "page_number": idx + 1,
                    "printed_page_label": label,
                    "section_title": f"Page {idx + 1}"
                    + (f" (label {label})" if label != str(idx + 1) else ""),
                }
            )

    if not units:
        return {
            "ok": False,
            "error_code": "NO_EXTRACTABLE_TEXT",
            "error_message": (
                "No extractable text found (PDF appears scanned or image-only; OCR is disabled)."
            ),
        }

    return {
        "ok": True,
        "page_count": num_pages,
        "extracted_chars": total_chars,
        "units": units,
    }


def _extract_text_file(
    path: Path, *, is_markdown: bool, max_chars: int
) -> dict[str, Any]:
    raw_bytes = path.read_bytes()
    if b"\x00" in raw_bytes:
        return {
            "ok": False,
            "error_code": "INVALID_TEXT_ENCODING",
            "error_message": "Text/Markdown file contains binary NUL bytes.",
        }
    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {
            "ok": False,
            "error_code": "INVALID_TEXT_ENCODING",
            "error_message": "Text/Markdown file is not valid UTF-8.",
        }
    if not decoded.strip():
        return {
            "ok": False,
            "error_code": "EMPTY_DOCUMENT",
            "error_message": "Document contains no extractable text.",
        }
    if len(decoded) > max_chars:
        return {
            "ok": False,
            "error_code": "DOCUMENT_TEXT_LIMIT_EXCEEDED",
            "error_message": (
                f"Extracted text exceeds maximum limit ({max_chars} characters)."
            ),
        }

    from app.retrieval.chunking import parse_text_sections

    units = [
        {
            "text": u.text,
            "page_number": None,
            "printed_page_label": None,
            "section_title": u.section_title,
            "line_start": u.line_start,
            "line_end": u.line_end,
        }
        for u in parse_text_sections(decoded, is_markdown=is_markdown)
    ]
    return {
        "ok": True,
        "page_count": None,
        "extracted_chars": len(decoded),
        "units": units,
    }


def main() -> int:
    try:
        req = json.loads(sys.stdin.read())
        path = Path(req["storage_path"])
        mime_type = str(req["mime_type"])
        max_pages = int(req["max_pdf_pages"])
        max_chars = int(req["max_extracted_chars"])

        # Apply POSIX virtual memory ceiling where available cleanly
        max_mem_mb = int(req.get("max_memory_mb") or 0)
        if max_mem_mb > 0:
            try:
                import resource  # POSIX only

                limit_bytes = max_mem_mb * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
            except Exception:
                pass

        if mime_type == "application/pdf":
            result = _extract_pdf(path, max_pages=max_pages, max_chars=max_chars)
        else:
            result = _extract_text_file(
                path,
                is_markdown=(mime_type == "text/markdown"),
                max_chars=max_chars,
            )
    except Exception as exc:
        result = {
            "ok": False,
            "error_code": "PARSER_INTERNAL_ERROR",
            "error_message": f"Isolated parser failed: {type(exc).__name__}: {exc}",
        }

    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
