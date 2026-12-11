"""Module 12 follow-up: Enforce composite CaseRun -> principal -> owner -> conversation -> Run ownership integrity."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0012_module12_caserun_ownership"
down_revision = "0011_module12_experiments"
branch_labels = None
depends_on = None

_TRIGGER_FN_SQL = """
CREATE OR REPLACE FUNCTION fn_case_runs_verify_principal_scope()
RETURNS TRIGGER AS $$
DECLARE
    expected_scope TEXT;
    principal_rec RECORD;
    conv_rec RECORD;
    run_rec RECORD;
BEGIN
    expected_scope := left(NEW.experiment_id::text || ':' || NEW.system_type || ':' || NEW.case_id || ':r' || NEW.repetition::text, 128);

    IF NEW.eval_principal_user_id IS NOT NULL THEN
        SELECT id, is_evaluation_principal, experiment_owner_id, evaluation_scope
          INTO principal_rec
          FROM users
         WHERE id = NEW.eval_principal_user_id;

        IF NOT FOUND
           OR NOT principal_rec.is_evaluation_principal
           OR principal_rec.experiment_owner_id IS DISTINCT FROM NEW.user_id
           OR principal_rec.evaluation_scope IS DISTINCT FROM expected_scope THEN
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                MESSAGE = 'CaseRun eval_principal_user_id does not match experiment owner or (experiment, system, case, repetition) scope.';
        END IF;
    END IF;

    IF NEW.conversation_id IS NOT NULL THEN
        IF NEW.eval_principal_user_id IS NULL THEN
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                MESSAGE = 'CaseRun conversation_id requires eval_principal_user_id.';
        END IF;
        SELECT id, user_id, system_type
          INTO conv_rec
          FROM conversations
         WHERE id = NEW.conversation_id;

        IF NOT FOUND
           OR conv_rec.user_id IS DISTINCT FROM NEW.eval_principal_user_id
           OR conv_rec.system_type IS DISTINCT FROM NEW.system_type THEN
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                MESSAGE = 'CaseRun conversation_id does not belong to assigned eval_principal_user_id and system_type.';
        END IF;
    END IF;

    IF NEW.run_id IS NOT NULL THEN
        SELECT id, user_id, conversation_id, system_type
          INTO run_rec
          FROM runs
         WHERE id = NEW.run_id;

        IF NOT FOUND
           OR run_rec.user_id IS DISTINCT FROM NEW.eval_principal_user_id
           OR run_rec.conversation_id IS DISTINCT FROM NEW.conversation_id
           OR run_rec.system_type IS DISTINCT FROM NEW.system_type THEN
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                MESSAGE = 'CaseRun run_id must belong to eval_principal_user_id, conversation_id, and system_type.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_check_constraint(
        "eval_principal_requires_owner_scope",
        "users",
        "(NOT is_evaluation_principal) OR (experiment_owner_id IS NOT NULL AND evaluation_scope IS NOT NULL)",
    )
    op.create_unique_constraint("uq_users_id_eval_owner", "users", ["id", "experiment_owner_id"])
    op.create_unique_constraint("uq_runs_id_user_conv", "runs", ["id", "user_id", "conversation_id"])

    op.drop_constraint(
        op.f("fk_case_runs_eval_principal_user_id_users"),
        "case_runs",
        type_="foreignkey",
    )
    op.drop_constraint("fk_case_runs_run_id", "case_runs", type_="foreignkey")

    op.create_check_constraint(
        "caserun_run_requires_principal_conv",
        "case_runs",
        "run_id IS NULL OR (eval_principal_user_id IS NOT NULL AND conversation_id IS NOT NULL)",
    )
    op.create_foreign_key(
        "fk_case_runs_principal_owner",
        "case_runs",
        "users",
        ["eval_principal_user_id", "user_id"],
        ["id", "experiment_owner_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_case_runs_run_principal_conv",
        "case_runs",
        "runs",
        ["run_id", "eval_principal_user_id", "conversation_id"],
        ["id", "user_id", "conversation_id"],
        ondelete="RESTRICT",
    )

    op.get_bind().exec_driver_sql(_TRIGGER_FN_SQL)
    op.get_bind().exec_driver_sql(
        """
        CREATE TRIGGER trg_case_runs_verify_principal_scope
        BEFORE INSERT OR UPDATE OF eval_principal_user_id, conversation_id, run_id
        ON case_runs
        FOR EACH ROW
        EXECUTE FUNCTION fn_case_runs_verify_principal_scope();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_case_runs_verify_principal_scope ON case_runs;")
    op.execute("DROP FUNCTION IF EXISTS fn_case_runs_verify_principal_scope();")

    op.drop_constraint("fk_case_runs_run_principal_conv", "case_runs", type_="foreignkey")
    op.drop_constraint("fk_case_runs_principal_owner", "case_runs", type_="foreignkey")
    op.drop_constraint(
        op.f("ck_case_runs_caserun_run_requires_principal_conv"),
        "case_runs",
        type_="check",
    )
    op.create_foreign_key(
        "fk_case_runs_run_id",
        "case_runs",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_case_runs_eval_principal_user_id_users"),
        "case_runs",
        "users",
        ["eval_principal_user_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.drop_constraint("uq_runs_id_user_conv", "runs", type_="unique")
    op.drop_constraint("uq_users_id_eval_owner", "users", type_="unique")
    op.drop_constraint(
        op.f("ck_users_eval_principal_requires_owner_scope"),
        "users",
        type_="check",
    )
