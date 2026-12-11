"""Strict per-(experiment, system, case, repetition) isolation, setup actions, and cleanup (Module 12)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.baselines.s4_profile import snapshot_s4_profile_for_user
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.coordination import acquire_user_state_lock
from app.db.models import (
    AuthRateLimit,
    CaseRun,
    Conversation,
    Document,
    DocumentChunk,
    EvaluationLabel,
    IdempotencyRecord,
    InferenceLease,
    Job,
    MemoryEmbedding,
    Message,
    ModelCall,
    Run,
    RunEvent,
    Session as AuthSession,
    StateEvent,
    StateItem,
    StateKeyBarrier,
    Task,
    User,
)
from app.evaluation.ablations import AURA_VARIANT_SYSTEMS
from app.evaluation.dataset_contract import DocumentFixture, EvaluationCase, TurnLifecycleAction
from app.retrieval.chunking import ChunkingPolicy, chunk_document_units, parse_text_sections
from app.retrieval.embeddings import SentenceTransformerEmbeddingService
from app.retrieval.memory import index_message_for_memory
from app.services.account_controls import clear_saved_preferences
from app.services.document_storage import build_storage_path, unlink_file_or_record_cleanup, write_upload_atomic
from app.services.state_manager import (
    StateUpdateCandidate,
    apply_state_update_batch,
    create_or_update_manual_preference,
    end_task,
    forget_preference,
    get_active_task_for_conversation,
    start_task,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_eval_principal_username(
    *,
    experiment_id: uuid.UUID,
    system_type: str,
    case_id: str,
    repetition: int,
) -> str:
    """Generate a collision-free deterministic non-login principal username (<=64 chars)."""
    exp_part = str(experiment_id).replace("-", "")[:10]
    scope_digest = hashlib.sha256(
        f"{experiment_id}:{system_type}:{case_id}:{repetition}".encode("utf-8")
    ).hexdigest()[:12]
    safe_case = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in case_id.lower())[:20]
    return f"__eval_{exp_part}_{scope_digest}_{safe_case}_r{repetition}"[:64]


def provision_isolated_case_environment(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
    case: EvaluationCase,
    system_type: str,
    repetition: int,
    fixtures: dict[str, DocumentFixture],
    embedding_service: SentenceTransformerEmbeddingService,
    settings: Settings,
) -> tuple[User, Conversation, dict[str, uuid.UUID], dict[str, str]]:
    """Provision a strictly isolated non-login principal, conversation, state/profile, and documents.

    Returns:
      `(principal_user, conversation, fixture_to_doc_id, short_doc_prefix_to_fixture_id)`
    """
    scope_tag = f"{experiment_id}:{system_type}:{case.case_id}:r{repetition}"[:128]
    username = build_eval_principal_username(
        experiment_id=experiment_id,
        system_type=system_type,
        case_id=case.case_id,
        repetition=repetition,
    )

    principal = db.execute(
        select(User).where(User.username == username)
    ).scalar_one_or_none()
    created_new = False
    if principal is None:
        s4_initial = (
            case.initial_conditions.s4_initial_profile.normalized_dict()
            if (system_type == "s4" and case.initial_conditions.s4_initial_profile is not None)
            else None
        )
        principal = User(
            email=None,
            username=username,
            # Unusable password prefix guarantees authentication always rejects login even if attempted
            password_hash=f"!eval-disabled${secrets.token_hex(24)}",
            is_active=True,
            state_capture_enabled=True,
            memory_retention_enabled=True,
            s4_profile_json=s4_initial,
            is_evaluation_principal=True,
            experiment_owner_id=owner_user_id,
            evaluation_scope=scope_tag,
        )
        db.add(principal)
        db.flush()
        created_new = True

    acquire_user_state_lock(db, principal.id)

    conv = db.execute(
        select(Conversation).where(
            Conversation.user_id == principal.id,
            Conversation.system_type == system_type,
        )
    ).scalar_one_or_none()
    if conv is None:
        s4_snapshot = None
        s4_hash = None
        if system_type == "s4":
            s4_snapshot, s4_hash = snapshot_s4_profile_for_user(principal, settings=settings)
        conv = Conversation(
            user_id=principal.id,
            system_type=system_type,
            title=f"{case.case_id} (r{repetition})",
            is_diagnostic=False,
            s4_profile_snapshot=s4_snapshot,
            s4_profile_version_hash=s4_hash,
        )
        db.add(conv)
        db.flush()

    # Seed AURA initial structured preferences strictly for AURA and AURA ablation variants
    if created_new and system_type in AURA_VARIANT_SYSTEMS and case.initial_conditions.aura_initial_state:
        candidates = [
            StateUpdateCandidate(
                field_key=entry.field_key,
                value=entry.value,
                scope=entry.scope,
                origin=entry.origin,
                conversation_id=conv.id if entry.scope != "persistent" else None,
                confidence=entry.confidence,
                reason="Initial evaluation case preference condition.",
            )
            for entry in case.initial_conditions.aura_initial_state
        ]
        apply_state_update_batch(
            db,
            user_id=principal.id,
            candidates=candidates,
            request_id=f"eval-init:{scope_tag}",
        )

    # Seed shared setup messages chronologically prior to Turn 1 when declared
    existing_msgs = list(
        db.execute(
            select(Message).where(Message.conversation_id == conv.id, Message.user_id == principal.id)
        ).scalars()
    )
    if not existing_msgs and case.initial_conditions.shared_setup_messages:
        for seq_idx, setup_msg in enumerate(case.initial_conditions.shared_setup_messages, start=1):
            m_row = Message(
                user_id=principal.id,
                conversation_id=conv.id,
                run_id=None,
                role=setup_msg.role,
                content=setup_msg.content,
                sequence_num=seq_idx,
                status="completed",
                state_extraction_eligible=False,
                is_diagnostic=False,
            )
            db.add(m_row)
            db.flush()

    # Provision only model-visible fixture documents (zero expected answers / annotation notes)
    fixture_to_doc: dict[str, uuid.UUID] = {}
    prefix_to_fixture: dict[str, str] = {}

    existing_docs = {
        (doc.metadata_json or {}).get("fixture_id"): doc
        for doc in db.execute(
            select(Document).where(Document.user_id == principal.id, Document.deleted_at.is_(None))
        ).scalars()
        if (doc.metadata_json or {}).get("fixture_id")
    }

    policy = ChunkingPolicy.from_settings(settings)
    meta = embedding_service.metadata

    for fixture_id in case.initial_conditions.available_fixture_ids:
        fx = fixtures[fixture_id]
        existing_doc = existing_docs.get(fixture_id)
        if existing_doc is not None:
            fixture_to_doc[fixture_id] = existing_doc.id
            prefix_to_fixture[str(existing_doc.id).split("-")[0]] = fixture_id
            continue

        doc_id = uuid.uuid4()
        ext = ".md" if fx.mime_type == "text/markdown" else ".txt"
        target_path = build_storage_path(
            settings=settings,
            user_id=principal.id,
            document_id=doc_id,
            extension=ext,
        )
        raw_bytes = fx.content.encode("utf-8")
        write_upload_atomic(target_path, raw_bytes)

        units = parse_text_sections(fx.content, is_markdown=(ext == ".md"))
        chunks = chunk_document_units(
            owner_scope_id=doc_id,
            version_tag="v1",
            units=units,
            embedding_service=embedding_service,
            policy=policy,
        )
        vectors: list[list[float]] = []
        batch_size = settings.embedding_batch_size
        for i in range(0, len(chunks), batch_size):
            vectors.extend(
                embedding_service.encode_texts_sync([c.chunk_text for c in chunks[i : i + batch_size]])
            )

        doc_row = Document(
            id=doc_id,
            user_id=principal.id,
            filename=fx.filename,
            mime_type=fx.mime_type,
            storage_uri=str(target_path),
            size_bytes=len(raw_bytes),
            content_hash=fx.content_sha256(),
            status="ready",
            active_version=1,
            target_version=1,
            chunking_version=policy.chunking_version,
            embedding_model=meta.model_name,
            embedding_revision=meta.revision,
            metadata_json={
                "fixture_id": fx.fixture_id,
                "title": fx.title,
                "source_type": "evaluation_fixture",
            },
        )
        db.add(doc_row)
        db.flush()

        for ch, vec in zip(chunks, vectors, strict=True):
            db.add(
                DocumentChunk(
                    id=ch.chunk_id,
                    user_id=principal.id,
                    document_id=doc_id,
                    ingestion_version=1,
                    chunk_index=ch.chunk_index,
                    chunk_text=ch.chunk_text,
                    page_number=ch.page_number,
                    section_title=ch.section_title,
                    token_count=ch.token_count,
                    char_start=ch.char_start,
                    char_end=ch.char_end,
                    chunking_version=ch.chunking_version,
                    metadata_json=ch.metadata,
                    embedding=vec,
                    embedding_model=meta.model_name,
                    embedding_revision=meta.revision,
                )
            )
        fixture_to_doc[fixture_id] = doc_id
        prefix_to_fixture[str(doc_id).split("-")[0]] = fixture_id

    db.commit()
    db.refresh(principal)
    db.refresh(conv)
    return principal, conv, fixture_to_doc, prefix_to_fixture


async def index_setup_messages_if_needed(
    db: Session,
    *,
    principal: User,
    conv: Conversation,
    system_type: str,
    embedding_service: SentenceTransformerEmbeddingService,
    settings: Settings,
) -> None:
    """Index seeded shared_setup_messages for memory-retrieving systems (AURA variants and S3)."""
    if system_type not in AURA_VARIANT_SYSTEMS and system_type != "s3":
        return
    msgs = list(
        db.execute(
            select(Message)
            .where(Message.user_id == principal.id, Message.conversation_id == conv.id)
            .order_by(Message.sequence_num.asc())
        ).scalars()
    )
    for msg in msgs:
        existing = db.execute(
            select(MemoryEmbedding.id).where(MemoryEmbedding.source_message_id == msg.id).limit(1)
        ).first()
        if existing is None:
            await index_message_for_memory(
                db,
                user=principal,
                conversation=conv,
                message=msg,
                settings=settings,
                embedding_service=embedding_service,
                allow_diagnostic=False,
            )


def apply_turn_setup_actions(
    db: Session,
    *,
    principal: User,
    conv: Conversation,
    system_type: str,
    actions: list[TurnLifecycleAction],
    turn_number: int,
) -> Task | None:
    """Execute declared pre-turn lifecycle actions on AURA via Module 5 services only."""
    if not actions:
        if system_type in AURA_VARIANT_SYSTEMS:
            return get_active_task_for_conversation(
                db, user_id=principal.id, conversation_id=conv.id
            )
        return None

    # Baselines have no task/preference lifecycle state
    if system_type != "aura":
        return None

    active_task = get_active_task_for_conversation(db, user_id=principal.id, conversation_id=conv.id)
    for idx, act in enumerate(actions):
        req_id = f"eval-setup:{conv.id}:t{turn_number}:{idx}"
        if act.action_type == "start_task":
            active_task = start_task(
                db,
                user_id=principal.id,
                conversation_id=conv.id,
                goal=act.task_goal or "Evaluation task",
                request_id=req_id,
            )
        elif act.action_type == "end_task":
            if active_task is not None:
                end_task(
                    db,
                    user_id=principal.id,
                    task_id=active_task.id,
                    next_status="completed",
                    request_id=req_id,
                )
                active_task = None
        elif act.action_type == "manual_preference_edit":
            assert act.field_key is not None and act.value is not None and act.scope is not None
            create_or_update_manual_preference(
                db,
                user_id=principal.id,
                field_key=act.field_key,
                value=act.value,
                scope=act.scope,
                conversation_id=conv.id if act.scope != "persistent" else None,
                task_id=active_task.id if (act.scope == "task" and active_task is not None) else None,
                change_reason="Evaluation turn setup action: manual preference edit.",
                request_id=req_id,
            )
        elif act.action_type == "forget_preference":
            assert act.field_key is not None
            forget_preference(
                db,
                user_id=principal.id,
                field_key=act.field_key,
                request_id=req_id,
            )
        elif act.action_type == "clear_preferences":
            clear_saved_preferences(db, user_id=principal.id)

    return get_active_task_for_conversation(db, user_id=principal.id, conversation_id=conv.id)


def expected_eval_scope(
    *,
    experiment_id: uuid.UUID,
    system_type: str,
    case_id: str,
    repetition: int,
) -> str:
    """Canonical evaluation_scope identifier matching DB trigger `fn_case_runs_verify_principal_scope`."""
    return f"{experiment_id}:{system_type}:{case_id}:r{repetition}"[:128]


def bind_validated_case_run_execution(
    db: Session,
    *,
    case_run: CaseRun,
    principal: User,
    conversation: Conversation,
    run: Run | None = None,
) -> None:
    """Centralized transactional guard verifying CaseRun -> Principal -> Owner -> Conversation -> Run links."""
    scope_expected = expected_eval_scope(
        experiment_id=case_run.experiment_id,
        system_type=case_run.system_type,
        case_id=case_run.case_id,
        repetition=case_run.repetition,
    )
    if (
        not principal.is_evaluation_principal
        or principal.experiment_owner_id != case_run.user_id
        or principal.evaluation_scope != scope_expected
    ):
        raise ApiError(
            status_code=409,
            code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
            message="CaseRun principal does not belong to this experiment owner and scope.",
        )
    if conversation.user_id != principal.id or conversation.system_type != case_run.system_type:
        raise ApiError(
            status_code=409,
            code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
            message="CaseRun conversation does not match its isolated principal and system.",
        )
    if run is not None:
        if (
            run.user_id != principal.id
            or run.conversation_id != conversation.id
            or run.system_type != case_run.system_type
        ):
            raise ApiError(
                status_code=409,
                code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
                message="CaseRun cannot reference a Run outside its assigned principal and conversation.",
            )
    db.flush()


def verify_case_runs_ownership(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    experiment_id: uuid.UUID,
    case_runs: list[CaseRun],
) -> None:
    """Verify read-path integrity across CaseRun -> Principal -> Conversation -> Run before export/listing."""
    principal_ids = {cr.eval_principal_user_id for cr in case_runs if cr.eval_principal_user_id is not None}
    conv_ids = {cr.conversation_id for cr in case_runs if cr.conversation_id is not None}
    run_ids = {cr.run_id for cr in case_runs if cr.run_id is not None}

    principals_by_id = (
        {
            u.id: u
            for u in db.execute(select(User).where(User.id.in_(principal_ids))).scalars()
        }
        if principal_ids
        else {}
    )
    convs_by_id = (
        {
            c.id: c
            for c in db.execute(select(Conversation).where(Conversation.id.in_(conv_ids))).scalars()
        }
        if conv_ids
        else {}
    )
    runs_by_id = (
        {r.id: r for r in db.execute(select(Run).where(Run.id.in_(run_ids))).scalars()}
        if run_ids
        else {}
    )

    for cr in case_runs:
        if cr.experiment_id != experiment_id or cr.user_id != owner_user_id:
            raise ApiError(
                status_code=409,
                code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
                message="CaseRun owner mismatch detected during read.",
            )
        if cr.eval_principal_user_id is not None:
            p = principals_by_id.get(cr.eval_principal_user_id)
            exp_scope = expected_eval_scope(
                experiment_id=cr.experiment_id,
                system_type=cr.system_type,
                case_id=cr.case_id,
                repetition=cr.repetition,
            )
            if (
                p is None
                or not p.is_evaluation_principal
                or p.experiment_owner_id != owner_user_id
                or p.evaluation_scope != exp_scope
            ):
                raise ApiError(
                    status_code=409,
                    code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
                    message="CaseRun principal scope verification failed on read.",
                )
        if cr.conversation_id is not None:
            c = convs_by_id.get(cr.conversation_id)
            if c is None or c.user_id != cr.eval_principal_user_id or c.system_type != cr.system_type:
                raise ApiError(
                    status_code=409,
                    code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
                    message="CaseRun conversation ownership verification failed on read.",
                )
        if cr.run_id is not None:
            r = runs_by_id.get(cr.run_id)
            if (
                r is None
                or r.user_id != cr.eval_principal_user_id
                or r.conversation_id != cr.conversation_id
                or r.system_type != cr.system_type
            ):
                raise ApiError(
                    status_code=409,
                    code="EXPERIMENT_OWNERSHIP_INTEGRITY_ERROR",
                    message="CaseRun run ownership verification failed on read.",
                )


def purge_evaluation_principal(
    db: Session,
    *,
    principal_id: uuid.UUID,
    settings: Settings,
) -> list[tuple[uuid.UUID, str]]:
    """Delete all rows belonging to a single non-login evaluation principal cleanly."""
    owned_files = list(
        db.execute(
            select(Document.id, Document.storage_uri).where(Document.user_id == principal_id)
        ).all()
    )
    db.execute(
        update(CaseRun)
        .where(CaseRun.eval_principal_user_id == principal_id)
        .values(run_id=None, conversation_id=None, eval_principal_user_id=None)
    )
    db.execute(delete(EvaluationLabel).where(EvaluationLabel.user_id == principal_id))
    db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.user_id == principal_id))
    db.execute(delete(StateEvent).where(StateEvent.user_id == principal_id))
    db.execute(delete(StateKeyBarrier).where(StateKeyBarrier.user_id == principal_id))
    db.execute(update(StateItem).where(StateItem.user_id == principal_id).values(superseded_by_id=None))
    db.execute(delete(StateItem).where(StateItem.user_id == principal_id))
    db.execute(delete(Message).where(Message.user_id == principal_id))
    db.execute(delete(RunEvent).where(RunEvent.user_id == principal_id))
    db.execute(delete(ModelCall).where(ModelCall.user_id == principal_id))
    db.execute(delete(Job).where(Job.user_id == principal_id))
    db.execute(delete(Run).where(Run.user_id == principal_id))
    db.execute(delete(Task).where(Task.user_id == principal_id))
    db.execute(delete(Conversation).where(Conversation.user_id == principal_id))
    db.execute(delete(DocumentChunk).where(DocumentChunk.user_id == principal_id))
    db.execute(delete(Document).where(Document.user_id == principal_id))
    db.execute(delete(InferenceLease).where(InferenceLease.user_id == principal_id))
    db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.user_id == principal_id))
    db.execute(delete(AuthSession).where(AuthSession.user_id == principal_id))
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.bucket_key == f"eval:{principal_id}"))
    db.execute(delete(User).where(User.id == principal_id))
    return owned_files


def cleanup_owner_evaluation_principals(
    db: Session,
    *,
    owner_user_id: uuid.UUID,
    settings: Settings,
) -> list[tuple[uuid.UUID, str]]:
    """Remove all non-login evaluation principals scoped to `owner_user_id`."""
    principal_ids = list(
        db.execute(
            select(User.id).where(
                User.is_evaluation_principal.is_(True),
                User.experiment_owner_id == owner_user_id,
            )
        ).scalars()
    )
    collected_files: list[tuple[uuid.UUID, str]] = []
    for pid in principal_ids:
        collected_files.extend(purge_evaluation_principal(db, principal_id=pid, settings=settings))
    return collected_files


def unlink_purged_principal_files(
    db: Session,
    *,
    owned_files: list[tuple[uuid.UUID, str]],
    principal_ids: set[uuid.UUID] | None = None,
    settings: Settings,
) -> None:
    """Clean physical fixture files after transaction commit, recording storage cleanup retries on lock."""
    had_cleanup = False
    for doc_id, storage_uri in owned_files:
        ok, _ = unlink_file_or_record_cleanup(
            db,
            storage_uri=storage_uri,
            user_id=None,
            document_id=doc_id,
            settings=settings,
        )
        if not ok:
            had_cleanup = True
    if had_cleanup:
        db.commit()
    if principal_ids:
        root = settings.resolved_document_storage_root
        for pid in principal_ids:
            try:
                pdir = root / str(pid)
                if pdir.is_dir() and not any(pdir.iterdir()):
                    pdir.rmdir()
            except OSError:
                pass
