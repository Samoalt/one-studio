"""D1 (reworked after UX review): the agent-first processing experience, from Studio's own task records only.

For every operation Studio is doing for an office - reading documents, preparing forms, pricing, planning, assembling -
this says, from the backend's real records:
  - what it is, for which company and tender, and its meaningful stages (the stage reached is the one the running step
    last reported - never a simulated percentage);
  - when it was queued and started, how long it has been running, and when the worker last showed a sign of life
    (a progress report or its heartbeat);
  - its state: queued, running, stalled (no sign of life for STALL_SECONDS - the worker restarts it automatically),
    retrying (failed, queued for another attempt), failed (with the reason and a 'Try again'), completed (with a
    direct review link);
  - the previous result that stays on screen until the running operation finishes, so the two are never confused.
Nothing here is stored; the worker's heartbeat (Task.heartbeat_at) is the only liveness record."""
import re
from datetime import datetime, timedelta, timezone

from .models import Company, Job, QsRun, SubmissionRevision, Task, TechnicalRevision, Tender

STALL_SECONDS = 180
RECENT_MINUTES = 60
STAGE_LABEL = {"reading": "Reading", "thinking": "Thinking", "processing": "Processing", "checking": "Checking"}
KIND = {"ingest_company": ("reading", "Reading the company's documents"), "ingest_tender": ("reading", "Reading the tender documents"),
        "market_read": ("reading", "Reading the published tender"), "market_adopt": ("reading", "Taking in the tender's documents"),
        "prepare_initial": ("thinking", "Working out what the tender requires and preparing the forms"),
        "prepare_rerun": ("thinking", "Re-reading the requirements"), "prepare_followup": ("thinking", "Answering the tender's forms"),
        "recompile": ("processing", "Filling the forms from your records"), "qs_price": ("processing", "Pricing the bill of quantities"),
        "technical_propose": ("thinking", "Planning the works (Technical Agent)"),
        "submission_compile": ("processing", "Assembling the working draft"), "market_sync": ("reading", "Reading new tender notices")}
# each kind's meaningful stages, matched against the progress the running step itself reports
STAGES = {
    "qs_price": [("Sending the documents", r"^Sending"), ("QS engine: reading and matching the bill", r"^QS engine"),
                 ("Saving the priced bill", r"^Saving")],
    "submission_compile": [("Examining the response", r"^Examining"), ("Rendering forms and documents", r"^Rendering"),
                           ("Composing volumes and contents", r"^Composing"), ("Checking the assembled draft", r"^Checking|independent|assur")],
    "ingest_company": [("Reading the documents", r"^Reading document"), ("Extracting facts", r"^Extracting")],
}
REFINE = [(r"\b(read|extract|transcrib|ocr|scan|page \d+|ingest|index)", "reading"),
          (r"\b(check|examin|verif|audit|assur|validat|reconcil|compar)", "checking"),
          (r"\b(agent|propos|draft|writ|consider|reason|decid|plan)", "thinking"),
          (r"\b(pric|calculat|bind|compil|assembl|render|plac|fill|build|phas|compos|sav)", "processing")]


def _utc(d):
    return d.replace(tzinfo=d.tzinfo or timezone.utc) if d else None


def _iso(d):
    return _utc(d).isoformat() if d else None


def _stage(kind, progress):
    p = progress or ""
    if kind in STAGES:  # its named stages say where it is; the chip says what kind of work it is
        return KIND[kind][0]
    if not p.startswith("{"):
        for rx, st in REFINE:
            if re.search(rx, p, re.I):
                return st
    return KIND.get(kind, ("processing", ""))[0]


def _stages(kind, progress, state):
    """[(label, 'done'|'current'|'todo')] from the step's own last progress report (never simulated)."""
    named = STAGES.get(kind)
    if not named:
        return []
    cur = next((i for i, (_, rx) in enumerate(named) if re.search(rx, progress or "", re.I)), None)
    out = [("Queued", "done" if state != "queued" else "current")]
    for i, (label, _) in enumerate(named):
        if state == "completed":
            st = "done"
        elif state == "queued" or cur is None:
            st = "todo"
        else:
            st = "done" if i < cur else "current" if i == cur else "todo"
        out.append((label, st))
    out.append(("Ready for your review", "current" if state == "completed" else "todo"))
    return out


def _link(t):
    j = t.job_id
    p = t.payload or {}
    if t.kind == "qs_price":
        return f"/jobs/{j}/qs", "Review the priced bill"
    if t.kind == "technical_propose":
        return f"/jobs/{j}/technical", "Review the technical proposal"
    if t.kind == "submission_compile":
        return f"/jobs/{j}/submission?rid={p.get('revision_id')}", "Open the working draft"
    if t.kind == "ingest_company" and p.get("company_id"):
        return f"/companies/{p['company_id']}", "Review the company records"
    if t.kind == "ingest_tender" and p.get("tender_id"):
        return f"/tenders/{p['tender_id']}", "Review the tender"
    if j:
        return f"/jobs/{j}/forms", "Review the forms"
    return "/office", "Open"


def _previous(s, t):
    """The result already on screen that the running operation will replace."""
    if not t.job_id:
        return None
    if t.kind == "qs_price":
        run = s.query(QsRun).filter_by(job_id=t.job_id, status="completed").order_by(QsRun.id.desc()).first()
        if run:
            return f"Previous pricing: run {run.id}" + (f", KES {run.total:,.2f}" if run.total else "") + (
                f", {_utc(run.created_at):%d %b %H:%M} UTC" if run.created_at else "") + " - shown until this run finishes"
    if t.kind == "submission_compile":
        r = s.query(SubmissionRevision).filter(SubmissionRevision.job_id == t.job_id, SubmissionRevision.status == "compiled",
                                               SubmissionRevision.id != (t.payload or {}).get("revision_id")).order_by(SubmissionRevision.id.desc()).first()
        if r:
            return f"Previous working draft: revision {r.id} - still available until the new one is ready"
    if t.kind == "technical_propose":
        r = s.query(TechnicalRevision).filter_by(job_id=t.job_id).order_by(TechnicalRevision.id.desc()).first()
        if r:
            return f"Previous technical proposal: revision {r.revision} ({r.state}) - kept; the agent's work becomes a new revision"
    return None


def _scope_tasks(s, org: int, scope: dict | None, job_id: int | None):
    from . import office
    cids = set(office.company_ids(s, org, scope, include_archived=False))
    jobs = {j.id: j for j in s.query(Job).filter(Job.company_id.in_(cids or {0})).all() if office.job_allowed(s, j, scope)}
    tenders = {t.id for t in s.query(Tender).filter_by(org_id=org)}
    since = datetime.now(timezone.utc) - timedelta(minutes=RECENT_MINUTES)
    q = s.query(Task).filter((Task.status.in_(["pending", "running", "failed", "blocked_budget"])) | (Task.finished_at >= since))
    if job_id:
        q = q.filter(Task.job_id == job_id)
    out = []
    for t in q.order_by(Task.id.desc()).limit(300):
        p = t.payload or {}
        if t.job_id in jobs or (not t.job_id and (p.get("company_id") in cids or p.get("tender_id") in tenders)):
            out.append(t)
    return out, jobs


def operations(s, org: int, scope: dict | None = None, job_id: int | None = None) -> list[dict]:
    tasks, jobs = _scope_tasks(s, org, scope, job_id)
    now = datetime.now(timezone.utc)
    newest = {}  # a failure counts only while no later attempt of the same step succeeded or is running
    for t in tasks:
        newest.setdefault((t.kind, t.job_id, (t.payload or {}).get("company_id"), (t.payload or {}).get("tender_id")), t)
    names, ops = {}, []
    for t in tasks:
        k = (t.kind, t.job_id, (t.payload or {}).get("company_id"), (t.payload or {}).get("tender_id"))
        if t.status in ("failed", "blocked_budget") and newest[k] is not t:
            continue
        if t.status == "completed" and (not t.finished_at or _utc(t.finished_at) < now - timedelta(minutes=RECENT_MINUTES)):
            continue
        last = _utc(t.heartbeat_at) or _utc(t.started_at)
        if t.status == "running":
            state = "stalled" if last and (now - last).total_seconds() > STALL_SECONDS else "running"
        elif t.status == "pending":
            state = "retrying" if t.attempts and t.error else "queued"
        elif t.status == "completed":
            state = "completed"
        else:
            state = "failed"
        job = jobs.get(t.job_id)
        if job and job.id not in names:
            c, tn = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
            names[job.id] = f"{c.name if c else ''} · {(tn.title if tn else '')[:70]}"
        where = names.get(t.job_id) or ""
        if not where and (t.payload or {}).get("company_id"):
            c = s.get(Company, t.payload["company_id"])
            where = c.name if c else ""
        if not where and (t.payload or {}).get("tender_id"):
            tn = s.get(Tender, t.payload["tender_id"])
            where = (tn.title or "")[:80] if tn else ""
        link, review = _link(t)
        prog = t.progress if t.progress and not t.progress.startswith("{") else ""
        err = (t.error or "").strip().splitlines()[0][:240] if t.error else ""
        provider = err.startswith("[provider:")  # UX07: exhausted credit / rejected key - wording for customers, detail in diagnostics
        if provider:
            err = "processing service unavailable"
        ops.append(dict(
            id=t.id, kind=t.kind, title=KIND.get(t.kind, (None, t.kind.replace("_", " ").capitalize()))[1], where=where, job_id=t.job_id,
            state=state, stage=STAGE_LABEL[_stage(t.kind, prog)], stages=_stages(t.kind, prog, state),
            progress=prog if state != "completed" else "", queued_at=_iso(t.created_at), started_at=_iso(t.started_at),
            finished_at=_iso(t.finished_at), last_activity_at=_iso(last), attempts=t.attempts, max_attempts=t.max_attempts,
            error=err if state in ("failed", "retrying", "stalled") else "", link=link, review=review,
            previous=_previous(s, t) if state in ("queued", "running", "stalled", "retrying") else None,
            recover=state in ("failed", "stalled"), provider=provider,
            note={"stalled": f"No sign of life from the worker for over {STALL_SECONDS // 60} minutes. Studio restarts the step "
                             "automatically; you can also try again now.",
                  "retrying": f"Attempt {t.attempts} of {t.max_attempts} did not finish ({err or 'see details'}); Studio tries again automatically.",
                  "failed": ("Studio could not complete this operation because the processing service is temporarily unavailable. "
                             "Your documents and completed work have been retained. Studio does not retry this by itself; try "
                             "again once the service is restored.") if provider else
                            "Studio could not finish this step. This is Studio's own processing, not missing information from you.",
                  "queued": "Waiting for the worker to start it.", "running": "", "completed": "Finished."}[state]))
    order = {"running": 0, "stalled": 1, "retrying": 2, "queued": 3, "failed": 4, "completed": 5}
    return sorted(ops, key=lambda o: (order[o["state"]], -o["id"]))


def summary(ops: list[dict]) -> dict:
    return dict(active=sum(o["state"] in ("running", "stalled", "retrying", "queued") for o in ops),
                stalled=sum(o["state"] == "stalled" for o in ops), failed=sum(o["state"] == "failed" for o in ops),
                completed=sum(o["state"] == "completed" for o in ops))


def retry(s, org: int, task_id: int, actor: str) -> int:
    """Recovery: a failed or stalled step is queued again (never a duplicate of one already queued or running)."""
    o = next((x for x in operations(s, org) if x["id"] == task_id), None)
    if not o or not o["recover"]:
        raise ValueError("Only a failed or stalled step can be tried again")
    t = s.get(Task, task_id)
    same = s.query(Task).filter(Task.kind == t.kind, Task.job_id == t.job_id, Task.id != t.id, Task.status.in_(["pending", "running"])).all()
    own = lambda x: {k: v for k, v in (x.payload or {}).items() if not k.startswith("_")}  # noqa: E731  (attempt history aside)
    if [x for x in same if own(x) == own(t)]:
        raise ValueError("This step is already queued again")
    t.status, t.locked_by, t.max_attempts = "pending", None, max(t.max_attempts, t.attempts + 1)
    t.progress = f"Queued again by {actor}"[:300]
    if t.kind == "qs_price":
        run = s.get(QsRun, (t.payload or {}).get("run_id"))
        if run:
            run.status, run.error = "pending", None
    return t.id


def awaiting(s, job) -> list[dict]:
    """Outputs finished earlier that still wait for the customer's review."""
    out = []
    run = s.query(QsRun).filter_by(job_id=job.id, status="completed").order_by(QsRun.id.desc()).first()
    if run and not run.approved_at:
        none = ((run.summary or {}).get("by_status") or {}).get("none", 0)
        out.append(dict(title=f"Priced bill of quantities (run {run.id})", link=f"/jobs/{job.id}/qs",
                        detail=(f"{none} line(s) still need a rate; " if none else "") + "review the rates, then approve the total"))
    tr = s.query(TechnicalRevision).filter_by(job_id=job.id).order_by(TechnicalRevision.id.desc()).first()
    if tr is not None and tr.state != "approved":
        out.append(dict(title=f"Technical proposal (revision {tr.revision})", link=f"/jobs/{job.id}/technical",
                        detail="review and approve the programme, resources and documents"))
    sr = s.query(SubmissionRevision).filter_by(job_id=job.id).order_by(SubmissionRevision.id.desc()).first()
    if sr is not None and sr.status == "compiled":
        out.append(dict(title=f"Working draft (revision {sr.id})", link=f"/jobs/{job.id}/submission?rid={sr.id}&panel=actions",
                        detail="preview the PDF and the quality report"))
    return out


def job_activity(s, job) -> dict:
    """The workspace view: this tender's operations, and its finished outputs awaiting review."""
    ops = operations(s, s.get(Company, job.company_id).org_id, None, job.id)
    now = [dict(stage=o["stage"].lower(), label=o["stage"], title=o["title"], detail=o["progress"], task_id=o["id"])
           for o in ops if o["state"] in ("running", "queued", "stalled", "retrying")]
    return dict(ops=ops, awaiting=awaiting(s, job), now=now,
                ready=[dict(title=o["title"], detail=o["review"], link=o["link"]) for o in ops if o["state"] == "completed"] + awaiting(s, job),
                problems=[dict(title=o["title"], detail=f"{o['note']} ({o['error']})", link=o["link"]) for o in ops if o["state"] == "failed"],
                busy=bool(now))
