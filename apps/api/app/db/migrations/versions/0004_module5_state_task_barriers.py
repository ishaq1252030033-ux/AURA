"""Module 5 deterministic state barriers, active-task uniqueness, scoped slot uniqueness, and audit outcome fields.

Revision ID: 0004_module5_state_task_barriers
Revises: 0003_module4_model_calls_leases
Create Date: 2026-12-07 04:00:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_module5_state_task_barriers"
down_revision: Union[str, Sequence[str], None] = "0003_module4_model_calls_leases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enforce at most one active task per conversation
    op.create_index(
        "uq_tasks_one_active_per_conv",
        "tasks",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )

    # StateItem: generation barriers, source order, and change_reason
    op.add_column(
        "state_items",
        sa.Column("memory_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "state_items",
        sa.Column("key_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("state_items", sa.Column("source_sequence_num", sa.Integer(), nullable=True))
    op.add_column("state_items", sa.Column("change_reason", sa.Text(), nullable=True))

    op.create_check_constraint(
        op.f("ck_state_items_positive_state_mem_gen"),
        "state_items",
        "memory_generation >= 1",
    )
    op.create_check_constraint(
        op.f("ck_state_items_positive_state_key_gen"),
        "state_items",
        "key_generation >= 1",
    )

    op.create_index(
        "uq_state_active_persistent_key",
        "state_items",
        ["user_id", "field_key"],
        unique=True,
        postgresql_where=sa.text("scope = 'persistent' AND active_status = 'active'"),
    )
    op.create_index(
        "uq_state_active_task_key",
        "state_items",
        ["user_id", "task_id", "field_key"],
        unique=True,
        postgresql_where=sa.text("scope = 'task' AND active_status = 'active' AND task_id IS NOT NULL"),
    )
    op.create_index(
        "uq_state_active_turn_key",
        "state_items",
        ["user_id", "turn_id", "field_key"],
        unique=True,
        postgresql_where=sa.text("scope = 'turn' AND active_status = 'active' AND turn_id IS NOT NULL"),
    )
    op.create_index(
        "ix_state_items_source_ordering",
        "state_items",
        ["user_id", "field_key", "scope", "source_sequence_num", "created_at"],
        unique=False,
    )

    # StateEvent: allow item-less reject/ignore/forget audit records with outcome & reason codes
    op.alter_column(
        "state_events",
        "state_item_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )
    op.create_foreign_key(
        op.f("fk_state_events_user_id_users"),
        "state_events",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column("state_events", sa.Column("field_key", sa.String(length=32), nullable=True))
    op.add_column(
        "state_events",
        sa.Column("outcome", sa.String(length=24), server_default=sa.text("'applied'"), nullable=False),
    )
    op.add_column("state_events", sa.Column("reason_code", sa.String(length=64), nullable=True))
    op.add_column(
        "state_events",
        sa.Column("memory_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )

    op.drop_constraint(op.f("ck_state_events_valid_state_event_op"), "state_events", type_="check")
    op.create_check_constraint(
        op.f("ck_state_events_valid_state_event_op"),
        "state_events",
        "operation IN ('create', 'update', 'override', 'supersede', 'expire', 'disable', 'restore', 'delete', 'ignore', 'reject', 'forget', 'complete_task')",
    )
    op.create_check_constraint(
        op.f("ck_state_events_valid_state_event_outcome"),
        "state_events",
        "outcome IN ('applied', 'superseded', 'ignored', 'rejected', 'expired', 'deleted')",
    )
    op.create_check_constraint(
        op.f("ck_state_events_positive_state_event_mem_gen"),
        "state_events",
        "memory_generation >= 1",
    )

    # Per-key forgetting barriers
    op.create_table(
        "state_key_barriers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_key", sa.String(length=32), nullable=False),
        sa.Column("key_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "forgotten_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "field_key IN ('answer_length', 'language', 'example_style', 'knowledge_level', 'current_goal', 'urgency')",
            name=op.f("ck_state_key_barriers_valid_barrier_field_key"),
        ),
        sa.CheckConstraint(
            "key_generation >= 1",
            name=op.f("ck_state_key_barriers_positive_barrier_key_gen"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_state_key_barriers_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_key_barriers")),
        sa.UniqueConstraint("user_id", "field_key", name="uq_state_key_barriers_user_field"),
    )


def downgrade() -> None:
    op.drop_table("state_key_barriers")

    op.drop_constraint(
        op.f("ck_state_events_positive_state_event_mem_gen"), "state_events", type_="check"
    )
    op.drop_constraint(
        op.f("ck_state_events_valid_state_event_outcome"), "state_events", type_="check"
    )
    op.execute(
        sa.text(
            "UPDATE state_events SET operation = 'delete' "
            "WHERE operation IN ('ignore', 'reject', 'forget', 'complete_task')"
        )
    )
    op.drop_constraint(op.f("ck_state_events_valid_state_event_op"), "state_events", type_="check")
    op.create_check_constraint(
        op.f("ck_state_events_valid_state_event_op"),
        "state_events",
        "operation IN ('create', 'update', 'override', 'supersede', 'expire', 'disable', 'restore', 'delete')",
    )
    op.drop_column("state_events", "memory_generation")
    op.drop_column("state_events", "reason_code")
    op.drop_column("state_events", "outcome")
    op.drop_column("state_events", "field_key")
    op.drop_constraint(op.f("fk_state_events_user_id_users"), "state_events", type_="foreignkey")
    op.execute(sa.text("DELETE FROM state_events WHERE state_item_id IS NULL"))
    op.alter_column(
        "state_events",
        "state_item_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )

    op.drop_index("ix_state_items_source_ordering", table_name="state_items")
    op.drop_index("uq_state_active_turn_key", table_name="state_items")
    op.drop_index("uq_state_active_task_key", table_name="state_items")
    op.drop_index("uq_state_active_persistent_key", table_name="state_items")
    op.drop_constraint(op.f("ck_state_items_positive_state_key_gen"), "state_items", type_="check")
    op.drop_constraint(op.f("ck_state_items_positive_state_mem_gen"), "state_items", type_="check")
    op.drop_column("state_items", "change_reason")
    op.drop_column("state_items", "source_sequence_num")
    op.drop_column("state_items", "key_generation")
    op.drop_column("state_items", "memory_generation")

    op.drop_index("uq_tasks_one_active_per_conv", table_name="tasks")
