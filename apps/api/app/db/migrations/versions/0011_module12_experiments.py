"""Module 12: Experiment runner manifest, isolation principals, and durable case-run tracking."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_module12_experiments"
down_revision = "0010_module10_worker_heartbeats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Server-managed non-login evaluation principals scoped to an experiment owner
    op.add_column(
        "users",
        sa.Column(
            "is_evaluation_principal",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "experiment_owner_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column("evaluation_scope", sa.String(length=128), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_users_experiment_owner_id_users"),
        "users",
        "users",
        ["experiment_owner_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_users_experiment_owner", "users", ["experiment_owner_id"], unique=False)

    # 2. Experiment release gates, frozen manifest, idempotency, and aggregate summary
    op.add_column(
        "experiments",
        sa.Column(
            "mode",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'development_smoke'"),
        ),
    )
    op.add_column(
        "experiments",
        sa.Column(
            "split",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'dev'"),
        ),
    )
    op.add_column(
        "experiments",
        sa.Column("dataset_release_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("model_digest", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column(
            "execution_seed",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("42"),
        ),
    )
    op.add_column(
        "experiments",
        sa.Column(
            "repetitions",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.add_column(
        "experiments",
        sa.Column("manifest_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("request_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "valid_experiment_mode",
        "experiments",
        "mode IN ('development_smoke', 'validation', 'research')",
    )
    op.create_check_constraint(
        "valid_experiment_split",
        "experiments",
        "split IN ('dev', 'validation', 'held_out_candidate')",
    )
    op.create_check_constraint(
        "positive_experiment_repetitions",
        "experiments",
        "repetitions >= 1",
    )
    op.create_unique_constraint(
        "uq_experiments_user_idem",
        "experiments",
        ["user_id", "idempotency_key"],
    )

    # 3. CaseRun isolated principal/conversation linkage, blocked/cancelled statuses, ordering
    op.add_column(
        "case_runs",
        sa.Column("execution_order", sa.Integer(), nullable=True),
    )
    op.add_column(
        "case_runs",
        sa.Column(
            "is_warmup",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "case_runs",
        sa.Column("eval_principal_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "case_runs",
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "case_runs",
        sa.Column(
            "attempt_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "case_runs",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "case_runs",
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_case_runs_eval_principal_user_id_users"),
        "case_runs",
        "users",
        ["eval_principal_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("fk_case_runs_run_user", "case_runs", type_="foreignkey")
    op.create_foreign_key(
        "fk_case_runs_run_id",
        "case_runs",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint(
        op.f("ck_case_runs_valid_case_run_status"),
        "case_runs",
        type_="check",
    )
    op.create_check_constraint(
        "valid_case_run_status",
        "case_runs",
        "status IN ('pending', 'running', 'completed', 'failed', 'blocked', 'cancelled')",
    )
    op.create_index(
        "ix_case_runs_exp_order",
        "case_runs",
        ["experiment_id", "execution_order", "turn_number"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_case_runs_exp_order", table_name="case_runs")
    op.execute(
        "UPDATE case_runs SET status = 'failed' WHERE status IN ('blocked', 'cancelled')"
    )
    op.drop_constraint(
        op.f("ck_case_runs_valid_case_run_status"),
        "case_runs",
        type_="check",
    )
    op.create_check_constraint(
        "valid_case_run_status",
        "case_runs",
        "status IN ('pending', 'running', 'completed', 'failed')",
    )
    op.execute(
        "UPDATE case_runs SET run_id = NULL WHERE run_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.id = case_runs.run_id AND r.user_id = case_runs.user_id)"
    )
    op.drop_constraint("fk_case_runs_run_id", "case_runs", type_="foreignkey")
    op.create_foreign_key(
        "fk_case_runs_run_user",
        "case_runs",
        "runs",
        ["run_id", "user_id"],
        ["id", "user_id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        op.f("fk_case_runs_eval_principal_user_id_users"),
        "case_runs",
        type_="foreignkey",
    )
    op.drop_column("case_runs", "finished_at")
    op.drop_column("case_runs", "started_at")
    op.drop_column("case_runs", "attempt_count")
    op.drop_column("case_runs", "conversation_id")
    op.drop_column("case_runs", "eval_principal_user_id")
    op.drop_column("case_runs", "is_warmup")
    op.drop_column("case_runs", "execution_order")

    op.drop_constraint("uq_experiments_user_idem", "experiments", type_="unique")
    op.drop_constraint(
        op.f("ck_experiments_positive_experiment_repetitions"),
        "experiments",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_experiments_valid_experiment_split"),
        "experiments",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_experiments_valid_experiment_mode"),
        "experiments",
        type_="check",
    )
    op.drop_column("experiments", "error_message")
    op.drop_column("experiments", "cancellation_requested_at")
    op.drop_column("experiments", "request_hash")
    op.drop_column("experiments", "idempotency_key")
    op.drop_column("experiments", "summary_json")
    op.drop_column("experiments", "manifest_json")
    op.drop_column("experiments", "repetitions")
    op.drop_column("experiments", "execution_seed")
    op.drop_column("experiments", "model_digest")
    op.drop_column("experiments", "dataset_release_version")
    op.drop_column("experiments", "split")
    op.drop_column("experiments", "mode")

    op.drop_index("ix_users_experiment_owner", table_name="users")
    op.drop_constraint(op.f("fk_users_experiment_owner_id_users"), "users", type_="foreignkey")
    op.drop_column("users", "evaluation_scope")
    op.drop_column("users", "experiment_owner_id")
    op.drop_column("users", "is_evaluation_principal")
