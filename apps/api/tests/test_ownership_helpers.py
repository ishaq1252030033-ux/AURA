"""Integration tests verifying centralized owner-scoped query helpers and memory eligibility guards."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.security import hash_password
from app.db.models import (
    CaseRun,
    Conversation,
    Document,
    DocumentChunk,
    EvaluationLabel,
    Experiment,
    Job,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    StateEvent,
    StateItem,
    Task,
    User,
)
from app.services.memory_eligibility import (
    evaluate_user_capture_eligibility,
    filter_eligible_memory_embeddings_query,
    is_message_eligible_for_state_extraction,
)
from app.services.ownership import (
    get_user_case_run_or_404,
    get_user_conversation_or_404,
    get_user_document_chunk_or_404,
    get_user_document_or_404,
    get_user_evaluation_label_or_404,
    get_user_experiment_or_404,
    get_user_job_or_404,
    get_user_message_or_404,
    get_user_model_call_or_404,
    get_user_run_or_404,
    get_user_state_event_or_404,
    get_user_state_item_or_404,
    get_user_task_or_404,
    list_conversation_messages,
    list_user_conversations,
    list_user_documents,
    list_user_experiments,
    list_user_state_items,
)


def _create_user(db: Session, username: str) -> User:
    settings = Settings(_env_file=None)
    user = User(
        username=username,
        email=None,
        password_hash=hash_password("CorrectHorse!BatteryStaple99", settings),
    )
    db.add(user)
    db.flush()
    return user


def test_ownership_helpers_enforce_owner_or_404(db_session_factory: sessionmaker[Session]) -> None:
    with db_session_factory() as db:
        owner_a = _create_user(db, "owner_alpha")
        owner_b = _create_user(db, "owner_bravo")

        conv = Conversation(user_id=owner_a.id, system_type="aura", title="Alpha chat")
        db.add(conv)
        db.flush()

        task = Task(user_id=owner_a.id, conversation_id=conv.id, goal="Explain pgvector")
        db.add(task)
        db.flush()

        run = Run(
            user_id=owner_a.id,
            system_type="aura",
            conversation_id=conv.id,
            task_id=task.id,
            status="completed",
            model_name="qwen2.5:1.5b",
            generation_config={"temperature": 0.2},
            prompt_bundle_version="v1.0.0",
        )
        db.add(run)
        db.flush()

        model_call = ModelCall(
            user_id=owner_a.id,
            run_id=run.id,
            purpose="respond",
            attempt_number=1,
            model_name="qwen2.5:1.5b",
            status="completed",
        )
        message = Message(
            user_id=owner_a.id,
            conversation_id=conv.id,
            run_id=run.id,
            role="user",
            content="Give concise bullet answers.",
            sequence_num=1,
        )
        db.add_all([model_call, message])
        db.flush()

        state_item = StateItem(
            user_id=owner_a.id,
            field_key="answer_length",
            value_json="concise",
            scope="persistent",
            conversation_id=conv.id,
            origin="explicit",
            source_message_id=message.id,
        )
        db.add(state_item)
        db.flush()

        state_event = StateEvent(
            user_id=owner_a.id,
            state_item_id=state_item.id,
            old_value_json=None,
            new_value_json="concise",
            operation="create",
            reason="Explicit user preference",
            source="explicit",
            run_id=run.id,
        )
        document = Document(
            user_id=owner_a.id,
            filename="notes.txt",
            mime_type="text/plain",
            storage_uri="uploads/test/notes.txt",
            size_bytes=42,
            content_hash="a" * 64,
            status="ready",
        )
        db.add_all([state_event, document])
        db.flush()

        chunk = DocumentChunk(
            user_id=owner_a.id,
            document_id=document.id,
            chunk_index=0,
            chunk_text="Chunk content",
        )
        experiment = Experiment(
            user_id=owner_a.id,
            name="Baseline Compare",
            config_hash="b" * 64,
            dataset_version="v1.0.0",
            dataset_hash="c" * 64,
            prompt_bundle_version="v1.0.0",
            model_name="qwen2.5:1.5b",
            generation_config={"temperature": 0.2},
            systems_config={"systems": ["aura", "s1"]},
        )
        job = Job(
            user_id=owner_a.id,
            job_type="document_index",
            payload_json={"doc": str(document.id)},
        )
        db.add_all([chunk, experiment, job])
        db.flush()

        case_run = CaseRun(
            user_id=owner_a.id,
            experiment_id=experiment.id,
            system_type="aura",
            case_id="case_01",
            repetition=1,
            turn_number=1,
            run_id=None,
            status="completed",
        )
        db.add(case_run)
        db.flush()

        eval_label = EvaluationLabel(
            user_id=owner_a.id,
            experiment_id=experiment.id,
            case_run_id=case_run.id,
            case_id="case_01",
            turn_number=1,
            metric_name="style_adherence",
            expected_value_json={"concise": True},
            reviewer_ref="researcher",
        )
        db.add(eval_label)
        db.commit()

        # Owner succeeds across every helper
        assert len(list_user_conversations(db, user_id=owner_a.id)) == 1
        assert get_user_conversation_or_404(db, conversation_id=conv.id, user_id=owner_a.id).id == conv.id
        assert len(list_conversation_messages(db, conversation_id=conv.id, user_id=owner_a.id)) == 1
        assert get_user_message_or_404(db, message_id=message.id, user_id=owner_a.id).id == message.id
        assert get_user_task_or_404(db, task_id=task.id, user_id=owner_a.id).id == task.id
        assert len(list_user_state_items(db, user_id=owner_a.id)) == 1
        assert get_user_state_item_or_404(db, state_item_id=state_item.id, user_id=owner_a.id).id == state_item.id
        assert get_user_state_event_or_404(db, state_event_id=state_event.id, user_id=owner_a.id).id == state_event.id
        assert len(list_user_documents(db, user_id=owner_a.id)) == 1
        assert get_user_document_or_404(db, document_id=document.id, user_id=owner_a.id).id == document.id
        assert get_user_document_chunk_or_404(db, chunk_id=chunk.id, user_id=owner_a.id).id == chunk.id
        assert get_user_run_or_404(db, run_id=run.id, user_id=owner_a.id).id == run.id
        assert get_user_model_call_or_404(db, model_call_id=model_call.id, user_id=owner_a.id).id == model_call.id
        assert get_user_job_or_404(db, job_id=job.id, user_id=owner_a.id).id == job.id
        assert len(list_user_experiments(db, user_id=owner_a.id)) == 1
        assert get_user_experiment_or_404(db, experiment_id=experiment.id, user_id=owner_a.id).id == experiment.id
        assert get_user_case_run_or_404(db, case_run_id=case_run.id, user_id=owner_a.id).id == case_run.id
        assert get_user_evaluation_label_or_404(db, label_id=eval_label.id, user_id=owner_a.id).id == eval_label.id

        # User B receives empty lists and 404 on every single lookup
        assert list_user_conversations(db, user_id=owner_b.id) == []
        assert list_user_state_items(db, user_id=owner_b.id) == []
        assert list_user_documents(db, user_id=owner_b.id) == []
        assert list_user_experiments(db, user_id=owner_b.id) == []

        cross_owner_calls = [
            lambda: get_user_conversation_or_404(db, conversation_id=conv.id, user_id=owner_b.id),
            lambda: list_conversation_messages(db, conversation_id=conv.id, user_id=owner_b.id),
            lambda: get_user_message_or_404(db, message_id=message.id, user_id=owner_b.id),
            lambda: get_user_task_or_404(db, task_id=task.id, user_id=owner_b.id),
            lambda: get_user_state_item_or_404(db, state_item_id=state_item.id, user_id=owner_b.id),
            lambda: get_user_state_event_or_404(db, state_event_id=state_event.id, user_id=owner_b.id),
            lambda: get_user_document_or_404(db, document_id=document.id, user_id=owner_b.id),
            lambda: get_user_document_chunk_or_404(db, chunk_id=chunk.id, user_id=owner_b.id),
            lambda: get_user_run_or_404(db, run_id=run.id, user_id=owner_b.id),
            lambda: get_user_model_call_or_404(db, model_call_id=model_call.id, user_id=owner_b.id),
            lambda: get_user_job_or_404(db, job_id=job.id, user_id=owner_b.id),
            lambda: get_user_experiment_or_404(db, experiment_id=experiment.id, user_id=owner_b.id),
            lambda: get_user_case_run_or_404(db, case_run_id=case_run.id, user_id=owner_b.id),
            lambda: get_user_evaluation_label_or_404(db, label_id=eval_label.id, user_id=owner_b.id),
            lambda: get_user_conversation_or_404(db, conversation_id=uuid.uuid4(), user_id=owner_a.id),
        ]
        for call in cross_owner_calls:
            with pytest.raises(ApiError) as exc_info:
                call()
            assert exc_info.value.status_code == 404
            assert exc_info.value.code == "RESOURCE_NOT_FOUND"


def test_memory_eligibility_respects_controls_and_clear_cutoff(
    db_session_factory: sessionmaker[Session],
) -> None:
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        user = _create_user(db, "policy_user")
        conv = Conversation(user_id=user.id, system_type="s3", title="Memory test")
        db.add(conv)
        db.flush()

        old_msg = Message(
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="Old pre-clear message",
            sequence_num=1,
            state_extraction_eligible=False,
            created_at=now - timedelta(minutes=10),
        )
        new_msg = Message(
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="Post-clear message",
            sequence_num=2,
            state_extraction_eligible=True,
            created_at=now + timedelta(minutes=1),
        )
        db.add_all([old_msg, new_msg])
        db.flush()

        vec = [0.01] * 384
        old_mem = MemoryEmbedding(
            user_id=user.id,
            source_message_id=old_msg.id,
            system_type="s3",
            conversation_id=conv.id,
            embedding=vec,
            embedding_model="all-MiniLM-L6-v2",
            is_eligible=True,
            created_at=now - timedelta(minutes=5),
        )
        new_mem = MemoryEmbedding(
            user_id=user.id,
            source_message_id=new_msg.id,
            system_type="s3",
            conversation_id=conv.id,
            embedding=vec,
            embedding_model="all-MiniLM-L6-v2",
            is_eligible=True,
            created_at=now + timedelta(minutes=2),
        )
        db.add_all([old_mem, new_mem])
        user.preferences_cleared_at = now
        db.commit()

        assert evaluate_user_capture_eligibility(user).can_extract_persistent_state is True
        assert is_message_eligible_for_state_extraction(user, old_msg) is False
        assert is_message_eligible_for_state_extraction(user, new_msg) is True

        user.state_capture_enabled = False
        assert evaluate_user_capture_eligibility(user).can_extract_persistent_state is False
        assert is_message_eligible_for_state_extraction(user, new_msg) is False
        assert evaluate_user_capture_eligibility(user).can_write_memory_embedding is True

        user.state_capture_enabled = True
        user.memory_retention_enabled = False
        eligibility = evaluate_user_capture_eligibility(user)
        assert eligibility.can_extract_persistent_state is False
        assert eligibility.can_write_memory_embedding is False
        assert eligibility.can_read_memory_embeddings is False

        user.memory_retention_enabled = True
        from sqlalchemy import select

        stmt = filter_eligible_memory_embeddings_query(select(MemoryEmbedding), user)
        rows = list(db.execute(stmt).scalars())
        assert [row.id for row in rows] == [new_mem.id]
