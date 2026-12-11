"""Module 3 authentication, server-side sessions, rate limits, and preference erasure fields.

Revision ID: 0002_module3_auth_controls
Revises: 0001_initial_schema
Create Date: 2026-12-07 01:45:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_module3_auth_controls"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Backfill any pre-existing Module 2 rows before making username required and case-insensitive unique.
    op.execute(
        sa.text(
            """
            UPDATE users
            SET username = lower(
                left(
                    regexp_replace(
                        COALESCE(NULLIF(trim(username), ''), split_part(email, '@', 1), 'user'),
                        '[^a-zA-Z0-9._-]+',
                        '_',
                        'g'
                    ),
                    48
                ) || '_' || replace(left(id::text, 8), '-', '')
            )
            WHERE username IS NULL OR trim(username) = ''
            """
        )
    )
    op.execute(sa.text("UPDATE users SET username = lower(trim(username))"))

    op.alter_column("users", "email", existing_type=sa.String(length=320), nullable=True)
    op.alter_column("users", "username", existing_type=sa.String(length=64), nullable=False)
    op.add_column(
        "users",
        sa.Column("memory_generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "users",
        sa.Column("preferences_cleared_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_users_positive_memory_generation"),
        "users",
        "memory_generation >= 1",
    )
    op.create_index(
        "uq_users_username_lower",
        "users",
        [sa.text("lower(username)")],
        unique=True,
    )

    op.add_column(
        "sessions",
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(sa.text("UPDATE sessions SET idle_expires_at = expires_at WHERE idle_expires_at IS NULL"))
    op.alter_column(
        "sessions",
        "idle_expires_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
    op.add_column(
        "sessions",
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.add_column(
        "messages",
        sa.Column(
            "state_extraction_eligible",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )

    op.create_table(
        "auth_rate_limits",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bucket_key", sa.String(length=255), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column(
            "window_started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f("ck_auth_rate_limits_nonneg_rate_limit_attempts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_rate_limits")),
        sa.UniqueConstraint("bucket_key", name=op.f("uq_auth_rate_limits_bucket_key")),
    )
    op.create_index("ix_auth_rate_limits_blocked", "auth_rate_limits", ["blocked_until"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_auth_rate_limits_blocked", table_name="auth_rate_limits", if_exists=True)
    op.drop_table("auth_rate_limits")
    op.drop_column("messages", "state_extraction_eligible")
    op.drop_column("sessions", "last_seen_at")
    op.drop_column("sessions", "idle_expires_at")
    op.drop_index("uq_users_username_lower", table_name="users")
    op.drop_constraint(op.f("ck_users_positive_memory_generation"), "users", type_="check")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "preferences_cleared_at")
    op.drop_column("users", "memory_generation")
    op.execute(
        sa.text(
            "UPDATE users SET email = username || '+' || left(id::text, 8) || '@local.invalid' WHERE email IS NULL"
        )
    )
    op.alter_column("users", "username", existing_type=sa.String(length=64), nullable=True)
    op.alter_column("users", "email", existing_type=sa.String(length=320), nullable=False)
