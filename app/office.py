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
        latest=latest, building=building, revisions=max([r.id for r in revs if r.status == "compiled"], default=0), events=kinds,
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
    """Records that may describe the same tender, legal company or bid — for a person to reconcile (see reconcile.py:
    names alone never make two companies one; nothing is merged here)."""
    from . import reconcile
    return [dict(kind=c["kind"], title=c["title"], basis=c["basis"], links=[(r["url"], f"{r['name']} · {r['detail']}") for r in c["records"]])
            for c in reconcile.candidates(s, org)]


# ------------------------------------------------------------------ action centre

def _key(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:24]


# 1.8.1 — consolidation. Examiner and preparation records are *findings*; the customer sees one *action* per underlying
# need: all unanswered fields of one form family become "Complete your equipment information", all questions of one
# tender become one task, details Studio can derive (the tenderer's name, the tender reference) are filled by Studio
# and never shown, and Studio's own failures are kept apart from the customer's gaps.

FAMILIES = [  # (form title words, form code, customer task) — the form's own title decides first; the code is a fallback
    (r"equipment|plant", r"^EQU", "Complete your equipment information"),
    (r"bills? of quantit|price schedule|priced (bq|boq)", r"^(BOQ|BQ|PS)\b", "Complete your bill of quantities"),
    (r"business questionnaire|tenderer information|company information|eligib|qualification information", r"^(CBQ|ELI|TIF|QUA)\b", "Complete your company details"),
    (r"personnel|staff|curriculum|\bcv\b", r"^(PER|KP|CV|STA)\b", "Complete your key personnel details"),
    (r"experience|similar (works|projects)|work in hand|current (commitments|contracts)", r"^(EXP|WOR|PRJ)\b", "Complete your work experience"),
    (r"financial|turnover|cash flow|credit line", r"^FIN", "Complete your financial information"),
    (r"form of tender|tender form|letter of tender", r"^(FOT|FT|LOT)\b", "Complete the Form of Tender"),
    (r"litigation", r"^LIT", "Complete your litigation history"),
    (r"conflict of interest", r"^CI\b", "Complete the conflict of interest declaration"),
    (r"declaration|undertaking|self.declar|affidavit|debar", r"^(SD|DEC|SEL|OATH)\b", "Complete the declarations"),
    (r"beneficial own", r"^BEN", "Complete the beneficial ownership form"),
    (r"tender security|bid bond|securing", r"^(TSD|SEC|BB|TS)\b", "Complete the tender security form"),
    (r"power of attorney|authori[sz]ation", r"^(POA|AUT)\b", "Complete the authorisation form"),
]
DOMAIN_TASKS = {
    "pricing": ("approval", "Finish and approve your pricing"),
    "requirements": ("document", "Provide the documents this tender requires"),
    "evidence": ("document", "Provide the documents this tender requires"),
    "masters": ("decision", "Refresh this tender with your latest company records"),
    "technical": ("approval", "Complete the technical proposal"),
    "execution": ("approval", "Arrange signatures and the company seal"),
    "financial": ("document", "Provide your financial statements"),
    "scope": ("decision", "Confirm what Studio should prepare for this tender"),
    "security": ("document", "Arrange your tender security"),
}
ENGINE_FAULT = re.compile(r"source unavailable|assessment unavailable|export unavailable|invalid qs|still running|no field register|"
                          r"has not been read|register empty|unavailable or invalid|outside workspace|reference invalid", re.I)
# details Studio derives from records it already holds; filled automatically, never asked
DERIVABLE = [
    ("tenderer", re.compile(r"(name of (the )?(tenderer|bidder|firm|company|applicant|contractor|candidate))|(tenderer|bidder|firm|company)'?s? (full |legal |registered )?name|^(full |legal |registered )?(company |firm )?name( of (the )?(company|firm))?$", re.I)),
    ("reference", re.compile(r"^(the )?(tender|contract|bid|procurement) (ref(erence)?|no\.?|number)( no\.?)?$|tender ref(erence)? (no\.?|number)", re.I)),
    ("tender_name", re.compile(r"^(the )?(tender|contract|project) (name|title|description)$|^name of (the )?(tender|contract|project)$", re.I)),
    ("entity", re.compile(r"^(name of )?(the )?(procuring entity|employer|client|purchaser)('?s name)?$", re.I)),
]


def family_of(code: str, title: str = "") -> str:
    for trx, _, task in FAMILIES:
        if title and re.search(trx, title, re.I):
            return task
    for _, crx, task in FAMILIES:
        if code and re.search(crx, code, re.I):
            return task
    return f"Complete “{(title or code or 'a tender form').strip()[:60]}”"


def humanise(msg: str) -> str:
    """Engine wording to customer wording."""
    m = msg or ""
    for a, b in [(": missing answer record", " — not answered yet"), ("missing answer record", "not answered yet"), (": pending", " — not answered yet"),
                 (": missing_evidence", " — needs a supporting document"), (": awaiting_decision", " — needs your decision"),
                 (": conflicting_evidence", " — your records disagree"), (": stale or rejected answer", " — changed since it was answered; review it"),
                 (": duplicate answers", " — answered twice; keep one"), ("_", " ")]:
        m = m.replace(a, b)
    return m


def _derive(s, kind: str, job: Job, company: Company, tender: Tender, tf: dict):
    """(value, source_refs, how) for a derivable detail, or None."""
    if kind == "tenderer":
        f = (s.query(CompanyFact).filter_by(company_id=company.id, entity_type="company", superseded_in=None)
             .filter(CompanyFact.attribute.in_(["legal_name", "registered_name", "company_name"])).order_by(CompanyFact.id.desc()).first())
        if f and f.review_status not in ("quarantined", "conflicting"):
            return f.value.strip(), [f"fact:{f.id}"], "the company's registered name in the Company Master"
        return None  # the company record's display name is not evidence of the legal name
    if kind == "reference":
        f = tf.get("tender_reference")
        return (f.value.strip(), [f"tender_fact:{f.id}"], "the tender reference read from the tender document") if f else None
    if kind == "tender_name":
        f = tf.get("tender_name") or tf.get("tender_title")
        return (f.value.strip(), [f"tender_fact:{f.id}"], "the tender title read from the tender document") if f else None
    if kind == "entity":
        f = tf.get("procuring_entity")
        return (f.value.strip(), [f"tender_fact:{f.id}"], "the procuring entity read from the tender document") if f else None
    return None


def autofill_known(s, job: Job, field_ids: list[int], company: Company, tender: Tender, dry: bool = False) -> set:
    """Fill required fields whose answer Studio already holds elsewhere (never guessed: each carries its source).
    Returns the field ids filled (or, with dry=True, that would be filled — nothing is written)."""
    from .models import Answer, Field
    if not field_ids:
        return set()
    tf = tender_facts(s, tender.id)
    n = set()
    for fld in s.query(Field).filter(Field.id.in_(field_ids)).all():
        if fld.field_type not in ("text", None, ""):
            continue
        label = re.sub(r"\s+", " ", (fld.label or "")).strip(" :.*")
        kind = next((k for k, rx in DERIVABLE if rx.search(label)), None)
        if not kind:
            continue
        got = _derive(s, kind, job, company, tender, tf)
        if not got:
            continue
        value, refs, how = got
        a = s.query(Answer).filter_by(job_id=job.id, field_id=fld.id).order_by(Answer.id.desc()).first()
        if a and a.value not in (None, "") and not a.stale:
            continue
        if dry:
            n.add(fld.id)
            continue
        trace = [dict(step="office_autofill", status="populated", value=value, refs=refs, note=f"Filled by Studio from {how}")]
        if a:
            a.value, a.status, a.source_refs, a.stale = value, "populated", refs, False
            a.derivation, a.trace = f"Filled by Studio from {how}", (a.trace or []) + trace
        else:
            s.add(Answer(job_id=job.id, field_id=fld.id, value=value, status="populated", source_refs=refs,
                         derivation=f"Filled by Studio from {how}", trace=trace))
        n.add(fld.id)
    return n


_FILL_LOCK = __import__("threading").Lock()


def autofill_org(org: int, scope: dict | None = None) -> int:
    """Write the answers Studio can derive (tenderer name, tender reference, procuring entity) for every live bid with
    a working draft. Its own short transaction, before any page reads, one at a time per process — a page view never
    writes inside the read that draws it."""
    from .db import session_scope
    n = 0
    with _FILL_LOCK, session_scope() as s:
        cids = company_ids(s, org, scope, include_archived=False)
        for j in s.query(Job).filter(Job.company_id.in_(cids or [0])).all():
            if (j.office or {}).get("archived") or not job_allowed(s, j, scope):
                continue
            r = s.query(SubmissionRevision).filter_by(job_id=j.id, status="compiled").order_by(SubmissionRevision.id.desc()).first()
            if not r:
                continue
            ids = [int(f["key"]) for f in findings_of(r) if f.get("severity") == "blocking" and f.get("domain") == "forms" and str(f.get("key", "")).isdigit()]
            if ids:
                n += len(autofill_known(s, j, ids, s.get(Company, j.company_id), s.get(Tender, j.tender_id)))
    return n


def actions(s, org: int, scope: dict | None = None, email: str | None = None, include_history: bool = False) -> list[dict]:
    return actions_report(s, org, scope, email, include_history, count_history=False)["rows"]


def actions_report(s, org: int, scope: dict | None = None, email: str | None = None, include_history: bool = False,
                   count_history: bool = True) -> dict:
    """Everything Studio needs from people, derived from the records, one action per underlying need.
    Kinds: document, question, decision, approval, mandatory (a requirement the tender cannot be released without),
    problem (Studio's own failure, not the customer's gap). Levels: organisation, company, tender.
    Returns {rows, metrics, history_rows}."""
    from . import execution as xe
    from .models import Answer, Field, Form
    out: list[dict] = []
    m = dict(raw=0, causes=0, auto=0, resolved=0, customer=0, history=0, history_jobs=0, blockers=0, problems=0)
    cids = company_ids(s, org, scope, include_archived=False)
    companies = {c.id: c for c in s.query(Company).filter(Company.id.in_(cids or [0])).all()}
    all_jobs = [j for j in s.query(Job).filter(Job.company_id.in_(cids or [0])).all() if job_allowed(s, j, scope)
                and not (j.office or {}).get("archived") and not (j.office or {}).get("superseded_by")]
    tenders = {t.id: t for t in s.query(Tender).filter(Tender.id.in_([j.tender_id for j in all_jobs] or [0])).all()}
    # historical work (closing passed, never submitted, nothing done for 14 days) is kept out of the default view —
    # a real blocker on a live tender is never hidden by this
    hist = set()
    now = datetime.now(timezone.utc)
    for j in all_jobs:
        t = tenders.get(j.tender_id)
        if not t:
            continue
        c = closing_of(s, t)
        if c and c < date.today():
            b = bid(s, j, companies.get(j.company_id), t)
            if b["stage"] < 4 and (now.timestamp() - _ts(b["updated"])) > 14 * 86400:
                hist.add(j.id)
    m["history_jobs"] = len(hist)
    jobs = all_jobs if include_history else [j for j in all_jobs if j.id not in hist]
    jt = {j.id: (companies.get(j.company_id), tenders.get(j.tender_id)) for j in all_jobs}

    def where(j):
        c, t = jt[j.id]
        return f"{c.name if c else ''} · {t.title if t else ''}"

    def add(**kw):
        kw.setdefault("status", "open")
        kw.setdefault("parts", [])
        kw.setdefault("n", 1)
        kw.setdefault("level", "tender")
        out.append(kw)

    # 1. documents: requirement-level requests, consolidated per company and document across tenders
    docs: dict = {}
    for r in s.query(EvidenceObligationRequest).filter(EvidenceObligationRequest.job_id.in_([j.id for j in jobs] or [0]),
                                                      EvidenceObligationRequest.status.in_(["open", "requested", "review_required"])).all():
        j = next(x for x in jobs if x.id == r.job_id)
        m["raw"] += 1
        k = (j.company_id, re.sub(r"\s+", " ", r.document.lower()).strip())
        d = docs.setdefault(k, dict(kind="document", title=r.document, company=companies.get(j.company_id), jobs=[], labels=set(),
                                     reason=r.reason, url=f"/jobs/{j.id}/evidence?ob={r.obligation_key}", status=r.status))
        if j.id not in [x.id for x in d["jobs"]]:
            d["jobs"].append(j)
        d["labels"].add(r.label)
    for r in s.query(EvidenceRequest).filter(EvidenceRequest.job_id.in_([j.id for j in jobs] or [0]), EvidenceRequest.status.in_(["open", "requested"])).all():
        j = next(x for x in jobs if x.id == r.job_id)
        m["raw"] += 1
        k = (j.company_id, re.sub(r"\s+", " ", r.title.lower()).strip())
        d = docs.setdefault(k, dict(kind="document", title=r.title, company=companies.get(j.company_id), jobs=[], labels=set(),
                                     reason=r.covers or "Needed to complete the tender forms", url=f"/jobs/{j.id}/evidence", status=r.status))
        if j.id not in [x.id for x in d["jobs"]]:
            d["jobs"].append(j)
    doc_jobs = {}
    for (cid, norm), d in docs.items():
        d["key"] = _key("doc", cid, norm)
        d["where"] = f"{d['company'].name if d['company'] else ''} · " + (", ".join(jt[j.id][1].title for j in d["jobs"] if jt[j.id][1]) if len(d["jobs"]) < 3 else f"{len(d['jobs'])} tenders")
        d["labels"] = sorted(x for x in d["labels"] if x)
        d["level"] = "company" if len(d["jobs"]) > 1 else "tender"
        d["title"] = ("Provide your " + d["title"][0].lower() + d["title"][1:]) if not re.match(r"(?i)provide|upload|renew", d["title"]) else d["title"]
        for j in d["jobs"]:
            doc_jobs.setdefault(j.id, 0)
            doc_jobs[j.id] += 1
        add(**d)
    # 2. company documents that expired or expire soon — one action per document, every affected tender listed
    today = date.today()
    for d in s.query(Document).filter(Document.owner_type.in_(["company", "company_section"]), Document.owner_id.in_(cids or [0]), Document.expires_on.isnot(None)).all():
        exp = parse_date(d.expires_on)
        if not exp or (exp - today).days > 45:
            continue
        m["raw"] += 1
        affected = [j for j in jobs if j.company_id == d.owner_id]
        label = (d.doc_type or d.filename).replace("_", " ")
        add(kind="document", level="company", key=_key("expiry", d.id, d.expires_on), title=("Renew your " if exp < today else "Renew soon: your ") + label,
            company=companies.get(d.owner_id), jobs=affected, where=f"{companies[d.owner_id].name} · company document" + (f" · {len(affected)} tenders affected" if affected else ""),
            reason=f"{'Expired' if exp < today else 'Expires'} {fmt_date(exp)}", url=f"/companies/{d.owner_id}/documents?doc={d.id}",
            doc_url=f"/documents/{d.id}/selected.pdf" if d.owner_type == "company_section" else f"/documents/{d.id}/source")
    # 3. questions and decisions only the customer can answer — one task per tender
    from .preparation import condition_met, latest_responses
    for j in jobs:
        qs = s.query(Question).filter_by(job_id=j.id, status="unanswered").order_by(Question.stage, Question.order).all()
        if not qs:
            continue
        resp = latest_responses(s, j.id)
        groups = {"question": [], "decision": []}
        for q in qs:
            if not condition_met(q.condition, resp):
                continue
            m["raw"] += 1
            groups["decision" if q.decision_authority == "explicit_authorisation" else "question"].append(q)
        for kind, lst in groups.items():
            if not lst:
                continue
            n = len(lst)
            title = (f"Make {n} decision{'s' if n != 1 else ''} for this tender" if kind == "decision"
                     else f"Answer {n} question{'s' if n != 1 else ''} about this tender" if n > 1 else lst[0].text.split("\n")[0][:160])
            add(kind=kind, key=_key("qg", kind, j.id), title=title, company=jt[j.id][0], jobs=[j], where=where(j), n=n,
                reason=", ".join(sorted({q.group for q in lst if q.group}))[:120], parts=[q.text.split("\n")[0][:140] for q in lst[:12]],
                url=f"/jobs/{j.id}/questions#q{lst[0].id}")
    # 4. approvals: commercial, technical, signing requests
    for j in jobs:
        run = s.query(QsRun).filter_by(job_id=j.id, status="completed").order_by(QsRun.id.desc()).first()
        if run and not run.approved_at:
            m["raw"] += 1
            unpriced = ((run.summary or {}).get("by_status") or {}).get("none", 0)
            add(kind="approval", key=_key("qs", j.id, run.id), title="Approve your pricing" if not unpriced else f"Complete your bill of quantities — {unpriced} items still need a rate",
                company=jt[j.id][0], jobs=[j], where=where(j), reason=f"Pricing run {run.id}" + (f" · KES {run.total:,.2f}" if run.total else ""), url=f"/jobs/{j.id}/qs")
        tr = s.query(TechnicalRevision).filter_by(job_id=j.id).order_by(TechnicalRevision.id.desc()).first()
        if tr is not None and tr.state != "approved":
            m["raw"] += 1
            add(kind="approval", key=_key("tech", j.id, tr.id), title="Approve the technical proposal", company=jt[j.id][0], jobs=[j],
                where=where(j), reason=f"Technical revision {tr.revision}", url=f"/jobs/{j.id}/technical")
    for e in xe.pending_requests(s, org, email or ""):
        r = s.get(SubmissionRevision, e.revision_id)
        j = s.get(Job, r.job_id)
        if j and j.id in {x.id for x in jobs}:
            m["raw"] += 1
            add(kind="approval", key=_key("sign", e.id), title="Sign the execution copy", company=jt[j.id][0], jobs=[j], where=where(j),
                reason=f"Requested by {e.actor} · revision {r.id}", url=f"/jobs/{r.job_id}/submission/{r.id}/execution")
    # 5. examiner findings from the latest working draft, grouped by cause; derivable details filled by Studio; findings
    #    already answered since the draft are not asked again; Studio's own failures go to 'problem'
    for j in jobs:
        r = s.query(SubmissionRevision).filter_by(job_id=j.id, status="compiled").order_by(SubmissionRevision.id.desc()).first()
        if not r:
            continue
        c, t = jt[j.id]
        blocking = [f for f in findings_of(r) if f.get("severity") == "blocking"]
        m["raw"] += len(blocking)
        field_ids = [int(f["key"]) for f in blocking if f.get("domain") == "forms" and str(f.get("key", "")).isdigit()]
        derivable = autofill_known(s, j, field_ids, c, t, dry=True) if field_ids and c and t else set()
        m["auto"] += len(derivable)
        answered, by_studio = set(), set()
        for a in s.query(Answer).filter(Answer.job_id == j.id, Answer.field_id.in_(field_ids or [0])).all():
            if a.value not in (None, "", [], {}) and not a.stale and a.status in ("approved", "populated", "not_applicable"):
                (by_studio if (a.derivation or "").startswith("Filled by Studio") else answered).add(a.field_id)
        m["auto"] += len(by_studio - derivable)
        fields = {f.id: f for f in s.query(Field).filter(Field.id.in_(field_ids or [0])).all()}
        forms = {f.id: f for f in s.query(Form).filter(Form.id.in_({x.form_id for x in fields.values()} or {0})).all()}
        groups: dict = {}
        for f in blocking:
            msg = f.get("message") or "Blocking finding"
            key = str(f.get("key", ""))
            if ENGINE_FAULT.search(msg):
                g = groups.setdefault(("problem", "engine"), dict(kind="problem", title="Studio could not complete its checks on this tender", parts=[]))
                g["parts"].append(humanise(msg))
                continue
            if f.get("domain") == "forms" and key.isdigit():
                if int(key) in derivable or int(key) in by_studio:
                    continue  # Studio fills it from your records (autofill_org) — not asked
                if int(key) in answered:
                    m["resolved"] += 1
                    continue
                fld = fields.get(int(key))
                frm = forms.get(fld.form_id) if fld else None
                task = family_of(frm.code if frm else msg.split(":")[0], frm.title if frm else "")
                g = groups.setdefault(("mandatory", task), dict(kind="mandatory", title=task, parts=[], url=f"/jobs/{j.id}/forms" + (f"?form={frm.id}" if frm else "")))
                g["parts"].append(humanise(msg))
                continue
            kind, task = DOMAIN_TASKS.get(f.get("domain"), ("mandatory", None))
            if f.get("domain") in ("requirements", "evidence") and doc_jobs.get(j.id):
                m["resolved"] += 0  # the document request above already asks for it
                g = groups.setdefault(("mandatory", "Provide the documents this tender requires"), dict(kind="mandatory", title="Provide the documents this tender requires", parts=[], url=f"/jobs/{j.id}/evidence"))
                g["parts"].append(humanise(msg))
                continue
            head = msg.split(":")[0].split(" — ")[0]
            task = task or (humanise(head) if len(head) < 70 else humanise(msg)[:120])
            g = groups.setdefault(("mandatory", task), dict(kind="mandatory", title=task, parts=[], url=f"/jobs/{j.id}/submission"))
            g["parts"].append(humanise(msg))
        for (kind, task), g in groups.items():
            n = len(g["parts"])
            title = g["title"] + (f" — {n} details" if n > 1 and kind == "mandatory" else "")
            add(kind=kind, key=_key("blk", j.id, kind, task), title=title, company=c, jobs=[j], where=where(j), n=n,
                reason="Required before this tender can be released" if kind == "mandatory" else "Studio's own processing, not missing information from you",
                parts=g["parts"][:15], url=g.get("url") or f"/jobs/{j.id}/submission")
    # 6. AutoCompile needs (decisions and information the session stopped for), one per session step
    for p in s.query(Project).filter(Project.org_id == org, Project.job_id.in_([j.id for j in jobs] or [0])).all():
        j = next((x for x in jobs if x.id == p.job_id), None)
        for k, v in (p.steps or {}).items():
            needs = [str(n) for n in v.get("needs") or []]
            if not needs:
                continue
            m["raw"] += len(needs)
            add(kind="decision" if k in ("forms", "pricing", "technical") else "question", key=_key("pn", p.id, k), n=len(needs),
                title=needs[0][:160] if len(needs) == 1 else f"AutoCompile needs {len(needs)} answers ({k})", parts=needs[:12],
                company=jt[j.id][0] if j else None, jobs=[j] if j else [], where=where(j) if j else p.title, reason=f"AutoCompile · {k}", url=f"/jobs/{p.job_id}")
    # 7. Studio's own problems (failed processing), one per tender
    for j in jobs:
        failed = s.query(Task).filter(Task.job_id == j.id, Task.status == "failed").order_by(Task.id.desc()).limit(5).all()
        if failed:
            m["raw"] += len(failed)
            add(kind="problem", key=_key("task", j.id, failed[0].id), title=f"Studio could not finish: {failed[0].kind.replace('_', ' ')}" + (f" (+{len(failed) - 1} more)" if len(failed) > 1 else ""),
                company=jt[j.id][0], jobs=[j], where=where(j), reason=(failed[0].error or "")[:200], url=f"/jobs/{j.id}/advanced?tab=usage", task_id=failed[0].id,
                parts=[f"{t.kind.replace('_', ' ')}: {(t.error or '')[:120]}" for t in failed])
    # 8. organisation level: records that may describe the same company or tender, and an office named after a company
    if not scope:
        dups = duplicate_candidates(s, org)
        if dups:
            add(kind="decision", level="organisation", key=_key("dups", len(dups)), title="Review records that may refer to the same company or tender",
                company=None, jobs=[], where="Your office", n=len(dups), parts=[d["title"] for d in dups][:10],
                reason="Nothing is merged until you confirm it with the registration documents", url="/reconcile")
    # history count (what the default view leaves out)
    if not include_history and hist and count_history:
        m["history"] = len(actions_report(s, org, scope, email, include_history=True, count_history=False)["rows"]) - len(out)
    # assignment and working status
    states = {a.key: a for a in s.query(ActionState).filter_by(org_id=org).all()}
    for a in out:
        st = states.get(a["key"])
        a["assignee"], a["due"], a["work"], a["history"] = (st.assignee, st.due, st.status, st.history or []) if st else (None, None, "open", [])
        a["historical"] = any(j.id in hist for j in a.get("jobs") or [] if j) and all(j.id in hist for j in a.get("jobs") or [] if j)
    for a in out:
        a["party"], a["cause"] = action_party(a), action_cause(a)
    m["causes"] = len(out)
    m["customer"] = len([a for a in out if a["kind"] != "problem"])
    m["problems"] = len([a for a in out if a["kind"] == "problem"])
    m["blockers"] = len([a for a in out if a["kind"] == "mandatory"])
    return dict(rows=out, metrics=m)


PARTIES = [("contractor", "You (the contractor)"), ("qs", "Quantity surveyor"), ("technical", "Technical lead"),
           ("signatory", "Authorised signatory"), ("procuring_entity", "Procuring entity (clarification)"), ("studio", "Studio (its own work)")]
CAUSES = [("document_missing", "A document Studio does not hold"), ("document_expired", "A document that has expired or expires soon"),
          ("information", "Information only you hold"), ("decision", "A decision or authorisation"), ("form_details", "Form details still open"),
          ("pricing", "Pricing to complete or approve"), ("technical", "Technical proposal to approve"), ("signature", "Signing and execution"),
          ("records", "Records to reconcile"), ("studio", "Studio's own processing")]


def action_party(a: dict) -> str:
    """D2: who resolves an action - never the contractor for Studio's own failures."""
    k, url, key = a.get("kind"), str(a.get("url") or ""), str(a.get("reason") or "")
    if k == "problem":
        return "studio"
    if "/qs" in url or "pricing" in key.lower():
        return "qs"
    if "/technical" in url or "technical" in key.lower():
        return "technical"
    if "/execution" in url or a.get("title", "").startswith("Sign "):
        return "signatory"
    if re.search(r"clarif", f"{a.get('title')} {key}", re.I):
        return "procuring_entity"
    return "contractor"


def action_cause(a: dict) -> str:
    """D2: the root cause of an action, in the customer's words."""
    k, t, url = a.get("kind"), str(a.get("title") or ""), str(a.get("url") or "")
    if k == "problem":
        return "studio"
    if k == "document":
        return "document_expired" if t.startswith("Renew") else "document_missing"
    if k == "question":
        return "information"
    if k == "decision":
        return "records" if "/reconcile" in url else "decision"
    if k == "approval":
        return "pricing" if "/qs" in url else "technical" if "/technical" in url else "signature" if "/execution" in url else "decision"
    if k == "mandatory":
        if "/forms" in url:
            return "form_details"
        if "/evidence" in url:
            return "document_missing"
        if "/qs" in url:
            return "pricing"
        if "/technical" in url:
            return "technical"
        if "/execution" in url:
            return "signature"
    return "decision"


ACTION_KINDS = [("all", "All actions"), ("mandatory", "Required to release"), ("document", "Documents"), ("question", "Questions"),
                ("decision", "Decisions"), ("approval", "Approvals"), ("problem", "Studio problems")]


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

CO_COOKIE = "office_company"


def company_filter(request, s, org: int, scope: dict | None = None) -> int:
    """The organisation-wide company filter: 0 = all companies (the default). A `company` query parameter wins over the
    remembered choice. The filter narrows what is shown; it never changes the organisation."""
    raw = request.query_params.get("company")
    if raw is None:
        raw = request.cookies.get(CO_COOKIE) or "0"
    try:
        cid = int(raw)
    except ValueError:
        cid = 0
    return cid if cid and cid in company_ids(s, org, scope) else 0


def norm_name(n: str) -> str:
    return " ".join(re.sub(r"\b(the|limited|ltd|plc|k|kenya|company|co|group|holdings)\b|[^a-z0-9 ]", " ", (n or "").lower()).split())


def org_context(s, org: int, scope: dict | None = None) -> dict:
    """Who the office is: its name, its companies, and whether its name looks like one of its companies."""
    from .models import Organisation
    o = s.get(Organisation, org)
    cs = s.query(Company).filter(Company.id.in_(company_ids(s, org, scope, include_archived=False) or [0])).order_by(Company.name).all()
    nn = norm_name(o.name if o else "")
    named_after = next((c for c in cs if nn and norm_name(c.name) == nn), None)
    return dict(org=o, companies=cs, named_after=named_after, kind=((o.settings or {}).get("office_kind") if o else None))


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

WS_TABS = [("overview", "Overview", ""), ("plan", "Draft plan", "/plan"), ("tender", "Tender", "/tender"), ("requirements", "Requirements", "/evidence"),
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
