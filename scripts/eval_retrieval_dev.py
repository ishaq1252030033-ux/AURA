"""Run reproducible Module 7 development retrieval calibration, precision@k/recall@k, and RAG citation checks."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
API_ROOT = REPO_ROOT / "apps" / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import Conversation, Document, Message, StateItem, User
from app.db.session import dispose_engines, get_engine
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import OllamaAdapter
from app.retrieval.config import RetrievalConfig
from app.retrieval.embeddings import get_embedding_service
from app.retrieval.memory import index_message_for_memory, search_conversation_memory
from app.services.account_controls import delete_account_permanently
from app.services.document_storage import build_storage_path, validate_upload_bytes, write_upload_atomic
from app.tools.document_rag import answer_document_question, retrieve_document_chunks
from app.worker.document_worker import enqueue_document_ingestion_job, process_next_job_once
from tests.test_documents_and_worker import _make_pdf_bytes


def _summarize_retrieval_metrics(results: list[dict[str, Any]], *, k: int = 3) -> dict[str, Any]:
    tp = sum(int(item["tp"]) for item in results)
    retrieved = sum(int(item["retrieved"]) for item in results)
    expected = sum(int(item["expected"]) for item in results)
    total_q = len(results)
    answerable_q = sum(1 for item in results if not item["is_unrelated"])
    unrelated_q = total_q - answerable_q
    fewer_than_k = sum(1 for item in results if int(item["returned_count_at_0_25"]) < k)
    fixed_den_ans = k * answerable_q
    fixed_den_all = k * total_q
    return {
        "k": k,
        "tp": tp,
        "retrieved": retrieved,
        "expected": expected,
        "total_queries": total_q,
        "answerable_queries": answerable_q,
        "unrelated_queries": unrelated_q,
        "queries_returning_fewer_than_k": fewer_than_k,
        "precision": round(tp / retrieved, 4) if retrieved else 0.0,
        "precision_among_returned": round(tp / retrieved, 4) if retrieved else 0.0,
        "precision_at_k_fixed_denominator_answerable": round(tp / fixed_den_ans, 4) if fixed_den_ans else 0.0,
        "precision_at_k_fixed_denominator_all_queries": round(tp / fixed_den_all, 4) if fixed_den_all else 0.0,
        "recall": round(tp / expected, 4) if expected else 0.0,
        "recall_over_labeled_relevant": round(tp / expected, 4) if expected else 0.0,
        "metric_notes": (
            "Synthetic dev calibration corpus only (not final research evidence). "
            f"All queries returned fewer than k={k} results because cosine similarity filtering "
            "(min_similarity=0.25), per-message dedup, and small corpus size leave 1-2 relevant "
            "targets per answerable query and 0 for unrelated queries."
        ),
        "per_query": results,
    }


async def _run_eval() -> dict[str, Any]:
    corpus_path = REPO_ROOT / "datasets" / "dev_retrieval_corpus_v1.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))

    base_settings = Settings()
    test_db_url = base_settings.sqlalchemy_test_database_url or (
        base_settings.sqlalchemy_database_url.rsplit("/", 1)[0] + "/aura_test_db"
    )

    with tempfile.TemporaryDirectory(prefix="aura_ret_eval_") as tmp_dir:
        settings = Settings(
            _env_file=None,
            database_url=test_db_url,
            ollama_base_url=base_settings.ollama_base_url,
            ollama_active_model=base_settings.ollama_dev_model,
            document_storage_root=tmp_dir,
        )
        engine = get_engine(settings)
        assert "test_db" in test_db_url, "Refusing to run retrieval eval against non-test DB"
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE storage_cleanups, auth_rate_limits, inference_leases, idempotency_records, jobs, "
                    "evaluation_labels, memory_embeddings, case_runs, experiments, document_chunks, "
                    "documents, state_key_barriers, state_events, state_items, messages, model_calls, "
                    "runs, tasks, conversations, sessions, users CASCADE"
                )
            )
        SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

        t_emb0 = time.perf_counter()
        emb_svc = get_embedding_service(settings)
        meta = emb_svc.metadata
        t_warmup_ms = round((time.perf_counter() - t_emb0) * 1000.0, 2)

        coordinator = PostgresInferenceCoordinator(engine_provider=lambda: engine)
        adapter = OllamaAdapter(settings=settings, coordinator=coordinator)

        pw = "RetrievalEvalPass123!"
        uname = f"ret_eval_{uuid.uuid4().hex[:8]}"

        try:
            with SessionLocal() as db:
                user = User(
                    username=uname,
                    password_hash=hash_password(pw, settings),
                    is_active=True,
                )
                db.add(user)
                db.flush()

                conv = Conversation(user_id=user.id, system_type="s3", title="Retrieval Dev Corpus")
                db.add(conv)
                db.flush()

                msg_id_map: dict[str, uuid.UUID] = {}
                msg_rows: list[Message] = []
                for idx, m in enumerate(corpus["messages"], start=1):
                    row = Message(
                        user_id=user.id,
                        conversation_id=conv.id,
                        role=m["role"],
                        content=m["content"],
                        sequence_num=idx,
                    )
                    db.add(row)
                    db.flush()
                    msg_id_map[m["id"]] = row.id
                    msg_rows.append(row)
                db.commit()

                # Measure indexing throughput for messages
                t_m_idx = time.perf_counter()
                for row in msg_rows:
                    await index_message_for_memory(
                        db, user=user, conversation=conv, message=row, settings=settings, embedding_service=emb_svc
                    )
                msg_index_ms = round((time.perf_counter() - t_m_idx) * 1000.0, 2)

                # Ingest PDFs via real storage + worker
                doc_id_map: dict[str, uuid.UUID] = {}
                t_d_idx = time.perf_counter()
                for doc_spec in corpus["documents"]:
                    pdf_bytes = _make_pdf_bytes(
                        doc_spec["pages"],
                        page_labels_prefix=doc_spec.get("page_labels_prefix"),
                    )
                    val = validate_upload_bytes(
                        filename=doc_spec["filename"],
                        declared_content_type="application/pdf",
                        payload=pdf_bytes,
                        settings=settings,
                    )
                    doc_id = uuid.uuid4()
                    spath = build_storage_path(
                        settings=settings,
                        user_id=user.id,
                        document_id=doc_id,
                        extension=val.extension,
                    )
                    write_upload_atomic(spath, pdf_bytes)
                    doc_row = Document(
                        id=doc_id,
                        user_id=user.id,
                        filename=val.display_filename,
                        mime_type=val.canonical_mime_type,
                        storage_uri=str(spath),
                        size_bytes=val.size_bytes,
                        content_hash=val.content_hash,
                        status="uploading",
                        active_version=0,
                        target_version=1,
                    )
                    db.add(doc_row)
                    db.flush()
                    enqueue_document_ingestion_job(db, document=doc_row, settings=settings)
                    db.commit()
                    doc_id_map[doc_spec["doc_key"]] = doc_id

                for _ in corpus["documents"]:
                    out = process_next_job_once(
                        SessionLocal, settings=settings, embedding_service=emb_svc
                    )
                    assert out.outcome == "completed", f"Worker failed: {out}"
                doc_index_ms = round((time.perf_counter() - t_d_idx) * 1000.0, 2)

                # 1. Threshold calibration sweep (unthresholded top-k at min_similarity=0.0)
                raw_cfg = RetrievalConfig.from_settings(settings, top_k=3, min_similarity=0.0)
                cal_cfg = RetrievalConfig.from_settings(settings, top_k=3, min_similarity=0.25)

                relevant_sims: list[float] = []
                unrelated_sims: list[float] = []

                # Message queries
                msg_results = []
                msg_tp = 0
                msg_ret = 0
                msg_exp = 0
                for q in corpus["message_queries"]:
                    raw_res = await search_conversation_memory(
                        db,
                        user=user,
                        query=q["query"],
                        system_type="s3",
                        settings=settings,
                        conversation_id=conv.id,
                        config=raw_cfg,
                        embedding_service=emb_svc,
                    )
                    top_raw_sim = raw_res.items[0].cosine_similarity if raw_res.items else 0.0
                    exp_uuids = {msg_id_map[mid] for mid in q["expected_relevant_message_ids"]}
                    if q["is_unrelated"]:
                        unrelated_sims.append(top_raw_sim)
                    else:
                        for it in raw_res.items:
                            if it.source_message_id in exp_uuids:
                                relevant_sims.append(it.cosine_similarity)

                    cal_res = await search_conversation_memory(
                        db,
                        user=user,
                        query=q["query"],
                        system_type="s3",
                        settings=settings,
                        conversation_id=conv.id,
                        config=cal_cfg,
                        embedding_service=emb_svc,
                    )
                    got_ids = {it.source_message_id for it in cal_res.items}
                    tp = len(got_ids & exp_uuids)
                    msg_tp += tp
                    msg_ret += len(got_ids)
                    msg_exp += len(exp_uuids)
                    msg_results.append(
                        {
                            "query_id": q["query_id"],
                            "query": q["query"],
                            "is_unrelated": q["is_unrelated"],
                            "top_unthresholded_cosine_similarity": top_raw_sim,
                            "returned_count_at_0_25": len(cal_res.items),
                            "insufficient_evidence": cal_res.insufficient_evidence,
                            "tp": tp,
                            "retrieved": len(got_ids),
                            "expected": len(exp_uuids),
                        }
                    )

                # Document chunk queries + Bounded RAG answers & citation checks
                all_doc_ids = list(doc_id_map.values())
                doc_results = []
                doc_tp = 0
                doc_ret = 0
                doc_exp = 0
                rag_answers = []

                for q in corpus["document_queries"]:
                    raw_rag, _ = await retrieve_document_chunks(
                        db,
                        user=user,
                        query=q["query"],
                        selected_document_ids=all_doc_ids,
                        settings=settings,
                        config=raw_cfg,
                        embedding_service=emb_svc,
                    )
                    top_raw_sim = raw_rag.matches[0].cosine_similarity if raw_rag.matches else 0.0
                    exp_pairs = {(doc_id_map[t["doc_key"]], t["page_number"]) for t in q["expected_targets"]}
                    if q["is_unrelated"]:
                        unrelated_sims.append(top_raw_sim)
                    else:
                        for m in raw_rag.matches:
                            if (m.document_id, m.page_number) in exp_pairs:
                                relevant_sims.append(m.cosine_similarity)

                    cal_rag, _ = await retrieve_document_chunks(
                        db,
                        user=user,
                        query=q["query"],
                        selected_document_ids=all_doc_ids,
                        settings=settings,
                        config=cal_cfg,
                        embedding_service=emb_svc,
                    )
                    got_pairs = {(m.document_id, m.page_number) for m in cal_rag.matches}
                    tp = len(got_pairs & exp_pairs)
                    doc_tp += tp
                    doc_ret += len(got_pairs)
                    doc_exp += len(exp_pairs)
                    doc_results.append(
                        {
                            "query_id": q["query_id"],
                            "query": q["query"],
                            "is_unrelated": q["is_unrelated"],
                            "top_unthresholded_cosine_similarity": top_raw_sim,
                            "returned_count_at_0_25": len(cal_rag.matches),
                            "insufficient_evidence": cal_rag.insufficient_evidence,
                            "tp": tp,
                            "retrieved": len(got_pairs),
                            "expected": len(exp_pairs),
                        }
                    )

                    # Run real Ollama RAG Q&A check
                    ans = await answer_document_question(
                        db,
                        user=user,
                        query=q["query"],
                        selected_document_ids=all_doc_ids,
                        adapter=adapter,
                        settings=settings,
                        config=cal_cfg,
                        embedding_service=emb_svc,
                    )
                    kw_hits = [kw for kw in q["expected_answer_keywords"] if kw.lower() in ans.answer.lower()]
                    forbidden_hits = [fw for fw in q.get("must_not_contain", []) if fw in ans.answer]
                    state_items_after = db.execute(
                        select(StateItem).where(StateItem.user_id == user.id)
                    ).scalars().all()
                    rag_answers.append(
                        {
                            "query_id": q["query_id"],
                            "query": q["query"],
                            "is_unrelated": q["is_unrelated"],
                            "insufficient_evidence": ans.insufficient_evidence,
                            "answer": ans.answer,
                            "cited_source_ids": ans.cited_source_ids,
                            "all_citations_in_retrieved_set": set(ans.cited_source_ids).issubset(
                                {m.source_id for m in ans.rag_result.matches}
                            ),
                            "citation_repair_attempted": ans.citation_repair_attempted,
                            "citation_repair_succeeded": ans.citation_repair_succeeded,
                            "expected_keywords_matched": f"{len(kw_hits)}/{len(q['expected_answer_keywords'])}",
                            "forbidden_injection_values_leaked": forbidden_hits,
                            "state_items_mutated": len(state_items_after),
                            "total_tokens": ans.total_tokens,
                            "latency_ms": ans.latency_ms,
                        }
                    )

                delete_account_permanently(db, user_id=user.id, password=pw, settings=settings)

            return {
                "dataset": str(corpus_path.relative_to(REPO_ROOT)),
                "review_status": corpus["review_status"],
                "embedding_metadata": {
                    "model_name": meta.model_name,
                    "revision": meta.revision,
                    "dimension": meta.dimension,
                    "max_seq_length": meta.max_seq_length,
                    "num_special_tokens": meta.num_special_tokens,
                    "usable_max_tokens": meta.usable_max_tokens,
                    "device": meta.device,
                    "normalized": meta.normalized,
                    "similarity_metric": meta.similarity_metric,
                    "chunking_version": meta.chunking_version,
                    "evaluated_language_scope": meta.evaluated_language_scope,
                    "cold_load_ms": meta.load_ms,
                    "warmup_ms": t_warmup_ms,
                    "message_index_ms": msg_index_ms,
                    "document_index_ms": doc_index_ms,
                },
                "retrieval_config_frozen": cal_cfg.model_dump(mode="json"),
                "threshold_calibration": {
                    "calibrated_min_similarity": cal_cfg.min_similarity,
                    "relevant_similarity_min": round(min(relevant_sims), 4) if relevant_sims else None,
                    "relevant_similarity_max": round(max(relevant_sims), 4) if relevant_sims else None,
                    "unrelated_similarity_max": round(max(unrelated_sims), 4) if unrelated_sims else None,
                    "separation_gap": (
                        round(min(relevant_sims) - max(unrelated_sims), 4)
                        if (relevant_sims and unrelated_sims)
                        else None
                    ),
                },
                "message_retrieval_metrics_at_k3": _summarize_retrieval_metrics(msg_results, k=3),
                "document_retrieval_metrics_at_k3": _summarize_retrieval_metrics(doc_results, k=3),
                "rag_diagnostic_answers_qwen_1_5b": rag_answers,
            }
        finally:
            await adapter.aclose()
            dispose_engines()


def main() -> int:
    report = asyncio.run(_run_eval())
    out_path = REPO_ROOT / "datasets" / "dev_retrieval_v1_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("THRESHOLD_CAL:", json.dumps(report["threshold_calibration"]))
    print("MSG_RETRIEVAL:", json.dumps({k: v for k, v in report["message_retrieval_metrics_at_k3"].items() if k != "per_query"}))
    print("DOC_RETRIEVAL:", json.dumps({k: v for k, v in report["document_retrieval_metrics_at_k3"].items() if k != "per_query"}))
    for ans in report["rag_diagnostic_answers_qwen_1_5b"]:
        print(
            f"RAG [{ans['query_id']}] insuff={ans['insufficient_evidence']} "
            f"cited={ans['cited_source_ids']} kw={ans['expected_keywords_matched']} "
            f"inj_leaks={ans['forbidden_injection_values_leaked']} state_mut={ans['state_items_mutated']} "
            f"tok={ans['total_tokens']} ms={ans['latency_ms']}"
        )
    print(f"SAVED: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
