"""Review worker process: `python -m app.worker`  (12-factor VIII/IX).

Polls the job queue and runs reviews. Starts fast, and on SIGTERM/SIGINT finishes the current
job and exits (graceful shutdown). Run several workers to scale out.
"""
import json
import logging
import os
import signal
import threading
import traceback
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

from app.logging_config import setup_logging  # noqa: E402

setup_logging()

from app.database import SessionLocal  # noqa: E402
from app.job_queue import claim_next_job, mark_done, mark_failed, recover_stale_jobs  # noqa: E402
from app.review_service import process_pr_review  # noqa: E402

logger = logging.getLogger("app.worker")

POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", "2"))


def run_worker(stop: Optional[threading.Event] = None) -> None:
    """Main loop. Exits when `stop` is set (after the current job completes)."""
    stop = stop or threading.Event()
    if not SessionLocal:
        logger.error("DATABASE_URL is not configured; the worker needs the job queue database.")
        return

    logger.info("Worker started (poll every %ss).", POLL_SECONDS)
    while not stop.is_set():
        db = SessionLocal()
        try:
            recover_stale_jobs(db)
            job = claim_next_job(db)
            job_id = job.id if job else None
            payload_json = job.payload if job else None
        except Exception:
            db.rollback()
            logger.exception("Queue error")
            job_id = payload_json = None
        finally:
            db.close()

        if job_id is None:
            stop.wait(POLL_SECONDS)
            continue

        logger.info("Processing job %s", job_id)
        try:
            process_pr_review(json.loads(payload_json))
            outcome, error = "done", None
        except Exception as exc:
            logger.error("Job %s failed: %s", job_id, exc)
            logger.debug(traceback.format_exc())
            outcome, error = "failed", f"{type(exc).__name__}: {exc}"

        db = SessionLocal()
        try:
            if outcome == "done":
                mark_done(db, job_id)
            else:
                mark_failed(db, job_id, error)
        except Exception:
            db.rollback()
            logger.exception("Could not update job %s", job_id)
        finally:
            db.close()

    logger.info("Worker stopped.")


def main() -> None:
    stop = threading.Event()

    def _handle(signum, _frame):
        logger.info("Signal %s received; finishing current job then shutting down.", signum)
        stop.set()

    signal.signal(signal.SIGINT, _handle)
    signal.signal(signal.SIGTERM, _handle)
    run_worker(stop)


if __name__ == "__main__":
    main()
