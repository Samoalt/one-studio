"""UX07 — the Agent Command Centre: Studio's one read model over the production records.

Studio and Your Office are two interaction models over the same state. This module adds no engine, no store and no
second orchestrator: it reads the project (AutoCompile's state machine), the tasks the worker runs (with their real
queue, start, finish and attempt times and the phases each step reported), the tender, the Company Master, the pricing
runs, the technical revisions and the compiled submission revisions, and presents them as

  agents        six specialist roles over the existing task kinds (Tender Intelligence, Company Intelligence,
                Commercial, Technical, Examiner, Compiler) - their lifecycle state, current operation, real elapsed
                times, outcomes and actual findings
  narrative     the story of the work in customer language, each line backed by a recorded event
  decisions     what Studio needs, classified by ownership: a customer decision, information or evidence, a
                professional review, or Studio's own processing issue (never the customer's to solve)
  deliverables  the actual generated documents with revision, status, approval and preview/download links
  readiness     the working draft's state; eligibility and final release come from the UX03 assessment

Read-only. Calls no AI. Customer actions go through the existing endpoints (answers, documents, approvals, retry)."""
from __future__ import annotations

import ast
import re
from datetime import datetime, timezone

from .models import (Company, CompanyFact, Document, Form, Job, Project, Question, QsRun, Response, SubmissionRevision, Task,
                     TechnicalRevision, Tender)

ACTIVE = ("pending", "running")
AGENTS = [  # key, name, glyph, task kinds, AutoCompile steps, what it waits for when nothing has started
    ("tender", "Tender Intelligence", "▤", ("ingest_tender", "market_read", "market_adopt", "prepare_initial", "prepare_rerun"),
     ("tender", "requirements"), "the tender documents"),
    ("company", "Company Intelligence", "◎", ("ingest_company", "recompile", "prepare_followup"), ("company", "evidence", "forms"),
     "company documents or details"),
    ("commercial", "Commercial", "▦", ("qs_price", "commercial_intel"), ("pricing",), "the tender to be read and the bill of quantities found"),
    # COM09.1: the Market Rate Agent - the research the Commercial Agent coordinates, shown as its own agent (no tasks of
    # its own: its state is the research policy, ledger and the QS service's searches; see commercial.market_view)
    ("market", "Market Rate", "◈", (), (), "the bill to be priced: research is only for what the rate book and the Price Index cannot price"),
    ("technical", "Technical", "▧", ("technical_propose",), ("technical",), "the bill of quantities: the work packages come from it"),
    ("examiner", "Examiner", "◇", (), ("examiner",), "the prescribed forms to be prepared"),
    ("compiler", "Compiler", "▱", ("submission_compile",), ("submission",), "the prescribed forms to be prepared"),
]
NAME = {a[0]: a[1] for a in AGENTS}
KIND_AGENT = {k: a[0] for a in AGENTS for k in a[3]}
STATE_LABEL = {"processing": "Processing", "queued": "Queued", "waiting": "Waiting for dependencies", "needs_customer": "Needs you",
               "needs_review": "Needs specialist review", "failed": "Interrupted", "completed": "Completed", "not_applicable": "Not needed"}
# the phases each step reports (worker progress), in the customer's words: (pattern, statement)
TELL = {
    "ingest_tender": [(r"^Reading document", "I'm reading your tender documents"), (r"^Mapping", "I'm mapping the tender's sections"),
                      (r"particulars", "I'm extracting the tender's particulars"), (r"form", "I'm identifying the prescribed forms"),
                      (r"criteri|requirement", "I'm identifying the tender's requirements")],
    "prepare_initial": [(r".", "I'm identifying the tender's mandatory requirements and prescribed forms")],
    "prepare_rerun": [(r".", "I'm re-reading the tender's requirements")],
    "ingest_company": [(r"^Reading document", "I'm reading your company documents"), (r"^Extracting", "I'm extracting facts from your company records")],
    "recompile": [(r".", "I'm filling your tender forms from your company records")],
    "prepare_followup": [(r".", "I'm completing the forms with your answers")],
    "commercial_intel": [(r"^Reading the unresolved", "I'm checking the Price Index for the outstanding items"),
                         (r"^Applying", "I'm applying prices from existing intelligence"), (r"^Researching", "I'm researching market prices")],
    "qs_price": [(r"^Sending", "I'm sending your bill of quantities to the pricing engine"),
                 (r"^QS engine", "I'm matching your BoQ items against construction rates"), (r"^Saving", "I'm saving the priced bill")],
    "technical_propose": [(r"sequenc|overall", "I'm calculating the programme's dependencies"), (r"document|section", "I'm writing your technical documents"),
                          (r".", "I'm organising your construction work packages")],
    "submission_compile": [(r"^Examining", "I'm checking your response against the tender"), (r"^Rendering", "I'm rendering your forms and documents"),
                           (r"^Composing", "I'm assembling your working draft"), (r"^Checking|independent|assur", "I'm checking the assembled draft")],
    "market_read": [(r".", "I'm reading the published tender notice")], "market_adopt": [(r".", "I'm taking in the tender's documents")],
}
START = {"ingest_tender": "I'm reading your tender documents", "ingest_company": "I'm learning about your company",
         "qs_price": "I'm preparing to price your bill of quantities", "commercial_intel": "I'm working on the unresolved prices", "technical_propose": "I'm organising your construction work packages",
         "submission_compile": "I'm putting your working draft together", "prepare_initial": "I'm identifying what the tender asks for",
         "prepare_rerun": "I'm re-reading the tender's requirements", "recompile": "I'm filling your tender forms",
         "prepare_followup": "I'm completing the forms with your answers", "market_read": "I'm reading the published tender",
         "market_adopt": "I'm taking in the tender's documents"}
EXAMINING = re.compile(r"^Examining|^Checking|independent|assur", re.I)


def _utc(d):
    return d.replace(tzinfo=d.tzinfo or timezone.utc) if d else None


def _iso(d):
    d = _utc(d)
    return d.isoformat() if d else None


def _parse(at):
    try:
        return _utc(datetime.fromisoformat(at)) if at else None
    except ValueError:
        return None


def _result(t) -> dict:
    """The dict a finished step returned (the worker keeps its repr as the final progress)."""
    if t.status != "completed" or not t.progress or not t.progress.startswith("{"):
        return {}
    try:
        v = ast.literal_eval(t.progress)
        return v if isinstance(v, dict) else {}
    except (ValueError, SyntaxError):
        return {}


def _tell(kind, msg):
    for pat, say in TELL.get(kind, []):
        if re.search(pat, msg or "", re.I):
            return say
    return START.get(kind, "I'm working on your tender")


def _project_tasks(s, p) -> list:
    """Every step the worker ran for this project: its workspace, its tender (and earlier versions of it) and its company."""
    tids = {p.tender_id}
    t = s.get(Tender, p.tender_id)
    while t is not None and (t.office or {}).get("previous_version"):
        tids.add(t.office["previous_version"])
        t = s.get(Tender, t.office["previous_version"])
    jobs = {p.job_id} | set((p.intake or {}).get("_previous_jobs") or [])
    jobs.discard(None)
    out = []
    for x in s.query(Task).order_by(Task.id.desc()).limit(600):
        pl = x.payload or {}
        if (x.job_id and x.job_id in jobs) or (not x.job_id and (pl.get("tender_id") in tids or pl.get("company_id") == p.company_id)):
            out.append(x)
    return out


def _timing(t, now) -> dict:
    """Real timings from the task record: queue time and execution time of the current attempt, and every earlier
    attempt (kept by the worker), never browser uptime."""
    created, started, finished = _utc(t.created_at), _utc(t.started_at), _utc(t.finished_at)
    hist = [a for a in (t.payload or {}).get("_attempts") or [] if a.get("outcome") != "completed"]
    previous = []
    for a in hist:
        st, en = _parse(a.get("started")), _parse(a.get("ended"))
        if st and en:
            previous.append(dict(n=a.get("n"), seconds=max(0, int((en - st).total_seconds())), outcome=a.get("outcome")))
    if t.status == "pending":  # queued (or queued again for a retry): the earlier attempt is in previous_attempts
        started = None
    queue = None
    if created and t.attempts <= 1:  # time from queueing to the first start (or still waiting)
        queue = max(0, int(((started or now) - created).total_seconds()))
    return dict(queued_at=_iso(created), started_at=_iso(started) if t.status != "pending" else None,
                finished_at=_iso(finished) if t.status in ("completed", "failed", "blocked_budget") else None,
                queue_seconds=queue, previous_attempts=previous,
                run_seconds=int(((finished if t.status in ("completed", "failed", "blocked_budget") and finished else now) - started).total_seconds())
                if started and t.status != "pending" else None)


def _provider(t) -> bool:
    return str(t.error or "").startswith("[provider:")


def _counter(msg):
    m = re.search(r"(\d+) of (\d+)", msg or "")
    return dict(done=int(m.group(1)) - 1, total=int(m.group(2))) if m else None


# ------------------------------------------------------------------ the agents' facts (actual records, never estimates)
def _facts(s, p, j, t, c) -> dict:
    from .readiness import company_coverage, source_basis
    tdocs = s.query(Document).filter_by(owner_type="tender", owner_id=t.id).all()
    src = source_basis(s, t)
    forms = s.query(Form).filter_by(tender_id=t.id).all()
    bidder = [f for f in forms if f.status != "routed"]
    tender = dict(files=len(tdocs), pages=sum(d.page_count or 0 for d in tdocs), reference=t.reference, read=src["read"],
                  instructions=src["instructions"], boq=src["boq"], sections=src.get("sections") or [], forms=len(bidder),
                  routed=len(forms) - len(bidder), version=t.version)
    cov = company_coverage(s, c.id)
    nfacts = s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).count()
    cdocs = s.query(Document).filter_by(owner_type="company", owner_id=c.id).all()
    conflicting = s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, review_status="conflicting").count()
    company = dict(facts=nfacts, documents=len(cdocs), unread=sum(1 for d in cdocs if d.status not in ("facts_extracted", "facts_partial", "unreadable")),
                   domains=sum(1 for d in cov["domains"] if d["state"] != "missing"), domain_total=len(cov["domains"]),
                   conflicting=conflicting)
    out = dict(tender=tender, company=company, commercial=None, technical=None, draft=None, examiner=None, market=None, stage=j.stage if j else None)
    if not j:
        return out
    from . import commercial as _com
    out["market"] = _com.market_view(s, j)
    from . import qs as qsmod
    run = qsmod.latest_run(s, j.id)
    if run:
        summ = run.summary or {}
        bs = summ.get("by_status") or {}
        rec = summ.get("reconciliation") or {}
        fnd = rec.get("findings") or []
        payable = sum(v for k, v in bs.items() if k not in ("descriptive",))
        out["commercial"] = dict(
            run=run.id, status=run.status, total=run.total, region=run.region, approved=bool(run.approved_at), payable=payable,
            priced=payable - bs.get("none", 0) - bs.get("included", 0) if bs else None, unpriced=bs.get("none", 0),
            closest=bs.get("closest", 0), sources={k: v for k, v in bs.items() if k not in ("none", "descriptive")},
            bills=len(rec.get("summary_bills") or []), reconciled=bool(rec.get("complete")) and not any(f.get("severity") in ("blocking", "critical") for f in fnd),
            blocking=[f.get("code") for f in fnd if f.get("severity") in ("blocking", "critical")],
            review=sum(1 for f in fnd if f.get("severity") == "review"), firm_pct=summ.get("firm_value_pct"),
            additions=[dict(name=a.get("name"), amount=a.get("amount")) for a in summ.get("additions") or []],
            error=(run.error or "")[:200], previous_job=run.job_id != j.id)
        from . import commercial as com
        out["commercial"]["pipeline"] = com.view(s, j)
    tr = s.query(TechnicalRevision).filter_by(job_id=j.id).order_by(TechnicalRevision.revision.desc()).first()
    if tr:
        res, model = tr.result or {}, tr.model or {}
        acts = model.get("activities") or []
        fnd = res.get("findings") or []
        rec = res.get("cost_reconciliation") or {}
        out["technical"] = dict(
            revision=tr.revision, state=tr.state, packages=len(acts), working_days=res.get("working_days"),
            contract=(res.get("contract") or {}).get("workdays"), dependencies=sum(len(a.get("predecessors") or []) for a in acts),
            resources=len({x.get("resource_id") for a in acts for x in a.get("allocations") or []}),
            documents=sum(1 for v in (model.get("documents") or {}).values() if str(v or "").strip()),
            blocking=sorted({f["code"] for f in fnd if f.get("severity") == "blocking"}),
            no_duration=sum(1 for f in fnd if f.get("code") == "duration"), attention=sum(1 for f in fnd if f.get("severity") == "attention"),
            reconciles=rec.get("reconciles"), unscheduled=rec.get("unscheduled"))
    rev = s.query(SubmissionRevision).filter_by(job_id=j.id).order_by(SubmissionRevision.id.desc()).first()
    done = s.query(SubmissionRevision).filter_by(job_id=j.id, status="compiled").order_by(SubmissionRevision.id.desc()).first()
    if done:
        from . import submission as sub
        snap = done.snapshot or {}
        ex, man = snap.get("examiner") or {}, snap.get("manifest") or {}
        vols = man.get("draft_volumes") or []
        pages = man.get("draft_pages") or []
        f = ex.get("findings") or []
        ev = [e.kind for e in sub.events(s, done)]
        try:
            fresh = sub.source_state(s, j, c, t) == ex.get("source_state")
        except Exception:  # noqa: BLE001
            fresh = True
        ia = man.get("independent_assurance") or {}
        out["draft"] = dict(revision=done.id, pages=sum(v.get("pages", 0) for v in vols), volumes=[dict(name=v["name"], pages=v["pages"]) for v in vols],
                            sections=len(pages), forms=sum(1 for x in pages if x.get("section") == "forms"),
                            evidence=sum(1 for x in pages if x.get("section") in ("mandatory", "qualification", "evidence")),
                            placeholders=sum(1 for x in pages if (x.get("source") or {}).get("placeholder")), fresh=fresh,
                            approved="execution_approved" in ev, released="final_released" in ev,
                            at=_iso(done.completed_at or done.created_at), first=dict(name=vols[0]["name"]) if vols else None)
        out["examiner"] = dict(revision=done.id, blocking=sum(1 for x in f if x["severity"] == "blocking"),
                               exceptions=sum(1 for x in f if x["severity"] == "exception"), total=len(f),
                               assurance=dict(blocking=ia.get("blocking_findings"), review=ia.get("review_findings"),
                                              unchecked=ia.get("stages_not_run") or [], certified=bool(ia.get("submission_certified"))) if ia else None,
                               can_execute=ex.get("can_prepare_execution"))
    if rev and rev.status not in ("compiled",) and (not done or rev.id != done.id):
        out["compiling"] = dict(revision=rev.id, status=rev.status, error=(rev.error or "")[:200])
    return out


def _subops(cm: dict, pl: dict, price_tasks: list, now) -> list[dict]:
    """The Commercial Agent's specialist operations (presentation categories over the existing services), each with the
    real times recorded for it and the figures its execution produced."""
    c, ph = pl.get("counts") or {}, pl.get("phases") or {}

    def span(p):
        st, en = _parse((p or {}).get("started_at")), _parse((p or {}).get("finished_at"))
        return dict(started_at=_iso(st), seconds=int(((en or now) - st).total_seconds()) if st else None, running=bool(st and not en))
    t = price_tasks[0] if price_tasks else None
    eng = _timing(t, now) if t else {}
    eng_span = dict(started_at=eng.get("started_at"), seconds=eng.get("run_seconds"), running=bool(t and t.status == "running"))
    live = pl.get("live")
    rs = span(ph.get("research"))
    if live:
        rs = dict(started_at=live["started_at"], seconds=int((now - _parse(live["started_at"])).total_seconds()), running=True)
    return [
        dict(name="BoQ Intelligence", detail=f"{c.get('payable') or '—'} payable line(s) read from the bills", **eng_span),
        dict(name="Rate-book matching", detail=f"{c.get('initial_priced') or 0} priced from the rate book ({c.get('closest') or 0} by closest match)", **eng_span),
        dict(name="Price Index retrieval", detail=f"{(ph.get('index') or {}).get('found', 0)} item(s) with compatible existing prices; "
                                                  f"{c.get('index_applied') or 0} applied", **span(ph.get("index"))),
        dict(name="Market Rate Agent", detail=(f"{c.get('groups') or 0} distinct specification(s) researched; {c.get('observations') or 0} observation(s) saved"
                                               if c.get("groups") else "not started: " + (pl.get("pause_reason") or "no product gap needed research")), **rs),
        dict(name="Commercial reconciliation", detail=("complete" if (pl.get("reconciliation") or {}).get("complete") and not (pl.get("reconciliation") or {}).get("blocking")
                                                       else f"{len((pl.get('reconciliation') or {}).get('blocking') or []) or 'some'} item(s) open for the QS") if pl.get("reconciliation") else "after the prices are settled",
             **span(ph.get("reconcile"))),
    ]


MARKET_CARD_STATE = {"researching": "processing", "queued": "queued", "awaiting_authorisation": "needs_customer", "paused": "needs_customer",
                     "budget_exhausted": "needs_customer", "interrupted": "failed", "completed": "completed", "idle": "waiting"}


def _market_agent(facts, now) -> dict:
    """The Market Rate Agent's card: always shown, from the research's actual state (never a second execution path)."""
    mv = (facts or {}).get("market") or dict(state="idle", label="Idle", reason="The preparation workspace is not open yet", metrics={},
                                             spent={}, policy={}, remaining_budget={}, events=[], stage="")
    m = mv.get("metrics") or {}
    out = dict(key="market", name=NAME["market"], glyph="◈", state=MARKET_CARD_STATE[mv["state"]], market_state=mv["state"],
               market_label=mv["label"], operation=mv.get("stage") or mv.get("reason") or "", waiting_for=mv.get("reason") or "",
               progress=None, task_id=None, recover=False, provider=False, timing=None, events=len(mv.get("events") or []),
               metric=(f"{m.get('observations', 0)} observation(s)" if m.get("observations") else
                       f"{m.get('waiting', 0)} line(s) to research" if m.get("waiting") else None),
               metric_label=(f"{m.get('verified', 0)} verified · {m.get('specifications', 0)} specification(s) researched"
                             if m.get("observations") else f"{m.get('eligible', 0)} eligible product line(s)" if m.get("eligible") else ""),
               outcome=mv.get("reason") or "", findings=[], wide=True, market=mv, needs=[])
    lv = mv.get("live")
    if lv:
        p = mv.get("progress") or {}
        out.update(timing=dict(queued_at=lv["started_at"], started_at=lv["started_at"], finished_at=None, queue_seconds=0,
                               previous_attempts=[], run_seconds=None),
                   progress=dict(done=p.get("done") or 0, total=p["total"]) if p.get("total") else None)
    out["findings"] = [x for x in [
        m.get("index_matches") and f"{m['index_matches']} line(s) answered from the existing Price Index (no research)",
        m.get("applied") and f"{m['applied']} provisional rate(s) applied from research (not approved)",
        m.get("proposed") and f"{m['proposed']} researched price(s) proposed for your review",
        m.get("quotations") and f"{m['quotations']} item(s) need a supplier quotation"] if x]
    return out


def _agent(key, tasks, steps, facts, now) -> dict:
    if key == "market":
        return _market_agent(facts, now)
    name = NAME[key]
    glyph, kinds, skeys, waits_for = next((a[2], a[3], a[4], a[5]) for a in AGENTS if a[0] == key)
    mine = [t for t in tasks if t.kind in kinds] if key != "examiner" else [t for t in tasks if t.kind == "submission_compile"]
    st = [steps.get(k) for k in skeys if steps.get(k)]
    out = dict(key=key, name=name, glyph=glyph, state="waiting", operation="", waiting_for="", progress=None, task_id=None,
               metric=None, metric_label="", outcome="", findings=[], recover=False, provider=False, timing=None, events=0)
    live = next((t for t in mine if t.status in ACTIVE), None)
    # the Examiner and the Compiler share one worker step: the step's own reported phase says which is at work
    if live is not None and key in ("examiner", "compiler") and live.status == "running":
        examining = bool(EXAMINING.search(live.progress or ""))
        if (key == "examiner") != examining:
            live = None
            out.update(state="waiting", waiting_for="the examination to finish" if key == "compiler" else "the draft to be assembled",
                       timing=_timing(mine[0], now) if mine else None, phase_wait=True)
    elif live is not None and key == "examiner":
        live = None
        out.update(state="queued", waiting_for="the working draft's assembly to start")
    last = mine[0] if mine else None
    out["events"] = sum(len((t.payload or {}).get("_log") or []) for t in mine)
    f = facts
    # outcomes: actual records
    if key == "tender":
        tf = f["tender"]
        out.update(metric=f"{tf['pages']} pages" if tf["files"] else None, metric_label=f"{tf['files']} file(s) read" if tf["read"] else f"{tf['files']} file(s)")
        if tf["read"]:
            out["outcome"] = (f"{tf['forms']} prescribed form(s), {tf['routed']} routed section(s)" if tf["instructions"] else
                              "Bill of quantities identified; the main tender instructions are missing")
            out["findings"] = [x for x in [tf["reference"] and f"Reference {tf['reference']}",
                                           "Sections read: " + ", ".join(s_.replace("_", " ") for s_ in tf["sections"]) if tf["sections"] else "",
                                           not tf["instructions"] and "Requirements and forms unknown until the main tender is added"] if x]
    elif key == "company":
        cf = f["company"]
        out.update(metric=f"{cf['facts']} records" if cf["facts"] else None, metric_label=f"from {cf['documents']} document(s)",
                   outcome=f"{cf['domains']} of {cf['domain_total']} kinds of company information on record" if cf["facts"] else "")
        out["findings"] = [x for x in [cf["unread"] and f"{cf['unread']} document(s) not yet read",
                                       cf["conflicting"] and f"{cf['conflicting']} record(s) disagree between documents: identity review needed"] if x]
    elif key == "commercial" and f.get("commercial"):
        cm = f["commercial"]
        if cm["status"] == "completed":
            out.update(metric=f"KES {cm['total']:,.2f}" if cm["total"] is not None else None,
                       metric_label=f"{cm['priced']} / {cm['payable']} payable lines priced" if cm["priced"] is not None else "",
                       outcome=("Approved" if cm["approved"] else "Provisional - awaiting your review") + ("" if cm["reconciled"] else " · reconciliation open"),
                       progress=dict(done=cm["priced"], total=cm["payable"]) if cm["payable"] else None)
            out["findings"] = [x for x in [cm["region"] and f"{cm['region']} rates", cm["bills"] and f"{cm['bills']} bill(s) on the grand summary",
                                           cm["unpriced"] and f"{cm['unpriced']} payable line(s) need specialist pricing",
                                           cm["closest"] and f"{cm['closest']} line(s) priced from the closest match",
                                           cm["blocking"] and "Reconciliation: " + ", ".join(x.replace("_", " ") for x in cm["blocking"][:3]),
                                           cm["additions"] and "Reserves: " + ", ".join(f"{a['name']} KES {a['amount']:,.2f}" for a in cm["additions"] if a.get("amount") is not None),
                                           cm["previous_job"] and "Carried over from the earlier tender version (same bill): not priced twice"] if x]
        pl = cm.get("pipeline")
        if pl:
            out["subops"] = _subops(cm, pl, [t for t in mine if t.kind == "qs_price"], now)
            c = pl.get("counts") or {}
            out["findings"] = [x for x in [
                c.get("index_applied") and f"{c['index_applied']} line(s) priced from existing price intelligence",
                c.get("groups") and f"{c['groups']} distinct product specification(s) researched",
                c.get("observations") and f"{c['observations']} supplier price observation(s) saved to the Price Index",
                c.get("research_applied") and f"{c['research_applied']} provisional rate(s) applied from research",
                c.get("proposals") and f"{c['proposals']} price(s) proposed for your review",
                c.get("quotations") and f"{c['quotations']} item(s) need a supplier quotation",
                pl.get("pause_reason") and f"Paused: {pl['pause_reason']}"] if x] + out["findings"][:3]
            if pl.get("live") and not any(t.status in ACTIVE for t in mine):
                # the Market Rate Agent is at work (its own card and the thinking strip show it); the Commercial Agent,
                # its coordinator, resumes pricing and reconciliation when the batch is in
                out.update(state="waiting", task_id=None, recover=False, waiting_for="the Market Rate Agent's research batch: "
                           "I apply, reconcile and refresh the outputs once its evidence is in")
                return out
    elif key == "technical" and f.get("technical"):
        tc = f["technical"]
        out.update(metric=f"{tc['working_days']} working days" if tc["working_days"] else None,
                   metric_label=f"{tc['packages']} work package(s)" + (f" · contract {tc['contract']} days" if tc["contract"] else " · contract period not established"),
                   outcome=f"Revision {tc['revision']} · " + ("approved" if tc["state"] == "approved" else "provisional"))
        out["findings"] = [x for x in [f"{tc['dependencies']} dependencies, {tc['resources']} resources, {tc['documents']} document(s) written",
                                       tc["no_duration"] and f"{tc['no_duration']} work package(s) without a duration: programme provisional",
                                       tc["blocking"] and "Outstanding: " + ", ".join(x.replace("_", " ") for x in tc["blocking"][:4]),
                                       tc["reconciles"] is False and "Cash flow does not reconcile with the priced bill"] if x]
    elif key == "examiner" and f.get("examiner"):
        ex = f["examiner"]
        ia = ex.get("assurance")
        out.update(metric=f"{ex['blocking']} blocking", metric_label=f"{ex['exceptions']} to resolve · revision {ex['revision']}",
                   outcome="Production examination" + (f"; independent assurance: {ia['blocking'] or 0} blocking, {ia['review'] or 0} for review"
                                                        f"{', not certified' if not ia['certified'] else ''}" if ia else ""))
        out["findings"] = [x for x in [ia and ia["unchecked"] and "Not checked: " + ", ".join(str(u).replace("_", " ") for u in ia["unchecked"][:4])] if x]
    elif key == "compiler" and f.get("draft"):
        d = f["draft"]
        out.update(metric=f"{d['pages']} pages", metric_label=f"Working draft · revision {d['revision']}",
                   outcome=("Released" if d["released"] else "Approved for execution" if d["approved"] else "Draft available")
                   + ("" if d["fresh"] else " · outdated: your records changed"))
        out["findings"] = [x for x in [f"{d['sections']} section(s), {d['forms']} form section(s), {len(d['volumes'])} volume(s)",
                                       d["placeholders"] and f"{d['placeholders']} section(s) still a placeholder for a missing document"] if x]
    # lifecycle state from the real tasks and AutoCompile's steps
    if live is not None:
        state = "processing" if live.status == "running" else "queued"
        stalled = live.status == "running" and live.heartbeat_at and (now - _utc(live.heartbeat_at)).total_seconds() > 180
        log_ = (live.payload or {}).get("_log") or []
        op = _tell(live.kind, live.progress or (log_[-1]["msg"] if log_ else ""))
        out.update(state="failed" if stalled else state, task_id=live.id, timing=_timing(live, now),
                   operation=op if state == "processing" else ("Waiting for the worker to start" if not live.attempts else
                                                               f"Retrying after attempt {live.attempts} of {live.max_attempts}"),
                   detail=(live.progress or "")[:200] if live.progress and not live.progress.startswith("{") else "",
                   progress=_counter(live.progress) or (out["progress"] if state == "processing" else None),
                   recover=bool(stalled), interrupted="No sign of life from the worker for over 3 minutes: Studio restarts it automatically." if stalled else "")
        return out
    if last is not None and last.status in ("failed", "blocked_budget"):
        prov = _provider(last)
        out.update(state="failed", task_id=last.id, timing=_timing(last, now), recover=True, provider=prov,
                   operation="Studio could not complete this operation because the processing service is temporarily unavailable. "
                             "Your documents and completed work have been retained." if prov else
                   "Studio could not finish this step (its own processing, not missing information from you). Completed work is kept.")
        return out
    if out.get("phase_wait"):  # the other half of the shared step is at work: this one waits for it
        return out
    if last is not None:
        out["timing"] = _timing(last, now)
    statuses = [x["status"] for x in st]
    if st and all(x == "skipped" for x in statuses):
        out.update(state="not_applicable", operation=st[0].get("detail") or "Not part of this preparation.")
    elif "failed" in statuses:
        out.update(state="failed", operation=next(x["detail"] for x in st if x["status"] == "failed"), recover=False)
    elif "running" in statuses:
        out.update(state="queued", operation=next(x["detail"] for x in st if x["status"] == "running"))
    elif "needs_you" in statuses:
        x = next(x for x in st if x["status"] == "needs_you")
        review = key in ("commercial", "technical", "examiner") and any(re.search(r"approve|review", n, re.I) for n in x.get("needs") or [x.get("detail", "")])
        out.update(state="needs_review" if review else "needs_customer", operation=x.get("detail") or "", needs=x.get("needs") or [])
    elif "waiting" in statuses:
        out.update(state="waiting", waiting_for=next(x["detail"] for x in st if x["status"] == "waiting"))
    elif st and all(x in ("done", "skipped") for x in statuses):
        out["state"] = "completed"
    elif not st:
        if f.get("stage") == "A" and key in ("commercial", "examiner", "compiler"):
            waits_for = "your answers to the open questions: the forms workspace is prepared from them" + (
                ", then pricing starts" if key == "commercial" else "")
        out.update(state="waiting", waiting_for=out.get("waiting_for") or waits_for)
    # an outcome with an unresolved professional issue is not a plain completion
    if out["state"] == "completed":
        if key == "commercial" and f.get("commercial") and (f["commercial"]["blocking"] or f["commercial"]["unpriced"]):
            out["state"] = "needs_review"
            out["operation"] = "Unpriced or unreconciled items need a quantity surveyor's resolution before the price can be approved."
        if key == "technical" and f.get("technical") and f["technical"]["blocking"]:
            out["state"] = "needs_review"
            out["operation"] = "The programme is provisional: unresolved durations or sequencing need a planner's review."
    return out


# ------------------------------------------------------------------ the story of the work
def narrative(s, p, j, tasks, facts) -> list[dict]:
    ev = []

    def add(at, agent, title, detail="", tone="ok"):
        if at:
            ev.append(dict(at=at if isinstance(at, str) else _iso(at), agent=agent, title=title, detail=detail, tone=tone))

    latest = {}
    for t in tasks:
        latest.setdefault(t.kind, t)
    for t in tasks:
        agent = NAME.get(KIND_AGENT.get(t.kind, ""), "Studio")
        log_ = (t.payload or {}).get("_log") or []
        said = set()
        for i, e in enumerate(log_):
            say = _tell(t.kind, e.get("msg"))
            if t.kind == "submission_compile" and EXAMINING.search(e.get("msg") or ""):
                agent_ = NAME["examiner"]
            else:
                agent_ = agent
            if say in said:
                continue
            said.add(say)
            add(e.get("at"), agent_, say, "", "ok" if t.status != "running" or i < len(log_) - 1 else "live")
        if not log_ and t.started_at:
            add(t.started_at, agent, START.get(t.kind, "I'm working on your tender"), "", "live" if t.status == "running" else "ok")
        fails = [a for a in (t.payload or {}).get("_attempts") or [] if a.get("outcome") in ("failed", "provider_unavailable")]
        if fails and t.status != "completed":
            a = fails[-1]
            if a.get("outcome") == "provider_unavailable":
                add(a.get("ended"), agent, "I need the processing service to continue",
                    "The processing service is temporarily unavailable. Your documents and completed work have been retained.", "fail")
            else:
                add(a.get("ended"), agent, f"I hit a problem and will retry (attempt {len(fails)})" if t.status in ACTIVE else "I could not finish this step",
                    "Studio's own processing - not missing information from you.", "fail")
        if t.status == "completed" and t.finished_at:
            r, is_latest = _result(t), latest.get(t.kind) is t
            title, detail = _outcome(t.kind, r, facts if is_latest else None)
            if title:
                add(t.finished_at, agent, title, detail, "ok")
    for r in s.query(Response).filter(Response.job_id.in_([x for x in [p.job_id] + list((p.intake or {}).get("_previous_jobs") or []) if x])).all() if p.job_id else []:
        if r.respondent == "customer":
            q = s.get(Question, r.question_id)
            add(r.created_at, "You", "You answered: " + ((q.text if q else r.question_key) or "")[:120], "", "you")
    for m in p.messages or []:
        add(m.get("at"), "You", "Your instruction", m.get("text", "")[:300], "you")
        if m.get("at") and m.get("outcome"):
            add(m["at"], "Studio", m["outcome"], "", "ok")
    if j:
        for run in s.query(QsRun).filter(QsRun.job_id == j.id, QsRun.approved_at.isnot(None)):
            add(run.approved_at, "You", f"You approved the priced bill (run {run.id})", "", "you")
        for tr in s.query(TechnicalRevision).filter_by(job_id=j.id, origin="approval"):
            add(tr.created_at, "You", f"You approved the technical proposal (revision {tr.revision})", "", "you")
    pl = ((facts or {}).get("commercial") or {}).get("pipeline") or {}
    for e in pl.get("events") or []:
        who = "You" if e.get("kind") == "you" else NAME["market"] if re.search(r"research|supplier|web search|observation|batch", e.get("text", ""), re.I) \
            else NAME["commercial"]
        add(e.get("at"), who, e.get("text", ""), "",
            {"live": "ok", "fail": "fail", "pending": "pending", "you": "you"}.get(e.get("kind"), "ok"))
    for key, st in (p.steps or {}).items():
        if st.get("status") == "needs_you" and st.get("at"):
            need = (st.get("needs") or [""])[0]
            add(st["at"], "Studio", "I need you before continuing this part of the work" if need else st.get("title", ""), need or st.get("detail", ""), "pending")
    ev.sort(key=lambda e: e["at"])
    return ev[-120:]


def _outcome(kind, r, f) -> tuple[str, str]:
    if kind == "ingest_tender":
        if f and f["tender"]["read"] and not f["tender"]["instructions"]:
            return "I need the main tender instructions", (f"I read {f['tender']['pages']} pages and found a bill of quantities, but no "
                                                           "instructions, evaluation criteria or prescribed forms. Pricing can continue.")
        return "I've read your tender", (f"{f['tender']['files']} file(s), {f['tender']['pages']} pages." if f else "")
    if kind == "prepare_initial":
        return "I've identified the tender's requirements", (f"{f['tender']['forms']} prescribed form(s) for you to complete." if f else "")
    if kind == "ingest_company":
        n = r.get("new_facts")
        per = [v for v in (r.get("contributions") or {}).values() if v]
        return ("I've found useful company information" if n else "I've read your company documents"), (
            (f"{n} new fact(s) verified against the page they came from." if n is not None else "")
            + (" " + "; ".join(per[:3]) + "." if per else ""))
    if kind in ("recompile", "prepare_followup"):
        return "I've filled your forms from your records", ""
    if kind == "qs_price":
        if f and f.get("commercial") and f["commercial"]["status"] == "completed":
            cm = f["commercial"]
            return "I've priced your bill of quantities", (f"{cm['priced']} of {cm['payable']} payable lines priced"
                                                           + (f"; {cm['unpriced']} need specialist pricing" if cm["unpriced"] else "") + ".")
        return "I've priced your bill of quantities", ""
    if kind == "technical_propose":
        if f and f.get("technical"):
            tc = f["technical"]
            return "I've drafted your programme", f"{tc['packages']} work packages · {tc['working_days'] or '—'} working days (provisional until approved)."
        return "I've drafted your programme", ""
    if kind == "submission_compile":
        if f and f.get("draft"):
            d, ex = f["draft"], f.get("examiner") or {}
            return "I've prepared your working draft", (f"Revision {d['revision']}, {d['pages']} pages. {ex.get('blocking', 0)} blocking finding(s) "
                                                        "to resolve before final release.")
        return "I've prepared your working draft", ""
    if kind in ("market_read", "market_adopt"):
        return "I've taken in the published tender", ""
    return "", ""


# ------------------------------------------------------------------ what Studio needs, by ownership
EVIDENCE_DOMAINS = ("requirements", "evidence", "qualification", "financial", "forms", "personnel", "experience", "equipment")
REVIEW_DOMAINS = ("pricing", "commercial", "boq", "technical", "programme", "clarifications")
SYSTEM_TEXT = re.compile(r"unavailable|invalid|could not|failed|error|not reachable|outside workspace|reference invalid", re.I)


def decisions(s, p, j, tasks, agents, facts) -> list[dict]:
    from . import preparation as prep
    out, seen = [], set()

    def add(kind, priority, title, why, agent, action, key=None):
        k = key or re.sub(r"\W+", " ", title.lower()).strip()[:90]
        if k in seen:
            return
        seen.add(k)
        out.append(dict(key=k, kind=kind, priority=priority, title=title, why=why, agent=agent, action=action))

    # A - decisions only the customer can make (UX09: typed decisions, answered inline with structured controls). A
    # question that does not apply, duplicates another or cannot be answered meaningfully yet is not listed.
    if j:
        from . import decisions as dec
        resp = prep.latest_responses(s, j.id)
        tf = prep.tender_facts(s, j.tender_id)
        nominated = any(k.startswith("key_personnel:") for k in resp) or s.query(Question).filter(
            Question.job_id == j.id, Question.question_key.like("key_personnel:%"), Question.suggested.isnot(None)).count() > 0
        for q in s.query(Question).filter(Question.job_id == j.id, Question.status.in_(["unanswered", "proposed"])).order_by(Question.stage, Question.order):
            ok, _why = dec.gate(q.question_key, q, resp, tf, nominated)
            if not ok:
                continue
            sp = dec.spec(q.question_key)
            full = q.help_text or ("The prescribed forms are prepared once you answer." if q.stage == "A" else "Needed for the forms of your final tender.")
            add("decision", "operation" if q.stage == "A" or sp.get("blocking") == "processing" else "release", q.text,
                full, NAME.get({"Technical": "technical", "Commercial": "commercial", "Tender Intelligence": "tender",
                                "Examiner": "examiner"}.get(sp.get("agent"), "company"), NAME["company"]),
                dict(type="decision", key=q.question_key, question=q.id, response=sp["response"], legal=bool(sp.get("legal")),
                     answer_type=q.answer_type, options=q.options or [], suggested=q.suggested,
                     state="recommended" if q.suggested is not None else "outstanding"),
                key=f"q{q.id}")
    # the needs AutoCompile reported, routed to the action that resolves them
    for skey, st in (p.steps or {}).items():
        if skey == "forms":  # the forms step's needs are the open questions, already listed above as inline decisions
            continue
        for n in st.get("needs") or []:
            low = n.lower()
            if "main tender" in low or "upload the tender" in low:
                add("evidence", "release", "Supply the main tender instructions", "Eligibility and the prescribed forms cannot be assessed from "
                    "a bill of quantities alone. Commercial and provisional technical work continue meanwhile.", NAME["tender"],
                    dict(type="upload", target="main_tender"), key="main_tender")
            elif "approve the priced boq" in low and facts.get("commercial"):
                cm = facts["commercial"]
                add("review", "review", "Review and approve the priced bill of quantities",
                    f"KES {cm['total']:,.2f} provisional" + (f"; {cm['unpriced']} line(s) unpriced" if cm["unpriced"] else "") +
                    ("; reconciliation open" if not cm["reconciled"] else "") + ". Approval sets the tender price on the Form of Tender.",
                    NAME["commercial"], dict(type="approve", what="commercial", run=cm["run"], blocked=bool(cm["unpriced"] or not cm["reconciled"])),
                    key="approve_commercial")
            elif "approve the technical" in low and facts.get("technical"):
                tc = facts["technical"]
                add("review", "review", "Review and approve the technical proposal",
                    f"Revision {tc['revision']}: {tc['packages']} work packages, {tc['working_days'] or '—'} working days"
                    + (f"; {tc['no_duration']} package(s) without a duration" if tc["no_duration"] else "") + ".",
                    NAME["technical"], dict(type="approve", what="technical", revision=tc["revision"], blocked=bool(tc["blocking"])),
                    key="approve_technical")
            elif "region" in low:
                add("decision", "operation", "Confirm the pricing region", st.get("detail", ""), NAME["commercial"],
                    dict(type="office", path=f"/jobs/{p.job_id}/qs" if p.job_id else "/office", label="Choose the region"), key="region")
            elif "rate book" in low:
                add("evidence", "operation", "Add a rate book", "Studio prices the bill of quantities from your rate book.", NAME["commercial"],
                    dict(type="office", path="/rate-books", label="Rate books"), key="ratebook")
            elif "company document" in low:
                add("evidence", "optional", "Add company documents or details", st.get("detail", ""), NAME["company"],
                    dict(type="upload", target="company_evidence"), key="company_docs")
            elif "price the boq" in low and "again" not in low:
                add("review", "operation", "Start pricing the bill of quantities", st.get("detail", ""), NAME["commercial"],
                    dict(type="office", path=f"/jobs/{p.job_id}/qs" if p.job_id else "/office", label="Pricing workspace"), key="price")
            elif low.strip() == "draft the technical proposal":
                add("review", "operation", "Start the Technical Agent", st.get("detail", ""), NAME["technical"],
                    dict(type="office", path=f"/jobs/{p.job_id}/technical" if p.job_id else "/office", label="Technical workspace"), key="tech_start")
    pl = (facts.get("commercial") or {}).get("pipeline") if facts.get("commercial") else None
    mv = facts.get("market") or {}
    if mv.get("can_authorise") and mv.get("state") in ("awaiting_authorisation", "budget_exhausted", "paused", "interrupted") and p.job_id:
        # COM09.1: a customer decision in the prominent attention area - not buried under professional review
        need = (mv.get("metrics") or {}).get("waiting") or 0
        sp = mv.get("spent") or {}
        resume = mv["state"] == "paused" and (mv.get("policy") or {}).get("paused")
        add("decision", "operation", "Resume market research" if resume else "Authorise market research" if not (mv.get("policy") or {}).get("authorised")
            else "Authorise additional market research",
            (mv.get("reason") or (f"{need} product line(s) have no usable price in the Price Index" if need else "")).rstrip(".") +
            ". The Market Rate Agent researches them in bounded batches within the limits you set" +
            (f" (spent so far: {sp.get('web_searches', 0)} web searches, {sp.get('tokens', 0):,} tokens)" if sp.get("tokens") else "") +
            "; nothing it finds is applied unless it meets every evidence rule, and applied prices stay provisional.", "Market Rate Agent",
            dict(type="authorise", policy=mv.get("policy") or {}, spent=sp, resume=bool(resume)), key="authorise_research")
    if pl and p.job_id:
        cats = pl.get("by_category") or {}
        props = (pl.get("counts") or {}).get("proposals") or 0
        if props:
            add("review", "review", f"Review {props} proposed price(s)", "Prices the evidence supports but not strongly enough to apply "
                "automatically (uncertain identity, VAT basis, supply-only, another market). A quantity surveyor's decision.",
                NAME["commercial"], dict(type="office", path=f"/jobs/{p.job_id}/qs/market", label="Review proposed prices"), key="review_proposals")
        q = cats.get("quotation_required", 0)
        if q:
            add("evidence", "release", f"{q} item(s) need a supplier quotation", "No published price was found for them; a supplier's "
                "quotation (or a QS rate) completes the bill.", NAME["commercial"],
                dict(type="office", path=f"/jobs/{p.job_id}/qs", label="Enter quotations"), key="quotations")
    # D - Studio's own processing issues: recovery, never the customer's fault
    for a in agents:
        if a["state"] == "failed" and a.get("task_id"):
            add("system", "recovery", f"{a['name']}: operation interrupted",
                a["operation"] + (" Studio does not retry this by itself." if a.get("provider") else ""), a["name"],
                dict(type="retry", task=a["task_id"], label="Try again once the service is restored" if a.get("provider") else "Try again",
                     enabled=bool(a.get("recover"))), key=f"task{a['task_id']}")
        elif a["state"] == "needs_review" and a["key"] in ("commercial", "technical") and not any(d["key"] == f"approve_{a['key']}" for d in out):
            add("review", "review", f"{a['name']}: specialist review", a["operation"], a["name"],
                dict(type="office", path=f"/jobs/{p.job_id}/{'qs' if a['key'] == 'commercial' else 'technical'}" if p.job_id else "/office",
                     label="Open the " + ("QS workbook" if a["key"] == "commercial" else "technical workspace")), key=f"spec_{a['key']}")
    # the examiner's findings, consolidated (one item per group, never hundreds of raw lines)
    if j and facts.get("examiner"):
        from . import submission as sub
        r = s.get(SubmissionRevision, facts["examiner"]["revision"])
        groups = sub.grouped(((r.snapshot or {}).get("examiner") or {}).get("findings") or [])
        shown = 0
        for g in groups:
            if g["severity"] not in ("blocking", "exception"):
                continue
            dom, title = g.get("domain") or "", g["title"]
            low = title.lower()
            if SYSTEM_TEXT.search(title):
                kind, prio, action = "system", "recovery", dict(type="office", path=f"/jobs/{j.id}/submission?rid={r.id}&panel=actions", label="Diagnostics")
            elif "missing evidence" in low or "expired" in low:
                kind, prio, action = "evidence", "release", dict(type="upload", target="company_evidence")
            elif "decision" in low or "unanswered" in low:
                kind, prio, action = "decision", "release", dict(type="office", path=f"/jobs/{j.id}/forms", label="Decide in the forms")
            elif "out of scope" in low or "proposed" in low:
                kind, prio, action = "review", "review", dict(type="office", path=f"/jobs/{j.id}/forms", label="Review the forms")
            elif dom in REVIEW_DOMAINS:
                kind, prio, action = "review", "review", dict(type="office", path=f"/jobs/{j.id}/{'technical' if dom in ('technical', 'programme') else 'qs'}", label="Review")
            elif dom in EVIDENCE_DOMAINS:
                kind, prio, action = "evidence", "release", dict(type="upload", target="company_evidence")
            else:
                kind, prio, action = "review", "review", dict(type="office", path=f"/jobs/{j.id}/submission?rid={r.id}&panel=actions", label="Review")
            if g["severity"] != "blocking":
                prio = "optional" if kind == "evidence" else prio
            add(kind, "release" if g["severity"] == "blocking" and kind != "system" else prio, title,
                (", ".join(str(x) for x in (g.get("fields") or [])[:4]))[:200], NAME["examiner"], action, key="exam:" + title.lower()[:80])
            shown += 1
            if shown >= 12:
                break
    order = {"operation": 0, "release": 1, "review": 2, "recovery": 3, "optional": 4}
    return sorted(out, key=lambda d: (order.get(d["priority"], 5), {"decision": 0, "evidence": 1, "review": 2, "system": 3}[d["kind"]]))


# ------------------------------------------------------------------ the actual documents
def deliverables(s, p, j, facts) -> list[dict]:
    out = []
    if not j:
        return out
    d = facts.get("draft")
    if d:
        status = ("released" if d["released"] else "approved" if d["approved"] else "outdated" if not d["fresh"] else
                  "blocking" if (facts.get("examiner") or {}).get("blocking") else "review")
        label = {"released": "Released package", "approved": "Approved for execution", "outdated": "Outdated: your records changed",
                 "blocking": "Working draft · blocking findings", "review": "Working draft · awaiting review"}[status]
        vols = [dict(name=v["name"], pages=v["pages"], u=f"/jobs/{j.id}/submission/{d['revision']}/download/draft-{v['name']}") for v in d["volumes"]]
        out.append(dict(key="submission", name="Working submission", type="PDF", revision=d["revision"], status=status, label=label,
                        detail=f"{d['pages']} pages · {len(d['volumes'])} volume(s)", issues=(facts.get("examiner") or {}).get("blocking", 0),
                        preview=vols[0] if vols else None, volumes=vols,
                        cover=f"/api/v2/projects/{p.id}/page/{d['volumes'][0]['name']}/1.png?w=300" if d["volumes"] else None,
                        office=f"/jobs/{j.id}/submission?rid={d['revision']}"))
        if d["forms"]:
            out.append(dict(key="forms", name="Completed forms", type="Section of the draft", revision=d["revision"], status=status,
                            label=f"{d['forms']} form section(s) in the working draft", detail="Prescribed forms filled from your records",
                            preview=vols[0] if vols else None, office=f"/jobs/{j.id}/forms"))
        if d["evidence"]:
            out.append(dict(key="evidence", name="Supporting evidence", type="Section of the draft", revision=d["revision"], status=status,
                            label=f"{d['evidence']} evidence section(s)", detail="Your documents placed against the tender's requirements",
                            preview=vols[0] if vols else None, office=f"/jobs/{j.id}/evidence"))
    cm = facts.get("commercial")
    if cm and cm["status"] == "completed":
        st = "approved" if cm["approved"] else "review"
        base = f"/jobs/{j.id}/qs/runs/{cm['run']}/files"
        out.append(dict(key="boq", name="Priced bill of quantities", type="PDF · XLSX", revision=cm["run"], status=st,
                        label="Approved" if cm["approved"] else "Provisional · awaiting review", issues=cm["unpriced"] + len(cm["blocking"]),
                        detail=(f"KES {cm['total']:,.2f}" if cm["total"] is not None else "") + f" · {cm['priced']}/{cm['payable']} lines priced",
                        preview=dict(u=f"{base}/tender_priced.pdf", name="Priced bill"), download=f"{base}/priced_boq.xlsx", office=f"/jobs/{j.id}/qs"))
    tc = facts.get("technical")
    if tc:
        st = "approved" if tc["state"] == "approved" else "review"
        lab = "Approved" if st == "approved" else "Provisional · awaiting review"
        out.append(dict(key="technical", name="Technical proposal", type="PDF", revision=tc["revision"], status=st, label=lab,
                        issues=len(tc["blocking"]), detail=f"{tc['packages']} work packages · {tc['documents']} document(s)",
                        preview=dict(u=f"/jobs/{j.id}/technical/proposal.pdf", name="Technical proposal"), office=f"/jobs/{j.id}/technical"))
        out.append(dict(key="programme", name="Work programme", type="XLSX", revision=tc["revision"], status=st, label=lab,
                        issues=tc["no_duration"], detail=f"{tc['working_days'] or '—'} working days · {tc['dependencies']} dependencies",
                        preview=dict(u=f"/jobs/{j.id}/technical/programme.xlsx", name="Work programme"), office=f"/jobs/{j.id}/technical?tab=programme"))
        out.append(dict(key="resources", name="Resource schedules and cash flow", type="ZIP (CSV, XLSX)", revision=tc["revision"], status=st,
                        label=lab, issues=0 if tc["reconciles"] is not False else 1,
                        detail=f"{tc['resources']} resources" + ("" if tc["reconciles"] is not False else " · cash flow does not reconcile"),
                        download=f"/jobs/{j.id}/technical/export", office=f"/jobs/{j.id}/technical"))
    return out


# ------------------------------------------------------------------ the whole view
def view(s, org: int, pid: int) -> dict:
    p = s.query(Project).filter_by(id=pid, org_id=org).first()
    if not p:
        raise LookupError("Project not found")
    now = datetime.now(timezone.utc)
    j = s.get(Job, p.job_id) if p.job_id else None
    t, c = s.get(Tender, p.tender_id), s.get(Company, p.company_id)
    tasks = _project_tasks(s, p)
    steps = p.steps or {}
    facts = _facts(s, p, j, t, c)
    agents = [_agent(a[0], tasks, steps, facts, now) for a in AGENTS]
    live = [a for a in agents if a["state"] == "processing"]
    starts = [_parse(a["timing"]["started_at"]) for a in live if a.get("timing") and a["timing"].get("started_at")]
    d = facts.get("draft")
    draft = dict(state="none", label="Preparation underway", note="")
    if facts.get("compiling"):
        cp = facts["compiling"]
        draft = dict(state="compiling" if cp["status"] in ("queued", "running", "compiling") else "failed",
                     label="Assembling the working draft" if cp["status"] != "failed" else "Assembly stopped",
                     note=cp.get("error") or "")
    if d:
        draft = dict(state="outdated" if not d["fresh"] else "available", revision=d["revision"], pages=d["pages"],
                     label="Available · provisional" if d["fresh"] else "Available · outdated (your records changed)",
                     note="A working draft, not a submission-ready tender: outstanding items are listed with it.")
    release = dict(state="released" if d and d["released"] else "approved" if d and d["approved"] else "blocked",
                   label="Released" if d and d["released"] else "Approved for execution" if d and d["approved"] else "Blocked",
                   note="Final release follows the existing approval, signature and assurance safeguards.")
    done = sum(1 for x in steps.values() if x.get("status") in ("done", "skipped"))
    from .autocompile import STEPS
    return dict(
        project=dict(id=p.id, title=p.title, company=c.name if c else "", reference=t.reference if t else "", status=p.status,
                     scope=p.scope, job_id=p.job_id, tender_status=t.status if t else None, updated_at=_iso(p.updated_at)),
        now=now.isoformat(), progress=dict(done=done, total=len(STEPS), status=p.status),
        strip=dict(active=len(live), since=min(starts).isoformat() if starts else None,
                   agents=[dict(key=a["key"], name="Market Rate Agent" if a["key"] == "market" else a["name"], operation=a["operation"],
                                 started_at=a["timing"]["started_at"]) for a in live if a.get("timing")]),
        agents=agents, narrative=narrative(s, p, j, tasks, facts), decisions=decisions(s, p, j, tasks, agents, facts),
        deliverables=deliverables(s, p, j, facts), draft=draft, release=release, facts=facts,
        mode=dict(processing=bool([a for a in agents if a["state"] in ("processing", "queued")]), outcome=bool(d)),
        messages=[dict(text=m.get("text"), at=m.get("at"), outcome=m.get("outcome")) for m in p.messages or []])


# ------------------------------------------------------------------ source recovery (UX07-F)
def carry_over(previous_job: int, job_id: int) -> dict:
    """A new tender version for the same project (the main tender added after a bill of quantities, an addendum): the
    customer's answers carry over where the same question is asked, and a completed pricing run of the very same bill
    file (same SHA-256) and the latest technical revision are carried into the new workspace - never priced twice.
    Approvals are not carried: the new version is reviewed afresh; the technical revision is marked for re-checking."""
    from . import preparation as prep
    from .db import session_scope
    moved = dict(answers=0, pricing=None, technical=None)
    with session_scope() as s:
        old, new = s.get(Job, previous_job), s.get(Job, job_id)
        if not old or not new:
            return moved
        resp = prep.latest_responses(s, previous_job)
        qs_new = {q.question_key: q for q in s.query(Question).filter(Question.job_id == job_id, Question.status.in_(["unanswered", "proposed"]))}
        answers = {qs_new[k].id: r.value for k, r in resp.items() if k in qs_new and getattr(r, "respondent", "customer") == "customer"}
        by_sha = {d.sha256: d.id for d in s.query(Document).filter_by(owner_type="tender", owner_id=new.tender_id)}
        run = s.query(QsRun).filter_by(job_id=previous_job, status="completed").order_by(QsRun.id.desc()).first()
        if run and not s.query(QsRun).filter_by(job_id=job_id).first():
            src = s.get(Document, run.document_id)
            if src and src.sha256 in by_sha:
                cp = QsRun(job_id=job_id, previous_id=run.id, service_id=run.service_id, rate_book_id=run.rate_book_id, region=run.region,
                           document_id=by_sha[src.sha256], status="completed", action=run.action, overrides=run.overrides or {},
                           summary=run.summary or {}, total=run.total, needs_qs=run.needs_qs,
                           created_by=f"Carried over from workspace {previous_job} (same bill of quantities)")
                s.add(cp)
                s.flush()
                moved["pricing"] = cp.id
        tr = s.query(TechnicalRevision).filter_by(job_id=previous_job).order_by(TechnicalRevision.revision.desc()).first()
        if tr and not s.query(TechnicalRevision).filter_by(job_id=job_id).first():
            s.add(TechnicalRevision(job_id=job_id, revision=1, model=tr.model, result=tr.result, source_fingerprint="carried-over", state="draft",
                                    note=f"Carried over from workspace {previous_job} revision {tr.revision}: re-check against the new tender version",
                                    authorised=[], actor="Studio (source recovery)", origin="person"))
            moved["technical"] = 1
    if answers:
        prep.submit_responses(job_id, answers, respondent="customer")
        moved["answers"] = len(answers)
    return moved
