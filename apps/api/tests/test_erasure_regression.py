"""Focused Module 4 Step 1 regression tests for Clear saved preferences & memory eligibility."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import (
    Conversation,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    StateEvent,
    StateItem,
    User,
)
from app.services.account_controls import clear_saved_preferences
from app.services.memory_eligibility import (
    filter_eligible_messages_for_memory_query,
    is_message_eligible_for_state_extraction,
)


def test_clear_saved_preferences_scrubs_plan_and_tool_records_and_blocks_reextraction(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Clear saved preferences erases copied preferences in snapshots, plans, and tool records
    while keeping chat transcripts, S4 fixed profile, and blocking transcript re-extraction."""
    settings = Settings(_env_file=None)
    now = datetime.now(timezone.utc)

    with db_session_factory() as db:
        user = User(
            username="erasure_regression_user",
            email=None,
            password_hash=hash_password("ErasureRegression!99", settings),
            s4_profile_json={"answer_length": "concise", "language": "Urdu"},
        )
        db.add(user)
        db.flush()

        conv = Conversation(user_id=user.id, system_type="aura", title="Preference history")
        db.add(conv)
        db.flush()

        run = Run(
            user_id=user.id,
            system_type="aura",
            conversation_id=conv.id,
            status="completed",
            effective_state_snapshot={"answer_length": "concise", "language": "Urdu"},
            plan_record={
                "prompt_version": "plan-v1.0",
                "target_style": {"answer_length": "concise", "language": "Urdu"},
                "rationale": "Honoring persistent language=Urdu preference.",
            },
            tool_results=[
                {
                    "tool": "document_rag",
                    "query_context": {"language": "Urdu", "knowledge_level": "expert"},
                    "status": "ok",
                }
            ],
            model_name="qwen2.5:1.5b",
            generation_config={"temperature": 0.2},
            prompt_bundle_version="v1.0.0",
            prompt_tokens=30,
            completion_tokens=20,
            total_tokens=50,
            latency_ms=120,
        )
        db.add(run)
        db.flush()

        mc = ModelCall(
            user_id=user.id,
            run_id=run.id,
            purpose="planning",
            attempt_number=1,
            model_name="qwen2.5:1.5b",
            status="completed",
            prompt_tokens=30,
            completion_tokens=20,
            total_tokens=50,
            latency_ms=110,
            accounting_complete=True,
            token_source="measured",
        )
        old_msg = Message(
            user_id=user.id,
            conversation_id=conv.id,
            run_id=run.id,
            role="user",
            content="Please always respond concisely in Urdu.",
            sequence_num=1,
            created_at=now - timedelta(minutes=5),
        )
        db.add_all([mc, old_msg])
        db.flush()

        si = StateItem(
            user_id=user.id,
            field_key="language",
            value_json="Urdu",
            scope="persistent",
            conversation_id=conv.id,
            origin="explicit",
            source_message_id=old_msg.id,
        )
        db.add(si)
        db.flush()

        se = StateEvent(
            user_id=user.id,
            state_item_id=si.id,
            old_value_json=None,
            new_value_json="Urdu",
            operation="create",
            reason="Explicit directive",
            source="explicit",
            run_id=run.id,
        )
        mem = MemoryEmbedding(
            user_id=user.id,
            source_message_id=old_msg.id,
            system_type="aura",
            conversation_id=conv.id,
            embedding=[0.01] * 384,
            embedding_model="all-MiniLM-L6-v2",
            created_at=now - timedelta(minutes=4),
        )
        db.add_all([se, mem])
        db.commit()
        user_id = user.id
        run_id = run.id
        conv_id = conv.id

        summary = clear_saved_preferences(db, user_id=user_id, now=now)
        assert summary.state_items_deleted == 1
        assert summary.state_events_deleted == 1
        assert summary.memory_embeddings_deleted == 1
        assert summary.messages_marked_ineligible == 1
        assert summary.run_snapshots_cleared == 1
        assert summary.memory_generation == 2

        # Run preference-bearing fields are all cleared, while telemetry, transcript & S4 profile stay
        cleaned_run = db.execute(select(Run).where(Run.id == run_id)).scalar_one()
        assert cleaned_run.effective_state_snapshot is None
        assert cleaned_run.plan_record is None
        assert cleaned_run.tool_results is None
        assert cleaned_run.total_tokens == 50

        refreshed_user = db.execute(select(User).where(User.id == user_id)).scalar_one()
        assert refreshed_user.s4_profile_json == {"answer_length": "concise", "language": "Urdu"}

        preserved_msg = db.execute(
            select(Message).where(Message.conversation_id == conv_id)
        ).scalar_one()
        assert preserved_msg.content == "Please always respond concisely in Urdu."
        assert preserved_msg.state_extraction_eligible is False
        assert is_message_eligible_for_state_extraction(refreshed_user, preserved_msg) is False

        # Future memory service queries filter out cleared historical transcripts
        eligible_msgs = list(
            db.execute(
                filter_eligible_messages_for_memory_query(select(Message), refreshed_user)
            ).scalars()
        )
        assert eligible_msgs == []

        # New message added strictly after clear timestamp IS eligible
        later_msg = Message(
            user_id=user_id,
            conversation_id=conv_id,
            role="user",
            content="Now switch to detailed English examples.",
            sequence_num=2,
            state_extraction_eligible=True,
            created_at=now + timedelta(seconds=10),
        )
        db.add(later_msg)
        db.commit()

        assert is_message_eligible_for_state_extraction(refreshed_user, later_msg) is True
        eligible_after = list(
            db.execute(
                filter_eligible_messages_for_memory_query(select(Message), refreshed_user)
            ).scalars()
        )
        assert [m.id for m in eligible_after] == [later_msg.id]
