"""Build 7 — Your Office: the organisation's working view over the records Studio already keeps.

Nothing here is a second store. A *bid project* is a preparation workspace (Job: one bidding company × one tender);
its revisions are the QS runs, technical revisions and submission revisions under it. Actions are derived every time
from the real questions, evidence requests, approvals, examiner findings and document dates; only their assignment,
due date and working status are kept (ActionState). Access scopes come from the member's Membership.scope.
"""
import hashlib
import re
from datetime import date, datetime, timezone

from .models import (ActionState, AuditLog, Company, CompanyFact, Document, EvidenceObligationRequest, EvidenceRequest, Job,
                     Membership, Project, QsRun, Question, Response, SubmissionEvent, SubmissionRevision, Task, TechnicalRevision,
                     Tender, TenderFact)

STAGES = ["Understand", "Prepare", "Review", "Sign", "Submit"]
OUTCOMES = {"submitted": "Submitted", "acknowledged": "Acknowledgement received", "awarded": "Awarded",
            "unsuccessful": "Unsuccessful", "withdrawn": "Withdrawn", "cancelled": "Tender cancelled"}


# ------------------------------------------------------------------ access scope

def scope_of(request) -> dict:
    sc = getattr(request.state, "scope", None) or {}
    return sc if (sc.get("companies") or sc.get("jobs")) else {}


def company_ids(s, org: int, scope: dict | None = None, include_archived: bool = True) -> list[int]:
    q = s.query(Company).filter_by(org_id=org)
    ids = [c.id for c in q.all() if include_archived or (c.status or "active") != "archived"]
    if scope:
        allowed = set(scope.get("companies") or [])
        for jid in scope.get("jobs") or []:
            j = s.get(Job, jid)
            if j:
                allowed.add(j.company_id)
        ids = [i for i in ids if i in allowed]
    return ids


def job_allowed(s, job: Job, scope: dict | None) -> bool:
    if not scope:
        return True
    return job.id in (scope.get("jobs") or []) or job.company_id in (scope.get("companies") or [])


def audit(s, org: int, actor: str | None, kind: str, **detail) -> None:
    s.add(AuditLog(org_id=org, actor=actor, kind=kind, detail=detail))


# ------------------------------------------------------------------ dates

_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_date(v) -> date | None:
    """Tender dates as written ('15/12/2026', '2026-12-15', '11 June 2026 at 11:00 am')."""
    if not v:
        return None
    t = str(v).strip().lower()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", t)
        if m:
            d, mo, y = map(int, m.groups())
            y += 2000 if y < 100 else 0
        else:
            m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3})[a-z]*,?\s+(\d{4})", t) or None
            if m:
                d, mo, y = int(m.group(1)), _MONTHS.get(m.group(2)), int(m.group(3))
            else:
                m = re.search(r"([a-z]{3})[a-z]*\s+(\d{1,2}),?\s+(\d{4})", t)
                if not m or m.group(1) not in _MONTHS:
                    return None
                mo, d, y = _MONTHS[m.group(1)], int(m.group(2)), int(m.group(3))
    try:
        return date(y, mo, d)
    except (TypeError, ValueError):
        return None


def tender_facts(s, tid: int) -> dict:
    out = {}
    for f in s.query(TenderFact).filter_by(tender_id=tid).order_by(TenderFact.id).all():
        out.setdefault(f.key, f)
    return out


def closing_of(s, t: Tender, facts: dict | None = None) -> date | None:
    o = t.office or {}
    if o.get("closing_date"):
        return parse_date(o["closing_date"])
    facts = facts if facts is not None else tender_facts(s, t.id)
    f = facts.get("closing_date")
    return parse_date(f.value) if f else None


def fmt_date(d: date | None) -> str:
    return d.strftime("%-d %b %Y") if d else ""


def days_to(d: date | None) -> int | None:
    return (d - date.today()).days if d else None


# ------------------------------------------------------------------ bid projects

def findings_of(rev) -> list:
    snap = (rev.snapshot or {}) if rev else {}
    return (snap.get("examiner") or {}).get("findings") or snap.get("findings") or []


def _events(s, rev_ids):
    if not rev_ids:
        return []
    return s.query(SubmissionEvent).filter(SubmissionEvent.revision_id.in_(rev_ids)).order_by(SubmissionEvent.id).all()


def bid(s, job: Job, company: Company | None = None, tender: Tender | None = None) -> dict:
    """One bid project as the customer sees it: where it stands and what comes next."""
    company = company or s.get(Company, job.company_id)
    tender = tender or s.get(Tender, job.tender_id)
    facts = tender_facts(s, tender.id)
    closing = closing_of(s, tender, facts)
    revs = s.query(SubmissionRevision).filter_by(job_id=job.id).order_by(SubmissionRevision.id.desc()).all()
    latest = next((r for r in revs if r.status == "compiled"), None)
    building = next((r for r in revs if r.status in ("queued", "rendering")), None)
    events = _events(s, [r.id for r in revs])
    kinds = {e.kind for e in events}
    qs = s.query(QsRun).filter_by(job_id=job.id).order_by(QsRun.id.desc()).first()
    qs_ok = s.query(QsRun).filter(QsRun.job_id == job.id, QsRun.approved_at.isnot(None)).first() is not None
    tech = s.query(TechnicalRevision).filter_by(job_id=job.id).order_by(TechnicalRevision.id.desc()).first()
    proj = s.query(Project).filter_by(job_id=job.id).order_by(Project.id.desc()).first()
    office = job.office or {}
    outcome = (office.get("outcome") or {}).get("state")
    open_q = s.query(Question).filter_by(job_id=job.id, status="unanswered").count()
    running = s.query(Task).filter(Task.job_id == job.id, Task.status.in_(["pending", "running"])).count()
    failed = s.query(Task).filter(Task.job_id == job.id, Task.status == "failed").count()
    blocking = 0
    if latest:
        blocking = sum(1 for f in findings_of(latest) if f.get("severity") == "blocking")
    # stage and the customer's next action
    if "final_released" in kinds or outcome:
        stage, label, nxt = 4, OUTCOMES.get(outcome, "Final package released"), ("Record the outcome", f"/jobs/{job.id}/submission")
    elif "execution_approved" in kinds or any(k.startswith("external") or k.startswith("execution") for k in kinds):
        stage, label, nxt = 3, "Signing and execution", ("Continue execution", f"/jobs/{job.id}/submission")
    elif latest:
        stage, label = 2, "Working draft ready"
        nxt = ("Open working tender", f"/jobs/{job.id}/submission")
    elif job.stage in ("B", "C") or qs or tech:
        stage, label, nxt = 1, "Preparing response", ("Continue preparing", f"/jobs/{job.id}")
    else:
        stage, label, nxt = 0, "Awaiting assessment", ("Start preparing", f"/jobs/{job.id}")
    if building:
        label = "Assembling working tender"
    if proj and proj.status == "running" and running:
        label = "AutoCompile running"
    historical = bool(closing and closing < date.today() and stage < 4)
    if office.get("archived") or outcome in ("awarded", "unsuccessful", "withdrawn", "cancelled"):
        group = "closed"
    elif stage == 4:
        group = "submitted"
    else:
        group = "preparing"
    pe = facts.get("procuring_entity")
    return dict(
        id=job.id, job=job, company=company, tender=tender, title=tender.title, reference=tender.reference or (facts.get("tender_reference").value if facts.get("tender_reference") else ""),
        entity=pe.value if pe else (tender.office or {}).get("procuring_entity"), closing=closing, closing_text=fmt_date(closing),
        days=days_to(closing), historical=historical, stage=stage, stage_name=STAGES[stage], label=label, next=nxt, group=group,
        outcome=outcome, outcome_label=OUTCOMES.get(outcome), assignee=office.get("assignee"), project=proj,
        latest=latest, building=building, revisions=len([r for r in revs if r.status == "compiled"]), events=kinds,
        qs=qs, qs_approved=qs_ok, tech=tech, open_questions=open_q, running=running, failed=failed, blocking=blocking,
        updated=max([x for x in [job.created_at, latest.created_at if latest else None, qs.created_at if qs and getattr(qs, "created_at", None) else None,
                                 proj.updated_at if proj else None] if x] or [job.created_at]),
        lot=office.get("lot"))


def bids(s, org: int, scope: dict | None = None, include_archived: bool = False) -> list[dict]:
    cids = company_ids(s, org, scope)
    if not cids:
        return []
    out = []
    companies = {c.id: c for c in s.query(Company).filter(Company.id.in_(cids)).all()}
    for j in s.query(Job).filter(Job.company_id.in_(cids)).order_by(Job.id.desc()).all():
        if not job_allowed(s, j, scope):
            continue
        if (j.office or {}).get("archived") and not include_archived:
            continue
        out.append(bid(s, j, companies.get(j.company_id)))
    out.sort(key=lambda b: _ts(b["updated"]), reverse=True)
    return out


def _ts(x):
    if not x:
        return 0
    if x.tzinfo is None:
        x = x.replace(tzinfo=timezone.utc)
    return x.timestamp()


def shortlisted(s, org: int) -> list[dict]:
    """Tenders the office shortlisted that have no bid yet."""
    have = {j.tender_id for j in s.query(Job).all()}
    out = []
    for t in s.query(Tender).filter_by(org_id=org).order_by(Tender.id.desc()).all():
        if (t.office or {}).get("shortlisted") and t.id not in have:
            c = closing_of(s, t)
            out.append(dict(tender=t, closing=c, closing_text=fmt_date(c), days=days_to(c)))
    return out


def duplicate_candidates(s, org: int) -> list[dict]:
    """Records that may describe the same tender or the same legal company — for a person to reconcile. Names alone are
    never enough to call two companies the same: the registration number decides; a name match without one is only
    'needs evidence'. Nothing is merged here."""
    out = []
    by_ref: dict = {}
    for t in s.query(Tender).filter_by(org_id=org).all():
        ref = re.sub(r"[^a-z0-9]", "", (t.reference or "").lower())
        if ref:
            by_ref.setdefault(ref, []).append(t)
    for ref, ts in by_ref.items():
        if len(ts) > 1:
            out.append(dict(kind="tender", title=f"{len(ts)} tender records share reference {ts[0].reference}",
                            links=[(f"/tenders/{t.id}", f"{t.title} · version {t.version} · {s.query(Document).filter_by(owner_type='tender', owner_id=t.id).count()} documents") for t in ts],
                            basis="Same tender reference. Check whether these are addenda or versions of one tender, or genuinely separate lots."))
    regs: dict = {}
    names: dict = {}
    for c in s.query(Company).filter_by(org_id=org).all():
        reg = None
        for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, entity_type="company").all():
            if re.search(r"registration|incorporation|company_number|reg_no|cr12", f.attribute, re.I) and re.search(r"\d", f.value or ""):
                reg = re.sub(r"[^A-Z0-9]", "", f.value.upper())
                break
        n = re.sub(r"\b(the|limited|ltd|plc|k|kenya|company|co)\b|[^a-z0-9 ]", "", c.name.lower()).split()
        key = " ".join(n)
        if reg:
            regs.setdefault(reg, []).append(c)
        names.setdefault(key, []).append((c, reg))
    for reg, cs in regs.items():
        if len(cs) > 1:
            out.append(dict(kind="company", title=f"{len(cs)} company records carry registration number {reg}",
                            links=[(f"/companies/{c.id}", c.name) for c in cs], basis="Same registration number: very likely the same legal company."))
    for key, cs in names.items():
        if len(cs) > 1 and key:
            regs_seen = {r for _, r in cs if r}
            if len(regs_seen) > 1:
                continue  # different registration numbers: different companies with similar names
            if len(regs_seen) == 1 and all(r for _, r in cs):
                continue  # already reported above
            out.append(dict(kind="company", title=f"{len(cs)} company records have similar names",
                            links=[(f"/companies/{c.id}", f"{c.name}{' · reg. ' + r if r else ' · no registration number on record'}") for c, r in cs],
                            basis="Similar names only — not evidence of the same legal company. Compare registration documents before treating them as one."))
    return out


# ------------------------------------------------------------------ action centre

def _key(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:24]


def actions(s, org: int, scope: dict | None = None, email: str | None = None) -> list[dict]:
    """Everything Studio needs from people, derived from the records. Kinds: document, question, decision, approval,
    mandatory (examiner blocking — cannot be dismissed), problem (Studio's own failure, not the customer's gap)."""
    from . import execution as xe
    out: list[dict] = []
    cids = company_ids(s, org, scope, include_archived=False)
    companies = {c.id: c for c in s.query(Company).filter(Company.id.in_(cids or [0])).all()}
    jobs = [j for j in s.query(Job).filter(Job.company_id.in_(cids or [0])).all() if job_allowed(s, j, scope) and not (j.office or {}).get("archived")]
    tenders = {t.id: t for t in s.query(Tender).filter(Tender.id.in_([j.tender_id for j in jobs] or [0])).all()}
    jt = {j.id: (companies.get(j.company_id), tenders.get(j.tender_id)) for j in jobs}

    def where(j):
        c, t = jt[j.id]
        return f"{c.name if c else ''} · {t.title if t else ''}"

    # 1. documents: requirement-level requests, consolidated per company and document across tenders (AC-02/03)
    docs: dict = {}
    for r in s.query(EvidenceObligationRequest).filter(EvidenceObligationRequest.job_id.in_([j.id for j in jobs] or [0]),
                                                      EvidenceObligationRequest.status.in_(["open", "requested", "review_required"])).all():
        j = next(x for x in jobs if x.id == r.job_id)
        k = (j.company_id, re.sub(r"\s+", " ", r.document.lower()).strip())
        d = docs.setdefault(k, dict(kind="document", title=r.document, company=companies.get(j.company_id), jobs=[], labels=set(),
                                     reason=r.reason, url=f"/jobs/{j.id}/evidence?ob={r.obligation_key}", status=r.status))
        if j.id not in [x.id for x in d["jobs"]]:
            d["jobs"].append(j)
        d["labels"].add(r.label)
    for r in s.query(EvidenceRequest).filter(EvidenceRequest.job_id.in_([j.id for j in jobs] or [0]), EvidenceRequest.status.in_(["open", "requested"])).all():
        j = next(x for x in jobs if x.id == r.job_id)
        k = (j.company_id, re.sub(r"\s+", " ", r.title.lower()).strip())
        d = docs.setdefault(k, dict(kind="document", title=r.title, company=companies.get(j.company_id), jobs=[], labels=set(),
                                     reason=r.covers or "Needed to complete the tender forms", url=f"/jobs/{j.id}/evidence", status=r.status))
        if j.id not in [x.id for x in d["jobs"]]:
            d["jobs"].append(j)
    for (cid, norm), d in docs.items():
        d["key"] = _key("doc", cid, norm)
        d["where"] = f"{d['company'].name if d['company'] else ''} · " + (", ".join(jt[j.id][1].title for j in d["jobs"] if jt[j.id][1]) if len(d["jobs"]) < 3 else f"{len(d['jobs'])} tenders")
        d["labels"] = sorted(x for x in d["labels"] if x)
        out.append(d)
    # 2. company documents that expired or expire soon — affect every tender of that company
    today = date.today()
    for d in s.query(Document).filter(Document.owner_type == "company", Document.owner_id.in_(cids or [0]), Document.expires_on.isnot(None)).all():
        exp = parse_date(d.expires_on)
        if not exp or (exp - today).days > 45:
            continue
        affected = [j for j in jobs if j.company_id == d.owner_id]
        out.append(dict(kind="document", key=_key("expiry", d.id, d.expires_on), title=("Renew " if exp < today else "Renewal due: ") + (d.doc_type or d.filename).replace("_", " "),
                        company=companies.get(d.owner_id), jobs=affected, where=f"{companies[d.owner_id].name} · company document" + (f" · {len(affected)} tenders affected" if affected else ""),
                        reason=f"{'Expired' if exp < today else 'Expires'} {fmt_date(exp)}", url=f"/companies/{d.owner_id}/documents?doc={d.id}", status="open",
                        doc_url=f"/documents/{d.id}/source"))
    # 3. questions only the customer can answer (unanswered, visible), per bid
    from .preparation import condition_met, latest_responses
    for j in jobs:
        qs = s.query(Question).filter_by(job_id=j.id, status="unanswered").order_by(Question.stage, Question.order).all()
        if not qs:
            continue
        resp = latest_responses(s, j.id)
        for q in qs:
            if not condition_met(q.condition, resp):
                continue
            kind = "decision" if q.decision_authority == "explicit_authorisation" else "question"
            out.append(dict(kind=kind, key=_key("q", j.id, q.question_key), title=q.text.split("\n")[0][:160], company=jt[j.id][0], jobs=[j],
                            where=where(j), reason=q.group, url=f"/jobs/{j.id}/questions#q{q.id}", status="open"))
    # 4. approvals: commercial (latest priced run not approved), technical (latest revision not approved), signing requests
    for j in jobs:
        run = s.query(QsRun).filter_by(job_id=j.id, status="completed").order_by(QsRun.id.desc()).first()
        if run and not run.approved_at:
            unpriced = ((run.summary or {}).get("by_status") or {}).get("none", 0)
            out.append(dict(kind="approval", key=_key("qs", j.id, run.id), title="Approve the commercial proposal" if not unpriced else f"Price {unpriced} outstanding BoQ lines, then approve",
                            company=jt[j.id][0], jobs=[j], where=where(j), reason=f"Pricing run {run.id}" + (f" · KES {run.total:,.2f}" if run.total else ""),
                            url=f"/jobs/{j.id}/qs", status="open"))
        tr = s.query(TechnicalRevision).filter_by(job_id=j.id).order_by(TechnicalRevision.id.desc()).first()
        if tr is not None and tr.state != "approved":
            out.append(dict(kind="approval", key=_key("tech", j.id, tr.id), title="Approve the technical proposal", company=jt[j.id][0], jobs=[j],
                            where=where(j), reason=f"Technical revision {tr.revision}", url=f"/jobs/{j.id}/technical", status="open"))
    for e in xe.pending_requests(s, org, email or ""):
        r = s.get(SubmissionRevision, e.revision_id)
        j = s.get(Job, r.job_id)
        if j and j.id in jt:
            out.append(dict(kind="approval", key=_key("sign", e.id), title="Sign the execution copy", company=jt[j.id][0], jobs=[j], where=where(j),
                            reason=f"Requested by {e.actor} · revision {r.id}", url=f"/jobs/{r.job_id}/submission/{r.id}/execution", status="open"))
    # 5. mandatory failures from the latest examiner snapshot (shown until the record changes — never dismissable)
    for j in jobs:
        r = s.query(SubmissionRevision).filter_by(job_id=j.id, status="compiled").order_by(SubmissionRevision.id.desc()).first()
        if not r:
            continue
        for f in findings_of(r):
            if f.get("severity") == "blocking":
                msg = f.get("message") or "Blocking finding"
                head, _, rest = msg.partition(" — ")
                title = (head.split(":")[0] + " · " + rest) if rest and len(head) < 30 else msg
                out.append(dict(kind="mandatory", key=_key("blk", j.id, f.get("key")), title=title[:180],
                                company=jt[j.id][0], jobs=[j], where=where(j), reason=f"Examiner · {f.get('domain', '')}",
                                url=f"/jobs/{j.id}/submission", status="open"))
    # 6. AutoCompile needs (decisions and information the session stopped for)
    for p in s.query(Project).filter(Project.org_id == org, Project.job_id.in_([j.id for j in jobs] or [0])).all():
        for k, v in (p.steps or {}).items():
            for n in v.get("needs") or []:
                j = next((x for x in jobs if x.id == p.job_id), None)
                out.append(dict(kind="decision" if k in ("forms", "pricing", "technical") else "question", key=_key("pn", p.id, k, n), title=str(n)[:160],
                                company=jt[j.id][0] if j else None, jobs=[j] if j else [], where=where(j) if j else p.title, reason=f"AutoCompile · {k}",
                                url=f"/jobs/{p.job_id}", status="open"))
    # 7. Studio's own problems (engine failures) — kept apart from customer gaps
    for j in jobs:
        for t in s.query(Task).filter(Task.job_id == j.id, Task.status == "failed").order_by(Task.id.desc()).limit(3).all():
            out.append(dict(kind="problem", key=_key("task", t.id), title=f"Studio could not finish: {t.kind.replace('_', ' ')}", company=jt[j.id][0], jobs=[j],
                            where=where(j), reason=(t.error or "")[:200], url=f"/jobs/{j.id}?tab=usage", status="open", task_id=t.id))
    # assignment and working status
    states = {a.key: a for a in s.query(ActionState).filter_by(org_id=org).all()}
    for a in out:
        st = states.get(a["key"])
        a["assignee"], a["due"], a["work"], a["history"] = (st.assignee, st.due, st.status, st.history or []) if st else (None, None, "open", [])
    return out


ACTION_KINDS = [("all", "All actions"), ("document", "Documents"), ("question", "Questions"), ("decision", "Decisions"),
                ("approval", "Approvals"), ("mandatory", "Mandatory"), ("problem", "Studio problems")]


def set_action_state(s, org: int, key: str, actor: str, assignee=None, due=None, status=None, note=None) -> None:
    st = s.query(ActionState).filter_by(org_id=org, key=key).first()
    if not st:
        st = ActionState(org_id=org, key=key, history=[])
        s.add(st)
    change = {}
    if assignee is not None and assignee != (st.assignee or ""):
        st.assignee, change["assignee"] = assignee or None, assignee or "unassigned"
    if due is not None and due != (st.due or ""):
        st.due, change["due"] = due or None, due or "none"
    if status and status != st.status:
        st.status, change["status"] = status, status
    if note:
        change["note"] = note[:500]
    if change:
        st.history = (st.history or []) + [dict(at=datetime.now(timezone.utc).isoformat(timespec="minutes"), by=actor, **change)]
        st.updated_at = datetime.now(timezone.utc)


# ------------------------------------------------------------------ navigation

def nav_counts(s, org: int, scope: dict | None = None, email: str | None = None) -> dict:
    try:
        b = bids(s, org, scope)
        a = actions(s, org, scope, email)
        return dict(tenders=len(b) or None, companies=len(company_ids(s, org, scope, include_archived=False)) or None,
                    actions=len([x for x in a if x["kind"] != "problem"]) or None)
    except Exception:  # navigation must never break a page
        return {}


def members(s, org: int) -> list:
    from .models import User
    return [(m, s.get(User, m.user_id)) for m in s.query(Membership).filter_by(org_id=org).order_by(Membership.id).all()]


# ------------------------------------------------------------------ tender workstation header

WS_TABS = [("overview", "Overview", ""), ("tender", "Tender", "/tender"), ("requirements", "Requirements", "/evidence"),
           ("forms", "Forms", "/forms"), ("commercial", "Commercial", "/qs"), ("technical", "Technical", "/technical"),
           ("documents", "Documents", "/documents"), ("submission", "Submission", "/submission"), ("instructions", "Instructions", "/questions")]


def ws_tab_of(path: str) -> str:
    m = re.match(r"^/jobs/\d+(/[a-z-]+)?", path)
    sub = (m.group(1) or "") if m else ""
    for key, _, suffix in WS_TABS:
        if suffix and sub == suffix:
            return key
    return {"/advanced": "advanced", "/inspect": "advanced"}.get(sub, "overview" if not sub else sub.strip("/"))


def ws_head(s, job: Job) -> dict:
    b = bid(s, job)
    c = b["company"]
    stale_company = job.company_master_version < (c.master_version or 0)
    return dict(b=b, tabs=WS_TABS, stale_company=stale_company)
