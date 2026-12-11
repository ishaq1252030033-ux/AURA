"""Live real-Ollama verification suite for qwen2.5:1.5b (runs only when AURA_RUN_LIVE_OLLAMA=1)."""

from __future__ import annotations

import asyncio
import os

import pytest
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import ModelCall, Run, User
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import (
    ChatMessage,
    FrozenGenerationConfig,
    OllamaAdapter,
    OllamaModelNotFoundError,
    OllamaUnavailableError,
)
from app.services.model_runs import persist_measured_run

pytestmark = pytest.mark.skipif(
    os.environ.get("AURA_RUN_LIVE_OLLAMA") != "1",
    reason="Set AURA_RUN_LIVE_OLLAMA=1 to run live Ollama qwen2.5:1.5b verification tests.",
)


class _SmokePrefExtract(BaseModel):
    answer_length: str = Field(..., min_length=1)
    language: str = Field(..., min_length=1)
    is_explicit: bool


@pytest.mark.anyio
async def test_live_qwen_1_5b_adapter_full_suite(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Verify complete, streaming, structured JSON, cancellation, queue concurrency, recovery, and errors."""
    with db_session_factory() as db:
        u = User(
            username="live_ollama_verifier",
            email=None,
            password_hash=hash_password("LiveOllama!Pass123", Settings(_env_file=None)),
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        user_id = u.id

    settings = Settings(
        _env_file=None,
        ollama_active_model="qwen2.5:1.5b",
        ollama_concurrency_limit=1,
        ollama_max_tokens=64,
    )
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(settings=settings, coordinator=coord)

    try:
        # 1. Inspect installed model & capabilities
        meta = await adapter.show_model("qwen2.5:1.5b", settings=settings)
        assert meta.digest and len(meta.digest) >= 12
        assert meta.quantization_level == "Q4_K_M"
        assert "completion" in meta.capabilities

        # 2. Cold complete text generation
        cold_cfg = FrozenGenerationConfig.from_settings(settings, max_tokens_override=32)
        cold_res = await adapter.generate_text(
            user_id=user_id,
            messages=[
                ChatMessage(role="system", content="Reply briefly."),
                ChatMessage(role="user", content="Say hello in one short sentence."),
            ],
            purpose="diagnostic",
            config=cold_cfg,
            schema_or_prompt_version="live-smoke-1.0",
        )
        assert len(cold_res.text.strip()) > 0
        assert cold_res.final_telemetry.model_digest == meta.digest
        assert cold_res.final_telemetry.accounting_complete is True
        assert (cold_res.final_telemetry.prompt_tokens or 0) > 0
        assert (cold_res.final_telemetry.completion_tokens or 0) > 0

        with db_session_factory() as db:
            cold_summary = persist_measured_run(
                db,
                user_id=user_id,
                system_type="diagnostic",
                conversation_id=None,
                task_id=None,
                config=cold_cfg,
                prompt_bundle_version="live-smoke-1.0",
                attempts=cold_res.attempts,
                final_status="completed",
                started_at=cold_res.final_telemetry.started_at,
                finished_at=cold_res.final_telemetry.finished_at,
                wall_latency_ms=cold_res.final_telemetry.latency_ms,
                reply_preview=cold_res.text.strip(),
            )
            assert cold_summary.total_tokens == cold_res.final_telemetry.total_tokens
            print(
                f"LIVE_COLD: latency_ms={cold_summary.latency_ms} "
                f"load_ms={cold_res.final_telemetry.ollama_load_duration_ms} "
                f"prompt_tok={cold_summary.prompt_tokens} comp_tok={cold_summary.completion_tokens}"
            )

        # 3. Warm streaming generation
        stream_events = []
        async for ev in adapter.stream_chat(
            user_id=user_id,
            messages=[
                ChatMessage(role="system", content="Reply concisely."),
                ChatMessage(role="user", content="List 2 colors separated by a comma."),
            ],
            purpose="diagnostic",
            config=cold_cfg,
            schema_or_prompt_version="live-smoke-1.0",
        ):
            stream_events.append(ev)

        assert any(e.type == "delta" for e in stream_events)
        done_ev = stream_events[-1]
        assert done_ev.type == "completed"
        assert done_ev.telemetry is not None
        assert done_ev.telemetry.ttft_ms is not None
        assert done_ev.telemetry.accounting_complete is True
        print(
            f"LIVE_WARM_STREAM: ttft_ms={done_ev.telemetry.ttft_ms} "
            f"latency_ms={done_ev.telemetry.latency_ms} "
            f"prompt_tok={done_ev.telemetry.prompt_tokens} comp_tok={done_ev.telemetry.completion_tokens}"
        )

        # 4. Schema-constrained JSON output
        struct_res = await adapter.generate_structured(
            user_id=user_id,
            messages=[
                ChatMessage(
                    role="system",
                    content=(
                        "Extract user preferences strictly matching the JSON schema. "
                        "Use concise/balanced/detailed for answer_length."
                    ),
                ),
                ChatMessage(
                    role="user",
                    content="Please keep all answers concise and respond in English.",
                ),
            ],
            output_schema=_SmokePrefExtract,
            purpose="extraction",
            schema_version="smoke-1.0",
            config=FrozenGenerationConfig.from_settings(settings, max_tokens_override=96),
        )
        assert struct_res.succeeded is True
        assert struct_res.parsed is not None
        assert len(struct_res.attempts) >= 1

        # 5. Active cancellation during stream & recovery on subsequent request
        cancel_ev = asyncio.Event()
        cancel_cfg = FrozenGenerationConfig.from_settings(settings, max_tokens_override=128)
        cancel_events = []
        async for ev in adapter.stream_chat(
            user_id=user_id,
            messages=[
                ChatMessage(role="user", content="Write a 50-word paragraph about PostgreSQL indexes.")
            ],
            purpose="diagnostic",
            config=cancel_cfg,
            cancel_event=cancel_ev,
        ):
            cancel_events.append(ev)
            if ev.type == "delta":
                cancel_ev.set()

        assert cancel_events[-1].type == "cancelled"
        assert cancel_events[-1].telemetry is not None
        assert cancel_events[-1].telemetry.status == "cancelled"
        assert cancel_events[-1].telemetry.accounting_complete is False

        # Request succeeds cleanly after cancellation
        after_cancel = await adapter.generate_text(
            user_id=user_id,
            messages=[ChatMessage(role="user", content="Reply with one word: Ready.")],
            purpose="diagnostic",
            config=cold_cfg,
        )
        assert len(after_cancel.text.strip()) > 0

        # 6. Two simultaneous requests respecting concurrency=1 queue
        r1, r2 = await asyncio.gather(
            adapter.generate_text(
                user_id=user_id,
                messages=[ChatMessage(role="user", content="Say A.")],
                purpose="diagnostic",
                config=cold_cfg,
            ),
            adapter.generate_text(
                user_id=user_id,
                messages=[ChatMessage(role="user", content="Say B.")],
                purpose="diagnostic",
                config=cold_cfg,
            ),
        )
        waits = sorted([r1.final_telemetry.queue_wait_ms, r2.final_telemetry.queue_wait_ms])
        assert waits[1] > 0

        # 7. Missing model error without deleting installed model
        missing_cfg = FrozenGenerationConfig.from_settings(
            settings, model_override="nonexistent_aura_missing_model:99b", max_tokens_override=16
        )
        with pytest.raises(OllamaModelNotFoundError):
            await adapter.generate_text(
                user_id=user_id,
                messages=[ChatMessage(role="user", content="Hi")],
                config=missing_cfg,
            )

        # 8. Unreachable Ollama server with isolated config
        bad_settings = Settings(
            _env_file=None,
            ollama_base_url="http://127.0.0.1:59997",
            ollama_connect_timeout_seconds=1.0,
            ollama_max_retries=0,
        )
        bad_adapter = OllamaAdapter(settings=bad_settings, coordinator=coord)
        try:
            with pytest.raises(OllamaUnavailableError):
                await bad_adapter.probe_tags(bad_settings)
        finally:
            await bad_adapter.aclose()

        # Confirm Run & ModelCall records exist in test DB
        with db_session_factory() as db:
            calls = list(db.execute(select(ModelCall).where(ModelCall.user_id == user_id)).scalars())
            runs = list(db.execute(select(Run).where(Run.user_id == user_id)).scalars())
            assert len(runs) >= 1 and len(calls) >= 1
    finally:
        await adapter.aclose()


@pytest.mark.anyio
async def test_live_qwen_1_5b_extraction_diagnostic_flow(
    migrated_test_engine, db_session_factory: sessionmaker[Session]
) -> None:
    """Verify real qwen2.5:1.5b extraction preview & apply with measured telemetry."""
    from app.schemas.extraction import DiagnosticExtractionRequest
    from app.services.extraction_orchestrator import (
        apply_extraction_diagnostic,
        preview_extraction_diagnostic,
    )

    with db_session_factory() as db:
        u = User(
            username="live_ext_verifier",
            email=None,
            password_hash=hash_password("LiveExt!Pass123", Settings(_env_file=None)),
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        user_id = u.id

    settings = Settings(
        _env_file=None,
        ollama_dev_model="qwen2.5:1.5b",
        ollama_active_model="qwen2.5:1.5b",
        ollama_concurrency_limit=1,
    )
    coord = PostgresInferenceCoordinator(engine_provider=lambda: migrated_test_engine)
    adapter = OllamaAdapter(settings=settings, coordinator=coord)

    try:
        prev = await preview_extraction_diagnostic(
            migrated_test_engine,
            user_id=user_id,
            payload=DiagnosticExtractionRequest(message_text="Keep answers short from now on."),
            adapter=adapter,
            settings=settings,
        )
        assert prev.mode == "preview"
        assert prev.outcome == "proposed"
        assert prev.proposals[0].field_key == "answer_length"
        assert prev.proposals[0].value == "concise"
        assert prev.proposals[0].scope == "persistent"
        assert prev.run is not None and (prev.run.total_tokens or 0) > 0
        assert prev.effective_state is not None and prev.effective_state.resolved == {}

        applied = await apply_extraction_diagnostic(
            migrated_test_engine,
            user_id=user_id,
            payload=DiagnosticExtractionRequest(message_text="Keep answers short from now on."),
            adapter=adapter,
            settings=settings,
        )
        assert applied.mode == "apply"
        assert applied.batch_outcomes[0].outcome == "applied"
        assert applied.effective_state is not None
        assert applied.effective_state.resolved["answer_length"].value == "concise"
    finally:
        await adapter.aclose()
