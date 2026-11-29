"""Durable workflow manager: claims pending tasks from the database and runs them.

Run with:  python -m app.worker
Tasks survive restarts: a task left 'running' by a dead worker is reclaimed after STALE_MINUTES.
"""
import logging
import os
import socket
import time
import traceback
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from .config import settings
from .db import engine, init_db, session_scope
from .llm import BudgetExceeded
from .models import Job, Task

log = logging.getLogger("worker")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
STALE_MINUTES = 30


def _handlers():
    from . import extraction, preparation, qs

    return {
        "ingest_company": lambda t, p: _ingest_company(t, p),
        "ingest_tender": lambda t, p: extraction.ingest_tender(t.payload["tender_id"], t.id, p),
        "prepare_initial": lambda t, p: preparation.prepare_initial(t.job_id, t.id, p),
        "prepare_rerun": lambda t, p: preparation.prepare_rerun(t.job_id, t.id, p),
        "recompile": lambda t, p: preparation.recompile(t.job_id, t.id, p),
        "prepare_followup": lambda t, p: preparation.prepare_followup(t.job_id, t.id, p, (t.payload or {}).get("keys")),
        "qs_price": lambda t, p: qs.price_task(t, p),
        "technical_propose": lambda t, p: _technical(t, p),
        "submission_compile": lambda t, p: _submission(t, p),
        "market_sync": lambda t, p: _market_sync(t, p),
        "market_read": lambda t, p: _market_read(t, p),
        "market_adopt": lambda t, p: _market_adopt(t, p),
    }


def _market_sync(t, p):
    from . import market
    for kind in (t.payload or {}).get("kinds") or ["tenders"]:
        market.sync(kind, p)


def _market_read(t, p):
    from . import market
    market.read_tender(int(t.payload["market_id"]))


def _market_adopt(t, p):
    from . import market_routes
    market_routes.adopt_documents(int(t.payload["tender_id"]), int(t.payload["market_id"]), p)


def _submission(t, p):
    from .submission import compile_task
    return compile_task(t, p)


def _technical(t, p):
    from .technical_studio import propose_task
    return propose_task(t, p)


def _ingest_company(t, p):
    """The engine reads the new documents; then the knowledge graph gives new facts their entities and refreshes the
    relationships (progressive onboarding: any documents, any order)."""
    from . import extraction, kgraph
    out = extraction.ingest_company(t.payload["company_id"], t.id, p)
    kgraph.derive_relationships(t.payload["company_id"])
    return out


def claim_next() -> Task | None:
    """Safe claiming: SKIP LOCKED on Postgres; a single conditional update elsewhere."""
    with session_scope() as s:
        stale_before = datetime.now(timezone.utc) - timedelta(minutes=STALE_MINUTES)
        s.query(Task).filter(Task.status == "running", Task.started_at < stale_before).update(
            {"status": "pending", "locked_by": None}, synchronize_session=False)
        if engine.dialect.name == "postgresql":
            row = s.execute(text(
                "SELECT id FROM tasks WHERE status='pending' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1")).first()
            if not row:
                return None
            t = s.get(Task, row[0])
        else:
            t = s.query(Task).filter_by(status="pending").order_by(Task.id).first()
            if not t:
                return None
            n = s.query(Task).filter_by(id=t.id, status="pending").update({"status": "running"}, synchronize_session=False)
            if not n:
                return None
        t.status, t.locked_by = "running", WORKER_ID
        t.started_at = datetime.now(timezone.utc)
        t.attempts += 1
        s.flush()
        s.expunge(t)
        return t


def _progress(task_id: int):
    def report(msg: str):
        with session_scope() as s:
            t = s.get(Task, task_id)
            if t:
                t.progress = msg[:300]
    return report


def run_task(t: Task) -> None:
    handler = _handlers().get(t.kind)
    try:
        if handler is None:
            raise ValueError(f"Unknown task kind {t.kind}")
        result = handler(t, _progress(t.id))
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.status, x.finished_at, x.error = "completed", datetime.now(timezone.utc), None
            x.progress = str(result)[:300]
    except BudgetExceeded as e:
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.status, x.error = "blocked_budget", str(e)
            if t.job_id:
                s.get(Job, t.job_id).status = "blocked_budget"
    except Exception as e:  # explicit errors; bounded retries
        log.exception("task %s failed", t.id)
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.error = f"{e}\n{traceback.format_exc()[-1500:]}"
            x.status = "pending" if x.attempts < x.max_attempts else "failed"
            if x.status == "failed" and t.job_id and t.kind not in ("submission_compile", "technical_propose"):
                s.get(Job, t.job_id).status = "error"
    try:  # Build 6: every finished task moves the AutoCompile projects it belongs to
        from .autocompile import after_task
        after_task(t)
    except Exception:  # noqa: BLE001
        log.exception("autocompile after task %s", t.id)


def run_pending(limit: int = 100) -> int:
    """Run queued tasks inline (used by tests and the 'run now' dev path)."""
    n = 0
    while n < limit:
        t = claim_next()
        if not t:
            break
        run_task(t)
        n += 1
    return n


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for _ in range(30):
        try:
            init_db()
            break
        except Exception as e:
            log.info("waiting for database: %s", e)
            time.sleep(2)
    log.info("worker %s started", WORKER_ID)
    last_market = 0.0
    while True:
        t = claim_next()
        if t:
            log.info("running task %s %s", t.id, t.kind)
            run_task(t)
        else:
            if time.time() - last_market > 60:  # 1.8.2: keep the tender market current while idle
                last_market = time.time()
                try:
                    from . import market
                    r = market.tick()
                    if r and r != "disabled" and not r.startswith("read 0"):
                        log.info("market: %s", r)
                except Exception as e:
                    log.warning("market tick failed: %s", e)
            time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    main()
