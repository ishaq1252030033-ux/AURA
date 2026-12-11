"""Module 7 retrieval, document ingestion versioning, job fencing, and durable cleanup tracking.

Revision ID: 0006_module7_retrieval_docs
Revises: 0005_module6_diagnostic_labels
Create Date: 2026-12-08 22:45:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_module7_retrieval_docs"
down_revision: Union[str, Sequence[str], None] = "0005_module6_diagnostic_labels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- documents ---
    op.add_column(
        "documents",
        sa.Column("active_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("target_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("documents", sa.Column("chunking_version", sa.String(length=64), nullable=True))
    op.add_column("documents", sa.Column("embedding_model", sa.String(length=128), nullable=True))
    op.add_column("documents", sa.Column("embedding_revision", sa.String(length=64), nullable=True))
    op.add_column(
        "documents",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint("nonneg_doc_active_version", "documents", "active_version >= 0")
    op.create_check_constraint("pos_doc_target_version", "documents", "target_version >= 1")
    op.create_index("ix_documents_user_hash", "documents", ["user_id", "content_hash"])

    # --- document_chunks ---
    op.add_column(
        "document_chunks",
        sa.Column("ingestion_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("document_chunks", sa.Column("token_count", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("char_start", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("char_end", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("chunking_version", sa.String(length=64), nullable=True))
    op.create_check_constraint("pos_chunk_ingestion_version", "document_chunks", "ingestion_version >= 1")
    op.drop_constraint("uq_doc_chunks_doc_idx", "document_chunks", type_="unique")
    op.drop_index("ix_doc_chunks_doc_idx", table_name="document_chunks")
    op.create_unique_constraint(
        "uq_doc_chunks_doc_ver_idx",
        "document_chunks",
        ["document_id", "ingestion_version", "chunk_index"],
    )
    op.create_index(
        "ix_doc_chunks_doc_ver_idx",
        "document_chunks",
        ["document_id", "ingestion_version", "chunk_index"],
    )

    # --- memory_embeddings ---
    op.add_column(
        "memory_embeddings",
        sa.Column("chunk_index", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("memory_embeddings", sa.Column("chunk_text", sa.Text(), nullable=True))
    op.add_column("memory_embeddings", sa.Column("token_count", sa.Integer(), nullable=True))
    op.add_column(
        "memory_embeddings",
        sa.Column("chunking_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "memory_embeddings",
        sa.Column("memory_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "memory_embeddings",
        sa.Column("is_diagnostic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_check_constraint("nonneg_mem_chunk_index", "memory_embeddings", "chunk_index >= 0")
    op.create_check_constraint(
        "positive_mem_generation", "memory_embeddings", "memory_generation >= 1"
    )
    op.create_unique_constraint(
        "uq_mem_emb_msg_chunk",
        "memory_embeddings",
        ["source_message_id", "chunk_index"],
    )
    op.create_index(
        "ix_mem_emb_retrieval",
        "memory_embeddings",
        ["user_id", "system_type", "memory_generation", "is_diagnostic"],
        postgresql_where=sa.text("is_eligible = true AND deleted_at IS NULL"),
    )

    # --- jobs ---
    op.add_column(
        "jobs",
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("jobs", sa.Column("stage", sa.String(length=32), nullable=True))
    op.add_column(
        "jobs",
        sa.Column("fencing_token", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "jobs",
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('utc', now())"),
            nullable=False,
        ),
    )
    op.create_check_constraint("nonneg_job_fencing", "jobs", "fencing_token >= 0")
    op.create_index(
        "ix_jobs_claimable",
        "jobs",
        ["job_type", "status", "run_after", "created_at"],
    )
    op.create_index("ix_jobs_document", "jobs", ["document_id"])

    # --- storage_cleanups ---
    op.create_table(
        "storage_cleanups",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("storage_uri", sa.String(length=1024), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('utc', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('utc', now())"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'failed')",
            name="valid_storage_cleanup_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="nonneg_cleanup_attempts"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_storage_cleanups_status", "storage_cleanups", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_storage_cleanups_status", table_name="storage_cleanups")
    op.drop_table("storage_cleanups")

    op.drop_index("ix_jobs_document", table_name="jobs")
    op.drop_index("ix_jobs_claimable", table_name="jobs")
    op.drop_constraint("nonneg_job_fencing", "jobs", type_="check")
    op.drop_column("jobs", "run_after")
    op.drop_column("jobs", "fencing_token")
    op.drop_column("jobs", "stage")
    op.drop_column("jobs", "document_id")

    op.drop_index("ix_mem_emb_retrieval", table_name="memory_embeddings")
    op.drop_constraint("uq_mem_emb_msg_chunk", "memory_embeddings", type_="unique")
    op.drop_constraint("positive_mem_generation", "memory_embeddings", type_="check")
    op.drop_constraint("nonneg_mem_chunk_index", "memory_embeddings", type_="check")
    op.drop_column("memory_embeddings", "is_diagnostic")
    op.drop_column("memory_embeddings", "memory_generation")
    op.drop_column("memory_embeddings", "chunking_version")
    op.drop_column("memory_embeddings", "token_count")
    op.drop_column("memory_embeddings", "chunk_text")
    op.drop_column("memory_embeddings", "chunk_index")

    op.drop_index("ix_doc_chunks_doc_ver_idx", table_name="document_chunks")
    op.drop_constraint("uq_doc_chunks_doc_ver_idx", "document_chunks", type_="unique")
    op.create_index("ix_doc_chunks_doc_idx", "document_chunks", ["document_id", "chunk_index"])
    op.create_unique_constraint(
        "uq_doc_chunks_doc_idx", "document_chunks", ["document_id", "chunk_index"]
    )
    op.drop_constraint("pos_chunk_ingestion_version", "document_chunks", type_="check")
    op.drop_column("document_chunks", "chunking_version")
    op.drop_column("document_chunks", "char_end")
    op.drop_column("document_chunks", "char_start")
    op.drop_column("document_chunks", "token_count")
    op.drop_column("document_chunks", "ingestion_version")

    op.drop_index("ix_documents_user_hash", table_name="documents")
    op.drop_constraint("pos_doc_target_version", "documents", type_="check")
    op.drop_constraint("nonneg_doc_active_version", "documents", type_="check")
    op.drop_column("documents", "deleted_at")
    op.drop_column("documents", "embedding_revision")
    op.drop_column("documents", "embedding_model")
    op.drop_column("documents", "chunking_version")
    op.drop_column("documents", "target_version")
    op.drop_column("documents", "active_version")
