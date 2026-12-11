"""CLI entrypoint to run the AURA document ingestion worker process."""

from __future__ import annotations

import argparse
import logging
import signal
import threading

from app.core.config import get_settings
from app.db.session import dispose_engines, get_session_factory
from app.worker.document_worker import default_worker_id, run_worker_loop


def main() -> int:
    parser = argparse.ArgumentParser(description="AURA durable document ingestion worker")
    parser.add_argument("--once", action="store_true", help="Process pending cleanups/jobs once and exit.")
    parser.add_argument("--worker-id", default=None, help="Explicit worker identifier for leases.")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    settings = get_settings()
    session_factory = get_session_factory(settings)
    stop_event = threading.Event()

    def _handle_sig(_signum, _frame) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        run_worker_loop(
            session_factory,
            settings=settings,
            worker_id=args.worker_id or default_worker_id(),
            stop_event=stop_event,
            once=args.once,
        )
    finally:
        dispose_engines()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
