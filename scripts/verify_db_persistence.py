"""Disposable live persistence verification script for Module 2 (Section 10).

Usage (from d:\\AURA\\apps\\api):
  1. Seed disposable verification records:
       python -m uv run python ../../scripts/verify_db_persistence.py seed
  2. Restart PostgreSQL container WITHOUT deleting its volume:
       docker compose -f d:\\AURA\\infra\\docker-compose.yml restart postgres
  3. Verify records survive restart and clean up only the verification records:
       python -m uv run python ../../scripts/verify_db_persistence.py verify-and-clean
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1] / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from sqlalchemy import delete, select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.coordination import append_conversation_message, create_state_item_atomic  # noqa: E402
from app.db.models import Conversation, Message, StateEvent, StateItem, Task, User  # noqa: E402
from app.db.session import get_session_factory, transaction_scope  # noqa: E402

MARKER_EMAIL = "module2_persistence_check@aura.local"
MARKER_TITLE = "Module 2 Restart Persistence Check"


def seed_records() -> None:
    factory = get_session_factory(get_settings())
    with factory() as session, transaction_scope(session):
        existing = session.execute(
            select(User).where(User.email == MARKER_EMAIL)
        ).scalar_one_or_none()
        if existing is not None:
            raise RuntimeError(
                f"Verification user {MARKER_EMAIL} already exists; run verify-and-clean first."
            )

        user = User(
            email=MARKER_EMAIL,
            username="module2_verify",
            password_hash="not_a_real_hash",
        )
        session.add(user)
        session.flush()

        conv = Conversation(user_id=user.id, system_type="aura", title=MARKER_TITLE)
        session.add(conv)
        session.flush()

        task = Task(user_id=user.id, conversation_id=conv.id, goal="Verify restart persistence")
        session.add(task)
        session.flush()

        msg = append_conversation_message(
            session,
            user_id=user.id,
            conversation_id=conv.id,
            role="user",
            content="Please remember I prefer concise answers for this task.",
        )

        item, event = create_state_item_atomic(
            session,
            user_id=user.id,
            field_key="answer_length",
            value_json="concise",
            scope="task",
            origin="explicit",
            reason="Module 2 restart persistence verification",
            conversation_id=conv.id,
            task_id=task.id,
            source_message_id=msg.id,
        )
        print(
            f"SEEDED user={user.id} conv={conv.id} task={task.id} "
            f"msg={msg.id} state_item={item.id} state_event={event.id}"
        )


def verify_and_clean() -> None:
    factory = get_session_factory(get_settings())
    with factory() as session, transaction_scope(session):
        user = session.execute(
            select(User).where(User.email == MARKER_EMAIL)
        ).scalar_one_or_none()
        if user is None:
            raise RuntimeError("Verification user not found after database restart.")

        conv = session.execute(
            select(Conversation).where(
                Conversation.user_id == user.id, Conversation.title == MARKER_TITLE
            )
        ).scalar_one()
        task = session.execute(
            select(Task).where(Task.user_id == user.id, Task.conversation_id == conv.id)
        ).scalar_one()
        msg = session.execute(
            select(Message).where(Message.user_id == user.id, Message.conversation_id == conv.id)
        ).scalar_one()
        item = session.execute(
            select(StateItem).where(StateItem.user_id == user.id, StateItem.task_id == task.id)
        ).scalar_one()
        event = session.execute(
            select(StateEvent).where(StateEvent.user_id == user.id, StateEvent.state_item_id == item.id)
        ).scalar_one()

        assert item.value_json == "concise"
        assert item.scope == "task"
        assert msg.sequence_num == 1
        assert event.operation == "create"

        print(
            f"VERIFIED user={user.id} conv={conv.id} task={task.id} "
            f"msg={msg.id} state_item={item.id} state_event={event.id}"
        )

        # Clean up ONLY the disposable verification records in FK-safe order
        session.execute(delete(StateEvent).where(StateEvent.user_id == user.id))
        session.execute(delete(StateItem).where(StateItem.user_id == user.id))
        session.execute(delete(Message).where(Message.user_id == user.id))
        session.execute(delete(Task).where(Task.user_id == user.id))
        session.execute(delete(Conversation).where(Conversation.user_id == user.id))
        session.execute(delete(User).where(User.id == user.id))
        print("CLEANED verification records cleanly.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Module 2 DB restart persistence verification")
    parser.add_argument("phase", choices=["seed", "verify-and-clean"])
    args = parser.parse_args()
    if args.phase == "seed":
        seed_records()
    else:
        verify_and_clean()


if __name__ == "__main__":
    main()
