"""Deterministic token-aware chunking with provenance preservation and overlap bounds."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.retrieval.embeddings import SentenceTransformerEmbeddingService

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class ChunkingPolicy:
    """Versioned token-aware chunking settings verified against tokenizer limits."""

    chunking_version: str
    max_tokens: int
    overlap_tokens: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "ChunkingPolicy":
        return cls(
            chunking_version=settings.embedding_chunking_version,
            max_tokens=settings.embedding_chunk_max_tokens,
            overlap_tokens=settings.embedding_chunk_overlap_tokens,
        )


@dataclass(frozen=True, slots=True)
class ChunkUnitInput:
    """Parsed logical unit (PDF page or Markdown/text section) with source provenance."""

    text: str
    page_number: int | None = None
    printed_page_label: str | None = None
    section_title: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TextChunk:
    """Token-bounded chunk ready for embedding and PostgreSQL storage."""

    chunk_id: uuid.UUID
    chunk_index: int
    chunk_text: str
    token_count: int
    page_number: int | None
    section_title: str | None
    char_start: int
    char_end: int
    chunking_version: str
    metadata: dict[str, Any]


def parse_text_sections(raw_text: str, *, is_markdown: bool) -> list[ChunkUnitInput]:
    """Split TXT or Markdown cleanly into section-aware units preserving 1-based line ranges."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not any(line.strip() for line in lines):
        return []

    units: list[ChunkUnitInput] = []
    current_title: str | None = "Document body" if is_markdown else "Plain text"
    current_lines: list[str] = []
    start_line = 1

    def _flush(end_line: int) -> None:
        text = "\n".join(current_lines).strip()
        if text:
            units.append(
                ChunkUnitInput(
                    text=text,
                    page_number=None,
                    section_title=current_title,
                    line_start=start_line,
                    line_end=end_line,
                )
            )

    for idx, line in enumerate(lines, start=1):
        heading = _MD_HEADING_RE.match(line.strip()) if is_markdown else None
        if heading:
            _flush(idx - 1)
            current_title = heading.group(2).strip()[:240]
            current_lines = [line]
            start_line = idx
        else:
            current_lines.append(line)

    _flush(len(lines))
    return units


def _tokenize_with_char_spans(tokenizer: Any, text: str) -> tuple[list[int], list[tuple[int, int]]]:
    """Encode without special tokens and obtain exact character offsets in `text`."""
    try:
        enc = tokenizer(
            text,
            add_special_tokens=False,
            return_offsets_mapping=True,
            truncation=False,
            verbose=False,
        )
        ids = list(enc["input_ids"])
        offsets = [(int(s), int(e)) for s, e in enc["offset_mapping"]]
        if len(ids) == len(offsets):
            return ids, offsets
    except Exception:
        pass
    ids = list(tokenizer.encode(text, add_special_tokens=False))
    return ids, []


def _slice_unit_into_windows(
    text: str,
    *,
    tokenizer: Any,
    max_tokens: int,
    overlap_tokens: int,
    max_seq_length: int,
) -> list[tuple[str, int, int, int]]:
    """Deterministically slice one text unit into `(chunk_text, token_count, char_start, char_end)`."""
    cleaned = text.strip()
    if not cleaned:
        return []

    token_ids, offsets = _tokenize_with_char_spans(tokenizer, cleaned)
    if not token_ids:
        return []

    if overlap_tokens >= max_tokens:
        overlap_tokens = max(0, max_tokens // 4)

    stride = max(1, max_tokens - overlap_tokens)
    results: list[tuple[str, int, int, int]] = []
    pos = 0
    total = len(token_ids)

    while pos < total:
        end_pos = min(total, pos + max_tokens)
        sub_text = ""

        # Shrink window gently only if tokenizer special-token edge effects overflow max_seq_length
        while end_pos > pos:
            if offsets:
                c_start = offsets[pos][0]
                c_end = offsets[end_pos - 1][1]
                candidate = cleaned[c_start:c_end].strip()
                if not candidate:
                    candidate = tokenizer.decode(
                        token_ids[pos:end_pos], skip_special_tokens=True
                    ).strip()
            else:
                c_start = 0
                c_end = len(cleaned)
                candidate = tokenizer.decode(
                    token_ids[pos:end_pos], skip_special_tokens=True
                ).strip()

            full_len = len(tokenizer.encode(candidate, add_special_tokens=True))
            if full_len <= max_seq_length:
                sub_text = candidate
                break
            end_pos -= max(1, (full_len - max_seq_length))

        if not sub_text:
            break

        actual_tok = len(tokenizer.encode(sub_text, add_special_tokens=False))
        c_start_final = offsets[pos][0] if offsets else 0
        c_end_final = offsets[end_pos - 1][1] if offsets else len(cleaned)
        results.append((sub_text, actual_tok, c_start_final, c_end_final))

        if end_pos >= total:
            break
        pos = max(pos + 1, end_pos - overlap_tokens) if stride == 0 else pos + stride

    return results


def chunk_document_units(
    *,
    owner_scope_id: uuid.UUID,
    version_tag: str,
    units: list[ChunkUnitInput],
    embedding_service: SentenceTransformerEmbeddingService,
    policy: ChunkingPolicy,
) -> list[TextChunk]:
    """Chunk parsed document units deterministically with full page/section provenance."""
    meta = embedding_service.metadata
    effective_max = min(policy.max_tokens, meta.usable_max_tokens)
    effective_overlap = min(policy.overlap_tokens, max(0, effective_max - 1))

    chunks: list[TextChunk] = []
    chunk_idx = 0
    for unit in units:
        windows = _slice_unit_into_windows(
            unit.text,
            tokenizer=embedding_service.tokenizer,
            max_tokens=effective_max,
            overlap_tokens=effective_overlap,
            max_seq_length=meta.max_seq_length,
        )
        for chunk_text, tok_count, c_start, c_end in windows:
            stable_id = uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"aura:doc:{owner_scope_id}:{version_tag}:{policy.chunking_version}:{chunk_idx}",
            )
            chunk_meta: dict[str, Any] = {
                "chunking_version": policy.chunking_version,
                "printed_page_label": unit.printed_page_label,
                "line_start": unit.line_start,
                "line_end": unit.line_end,
            }
            if unit.extra_metadata:
                chunk_meta.update(unit.extra_metadata)
            chunks.append(
                TextChunk(
                    chunk_id=stable_id,
                    chunk_index=chunk_idx,
                    chunk_text=chunk_text,
                    token_count=tok_count,
                    page_number=unit.page_number,
                    section_title=unit.section_title,
                    char_start=c_start,
                    char_end=c_end,
                    chunking_version=policy.chunking_version,
                    metadata=chunk_meta,
                )
            )
            chunk_idx += 1

    return chunks


def chunk_message_text(
    *,
    message_id: uuid.UUID,
    text: str,
    embedding_service: SentenceTransformerEmbeddingService,
    policy: ChunkingPolicy,
) -> list[TextChunk]:
    """Deterministically chunk long conversation messages so later content is never clipped."""
    meta = embedding_service.metadata
    effective_max = min(policy.max_tokens, meta.usable_max_tokens)
    effective_overlap = min(policy.overlap_tokens, max(0, effective_max - 1))
    windows = _slice_unit_into_windows(
        text,
        tokenizer=embedding_service.tokenizer,
        max_tokens=effective_max,
        overlap_tokens=effective_overlap,
        max_seq_length=meta.max_seq_length,
    )
    chunks: list[TextChunk] = []
    for idx, (chunk_text, tok_count, c_start, c_end) in enumerate(windows):
        stable_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"aura:msg:{message_id}:{policy.chunking_version}:{idx}",
        )
        chunks.append(
            TextChunk(
                chunk_id=stable_id,
                chunk_index=idx,
                chunk_text=chunk_text,
                token_count=tok_count,
                page_number=None,
                section_title=None,
                char_start=c_start,
                char_end=c_end,
                chunking_version=policy.chunking_version,
                metadata={"chunking_version": policy.chunking_version},
            )
        )
    return chunks
