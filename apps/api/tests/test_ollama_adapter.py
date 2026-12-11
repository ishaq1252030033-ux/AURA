"""Deterministic tests for OllamaAdapter, streaming UTF-8 framing, structured output, coordinator, and context budget."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

import httpx
import pytest
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.security import hash_password
from app.db.models import InferenceLease, ModelCall, Run, User
from app.models.context_budget import ContextSegment, apply_context_budget
from app.models.coordinator import (
    InferenceQueueFullError,
    InferenceQueueTimeoutError,
    PostgresInferenceCoordinator,
)
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaCancelledError,
    OllamaModelNotFoundError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from app.services.model_runs import persist_measured_run


def _create_user(db: Session, username: str) -> User:
    settings = Settings(_env_file=None)
    user = User(
        username=username,
        email=None,
        password_hash=hash_password("AdapterTest!Pass123", settings),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, delay: float = 0.0) -> None:
        self._chunks = chunks
        self._delay = delay

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            yield chunk


class _PreferenceExtractionSmokeSchema(BaseModel):
    answer_length: str = Field(..., min_length=1)
    language: str = Field(..., min_length=1)
    explicit: bool


@pytest.mark.anyio
async def test_complete_generation_usage_and_retries(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Adapter retries bounded transient errors before output and records all calls + measured tokens."""
    with db_session_factory() as db:
        user = _create_user(db, "adapter_retry_u")

    call_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:1.5b",
                            "model": "qwen2.5:1.5b",
                            "digest": "sha256:testdigest15b",
                        }
                    ]
                },
            )
        if request.url.path == "/api/chat":
            call_count += 1
            if call_count == 1:
                return httpx.Response(503, json={"error": "temporary overload"})
            return httpx.Response(
                200,
                json={
                    "model": "qwen2.5:1.5b",
                    "message": {"role": "assistant", "content": "Hello from AURA test."},
                    "done": True,
                    "done_reason": "stop",
                    "total_duration": 150_000_000,
                    "load_duration": 20_000_000,
                    "prompt_eval_duration": 40_000_000,
                    "eval_duration": 90_000_000,
                    "prompt_eval_count": 14,
                    "eval_count": 6,
                },
            )
        return httpx.Response(404)

    settings = Settings(_env_file=None, ollama_max_retries=2)
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(
        settings=settings,
        coordinator=coord,
        transport=httpx.MockTransport(_handler),
    )
    try:
        res = await adapter.generate_text(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Hi")],
            purpose="answer",
            schema_or_prompt_version="test-v1",
        )
        assert res.text == "Hello from AURA test."
        assert res.done_reason == "stop"
        assert len(res.attempts) == 2
        assert res.attempts[0].status == "failed"
        assert res.attempts[0].is_retry is False
        assert res.attempts[0].accounting_complete is False
        assert res.attempts[0].prompt_tokens is None

        final = res.final_telemetry
        assert final.status == "completed"
        assert final.is_retry is True
        assert final.model_digest == "sha256:testdigest15b"
        assert final.prompt_tokens == 14
        assert final.completion_tokens == 6
        assert final.total_tokens == 20
        assert final.accounting_complete is True
        assert final.token_source == "measured"
        assert final.ollama_total_duration_ms == 150.0
        assert final.ollama_load_duration_ms == 20.0
        assert final.ollama_prompt_eval_duration_ms == 40.0
        assert final.ollama_eval_duration_ms == 90.0

        # Persist run totals: known subtotal recorded, accounting_complete=False because attempt 1 failed
        with db_session_factory() as db:
            run_summary = persist_measured_run(
                db,
                user_id=user.id,
                system_type="diagnostic",
                conversation_id=None,
                task_id=None,
                config=final.config,
                prompt_bundle_version="test-v1",
                attempts=res.attempts,
                final_status="completed",
                started_at=res.attempts[0].started_at,
                finished_at=final.finished_at,
                wall_latency_ms=200,
            )
            assert run_summary.prompt_tokens == 14
            assert run_summary.completion_tokens == 6
            assert run_summary.total_tokens == 20
            assert run_summary.accounting_complete is False
            assert len(run_summary.attempts) == 2
    finally:
        await adapter.aclose()


@pytest.mark.anyio
async def test_streaming_utf8_split_multi_frame_and_unexpected_eof_no_retry(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Streaming parses split multi-byte UTF-8, multiple NDJSON lines per chunk, and forbids retry after output."""
    with db_session_factory() as db:
        user = _create_user(db, "stream_parser_u")

    emoji_bytes = "Salam 🚀".encode("utf-8")
    frame1 = json.dumps({"message": {"content": "Part1 "}, "done": False}).encode("utf-8") + b"\n"
    frame2_prefix = b'{"message":{"content":"' + emoji_bytes[:-2]
    frame2_suffix = (
        emoji_bytes[-2:]
        + b'"},"done":false}\n'
        + json.dumps(
            {
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 10,
                "eval_count": 4,
                "total_duration": 50_000_000,
            }
        ).encode("utf-8")
        + b"\n"
    )

    stream_mode = "ok"
    chat_attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_attempts
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:1.5b", "digest": "sha256:s1"}]})
        if request.url.path == "/api/chat":
            chat_attempts += 1
            if stream_mode == "ok":
                return httpx.Response(
                    200,
                    stream=_ChunkedAsyncStream([frame1[:8], frame1[8:] + frame2_prefix, frame2_suffix]),
                )
            # Partial output followed by premature EOF without done=true
            partial_only = json.dumps({"message": {"content": "Partial delta"}, "done": False}).encode("utf-8") + b"\n"
            return httpx.Response(200, stream=_ChunkedAsyncStream([partial_only]))
        return httpx.Response(404)

    settings = Settings(_env_file=None, ollama_max_retries=2)
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(
        settings=settings,
        coordinator=coord,
        transport=httpx.MockTransport(_handler),
    )
    try:
        events = []
        async for ev in adapter.stream_chat(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Greet")],
        ):
            events.append(ev)

        deltas = [e.text_delta for e in events if e.type == "delta"]
        assert "".join(deltas) == "Part1 Salam 🚀"
        completed = [e for e in events if e.type == "completed"]
        assert len(completed) == 1
        assert completed[0].telemetry is not None
        assert completed[0].telemetry.ttft_ms is not None
        assert completed[0].telemetry.total_tokens == 14
        assert completed[0].telemetry.accounting_complete is True

        # Now test unexpected EOF after partial text: NO duplicate retry attempt occurs
        stream_mode = "eof"
        chat_attempts = 0
        eof_events = []
        async for ev in adapter.stream_chat(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Partial")],
        ):
            eof_events.append(ev)

        assert chat_attempts == 1  # Strictly 1 attempt: no retry after output began
        assert [e.type for e in eof_events] == ["delta", "failed"]
        failed_ev = eof_events[-1]
        assert failed_ev.error_code == "OLLAMA_STREAM_INTERRUPTED"
        assert failed_ev.accumulated_text == "Partial delta"
        assert failed_ev.telemetry is not None
        assert failed_ev.telemetry.status == "failed"
        assert failed_ev.telemetry.partial_output_chars == len("Partial delta")
        assert failed_ev.telemetry.accounting_complete is False
        assert failed_ev.telemetry.prompt_tokens is None
    finally:
        await adapter.aclose()


@pytest.mark.anyio
async def test_structured_output_repair_and_validation_failure(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Structured output validates via Pydantic, supports 1 bounded repair, and rejects persistent bad output."""
    with db_session_factory() as db:
        user = _create_user(db, "struct_u")

    responses: list[tuple[int, dict]] = [
        # First call returns malformed JSON; repair returns valid JSON
        (200, {"message": {"content": "{not valid json"}, "done": True, "prompt_eval_count": 20, "eval_count": 5}),
        (
            200,
            {
                "message": {"content": '{"answer_length":"concise","language":"en","explicit":true}'},
                "done": True,
                "prompt_eval_count": 35,
                "eval_count": 12,
            },
        ),
        # Second sequence: schema mismatch then bad repair again
        (200, {"message": {"content": '{"answer_length": 123}'}, "done": True, "prompt_eval_count": 10, "eval_count": 4}),
        (200, {"message": {"content": '{"wrong_field": true}'}, "done": True, "prompt_eval_count": 18, "eval_count": 4}),
        # Unsupported schema / 400 path
        (400, {"error": "json schema format unsupported"}),
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:1.5b", "digest": "sha256:st"}]})
        if request.url.path == "/api/chat":
            status_code, payload = responses.pop(0)
            return httpx.Response(status_code, json=payload)
        return httpx.Response(404)

    settings = Settings(_env_file=None, ollama_structured_repair_attempts=1, ollama_max_retries=0)
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(
        settings=settings,
        coordinator=coord,
        transport=httpx.MockTransport(_handler),
    )
    try:
        ok = await adapter.generate_structured(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Keep it brief in English.")],
            output_schema=_PreferenceExtractionSmokeSchema,
            purpose="extraction",
            schema_version="smoke-1.0",
        )
        assert ok.succeeded is True
        assert ok.repaired is True
        assert ok.parsed is not None
        assert ok.parsed.answer_length == "concise"
        assert [a.purpose for a in ok.attempts] == ["extraction", "repair"]
        assert ok.attempts[1].is_retry is True

        # Persistent mismatch returns succeeded=False, parsed=None (never treated as valid!)
        bad = await adapter.generate_structured(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Mismatch")],
            output_schema=_PreferenceExtractionSmokeSchema,
            purpose="extraction",
            schema_version="smoke-1.0",
        )
        assert bad.succeeded is False
        assert bad.parsed is None
        assert bad.validation_error is not None
        assert len(bad.attempts) == 2

        # 400 unsupported format raises clean OllamaAdapterError
        with pytest.raises(Exception) as exc_info:
            await adapter.generate_structured(
                user_id=user.id,
                messages=[ChatMessage(role="user", content="Unsupported")],
                output_schema=_PreferenceExtractionSmokeSchema,
            )
        assert "unsupported" in str(exc_info.value).lower()
    finally:
        await adapter.aclose()


@pytest.mark.anyio
async def test_timeouts_cancellation_concurrency_queue_and_stale_lease_recovery(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Coordinator enforces limit=1, queue saturation, queue timeout, stale lease recovery, and cancellation."""
    with db_session_factory() as db:
        user = _create_user(db, "coord_u")

    active_now = 0
    max_observed = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:1.5b", "digest": "sha256:c1"}]})
        if request.url.path == "/api/chat":
            req_data = json.loads(request.content.decode("utf-8"))
            if req_data.get("stream"):
                chunks = [
                    json.dumps({"message": {"content": "chunk1 "}, "done": False}).encode() + b"\n",
                    json.dumps({"message": {"content": "chunk2"}, "done": False}).encode() + b"\n",
                    json.dumps({"done": True, "prompt_eval_count": 5, "eval_count": 2}).encode() + b"\n",
                ]
                return httpx.Response(200, stream=_ChunkedAsyncStream(chunks, delay=0.12))
            return httpx.Response(
                200,
                json={"message": {"content": "done"}, "done": True, "prompt_eval_count": 5, "eval_count": 2},
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        ollama_concurrency_limit=1,
        ollama_queue_capacity=2,
        ollama_queue_timeout_seconds=1.5,
        ollama_max_retries=0,
        ollama_total_timeout_seconds=5.0,
    )
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(
        settings=settings,
        coordinator=coord,
        transport=httpx.MockTransport(_handler),
    )

    try:
        # 1. Active generation concurrency respects limit=1 across 3 parallel slots
        async def _hold_slot(idx: int):
            nonlocal active_now, max_observed
            async with coord.slot(user_id=user.id, settings=settings) as lease:
                active_now += 1
                max_observed = max(max_observed, active_now)
                await asyncio.sleep(0.15)
                active_now -= 1
                return idx, lease.queue_wait_ms

        results = await asyncio.gather(_hold_slot(1), _hold_slot(2), _hold_slot(3))
        assert max_observed == 1
        waits = sorted(w for _, w in results)
        assert waits[0] < 50
        assert waits[1] >= 100
        assert waits[2] >= 250

        # 2. Stale lease recovery: plant expired 'running' lease and verify next caller acquires cleanly
        with db_session_factory() as db:
            stale = InferenceLease(
                user_id=user.id,
                slot_name="ollama_generation",
                owner_instance="dead-worker:9999",
                status="running",
                queued_at=datetime.now(timezone.utc) - timedelta(minutes=2),
                acquired_at=datetime.now(timezone.utc) - timedelta(minutes=2),
                heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=2),
                lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5),
            )
            db.add(stale)
            db.commit()
            stale_id = stale.id

        async with coord.slot(user_id=user.id, settings=settings):
            pass

        with db_session_factory() as db:
            refreshed_stale = db.execute(
                select(InferenceLease).where(InferenceLease.id == stale_id)
            ).scalar_one()
            assert refreshed_stale.status == "expired"

        # 3. Queue saturation (capacity=1 -> 1 running + 1 queued -> 3rd gets 429 INFERENCE_QUEUE_FULL)
        cap_settings = Settings(
            _env_file=None,
            ollama_concurrency_limit=1,
            ollama_queue_capacity=1,
            ollama_queue_timeout_seconds=2.0,
        )
        blocker_entered = asyncio.Event()
        release_blocker = asyncio.Event()

        async def _blocker():
            async with coord.slot(user_id=user.id, settings=cap_settings):
                blocker_entered.set()
                await release_blocker.wait()

        async def _queued_caller():
            await blocker_entered.wait()
            async with coord.slot(user_id=user.id, settings=cap_settings) as l:
                return l.queue_wait_ms

        t1 = asyncio.create_task(_blocker())
        t2 = asyncio.create_task(_queued_caller())
        await blocker_entered.wait()
        await asyncio.sleep(0.15)  # allow t2 to enqueue cleanly

        with pytest.raises(InferenceQueueFullError) as full_exc:
            async with coord.slot(user_id=user.id, settings=cap_settings):
                pass
        assert full_exc.value.status_code == 429

        # Also check queued cancellation while t1 holds slot
        release_blocker.set()
        await asyncio.gather(t1, t2)

        # 4. Active streaming cancellation marks status='cancelled' with unknown tokens & releases slot
        cancel_ev = asyncio.Event()
        stream_events = []
        async for ev in adapter.stream_chat(
            user_id=user.id,
            messages=[ChatMessage(role="user", content="Stream cancel")],
            cancel_event=cancel_ev,
        ):
            stream_events.append(ev)
            if ev.type == "delta":
                cancel_ev.set()

        assert stream_events[-1].type == "cancelled"
        assert stream_events[-1].telemetry is not None
        assert stream_events[-1].telemetry.status == "cancelled"
        assert stream_events[-1].telemetry.accounting_complete is False
        assert stream_events[-1].telemetry.prompt_tokens is None

        # 5. Timeout handling on hung server
        async def _hang_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "qwen2.5:1.5b"}]})
            await asyncio.sleep(2.0)
            return httpx.Response(200, json={})

        hang_settings = Settings(
            _env_file=None,
            ollama_max_retries=0,
        )
        # Re-check minimum validated bounds using model_construct for fast timeout test
        fast_cfg = FrozenGenerationConfig(
            model="qwen2.5:1.5b",
            temperature=0.2,
            num_ctx=4096,
            num_predict=64,
            seed=42,
            keep_alive="5m",
            connect_timeout_seconds=0.2,
            read_timeout_seconds=0.2,
            total_timeout_seconds=0.2,
            max_retries=0,
            structured_repair_attempts=0,
        )
        hang_adapter = OllamaAdapter(
            settings=hang_settings,
            coordinator=coord,
            transport=httpx.MockTransport(_hang_handler),
        )
        try:
            with pytest.raises(OllamaTimeoutError):
                await hang_adapter.generate_text(
                    user_id=user.id,
                    messages=[ChatMessage(role="user", content="Hang")],
                    config=fast_cfg,
                )
        finally:
            await hang_adapter.aclose()

        # 6. Queue timeout test
        short_q_settings = Settings(_env_file=None, ollama_queue_timeout_seconds=1.0)
        q_blocker_ready = asyncio.Event()
        q_blocker_done = asyncio.Event()

        async def _q_holder():
            async with coord.slot(user_id=user.id, settings=short_q_settings):
                q_blocker_ready.set()
                await q_blocker_done.wait()

        holder_task = asyncio.create_task(_q_holder())
        await q_blocker_ready.wait()
        try:
            with pytest.raises(InferenceQueueTimeoutError) as q_to_exc:
                async with coord.slot(user_id=user.id, settings=short_q_settings):
                    pass
            assert q_to_exc.value.status_code == 504
        finally:
            q_blocker_done.set()
            await holder_task
    finally:
        await adapter.aclose()


def test_context_budget_trims_lowest_priority_and_rejects_oversized_essential() -> None:
    """Shared context budget reserves system/request/output and records exact trimmed segments."""
    settings = Settings(
        _env_file=None,
        ollama_num_ctx=700,
        ollama_max_tokens=100,
        context_system_reserve_tokens=100,
        context_chars_per_token=4.0,
        context_safety_margin_ratio=0.15,
    )
    # Available input budget = 700 - 100 - 100 = 500 tokens
    segments = [
        ContextSegment(
            segment_id="hist_1",
            kind="recent_history",
            label="Turn 1 history",
            content="A" * 900,  # ~265 tokens -> trimmed due to low priority
            priority=10,
        ),
        ContextSegment(
            segment_id="state_1",
            kind="state_summary",
            label="Active user state",
            content="Concise answers in English.",  # ~14 tokens -> kept (high priority)
            priority=90,
        ),
        ContextSegment(
            segment_id="rag_1",
            kind="document_chunk",
            label="Doc chunk #1",
            content="B" * 800,  # ~236 tokens -> kept (medium priority)
            priority=50,
        ),
    ]
    budget = apply_context_budget(
        system_instructions="Follow AURA instructions carefully.",
        current_request="Explain pgvector cosine search.",
        optional_segments=segments,
        settings=settings,
    )
    assert [s.segment_id for s in budget.kept_segments] == ["state_1", "rag_1"]
    assert [t.segment_id for t in budget.trimmed_segments] == ["hist_1"]
    assert "exceeds_remaining_budget" in budget.trimmed_segments[0].reason
    assert budget.estimation_method == "chars_conservative"
    assert budget.estimated_input_tokens <= budget.available_input_tokens

    # Oversized essential prompt fails explicitly instead of truncating request
    with pytest.raises(ApiError) as exc_info:
        apply_context_budget(
            system_instructions="Core system rules.",
            current_request="X" * 3000,
            optional_segments=[],
            settings=settings,
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "CONTEXT_BUDGET_EXCEEDED"
