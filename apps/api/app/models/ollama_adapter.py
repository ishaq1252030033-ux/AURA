"""Shared typed Ollama HTTP adapter with streaming, structured output, retries, cancellation, and telemetry."""

from __future__ import annotations

import asyncio
import codecs
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Generic, Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.errors import ApiError
from app.models.coordinator import (
    InferenceCancelledWhileQueuedError,
    InferenceCoordinatorError,
    PostgresInferenceCoordinator,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)

ModelCallPurpose = Literal[
    "diagnostic",
    "extraction",
    "planning",
    "answer",
    "repair",
    "extract",
    "plan",
    "respond",
    "tool_retry",
    "other",
]

ModelCallStatus = Literal["completed", "failed", "timed_out", "cancelled"]
TokenSource = Literal["measured", "unknown"]

_MAX_ERROR_MESSAGE_LEN = 400


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ns_to_ms(value: Any) -> float | None:
    if isinstance(value, (int, float)) and value >= 0:
        return round(float(value) / 1_000_000.0, 3)
    return None


def _sanitize_error_text(raw: str) -> str:
    clean = " ".join(raw.strip().split())
    return clean[:_MAX_ERROR_MESSAGE_LEN]


def _extract_error_message_from_response(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            return _sanitize_error_text(payload["error"])
    except Exception:
        pass
    try:
        text_body = response.text
        if text_body:
            return _sanitize_error_text(text_body)
    except Exception:
        pass
    return f"Ollama HTTP {response.status_code}"


@dataclass(frozen=True, slots=True)
class FrozenGenerationConfig:
    """Immutable generation and timeout settings frozen for a single model invocation."""

    model: str
    temperature: float
    num_ctx: int
    num_predict: int
    seed: int | None
    keep_alive: str
    connect_timeout_seconds: float
    read_timeout_seconds: float
    total_timeout_seconds: float
    max_retries: int
    structured_repair_attempts: int

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
        temperature_override: float | None = None,
        seed_override: int | None = None,
        use_seed_override: bool = False,
    ) -> "FrozenGenerationConfig":
        """Freeze effective generation parameters from server settings."""
        return cls(
            model=model_override or settings.ollama_active_model,
            temperature=(
                temperature_override
                if temperature_override is not None
                else settings.ollama_temperature
            ),
            num_ctx=settings.ollama_num_ctx,
            num_predict=max_tokens_override or settings.ollama_max_tokens,
            seed=seed_override if use_seed_override else settings.ollama_seed,
            keep_alive=settings.ollama_keep_alive,
            connect_timeout_seconds=settings.ollama_connect_timeout_seconds,
            read_timeout_seconds=settings.ollama_read_timeout_seconds,
            total_timeout_seconds=settings.ollama_total_timeout_seconds,
            max_retries=settings.ollama_max_retries,
            structured_repair_attempts=settings.ollama_structured_repair_attempts,
        )

    @classmethod
    def from_run_config(
        cls,
        run_gen_cfg: dict[str, Any] | None,
        *,
        settings: Settings,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
        temperature_override: float | None = None,
    ) -> "FrozenGenerationConfig":
        """Build a frozen config honoring explicit values persisted in `Run.generation_config`."""
        cfg = run_gen_cfg if isinstance(run_gen_cfg, dict) else {}
        model_val = model_override or str(cfg.get("model") or cfg.get("model_name") or settings.ollama_active_model)
        temp_val = (
            float(temperature_override)
            if temperature_override is not None
            else float(cfg.get("temperature", settings.ollama_temperature))
        )
        num_ctx_val = int(cfg.get("num_ctx", settings.ollama_num_ctx))
        base_predict = int(cfg.get("num_predict", settings.ollama_max_tokens))
        num_predict_val = int(max_tokens_override) if max_tokens_override is not None else base_predict
        seed_val = cfg["seed"] if "seed" in cfg else settings.ollama_seed
        return cls(
            model=model_val,
            temperature=temp_val,
            num_ctx=num_ctx_val,
            num_predict=num_predict_val,
            seed=int(seed_val) if seed_val is not None else None,
            keep_alive=str(cfg.get("keep_alive", settings.ollama_keep_alive)),
            connect_timeout_seconds=float(
                cfg.get("connect_timeout_seconds", settings.ollama_connect_timeout_seconds)
            ),
            read_timeout_seconds=float(
                cfg.get("read_timeout_seconds", settings.ollama_read_timeout_seconds)
            ),
            total_timeout_seconds=float(
                cfg.get("total_timeout_seconds", settings.ollama_total_timeout_seconds)
            ),
            max_retries=int(cfg.get("max_retries", settings.ollama_max_retries)),
            structured_repair_attempts=int(
                cfg.get("structured_repair_attempts", settings.ollama_structured_repair_attempts)
            ),
        )

    def to_ollama_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {
            "temperature": self.temperature,
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
        }
        if self.seed is not None:
            options["seed"] = self.seed
        return options

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self.temperature,
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
            "seed": self.seed,
            "keep_alive": self.keep_alive,
            "connect_timeout_seconds": self.connect_timeout_seconds,
            "read_timeout_seconds": self.read_timeout_seconds,
            "total_timeout_seconds": self.total_timeout_seconds,
            "max_retries": self.max_retries,
            "structured_repair_attempts": self.structured_repair_attempts,
        }


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """Single prompt/conversation message sent to Ollama `/api/chat`."""

    role: Literal["system", "user", "assistant"]
    content: str

    def to_ollama_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True, slots=True)
class OllamaTagEntry:
    """Installed local model entry from `GET /api/tags`."""

    name: str
    model: str
    digest: str | None
    size_bytes: int | None
    modified_at: str | None
    family: str | None
    parameter_size: str | None
    quantization_level: str | None
    format: str | None


@dataclass(frozen=True, slots=True)
class OllamaModelMetadata:
    """Detailed installed model inspection metadata from `/api/tags` and `/api/show`."""

    name: str
    digest: str | None
    size_bytes: int | None
    family: str | None
    families: list[str]
    parameter_size: str | None
    quantization_level: str | None
    format: str | None
    context_length: int | None
    capabilities: list[str]
    modified_at: str | None


@dataclass(slots=True)
class OllamaCallTelemetry:
    """Complete monotonic and Ollama-reported accounting record for one attempt."""

    purpose: ModelCallPurpose
    attempt_number: int
    is_retry: bool
    model_name: str
    model_digest: str | None
    config: FrozenGenerationConfig
    schema_or_prompt_version: str | None
    status: ModelCallStatus
    started_at: datetime
    finished_at: datetime
    queue_wait_ms: int
    latency_ms: int
    ttft_ms: int | None = None
    ollama_total_duration_ms: float | None = None
    ollama_load_duration_ms: float | None = None
    ollama_prompt_eval_duration_ms: float | None = None
    ollama_eval_duration_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    accounting_complete: bool = False
    token_source: TokenSource = "unknown"
    partial_output_chars: int = 0
    done_reason: str | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class OllamaStreamEvent:
    """Normalized incremental streaming event emitted by `OllamaAdapter.stream_chat`."""

    type: Literal["delta", "completed", "failed", "cancelled"]
    text_delta: str = ""
    accumulated_text: str = ""
    done_reason: str | None = None
    telemetry: OllamaCallTelemetry | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(slots=True)
class OllamaTextResult:
    """Typed result returned by complete text generation."""

    text: str
    done_reason: str | None
    attempts: list[OllamaCallTelemetry]
    final_telemetry: OllamaCallTelemetry


@dataclass(slots=True)
class StructuredOutputResult(Generic[SchemaT]):
    """Typed result returned by schema-constrained generation (with optional bounded repair)."""

    parsed: SchemaT | None
    raw_text: str
    succeeded: bool
    repaired: bool
    validation_error: str | None
    attempts: list[OllamaCallTelemetry]


class OllamaAdapterError(ApiError):
    """Typed failure raised by the Ollama adapter carrying per-attempt telemetry."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        attempts: list[OllamaCallTelemetry] | None = None,
        partial_text: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, code=code, message=message, headers=headers)
        self.retryable = retryable
        self.attempts = attempts or []
        self.partial_text = partial_text


class OllamaUnavailableError(OllamaAdapterError):
    """Raised when the configured Ollama server cannot be reached."""

    def __init__(
        self, message: str = "Ollama service is unreachable.", *, attempts: list[OllamaCallTelemetry] | None = None
    ) -> None:
        super().__init__(
            status_code=503,
            code="OLLAMA_UNAVAILABLE",
            message=message,
            retryable=True,
            attempts=attempts,
        )


class OllamaModelNotFoundError(OllamaAdapterError):
    """Raised when the configured model is not installed in Ollama."""

    def __init__(
        self, model_name: str, *, attempts: list[OllamaCallTelemetry] | None = None
    ) -> None:
        super().__init__(
            status_code=404,
            code="OLLAMA_MODEL_NOT_FOUND",
            message=f"Configured Ollama model '{model_name}' is not installed.",
            retryable=False,
            attempts=attempts,
        )


class OllamaTimeoutError(OllamaAdapterError):
    """Raised when connect, chunk-read, or total generation deadline expires."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        attempts: list[OllamaCallTelemetry] | None = None,
        partial_text: str = "",
    ) -> None:
        super().__init__(
            status_code=504,
            code="OLLAMA_TIMEOUT",
            message=message,
            retryable=retryable,
            attempts=attempts,
            partial_text=partial_text,
        )


class OllamaCancelledError(OllamaAdapterError):
    """Raised when a queued or active generation is cancelled by caller/client."""

    def __init__(
        self,
        message: str = "Model generation was cancelled.",
        *,
        attempts: list[OllamaCallTelemetry] | None = None,
        partial_text: str = "",
    ) -> None:
        super().__init__(
            status_code=499,
            code="OLLAMA_CANCELLED",
            message=message,
            retryable=False,
            attempts=attempts,
            partial_text=partial_text,
        )


class OllamaStreamInterruptedError(OllamaAdapterError):
    """Raised when a stream terminates unexpectedly before Ollama emits final done=true frame."""

    def __init__(
        self,
        message: str = "Model stream ended unexpectedly before completion metadata.",
        *,
        attempts: list[OllamaCallTelemetry] | None = None,
        partial_text: str = "",
    ) -> None:
        super().__init__(
            status_code=502,
            code="OLLAMA_STREAM_INTERRUPTED",
            message=message,
            retryable=False,
            attempts=attempts,
            partial_text=partial_text,
        )


class OllamaStructuredOutputError(OllamaAdapterError):
    """Raised when JSON-schema-constrained output remains invalid after bounded repair."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "OLLAMA_STRUCTURED_OUTPUT_INVALID",
        attempts: list[OllamaCallTelemetry] | None = None,
        partial_text: str = "",
    ) -> None:
        super().__init__(
            status_code=502,
            code=code,
            message=message,
            retryable=False,
            attempts=attempts,
            partial_text=partial_text,
        )


def _extract_usage_fields(
    frame: dict[str, Any],
) -> tuple[int | None, int | None, int | None, bool, TokenSource]:
    prompt_raw = frame.get("prompt_eval_count")
    completion_raw = frame.get("eval_count")
    has_prompt = isinstance(prompt_raw, int) and not isinstance(prompt_raw, bool) and prompt_raw >= 0
    has_completion = (
        isinstance(completion_raw, int) and not isinstance(completion_raw, bool) and completion_raw >= 0
    )
    if has_prompt and has_completion:
        return prompt_raw, completion_raw, prompt_raw + completion_raw, True, "measured"
    return (
        prompt_raw if has_prompt else None,
        completion_raw if has_completion else None,
        None,
        False,
        "unknown",
    )


def _extract_context_length(model_info: dict[str, Any] | None) -> int | None:
    if not isinstance(model_info, dict):
        return None
    for key, val in model_info.items():
        if str(key).endswith(".context_length") and isinstance(val, int) and val > 0:
            return val
    return None


class OllamaAdapter:
    """Shared async HTTP adapter for Ollama text, streaming, structured output, and metadata probes."""

    def __init__(
        self,
        *,
        settings: Settings,
        coordinator: PostgresInferenceCoordinator,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._coordinator = coordinator
        self._client = httpx.AsyncClient(
            base_url=settings.ollama_base_url,
            transport=transport,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self._digest_cache: dict[str, str] = {}

    async def aclose(self) -> None:
        """Close underlying HTTP connection pool cleanly on application shutdown."""
        await self._client.aclose()

    def _timeout_for(self, config: FrozenGenerationConfig, *, streaming: bool) -> httpx.Timeout:
        return httpx.Timeout(
            timeout=None,
            connect=config.connect_timeout_seconds,
            read=config.read_timeout_seconds if streaming else config.total_timeout_seconds,
            write=10.0,
            pool=10.0,
        )

    async def probe_tags(self, settings: Settings | None = None) -> list[OllamaTagEntry]:
        """Inspect installed local models via `GET /api/tags` without pulling or generating."""
        cfg = settings or self._settings
        timeout = httpx.Timeout(
            timeout=cfg.ollama_connect_timeout_seconds + cfg.ollama_read_timeout_seconds,
            connect=cfg.ollama_connect_timeout_seconds,
            read=min(cfg.ollama_read_timeout_seconds, 5.0),
        )
        try:
            resp = await self._client.get("/api/tags", timeout=timeout)
        except httpx.ConnectTimeout as exc:
            raise OllamaUnavailableError("Timed out connecting to Ollama at configured URL.") from exc
        except httpx.TimeoutException as exc:
            raise OllamaTimeoutError("Timed out reaching Ollama /api/tags.") from exc
        except httpx.HTTPError as exc:
            raise OllamaUnavailableError("Ollama service is unreachable at configured URL.") from exc

        if resp.status_code >= 500:
            raise OllamaUnavailableError(_extract_error_message_from_response(resp))
        if resp.status_code >= 400:
            raise OllamaAdapterError(
                status_code=502,
                code="OLLAMA_BAD_RESPONSE",
                message=_extract_error_message_from_response(resp),
            )

        payload = resp.json()
        raw_models = payload.get("models", []) if isinstance(payload, dict) else []
        entries: list[OllamaTagEntry] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "")
            if not name:
                continue
            digest = str(item["digest"]) if item.get("digest") else None
            if digest:
                self._digest_cache[name] = digest
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            entries.append(
                OllamaTagEntry(
                    name=name,
                    model=str(item.get("model") or name),
                    digest=digest,
                    size_bytes=item.get("size") if isinstance(item.get("size"), int) else None,
                    modified_at=str(item["modified_at"]) if item.get("modified_at") else None,
                    family=str(details["family"]) if details.get("family") else None,
                    parameter_size=(
                        str(details["parameter_size"]) if details.get("parameter_size") else None
                    ),
                    quantization_level=(
                        str(details["quantization_level"])
                        if details.get("quantization_level")
                        else None
                    ),
                    format=str(details["format"]) if details.get("format") else None,
                )
            )
        return entries

    async def show_model(
        self,
        model_name: str,
        *,
        tags_cache: list[OllamaTagEntry] | None = None,
        settings: Settings | None = None,
    ) -> OllamaModelMetadata:
        """Inspect installed model metadata and capabilities via `POST /api/show`."""
        cfg = settings or self._settings
        tags = tags_cache if tags_cache is not None else await self.probe_tags(cfg)
        matching_tag = next(
            (entry for entry in tags if entry.name == model_name or entry.model == model_name),
            None,
        )
        if matching_tag is None:
            raise OllamaModelNotFoundError(model_name)

        timeout = httpx.Timeout(
            timeout=cfg.ollama_connect_timeout_seconds + 5.0,
            connect=cfg.ollama_connect_timeout_seconds,
            read=5.0,
        )
        try:
            resp = await self._client.post(
                "/api/show",
                json={"model": model_name},
                timeout=timeout,
            )
        except httpx.ConnectTimeout as exc:
            raise OllamaUnavailableError(f"Timed out connecting to Ollama inspecting '{model_name}'.") from exc
        except httpx.TimeoutException as exc:
            raise OllamaTimeoutError(f"Timed out inspecting model '{model_name}'.") from exc
        except httpx.HTTPError as exc:
            raise OllamaUnavailableError("Ollama service became unreachable during inspection.") from exc

        if resp.status_code == 404:
            raise OllamaModelNotFoundError(model_name)
        if resp.status_code >= 400:
            raise OllamaAdapterError(
                status_code=502,
                code="OLLAMA_SHOW_FAILED",
                message=_extract_error_message_from_response(resp),
            )

        payload = resp.json() if isinstance(resp.json(), dict) else {}
        details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
        model_info = (
            payload.get("model_info") if isinstance(payload.get("model_info"), dict) else {}
        )
        raw_caps = payload.get("capabilities")
        capabilities = [str(c) for c in raw_caps] if isinstance(raw_caps, list) else []
        raw_families = details.get("families")
        families = [str(f) for f in raw_families] if isinstance(raw_families, list) else []

        return OllamaModelMetadata(
            name=model_name,
            digest=matching_tag.digest,
            size_bytes=matching_tag.size_bytes,
            family=(
                str(details["family"])
                if details.get("family")
                else matching_tag.family
            ),
            families=families,
            parameter_size=(
                str(details["parameter_size"])
                if details.get("parameter_size")
                else matching_tag.parameter_size
            ),
            quantization_level=(
                str(details["quantization_level"])
                if details.get("quantization_level")
                else matching_tag.quantization_level
            ),
            format=(
                str(details["format"])
                if details.get("format")
                else matching_tag.format
            ),
            context_length=_extract_context_length(model_info),
            capabilities=capabilities,
            modified_at=(
                str(payload["modified_at"])
                if payload.get("modified_at")
                else matching_tag.modified_at
            ),
        )

    async def resolve_model_digest(self, model_name: str, settings: Settings | None = None) -> str | None:
        """Best-effort lookup of installed model digest without failing generation if tags probe skips."""
        if model_name in self._digest_cache:
            return self._digest_cache[model_name]
        try:
            tags = await self.probe_tags(settings or self._settings)
        except OllamaAdapterError:
            return None
        for entry in tags:
            if entry.name == model_name or entry.model == model_name:
                return entry.digest
        return None

    async def _run_single_chat_attempt(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[ChatMessage],
        config: FrozenGenerationConfig,
        purpose: ModelCallPurpose,
        attempt_number: int,
        is_retry: bool,
        schema_or_prompt_version: str | None,
        response_format: dict[str, Any] | str | None,
        settings: Settings,
        cancel_event: asyncio.Event | None,
    ) -> tuple[str, str | None, OllamaCallTelemetry]:
        started_at = _utc_now()
        model_digest = await self.resolve_model_digest(config.model, settings)

        try:
            async with self._coordinator.slot(
                user_id=user_id, settings=settings, cancel_event=cancel_event
            ) as lease:
                queue_wait_ms = lease.queue_wait_ms
                gen_start_mono = time.monotonic()
                gen_started_at = _utc_now()

                body: dict[str, Any] = {
                    "model": config.model,
                    "messages": [m.to_ollama_dict() for m in messages],
                    "stream": False,
                    "keep_alive": config.keep_alive,
                    "options": config.to_ollama_options(),
                }
                if response_format is not None:
                    body["format"] = response_format

                async def _send_with_cancel_watch() -> httpx.Response:
                    req_task = asyncio.create_task(
                        self._client.post(
                            "/api/chat",
                            json=body,
                            timeout=self._timeout_for(config, streaming=False),
                        )
                    )
                    if cancel_event is None:
                        return await asyncio.wait_for(
                            req_task, timeout=config.total_timeout_seconds
                        )

                    cancel_task = asyncio.create_task(cancel_event.wait())
                    try:
                        done, pending = await asyncio.wait(
                            {req_task, cancel_task},
                            timeout=config.total_timeout_seconds,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if cancel_task in done:
                            req_task.cancel()
                            try:
                                await req_task
                            except (asyncio.CancelledError, Exception):
                                pass
                            raise asyncio.CancelledError()
                        if req_task in done:
                            return req_task.result()
                        req_task.cancel()
                        try:
                            await req_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        raise asyncio.TimeoutError()
                    finally:
                        cancel_task.cancel()
                        try:
                            await cancel_task
                        except (asyncio.CancelledError, Exception):
                            pass

                try:
                    resp = await _send_with_cancel_watch()
                except asyncio.CancelledError as exc:
                    elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="cancelled",
                        started_at=gen_started_at,
                        finished_at=_utc_now(),
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="cancelled",
                        error_code="OLLAMA_CANCELLED",
                        error_message="Model generation was cancelled by caller.",
                    )
                    raise OllamaCancelledError(attempts=[telemetry]) from exc
                except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
                    elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                    is_connect_timeout = isinstance(exc, httpx.ConnectTimeout)
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed" if is_connect_timeout else "timed_out",
                        started_at=gen_started_at,
                        finished_at=_utc_now(),
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error" if is_connect_timeout else "timeout",
                        error_code="OLLAMA_UNAVAILABLE" if is_connect_timeout else "OLLAMA_TIMEOUT",
                        error_message=(
                            "Timed out connecting to Ollama service."
                            if is_connect_timeout
                            else "Ollama chat request timed out before completion."
                        ),
                    )
                    if is_connect_timeout:
                        raise OllamaUnavailableError(
                            "Timed out connecting to Ollama service.",
                            attempts=[telemetry],
                        ) from exc
                    raise OllamaTimeoutError(
                        "Ollama chat request timed out.",
                        retryable=True,
                        attempts=[telemetry],
                    ) from exc
                except httpx.HTTPError as exc:
                    elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed",
                        started_at=gen_started_at,
                        finished_at=_utc_now(),
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error",
                        error_code="OLLAMA_UNAVAILABLE",
                        error_message="Ollama connection failed before response arrival.",
                    )
                    raise OllamaUnavailableError(attempts=[telemetry]) from exc

                elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                finished_at = _utc_now()

                if resp.status_code == 404:
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed",
                        started_at=gen_started_at,
                        finished_at=finished_at,
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error",
                        error_code="OLLAMA_MODEL_NOT_FOUND",
                        error_message=_extract_error_message_from_response(resp),
                    )
                    raise OllamaModelNotFoundError(config.model, attempts=[telemetry])

                if resp.status_code >= 400:
                    err_msg = _extract_error_message_from_response(resp)
                    retryable = resp.status_code in {502, 503, 504}
                    err_code = "OLLAMA_UNAVAILABLE" if retryable else "OLLAMA_BAD_REQUEST"
                    if "not found" in err_msg.lower() and config.model.lower() in err_msg.lower():
                        err_code = "OLLAMA_MODEL_NOT_FOUND"
                        retryable = False
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed",
                        started_at=gen_started_at,
                        finished_at=finished_at,
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error",
                        error_code=err_code,
                        error_message=err_msg,
                    )
                    if err_code == "OLLAMA_MODEL_NOT_FOUND":
                        raise OllamaModelNotFoundError(config.model, attempts=[telemetry])
                    raise OllamaAdapterError(
                        status_code=503 if retryable else 502,
                        code=err_code,
                        message=err_msg,
                        retryable=retryable,
                        attempts=[telemetry],
                    )

                try:
                    data = resp.json()
                except ValueError as exc:
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed",
                        started_at=gen_started_at,
                        finished_at=finished_at,
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error",
                        error_code="OLLAMA_MALFORMED_RESPONSE",
                        error_message="Ollama returned non-JSON chat response.",
                    )
                    raise OllamaAdapterError(
                        status_code=502,
                        code="OLLAMA_MALFORMED_RESPONSE",
                        message="Ollama returned non-JSON chat response.",
                        retryable=False,
                        attempts=[telemetry],
                    ) from exc

                if isinstance(data, dict) and data.get("error"):
                    err_msg = _sanitize_error_text(str(data["error"]))
                    telemetry = OllamaCallTelemetry(
                        purpose=purpose,
                        attempt_number=attempt_number,
                        is_retry=is_retry,
                        model_name=config.model,
                        model_digest=model_digest,
                        config=config,
                        schema_or_prompt_version=schema_or_prompt_version,
                        status="failed",
                        started_at=gen_started_at,
                        finished_at=finished_at,
                        queue_wait_ms=queue_wait_ms,
                        latency_ms=elapsed_ms,
                        accounting_complete=False,
                        token_source="unknown",
                        done_reason="error",
                        error_code="OLLAMA_MODEL_ERROR",
                        error_message=err_msg,
                    )
                    raise OllamaAdapterError(
                        status_code=502,
                        code="OLLAMA_MODEL_ERROR",
                        message=err_msg,
                        retryable=False,
                        attempts=[telemetry],
                    )

                msg_obj = data.get("message") if isinstance(data, dict) else None
                text = (
                    str(msg_obj.get("content") or "")
                    if isinstance(msg_obj, dict)
                    else str(data.get("response") or "")
                )
                done_reason = str(data["done_reason"]) if data.get("done_reason") else None
                prompt_tok, comp_tok, total_tok, complete, tok_source = _extract_usage_fields(
                    data if isinstance(data, dict) else {}
                )
                telemetry = OllamaCallTelemetry(
                    purpose=purpose,
                    attempt_number=attempt_number,
                    is_retry=is_retry,
                    model_name=config.model,
                    model_digest=model_digest,
                    config=config,
                    schema_or_prompt_version=schema_or_prompt_version,
                    status="completed",
                    started_at=gen_started_at,
                    finished_at=finished_at,
                    queue_wait_ms=queue_wait_ms,
                    latency_ms=elapsed_ms,
                    ttft_ms=None,
                    ollama_total_duration_ms=_ns_to_ms(data.get("total_duration")),
                    ollama_load_duration_ms=_ns_to_ms(data.get("load_duration")),
                    ollama_prompt_eval_duration_ms=_ns_to_ms(data.get("prompt_eval_duration")),
                    ollama_eval_duration_ms=_ns_to_ms(data.get("eval_duration")),
                    prompt_tokens=prompt_tok,
                    completion_tokens=comp_tok,
                    total_tokens=total_tok,
                    accounting_complete=complete,
                    token_source=tok_source,
                    partial_output_chars=len(text),
                    done_reason=done_reason,
                )
                return text, done_reason, telemetry
        except InferenceCancelledWhileQueuedError as exc:
            telemetry = OllamaCallTelemetry(
                purpose=purpose,
                attempt_number=attempt_number,
                is_retry=is_retry,
                model_name=config.model,
                model_digest=model_digest,
                config=config,
                schema_or_prompt_version=schema_or_prompt_version,
                status="cancelled",
                started_at=started_at,
                finished_at=_utc_now(),
                queue_wait_ms=exc.queue_wait_ms,
                latency_ms=0,
                accounting_complete=False,
                token_source="unknown",
                done_reason="cancelled",
                error_code="OLLAMA_CANCELLED",
                error_message="Model generation cancelled while waiting in queue.",
            )
            raise OllamaCancelledError(
                "Cancelled while waiting in the inference queue.",
                attempts=[telemetry],
            ) from exc
        except InferenceCoordinatorError:
            raise

    async def generate_text(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[ChatMessage],
        purpose: ModelCallPurpose = "answer",
        config: FrozenGenerationConfig | None = None,
        schema_or_prompt_version: str | None = None,
        response_format: dict[str, Any] | str | None = None,
        attempt_offset: int = 0,
        force_retry_flag: bool = False,
        settings: Settings | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> OllamaTextResult:
        """Execute complete non-streaming chat completion with bounded transient retries."""
        cfg_settings = settings or self._settings
        frozen = config or FrozenGenerationConfig.from_settings(cfg_settings)
        attempts: list[OllamaCallTelemetry] = []

        max_attempts = 1 + frozen.max_retries
        for idx in range(max_attempts):
            attempt_no = attempt_offset + idx + 1
            is_retry = force_retry_flag or idx > 0
            try:
                text, done_reason, telemetry = await self._run_single_chat_attempt(
                    user_id=user_id,
                    messages=messages,
                    config=frozen,
                    purpose=purpose,
                    attempt_number=attempt_no,
                    is_retry=is_retry,
                    schema_or_prompt_version=schema_or_prompt_version,
                    response_format=response_format,
                    settings=cfg_settings,
                    cancel_event=cancel_event,
                )
                attempts.append(telemetry)
                return OllamaTextResult(
                    text=text,
                    done_reason=done_reason,
                    attempts=attempts,
                    final_telemetry=telemetry,
                )
            except OllamaAdapterError as exc:
                attempts.extend(exc.attempts)
                if not exc.retryable or idx >= frozen.max_retries:
                    exc.attempts = attempts
                    raise
                if cancel_event is not None and cancel_event.is_set():
                    exc.attempts = attempts
                    raise
                await asyncio.sleep(0.1 * (idx + 1))

        raise OllamaUnavailableError("Exhausted Ollama retries.", attempts=attempts)

    async def stream_chat(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[ChatMessage],
        purpose: ModelCallPurpose = "answer",
        config: FrozenGenerationConfig | None = None,
        schema_or_prompt_version: str | None = None,
        settings: Settings | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[OllamaStreamEvent]:
        """Stream `/api/chat` NDJSON incrementally with UTF-8 chunk safety, TTFT, and no post-output retry."""
        cfg_settings = settings or self._settings
        frozen = config or FrozenGenerationConfig.from_settings(cfg_settings)
        model_digest = await self.resolve_model_digest(frozen.model, cfg_settings)
        recorded_attempts: list[OllamaCallTelemetry] = []

        max_attempts = 1 + frozen.max_retries
        for idx in range(max_attempts):
            attempt_no = idx + 1
            is_retry = idx > 0
            started_at = _utc_now()
            accumulated_parts: list[str] = []
            accumulated_chars = 0
            ttft_ms: int | None = None
            first_token_seen = False

            try:
                async with self._coordinator.slot(
                    user_id=user_id, settings=cfg_settings, cancel_event=cancel_event
                ) as lease:
                    queue_wait_ms = lease.queue_wait_ms
                    gen_start_mono = time.monotonic()
                    gen_started_at = _utc_now()
                    deadline_mono = gen_start_mono + frozen.total_timeout_seconds

                    body = {
                        "model": frozen.model,
                        "messages": [m.to_ollama_dict() for m in messages],
                        "stream": True,
                        "keep_alive": frozen.keep_alive,
                        "options": frozen.to_ollama_options(),
                    }

                    try:
                        async with self._client.stream(
                            "POST",
                            "/api/chat",
                            json=body,
                            timeout=self._timeout_for(frozen, streaming=True),
                        ) as resp:
                            if resp.status_code == 404:
                                err_bytes = await resp.aread()
                                err_msg = _sanitize_error_text(
                                    err_bytes.decode("utf-8", errors="replace")
                                ) or f"Model '{frozen.model}' not found."
                                telemetry = OllamaCallTelemetry(
                                    purpose=purpose,
                                    attempt_number=attempt_no,
                                    is_retry=is_retry,
                                    model_name=frozen.model,
                                    model_digest=model_digest,
                                    config=frozen,
                                    schema_or_prompt_version=schema_or_prompt_version,
                                    status="failed",
                                    started_at=gen_started_at,
                                    finished_at=_utc_now(),
                                    queue_wait_ms=queue_wait_ms,
                                    latency_ms=max(0, int((time.monotonic() - gen_start_mono) * 1000)),
                                    accounting_complete=False,
                                    token_source="unknown",
                                    error_code="OLLAMA_MODEL_NOT_FOUND",
                                    error_message=err_msg,
                                )
                                recorded_attempts.append(telemetry)
                                yield OllamaStreamEvent(
                                    type="failed",
                                    telemetry=telemetry,
                                    error_code="OLLAMA_MODEL_NOT_FOUND",
                                    error_message=telemetry.error_message,
                                )
                                return

                            if resp.status_code >= 400:
                                err_bytes = await resp.aread()
                                err_msg = _sanitize_error_text(
                                    err_bytes.decode("utf-8", errors="replace")
                                ) or f"Ollama HTTP {resp.status_code}"
                                retryable = resp.status_code in {502, 503, 504}
                                err_code = "OLLAMA_UNAVAILABLE" if retryable else "OLLAMA_BAD_REQUEST"
                                telemetry = OllamaCallTelemetry(
                                    purpose=purpose,
                                    attempt_number=attempt_no,
                                    is_retry=is_retry,
                                    model_name=frozen.model,
                                    model_digest=model_digest,
                                    config=frozen,
                                    schema_or_prompt_version=schema_or_prompt_version,
                                    status="failed",
                                    started_at=gen_started_at,
                                    finished_at=_utc_now(),
                                    queue_wait_ms=queue_wait_ms,
                                    latency_ms=max(0, int((time.monotonic() - gen_start_mono) * 1000)),
                                    accounting_complete=False,
                                    token_source="unknown",
                                    error_code=err_code,
                                    error_message=err_msg,
                                )
                                recorded_attempts.append(telemetry)
                                if retryable and idx < frozen.max_retries:
                                    break
                                yield OllamaStreamEvent(
                                    type="failed",
                                    telemetry=telemetry,
                                    error_code=err_code,
                                    error_message=err_msg,
                                )
                                return

                            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                            line_buffer = ""
                            done_frame: dict[str, Any] | None = None

                            def _parse_ndjson_line(raw_line: str) -> dict[str, Any] | None:
                                stripped = raw_line.strip()
                                if not stripped:
                                    return None
                                obj = json.loads(stripped)
                                if not isinstance(obj, dict):
                                    raise ValueError("NDJSON stream record is not a JSON object.")
                                return obj

                            async for chunk in resp.aiter_bytes():
                                if cancel_event is not None and cancel_event.is_set():
                                    raise asyncio.CancelledError()
                                if time.monotonic() > deadline_mono:
                                    raise asyncio.TimeoutError()

                                line_buffer += decoder.decode(chunk, final=False)
                                while "\n" in line_buffer:
                                    raw_line, line_buffer = line_buffer.split("\n", 1)
                                    frame = _parse_ndjson_line(raw_line)
                                    if frame is None:
                                        continue
                                    if frame.get("error"):
                                        err_msg = _sanitize_error_text(str(frame["error"]))
                                        elapsed_ms = max(
                                            0, int((time.monotonic() - gen_start_mono) * 1000)
                                        )
                                        telemetry = OllamaCallTelemetry(
                                            purpose=purpose,
                                            attempt_number=attempt_no,
                                            is_retry=is_retry,
                                            model_name=frozen.model,
                                            model_digest=model_digest,
                                            config=frozen,
                                            schema_or_prompt_version=schema_or_prompt_version,
                                            status="failed",
                                            started_at=gen_started_at,
                                            finished_at=_utc_now(),
                                            queue_wait_ms=queue_wait_ms,
                                            latency_ms=elapsed_ms,
                                            ttft_ms=ttft_ms,
                                            accounting_complete=False,
                                            token_source="unknown",
                                            partial_output_chars=accumulated_chars,
                                            done_reason="error",
                                            error_code="OLLAMA_MODEL_ERROR",
                                            error_message=err_msg,
                                        )
                                        recorded_attempts.append(telemetry)
                                        yield OllamaStreamEvent(
                                            type="failed",
                                            accumulated_text="".join(accumulated_parts),
                                            telemetry=telemetry,
                                            error_code="OLLAMA_MODEL_ERROR",
                                            error_message=err_msg,
                                        )
                                        return

                                    delta_text = ""
                                    msg_obj = frame.get("message")
                                    if isinstance(msg_obj, dict) and isinstance(
                                        msg_obj.get("content"), str
                                    ):
                                        delta_text = msg_obj["content"]
                                    elif isinstance(frame.get("response"), str):
                                        delta_text = frame["response"]

                                    if delta_text:
                                        if not first_token_seen:
                                            first_token_seen = True
                                            ttft_ms = max(
                                                0, int((time.monotonic() - gen_start_mono) * 1000)
                                            )
                                        accumulated_parts.append(delta_text)
                                        accumulated_chars += len(delta_text)
                                        yield OllamaStreamEvent(
                                            type="delta",
                                            text_delta=delta_text,
                                            accumulated_text="".join(accumulated_parts),
                                        )

                                    if frame.get("done") is True:
                                        done_frame = frame
                                        break

                                if done_frame is not None:
                                    break

                            # Flush any final buffered UTF-8 bytes/line when stream terminates normally
                            if done_frame is None:
                                trailing = line_buffer + decoder.decode(b"", final=True)
                                for tail_line in trailing.splitlines():
                                    frame = _parse_ndjson_line(tail_line)
                                    if frame is None:
                                        continue
                                    if frame.get("error"):
                                        err_msg = _sanitize_error_text(str(frame["error"]))
                                        telemetry = OllamaCallTelemetry(
                                            purpose=purpose,
                                            attempt_number=attempt_no,
                                            is_retry=is_retry,
                                            model_name=frozen.model,
                                            model_digest=model_digest,
                                            config=frozen,
                                            schema_or_prompt_version=schema_or_prompt_version,
                                            status="failed",
                                            started_at=gen_started_at,
                                            finished_at=_utc_now(),
                                            queue_wait_ms=queue_wait_ms,
                                            latency_ms=max(
                                                0, int((time.monotonic() - gen_start_mono) * 1000)
                                            ),
                                            ttft_ms=ttft_ms,
                                            accounting_complete=False,
                                            token_source="unknown",
                                            partial_output_chars=accumulated_chars,
                                            done_reason="error",
                                            error_code="OLLAMA_MODEL_ERROR",
                                            error_message=err_msg,
                                        )
                                        yield OllamaStreamEvent(
                                            type="failed",
                                            accumulated_text="".join(accumulated_parts),
                                            telemetry=telemetry,
                                            error_code="OLLAMA_MODEL_ERROR",
                                            error_message=err_msg,
                                        )
                                        return
                                    msg_obj = frame.get("message")
                                    delta_text = (
                                        msg_obj.get("content", "")
                                        if isinstance(msg_obj, dict)
                                        else str(frame.get("response") or "")
                                    )
                                    if delta_text:
                                        if not first_token_seen:
                                            first_token_seen = True
                                            ttft_ms = max(
                                                0, int((time.monotonic() - gen_start_mono) * 1000)
                                            )
                                        accumulated_parts.append(delta_text)
                                        accumulated_chars += len(delta_text)
                                        yield OllamaStreamEvent(
                                            type="delta",
                                            text_delta=delta_text,
                                            accumulated_text="".join(accumulated_parts),
                                        )
                                    if frame.get("done") is True:
                                        done_frame = frame
                                        break

                            elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                            finished_at = _utc_now()
                            if done_frame is None:
                                telemetry = OllamaCallTelemetry(
                                    purpose=purpose,
                                    attempt_number=attempt_no,
                                    is_retry=is_retry,
                                    model_name=frozen.model,
                                    model_digest=model_digest,
                                    config=frozen,
                                    schema_or_prompt_version=schema_or_prompt_version,
                                    status="failed",
                                    started_at=gen_started_at,
                                    finished_at=finished_at,
                                    queue_wait_ms=queue_wait_ms,
                                    latency_ms=elapsed_ms,
                                    ttft_ms=ttft_ms,
                                    accounting_complete=False,
                                    token_source="unknown",
                                    partial_output_chars=accumulated_chars,
                                    done_reason="error",
                                    error_code="OLLAMA_STREAM_INTERRUPTED",
                                    error_message="Model stream ended unexpectedly before final completion metadata.",
                                )
                                yield OllamaStreamEvent(
                                    type="failed",
                                    accumulated_text="".join(accumulated_parts),
                                    telemetry=telemetry,
                                    error_code="OLLAMA_STREAM_INTERRUPTED",
                                    error_message=telemetry.error_message,
                                )
                                return

                            prompt_tok, comp_tok, total_tok, complete, tok_source = (
                                _extract_usage_fields(done_frame)
                            )
                            done_reason = (
                                str(done_frame["done_reason"])
                                if done_frame.get("done_reason")
                                else None
                            )
                            telemetry = OllamaCallTelemetry(
                                purpose=purpose,
                                attempt_number=attempt_no,
                                is_retry=is_retry,
                                model_name=frozen.model,
                                model_digest=model_digest,
                                config=frozen,
                                schema_or_prompt_version=schema_or_prompt_version,
                                status="completed",
                                started_at=gen_started_at,
                                finished_at=finished_at,
                                queue_wait_ms=queue_wait_ms,
                                latency_ms=elapsed_ms,
                                ttft_ms=ttft_ms,
                                ollama_total_duration_ms=_ns_to_ms(done_frame.get("total_duration")),
                                ollama_load_duration_ms=_ns_to_ms(done_frame.get("load_duration")),
                                ollama_prompt_eval_duration_ms=_ns_to_ms(
                                    done_frame.get("prompt_eval_duration")
                                ),
                                ollama_eval_duration_ms=_ns_to_ms(done_frame.get("eval_duration")),
                                prompt_tokens=prompt_tok,
                                completion_tokens=comp_tok,
                                total_tokens=total_tok,
                                accounting_complete=complete,
                                token_source=tok_source,
                                partial_output_chars=accumulated_chars,
                                done_reason=done_reason,
                            )
                            yield OllamaStreamEvent(
                                type="completed",
                                accumulated_text="".join(accumulated_parts),
                                done_reason=done_reason,
                                telemetry=telemetry,
                            )
                            return
                    except asyncio.CancelledError:
                        elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                        telemetry = OllamaCallTelemetry(
                            purpose=purpose,
                            attempt_number=attempt_no,
                            is_retry=is_retry,
                            model_name=frozen.model,
                            model_digest=model_digest,
                            config=frozen,
                            schema_or_prompt_version=schema_or_prompt_version,
                            status="cancelled",
                            started_at=gen_started_at,
                            finished_at=_utc_now(),
                            queue_wait_ms=queue_wait_ms,
                            latency_ms=elapsed_ms,
                            ttft_ms=ttft_ms,
                            accounting_complete=False,
                            token_source="unknown",
                            partial_output_chars=accumulated_chars,
                            done_reason="cancelled",
                            error_code="OLLAMA_CANCELLED",
                            error_message="Model generation cancelled.",
                        )
                        yield OllamaStreamEvent(
                            type="cancelled",
                            accumulated_text="".join(accumulated_parts),
                            telemetry=telemetry,
                            error_code="OLLAMA_CANCELLED",
                            error_message=telemetry.error_message,
                        )
                        return
                    except (asyncio.TimeoutError, httpx.TimeoutException):
                        elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                        telemetry = OllamaCallTelemetry(
                            purpose=purpose,
                            attempt_number=attempt_no,
                            is_retry=is_retry,
                            model_name=frozen.model,
                            model_digest=model_digest,
                            config=frozen,
                            schema_or_prompt_version=schema_or_prompt_version,
                            status="timed_out",
                            started_at=gen_started_at,
                            finished_at=_utc_now(),
                            queue_wait_ms=queue_wait_ms,
                            latency_ms=elapsed_ms,
                            ttft_ms=ttft_ms,
                            accounting_complete=False,
                            token_source="unknown",
                            partial_output_chars=accumulated_chars,
                            done_reason="timeout",
                            error_code="OLLAMA_TIMEOUT",
                            error_message="Ollama stream timed out.",
                        )
                        # Never retry once output text has already been yielded to caller
                        if accumulated_chars == 0 and idx < frozen.max_retries:
                            recorded_attempts.append(telemetry)
                            continue
                        yield OllamaStreamEvent(
                            type="failed",
                            accumulated_text="".join(accumulated_parts),
                            telemetry=telemetry,
                            error_code="OLLAMA_TIMEOUT",
                            error_message=telemetry.error_message,
                        )
                        return
                    except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
                        elapsed_ms = max(0, int((time.monotonic() - gen_start_mono) * 1000))
                        err_code = (
                            "OLLAMA_UNAVAILABLE"
                            if isinstance(exc, httpx.HTTPError)
                            else "OLLAMA_STREAM_INTERRUPTED"
                        )
                        telemetry = OllamaCallTelemetry(
                            purpose=purpose,
                            attempt_number=attempt_no,
                            is_retry=is_retry,
                            model_name=frozen.model,
                            model_digest=model_digest,
                            config=frozen,
                            schema_or_prompt_version=schema_or_prompt_version,
                            status="failed",
                            started_at=gen_started_at,
                            finished_at=_utc_now(),
                            queue_wait_ms=queue_wait_ms,
                            latency_ms=elapsed_ms,
                            ttft_ms=ttft_ms,
                            accounting_complete=False,
                            token_source="unknown",
                            partial_output_chars=accumulated_chars,
                            done_reason="error",
                            error_code=err_code,
                            error_message=_sanitize_error_text(str(exc) or err_code),
                        )
                        if accumulated_chars == 0 and isinstance(exc, httpx.HTTPError) and idx < frozen.max_retries:
                            recorded_attempts.append(telemetry)
                            continue
                        yield OllamaStreamEvent(
                            type="failed",
                            accumulated_text="".join(accumulated_parts),
                            telemetry=telemetry,
                            error_code=err_code,
                            error_message=telemetry.error_message,
                        )
                        return
            except InferenceCancelledWhileQueuedError as exc:
                telemetry = OllamaCallTelemetry(
                    purpose=purpose,
                    attempt_number=attempt_no,
                    is_retry=is_retry,
                    model_name=frozen.model,
                    model_digest=model_digest,
                    config=frozen,
                    schema_or_prompt_version=schema_or_prompt_version,
                    status="cancelled",
                    started_at=started_at,
                    finished_at=_utc_now(),
                    queue_wait_ms=exc.queue_wait_ms,
                    latency_ms=0,
                    accounting_complete=False,
                    token_source="unknown",
                    error_code="OLLAMA_CANCELLED",
                    error_message="Model generation cancelled while waiting in queue.",
                )
                yield OllamaStreamEvent(
                    type="cancelled",
                    telemetry=telemetry,
                    error_code="OLLAMA_CANCELLED",
                    error_message=telemetry.error_message,
                )
                return
            except InferenceCoordinatorError as exc:
                telemetry = OllamaCallTelemetry(
                    purpose=purpose,
                    attempt_number=attempt_no,
                    is_retry=is_retry,
                    model_name=frozen.model,
                    model_digest=model_digest,
                    config=frozen,
                    schema_or_prompt_version=schema_or_prompt_version,
                    status="timed_out" if exc.status_code == 504 else "failed",
                    started_at=started_at,
                    finished_at=_utc_now(),
                    queue_wait_ms=0,
                    latency_ms=0,
                    accounting_complete=False,
                    token_source="unknown",
                    done_reason="timeout" if exc.status_code == 504 else "error",
                    error_code=exc.code,
                    error_message=exc.message,
                )
                yield OllamaStreamEvent(
                    type="failed",
                    telemetry=telemetry,
                    error_code=exc.code,
                    error_message=exc.message,
                )
                return

            if cancel_event is not None and cancel_event.is_set():
                return
            await asyncio.sleep(0.1 * (idx + 1))

    async def generate_structured(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[ChatMessage],
        output_schema: type[SchemaT],
        purpose: ModelCallPurpose = "extraction",
        schema_version: str = "1.0.0",
        config: FrozenGenerationConfig | None = None,
        settings: Settings | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> StructuredOutputResult[SchemaT]:
        """Request schema-constrained JSON from Ollama, validate via Pydantic, and optionally repair once."""
        cfg_settings = settings or self._settings
        frozen = config or FrozenGenerationConfig.from_settings(cfg_settings)
        json_schema = output_schema.model_json_schema()
        attempts: list[OllamaCallTelemetry] = []

        first = await self.generate_text(
            user_id=user_id,
            messages=messages,
            purpose=purpose,
            config=frozen,
            schema_or_prompt_version=schema_version,
            response_format=json_schema,
            settings=cfg_settings,
            cancel_event=cancel_event,
        )
        attempts.extend(first.attempts)

        def _try_parse(raw: str) -> tuple[SchemaT | None, str | None]:
            try:
                parsed_json = json.loads(raw)
            except ValueError as exc:
                return None, f"Invalid JSON output: {_sanitize_error_text(str(exc))}"
            try:
                return output_schema.model_validate(parsed_json), None
            except ValidationError as exc:
                return None, f"Schema validation mismatch: {_sanitize_error_text(str(exc))}"

        parsed, val_error = _try_parse(first.text)
        if parsed is not None:
            return StructuredOutputResult(
                parsed=parsed,
                raw_text=first.text,
                succeeded=True,
                repaired=False,
                validation_error=None,
                attempts=attempts,
            )

        if first.done_reason == "length" and val_error:
            val_error = f"{val_error} (truncated at output limit)"

        if frozen.structured_repair_attempts <= 0:
            return StructuredOutputResult(
                parsed=None,
                raw_text=first.text,
                succeeded=False,
                repaired=False,
                validation_error=val_error,
                attempts=attempts,
            )

        repair_messages = [
            ChatMessage(
                role="system",
                content=(
                    "You repair malformed JSON to strictly satisfy the requested JSON Schema. "
                    "Return only valid JSON matching every required property and type."
                ),
            ),
            ChatMessage(
                role="user",
                content=(
                    f"Previous response failed validation with error:\n{val_error}\n\n"
                    f"Malformed response:\n{first.text[:1500]}\n\n"
                    f"Target JSON Schema:\n{json.dumps(json_schema)}"
                ),
            ),
        ]
        repair_res = await self.generate_text(
            user_id=user_id,
            messages=repair_messages,
            purpose="repair",
            config=frozen,
            schema_or_prompt_version=schema_version,
            response_format=json_schema,
            attempt_offset=len(attempts),
            force_retry_flag=True,
            settings=cfg_settings,
            cancel_event=cancel_event,
        )
        attempts.extend(repair_res.attempts)

        repaired_obj, repair_err = _try_parse(repair_res.text)
        if repair_res.done_reason == "length" and repair_err:
            repair_err = f"{repair_err} (truncated at output limit)"
        return StructuredOutputResult(
            parsed=repaired_obj,
            raw_text=repair_res.text,
            succeeded=repaired_obj is not None,
            repaired=True,
            validation_error=repair_err,
            attempts=attempts,
        )
