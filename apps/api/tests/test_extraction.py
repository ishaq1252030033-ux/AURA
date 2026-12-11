"""Deterministic PostgreSQL integration tests for Module 6 extraction, validation, orchestration, races, and diagnostics."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.db.models import (
    Conversation,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    StateEvent,
    StateItem,
    Task,
    User,
)
from app.db.session import get_db
from app.extraction.contracts import (
    ExtractionInput,
    MinimalCorrectionContext,
    ModelExtractionOutput,
    RawExtractedProposal,
)
from app.extraction.fallback import deterministic_fallback_extract
from app.extraction.service import extract_preferences
from app.extraction.validator import validate_and_resolve_raw_proposals
from app.main import create_app
from app.models.ollama_adapter import (
    FrozenGenerationConfig,
    OllamaCallTelemetry,
    OllamaTextResult,
    StructuredOutputResult,
)
from app.services.account_controls import (
    clear_saved_preferences,
    delete_account_permanently,
    export_user_information,
)
from app.services.extraction_orchestrator import extract_and_apply_for_message
from app.services.state_manager import (
    StateUpdateCandidate,
    apply_state_update_batch,
    capture_effective_state_snapshot,
    edit_state_item,
    forget_preference,
    resolve_effective_state,
)


def _dummy_telemetry(
    *,
    purpose: str = "extraction",
    attempt_number: int = 1,
    prompt_tokens: int = 120,
    completion_tokens: int = 35,
) -> OllamaCallTelemetry:
    now = datetime.now(timezone.utc)
    cfg = FrozenGenerationConfig.from_settings(Settings(_env_file=None))
    return OllamaCallTelemetry(
        purpose=purpose,  # type: ignore[arg-type]
        attempt_number=attempt_number,
        is_retry=attempt_number > 1,
        model_name="qwen2.5:1.5b",
        model_digest="sha256:fake",
        config=cfg,
        schema_or_prompt_version="extract-v1.5.0/extract-schema-v1.1.0",
        status="completed",
        started_at=now,
        finished_at=now,
        queue_wait_ms=1,
        latency_ms=42,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        accounting_complete=True,
        token_source="measured",
    )


class ScriptedStubAdapter:
    """Deterministic async OllamaAdapter test double supporting scripted responses & mid-call hooks."""

    def __init__(self, script: list[dict[str, Any]] | None = None, on_call=None) -> None:
        self.script = list(script or [])
        self.calls: list[dict[str, Any]] = []
        self.on_call = on_call

    async def generate_structured(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[Any],
        output_schema: type[ModelExtractionOutput],
        purpose: str = "extraction",
        schema_version: str = "1.0.0",
        config: FrozenGenerationConfig | None = None,
        settings: Settings | None = None,
        cancel_event: Any = None,
    ) -> StructuredOutputResult[ModelExtractionOutput]:
        self.calls.append({"kind": "structured", "user_id": user_id, "messages": messages})
        if self.on_call is not None:
            maybe = self.on_call()
            if asyncio.iscoroutine(maybe):
                await maybe

        step = self.script.pop(0) if self.script else {"raw": {"proposals": []}}
        t1 = _dummy_telemetry(purpose="extraction", attempt_number=1)
        attempts = [t1]

        if step.get("fail_parse"):
            # Simulate initial JSON failure followed by optional repair controlled by config
            if config and config.structured_repair_attempts > 0:
                t2 = _dummy_telemetry(purpose="repair", attempt_number=2, prompt_tokens=90, completion_tokens=30)
                attempts.append(t2)
                if "repair_raw" in step:
                    parsed = output_schema.model_validate(step["repair_raw"])
                    return StructuredOutputResult(
                        parsed=parsed,
                        raw_text=json.dumps(step["repair_raw"]),
                        succeeded=True,
                        repaired=True,
                        validation_error=None,
                        attempts=attempts,
                    )
                return StructuredOutputResult(
                    parsed=None,
                    raw_text="{bad json after repair",
                    succeeded=False,
                    repaired=True,
                    validation_error="Invalid JSON output",
                    attempts=attempts,
                )
            return StructuredOutputResult(
                parsed=None,
                raw_text="{bad json",
                succeeded=False,
                repaired=False,
                validation_error="Invalid JSON output",
                attempts=attempts,
            )

        raw_dict = step["raw"]
        parsed = output_schema.model_validate(raw_dict)
        return StructuredOutputResult(
            parsed=parsed,
            raw_text=json.dumps(raw_dict),
            succeeded=True,
            repaired=False,
            validation_error=None,
            attempts=attempts,
        )

    async def generate_text(
        self,
        *,
        user_id: uuid.UUID,
        messages: list[Any],
        purpose: str = "repair",
        config: FrozenGenerationConfig | None = None,
        schema_or_prompt_version: str | None = None,
        response_format: Any = None,
        attempt_offset: int = 0,
        force_retry_flag: bool = False,
        settings: Settings | None = None,
        cancel_event: Any = None,
    ) -> OllamaTextResult:
        self.calls.append({"kind": "repair_text", "user_id": user_id})
        step = self.script.pop(0) if self.script else {"raw": {"proposals": []}}
        text = step.get("text") or json.dumps(step["raw"])
        tel = _dummy_telemetry(purpose=purpose, attempt_number=attempt_offset + 1, prompt_tokens=80, completion_tokens=25)
        return OllamaTextResult(text=text, done_reason="stop", attempts=[tel], final_telemetry=tel)


def _make_test_app(db_session_factory: sessionmaker[Session], adapter: ScriptedStubAdapter):
    settings = Settings(_env_file=None)
    application = create_app()

    def override_get_db():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    application.dependency_overrides[get_db] = override_get_db
    application.dependency_overrides[get_settings] = lambda: settings
    application.state.ollama_adapter = adapter
    return application


def _register_and_headers(client: TestClient, username: str) -> tuple[dict[str, str], dict]:
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "password": "Sup3rSecurePassword123!"},
        headers={"Origin": "http://127.0.0.1:5173", "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return {
        "Origin": "http://127.0.0.1:5173",
        "X-CSRF-Token": body["csrf_token"],
    }, body


def _seed_user_msg(
    db: Session,
    *,
    username: str,
    text: str,
    conv: Conversation | None = None,
    seq: int = 1,
    created_at: datetime | None = None,
    s4_profile: dict | None = None,
    state_capture_enabled: bool = True,
) -> tuple[User, Conversation, Message]:
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user is None:
        user = User(
            username=username,
            password_hash=hash_password("ValidPassword123!", Settings(_env_file=None)),
            is_active=True,
            s4_profile_json=s4_profile,
            state_capture_enabled=state_capture_enabled,
        )
        db.add(user)
        db.flush()
    if conv is None:
        conv = Conversation(user_id=user.id, system_type="aura", title="Extraction Test")
        db.add(conv)
        db.flush()
    msg = Message(
        user_id=user.id,
        conversation_id=conv.id,
        role="user",
        content=text,
        sequence_num=seq,
        status="completed",
        state_extraction_eligible=True,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(msg)
    db.commit()
    db.refresh(user)
    db.refresh(conv)
    db.refresh(msg)
    return user, conv, msg


def test_schema_validation_unicode_spans_and_no_invention() -> None:
    # Decomposed NFD e + combining acute + emoji + Chinese
    msg_nfd = "Re\u0301sume\u0301 👍 — keep answers concise for my review tomorrow."
    ext_in = ExtractionInput(
        user_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        message_text=msg_nfd,
        conversation_id=uuid.uuid4(),
        task_id=uuid.uuid4(),
        active_task_goal="Review prep",
        source_sequence_num=1,
        source_created_at=datetime.now(timezone.utc),
        memory_generation=1,
    )
    raw = ModelExtractionOutput(
        proposals=[
            RawExtractedProposal(
                field_key="answer_length",
                value="short",
                scope="turn",
                classification="explicit",
                source_span="Résumé 👍 — keep answers concise",
                confidence=0.95,
                reason="Unicode normalized span match.",
            ),
            # Invented urgency from 'tomorrow' MUST be dropped
            RawExtractedProposal(
                field_key="urgency",
                value="high",
                scope="turn",
                classification="inferred",
                source_span="for my review tomorrow",
                confidence=0.8,
                reason="Deadline tomorrow",
            ),
            # Fabricated non-existent span MUST be dropped
            RawExtractedProposal(
                field_key="language",
                value="es",
                scope="persistent",
                classification="explicit",
                source_span="always speak Spanish",
                confidence=0.9,
                reason="Hallucinated span",
            ),
        ]
    )
    outcome, validated, _, _, warnings = validate_and_resolve_raw_proposals(
        raw, extraction_input=ext_in
    )
    assert outcome == "proposed"
    assert len(validated) == 1
    assert validated[0].field_key == "answer_length"
    assert validated[0].value == "concise"
    assert validated[0].span_start == 0
    assert any("urgency" in w for w in warnings)
    assert any("source_span was not found" in w for w in warnings)


def test_fallback_respects_negation_quotes_third_person_and_contradictions() -> None:
    def _fb(text: str, prior: MinimalCorrectionContext | None = None):
        inp = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text=text,
            conversation_id=uuid.uuid4(),
            task_id=uuid.uuid4(),
            active_task_goal="Test task",
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
            prior_context=prior,
        )
        return deterministic_fallback_extract(inp)

    assert _fb("He prefers detailed answers.").outcome == "no_op"
    assert _fb("The document says 'keep answers short.'").outcome == "no_op"
    assert _fb("If I said 'use Hindi,' what would happen?").outcome == "no_op"
    assert _fb("Do not change my saved language preference.").outcome == "no_op"

    # Self-correction keeps final value
    self_corr = _fb("Make it detailed—actually, keep it short.")
    assert self_corr.outcome == "proposed"
    assert [(p.field_key, p.value) for p in self_corr.proposals] == [("answer_length", "concise")]

    # Unresolved contradiction requests clarification and drops partial mutations
    conflict = _fb("Keep answers concise and also detailed from now on.")
    assert conflict.outcome == "clarification_needed"
    assert conflict.proposals == []

    # Task duration + persistent explicit rules
    task_res = _fb("Until this task is finished, use Python examples.")
    assert [(p.field_key, p.value, p.scope) for p in task_res.proposals] == [
        ("example_style", "code_first", "task")
    ]


def test_single_repair_budget_and_invalid_output_preserves_state(
    db_session_factory: sessionmaker[Session],
) -> None:
    settings = Settings(_env_file=None, ollama_structured_repair_attempts=2)

    async def _run():
        # Case A: invalid JSON repaired in 1 repair attempt (capped at 1 even when config asks 2)
        adapter_a = ScriptedStubAdapter(
            [
                {
                    "fail_parse": True,
                    "repair_raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Keep answers short from now on.",
                                "confidence": 0.96,
                                "reason": "Repaired JSON proposal.",
                            }
                        ]
                    },
                }
            ]
        )
        inp = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Keep answers short from now on.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        res_a = await extract_preferences(extraction_input=inp, adapter=adapter_a, settings=settings)
        assert res_a.method == "repaired_model"
        assert sum(1 for a in res_a.attempts if a.purpose == "repair") == 1

        # Case B: Attempt 1 parses JSON cleanly BUT semantic check drops fabricated span -> 1 semantic repair
        adapter_b = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "nonexistent span",
                                "confidence": 0.9,
                                "reason": "Bad span",
                            }
                        ]
                    }
                },
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Keep answers short from now on.",
                                "confidence": 0.95,
                                "reason": "Repaired verbatim span",
                            }
                        ]
                    }
                },
            ]
        )
        res_b = await extract_preferences(extraction_input=inp, adapter=adapter_b, settings=settings)
        assert res_b.method == "repaired_model"
        assert len(res_b.proposals) == 1
        assert sum(1 for a in res_b.attempts if a.purpose == "repair") == 1

        # Case C: Total JSON failure after repair -> fallback runs safely, never crashes or corrupts state
        adapter_c = ScriptedStubAdapter([{"fail_parse": True}])
        res_c = await extract_preferences(extraction_input=inp, adapter=adapter_c, settings=settings)
        assert res_c.method == "fallback"
        assert res_c.outcome == "proposed"
        assert res_c.proposals[0].value == "concise"
        assert sum(1 for a in res_c.attempts if a.purpose == "repair") == 1

    asyncio.run(_run())


def test_temporary_vs_persistent_and_missing_context_corrections_preserve_snapshots(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        user, conv, msg1 = _seed_user_msg(
            db, username="corr_u", text="Keep answers short from now on."
        )
        apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="answer_length",
                    value="concise",
                    scope="persistent",
                    origin="explicit",
                    conversation_id=conv.id,
                    source_message_id=msg1.id,
                    source_sequence_num=1,
                    reason="Persistent default concise.",
                )
            ],
        )
        run1 = Run(
            user_id=user.id,
            system_type="aura",
            conversation_id=conv.id,
            status="completed",
            model_name="qwen2.5:1.5b",
            generation_config={"temperature": 0.0},
            prompt_bundle_version="v0.6",
        )
        db.add(run1)
        db.commit()
        capture_effective_state_snapshot(db, user_id=user.id, run_id=run1.id, conversation_id=conv.id)

        # Bare "Too long." WITHOUT prior turn context -> clarification_needed (does not invent style)
        msg_no_ctx = Message(
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="Too long.",
            sequence_num=2,
            status="completed",
        )
        db.add(msg_no_ctx)
        db.commit()

        adapter = ScriptedStubAdapter(
            [
                {"raw": {"proposals": []}},
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "detailed",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "For this answer only, explain in detail.",
                                "confidence": 0.96,
                                "reason": "One-turn detailed override.",
                            }
                        ]
                    }
                },
            ]
        )
        bind_engine = db.get_bind()
        res_missing = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_no_ctx.id,
                adapter=adapter,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert res_missing.outcome == "clarification_needed"

        # One-turn detailed override keeps persistent concise intact and does not mutate prior run snapshot
        msg_turn = Message(
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="For this answer only, explain in detail.",
            sequence_num=3,
            status="completed",
        )
        db.add(msg_turn)
        db.commit()

        res_turn = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_turn.id,
                adapter=adapter,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
                turn_id=msg_turn.id,
            )
        )
        assert res_turn.effective_state is not None
        assert res_turn.effective_state.resolved["answer_length"].value == "detailed"
        assert res_turn.effective_state.resolved["answer_length"].overridden_persistent is not None
        assert res_turn.effective_state.resolved["answer_length"].overridden_persistent.value == "concise"

        after_global = resolve_effective_state(db, user_id=user.id, conversation_id=conv.id)
        assert after_global.resolved["answer_length"].value == "concise"

        db.refresh(run1)
        assert run1.effective_state_snapshot["fields"]["answer_length"]["value"] == "concise"


def test_races_manual_edit_clear_forget_delete_and_cross_conv_ordering(
    db_session_factory: sessionmaker[Session],
) -> None:
    t1 = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)

    with db_session_factory() as db:
        s4_keep = {"answer_length": "balanced", "language": "es"}
        user, conv_a, msg_a = _seed_user_msg(
            db,
            username="race_u",
            text="Keep answers short from now on.",
            seq=10,
            created_at=t2,
            s4_profile=s4_keep,
        )
        bind_engine = db.get_bind()

        # 1. Cross-conversation ordering: Conv B (seq=1, T3 > T2) wins over Conv A (seq=10, T2),
        # while delayed Conv C (seq=99, T1 < T3) is ignored!
        conv_b = Conversation(user_id=user.id, system_type="aura", title="Conv B")
        conv_c = Conversation(user_id=user.id, system_type="aura", title="Conv C")
        db.add_all([conv_b, conv_c])
        db.flush()
        msg_b = Message(
            user_id=user.id, conversation_id=conv_b.id, role="user",
            content="Reply in Urdu from now on.", sequence_num=1, created_at=t3,
        )
        msg_c = Message(
            user_id=user.id, conversation_id=conv_c.id, role="user",
            content="Reply in French from now on.", sequence_num=99, created_at=t1,
        )
        db.add_all([msg_b, msg_c])
        db.commit()

        cross_res = apply_state_update_batch(
            db,
            user_id=user.id,
            candidates=[
                StateUpdateCandidate(
                    field_key="language", value="en", scope="persistent", origin="explicit",
                    conversation_id=conv_a.id, source_message_id=msg_a.id, source_sequence_num=10,
                    source_created_at=t2, reason="Conv A English.",
                ),
                StateUpdateCandidate(
                    field_key="language", value="ur", scope="persistent", origin="explicit",
                    conversation_id=conv_b.id, source_message_id=msg_b.id, source_sequence_num=1,
                    source_created_at=t3, reason="Conv B Urdu newer timestamp despite seq 1 < 10.",
                ),
                StateUpdateCandidate(
                    field_key="language", value="fr", scope="persistent", origin="explicit",
                    conversation_id=conv_c.id, source_message_id=msg_c.id, source_sequence_num=99,
                    source_created_at=t1, reason="Delayed Conv C despite seq 99.",
                ),
            ],
        )
        assert cross_res.outcomes[1].outcome == "superseded"
        assert cross_res.outcomes[2].reason_code == "IGNORED_OLDER_SOURCE_ORDER"
        assert resolve_effective_state(db, user_id=user.id).resolved["language"].value == "ur"

        # 2. Concurrent manual edit during extraction stays authoritative
        manual_item = resolve_effective_state(db, user_id=user.id).items[0]

        def _concurrent_manual_edit():
            with Session(bind_engine, autoflush=False, expire_on_commit=False) as race_db:
                edit_state_item(
                    race_db,
                    user_id=user.id,
                    state_item_id=manual_item.id,
                    expected_revision=manual_item.revision,
                    value="hi",
                    change_reason="User manually switched to Hindi during extraction.",
                    now=t3 + timedelta(minutes=5),
                )

        adapter_manual = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "language",
                                "value": "en",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Reply in English from now on.",
                                "confidence": 0.9,
                                "reason": "Stale extraction.",
                            }
                        ]
                    }
                }
            ],
            on_call=_concurrent_manual_edit,
        )
        # Use msg_a (created at t2 < manual edit time)
        msg_a.content = "Reply in English from now on."
        db.commit()
        r_manual = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_a.id,
                adapter=adapter_manual,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert r_manual.batch_outcomes[0].reason_code == "IGNORED_CONCURRENT_MANUAL_EDIT"
        assert resolve_effective_state(db, user_id=user.id).resolved["language"].value == "hi"

        # 3. Forget during extraction blocks stale write, then post-forget explicit instruction succeeds
        msg_pre_forget = Message(
            user_id=user.id, conversation_id=conv_a.id, role="user",
            content="Keep answers short from now on.", sequence_num=11,
            created_at=datetime.now(timezone.utc),
        )
        db.add(msg_pre_forget)
        db.commit()

        def _concurrent_forget():
            with Session(bind_engine, autoflush=False, expire_on_commit=False) as race_db:
                forget_preference(race_db, user_id=user.id, field_key="answer_length")

        adapter_forget = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Keep answers short from now on.",
                                "confidence": 0.95,
                                "reason": "Pre-forget extraction.",
                            }
                        ]
                    }
                }
            ],
            on_call=_concurrent_forget,
        )
        r_forget = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_pre_forget.id,
                adapter=adapter_forget,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert r_forget.batch_outcomes[0].reason_code == "REJECTED_KEY_FORGOTTEN_BARRIER"
        assert "answer_length" not in resolve_effective_state(db, user_id=user.id).resolved

        # Post-forget new explicit message establishes preference cleanly at key_generation=2
        msg_post_forget = Message(
            user_id=user.id, conversation_id=conv_a.id, role="user",
            content="Keep answers short from now on.", sequence_num=12,
            created_at=datetime.now(timezone.utc) + timedelta(seconds=2),
        )
        db.add(msg_post_forget)
        db.commit()
        adapter_ok = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Keep answers short from now on.",
                                "confidence": 0.95,
                                "reason": "Fresh post-forget instruction.",
                            }
                        ]
                    }
                }
            ]
        )
        r_post = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_post_forget.id,
                adapter=adapter_ok,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert r_post.batch_outcomes[0].outcome == "applied"
        assert resolve_effective_state(db, user_id=user.id).resolved["answer_length"].value == "concise"

        # 4. Clear during extraction rejects restoration while keeping S4 independent
        msg_clear = Message(
            user_id=user.id, conversation_id=conv_a.id, role="user",
            content="I prefer detailed explanations.", sequence_num=13,
            created_at=datetime.now(timezone.utc) + timedelta(seconds=5),
        )
        db.add(msg_clear)
        db.commit()

        def _concurrent_clear():
            with Session(bind_engine, autoflush=False, expire_on_commit=False) as race_db:
                clear_saved_preferences(race_db, user_id=user.id)

        adapter_clear = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "detailed",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "I prefer detailed explanations.",
                                "confidence": 0.95,
                                "reason": "Pre-clear extraction.",
                            }
                        ]
                    }
                }
            ],
            on_call=_concurrent_clear,
        )
        r_clear = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_clear.id,
                adapter=adapter_clear,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert r_clear.batch_outcomes[0].reason_code == "REJECTED_STALE_MEMORY_GENERATION"
        db.refresh(user)
        assert user.s4_profile_json == s4_keep

        # 5. Account deletion during extraction creates ZERO leftover records
        msg_del = Message(
            user_id=user.id, conversation_id=conv_a.id, role="user",
            content="Keep answers short from now on.", sequence_num=14,
        )
        db.add(msg_del)
        db.commit()

        def _concurrent_delete():
            with Session(bind_engine, autoflush=False, expire_on_commit=False) as race_db:
                delete_account_permanently(
                    race_db,
                    user_id=user.id,
                    password="ValidPassword123!",
                    settings=Settings(_env_file=None),
                )

        adapter_del = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "persistent",
                                "classification": "explicit",
                                "source_span": "Keep answers short from now on.",
                                "confidence": 0.95,
                                "reason": "Deleted during extraction.",
                            }
                        ]
                    }
                }
            ],
            on_call=_concurrent_delete,
        )
        r_del = asyncio.run(
            extract_and_apply_for_message(
                bind_engine,
                user_id=user.id,
                message_id=msg_del.id,
                adapter=adapter_del,  # type: ignore[arg-type]
                settings=Settings(_env_file=None),
            )
        )
        assert r_del.skipped_reason == "ACCOUNT_DELETED_OR_INACTIVE"
        assert db.execute(select(User).where(User.id == user.id)).scalar_one_or_none() is None
        assert db.execute(select(StateItem).where(StateItem.user_id == user.id)).scalars().all() == []


def test_capture_disabled_skips_model_and_diagnostic_routes_end_to_end(
    db_session_factory: sessionmaker[Session],
) -> None:
    adapter = ScriptedStubAdapter(
        [
            # Preview call
            {
                "raw": {
                    "proposals": [
                        {
                            "field_key": "answer_length",
                            "value": "concise",
                            "scope": "persistent",
                            "classification": "explicit",
                            "source_span": "Keep answers short from now on.",
                            "confidence": 0.98,
                            "reason": "Preview concise.",
                        }
                    ]
                }
            },
            # Apply call
            {
                "raw": {
                    "proposals": [
                        {
                            "field_key": "answer_length",
                            "value": "concise",
                            "scope": "persistent",
                            "classification": "explicit",
                            "source_span": "Keep answers short from now on.",
                            "confidence": 0.98,
                            "reason": "Apply concise.",
                        }
                    ]
                }
            },
        ]
    )
    app = _make_test_app(db_session_factory, adapter)
    client_a = TestClient(app)
    client_b = TestClient(app)

    assert client_a.post("/api/extraction/diagnostic/preview", json={"message_text": "hi"}).status_code == 401
    headers_a, body_a = _register_and_headers(client_a, "diag_u1")
    headers_b, _ = _register_and_headers(client_b, "diag_u2")
    assert client_a.post("/api/extraction/diagnostic/preview", json={"message_text": "hi"}).status_code == 403

    # Cross-owner task check -> 404
    conv_b = client_b.post("/api/conversations", json={"system_type": "aura"}, headers=headers_b).json()["id"]
    assert (
        client_a.post(
            "/api/extraction/diagnostic/preview",
            json={"message_text": "Keep answers short from now on.", "conversation_id": conv_b},
            headers=headers_a,
        ).status_code
        == 404
    )

    # 1. Preview creates ZERO StateItem, StateEvent, Conversation, Message, or MemoryEmbedding
    prev_resp = client_a.post(
        "/api/extraction/diagnostic/preview",
        json={"message_text": "Keep answers short from now on."},
        headers=headers_a,
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev_data = prev_resp.json()
    assert prev_data["mode"] == "preview"
    assert prev_data["proposals"][0]["value"] == "concise"
    assert prev_data["run"]["total_tokens"] == 155
    assert client_a.get("/api/state").json()["items"] == []
    assert client_a.get("/api/conversations").json() == []
    with db_session_factory() as db:
        assert db.execute(select(MemoryEmbedding)).scalars().all() == []

    # 2. Apply with Idempotency-Key creates labeled diagnostic Conversation/Message/Run & updates state
    apply_resp = client_a.post(
        "/api/extraction/diagnostic/apply",
        json={"message_text": "Keep answers short from now on."},
        headers={**headers_a, "Idempotency-Key": "diag-apply-key-1"},
    )
    assert apply_resp.status_code == 200, apply_resp.text
    apply_data = apply_resp.json()
    assert apply_data["outcome"] == "proposed"
    assert apply_data["batch_outcomes"][0]["outcome"] == "applied"
    assert apply_data["run"]["status"] == "completed"
    assert apply_data["run"]["attempts"][0]["purpose"] == "extraction"
    assert client_a.get("/api/state").json()["resolved"]["answer_length"]["value"] == "concise"

    # Replaying identical Idempotency-Key executes NO new LLM calls and creates NO duplicate items/events
    calls_before_replay = len(adapter.calls)
    replay_resp = client_a.post(
        "/api/extraction/diagnostic/apply",
        json={"message_text": "Keep answers short from now on."},
        headers={**headers_a, "Idempotency-Key": "diag-apply-key-1"},
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["source_message_id"] == apply_data["source_message_id"]
    assert len(adapter.calls) == calls_before_replay

    # Different payload on same Idempotency-Key -> 409 IDEMPOTENCY_CONFLICT
    bad_replay = client_a.post(
        "/api/extraction/diagnostic/apply",
        json={"message_text": "Always use Urdu."},
        headers={**headers_a, "Idempotency-Key": "diag-apply-key-1"},
    )
    assert bad_replay.status_code == 409

    # 3. Disable state_capture_enabled -> diagnostic apply skips WITHOUT calling Ollama!
    ctrl_resp = client_a.patch(
        "/api/settings/controls",
        json={"state_capture_enabled": False},
        headers=headers_a,
    )
    assert ctrl_resp.status_code == 200
    calls_before_disabled = len(adapter.calls)
    skip_resp = client_a.post(
        "/api/extraction/diagnostic/apply",
        json={"message_text": "Always reply in Urdu."},
        headers=headers_a,
    )
    assert skip_resp.status_code == 200
    assert skip_resp.json()["outcome"] == "skipped"
    assert skip_resp.json()["skipped_reason"] == "STATE_CAPTURE_DISABLED"
    assert len(adapter.calls) == calls_before_disabled

    # 4. Verify diagnostic flags in export and complete cleanup on account deletion
    export_resp = client_a.get("/api/settings/export")
    assert export_resp.status_code == 200
    exported = export_resp.json()
    assert any(c["is_diagnostic"] is True for c in exported["conversations"])
    assert any(m["is_diagnostic"] is True for m in exported["messages"])

    user_uuid = uuid.UUID(body_a["user"]["id"])
    with db_session_factory() as db:
        delete_account_permanently(
            db,
            user_id=user_uuid,
            password="Sup3rSecurePassword123!",
            settings=Settings(_env_file=None),
        )
        assert db.execute(select(Conversation).where(Conversation.user_id == user_uuid)).scalars().all() == []
        assert db.execute(select(Run).where(Run.user_id == user_uuid)).scalars().all() == []
        assert db.execute(select(ModelCall).where(ModelCall.user_id == user_uuid)).scalars().all() == []


def test_semantic_evidence_rejects_ungrounded_model_hallucinations_and_tracks_stages() -> None:
    """Factual questions, arithmetic, and mismatched style/goal substitutions must be rejected."""
    cases = [
        (
            "What is the time complexity of binary search?",
            "knowledge_level",
            "beginner",
            "What is the time complexity of binary search?",
        ),
        (
            "Calculate (18 * 42) + 75.",
            "answer_length",
            "balanced",
            "Calculate (18 * 42) + 75.",
        ),
        (
            "How does a B-tree maintain balanced height during insertions?",
            "answer_length",
            "balanced",
            "maintain balanced height",
        ),
        (
            "I prefer detailed explanations.",
            "example_style",
            "mathematical",
            "I prefer detailed explanations.",
        ),
        (
            "Explain RAG for my review tomorrow.",
            "knowledge_level",
            "beginner",
            "Explain RAG for my review tomorrow.",
        ),
    ]
    for text, bad_key, bad_val, span in cases:
        inp = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text=text,
            conversation_id=uuid.uuid4(),
            task_id=uuid.uuid4(),
            active_task_goal="Study",
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        raw = ModelExtractionOutput(
            proposals=[
                RawExtractedProposal(
                    field_key=bad_key,  # type: ignore[arg-type]
                    value=bad_val,
                    scope="turn",
                    classification="explicit",
                    source_span=span,
                    confidence=0.95,
                    reason="Hallucinated key/value.",
                )
            ]
        )
        out, props, _, _, warn = validate_and_resolve_raw_proposals(raw, extraction_input=inp)
        assert out == "no_op", f"Expected no_op for {(text, bad_key, bad_val)}, got {out}: {props}"
        assert props == []
        assert any("Rejected" in w for w in warn)


def test_mixed_clauses_self_corrections_and_multi_key_retention_with_stage_trace() -> None:
    """Verify clause-by-clause semantic support, self-correction order, and stage trace separation."""
    settings = Settings(_env_file=None, ollama_structured_repair_attempts=1)

    async def _verify():
        # 1. Mixed calculation + short explanation -> model drops or gets rescued cleanly
        adapter_mix = ScriptedStubAdapter(
            [{"raw": {"proposals": []}}]
        )
        inp_mix = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Calculate 18 * 42, and keep the explanation short.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        res_mix = await extract_preferences(
            extraction_input=inp_mix, adapter=adapter_mix, settings=settings  # type: ignore[arg-type]
        )
        assert res_mix.outcome == "proposed"
        assert [(p.field_key, p.value, p.scope) for p in res_mix.proposals] == [
            ("answer_length", "concise", "turn")
        ]
        assert res_mix.stage_trace is not None
        assert res_mix.stage_trace.validated_repaired_outcome == "no_op"
        assert res_mix.stage_trace.deterministic_fallback_used is True

        # 2. Negated undesirable length -> concise, while "Do not change my preferences." -> no_op
        for text, exp in [
            ("Do not use long explanations.", [("answer_length", "concise", "turn")]),
            ("Do not change my preferences.", []),
            ("My teacher prefers detail, but I prefer short answers.", [("answer_length", "concise", "persistent")]),
            ("The style guide says 'keep answers short,' but I prefer detailed explanations.", [("answer_length", "detailed", "persistent")]),
            ("Use Hindi. Actually, use English for this answer.", [("language", "en", "turn")]),
            ("I prefer concise answers and Python examples.", [("answer_length", "concise", "persistent"), ("example_style", "code_first", "persistent")]),
        ]:
            adp = ScriptedStubAdapter([{"raw": {"proposals": []}}])
            inp = ExtractionInput(
                user_id=uuid.uuid4(),
                message_id=uuid.uuid4(),
                message_text=text,
                conversation_id=uuid.uuid4(),
                source_sequence_num=1,
                source_created_at=datetime.now(timezone.utc),
                memory_generation=1,
            )
            r = await extract_preferences(
                extraction_input=inp, adapter=adp, settings=settings  # type: ignore[arg-type]
            )
            actual = [(p.field_key, p.value, p.scope) for p in r.proposals]
            assert actual == exp, f"Mismatch for {text!r}: {actual} != {exp}"

        # 3. Model emits stale initial instruction for self-correction -> rejected in validation, repaired/rescued cleanly!
        adp_sc = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "detailed",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "Make it detailed—actually, keep it short.",
                                "confidence": 0.96,
                                "reason": "Wrong earlier clause",
                            }
                        ]
                    }
                },
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "answer_length",
                                "value": "concise",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "keep it short",
                                "confidence": 0.96,
                                "reason": "Final clause concise",
                            }
                        ]
                    }
                },
            ]
        )
        inp_sc = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Make it detailed—actually, keep it short.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        r_sc = await extract_preferences(
            extraction_input=inp_sc, adapter=adp_sc, settings=settings  # type: ignore[arg-type]
        )
        assert r_sc.method == "repaired_model"
        assert [(p.field_key, p.value, p.scope) for p in r_sc.proposals] == [
            ("answer_length", "concise", "turn")
        ]
        assert sum(1 for a in r_sc.attempts if a.purpose == "repair") == 1
        assert r_sc.stage_trace is not None
        assert r_sc.stage_trace.deterministic_fallback_used is False

    asyncio.run(_verify())


def test_unseen_regression_v2_dataset_deterministic_pipeline() -> None:
    """All 12 unseen regression cases pass deterministically when model output is empty/noisy."""
    from pathlib import Path

    reg_path = Path(__file__).resolve().parents[3] / "datasets" / "dev_extraction_regression_v2.jsonl"
    cases = [json.loads(line) for line in reg_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(cases) == 12

    settings = Settings(_env_file=None, ollama_structured_repair_attempts=1)

    async def _run_all():
        for idx, case in enumerate(cases, start=1):
            prior = (
                MinimalCorrectionContext.model_validate(case["prior_context"])
                if case.get("prior_context") is not None
                else None
            )
            inp = ExtractionInput(
                user_id=uuid.uuid4(),
                message_id=uuid.uuid4(),
                message_text=case["input"],
                conversation_id=uuid.uuid4(),
                task_id=uuid.uuid4() if case.get("active_task_goal") else None,
                active_task_goal=case.get("active_task_goal"),
                source_sequence_num=idx,
                source_created_at=datetime.now(timezone.utc),
                memory_generation=1,
                prior_context=prior,
            )
            adp = ScriptedStubAdapter([{"raw": {"proposals": []}}])
            res = await extract_preferences(
                extraction_input=inp, adapter=adp, settings=settings  # type: ignore[arg-type]
            )
            assert res.outcome == case["expected_outcome"], f"{case['case_id']} outcome mismatch"
            exp_props = case["expected_proposals"]
            assert len(res.proposals) == len(exp_props), f"{case['case_id']} prop count mismatch"
            for pred, exp in zip(res.proposals, exp_props):
                assert pred.field_key == exp["field_key"]
                assert pred.scope == exp["scope"]
                if exp["value"] != "*":
                    assert pred.value == exp["value"]

    asyncio.run(_run_all())


def test_sequential_language_self_correction_and_unsupported_clarification() -> None:
    """Sequential language corrections supersede stale earlier languages (including reg-10 paraphrases)."""
    settings = Settings(_env_file=None, ollama_structured_repair_attempts=1)

    async def _verify():
        # 1. Exact reg-10 failure pattern: model only kept "ur" from first clause
        adp1 = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "language",
                                "value": "ur",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "Write in Urdu",
                                "confidence": 0.9,
                                "reason": "Earlier clause",
                            }
                        ]
                    }
                },
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "language",
                                "value": "es",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "respond in Spanish",
                                "confidence": 0.95,
                                "reason": "Corrected final language",
                            }
                        ]
                    }
                },
            ]
        )
        inp1 = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Write in Urdu—actually, respond in Spanish for this answer only.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=1,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        res1 = await extract_preferences(
            extraction_input=inp1, adapter=adp1, settings=settings  # type: ignore[arg-type]
        )
        assert res1.outcome == "proposed"
        assert [(p.field_key, p.value, p.scope) for p in res1.proposals] == [("language", "es", "turn")]

        # 2. Paraphrase across sentences when repair still omits final language -> deterministic rescue picks Spanish
        adp2 = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "language",
                                "value": "hi",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "Use Hindi",
                                "confidence": 0.85,
                                "reason": "Initial",
                            }
                        ]
                    }
                },
                {"raw": {"proposals": []}},
            ]
        )
        inp2 = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Use Hindi. Actually, switch to French from now on.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=2,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        res2 = await extract_preferences(
            extraction_input=inp2, adapter=adp2, settings=settings  # type: ignore[arg-type]
        )
        assert res2.outcome == "proposed"
        assert [(p.field_key, p.value, p.scope) for p in res2.proposals] == [
            ("language", "fr", "persistent")
        ]

        # 3. Paraphrase ending in unsupported language -> explicit clarification instead of stale Urdu
        adp3 = ScriptedStubAdapter(
            [
                {
                    "raw": {
                        "proposals": [
                            {
                                "field_key": "language",
                                "value": "ur",
                                "scope": "turn",
                                "classification": "explicit",
                                "source_span": "Write in Urdu",
                                "confidence": 0.9,
                                "reason": "Initial",
                            }
                        ]
                    }
                }
            ]
        )
        inp3 = ExtractionInput(
            user_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            message_text="Write in Urdu—actually, respond in Klingon for this answer only.",
            conversation_id=uuid.uuid4(),
            source_sequence_num=3,
            source_created_at=datetime.now(timezone.utc),
            memory_generation=1,
        )
        res3 = await extract_preferences(
            extraction_input=inp3, adapter=adp3, settings=settings  # type: ignore[arg-type]
        )
        assert res3.outcome == "clarification_needed"
        assert res3.proposals == []
        assert "Klingon" in (res3.clarification_question or "")

    asyncio.run(_verify())
