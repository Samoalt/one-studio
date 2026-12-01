"""Real-world qualification D1: what Studio is doing on a tender, in the customer's words, on every workspace page -
reading, thinking, processing, checking - and what is ready for the customer to review. Derived from Studio's own
records (background tasks and their progress, the latest outputs awaiting review); nothing is simulated and no state
is stored here. Studio's own failures are shown as Studio's, never as the customer's task."""
import re
from datetime import datetime, timezone

from .models import QsRun, SubmissionRevision, Task, TechnicalRevision

STAGES = [("reading", "Reading"), ("thinking", "Thinking"), ("processing", "Processing"), ("checking", "Checking"),
          ("ready", "Ready for your review"), ("problem", "Studio problem")]
KIND = {"ingest_company": ("reading", "Reading the company's documents"), "ingest_tender": ("reading", "Reading the tender documents"),
        "market_read": ("reading", "Reading the published tender"), "market_adopt": ("reading", "Taking in the tender's documents"),
        "prepare_initial": ("thinking", "Working out what the tender requires"), "prepare_rerun": ("thinking", "Re-reading the requirements"),
        "prepare_followup": ("thinking", "Answering the tender's forms"), "recompile": ("processing", "Filling the forms from your records"),
        "qs_price": ("processing", "Pricing the bill of quantities"), "technical_propose": ("thinking", "Planning the works (Technical Agent)"),
        "submission_compile": ("processing", "Assembling the working draft"), "market_sync": ("reading", "Reading new tender notices")}
REFINE = [(r"\b(read|extract|transcrib|ocr|scan|page \d+|ingest|index)", "reading"),
          (r"\b(check|examin|verif|audit|assur|validat|reconcil|compar)", "checking"),
          (r"\b(agent|propos|draft|writ|consider|reason|decid|plan)", "thinking"),
          (r"\b(pric|calculat|bind|compil|assembl|render|plac|fill|build|phas)", "processing")]


def _stage(kind: str, progress: str | None) -> str:
    base = KIND.get(kind, ("processing", ""))[0]
    p = progress or ""
    if p.startswith("{"):
        return base
    for rx, st in REFINE:
        if re.search(rx, p, re.I):
            return st
    return base


def job_activity(s, job) -> dict:
    """{now: [...], ready: [...], problems: [...]} for one workspace: every task running or queued, the outputs that
    finished and wait for the customer, and Studio's failed processing (latest only)."""
    jid = job.id
    now, ready, problems = [], [], []
    tasks = s.query(Task).filter(Task.job_id == jid).order_by(Task.id.desc()).limit(40).all()
    for t in tasks:
        if t.status in ("pending", "running"):
            st = _stage(t.kind, t.progress)
            what = KIND.get(t.kind, (None, t.kind.replace("_", " ").capitalize()))[1]
            detail = t.progress if t.progress and not t.progress.startswith("{") else ("Queued - starts shortly" if t.status == "pending" else "")
            started = t.started_at
            mins = int((datetime.now(timezone.utc) - started.replace(tzinfo=started.tzinfo or timezone.utc)).total_seconds() // 60) if started else None
            now.append(dict(stage=st, label=dict(STAGES)[st], title=what, detail=detail[:200], minutes=mins, task_id=t.id))
    latest_failed = {}
    for t in tasks:
        if t.kind not in latest_failed:
            latest_failed[t.kind] = t
    for t in latest_failed.values():
        if t.status == "failed":
            problems.append(dict(stage="problem", label="Studio problem", title=KIND.get(t.kind, (None, t.kind.replace("_", " ")))[1],
                                 detail=f"Studio could not finish this step ({(t.error or '')[:140]}). This is Studio's own processing, "
                                        "not missing information from you.", link=f"/jobs/{jid}/advanced?tab=usage"))
    run = s.query(QsRun).filter_by(job_id=jid, status="completed").order_by(QsRun.id.desc()).first()
    if run and not run.approved_at:
        none = ((run.summary or {}).get("by_status") or {}).get("none", 0)
        ready.append(dict(stage="ready", label="Ready for your review", title=f"Priced bill of quantities (run {run.id})",
                          detail=(f"{none} line(s) still need a rate; " if none else "") + "review the rates, then approve the total",
                          link=f"/jobs/{jid}/qs"))
    tr = s.query(TechnicalRevision).filter_by(job_id=jid).order_by(TechnicalRevision.id.desc()).first()
    if tr is not None and tr.state != "approved":
        ready.append(dict(stage="ready", label="Ready for your review", title=f"Technical proposal (revision {tr.revision})",
                          detail="the programme, resources and documents Studio prepared: review and approve", link=f"/jobs/{jid}/technical"))
    sr = s.query(SubmissionRevision).filter_by(job_id=jid).order_by(SubmissionRevision.id.desc()).first()
    if sr is not None and sr.status == "compiled":
        q = ((sr.snapshot or {}).get("manifest") or {}).get("quality") or {}
        n = len(q.get("actions") or [])
        ready.append(dict(stage="ready", label="Ready for your review", title=f"Working draft (revision {sr.id})",
                          detail=(f"{n} open item(s) grouped by who resolves them; " if n else "") + "preview the PDF and the quality report",
                          link=f"/jobs/{jid}/submission?rid={sr.id}&panel=actions"))
    return dict(now=now, ready=ready, problems=problems, busy=bool(now))
