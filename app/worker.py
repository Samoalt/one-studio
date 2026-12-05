"""Durable workflow manager: claims pending tasks from the database and runs them.

Run with:  python -m app.worker
Tasks survive restarts: a task left 'running' by a dead worker is reclaimed once its heartbeat is older than
HEARTBEAT_STALE_MINUTES (a live worker beats every HEARTBEAT_SECONDS while a task runs, however long the task takes);
tasks from before heartbeats are reclaimed after STALE_MINUTES.
"""
import logging
import re
import os
import socket
import time
import traceback
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from .config import settings
from .db import engine, init_db, session_scope
from .llm import BudgetExceeded
from .models import Document, Job, Task

log = logging.getLogger("worker")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
STALE_MINUTES = 30
HEARTBEAT_SECONDS = 20
HEARTBEAT_STALE_MINUTES = 3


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
        "commercial_intel": lambda t, p: __import__("app.commercial", fromlist=["step"]).step(t, p),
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
    from . import contribution, extraction, kgraph
    cid = t.payload["company_id"]
    # CI10: the tender coverage before the run, so each document's recorded contribution can show what it changed
    try:
        prior = contribution.before(cid)
    except Exception:  # noqa: BLE001 - coverage is a report: it never stops the documents being read
        prior = {}
    try:
        out = extraction.ingest_company(cid, t.id, p)
    except Exception:
        # stopped part-way (the processing service stopped): what was read is kept - record what it contributed
        kgraph.derive_relationships(cid)
        try:
            with session_scope() as s:
                docs = [d.id for d in s.query(Document).filter_by(owner_type="company", owner_id=cid).all()
                        if (d.ingest or {}).get("done_pages") and not (d.ingest or {}).get("contribution")]
            contribution.record(cid, docs, prior)
        except Exception:  # noqa: BLE001
            pass
        raise
    kgraph.derive_relationships(cid)
    if out.get("documents"):
        try:
            rec = contribution.record(cid, out["documents"], prior)
            out["contributions"] = {str(k): contribution.text(v) for k, v in rec.items()}
        except Exception as e:  # noqa: BLE001
            out["contribution_error"] = str(e)[:200]
    out["documents"] = len(out.get("documents") or [])
    return out


def claim_next() -> Task | None:
    """Safe claiming: SKIP LOCKED on Postgres; a single conditional update elsewhere."""
    with session_scope() as s:
        now_ = datetime.now(timezone.utc)
        stale_before = now_ - timedelta(minutes=STALE_MINUTES)
        dead_before = now_ - timedelta(minutes=HEARTBEAT_STALE_MINUTES)
        s.query(Task).filter(Task.status == "running", Task.heartbeat_at.is_(None), Task.started_at < stale_before).update(
            {"status": "pending", "locked_by": None}, synchronize_session=False)
        s.query(Task).filter(Task.status == "running", Task.heartbeat_at.isnot(None), Task.heartbeat_at < dead_before).update(
            {"status": "pending", "locked_by": None, "progress": "Recovered: the worker stopped responding; restarting this step"},
            synchronize_session=False)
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
        t.started_at = t.heartbeat_at = datetime.now(timezone.utc)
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
                t.heartbeat_at = datetime.now(timezone.utc)
                # UX07: each new phase the step reports is kept with its real time (counters such as 'batch 3 of 9'
                # update the current phase in place), so Studio narrates the work from actual events
                log_ = list((t.payload or {}).get("_log") or [])
                shape = re.sub(r"\d[\d,.]*", "#", msg)[:120]
                if log_ and log_[-1].get("shape") == shape:
                    log_[-1] = dict(log_[-1], msg=msg[:240], last=t.heartbeat_at.isoformat())
                else:
                    log_.append(dict(at=t.heartbeat_at.isoformat(), msg=msg[:240], shape=shape, n=t.attempts))
                t.payload = dict(t.payload or {}, _log=log_[-40:])
    return report


def _heartbeat(task_id: int):
    """While a task runs (a long external call included), the worker records that it is alive: never a progress
    figure, only the time of its last sign of life. Returns stop()."""
    import threading
    stop = threading.Event()

    def beat():
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with session_scope() as s:
                    t = s.get(Task, task_id)
                    if t is None or t.status != "running":
                        return
                    t.heartbeat_at = datetime.now(timezone.utc)
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=beat, daemon=True).start()
    return stop.set


def _attempt(x: Task, outcome: str, error: str = "") -> None:
    """UX07: each attempt's real start, end and outcome are kept with the task, so a retried operation shows the
    duration of every earlier attempt (the task row itself holds only the latest start)."""
    hist = list((x.payload or {}).get("_attempts") or [])
    utc = lambda d: d.replace(tzinfo=d.tzinfo or timezone.utc).isoformat() if d else None  # noqa: E731
    hist.append(dict(n=x.attempts, queued=utc(x.created_at), started=utc(x.started_at),
                     ended=datetime.now(timezone.utc).isoformat(), outcome=outcome, error=(error or "").splitlines()[0][:200] if error else ""))
    x.payload = dict(x.payload or {}, _attempts=hist[-10:])


def run_task(t: Task) -> None:
    handler = _handlers().get(t.kind)
    stop_beat = _heartbeat(t.id)
    try:
        if handler is None:
            raise ValueError(f"Unknown task kind {t.kind}")
        result = handler(t, _progress(t.id))
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.status, x.finished_at, x.error = "completed", datetime.now(timezone.utc), None
            x.progress = str(result)[:300]
            _attempt(x, "completed")
    except BudgetExceeded as e:
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.status, x.error = "blocked_budget", str(e)
            if t.job_id:
                s.get(Job, t.job_id).status = "blocked_budget"
    except Exception as e:  # explicit errors; bounded retries
        log.exception("task %s failed", t.id)
        from .llm import provider_failure
        permanent = provider_failure(e) or (provider_failure(e.__cause__) if e.__cause__ else None)
        with session_scope() as s:
            x = s.get(Task, t.id)
            x.error = f"{permanent or e}\n{traceback.format_exc()[-1500:]}"
            # UX07: exhausted credit or a rejected key is not cured by retrying - no further automatic attempt
            x.status = "failed" if permanent else "pending" if x.attempts < x.max_attempts else "failed"
            if x.status == "failed":
                x.finished_at = datetime.now(timezone.utc)
            _attempt(x, "provider_unavailable" if permanent else "failed", str(permanent or e))
            if x.status == "failed" and t.job_id and t.kind not in ("submission_compile", "technical_propose"):
                s.get(Job, t.job_id).status = "error"
    finally:
        stop_beat()
    try:  # the records a task drives never stay 'running' after it stopped (a priced run, a compiled revision)
        from . import qs
        with session_scope() as s:
            qs.reconcile_runs(s, t.job_id)
    except Exception:  # noqa: BLE001
        log.exception("reconcile runs after task %s", t.id)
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
    last_market = last_com = 0.0
    while True:
        if time.time() - last_com > 20:  # COM09: collect stopped market searches and resume their pipelines - no browser needed
            last_com = time.time()
            try:
                from . import commercial
                commercial.tick()
            except Exception as e:  # noqa: BLE001
                log.warning("commercial tick failed: %s", e)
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
