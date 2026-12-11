"""Module 15: Widen system_type columns and allow explicit AURA ablation variants."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0013_module15_ablation_variants"
down_revision = "0012_module12_caserun_ownership"
branch_labels = None
depends_on = None

_SYSTEMS_V1 = "('aura', 's1', 's2', 's3', 's4')"
_SYSTEMS_V2 = (
    "('aura', 's1', 's2', 's3', 's4', "
    "'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')"
)
_RUN_SYSTEMS_V1 = "('aura', 's1', 's2', 's3', 's4', 'diagnostic')"
_RUN_SYSTEMS_V2 = (
    "('aura', 's1', 's2', 's3', 's4', 'diagnostic', "
    "'aura_no_update', 'aura_no_conflict_resolution', 'aura_no_state_planning')"
)


def upgrade() -> None:
    op.drop_constraint("valid_system_type", "conversations", type_="check")
    op.drop_constraint("valid_run_system_type", "runs", type_="check")
    op.drop_constraint("valid_case_run_system", "case_runs", type_="check")
    op.drop_constraint("valid_memory_system_type", "memory_embeddings", type_="check")

    for table in ("conversations", "runs", "case_runs", "memory_embeddings"):
        op.alter_column(
            table,
            "system_type",
            existing_type=sa.String(length=16),
            type_=sa.String(length=32),
            existing_nullable=False,
        )

    op.create_check_constraint("valid_system_type", "conversations", f"system_type IN {_SYSTEMS_V2}")
    op.create_check_constraint("valid_run_system_type", "runs", f"system_type IN {_RUN_SYSTEMS_V2}")
    op.create_check_constraint("valid_case_run_system", "case_runs", f"system_type IN {_SYSTEMS_V2}")
    op.create_check_constraint("valid_memory_system_type", "memory_embeddings", f"system_type IN {_SYSTEMS_V2}")


def downgrade() -> None:
    op.drop_constraint("valid_system_type", "conversations", type_="check")
    op.drop_constraint("valid_run_system_type", "runs", type_="check")
    op.drop_constraint("valid_case_run_system", "case_runs", type_="check")
    op.drop_constraint("valid_memory_system_type", "memory_embeddings", type_="check")

    for table in ("conversations", "runs", "case_runs", "memory_embeddings"):
        op.alter_column(
            table,
            "system_type",
            existing_type=sa.String(length=32),
            type_=sa.String(length=16),
            existing_nullable=False,
        )

    op.create_check_constraint("valid_system_type", "conversations", f"system_type IN {_SYSTEMS_V1}")
    op.create_check_constraint("valid_run_system_type", "runs", f"system_type IN {_RUN_SYSTEMS_V1}")
    op.create_check_constraint("valid_case_run_system", "case_runs", f"system_type IN {_SYSTEMS_V1}")
    op.create_check_constraint("valid_memory_system_type", "memory_embeddings", f"system_type IN {_SYSTEMS_V1}")
