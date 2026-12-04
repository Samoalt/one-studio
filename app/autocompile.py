"""Build 6 — AutoCompile: the orchestrator behind one project.

The customer says what they are bidding for, who is bidding, how, and what Studio should prepare. AutoCompile then
drives the existing engines in order — read the tender, read the company, open the preparation workspace and apply the
customer's answers, prepare the forms, price the BoQ, draft the technical proposal, examine, compose the working tender —
and writes a plain account of each step: what it is doing, what it found, and what it needs from the customer.

It is a state machine over the real records, not a script: advance() looks at what exists and what is running, and
enqueues the next step only if it is missing. It is called after every task the worker finishes and whenever the
project is looked at, so it is safe to call any number of times and it picks up after restarts, new documents and
new answers (incremental: only what is missing or out of date is redone).

It never decides for the customer. A question only the customer can answer (eligibility, lots, a site visit, approval of
the BoQ or the technical proposal) stops that branch with a 'needs you' step; everything that does not depend on it
carries on.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .db import session_scope
from .models import (Company, CompanyFact, Document, Form, Job, Project, Question, QsRun, RateBook, SubmissionRevision, Task, Tender,
                     TenderFact)

STEPS = [
    ("tender", "I'm reading your tender documents"),
    ("requirements", "I'm identifying what the tender asks for"),
    ("company", "I'm looking through your company records"),
    ("evidence", "I'm checking your supporting documents"),
    ("forms", "I'm filling in your tender forms"),
    ("pricing", "I'm preparing your BoQ"),
    ("technical", "I'm building your technical proposal"),
    ("examiner", "I'm checking your response"),
    ("submission", "I'm putting your working tender together"),
]
TITLES = dict(STEPS)
SCOPES = {"complete": "complete", "qualify": "forms_compliance", "price": "boq_costing", "technical": "complete"}
ACTIVE = ("pending", "running")


def now():
    return datetime.now(timezone.utc)


def create(org: int, actor: str, *, title: str, company_id: int, tender_id: int, scope: str = "complete", intake: dict | None = None) -> int:
    with session_scope() as s:
        c, t = s.get(Company, company_id), s.get(Tender, tender_id)
        if not c or c.org_id != org or not t or t.org_id != org:
            raise LookupError("Company or tender not found in this organisation")
        if scope not in SCOPES:
            raise ValueError("Unknown scope")
        p = Project(org_id=org, title=(title or t.title)[:500], company_id=company_id, tender_id=tender_id, scope=scope,
                    intake=intake or {}, created_by=actor[:300])
        s.add(p)
        s.flush()
        pid = p.id
    advance(pid)
    return pid


def _tasks(s, kind, **payload):
    q = s.query(Task).filter(Task.kind == kind)
    out = q.order_by(Task.id.desc()).limit(200).all()
    return [x for x in out if all((x.payload or {}).get(k) == v for k, v in payload.items())]


def _job_tasks(s, job_id, kind):
    return s.query(Task).filter_by(job_id=job_id, kind=kind).order_by(Task.id.desc()).all()


def advance(pid: int, _depth: int = 0) -> dict:
    """Move the project as far as the records allow. Returns the project's view.

    Engine calls that open their own transactions (create the workspace, submit answers, start pricing, queue the
    technical agent or the compositor) are deferred until this session commits, then the project is advanced again."""
    later = []
    out = _advance(pid, later)
    if later and _depth < 4:
        for fn in later:
            try:
                fn()
            except Exception as e:  # noqa: BLE001  (e.g. a pricing already in progress: never a duplicate, never a crash)
                if e.__class__.__name__ != "AlreadyPricing":
                    raise
        return advance(pid, _depth + 1)
    return out


def _advance(pid: int, later: list) -> dict:
    from . import preparation as prep
    with session_scope() as s:
        p = s.query(Project).filter_by(id=pid).with_for_update().first()
        if not p:
            raise LookupError("Project not found")
        steps = {k: dict(v) for k, v in (p.steps or {}).items()}

        def mark(key, status, detail="", needs=None):
            old = steps.get(key) or {}
            if old.get("status") != status or old.get("detail") != detail:
                steps[key] = dict(status=status, title=TITLES[key], detail=detail, needs=needs or [],
                                  at=now().isoformat(), started=old.get("started") or now().isoformat())

        t, c = s.get(Tender, p.tender_id), s.get(Company, p.company_id)
        if p.status == "paused":
            return view(s, p)
        # 1 — the tender
        tdocs = s.query(Document).filter_by(owner_type="tender", owner_id=t.id).all()
        ingest = _tasks(s, "ingest_tender", tender_id=t.id)
        fetching = (t.office or {}).get("fetching") or any(x.status in ACTIVE for x in _tasks(s, "market_adopt", tender_id=t.id))
        if not tdocs and fetching:  # taken from the market feed: the worker is fetching its documents from the portal
            mark("tender", "running", "Fetching the tender documents from the national portal")
        elif not tdocs:
            mark("tender", "needs_you", "Add the tender documents and any addenda.", ["Upload the tender documents"])
        elif t.status != "analysed":
            if not any(x.status in ACTIVE for x in ingest):
                if ingest and ingest[0].status == "failed":
                    mark("tender", "failed", f"I could not read the tender: {str(ingest[0].error or '')[:200]}")
                else:
                    prep.enqueue(s, "ingest_tender", None, {"tender_id": t.id})
                    t.status = "analysing"
                    mark("tender", "running", f"Reading {len(tdocs)} file(s): identity, instructions, addenda and prescribed forms.")
            else:
                mark("tender", "running", (ingest[0].progress or f"Reading {len(tdocs)} file(s)")[:240])
        else:
            pages = sum(d.page_count or 0 for d in tdocs)
            tf = {f.key: f.value for f in s.query(TenderFact).filter_by(tender_id=t.id)}
            bits = [f"{len(tdocs)} file(s), {pages} pages"]
            if t.reference:
                bits.append(t.reference)
            if tf.get("closing_date"):
                bits.append("closes " + tf["closing_date"])
            mark("tender", "done", " · ".join(bits))
            forms = s.query(Form).filter_by(tender_id=t.id).all()
            bidder = [f for f in forms if f.status != "routed"]
            routed = [f for f in forms if f.status == "routed"]
            from .readiness import source_basis
            if not source_basis(s, t)["instructions"]:
                # UX07: a bill of quantities alone is not a read tender - commercial (and provisional technical) work goes
                # on; eligibility and the prescribed forms wait for the main tender document
                mark("requirements", "needs_you", "Only part of the tender was supplied (no instructions, evaluation criteria or prescribed "
                     "forms were found in it). Pricing and a provisional programme can go ahead; eligibility and the tender's "
                     "forms need the main tender document.", ["Add the main tender document"])
            else:
                mark("requirements", "done", f"{len(bidder)} form(s) for you to complete, {len(routed)} section(s) routed "
                                             f"(BoQ, security, technical) and the tender's mandatory requirements.")
        # 2 — the company (runs alongside the tender)
        cingest = _tasks(s, "ingest_company", company_id=c.id)
        nfacts = s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).count()
        cdocs = s.query(Document).filter_by(owner_type="company", owner_id=c.id).count()
        if any(x.status in ACTIVE for x in cingest):
            mark("company", "running", (cingest[0].progress or f"Reading {cdocs} company document(s)")[:240])
        elif cdocs and not nfacts and not cingest:
            prep.enqueue(s, "ingest_company", None, {"company_id": c.id})
            mark("company", "running", f"Reading {cdocs} company document(s).")
        elif not cdocs and not nfacts:
            # UX03: a company profile is never a prerequisite - the working draft starts from the tender and the company's
            # name; every document or detail added later fills more of it
            mark("company", "needs_you", f"I have only {c.name}'s name so far: I am preparing the working draft from the tender, and "
                 "every document or detail you add (one at a time, typed in, or a profile) fills more of it.",
                 ["Add any company document or detail"])
        else:
            mark("company", "done", f"{c.name}: {nfacts} facts from {cdocs} document(s), reused across every tender.")
        # 3 — the workspace, once the tender is read
        if t.status == "analysed" and steps.get("company", {}).get("status") in ("done", "needs_you") and (c.name or "").strip():
            if not p.job_id:
                def open_workspace(pid=p.id, cid=c.id, tid=t.id, mandate=SCOPES[p.scope], prev=((p.intake or {}).get("_previous_jobs") or [None])[-1]):
                    jid = prep.create_job(cid, tid)
                    with session_scope() as s2:
                        s2.get(Job, jid).mandate = mandate
                        s2.get(Project, pid).job_id = jid
                    if prev:  # UX07 source recovery: a new tender version of the same project keeps what still applies
                        from .command import carry_over
                        carry_over(prev, jid)
                later.append(open_workspace)
                mark("forms", "running", "Opening your preparation workspace.")
            else:
                _apply_intake(s, p, s.get(Job, p.job_id), later)
        j = s.get(Job, p.job_id) if p.job_id else None
        if j:
            _later_steps(s, p, j, t, c, mark, later)
        p.steps = steps
        p.updated_at = now()
        states = [v["status"] for v in steps.values()]
        p.status = ("running" if any(x == "running" for x in states) else "needs_you" if any(x == "needs_you" for x in states)
                    else "ready" if steps.get("submission", {}).get("status") == "done" else "running")
        return view(s, p)


def _apply_intake(s, p, j, later):
    """The customer's wizard answers go to the questions they answer — never more than they said."""
    from . import preparation as prep
    intake = p.intake or {}
    if intake.get("adopted"):
        return  # a workspace prepared in the office: its answers are already the customer's own
    want = {}
    mode = {"Independent": "sole", "Joint venture": "joint_venture"}.get(intake.get("mode"))
    if mode:
        want["bidder_structure"] = mode
    if p.scope == "qualify" or intake.get("eligibility") == "unsure":
        want["eligibility_confirmed"] = "unsure"
    if intake.get("signatory"):
        want["authorised_representative"] = intake["signatory"]
    if intake.get("partner") and mode == "joint_venture":
        want["jv_partner"] = intake["partner"]
    if intake.get("declaration") in ("No", "Yes") and intake.get("declaration_text") is not None:
        want["litigation"] = intake["declaration_text"] or ("None" if intake["declaration"] == "No" else "")
    elif intake.get("declaration") == "No":
        want["litigation"] = "None"
    want["preparation_mandate"] = SCOPES[p.scope]
    if p.scope in ("complete", "price", "technical"):
        want["price_boq"] = "studio"
    done = set((p.intake or {}).get("_applied", []))
    answers = {}
    qs = {q.question_key: q for q in s.query(Question).filter(Question.job_id == j.id, Question.status != "invalidated")}
    for key, value in want.items():
        q = qs.get(key)
        if q and key not in done and q.status in ("unanswered", "proposed"):
            answers[q.id] = value
            done.add(key)
    if answers or "_applied" not in intake:  # the intake has been considered for this workspace (even with nothing left to apply)
        p.intake = dict(intake, _applied=sorted(done))
    if answers:
        later.append(lambda jid=j.id, a=answers: prep.submit_responses(jid, a, respondent="customer"))


def _later_steps(s, p, j, t, c, mark, later):
    from . import evidence_intel as ei
    from . import qs as qsmod
    from . import submission as sub
    from . import technical_studio as ts
    # forms
    prep_tasks = [x for k in ("prepare_initial", "prepare_rerun", "recompile", "prepare_followup") for x in _job_tasks(s, j.id, k)]
    running = [x for x in prep_tasks if x.status in ACTIVE]
    open_q = [q for q in s.query(Question).filter(Question.job_id == j.id, Question.status.in_(["unanswered", "proposed"]))]
    if j.stage == "A":
        need = [q.text for q in open_q if q.stage == "A"]
        mark("forms", "needs_you", "Before I fill in the forms I need a few answers only you can give.", need[:6])
    elif running:
        mark("forms", "running", (running[0].progress or "Filling in the prescribed forms from your company records")[:240])
    else:
        from .models import Answer
        ans = s.query(Answer).filter_by(job_id=j.id).all()
        filled = sum(1 for a in ans if a.status in ("populated", "approved"))
        open_b = [q.text for q in open_q if q.stage != "A"]
        mark("forms", "done" if not open_b else "needs_you",
             f"{filled} of {len(ans)} fields filled from your records." + (f" {len(open_b)} answer(s) needed from you." if open_b else ""),
             open_b[:6])
    forms_ready = j.stage in ("B", "C") and not running
    # evidence
    if forms_ready:
        try:
            a = ei.assess(j.id, p.org_id)
            rows = a.get("rows") or []
            ok = sum(1 for r in rows if r.get("status") in ("satisfied", "met", "routed"))
            missing = [(f"{r.get('label')}: " if r.get("label") else "") + " ".join(str(r.get("text") or "").split())[:90]
                       for r in rows if r.get("status") in ("missing", "expired", "insufficient", "not_met")]
            mark("evidence", "done" if not missing else "needs_you", f"{ok} of {len(rows)} requirement(s) evidenced from your documents.", missing[:6])
        except Exception as e:  # noqa: BLE001
            mark("evidence", "failed", f"Evidence check unavailable: {type(e).__name__}")
    auto = not (p.intake or {}).get("adopted")  # an adopted workspace: report, never start paid agents on its behalf
    # pricing
    boq = [x for x in (t.sections or []) if x.get("section_type") == "boq"]
    wants_price = p.scope in ("complete", "price", "technical")
    run = qsmod.latest_run(s, j.id)
    if not wants_price:
        mark("pricing", "skipped", "Not part of this preparation.")
    elif not boq:
        mark("pricing", "skipped", "This tender has no bill of quantities to price.")
    elif run and run.status in ACTIVE:
        mark("pricing", "running", f"Pricing run {run.id}{f' ({run.region} rates)' if run.region else ''}: matching the bill's items to your rate book.")
    elif run and run.status == "failed" and not qsmod.approved_run(s, j.id):
        # a stopped pricing is reported with its reason and never restarted automatically in a loop
        mark("pricing", "failed", f"Pricing run {run.id} stopped: {(run.error or 'see the pricing workspace')[:200]}. Try again from the "
             "pricing workspace or the Studio panel.", ["Price the BoQ again"])
    elif run and run.status == "completed":
        appr = qsmod.approved_run(s, j.id)
        txt = f"Priced: {qsmod.format_kes(run.total)}" if str(qsmod.format_kes(run.total)).startswith("KES") else f"Priced: KES {qsmod.format_kes(run.total)}" if run.total is not None else "Priced"
        from . import commercial as com
        led = com.ledger(j)
        if com.needs_start(s, j) and not (appr and appr.id == run.id):
            # COM09: after the engine's pricing, the Commercial Agent works the unresolved lines (existing intelligence first,
            # then authorised research) - one resumable step on the existing task system
            later.append(lambda jid=j.id: _enqueue_commercial(jid))
            mark("pricing", "running", txt + ". Checking existing price intelligence for the unresolved lines.")
            return _rest(s, p, j, t, c, mark, later, forms_ready, auto)
        if led.get("state") in com.OPEN_STATES or [x for x in _job_tasks(s, j.id, "commercial_intel") if x.status in ACTIVE]:
            mark("pricing", "running", txt + ". " + ("Researching market prices for the remaining product lines." if led.get("state") == "researching"
                                                     else "Applying existing price intelligence."))
            return _rest(s, p, j, t, c, mark, later, forms_ready, auto)
        if appr and appr.id == run.id:
            mark("pricing", "done", txt + " · approved.")
        else:
            mark("pricing", "needs_you", txt + ". Review the rates and approve the BoQ.", ["Approve the priced BoQ"])
    elif forms_ready and not auto:
        mark("pricing", "needs_you", "Not priced yet: start pricing in the pricing workspace.", ["Price the BoQ"])
    elif forms_ready:
        rb = s.query(RateBook).filter_by(org_id=p.org_id).order_by(RateBook.id.desc()).first()
        if not rb:
            mark("pricing", "needs_you", "Add a rate book so I can price the BoQ.", ["Add a rate book"])
        else:
            from . import pricelib
            policy = pricelib.engine_policy(s, p.org_id)
            # UX04: the rate-book region from the project location (the procuring entity as fallback), never the first column
            chosen = (p.intake or {}).get("region")
            hint = qsmod.region_for_job(s, j, rb) if rb.regions else None
            reg = chosen if chosen in (rb.regions or []) else (hint or {}).get("region") if (hint or {}).get("confident") else None
            if rb.regions and not reg:
                mark("pricing", "needs_you", f"Which {rb.name} region should I price with? {(hint or {}).get('basis') or 'The rate book has no Regions sheet to place the site'}.",
                     ["Confirm the pricing region"])
            else:
                later.append(lambda jid=j.id, rid=rb.id, reg=reg, did=boq[0]["document_id"], pol=policy:
                             qsmod.start_pricing(jid, rid, reg, did, "AutoCompile", pol))
                why = "your choice" if chosen == reg and chosen else (hint or {}).get("basis")
                mark("pricing", "running", f"Pricing with {rb.name}" + (f", {reg} rates ({why}); change the region in the pricing workspace to override" if reg else "") + ".")
    return _rest(s, p, j, t, c, mark, later, forms_ready, auto)


def _enqueue_commercial(jid: int) -> None:
    from . import preparation as prep
    with session_scope() as s:
        prep.enqueue(s, "commercial_intel", jid, {})


def _rest(s, p, j, t, c, mark, later, forms_ready, auto):
    from . import qs as qsmod  # noqa: F401
    from . import submission as sub
    from . import technical_studio as ts
    boq = [x for x in (t.sections or []) if x.get("section_type") == "boq"]
    # technical
    wants_tech = p.scope in ("complete", "technical")
    tech_needed = any(x.get("section_type") in ("technical", "programme", "methodology") for x in (t.sections or [])) or bool(boq)
    if not wants_tech or not tech_needed:
        mark("technical", "skipped", "Not part of this preparation.")
    else:
        tt = _job_tasks(s, j.id, "technical_propose")
        row = ts.latest(s, j.id)
        if tt and tt[0].status in ACTIVE:
            mark("technical", "running", (tt[0].progress or "Sequencing the works, resources and programme")[:240])
        elif tt and tt[0].status in ("failed", "blocked_budget") and not row:
            # UX07 (found in the synthetic journey): a stopped Technical Agent is reported with its reason and never
            # restarted automatically - re-queuing on every pass looped without end while the QS engine was down
            err = str(tt[0].error or "").strip().splitlines()[0][:200] if tt[0].error else "see the technical workspace"
            mark("technical", "failed", ("The processing service is temporarily unavailable" if err.startswith("[provider:") else
                                         f"The Technical Agent stopped: {err}") + ". Your documents and completed work are kept; try again "
                 "from Studio or the technical workspace.", ["Draft the technical proposal again"])
        elif row:
            st = row.state
            days = (row.result or {}).get("working_days")
            mark("technical", "done" if st == "approved" else "needs_you",
                 f"Programme drafted{f': {days} working days' if days else ''}." + ("" if st == "approved" else " Review and approve it."),
                 [] if st == "approved" else ["Approve the technical proposal"])
        elif boq and not auto:
            mark("technical", "needs_you", "Not drafted yet: start the Technical Agent in the technical workspace.", ["Draft the technical proposal"])
        elif boq:
            # the programme, methods and resources come from the tender's scope (the structural bill), not from
            # approved rates: drafting starts in parallel with pricing; costs reconcile once the bill is priced
            def propose(jid=j.id, org=p.org_id):
                try:
                    ts.queue(jid, org, "AutoCompile", None)
                except Exception:  # noqa: BLE001  (shown on the next pass as waiting)
                    pass
            later.append(propose)
            mark("technical", "running", "Drafting methods, sequencing, resources and the programme.")
        else:
            mark("technical", "waiting", "Waits for the tender's bill of quantities to be found: the work packages come from it.")
    # examiner and the working tender
    if forms_ready:
        revs = s.query(SubmissionRevision).filter_by(job_id=j.id, org_id=p.org_id).order_by(SubmissionRevision.id.desc()).all()
        busy = [x for x in _job_tasks(s, j.id, "submission_compile") if x.status in ACTIVE]
        others = s.query(Task).filter(Task.job_id == j.id, Task.kind != "submission_compile", Task.status.in_(ACTIVE)).count()
        from . import commercial as com
        if com.in_progress(s, j):  # COM09: one draft refresh per coherent commercial revision, not one per research batch
            others += 1
        if busy:
            mark("submission", "running", (busy[0].progress or "Composing the cover, contents, forms, evidence and schedules")[:240])
        elif revs and revs[0].status == "compiled":
            ex = revs[0].snapshot.get("examiner") or {}
            f = ex.get("findings") or []
            blocking = sum(1 for x in f if x["severity"] == "blocking")
            mark("examiner", "done" if not blocking else "needs_you",
                 f"{len(f)} finding(s): {blocking} blocking." if f else "No findings.", [x["message"][:120] for x in f if x["severity"] == "blocking"][:6])
            pages = sum(v.get("pages", 0) for v in (revs[0].snapshot.get("manifest") or {}).get("draft_volumes", []))
            fresh = True
            try:
                fresh = sub.source_state(s, j, c, t) == ex.get("source_state")
            except Exception:  # noqa: BLE001
                pass
            if fresh or others:
                mark("submission", "done", f"Working draft revision {revs[0].id}: {pages} pages.")
            else:
                later.append(lambda jid=j.id, org=p.org_id, o=revs[0].options: sub.queue(jid, org, "AutoCompile", o))
                mark("submission", "running", "Your records changed: composing a new revision of the working tender.")
        elif not others:
            later.append(lambda jid=j.id, org=p.org_id: sub.queue(jid, org, "AutoCompile", sub.default_options()))
            mark("examiner", "running", "Examining the response against the tender.")
            mark("submission", "running", "Composing the cover, contents, forms, evidence and schedules.")


def steps_done(s, j, key):
    from . import qs as qsmod
    if key == "pricing":
        a = qsmod.approved_run(s, j.id)
        return bool(a)
    return False


def view(s, p) -> dict:
    steps = p.steps or {}
    order = [dict(key=k, **steps[k]) for k, _ in STEPS if k in steps]
    return dict(id=p.id, title=p.title, company_id=p.company_id, tender_id=p.tender_id, job_id=p.job_id, scope=p.scope,
                status=p.status, steps=order, messages=p.messages or [], intake={k: v for k, v in (p.intake or {}).items() if not k.startswith("_")},
                needs=[dict(step=x["key"], item=n) for x in order for n in x.get("needs") or []],
                updated_at=p.updated_at.isoformat() if p.updated_at else None)


def after_task(task) -> None:
    """Worker hook: every finished task moves the projects it belongs to."""
    with session_scope() as s:
        q = s.query(Project.id)
        pl = task.payload or {}
        if task.job_id:
            ids = [x for (x,) in q.filter(Project.job_id == task.job_id)]
        elif pl.get("tender_id"):
            ids = [x for (x,) in q.filter(Project.tender_id == pl["tender_id"])]
        elif pl.get("company_id"):
            ids = [x for (x,) in q.filter(Project.company_id == pl["company_id"])]
        else:
            ids = []
    with session_scope() as s:
        done = task.kind == "ingest_company" and (s.get(Task, task.id).status if task.id else None) == "completed"
    if done and pl.get("company_id"):
        # UX09: new company evidence (a CV for a nomination, a certificate, a lease) refreshes the Studio workspaces of that
        # company: their snapshot moves to the latest Company Master and only the unresolved company fields are re-checked
        from . import preparation as prep
        with session_scope() as s:
            stale = [j.id for p_, j in s.query(Project, Job).join(Job, Project.job_id == Job.id).filter(Project.company_id == pl["company_id"])
                     if j.company_master_version < (s.get(Company, j.company_id).master_version or 0)]
        for jid in stale:
            prep.refresh_company_snapshot(jid)
    for pid in ids:
        try:
            advance(pid)
        except Exception:  # noqa: BLE001  (a project's view never stops the worker)
            import logging
            logging.getLogger("one_studio").exception("advance project %s", pid)
