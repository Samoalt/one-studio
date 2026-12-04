"""Build 6: the API behind the customer experience (the Complete Journey interface served at /).

Public: the landing page, sign-up and log-in. Signed in: home, projects (AutoCompile), the project workspace's
outputs, the Action Centre and the office. Every read and write is scoped to the caller's organisation; the professional
back office (/office and the existing pages) keeps working alongside.
"""
from __future__ import annotations

import os
import re
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from . import auth
from . import autocompile as ac
from .db import session_scope
from .documents import store_upload
from .models import (Answer, Company, CompanyFact, Document, Field, Form as TForm, Job, Membership, Organisation, Project, QsRun,
                     Question, SubmissionRevision, Task, Tender, User)

router = APIRouter()
STATIC = os.path.join(os.path.dirname(__file__), "static", "studio")


def _org(request):
    st = request.state
    return st.org_id, st.user_email, st.role


def _no_viewer(role):
    if role == "viewer":
        raise HTTPException(403, "Viewers cannot change data")


# ------------------------------------------------------------------ the page itself
@router.get("/", include_in_schema=False)
def studio_page():
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ public: sign-up and log-in
@router.post("/api/v2/signup")
def signup(name: str = Form(...), email: str = Form(...), password: str = Form(...), org: str = Form("")):
    if os.getenv("STUDIO_OPEN_SIGNUP", "1") != "1":
        raise HTTPException(403, "Sign-up is by invitation on this installation")
    email = email.strip().lower()
    if "@" not in email or len(password) < 10 or len(name.strip()) < 2:
        raise HTTPException(422, "Enter your name, a valid e-mail and a password of at least 10 characters")
    with session_scope() as s:
        if s.query(User).filter_by(email=email).first():
            raise HTTPException(409, "An account already exists for this e-mail: log in instead")
    uid, oid = auth.create_owner(email, password, name.strip(), org.strip() or f"{name.strip().split()[0]}'s office")
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, auth.make_session(uid, oid), httponly=True, samesite="lax", max_age=auth.SESSION_SECONDS)
    return r


@router.post("/api/v2/login")
def login(email: str = Form(...), password: str = Form(...)):
    got = auth.authenticate(email, password)
    if not got:
        raise HTTPException(401, "E-mail or password not recognised")
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.COOKIE, auth.make_session(*got), httponly=True, samesite="lax", max_age=auth.SESSION_SECONDS)
    return r


@router.get("/api/v2/session")
def session(request: Request):
    """Public: who is signed in (or nobody). The page decides between landing and Studio with it."""
    sess = auth.read_session(request.cookies.get(auth.COOKIE))
    if not sess:
        return {"signed_in": False, "setup_needed": not auth.users_exist()}
    with session_scope() as s:
        u, m = s.get(User, sess["u"]), s.query(Membership).filter_by(user_id=sess["u"], org_id=sess["o"]).first()
        if not u or not m:
            return {"signed_in": False}
        return {"signed_in": True, "name": u.name, "email": u.email, "role": m.role, "org": s.get(Organisation, m.org_id).name}


# ------------------------------------------------------------------ office: organisation and companies
@router.get("/api/v2/me")
def me(request: Request):
    org, email, role = _org(request)
    with session_scope() as s:
        from . import office as _office
        o = s.get(Organisation, org)
        # 1.8.1: a member scoped to some companies sees only those; archived and consolidated records are not bidders
        allowed = set(_office.company_ids(s, org, _office.scope_of(request), include_archived=False))
        cos = [c for c in s.query(Company).filter_by(org_id=org).order_by(Company.name).all() if c.id in allowed]
        facts = {c.id: s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).count() for c in cos}
        docs = {c.id: s.query(Document).filter_by(owner_type="company", owner_id=c.id).count() for c in cos}
        return dict(org=dict(id=o.id, name=o.name, settings=o.settings or {}), user=dict(name=request.state.user_name, email=email, role=role),
                    companies=[dict(id=c.id, name=c.name, facts=facts[c.id], documents=docs[c.id]) for c in cos])


@router.post("/api/v2/org")
def rename_org(request: Request, name: str = Form(...), kind: str = Form(""), country: str = Form("")):
    org, _, role = _org(request)
    if role not in ("owner", "admin"):
        raise HTTPException(403, "Only an administrator renames the office")
    with session_scope() as s:
        o = s.get(Organisation, org)
        o.name = name.strip()[:300] or o.name
        o.settings = dict(o.settings or {}, office_kind=kind[:60], country=country[:60])
    return {"ok": True}


@router.post("/api/v2/companies")
async def new_company(request: Request, name: str = Form(...), files: list[UploadFile] = File(default=[])):
    org, _, role = _org(request)
    _no_viewer(role)
    with session_scope() as s:
        c = Company(name=name.strip()[:300] or "New company", org_id=org)
        s.add(c)
        s.flush()
        cid = c.id
    await _company_files(cid, files)
    return {"id": cid}


async def _company_files(cid, files):
    from . import preparation as prep
    n = 0
    for f in files or []:
        if f and f.filename:
            store_upload("company", cid, f.filename, await f.read())
            n += 1
    if n:
        with session_scope() as s:
            if not [t for t in s.query(Task).filter(Task.kind == "ingest_company", Task.status.in_(["pending", "running"]))
                    if (t.payload or {}).get("company_id") == cid]:
                prep.enqueue(s, "ingest_company", None, {"company_id": cid})
    return n


# ------------------------------------------------------------------ projects (AutoCompile)
@router.post("/api/v2/projects")
async def new_project(request: Request, title: str = Form(""), company_id: str = Form(""), new_company: str = Form(""),
                      mode: str = Form("Independent"), partner: str = Form(""), signatory: str = Form(""), declaration: str = Form("Unknown"),
                      scope: str = Form("complete"), instructions: str = Form(""), tender_id: str = Form(""), market_id: str = Form(""),
                      tender_files: list[UploadFile] = File(default=[]), company_files: list[UploadFile] = File(default=[])):
    """A new project: for a tender already in My tenders (tender_id), a tender from the market feed (market_id — taken
    into My tenders, its documents fetched from the portal), or uploaded tender documents."""
    org, actor, role = _org(request)
    _no_viewer(role)
    files = [f for f in tender_files if f and f.filename]
    picked = None
    if tender_id.strip() or market_id.strip():
        from . import market_routes
        with session_scope() as s:
            if tender_id.strip():
                t = s.get(Tender, int(tender_id) if tender_id.strip().isdigit() else 0)
                if not t or t.org_id != org:
                    raise HTTPException(404, "Tender not found in your tenders")
                picked = t.id
            else:
                if not market_id.strip().isdigit():
                    raise HTTPException(422, "Unknown market tender")
                picked, _ = market_routes.take_into_office(s, org, int(market_id), actor)
            title = title.strip() or s.get(Tender, picked).title
    if len(title.strip()) < 3:
        raise HTTPException(422, "Name the tender")
    if not picked and not files:
        raise HTTPException(422, "Choose a tender, or add the tender documents: Studio reads the tender itself, it does not guess it")
    with session_scope() as s:
        if new_company.strip():
            c = Company(name=new_company.strip()[:300], org_id=org)
            s.add(c)
            s.flush()
            cid = c.id
        else:
            c = s.get(Company, int(company_id or 0))
            if not c or c.org_id != org:
                raise HTTPException(404, "Company not found")
            cid = c.id
        if picked:
            tid = picked
            same = s.query(Project).filter_by(org_id=org, tender_id=tid, company_id=cid).order_by(Project.id).first()
            if same:  # this company already has a project for this tender: open it, never a second one
                return {"id": same.id, "existing": True}
        else:
            t = Tender(org_id=org, title=title.strip()[:500])
            s.add(t)
            s.flush()
            tid = t.id
    for f in files:  # with a chosen tender these are addenda added to it
        store_upload("tender", tid, f.filename, await f.read())
    await _company_files(cid, company_files)
    intake = dict(mode=mode, partner=partner.strip(), signatory=signatory.strip(), declaration=declaration, instructions=instructions.strip())
    try:
        pid = ac.create(org, actor, title=title, company_id=cid, tender_id=tid, scope=scope, intake=intake)
    except (LookupError, ValueError) as e:
        raise HTTPException(422, str(e))
    if instructions.strip():
        with session_scope() as s:
            p = s.get(Project, pid)
            p.messages = [dict(text=instructions.strip()[:4000], by=actor, kind="instruction")]
    return {"id": pid}


def _project(s, org, pid) -> Project:
    p = s.get(Project, pid)
    if not p or p.org_id != org:
        raise HTTPException(404, "Project not found")
    return p


def adopt_workspaces(s, org):
    """Workspaces prepared before Build 6 (or in the office) appear in Studio as projects. Nothing about them changes:
    AutoCompile only reports their state and continues what is missing; it applies no intake answers to them."""
    have = {j for (j,) in s.query(Project.job_id).filter(Project.org_id == org, Project.job_id.isnot(None))}
    for j, c, t in (s.query(Job, Company, Tender).join(Company, Job.company_id == Company.id).join(Tender, Job.tender_id == Tender.id)
                    .filter(Company.org_id == org).order_by(Job.id)):
        if j.id not in have:
            s.add(Project(org_id=org, title=t.title, company_id=c.id, tender_id=t.id, job_id=j.id, scope="complete",
                          intake={"_applied": ["*"], "adopted": True}, created_by="adopted from the office", status="running"))


@router.get("/api/v2/projects")
def projects(request: Request):
    org, _, _ = _org(request)
    with session_scope() as s:
        adopt_workspaces(s, org)
    with session_scope() as s:
        from . import office as _office
        out = []
        scope = _office.scope_of(request)
        allowed = set(_office.company_ids(s, org, scope))
        rows = [p for p in s.query(Project).filter_by(org_id=org).order_by(Project.updated_at.desc()).all()
                if p.company_id in allowed and (not scope or not p.job_id or _office.job_allowed(s, s.get(Job, p.job_id), scope))]
        from collections import Counter
        twins = Counter((p.title, p.company_id) for p in rows)
        for p in rows:
            c = s.get(Company, p.company_id)
            out.append(dict(id=p.id, title=p.title + (f" · workspace #{p.job_id}" if twins[(p.title, p.company_id)] > 1 and p.job_id else ""), company=c.name if c else "", company_id=p.company_id, status=p.status, job_id=p.job_id,
                            needs=sum(len(v.get("needs") or []) for v in (p.steps or {}).values()),
                            updated_at=p.updated_at.isoformat() if p.updated_at else None))
        return out


@router.get("/api/v2/projects/{pid}")
def project(request: Request, pid: int):
    org, _, _ = _org(request)
    with session_scope() as s:
        _project(s, org, pid)
    v = ac.advance(pid)
    with session_scope() as s:
        p = _project(s, org, pid)
        c, t = s.get(Company, p.company_id), s.get(Tender, p.tender_id)
        v.update(company=c.name, tender=dict(id=t.id, title=t.title, reference=t.reference, status=t.status,
                                            files=[d.filename for d in s.query(Document).filter_by(owner_type="tender", owner_id=t.id)]))
    return v


INSTRUCTION_ACTIONS = [  # UX07: the only instructions Studio carries out itself - explicit, unambiguous, existing operations
    (re.compile(r"^\s*(please\s+)?(pause|stop)( (autocompile|the work|work|preparation))?\s*[.!]?\s*$", re.I), "pause"),
    (re.compile(r"^\s*(please\s+)?(resume|continue|carry on)( (autocompile|the work|work|preparation))?\s*[.!]?\s*$", re.I), "resume"),
    (re.compile(r"^\s*(please\s+)?(re)?(compile|assemble|build)( a| the| my)?( new)? (working )?(draft|tender|submission)( now)?\s*[.!]?\s*$", re.I), "compile"),
]


@router.post("/api/v2/projects/{pid}/message")
def message(request: Request, pid: int, text: str = Form(...)):
    """An instruction stays with the project. Studio acts on it only when it is an explicit request for an operation it
    supports (pause, resume, compile the working draft); anything else is recorded and Studio says so - never a
    pretend acknowledgement, never a guess at an ambiguous request."""
    from datetime import datetime, timezone
    org, actor, role = _org(request)
    _no_viewer(role)
    text = text.strip()[:4000]
    if not text:
        raise HTTPException(422, "Write an instruction")
    action = next((a for rx, a in INSTRUCTION_ACTIONS if rx.match(text)), None)
    outcome, task = None, None
    if action in ("pause", "resume"):
        with session_scope() as s:
            p = _project(s, org, pid)
            p.status = "paused" if action == "pause" else "running"
        ac.advance(pid)
        outcome = "I've paused AutoCompile: running steps finish, nothing new starts." if action == "pause" else "I've resumed AutoCompile."
    elif action == "compile":
        try:
            task = compile_now(request, pid)["revision"]
            outcome = f"I've started assembling a new working draft (revision {task})."
        except HTTPException as e:
            outcome = f"I could not start a new working draft: {e.detail}"
    else:
        outcome = ("Recorded with this project. I don't act on free-text instructions by myself: answer, add documents, approve or "
                   "retry from Studio's actions, or make detailed edits in Your Office.")
    with session_scope() as s:
        p = _project(s, org, pid)
        p.messages = list(p.messages or []) + [dict(text=text, by=actor, kind="instruction", at=datetime.now(timezone.utc).isoformat(),
                                                    action=action, outcome=outcome)]
    return {"ok": True, "action": action, "outcome": outcome, "revision": task}


@router.post("/api/v2/projects/{pid}/state/{action}")
def pause_resume(request: Request, pid: int, action: str):
    org, _, role = _org(request)
    _no_viewer(role)
    if action not in ("pause", "resume"):
        raise HTTPException(404)
    with session_scope() as s:
        p = _project(s, org, pid)
        p.status = "paused" if action == "pause" else "running"
    return ac.advance(pid)


INTAKE = {  # UX07: what a document is decides where it goes - never a tender document silently filed as company evidence
    "main_tender": ("tender", "MAIN TENDER — "), "addendum": ("tender", "ADDENDUM — "), "blank_boq": ("tender", "BOQ — "),
    "company_profile": ("company", ""), "company_evidence": ("company", ""),
    "priced_boq": (None, "Studio does not read a bill you priced yourself: enter or import your rates in the QS workbook in Your Office."),
    "technical_proposal": (None, "Studio does not import a technical proposal you wrote: the technical workspace in Your Office holds it."),
    "other": (None, "Studio has no reader for this kind of document yet: keep it with the tender in Your Office."),
}


@router.post("/api/v2/projects/{pid}/documents")
async def add_documents(request: Request, pid: int, target: str = Form("tender"), kind: str = Form(""), files: list[UploadFile] = File(...)):
    """More documents into a running project, routed by what they are. Company records go to the Company Master (read
    once; an identical file is never read again). Tender documents go to the tender: while it is unread they join it;
    once it has been read (for example only its bill of quantities), the main tender or an addendum makes a new tender
    version for the same project - the earlier version and its work are kept, the customer's answers, a pricing run of
    the very same bill and the technical revision carry over, and the affected outputs are prepared again."""
    import hashlib
    org, actor, role = _org(request)
    _no_viewer(role)
    kind = kind or ("company_evidence" if target == "company" else "main_tender")
    if kind not in INTAKE:
        raise HTTPException(422, "Unknown document type")
    dest, label = INTAKE[kind]
    if dest is None:
        raise HTTPException(409, label)
    with session_scope() as s:
        p = _project(s, org, pid)
        cid, tid, analysed = p.company_id, p.tender_id, s.get(Tender, p.tender_id).status == "analysed"
        have = {d.sha256 for d in s.query(Document).filter_by(owner_type="tender", owner_id=tid)}
    if dest == "company":
        await _company_files(cid, files)
        return dict(ac.advance(pid), routed="company")
    data = [(f.filename, await f.read()) for f in files if f and f.filename]
    new = [(n, b) for n, b in data if hashlib.sha256(b).hexdigest() not in have]
    if not new:
        raise HTTPException(409, "Studio already has this tender document: it is not read or priced twice")
    if not analysed:
        with session_scope() as s:
            busy = s.query(Task).filter(Task.kind == "ingest_tender", Task.status == "running").all()
            if [t for t in busy if (t.payload or {}).get("tender_id") == tid]:
                raise HTTPException(409, "Studio is reading the tender right now: add this document when it finishes")
        for n, b in new:
            store_upload("tender", tid, label + n if kind != "main_tender" else n, b)
        return dict(ac.advance(pid), routed="tender")
    from . import workstation_routes as ws
    with session_scope() as s:
        p = _project(s, org, pid)
        new_tid = ws.new_tender_version(s, p.tender_id, org, actor)
        prev = [x for x in list((p.intake or {}).get("_previous_jobs") or []) + [p.job_id] if x]
        intake = {k: v for k, v in (p.intake or {}).items() if k != "_applied"}
        p.intake = dict(intake, _previous_jobs=prev)
        p.tender_id, p.job_id = new_tid, None
        steps = dict(p.steps or {})
        for k in ("tender", "requirements", "forms", "evidence", "examiner", "submission"):
            steps.pop(k, None)
        p.steps, p.status = steps, "running"
    for n, b in new:
        store_upload("tender", new_tid, label + n, b)
    with session_scope() as s:
        from . import preparation as prep
        prep.enqueue(s, "ingest_tender", None, {"tender_id": new_tid})
    return dict(ac.advance(pid), routed="tender_version", tender_id=new_tid)


@router.get("/api/v2/projects/{pid}/command")
def command_centre(request: Request, pid: int):
    """UX07: the Agent Command Centre's read model (agents, narrative, decisions, deliverables) over the real records."""
    from . import command
    org, _, _ = _org(request)
    with session_scope() as s:
        _project(s, org, pid)
    try:
        ac.advance(pid)
    except Exception:  # noqa: BLE001  (the read model never fails because the state machine could not move)
        pass
    with session_scope() as s:
        try:
            return JSONResponse(command.view(s, org, pid))
        except LookupError:
            raise HTTPException(404)


@router.get("/api/v2/projects/{pid}/commercial/agent")
def commercial_view(request: Request, pid: int):
    """COM09: the Commercial Agent's ledger - coverage, contributions, expenditure, and every unresolved line with its reason."""
    from . import commercial
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The preparation workspace is not open yet")
        v = commercial.view(s, j)
        jid = j.id
    return {"commercial": v, "lines": commercial.lines(jid)}


@router.post("/api/v2/projects/{pid}/commercial")
def commercial_policy(request: Request, pid: int, action: str = Form(...), max_tokens: int = Form(0), max_web_searches: int = Form(0),
                      max_usd: str = Form(""), batch: int = Form(0)):
    """COM09 research policy for this workspace: authorise automatic market research within limits, pause or resume.
    Owners and admins only - it authorises paid work. The step resumes on the worker; nothing waits for the browser."""
    from . import commercial, preparation
    org, actor, role = _org(request)
    if role not in ("owner", "admin"):
        raise HTTPException(403, "Only an owner or admin can authorise paid research")
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The preparation workspace is not open yet")
        jid = j.id
    ch = {}
    if action == "authorise":
        ch = dict(authorised=True, paused=False)
        if max_tokens:
            ch["max_tokens"] = max(1000, max_tokens)
        if max_web_searches:
            ch["max_web_searches"] = max(1, max_web_searches)
        if batch:
            ch["batch"] = max(1, min(batch, 20))
        if max_usd.strip():
            try:
                ch["max_usd"] = max(0.0, float(max_usd))
            except ValueError:
                raise HTTPException(422, "The expenditure limit must be a number (USD)")
    elif action == "pause":
        ch = dict(paused=True)
    elif action == "resume":
        ch = dict(paused=False)
    elif action == "withdraw":
        ch = dict(authorised=False)
    else:
        raise HTTPException(422, "Unknown action")
    pol = commercial.set_policy(jid, ch, actor)
    if action in ("authorise", "resume"):
        with session_scope() as s:
            preparation.enqueue(s, "commercial_intel", jid, {})
    return {"policy": {k: pol.get(k) for k in ("authorised", "paused", "max_tokens", "max_web_searches", "max_usd", "batch")}}


@router.post("/api/v2/projects/{pid}/approve/{what}")
def approve_output(request: Request, pid: int, what: str, run_id: int = Form(0), revision: int = Form(0), note: str = Form("")):
    """Inline approval from Studio through the very same service calls as Your Office (qs.approve, technical approve):
    every safeguard stays - only the latest completed run, every line priced, no open blocking reconciliation, owners
    and admins for the technical proposal, a recorded note. Nothing is simplified or bypassed."""
    from . import pricelib, qs as qsmod, technical_studio as tstudio
    org, actor, role = _org(request)
    if role not in ("owner", "admin", "member"):
        raise HTTPException(403, "Your role cannot approve")
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The preparation workspace is not open yet")
        jid = j.id
    try:
        if what == "commercial":
            value = qsmod.approve(jid, run_id, actor, None)
            try:
                pricelib.record_approved(run_id, org, actor)
            except Exception:  # noqa: BLE001  (the price library is a convenience; the approval stands)
                pass
            out = {"approved": "commercial", "value": value}
        elif what == "technical":
            tstudio.approve(jid, org, actor, role, revision, note)
            out = {"approved": "technical", "revision": revision}
        else:
            raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))
    ac.advance(pid)
    return out


# ------------------------------------------------------------------ project outputs
def _job(s, org, pid):
    p = _project(s, org, pid)
    j = s.get(Job, p.job_id) if p.job_id else None
    return p, j


@router.get("/api/v2/projects/{pid}/forms")
def forms(request: Request, pid: int):
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"forms": [], "questions": []}
        rows = (s.query(Answer, Field, TForm).join(Field, Answer.field_id == Field.id).join(TForm, Field.form_id == TForm.id)
                .filter(Answer.job_id == j.id).order_by(TForm.page_start, Field.order).all())
        out = {}
        for a, f, fm in rows:
            x = out.setdefault(fm.id, dict(code=fm.code, title=fm.title, fields=[]))
            x["fields"].append(dict(label=f.label, value=a.value if not isinstance(a.value, (dict, list)) else str(a.value)[:300], status=a.status))
        qs = [dict(id=q.id, text=q.text, stage=q.stage, status=q.status, type=q.answer_type,
                   options=q.options or [], suggested=q.suggested) for q in
              s.query(Question).filter(Question.job_id == j.id, Question.status.in_(["unanswered", "proposed"])).order_by(Question.stage, Question.order)]
        return {"forms": list(out.values()), "questions": qs, "job_id": j.id}


@router.get("/api/v2/projects/{pid}/form-coverage")
def form_coverage(request: Request, pid: int):
    """Every form the tender reading found, what became of it and why; then field coverage of the applicable forms,
    with signature-reserved and not-applicable fields reported apart from preparation coverage."""
    from collections import Counter
    from . import preparation as prep
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"forms": [], "summary": {}}
        res = prep.latest_responses(s, j.id)
        allf = prep.job_forms(s, j, status=None).order_by(TForm.document_id, TForm.page_start, TForm.id).all()
        rows, by_status = [], Counter()
        ans = {a.field_id: a for a in s.query(Answer).filter_by(job_id=j.id)}
        fields = Counter()
        for f in allf:
            inst = f.job_id is not None
            applicable = prep.form_applicable(f, res) if f.status == "active" else None
            if f.status != "active":
                outcome = {"routed": "routed to its workflow", "duplicate": "duplicate copy", "reference": "reference in a checklist",
                           "excluded": "excluded", "deferred": "deferred", "superseded": "superseded by a validated template"}.get(f.status, f.status)
            elif applicable is False:
                outcome = "not applicable to this bid"
            elif applicable is None:
                outcome = "applicability undecided"
            else:
                outcome = "repeat instance" if inst else "prepared"
            by_status[outcome] += 1
            fc = Counter()
            if outcome in ("prepared", "repeat instance"):
                for fld in f.fields:
                    a = ans.get(fld.id)
                    st = a.status if a else "no answer record"
                    fc[st] += 1
                    fields[st] += 1
            rows.append(dict(code=f.code, title=f.title, status=f.status, outcome=outcome, reason=f.status_reason,
                             applicability=f.applicability, pages=[f.page_start, f.page_end], instance=inst,
                             routed_to=f.routed_to, fields=dict(fc)))
        sig, na = fields.get("reserved_for_signature", 0), fields.get("not_applicable", 0)
        prepared = fields.get("populated", 0) + fields.get("approved", 0)
        base = sum(fields.values()) - sig - na
        return {"forms": rows, "summary": dict(
            discovered=sum(1 for r in rows if not r["instance"]), instances=sum(1 for r in rows if r["instance"]),
            outcomes=dict(by_status), fields_total=sum(fields.values()), signature_reserved=sig, not_applicable=na,
            to_prepare=base, prepared=prepared, coverage_pct=round(100 * prepared / base, 1) if base else None,
            open=dict((k, v) for k, v in fields.items() if k not in ("populated", "approved", "reserved_for_signature", "not_applicable")))}


@router.post("/api/v2/projects/{pid}/answers")
async def answer(request: Request, pid: int):
    """The customer's answers to Studio's questions; AutoCompile continues with them."""
    from . import preparation as prep
    org, _, role = _org(request)
    _no_viewer(role)
    body = await request.json()
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The workspace is not open yet")
        valid = {q.id for q in s.query(Question).filter_by(job_id=j.id)}
        jid = j.id
    answers = {int(k): v for k, v in (body.get("answers") or {}).items() if int(k) in valid and v not in (None, "")}
    if answers:
        from .decisions import spec
        with session_scope() as s:
            keys = {q.id: q.question_key for q in s.query(Question).filter(Question.id.in_(list(answers)))}
        legal = [qid for qid in answers if spec(keys.get(qid, ""))["legal"]]
        confirmed = set(int(x) for x in body.get("confirmed") or []) | (set(answers) if body.get("confirm") is True else set())
        if [q for q in legal if q not in confirmed]:
            # UX09: a legal declaration is never recorded without the customer's explicit confirmation
            raise HTTPException(422, "Legal declarations need explicit confirmation on behalf of the bidder")
        from datetime import datetime, timezone
        _, actor, _ = _org(request)
        details = {qid: dict(confirmation=dict(by=actor, at=datetime.now(timezone.utc).isoformat())) for qid in legal}
        prep.submit_responses(jid, answers, details=details)
    return ac.advance(pid)


# ------------------------------------------------------------------ UX09 typed decisions
def _decision_job(request, pid, write=False):
    org, actor, role = _org(request)
    if write:
        _no_viewer(role)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The workspace is not open yet")
        return j.id, actor


@router.get("/api/v2/projects/{pid}/decisions")
def decisions_view(request: Request, pid: int):
    """Every customer decision as a typed contract: options the tender permits, the recommendation and its evidence,
    validation, dependencies, state, history and what happens after confirmation. Deterministic (no AI)."""
    from . import decisions as dec
    jid, _ = _decision_job(request, pid)
    return dec.build(jid)


@router.post("/api/v2/projects/{pid}/decisions/{key:path}/nominate")
async def decision_nominate(request: Request, pid: int, key: str, name: str = Form(...), role: str = Form(""),
                            qualifications: str = Form(""), years: str = Form(""), experience: str = Form(""),
                            engagement: str = Form("not_stated"), files: list[UploadFile] = File(default=[])):
    """A new person for a role: a provisional nomination linked to the Company Master; the CV (optional) is read by the
    existing company ingestion. A name alone never establishes a qualification."""
    from . import decisions as dec
    jid, actor = _decision_job(request, pid, write=True)
    data = [(f.filename, await f.read()) for f in files or [] if f and f.filename]
    try:
        c = dec.nominate(jid, key, actor, name=name, role=role, qualifications=qualifications, years=years, experience=experience,
                         engagement=engagement, files=data)
    except dec.Invalid as e:
        raise HTTPException(422, str(e))
    ac.advance(pid)
    return c


@router.post("/api/v2/projects/{pid}/decisions/{key:path}/evidence")
async def decision_evidence(request: Request, pid: int, key: str, files: list[UploadFile] = File(...)):
    """Evidence for a decision (a CV, a certificate, a completion certificate, a logbook or a lease) uploaded where the
    decision is answered: it goes to the Company Vault and is read by the existing company ingestion."""
    from . import preparation as prep
    jid, _ = _decision_job(request, pid, write=True)
    org, _, _ = _org(request)
    with session_scope() as s:
        p = _project(s, org, pid)
        cid = p.company_id
    n = 0
    for f in files or []:
        if f and f.filename:
            store_upload("company", cid, f.filename, await f.read())
            n += 1
    if n:
        with session_scope() as s:
            prep.enqueue(s, "ingest_company", None, {"company_id": cid})
    ac.advance(pid)
    return {"stored": n, "key": key}


@router.post("/api/v2/projects/{pid}/projects")
async def decision_add_project(request: Request, pid: int, name: str = Form(...), client: str = Form(""), value: str = Form(""),
                               completion: str = Form(""), scope: str = Form(""), role: str = Form(""),
                               files: list[UploadFile] = File(default=[])):
    from . import decisions as dec
    jid, actor = _decision_job(request, pid, write=True)
    data = [(f.filename, await f.read()) for f in files or [] if f and f.filename]
    try:
        c = dec.add_project(jid, actor, name=name, client=client, value=value, completion=completion, scope=scope, role=role, files=data)
    except dec.Invalid as e:
        raise HTTPException(422, str(e))
    return c


@router.post("/api/v2/projects/{pid}/decisions/{key:path}")
async def decision_answer(request: Request, pid: int, key: str):
    """Answer one typed decision ({value, details?, confirm?, later?}) or run a bulk action ({action}); returns the
    decision as it now stands. Only the outputs that consume it are refreshed (the existing follow-up step)."""
    from . import decisions as dec
    jid, actor = _decision_job(request, pid, write=True)
    body = await request.json()
    try:
        c = dec.bulk(jid, body["action"], body, actor) if body.get("action") else dec.answer(jid, key, body, actor)
    except dec.Invalid as e:
        raise HTTPException(422, str(e))
    ac.advance(pid)
    return c


@router.get("/api/v2/projects/{pid}/requirements")
def requirements(request: Request, pid: int):
    from . import evidence_intel as ei
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"rows": []}
        jid = j.id
    a = ei.assess(jid, org)
    rows = [dict(label=r.get("label"), text=(r.get("text") or "")[:300], stage=r.get("stage"), status=r.get("status"),
                 why=(r.get("why") or r.get("reason") or "")[:300], workflow=r.get("workflow")) for r in a.get("rows") or []]
    return {"rows": rows, "closing": str(a.get("closing") or "")}


@router.get("/api/v2/projects/{pid}/commercial")
def commercial(request: Request, pid: int):
    from . import qs as qsmod
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"run": None}
        run = qsmod.latest_run(s, j.id)
        appr = qsmod.approved_run(s, j.id)
        if not run:
            return {"run": None, "job_id": j.id}
        out = dict(id=run.id, status=run.status, total=run.total, approved=bool(appr and appr.id == run.id), job_id=j.id,
                   total_text=qsmod.format_kes(run.total) if run.total is not None else None)
        sid = run.service_id
    if run.status == "completed" and sid:
        try:
            lines = qsmod.items(sid)
            out.update(lines=len(lines), unpriced=sum(1 for x in lines if x.get("status") == "none"))
        except Exception:  # noqa: BLE001
            pass
    return {"run": out, "job_id": out["job_id"]}


@router.get("/api/v2/projects/{pid}/technical")
def technical(request: Request, pid: int):
    from . import technical_studio as ts
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"revision": None}
        row = ts.latest(s, j.id)
        if not row:
            return {"revision": None, "job_id": j.id}
        f = (row.result or {}).get("findings") or []
        res = row.result or {}
        con = res.get("contract") or {}
        return dict(revision=row.revision, state=row.state, job_id=j.id, working_days=res.get("working_days"),
                    contract_workdays=con.get("workdays"), contract_period=con.get("period"), contract_basis=con.get("basis"),
                    finish_date=(res.get("schedule") or [{}])[-1].get("finish") if res.get("schedule") else None,
                    cost=res.get("cost_reconciliation") or {"in_packages": res.get("mapped_cost")},
                    findings=[dict(severity=x["severity"], message=x["message"][:240]) for x in f][:60],
                    packages=len((row.model or {}).get("activities") or []))


@router.get("/api/v2/projects/{pid}/readiness")
def project_readiness(request: Request, pid: int):
    """UX03 in Studio: the tender assessed against the company's information and evidence so far."""
    from . import draft_plan, readiness
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            t = s.get(Tender, p.tender_id)
            return {"state": "assessing", "note": "Studio is reading the tender" if t.status != "analysed" else
                    "Opening the preparation workspace: the assessment follows in a moment"}
        jid = j.id
        intake = p.intake or {}
        opening = j.stage == "A" and not intake.get("adopted") and "_applied" not in intake  # intake answers not applied yet
        busy = opening or s.query(Task).filter(Task.job_id == jid, Task.status.in_(["pending", "running"]),
                                    Task.kind.in_(["prepare_initial", "prepare_rerun", "recompile", "prepare_followup", "ingest_tender"])).count()
    if busy:  # a partial reading is never presented as the assessment
        return {"state": "assessing", "job_id": jid, "note": "Studio is reading the tender's requirements"}
    plan = draft_plan.plan(jid, org)
    from . import preparation as prep
    with session_scope() as s:
        job = s.get(Job, jid)
        out = readiness.assessment(s, job, plan)
        decisions = []
        if job.stage == "A":  # decisions only the customer can make; the forms' requirements follow them
            resp = prep.latest_responses(s, jid)
            decisions = [dict(id=q.id, text=q.text, options=q.options or [], suggested=q.suggested) for q in
                         s.query(Question).filter(Question.job_id == jid, Question.stage == "A", Question.status.in_(["unanswered", "proposed"]))
                         .order_by(Question.order) if prep.condition_met(q.condition, resp)]
    return dict(out, state="assessed", job_id=jid, decisions=decisions, partial=bool(decisions),
                partial_note=("Studio has assessed the tender's mandatory requirements. The prescribed forms and their qualification "
                              "requirements are assessed as soon as you answer " + ("this question." if len(decisions) == 1 else "these questions."))
                if decisions else "")


@router.post("/api/v2/projects/{pid}/compile")
def compile_now(request: Request, pid: int):
    """Compile a working draft now, with whatever supported information is available (never gated on completeness)."""
    from . import submission as sub
    org, actor, role = _org(request)
    _no_viewer(role)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            raise HTTPException(409, "The preparation workspace is not open yet: Studio is still reading the tender")
        jid = j.id
    try:
        data, _ = sub.examine(jid, org)
        rid = sub.queue(jid, org, actor, sub.default_options(data))
    except (LookupError, ValueError) as e:
        raise HTTPException(409, str(e))
    return {"revision": rid}


@router.get("/api/v2/projects/{pid}/submission")
def submission(request: Request, pid: int):
    from . import submission as sub
    org, _, _ = _org(request)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        if not j:
            return {"revision": None}
        r = s.query(SubmissionRevision).filter_by(job_id=j.id, org_id=org).order_by(SubmissionRevision.id.desc()).first()
        if not r:
            return {"revision": None, "job_id": j.id}
        ev = [e.kind for e in sub.events(s, r)]
        snap = r.snapshot or {}
        ex = snap.get("examiner") or {}
        man = snap.get("manifest") or {}
        vols = man.get("draft_volumes") or []
        pages = man.get("draft_pages") or []
        groups = sub.grouped(ex.get("findings") or []) if ex else []
        return dict(revision=r.id, status=r.status, error=r.error, job_id=j.id, events=ev,
                    volumes=[dict(name=v["name"], pages=v["pages"]) for v in vols],
                    sections=[dict(kind=x["section"], title=x["title"], volume=x["volume"], page_from=x["page_from"], page_to=x["page_to"],
                                   placeholder=bool((x.get("source") or {}).get("placeholder"))) for x in pages],
                    findings=[dict(domain=f["domain"], severity=f["severity"], message=f["message"][:300]) for f in ex.get("findings") or []],
                    groups=[dict(title=g["title"], severity=g["severity"], domain=g["domain"], fields=g["fields"][:12], where=g.get("where")) for g in groups],
                    can_execute=ex.get("can_prepare_execution"), approved="execution_approved" in ev, released="final_released" in ev,
                    execution=(snap.get("execution") or {}).get("requirements") or [])


@router.get("/api/v2/projects/{pid}/page/{vol}/{n}.png")
def draft_page(request: Request, pid: int, vol: str, n: int, w: int = 600):
    import fitz
    from . import submission as sub
    org, _, _ = _org(request)
    if not re.fullmatch(r"volume-\d{2}\.pdf", vol):
        raise HTTPException(404)
    with session_scope() as s:
        p, j = _job(s, org, pid)
        r = s.query(SubmissionRevision).filter_by(job_id=j.id, org_id=org, status="compiled").order_by(SubmissionRevision.id.desc()).first() if j else None
        if not r or ("draft-" + vol) not in r.artifacts:
            raise HTTPException(404)
        raw = sub.read_blob(r, r.artifacts["draft-" + vol])
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        if not 1 <= n <= len(pdf):
            raise HTTPException(404)
        pg = pdf[n - 1]
        z = max(80, min(1200, w)) / pg.rect.width
        png = pg.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})


# ------------------------------------------------------------------ the Action Centre
@router.get("/api/v2/actions")
def actions(request: Request):
    from . import execution as xe
    org, email, _ = _org(request)
    out = []
    with session_scope() as s:
        for p in s.query(Project).filter_by(org_id=org).order_by(Project.updated_at.desc()):
            for k, v in (p.steps or {}).items():
                for n in v.get("needs") or []:
                    out.append(dict(kind="decision" if k in ("forms", "pricing", "technical") else "info", project=p.id, title=p.title, step=k, item=n))
        for e in xe.pending_requests(s, org, email):
            r = s.get(SubmissionRevision, e.revision_id)
            out.append(dict(kind="approval", project=None, job_id=r.job_id, revision=r.id, title="Signing requested",
                            item=f"Execution copy revision {r.id} — requested by {e.actor}", url=f"/jobs/{r.job_id}/submission/{r.id}/execution"))
    return out


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi.responses import FileResponse
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "studio", "favicon-32.png"), media_type="image/png")


@router.get("/api/v2/tender-search")
def tender_search(request: Request, q: str = ""):
    """For the wizard's first step: tenders already in My tenders, and tenders published on the portal (the AutoBonds
    market feed), best matched on the tender number. An empty query lists your most recent tenders."""
    from . import market, office
    from .market_routes import norm_ref
    from .models import MarketTender
    org, _, _ = _org(request)
    qn, ql = norm_ref(q), q.strip().lower()
    looks_like_ref = bool(re.search(r"[/\\-]|\d", ql))  # a tender number: matched on the number, not on words
    words = [w for w in re.findall(r"[a-z]{3,}", ql)]

    def score(ref, title, entity=""):
        r = norm_ref(ref)
        if qn and r and r == qn:
            return 100
        if len(qn) >= 3 and r and r.startswith(qn):
            return 90
        if len(qn) >= 4 and r and qn in r:
            return 80
        if looks_like_ref and len(qn) >= 4:
            return 0
        hay = f"{title or ''} {entity or ''} {ref or ''}".lower()
        if words and all(re.search(r"\b" + re.escape(w), hay) for w in words):  # each word at the start of a word
            return 40
        return 0

    with session_scope() as s:
        mine = []
        projects = {}
        for p in s.query(Project).filter_by(org_id=org).all():
            projects.setdefault(p.tender_id, []).append(p.company_id)
        cos = {c.id: c.name for c in s.query(Company).filter_by(org_id=org).all()}
        for t in s.query(Tender).filter_by(org_id=org).order_by(Tender.id.desc()).all():
            o = t.office or {}
            if o.get("superseded_by"):
                continue
            sc = score(t.reference, t.title, o.get("procuring_entity")) if q.strip() else 1
            if not sc:
                continue
            c = office.closing_of(s, t)
            mine.append(dict(kind="mine", id=t.id, title=t.title, reference=t.reference or "", entity=o.get("procuring_entity") or "",
                             closing=office.fmt_date(c), past=bool(c and c < date.today()), score=sc,
                             documents=s.query(Document).filter_by(owner_type="tender", owner_id=t.id).count(), fetching=bool(o.get("fetching")),
                             bidders=sorted({cos.get(x, "") for x in projects.get(t.id, []) if cos.get(x)}), market_id=o.get("market_id")))
        mine.sort(key=lambda x: (-x["score"], x["past"]))
        have = {x["market_id"] for x in mine if x.get("market_id")}
        feed = []
        if q.strip():
            mapped = market.mine_map(s, org)
            for t in s.query(MarketTender).filter(MarketTender.active.is_(True)).all():
                sc = score(t.reference, t.title, t.entity)
                if sc and t.id not in have:
                    c = office.parse_date(t.closes_on)
                    feed.append(dict(kind="market", id=t.id, title=t.title.title() if t.title.isupper() else t.title, reference=t.reference or "",
                                     entity=t.entity or "", closing=office.fmt_date(c), past=bool(c and c < date.today()), score=sc,
                                     documents=len(t.documents or []), in_mine=mapped.get(t.id), category=t.category or ""))
            feed.sort(key=lambda x: (-x["score"], x["past"], x["closing"]))
        cov = s.query(MarketTender).filter(MarketTender.active.is_(True)).count()
    return {"mine": mine[:8], "market": feed[:10], "market_size": cov}
