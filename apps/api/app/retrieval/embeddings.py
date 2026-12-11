"""Shared CPU-first Sentence Transformers embedding service (pinned model + revision)."""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import anyio
import numpy as np

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EmbeddingRuntimeMetadata:
    """Immutable metadata describing the active embedding runtime and chunking contract."""

    model_name: str
    revision: str
    dimension: int
    max_seq_length: int
    num_special_tokens: int
    usable_max_tokens: int
    device: str
    normalized: bool
    similarity_metric: str
    chunking_version: str
    evaluated_language_scope: str
    load_ms: float | None = None


class SentenceTransformerEmbeddingService:
    """Process-singleton Sentence Transformers encoder pinned to an exact revision on CPU."""

    def __init__(self, settings: Settings) -> None:
        self._model_name = settings.embedding_model_name
        self._revision = settings.embedding_model_revision
        self._expected_dim = settings.embedding_dimension
        self._device = settings.embedding_device
        self._batch_size = settings.embedding_batch_size
        self._local_files_only = settings.embedding_local_files_only
        self._chunking_version = settings.embedding_chunking_version
        self._configured_chunk_max = settings.embedding_chunk_max_tokens

        self._lock = threading.Lock()
        self._model: Any = None
        self._metadata: EmbeddingRuntimeMetadata | None = None

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model

        with self._lock:
            if self._model is not None:
                return self._model

            from sentence_transformers import SentenceTransformer

            t0 = time.perf_counter()
            model = SentenceTransformer(
                self._model_name,
                revision=self._revision,
                device=self._device,
                local_files_only=self._local_files_only,
            )
            load_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            dim_fn = getattr(model, "get_embedding_dimension", None) or getattr(
                model, "get_sentence_embedding_dimension"
            )
            actual_dim = int(dim_fn())
            if actual_dim != self._expected_dim:
                raise RuntimeError(
                    f"Embedding model '{self._model_name}' dimension {actual_dim} "
                    f"does not match configured pgvector dimension {self._expected_dim}."
                )

            max_seq = int(getattr(model, "max_seq_length", 256))
            tokenizer = model.tokenizer
            num_special = int(tokenizer.num_special_tokens_to_add(pair=False))
            usable_max = max(1, max_seq - num_special)
            if self._configured_chunk_max > usable_max:
                raise RuntimeError(
                    f"Configured chunk_max_tokens={self._configured_chunk_max} exceeds usable model limit "
                    f"{usable_max} (max_seq_length={max_seq}, special_tokens={num_special})."
                )

            self._metadata = EmbeddingRuntimeMetadata(
                model_name=self._model_name,
                revision=self._revision,
                dimension=actual_dim,
                max_seq_length=max_seq,
                num_special_tokens=num_special,
                usable_max_tokens=usable_max,
                device=self._device,
                normalized=True,
                similarity_metric="cosine",
                chunking_version=self._chunking_version,
                evaluated_language_scope="en",
                load_ms=load_ms,
            )
            self._model = model
            logger.info(
                "Loaded embedding model %s (rev=%s, dim=%s, max_seq=%s, device=%s) in %.1f ms",
                self._model_name,
                self._revision,
                actual_dim,
                max_seq,
                self._device,
                load_ms,
            )
            return self._model

    @property
    def metadata(self) -> EmbeddingRuntimeMetadata:
        self._ensure_loaded()
        assert self._metadata is not None
        return self._metadata

    @property
    def tokenizer(self) -> Any:
        model = self._ensure_loaded()
        return model.tokenizer

    def count_tokens(self, text: str, *, include_special: bool = False) -> int:
        if not text:
            return 0
        encoded = self.tokenizer.encode(text, add_special_tokens=include_special)
        return len(encoded)

    def encode_texts_sync(self, texts: list[str]) -> list[list[float]]:
        """Encode texts into L2-normalized 384-d vectors in bounded CPU batches."""
        if not texts:
            return []

        model = self._ensure_loaded()
        meta = self._metadata
        assert meta is not None

        # Verify every input chunk respects the model's max token window (no silent truncation).
        for idx, item in enumerate(texts):
            tok_count = len(model.tokenizer.encode(item, add_special_tokens=True))
            if tok_count > meta.max_seq_length:
                raise ValueError(
                    f"Input chunk {idx} has {tok_count} tokens (with special tokens), exceeding "
                    f"model max_seq_length={meta.max_seq_length}; chunk before embedding."
                )

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            raw = model.encode(
                batch,
                batch_size=len(batch),
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            arr = np.asarray(raw, dtype=np.float32)
            if arr.ndim == 1:
                arr = arr.reshape(1, -1)
            if arr.shape != (len(batch), self._expected_dim):
                raise RuntimeError(
                    f"Unexpected embedding matrix shape {arr.shape}; expected ({len(batch)}, {self._expected_dim})."
                )
            for row in arr:
                norm = float(np.linalg.norm(row))
                if not math.isfinite(norm) or norm <= 0.0:
                    raise RuntimeError("Encountered non-finite or zero-norm embedding vector.")
                if abs(norm - 1.0) > 1e-3:
                    row = row / norm
                vectors.append([float(x) for x in row.tolist()])

        return vectors

    def encode_query_sync(self, query: str) -> list[float]:
        """Encode a query string (bounded cleanly to fit usable_max_tokens)."""
        trimmed = " ".join(query.strip().split())
        if not trimmed:
            raise ValueError("Search query cannot be empty.")
        meta = self.metadata
        token_ids = self.tokenizer.encode(trimmed, add_special_tokens=False)
        if len(token_ids) > meta.usable_max_tokens:
            trimmed = self.tokenizer.decode(
                token_ids[: meta.usable_max_tokens], skip_special_tokens=True
            ).strip()
        return self.encode_texts_sync([trimmed])[0]

    async def encode_texts_async(self, texts: list[str]) -> list[list[float]]:
        """Run CPU embedding batches off FastAPI's event loop."""
        return await anyio.to_thread.run_sync(self.encode_texts_sync, texts)

    async def encode_query_async(self, query: str) -> list[float]:
        """Encode a query off FastAPI's event loop."""
        return await anyio.to_thread.run_sync(self.encode_query_sync, query)


@lru_cache(maxsize=4)
def _cached_embedding_service(
    model_name: str,
    revision: str,
    dim: int,
    device: str,
    batch_size: int,
    local_only: bool,
    chunk_ver: str,
    chunk_max: int,
) -> SentenceTransformerEmbeddingService:
    settings = Settings(
        _env_file=None,
        embedding_model_name=model_name,
        embedding_model_revision=revision,
        embedding_dimension=dim,
        embedding_device=device,
        embedding_batch_size=batch_size,
        embedding_local_files_only=local_only,
        embedding_chunking_version=chunk_ver,
        embedding_chunk_max_tokens=chunk_max,
    )
    return SentenceTransformerEmbeddingService(settings)


def get_embedding_service(settings: Settings) -> SentenceTransformerEmbeddingService:
    """Return process-singleton embedding service keyed by immutable model & chunk settings."""
    return _cached_embedding_service(
        settings.embedding_model_name,
        settings.embedding_model_revision,
        settings.embedding_dimension,
        settings.embedding_device,
        settings.embedding_batch_size,
        settings.embedding_local_files_only,
        settings.embedding_chunking_version,
        settings.embedding_chunk_max_tokens,
    )
