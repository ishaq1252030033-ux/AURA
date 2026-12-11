"""Targeted Module 9 regression tests for canonical RAG citations and failure taxonomy across AURA & S1-S4."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.models import DocumentChunk, ModelCall, Run
from app.db.session import get_db
from app.main import create_app
from app.models.ollama_adapter import (
    FrozenGenerationConfig,
    OllamaCallTelemetry,
    OllamaStreamEvent,
    OllamaStructuredOutputError,
    OllamaTextResult,
    StructuredOutputResult,
)
from app.retrieval.config import make_chunk_source_id
from app.worker.document_worker import process_next_job_once

ALL_SYSTEMS = ("aura", "s1", "s2", "s3", "s4")


def _make_pdf_bytes(pages_text: list[str]) -> bytes:
    """Build a minimal valid multi-page PDF 1.4 binary for multi-page RAG citation tests."""
    objects: list[bytes] = []

    def _add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_idx = _add_obj(b"<< /Type /Catalog /Pages 2 0 R >>")
    pages_idx = _add_obj(b"")
    font_idx = _add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_refs: list[int] = []
    for txt in pages_text:
        escaped = txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", "replace")
        content_idx = _add_obj(
            f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii") + stream_data + b"\nendstream"
        )
        page_idx = _add_obj(
            (
                f"<< /Type /Page /Parent {pages_idx} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_idx} 0 R >> >> /Contents {content_idx} 0 R >>"
            ).encode("ascii")
        )
        page_refs.append(page_idx)

    kids_str = " ".join(f"{r} 0 R" for r in page_refs)
    objects[pages_idx - 1] = f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_refs)} >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_idx} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _setup_user(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
    username: str,
    monkeypatch,
) -> tuple[TestClient, Settings, str]:
    upload_root = tmp_path / f"uploads_{username}"
    upload_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DOCUMENT_STORAGE_ROOT", str(upload_root))
    get_settings.cache_clear()

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unused:unused@127.0.0.1:5433/unused",
        document_storage_root=str(upload_root),
    )

    def _override_db():
        with db_session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)

    boot = client.get("/api/auth/csrf")
    csrf = boot.json()["csrf_token"]
    reg = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={"username": username, "password": "RagCitationPassword123!"},
    )
    assert reg.status_code == 201, reg.text
    me = client.get("/api/auth/me").json()
    return client, settings, me["csrf_token"]


class _ScriptedRagChatAdapter:
    """Deterministic adapter supporting scripted RAG structured outputs, raw repair text, and truncation."""

    def __init__(self) -> None:
        self.plan_outputs: list[dict[str, Any]] = []
        self.rag_structured_scripts: list[Any] = []
        self.repair_text_scripts: list[Any] = []
        self.seen_rag_prompts: list[list[dict[str, str]]] = []
        self.answer_calls = 0
        self.repair_calls = 0

    def _tele(
        self,
        *,
        purpose: str,
        attempt: int,
        cfg: FrozenGenerationConfig,
        status: str = "completed",
        pt: int = 110,
        ct: int = 35,
        done_reason: str = "stop",
        err_code: str | None = None,
    ) -> OllamaCallTelemetry:
        now = datetime.now(timezone.utc)
        return OllamaCallTelemetry(
            purpose=purpose,  # type: ignore[arg-type]
            attempt_number=attempt,
            is_retry=attempt > 1,
            model_name=cfg.model,
            model_digest="sha256:rag-test",
            config=cfg,
            schema_or_prompt_version="respond-v1.0.2",
            status=status,  # type: ignore[arg-type]
            started_at=now,
            finished_at=now,
            queue_wait_ms=1,
            latency_ms=20,
            prompt_tokens=pt,
            completion_tokens=ct,
            total_tokens=pt + ct,
            accounting_complete=True,
            token_source="measured",
            partial_output_chars=ct,
            done_reason=done_reason,
            error_code=err_code,
        )

    async def generate_structured(
        self,
        *,
        user_id: uuid.UUID,
        messages,
        output_schema,
        purpose: str,
        schema_version: str,
        config: FrozenGenerationConfig,
        settings: Settings,
        cancel_event=None,
    ) -> StructuredOutputResult[Any]:
        del user_id, schema_version, settings, cancel_event
        if purpose == "extraction":
            payload = {"proposals": [], "needs_clarification": False, "clarification_question": None}
            return StructuredOutputResult(
                parsed=output_schema.model_validate(payload),
                raw_text=json.dumps(payload),
                succeeded=True,
                repaired=False,
                validation_error=None,
                attempts=[self._tele(purpose="extraction", attempt=1, cfg=config, pt=50, ct=15)],
            )
        if purpose == "plan":
            nxt = (
                self.plan_outputs.pop(0)
                if self.plan_outputs
                else {
                    "action": "document_rag",
                    "tool_name": "document_rag",
                    "document_query": "port configuration",
                    "target_answer_length": "balanced",
                    "target_language": "en",
                    "decision_summary": "Search selected document.",
                }
            )
            return StructuredOutputResult(
                parsed=output_schema.model_validate(nxt),
                raw_text=json.dumps(nxt),
                succeeded=True,
                repaired=False,
                validation_error=None,
                attempts=[self._tele(purpose="plan", attempt=1, cfg=config, pt=70, ct=25)],
            )

        self.answer_calls += 1
        self.seen_rag_prompts.append([{"role": m.role, "content": m.content} for m in messages])
        script = self.rag_structured_scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        if isinstance(script, StructuredOutputResult):
            return script
        return StructuredOutputResult(
            parsed=output_schema.model_validate(script),
            raw_text=json.dumps(script),
            succeeded=True,
            repaired=False,
            validation_error=None,
            attempts=[self._tele(purpose="answer", attempt=1, cfg=config)],
        )

    async def generate_text(
        self,
        *,
        user_id: uuid.UUID,
        messages,
        purpose: str,
        config: FrozenGenerationConfig,
        schema_or_prompt_version: str | None = None,
        response_format=None,
        attempt_offset: int = 0,
        force_retry_flag: bool = False,
        settings: Settings | None = None,
        cancel_event=None,
    ) -> OllamaTextResult:
        del user_id, messages, schema_or_prompt_version, response_format, force_retry_flag, settings, cancel_event
        self.repair_calls += 1
        script = self.repair_text_scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        if isinstance(script, dict) and "text" in script:
            text = str(script["text"])
            done_reason = str(script.get("done_reason", "stop"))
            status = str(script.get("status", "completed"))
        else:
            text = json.dumps(script) if isinstance(script, dict) else str(script)
            done_reason = "stop"
            status = "completed"
        tel = self._tele(
            purpose=purpose,
            attempt=attempt_offset + 1,
            cfg=config,
            status=status,
            pt=85,
            ct=30,
            done_reason=done_reason,
        )
        return OllamaTextResult(text=text, done_reason=done_reason, attempts=[tel], final_telemetry=tel)

    async def stream_chat(self, **_kwargs) -> AsyncIterator[OllamaStreamEvent]:
        raise AssertionError("stream_chat not expected during document_rag synthesis")
        yield  # pragma: no cover


def _upload_and_ingest(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    settings: Settings,
    csrf: str,
    *,
    filename: str,
    content: bytes,
    mime_type: str,
) -> tuple[str, list[dict[str, Any]]]:
    up = client.post(
        "/api/documents",
        headers={"X-CSRF-Token": csrf},
        files={"file": (filename, content, mime_type)},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]
    job_res = process_next_job_once(db_session_factory, settings=settings)
    assert job_res.outcome == "completed", job_res
    doc_uuid = uuid.UUID(doc_id)
    with db_session_factory() as db:
        rows = list(
            db.execute(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == doc_uuid)
                .order_by(DocumentChunk.chunk_index.asc())
            ).scalars()
        )
        chunks = [
            {
                "id": str(r.id),
                "source_id": make_chunk_source_id(document_id=doc_uuid, chunk_index=r.chunk_index),
                "page_number": r.page_number,
            }
            for r in rows
        ]
    assert len(chunks) >= 1
    return doc_id, chunks


def _submit_rag_turn(
    client: TestClient,
    db_session_factory: sessionmaker[Session],
    settings: Settings,
    csrf: str,
    *,
    system_type: str,
    content: str,
    doc_ids: list[str],
    adapter: _ScriptedRagChatAdapter,
) -> dict[str, Any]:
    sub = client.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": f"rag-{system_type}-{uuid.uuid4()}"},
        json={
            "system_type": system_type,
            "content": content,
            "selected_document_ids": doc_ids,
        },
    )
    assert sub.status_code == 202, sub.text
    run_id = sub.json()["run_id"]
    process_next_job_once(db_session_factory, settings=settings, adapter_override=adapter)
    snap = client.get(f"/api/runs/{run_id}")
    assert snap.status_code == 200
    return snap.json()


@pytest.mark.parametrize("system_type", ALL_SYSTEMS)
def test_single_chunk_markdown_citations_and_missing_repair_identical_across_five_systems(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
    monkeypatch,
    system_type: str,
) -> None:
    """Normal chat RAG preserves canonical `cited_source_ids` and catches omitted/unrepaired citations identically across AURA and S1-S4."""
    client, settings, csrf = _setup_user(db_session_factory, tmp_path, f"rag_sys_{system_type}_{uuid.uuid4().hex[:6]}", monkeypatch)
    doc_id, chunks = _upload_and_ingest(
        client,
        db_session_factory,
        settings,
        csrf,
        filename="notes.md",
        content=b"# Runtime Notes\nPostgreSQL with pgvector listens on port 5433.\n",
        mime_type="text/markdown",
    )
    src_id = chunks[0]["source_id"]

    # 1. Valid structured citation succeeds on first pass
    adp_ok = _ScriptedRagChatAdapter()
    adp_ok.plan_outputs.append(
        {
            "action": "document_rag",
            "tool_name": "document_rag",
            "document_query": "PostgreSQL port",
            "decision_summary": "Use document_rag for notes.md.",
        }
    )
    adp_ok.rag_structured_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": [src_id],
            "answer": "PostgreSQL listens on port 5433.",
        }
    )
    snap_ok = _submit_rag_turn(
        client,
        db_session_factory,
        settings,
        csrf,
        system_type=system_type,
        content="What port does PostgreSQL use?",
        doc_ids=[doc_id],
        adapter=adp_ok,
    )
    assert snap_ok["status"] == "completed"
    res_ok = snap_ok["tool_results"][0]["result"]
    assert res_ok["rag_outcome"] == "answered_with_citations"
    assert res_ok["failure_reason_code"] is None
    assert res_ok["citation_granularity"] == "answer_level"
    assert res_ok["cited_source_ids"] == [src_id]
    assert adp_ok.repair_calls == 0

    # 2. Missing citations (sufficient_evidence=True, cited_source_ids=[]) triggers repair -> still empty must FAIL as citation_validation_failed!
    adp_miss = _ScriptedRagChatAdapter()
    adp_miss.plan_outputs.append(
        {
            "action": "document_rag",
            "tool_name": "document_rag",
            "document_query": "PostgreSQL port",
            "decision_summary": "Use document_rag.",
        }
    )
    adp_miss.rag_structured_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": [],
            "answer": "Port 5433.",
        }
    )
    # Regression guard for Module 9 bug: repair omitting cited_source_ids MUST NOT silently count as repaired!
    adp_miss.repair_text_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": [],
            "answer": "Still missing citation ID.",
        }
    )
    snap_miss = _submit_rag_turn(
        client,
        db_session_factory,
        settings,
        csrf,
        system_type=system_type,
        content="Which port is PostgreSQL using?",
        doc_ids=[doc_id],
        adapter=adp_miss,
    )
    assert snap_miss["status"] == "failed"
    assert snap_miss["error_code"] == "citation_validation_failed"
    res_miss = snap_miss["tool_results"][0]["result"]
    assert res_miss["rag_outcome"] == "citation_validation_failed"
    assert res_miss["failure_reason_code"] == "citation_validation_failed"
    assert res_miss["insufficient_evidence"] is False
    assert res_miss["cited_source_ids"] == []
    assert res_miss["citation_repair_attempted"] is True
    assert res_miss["citation_repair_succeeded"] is False
    assert adp_miss.repair_calls == 1
    assert "Citation validation failed" in snap_miss["assistant_message"]["content"]
    # Both initial answer and repair calls are accounted for in Run totals
    assert any(a["purpose"] == "answer" for a in snap_miss["attempts"])
    assert any(a["purpose"] == "repair" for a in snap_miss["attempts"])


def test_multipage_pdf_and_invented_insufficient_truncated_cross_owner_rag(
    db_session_factory: sessionmaker[Session],
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Verify multi-page PDF citations, invented IDs, insufficient evidence vs corpus-empty, truncated JSON, single repair budget, and cross-user isolation."""
    client_a, settings, csrf_a = _setup_user(db_session_factory, tmp_path, f"rag_a_{uuid.uuid4().hex[:6]}", monkeypatch)
    pdf_bytes = _make_pdf_bytes(
        [
            "Page 1 architecture spec: PostgreSQL with pgvector runs on port 5433.",
            "Page 2 inference spec: Ollama serves qwen2.5:1.5b at 127.0.0.1:11434.",
        ]
    )
    doc_id, chunks = _upload_and_ingest(
        client_a,
        db_session_factory,
        settings,
        csrf_a,
        filename="multipage_spec.pdf",
        content=pdf_bytes,
        mime_type="application/pdf",
    )
    assert len(chunks) >= 2
    p1_src = chunks[0]["source_id"]
    p2_src = chunks[1]["source_id"]

    # A. Multi-page PDF answer citing both page 1 and page 2 chunks through AURA & S2
    for sys_t in ("aura", "s2"):
        adp = _ScriptedRagChatAdapter()
        adp.plan_outputs.append(
            {
                "action": "document_rag",
                "tool_name": "document_rag",
                "document_query": "PostgreSQL port and Ollama address",
                "decision_summary": "Search multipage PDF.",
            }
        )
        adp.rag_structured_scripts.append(
            {
                "sufficient_evidence": True,
                "cited_source_ids": [p1_src, p2_src],
                "answer": "PostgreSQL runs on 5433 and Ollama serves at 127.0.0.1:11434.",
            }
        )
        snap = _submit_rag_turn(
            client_a,
            db_session_factory,
            settings,
            csrf_a,
            system_type=sys_t,
            content="What are the PostgreSQL port and Ollama address in multipage_spec.pdf?",
            doc_ids=[doc_id],
            adapter=adp,
        )
        assert snap["status"] == "completed"
        res = snap["tool_results"][0]["result"]
        assert res["rag_outcome"] == "answered_with_citations"
        assert res["cited_source_ids"] == [p1_src, p2_src]
        refs_by_id = {r["source_id"]: r["page_number"] for r in snap["tool_results"][0]["source_references"]}
        assert refs_by_id.get(p1_src) == 1
        assert refs_by_id.get(p2_src) == 2

    # B. Invented source ID -> triggers repair -> still invented -> citation_validation_failed with invalid IDs listed
    adp_inv = _ScriptedRagChatAdapter()
    adp_inv.plan_outputs.append(
        {"action": "document_rag", "tool_name": "document_rag", "document_query": "PostgreSQL port", "decision_summary": "Search selected document."}
    )
    adp_inv.rag_structured_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": ["doc:invented:c99"],
            "answer": "Port 5433.",
        }
    )
    adp_inv.repair_text_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": ["doc:bogus:c77"],
            "answer": "Still invented.",
        }
    )
    snap_inv = _submit_rag_turn(
        client_a,
        db_session_factory,
        settings,
        csrf_a,
        system_type="aura",
        content="Which PostgreSQL port?",
        doc_ids=[doc_id],
        adapter=adp_inv,
    )
    assert snap_inv["status"] == "failed", snap_inv.get("error_message")
    assert snap_inv["error_code"] == "citation_validation_failed", snap_inv.get("error_message")
    res_inv = snap_inv["tool_results"][0]["result"]
    assert res_inv["rag_outcome"] == "citation_validation_failed"
    assert res_inv["failure_reason_code"] == "citation_validation_failed"
    assert res_inv["insufficient_evidence"] is False
    assert set(res_inv["invalid_citations_detected"]) == {"doc:invented:c99", "doc:bogus:c77"}

    # C. Retrieved chunks present, unanswerable question -> evidence_insufficient_for_question (distinct from no_relevant_evidence_retrieved)
    adp_insuff = _ScriptedRagChatAdapter()
    adp_insuff.plan_outputs.append(
        {"action": "document_rag", "tool_name": "document_rag", "document_query": "PostgreSQL port", "decision_summary": "Search selected document."}
    )
    adp_insuff.rag_structured_scripts.append(
        {
            "sufficient_evidence": False,
            "cited_source_ids": [],
            "answer": "The selected excerpts do not mention any TLS certificate path.",
        }
    )
    snap_insuff = _submit_rag_turn(
        client_a,
        db_session_factory,
        settings,
        csrf_a,
        system_type="s1",
        content="What is the TLS certificate path for PostgreSQL?",
        doc_ids=[doc_id],
        adapter=adp_insuff,
    )
    assert snap_insuff["status"] == "completed"
    res_insuff = snap_insuff["tool_results"][0]["result"]
    assert res_insuff["rag_outcome"] == "evidence_insufficient_for_question"
    assert res_insuff["failure_reason_code"] == "evidence_insufficient_for_question"
    assert res_insuff["insufficient_evidence"] is True
    assert res_insuff["cited_source_ids"] == []

    # D. No relevant evidence retrieved (0 chunks pass similarity threshold) -> no_relevant_evidence_retrieved (0 LLM synthesis calls)
    high_thresh_settings = Settings(
        _env_file=None,
        database_url=settings.database_url,
        document_storage_root=settings.document_storage_root,
        retrieval_min_similarity=0.95,
    )
    adp_none = _ScriptedRagChatAdapter()
    adp_none.plan_outputs.append(
        {
            "action": "document_rag",
            "tool_name": "document_rag",
            "document_query": "tropical banana cultivation",
            "decision_summary": "Search document with high similarity threshold.",
        }
    )
    snap_none = _submit_rag_turn(
        client_a,
        db_session_factory,
        high_thresh_settings,
        csrf_a,
        system_type="s3",
        content="What does the document say about tropical banana cultivation?",
        doc_ids=[doc_id],
        adapter=adp_none,
    )
    assert snap_none["status"] == "completed"
    res_none = snap_none["tool_results"][0]["result"]
    assert res_none["rag_outcome"] == "no_relevant_evidence_retrieved"
    assert res_none["failure_reason_code"] == "no_relevant_evidence_retrieved"
    assert res_none["insufficient_evidence"] is True
    assert adp_none.answer_calls == 0

    # E. Truncated structured RAG output (done_reason='length') -> generation_failed & STRUCTURED_OUTPUT_TRUNCATED & accounting complete
    cfg_dummy = FrozenGenerationConfig.from_settings(settings)
    trunc_tele1 = adp_none._tele(purpose="answer", attempt=1, cfg=cfg_dummy, status="completed", pt=100, ct=50, done_reason="length")
    trunc_tele2 = adp_none._tele(purpose="repair", attempt=2, cfg=cfg_dummy, status="failed", pt=100, ct=50, done_reason="length", err_code="OLLAMA_STRUCTURED_OUTPUT_INVALID")
    adp_trunc = _ScriptedRagChatAdapter()
    adp_trunc.plan_outputs.append(
        {"action": "document_rag", "tool_name": "document_rag", "document_query": "PostgreSQL port", "decision_summary": "Search selected document."}
    )
    adp_trunc.rag_structured_scripts.append(
        OllamaStructuredOutputError(
            "Truncated JSON output",
            attempts=[trunc_tele1, trunc_tele2],
            partial_text='{"sufficient_evidence": true, "answer": "PostgreSQL',
        )
    )
    snap_trunc = _submit_rag_turn(
        client_a,
        db_session_factory,
        settings,
        csrf_a,
        system_type="aura",
        content="Which port does PostgreSQL use?",
        doc_ids=[doc_id],
        adapter=adp_trunc,
    )
    assert snap_trunc["status"] == "failed"
    assert snap_trunc["done_reason"] == "length"
    assert snap_trunc["is_truncated"] is True
    assert snap_trunc["error_code"] == "STRUCTURED_OUTPUT_TRUNCATED"
    assert snap_trunc["assistant_message"]["is_truncated"] is True
    res_trunc = snap_trunc["tool_results"][0]["result"]
    assert res_trunc["rag_outcome"] == "generation_failed"
    assert res_trunc["failure_reason_code"] == "generation_failed"
    assert res_trunc["citation_repair_attempted"] is True
    assert snap_trunc["total_tokens"] == (50 + 15) + (70 + 25) + 150 + 150  # extract + plan + 2 answer/repair attempts preserved!

    # F. Single total repair budget check: if generate_structured ALREADY spent 1 repair (repaired=True), do NOT fire a 2nd repair!
    from app.tools.document_rag import GroundedAnswerSchema

    adp_budget = _ScriptedRagChatAdapter()
    adp_budget.plan_outputs.append(
        {"action": "document_rag", "tool_name": "document_rag", "document_query": "PostgreSQL port", "decision_summary": "Search selected document."}
    )
    adp_budget.rag_structured_scripts.append(
        StructuredOutputResult(
            parsed=GroundedAnswerSchema(sufficient_evidence=True, cited_source_ids=[], answer="Port 5433."),
            raw_text='{"sufficient_evidence": true, "cited_source_ids": [], "answer": "Port 5433."}',
            succeeded=True,
            repaired=True,
            validation_error=None,
            attempts=[
                adp_budget._tele(purpose="answer", attempt=1, cfg=cfg_dummy, status="failed"),
                adp_budget._tele(purpose="repair", attempt=2, cfg=cfg_dummy, status="completed"),
            ],
        )
    )
    snap_budget = _submit_rag_turn(
        client_a,
        db_session_factory,
        settings,
        csrf_a,
        system_type="s4",
        content="Which port does PostgreSQL use?",
        doc_ids=[doc_id],
        adapter=adp_budget,
    )
    assert snap_budget["status"] == "failed"
    assert snap_budget["error_code"] == "citation_validation_failed"
    assert adp_budget.repair_calls == 0  # Single total repair budget respected!

    # Cross-user source isolation: User B cannot access User A's document chunks, file, or RAG run
    client_b, _, csrf_b = _setup_user(db_session_factory, tmp_path, f"rag_b_{uuid.uuid4().hex[:6]}", monkeypatch)
    assert client_b.get(f"/api/documents/{doc_id}").status_code == 404
    assert client_b.get(f"/api/documents/{doc_id}/chunks/{chunks[0]['id']}").status_code == 404
    assert client_b.get(f"/api/documents/{doc_id}/file").status_code == 404
    assert client_b.get(f"/api/runs/{snap_trunc['run_id']}").status_code == 404
    cross_submit = client_b.post(
        "/api/chat/turns",
        headers={"X-CSRF-Token": csrf_b, "Idempotency-Key": f"cross-{uuid.uuid4()}"},
        json={"system_type": "aura", "content": "Read private doc", "selected_document_ids": [doc_id]},
    )
    assert cross_submit.status_code in (403, 404)

    # Also verify /api/conversations/{conv_id}/messages preserves canonical citations in the same thread
    conv_id = snap_insuff["conversation_id"]
    adp_conv = _ScriptedRagChatAdapter()
    adp_conv.plan_outputs.append(
        {"action": "document_rag", "tool_name": "document_rag", "document_query": "Ollama address", "decision_summary": "RAG follow-up"}
    )
    adp_conv.rag_structured_scripts.append(
        {
            "sufficient_evidence": True,
            "cited_source_ids": [p2_src],
            "answer": "Ollama serves at 127.0.0.1:11434.",
        }
    )
    sub_followup = client_a.post(
        f"/api/conversations/{conv_id}/messages",
        headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": f"conv-rag-{uuid.uuid4()}"},
        json={"content": "Which address does Ollama use?", "selected_document_ids": [doc_id]},
    )
    assert sub_followup.status_code == 202
    process_next_job_once(db_session_factory, settings=settings, adapter_override=adp_conv)
    snap_followup = client_a.get(f"/api/runs/{sub_followup.json()['run_id']}").json()
    assert snap_followup["status"] == "completed"
    assert snap_followup["tool_results"][0]["result"]["rag_outcome"] == "answered_with_citations"
    assert snap_followup["tool_results"][0]["result"]["cited_source_ids"] == [p2_src]
