"""ONE STUDIO web application (FastAPI + server-rendered pages) on the Forms Lab knowledge core."""
import json
from datetime import datetime, timezone
import os
import re
from urllib.parse import quote

from fastapi import FastAPI, File, Form as F, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response as Raw
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func

from . import auth, budget, evidence, exports, inspector, preparation, pricelib, qs
from .version import CORE_VERSION, NAME as BUILD_NAME, VERSION
from .config import settings
from .db import init_db, session_scope
from .documents import store_upload
from .models import (
    MANDATES, Answer, Company, CompanyFact, Criterion, Document, EvidenceLink, Field, Form, Job, Membership, Organisation, QsRun, Question,
    RateBook, Response, Task, Tender, TenderFact, Usage, User,
)
from .preparation import condition_met, latest_responses, readiness

BASE = os.path.dirname(__file__)
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    os.makedirs(settings.storage_dir, exist_ok=True)
    init_db()
    auth.bootstrap_owner()
    print(f"[one-studio] {BUILD_NAME} — build {VERSION} — model provider {settings.llm_provider}", flush=True)
    yield


app = FastAPI(title=f"ONE STUDIO {VERSION}", lifespan=lifespan)
app.middleware("http")(auth.guard)
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE, "templates"))
templates.env.filters["tojson_attr"] = lambda v: json.dumps(v)


def _local(dt, fmt="%d %b %Y %H:%M"):
    """Times are stored in UTC; people read them in their own time zone (STUDIO_TZ, default Africa/Nairobi)."""
    if dt is None:
        return ""
    from datetime import timezone as _tz
    from zoneinfo import ZoneInfo
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz.utc)
    return dt.astimezone(ZoneInfo(os.getenv("STUDIO_TZ", "Africa/Nairobi"))).strftime(fmt)


templates.env.filters["local"] = _local


def page(request, name, **ctx):
    st = request.state
    if getattr(st, "org_id", None) and "nav" not in ctx:
        from . import office
        with session_scope() as _s:
            ctx["nav"] = office.nav_counts(_s, st.org_id, office.scope_of(request), getattr(st, "user_email", None))
            oc = office.org_context(_s, st.org_id, office.scope_of(request))
            ctx.setdefault("oc", dict(companies=[(c.id, c.name) for c in oc["companies"]], named_after=oc["named_after"].name if oc["named_after"] else None,
                                      co=office.company_filter(request, _s, st.org_id, office.scope_of(request))))
            jid = request.path_params.get("jid") if request.url.path.startswith("/jobs/") else None
            if jid and "ws" not in ctx:
                _j = _s.get(Job, int(jid))
                if _j:
                    ctx["ws"] = office.ws_head(_s, _j)
                    from . import activity
                    ctx["ws"]["activity"] = activity.job_activity(_s, _j)
                    ctx["ws_tab"] = office.ws_tab_of(request.url.path)
            try:  # D1: every page carries Studio's operations for this office (the dock), and keeps them current
                from . import activity as _act, qs as _qs
                _qs.reconcile_runs(_s)
                _ops = _act.operations(_s, st.org_id, office.scope_of(request))
                ctx["agent"] = dict(ops=_ops, summary=_act.summary(_ops), job=jid or "")
            except Exception:  # noqa: BLE001  (a status panel never takes a page down)
                ctx["agent"] = None
    ctx.update(request=request, provider=settings.llm_provider, version=VERSION, build_name=BUILD_NAME,
               me={"name": getattr(st, "user_name", None), "email": getattr(st, "user_email", None),
                   "org": getattr(st, "org_name", None), "role": getattr(st, "role", None)})
    return templates.TemplateResponse(request, name, ctx)


def back(url):
    return RedirectResponse(url, status_code=303)


# COM09.1: an Office form post that fails (too large, refused, not found...) is answered inside the Office with what to do
# next, never with a raw JSON body. API and fetch requests keep their JSON errors.
from starlette.exceptions import HTTPException as _StarletteHTTPException  # noqa: E402
from fastapi.exception_handlers import http_exception_handler as _default_http  # noqa: E402

FORM_ERROR_GUIDANCE = [
    (r"too many fields|maximum number of fields|too many files|part exceeded",
     "This page sent more values in one request than Studio accepts. Large workbooks now save only the rates you changed: "
     "go back, check your changes are still shown (they are kept in this browser) and save again. If it happens again, save "
     "one bill at a time."),
    (r"not reachable|unavailable", "A Studio service is restarting. Your changes are kept: go back and try again in a minute."),
]


@app.exception_handler(_StarletteHTTPException)
async def _form_errors(request: Request, exc: _StarletteHTTPException):
    ctype = request.headers.get("content-type", "")
    accept = request.headers.get("accept", "")
    is_form = request.method == "POST" and ("application/x-www-form-urlencoded" in ctype or "multipart/form-data" in ctype)
    if not is_form or request.url.path.startswith("/api/") or "text/html" not in accept or exc.status_code in (401,):
        return await _default_http(request, exc)
    import re as _re
    detail = str(exc.detail or "The request could not be completed")
    guide = next((g for rx, g in FORM_ERROR_GUIDANCE if _re.search(rx, detail, _re.I)), "Go back to the page: your entries are still there. "
                 "Correct what the message says and try again.")
    try:
        r = page(request, "office/request_error.html", detail=detail, guide=guide, status=exc.status_code,
                 referer=request.headers.get("referer") or "/")
        r.status_code = exc.status_code
        return r
    except Exception:  # noqa: BLE001 - the error page must never fail itself
        return HTMLResponse(f"<p>{detail}</p><p>{guide}</p><p><a href='javascript:history.back()'>Go back</a></p>", status_code=exc.status_code)


def _running(s, **filters):
    q = s.query(Task).filter(Task.status.in_(["pending", "running"]))
    if "job_id" in filters:
        q = q.filter(Task.job_id == filters["job_id"])
    if "kind" in filters:
        q = q.filter(Task.kind == filters["kind"])
    tasks = q.all()
    if "payload_key" in filters:
        k, v = filters["payload_key"]
        tasks = [t for t in tasks if (t.payload or {}).get(k) == v]
    return tasks


# ---------------------------------------------------------------- sign-in and organisation

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/", error: str = ""):
    if not auth.users_exist():
        return back("/setup")
    return page(request, "login.html", next=next, error=error)


@app.post("/login")
def login(email: str = F(...), password: str = F(...), next: str = F("/")):
    got = auth.authenticate(email, password)
    if not got:
        return back("/login?error=1&next=" + next)
    r = back(next if next.startswith("/") and not next.startswith("//") else "/")
    r.set_cookie(auth.COOKIE, auth.make_session(*got), httponly=True, samesite="lax", max_age=auth.SESSION_SECONDS)
    return r


@app.get("/logout")
def logout():
    r = back("/login")
    r.delete_cookie(auth.COOKIE)
    return r


@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    if auth.users_exist():
        return back("/login")
    return page(request, "setup.html")


@app.post("/setup")
def setup(org: str = F(...), name: str = F(...), email: str = F(...), password: str = F(...)):
    if auth.users_exist():
        return back("/login")
    if len(password) < 10 or "@" not in email:
        raise HTTPException(400, "A valid e-mail and a password of at least 10 characters are required")
    uid, oid = auth.create_owner(email, password, name, org)
    r = back("/")
    r.set_cookie(auth.COOKIE, auth.make_session(uid, oid), httponly=True, samesite="lax", max_age=auth.SESSION_SECONDS)
    return r


@app.get("/organisation/legacy", response_class=HTMLResponse)
def organisation_page(request: Request):
    with session_scope() as s:
        members = (s.query(Membership, User).join(User, Membership.user_id == User.id)
                   .filter(Membership.org_id == request.state.org_id).order_by(User.name).all())
        return page(request, "organisation.html", members=members, roles=auth.ROLES)


@app.post("/organisation/members")
def add_member(request: Request, email: str = F(...), name: str = F(""), role: str = F("member"), password: str = F(...)):
    if request.state.role not in ("owner", "admin"):
        raise HTTPException(403, "Only owners and admins add members")
    if role not in auth.ROLES or (role == "owner" and request.state.role != "owner") or len(password) < 10:
        raise HTTPException(400, "Choose a valid role and a password of at least 10 characters")
    with session_scope() as s:
        u = s.query(User).filter_by(email=email.strip().lower()).first()
        if u is None:
            u = User(email=email.strip().lower(), name=name or email, password_hash=auth.hash_password(password))
            s.add(u)
            s.flush()
        if not s.query(Membership).filter_by(org_id=request.state.org_id, user_id=u.id).first():
            s.add(Membership(org_id=request.state.org_id, user_id=u.id, role=role))
    return back("/organisation")


# ---------------------------------------------------------------- dashboard

def _overview(request, s):
    org = request.state.org_id
    companies = s.query(Company).filter_by(org_id=org).order_by(Company.id.desc()).all()
    tenders = s.query(Tender).filter_by(org_id=org).order_by(Tender.id.desc()).all()
    cids = [c.id for c in companies]
    jobs = s.query(Job).filter(Job.company_id.in_(cids)).order_by(Job.id.desc()).all() if cids else []
    fact_counts = dict(s.query(CompanyFact.company_id, func.count()).filter(CompanyFact.superseded_in.is_(None)).group_by(CompanyFact.company_id).all())
    form_counts = dict(s.query(Form.tender_id, func.count()).filter(Form.job_id.is_(None)).group_by(Form.tender_id).all())
    return dict(companies=companies, tenders=tenders, jobs=jobs, names={c.id: c.name for c in companies},
                titles={t.id: t.title for t in tenders}, fact_counts=fact_counts, form_counts=form_counts)


# Build 7: /office, /companies and /tenders are Your Office pages (office_routes.py / company_routes.py)


# ---------------------------------------------------------------- companies

@app.post("/companies/{cid}/documents")
async def upload_company_docs(cid: int, files: list[UploadFile] = File(...), next: str = F("")):
    for f in files:
        if f.filename:
            store_upload("company", cid, f.filename, await f.read())
    with session_scope() as s:
        if not _running(s, kind="ingest_company", payload_key=("company_id", cid)):
            preparation.enqueue(s, "ingest_company", None, {"company_id": cid})
    return back(next if next.startswith("/") and not next.startswith("//") else f"/companies/{cid}")


@app.get("/companies/{cid}/master", response_class=HTMLResponse)
def company_page(request: Request, cid: int, msg: str = "", err: str = ""):
    from . import company_master, kgraph
    with session_scope() as s:
        if not s.get(Company, cid):
            raise HTTPException(404)
    kgraph.derive_relationships(cid)
    with session_scope() as s:
        c = s.get(Company, cid)
        facts = s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None).order_by(CompanyFact.entity_type, CompanyFact.entity_name, CompanyFact.attribute).all()
        docs = s.query(Document).filter_by(owner_type="company", owner_id=cid).all()
        tasks = s.query(Task).filter(Task.kind == "ingest_company").order_by(Task.id.desc()).all()
        tasks = [t for t in tasks if (t.payload or {}).get("company_id") == cid][:5]
        grouped: dict = {}
        for f in facts:
            grouped.setdefault(f.entity_type, {}).setdefault(f.entity_name, []).append(f)
        doc_names = {d.id: d.filename for d in docs}
        busy = any(t.status in ("pending", "running") for t in tasks)
        cm = company_master.view(s, cid)
        return page(request, "company.html", c=c, grouped=grouped, docs=docs, tasks=tasks, doc_names=doc_names,
                    busy=busy, nfacts=len(facts), cm=cm, types=evidence.TYPES, msg=msg, err=err)


@app.post("/facts/{fid}/verify")
def verify_fact(fid: int):
    with session_scope() as s:
        f = s.get(CompanyFact, fid)
        f.review_status = "verified"
        return back(f"/companies/{f.company_id}/master#fact-{fid}")


# ---------------------------------------------------------------- tenders

@app.post("/tenders")
def create_tender(request: Request, title: str = F("")):
    with session_scope() as s:
        t = Tender(title=title.strip() or "New tender", org_id=request.state.org_id)
        s.add(t)
        s.flush()
        return back(f"/tenders/{t.id}")


@app.post("/tenders/{tid}/documents")
async def upload_tender_docs(tid: int, files: list[UploadFile] = File(...)):
    for f in files:
        if f.filename:
            store_upload("tender", tid, f.filename, await f.read())
    return back(f"/tenders/{tid}")


@app.post("/tenders/{tid}/analyse")
def analyse_tender(tid: int):
    with session_scope() as s:
        if s.query(Job).filter_by(tender_id=tid).first():
            raise HTTPException(400, "This tender already has preparation jobs. Create a new tender to re-analyse.")
        if not _running(s, kind="ingest_tender", payload_key=("tender_id", tid)):
            preparation.enqueue(s, "ingest_tender", None, {"tender_id": tid})
            s.get(Tender, tid).status = "analysing"
    return back(f"/tenders/{tid}")


@app.post("/tenders/{tid}/new_version")
def tender_new_version(tid: int):
    """Re-analyse with the latest engine without disturbing jobs on the old version: same documents, new tender."""
    with session_scope() as s:
        old = s.get(Tender, tid)
        t = Tender(title=old.title, reference=old.reference, version=old.version + 1, org_id=old.org_id)
        s.add(t)
        s.flush()
        for d in s.query(Document).filter_by(owner_type="tender", owner_id=tid).all():
            s.add(Document(owner_type="tender", owner_id=t.id, filename=d.filename, path=d.path, sha256=d.sha256,
                           page_count=d.page_count, pages=d.pages, status=d.status))
        new_id = t.id
    return back(f"/tenders/{new_id}")


@app.post("/jobs/{jid}/recompile")
def recompile_job(jid: int):
    with session_scope() as s:
        if not _running(s, job_id=jid):
            preparation.enqueue(s, "recompile", jid)
    return back(f"/jobs/{jid}")


@app.post("/jobs/{jid}/rerun")
def rerun_job(jid: int):
    with session_scope() as s:
        if not _running(s, job_id=jid):
            preparation.enqueue(s, "prepare_rerun", jid)
            s.get(Job, jid).status = "re_running"
    return back(f"/jobs/{jid}")


@app.post("/jobs/{jid}/gates")
def set_gate(jid: int, family: str = F(...), gate: str = F(...), status: str = F(...), note: str = F("")):
    preparation.mark_gate(jid, family, gate, status, note)
    return back(f"/jobs/{jid}?tab=acceptance")


@app.post("/jobs/{jid}/refresh_company")
def refresh_company(jid: int):
    preparation.refresh_company_snapshot(jid)
    return back(f"/jobs/{jid}")


@app.get("/tenders/{tid}/register", response_class=HTMLResponse)
def tender_page(request: Request, tid: int):
    with session_scope() as s:
        t = s.get(Tender, tid)
        if not t:
            raise HTTPException(404)
        docs = s.query(Document).filter_by(owner_type="tender", owner_id=tid).all()
        facts = s.query(TenderFact).filter_by(tender_id=tid).all()
        forms = s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tid).order_by(Form.document_id, Form.page_start).all()
        for fm in forms:
            _ = fm.fields
        tasks = [x for x in s.query(Task).filter(Task.kind == "ingest_tender").order_by(Task.id.desc()).all()
                 if (x.payload or {}).get("tender_id") == tid][:5]
        busy = any(x.status in ("pending", "running") for x in tasks)
        cls_counts: dict = {}
        for fm in forms:
            if fm.status != "active":
                continue
            for f in fm.fields:
                cls_counts[f.source_class] = cls_counts.get(f.source_class, 0) + 1
        by_status: dict = {}
        for fm in forms:
            by_status.setdefault(fm.status, []).append(fm)
        usage = s.query(func.sum(Usage.input_tokens), func.sum(Usage.output_tokens), func.sum(Usage.cost_usd)).filter(
            Usage.scope == "tender", Usage.scope_id == tid).first()
        companies = s.query(Company).filter_by(org_id=request.state.org_id).all()
        has_jobs = s.query(Job).filter_by(tender_id=tid).count() > 0
        criteria = s.query(Criterion).filter_by(tender_id=tid).order_by(Criterion.category, Criterion.id).all()
        return page(request, "tender.html", t=t, docs=docs, facts=facts, forms=forms, tasks=tasks, busy=busy,
                    cls_counts=cls_counts, usage=usage, companies=companies, has_jobs=has_jobs, by_status=by_status,
                    criteria=criteria)


@app.post("/tenders/{tid}/criteria")
def reextract_criteria(tid: int):
    """Re-read the tender's qualification criteria (one Level 2 pass over the qualification pages)."""
    from .criteria import extract_criteria

    extract_criteria(tid)
    return back(f"/tenders/{tid}/register#criteria")


# ---------------------------------------------------------------- jobs

@app.post("/jobs")
def create_job(request: Request, company_id: int = F(...), tender_id: int = F(...)):
    with session_scope() as s:  # both must belong to this organisation
        if auth.owner_org(s, "company", company_id) != request.state.org_id or \
                auth.owner_org(s, "tender", tender_id) != request.state.org_id:
            raise HTTPException(404)
    jid = preparation.create_job(company_id, tender_id)
    return back(f"/jobs/{jid}")


def _question_view(s, job_id):
    responses = latest_responses(s, job_id)
    qs = s.query(Question).filter(Question.job_id == job_id, Question.status != "invalidated").order_by(Question.stage, Question.order, Question.id).all()
    keyed_inputs = {q.question_key: q.id for q in qs}
    view = []
    for q in qs:
        r = responses.get(q.question_key)
        view.append(dict(q=q, response=r, visible=condition_met(q.condition, responses),
                         current=r.value if r else q.suggested,
                         deps=len(q.requirement_refs or [])))
    return view, responses, keyed_inputs


@app.get("/api/activity")
def api_activity(request: Request, job: int | None = None):
    """D1: Studio's operations for this office (and, with job=, the workspace panel), rendered for in-place updates."""
    from . import activity, office, qs as qsm
    with session_scope() as s:
        qsm.reconcile_runs(s)
        ops = activity.operations(s, request.state.org_id, office.scope_of(request))
        out = dict(server_now=datetime.now(timezone.utc).isoformat(), ops=ops, summary=activity.summary(ops))
        mod = templates.env.get_template("_agent.html").make_module({"request": request})
        out["dock"] = str(mod.dock(ops, job))
        if job:
            j = s.get(Job, job)
            if j and office.job_allowed(s, j, office.scope_of(request)) and s.get(Company, j.company_id).org_id == request.state.org_id:
                out["panel"] = str(mod.job_panel(activity.job_activity(s, j)))
                out["summary"]["active"] = out["summary"]["active"] or sum(o["state"] in ("running", "queued", "stalled", "retrying")
                                                                          for o in activity.job_activity(s, j)["ops"])
    return JSONResponse(json.loads(json.dumps(out, default=str)))


@app.post("/tasks/{tid}/retry")
def task_retry(request: Request, tid: int):
    """D1 recovery: a failed or stalled step queued again by a member (never a duplicate)."""
    from . import activity
    if request.state.role == "viewer":
        raise HTTPException(403)
    try:
        with session_scope() as s:
            activity.retry(s, request.state.org_id, tid, _user(request) or "a member")
    except ValueError as e:
        if request.headers.get("x-requested-with"):
            return JSONResponse({"error": str(e)}, status_code=409)
        raise HTTPException(409, str(e))
    if request.headers.get("x-requested-with"):
        return JSONResponse({"ok": True})
    return back(request.headers.get("referer") or "/office")


@app.get("/jobs/{jid}/advanced", response_class=HTMLResponse)
def job_page(request: Request, jid: int, tab: str = "prepare", status: str = ""):
    with session_scope() as s:
        job = s.get(Job, jid)
        if not job:
            raise HTTPException(404)
        company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
        view, responses, keyed = _question_view(s, jid)
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == jid).order_by(Form.document_id, Form.page_start, Field.order).all())
        if status:
            rows = [r for r in rows if r[0].status == status]
        tasks = s.query(Task).filter_by(job_id=jid).order_by(Task.id.desc()).limit(8).all()
        busy = any(t.status in ("pending", "running") for t in tasks)
        usage = s.query(Usage.prompt_name, Usage.model, func.count(), func.sum(Usage.input_tokens), func.sum(Usage.output_tokens),
                        func.sum(Usage.cost_usd)).filter(Usage.job_id == jid).group_by(Usage.prompt_name, Usage.model).all()
        rd = readiness(jid)
        routed = s.query(Form).filter(Form.tender_id == job.tender_id, Form.status == "routed").order_by(Form.page_start).all()
        gates = preparation.acceptance_matrix(jid) if tab == "acceptance" else []
        score = preparation.scorecard(jid) if tab == "scorecard" else []
        from . import quality
        runs = quality.compare(jid) if tab == "runs" else None
        requests_ = quality.evidence_requests(jid) if tab == "prepare" and job.stage != "A" else []
        fin_notes = [t.get("note") or t.get("reason") for a in s.query(Answer).filter_by(job_id=jid).all()
                     for t in (a.trace or []) if t.get("step") == "financial_examiner"] if tab == "inspector" else []
        insp = inspector.summary(jid) if tab == "inspector" else None
        proposals = [v for v in view if not v["response"] and v["q"].suggested is not None and
                     preparation._base_key(v["q"].question_key) in preparation.PROPOSABLE]
        current_master = company.master_version
        groups: dict = {}
        for v in view:
            groups.setdefault((v["q"].stage, v["q"].group), []).append(v)
        return page(request, "job.html", job=job, company=company, tender=tender, groups=groups, rows=rows, tasks=tasks,
                    busy=busy, usage=usage, rd=rd, tab=tab, status=status, keyed=keyed, mandates=MANDATES,
                    warn=job.spent_usd >= job.spend_limit_usd * settings.job_warn_share, routed=routed,
                    current_master=current_master, gates=gates, score=score, insp=insp, proposals=proposals,
                    runs=runs, requests=requests_, fin_notes=sorted(set(x for x in fin_notes if x)))


@app.get("/jobs/{jid}/comparison.xlsx")
def download_comparison(jid: int):
    from . import quality

    return Raw(quality.comparison_xlsx(jid), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
               headers={"Content-Disposition": f'attachment; filename="job-{jid}-run-comparison.xlsx"'})


@app.get("/jobs/{jid}/benchmark.xlsx")
def download_benchmark(jid: int):
    from . import quality

    return Raw(quality.benchmark_xlsx(jid), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
               headers={"Content-Disposition": f'attachment; filename="job-{jid}-benchmark-accuracy.xlsx"'})


@app.post("/jobs/{jid}/confirm_proposals")
async def confirm_proposals(jid: int, request: Request):
    """Confirm Studio's proposals (team, commitment, projects, representative) in one step. Declarations and
    commercial offers are never proposed, so they are never confirmed here."""
    form = await request.form()
    only = set(form.getlist("key"))
    with session_scope() as s:
        responses = latest_responses(s, jid)
        answers = {q.id: q.suggested for q in s.query(Question).filter_by(job_id=jid).all()
                   if q.question_key not in responses and q.suggested is not None and q.status != "invalidated"
                   and preparation._base_key(q.question_key) in preparation.PROPOSABLE and (not only or q.question_key in only)}
    preparation.submit_responses(jid, answers)
    return back(f"/jobs/{jid}")


@app.get("/jobs/{jid}/inspect/{aid}", response_class=HTMLResponse)
def inspect_field(request: Request, jid: int, aid: int):
    try:
        data = inspector.inspect(jid, aid)
    except KeyError:
        raise HTTPException(404)
    with session_scope() as s:
        job = s.get(Job, jid)
        return page(request, "inspect.html", job=job, **data)


@app.post("/jobs/{jid}/answers")
async def submit_answers(jid: int, request: Request):
    form = await request.form()
    answers, promote = {}, set()
    with session_scope() as s:
        qs = {q.id: q for q in s.query(Question).filter_by(job_id=jid).all()}
    for qid, q in qs.items():
        name = f"q_{qid}"
        if q.answer_type == "multi_selection":
            vals = form.getlist(name)
            if vals:
                answers[qid] = vals
        else:
            v = form.get(name)
            if v == "__other__":
                v = form.get(f"{name}_other", "")
            if v not in (None, ""):
                answers[qid] = v.strip() if isinstance(v, str) else v
        if form.get(f"promote_{qid}"):
            promote.add(qid)
    preparation.submit_responses(jid, answers, promote, details=preparation.office_confirmations(
        answers, bool(form.get("confirm_declarations")), getattr(request.state, "user_email", None)))
    return back(f"/jobs/{jid}")


@app.post("/jobs/{jid}/answers/{aid}/edit")
def edit_answer(jid: int, aid: int, value: str = F("")):
    preparation.edit_answer(jid, aid, value)
    return back(f"/jobs/{jid}?tab=register#a{aid}")


@app.post("/jobs/{jid}/answers/{aid}/approve")
def approve_answer(jid: int, aid: int):
    preparation.approve_answer(jid, aid)
    return back(f"/jobs/{jid}?tab=register#a{aid}")


@app.post("/jobs/{jid}/limit")
def raise_limit(jid: int, limit: float = F(...)):
    with session_scope() as s:
        job = s.get(Job, jid)
        job.spend_limit_usd = max(limit, job.spent_usd)
        for t in s.query(Task).filter_by(job_id=jid, status="blocked_budget").all():
            t.status, t.attempts = "pending", 0
        if job.status == "blocked_budget":
            job.status = "resuming"
    return back(f"/jobs/{jid}")


@app.post("/tasks/{tid}/retry")
def retry_task(tid: int):
    with session_scope() as s:
        t = s.get(Task, tid)
        t.status, t.attempts, t.error = "pending", 0, None
        return back(f"/jobs/{t.job_id}" if t.job_id else "/")


@app.get("/jobs/{jid}/forms.docx")
def download_forms(jid: int):
    data = exports.forms_docx(jid, "clean")
    return Raw(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
               headers={"Content-Disposition": f'attachment; filename="job-{jid}-forms-clean.docx"'})


@app.get("/jobs/{jid}/forms-review.docx")
def download_forms_review(jid: int):
    data = exports.forms_docx(jid, "review")
    return Raw(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
               headers={"Content-Disposition": f'attachment; filename="job-{jid}-forms-review.docx"'})


@app.post("/jobs/{jid}/verdicts")
async def upload_verdicts(jid: int, file: UploadFile = File(...)):
    preparation.import_verdicts(jid, await file.read())
    return back(f"/jobs/{jid}?tab=accuracy")


@app.get("/jobs/{jid}/register.xlsx")
def download_register(jid: int):
    data = exports.register_xlsx(jid)
    return Raw(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
               headers={"Content-Disposition": f'attachment; filename="job-{jid}-field-register.xlsx"'})


# ---------------------------------------------------------------- JSON API (for Studio integration)

@app.get("/api/jobs/{jid}")
def api_job(jid: int):
    with session_scope() as s:
        job = s.get(Job, jid)
        if not job:
            raise HTTPException(404)
        view, responses, _ = _question_view(s, jid)
        return JSONResponse({
            "job": {"id": job.id, "company_id": job.company_id, "tender_id": job.tender_id, "stage": job.stage,
                    "status": job.status, "mandate": job.mandate, "company_master_version": job.company_master_version,
                    "spent_usd": job.spent_usd, "spend_limit_usd": job.spend_limit_usd},
            "readiness": readiness(jid),
            "questions": [{
                "question_id": v["q"].id, "key": v["q"].question_key, "stage": v["q"].stage, "group": v["q"].group,
                "text": v["q"].text, "answer_type": v["q"].answer_type, "options": v["q"].options,
                "suggested": v["q"].suggested, "condition": v["q"].condition, "decision_authority": v["q"].decision_authority,
                "requirement_refs": v["q"].requirement_refs, "dependent_tasks": v["q"].dependent_tasks,
                "status": v["q"].status, "visible": v["visible"],
                "response": v["response"].value if v["response"] else None} for v in view],
        })


@app.get("/api/jobs/{jid}/inspect/{aid}")
def api_inspect(jid: int, aid: int):
    try:
        d = inspector.inspect(jid, aid)
    except KeyError:
        raise HTTPException(404)
    a, f = d["answer"], d["field"]
    return JSONResponse({"field": {"key": f.field_key, "label": f.label, "source_class": f.source_class,
                                   "binding": f.attribute_hint, "decision": f.decision_key, "cell": f.cell},
                         "status": a.status, "value": a.value, "diagnosis": d["diagnosis"], "steps": d["steps"],
                         "evidence": d["evidence"], "financial_candidates": d["fin"], "conflicts": d["conflicts"]})


# ---------------------------------------------------------------- build 2: rate books and QS pricing

@app.get("/rate-books/legacy", response_class=HTMLResponse)
def rate_books_page(request: Request):
    with session_scope() as s:
        books = s.query(RateBook).filter_by(org_id=request.state.org_id).order_by(RateBook.id.desc()).all()
        qs.refresh_regions(books)
        return page(request, "rate_books.html", books=books)


@app.post("/rate-books")
async def upload_rate_book(request: Request, name: str = F(""), file: UploadFile = File(...)):
    data = await file.read()
    if not data or not (file.filename or "").lower().endswith((".xlsx", ".csv", ".json")):
        raise HTTPException(400, "Upload the rate book as .xlsx (Costs Handbook workbook or a rate library), .csv or .json")
    qs.store_rate_book(request.state.org_id, name, file.filename, data)
    return back("/rate-books")


def _user(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


@app.get("/jobs/{jid}/qs", response_class=HTMLResponse)
def qs_page(request: Request, jid: int, status: str = "", msg: str = "", err: str = "", order: str = "bill"):
    with session_scope() as s:
        job = s.get(Job, jid)
        if not job:
            raise HTTPException(404)
        company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
        books = s.query(RateBook).filter_by(org_id=request.state.org_id).order_by(RateBook.id.desc()).all()
        qs.refresh_regions(books)
        runs = s.query(QsRun).filter_by(job_id=jid).order_by(QsRun.id.desc()).all()
        latest = qs.latest_run(s, jid, completed=True)
        current = runs[0] if runs else None
        approved = qs.approved_run(s, jid)
        price = latest_responses(s, jid).get("tender_price")
        stale = qs.stale_approval(s, jid)
        book_names = {b.id: b.name for b in books}
        docs = qs.tender_pdfs(s, job)
        lines, engine_error = [], None
        if latest:
            try:
                lines = qs.sort_lines(qs.items(latest.service_id, status or None), order)
            except Exception as e:  # noqa: BLE001
                engine_error = str(e)
        busy = bool(current and current.status in ("pending", "running"))
        pages = []
        for d in s.query(Document).filter_by(owner_type="tender", owner_id=job.tender_id).order_by(Document.id).all():
            pages += [(d.filename, i + 1, t) for i, t in enumerate(d.pages or [])]
        controls = budget.find_controls([t for _, _, t in pages])
        for c in controls.values():  # page numbers within the right document
            fname, pno, _ = pages[c["page"] - 1]
            c["page"], c["document"] = pno, fname
        control_rows = budget.assess(latest.total if latest else None, controls,
                                     unpriced=((latest.summary or {}).get("by_status") or {}).get("none", 0) if latest else 0)
        for r in control_rows:
            r["document"] = controls[r["kind"]]["document"]
        book = next((b for b in books if latest and b.id == latest.rate_book_id), books[0] if books else None)
        region_hint = qs.region_for_job(s, job, book)
        return page(request, "qs.html", region_hint=region_hint, controls=controls, control_rows=control_rows, job=job, company=company, tender=tender, books=books, runs=runs, latest=latest,
                    current=current, approved=approved, price=price, stale=stale, book_names=book_names, docs=docs,
                    lines=lines, status=status, engine_error=engine_error, engine_ok=qs.available(), busy=busy,
                    refresh=busy, groups=qs.STATUS_GROUP, review=qs.REVIEW_STATUSES, msg=msg, err=err, files=qs.FILES, order=order)


@app.post("/jobs/{jid}/qs/price")
def qs_price(request: Request, jid: int, rate_book_id: int = F(...), region: str = F(""), document_id: int = F(...)):
    with session_scope() as s:
        rb, doc, job = s.get(RateBook, rate_book_id), s.get(Document, document_id), s.get(Job, jid)
        if not rb or rb.org_id != request.state.org_id:
            raise HTTPException(404, "Rate book not found")
        if not doc or doc.owner_type != "tender" or doc.owner_id != job.tender_id:
            raise HTTPException(404, "Tender document not found")
        if rb.regions and region not in rb.regions:
            raise HTTPException(400, "Choose one of the rate book's regions")
        if qs.latest_run(s, jid) and qs.latest_run(s, jid).status in ("pending", "running"):
            return back(f"/jobs/{jid}/qs")
    with session_scope() as s:
        policy = pricelib.engine_policy(s, request.state.org_id)
    try:
        qs.start_pricing(jid, rate_book_id, region, document_id, _user(request), policy)
    except qs.AlreadyPricing:
        pass  # one pricing at a time: the page shows the one in progress
    return back(f"/jobs/{jid}/qs")


@app.post("/jobs/{jid}/qs/reprice")
async def qs_reprice(request: Request, jid: int):
    """One Save = one reprice carrying every QS decision on the page: a typed rate, or a chosen rate-book alternative."""
    form = await request.form()
    overrides = {}
    for k, v in form.items():
        if k.startswith("rate_") and str(v).strip():
            try:
                overrides[k[5:]] = float(str(v).replace(",", "").strip())
            except ValueError:
                return back(f"/jobs/{jid}/qs?err=" + quote(f"'{v}' is not a rate for {k[5:]}"))
        elif k.startswith("alt_") and v and not str(form.get("rate_" + k[4:], "")).strip():
            overrides[k[4:]] = {"code": str(v), "factor": 1}
    if not overrides:
        return back(f"/jobs/{jid}/qs?msg=" + quote("Nothing to save: type a rate or choose an alternative first"))
    try:
        qs.reprice(jid, overrides, _user(request))
    except (ValueError, qs.QsUnavailable) as e:
        return back(f"/jobs/{jid}/qs?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/qs?msg=" + quote(f"Saved {len(overrides)} QS decision(s); the BoQ was re-priced"))


# ---------------------------------------------------------------- COM09.1: large workbooks send only what changed
WORKBOOK_MAX_CHANGES = 20000   # far above any real bill; a body beyond it is refused with guidance, not truncated
WORKBOOK_MAX_BYTES = 4_000_000


async def _workbook_json(request: Request) -> dict:
    if request.state.role == "viewer":
        raise HTTPException(403, "Viewers cannot change pricing")
    raw = await request.body()
    if len(raw) > WORKBOOK_MAX_BYTES:
        raise HTTPException(413, "Too many changes in one save: save in parts (for example one bill at a time)")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(422, "The workbook sent an unreadable request: reload the page; your unsaved rates are kept in this browser") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "The workbook sent an unreadable request")
    return body


def _editable_lines(jid: int) -> tuple[dict, int]:
    with session_scope() as s:
        latest = qs.latest_run(s, jid, completed=True)
        if not latest:
            raise HTTPException(409, "Price the BoQ first")
        sid, rid = latest.service_id, latest.id
    lines = qs.items(sid)
    return {it["id"]: it for it in lines if it.get("kind") not in ("fixed", "percent")
            and it.get("row_class") not in ("descriptive", "instruction") and it.get("status") != "descriptive"}, rid


@app.post("/jobs/{jid}/qs/reprice.json")
async def qs_reprice_json(request: Request, jid: int):
    """Save rates and re-price with only the changed lines (validated JSON), as one pricing revision: the whole
    workbook is never sent, so a bill of any size saves (the earlier form post sent one field per line and a
    2,541-line bill exceeded the server's 1,000-field limit). Fixed and percentage amounts cannot be changed here."""
    import math
    body = await _workbook_json(request)
    rates, alts = body.get("rates") or {}, body.get("alternatives") or {}
    if not isinstance(rates, dict) or not isinstance(alts, dict):
        raise HTTPException(422, "Rates must be sent as item → rate")
    if len(rates) + len(alts) > WORKBOOK_MAX_CHANGES:
        raise HTTPException(413, f"Too many changes in one save ({len(rates) + len(alts)}): save in parts")
    if not rates and not alts:
        raise HTTPException(422, "Nothing to save: type a rate or choose an alternative first")
    try:
        editable, run_id = _editable_lines(jid)
    except qs.QsUnavailable as e:
        raise HTTPException(503, f"The QS engine is not reachable: your changes are kept in this browser; try again shortly ({e})") from e
    if body.get("run_id") and int(body["run_id"]) != run_id:
        raise HTTPException(409, f"The bill was re-priced since you opened it (now run {run_id}): reload to see the latest rates; "
                                 "your unsaved changes are kept in this browser and re-applied")
    bad, overrides = [], {}
    for iid, v in rates.items():
        try:
            x = float(str(v).replace(",", "").strip())
        except ValueError:
            bad.append(dict(item=iid, error=f"'{str(v)[:30]}' is not a rate"))
            continue
        if iid not in editable:
            bad.append(dict(item=iid, error="not an editable payable line of the latest run (fixed, percentage or not in the bill)"))
        elif not math.isfinite(x) or x < 0 or x > 1e11:
            bad.append(dict(item=iid, error="a rate must be a positive amount"))
        else:
            overrides[iid] = x
    for iid, code in alts.items():
        if iid in overrides:
            continue
        if iid not in editable or not isinstance(code, str) or not code.strip() or len(code) > 80:
            bad.append(dict(item=iid, error="not a valid rate-book alternative for this line"))
        else:
            overrides[iid] = {"code": code.strip(), "factor": 1}
    if bad:  # atomic: nothing is saved unless every change is valid
        return JSONResponse({"detail": f"{len(bad)} change(s) could not be saved; nothing was saved. Correct the highlighted rate(s) and save again.",
                             "errors": bad[:200]}, status_code=422)
    try:
        new_run = qs.reprice(jid, overrides, _user(request))
    except qs.QsUnavailable as e:
        raise HTTPException(503, f"The QS engine is not reachable: your changes are kept in this browser; try again shortly ({e})") from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"saved": len(overrides), "run_id": new_run, "message": f"Saved {len(overrides)} QS decision(s); the BoQ was re-priced (run {new_run})"}


@app.post("/jobs/{jid}/qs/market/research.json")
async def qs_market_research_json(request: Request, jid: int):
    """Market Agent on the selected lines only: their identifiers, never the workbook (bounded by the usual per-search cap)."""
    body = await _workbook_json(request)
    ids = [str(x)[:40] for x in (body.get("item_ids") or []) if str(x).strip()]
    if len(ids) > WORKBOOK_MAX_CHANGES:
        raise HTTPException(413, "Too many lines selected")
    try:
        pricelib.research(jid, request.state.org_id, _user(request), ids or None)
    except qs.QsUnavailable as e:
        raise HTTPException(503, f"The QS engine is not reachable: try again shortly ({e})") from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"message": f"Market search started for {len(ids) or 'the open'} line(s): identical lines are searched once, within "
                       f"{pricelib.MAX_RESEARCH} searches.", "next": f"/jobs/{jid}/qs/market"}


@app.post("/jobs/{jid}/qs/market/accept.json")
async def qs_market_accept_json(request: Request, jid: int):
    """Put the chosen prices on the bill: only the lines with a choice are sent."""
    body = await _workbook_json(request)
    choices = {str(k)[:40]: str(v)[:4000] for k, v in (body.get("choices") or {}).items() if v}
    if not choices:
        raise HTTPException(422, "Choose a price for at least one line")
    try:
        pricelib.accept(jid, request.state.org_id, choices, _user(request))
    except qs.QsUnavailable as e:
        raise HTTPException(503, f"The QS engine is not reachable: your choices are kept on the page; try again shortly ({e})") from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"message": f"{len(choices)} market price(s) put on the bill as 'market' lines; the BoQ was re-priced. Approve the run when the QS is satisfied.",
            "next": f"/jobs/{jid}/qs"}


@app.post("/jobs/{jid}/qs/approve")
async def qs_approve(request: Request, jid: int, run_id: int = F(...), resolve_note: str = F("")):
    if request.state.role not in ("owner", "admin", "member"):
        raise HTTPException(403)
    form = await request.form()
    codes = [c for c in form.getlist("resolve") if c in qs.RESOLVABLE]
    try:
        value = qs.approve(jid, run_id, _user(request), {c: resolve_note for c in codes} if resolve_note.strip() else None)
    except ValueError as e:
        return back(f"/jobs/{jid}/qs?err=" + quote(str(e)))
    try:  # feedback loop: every QS-decided rate becomes reusable private knowledge
        kept = pricelib.record_approved(run_id, request.state.org_id, _user(request))
    except (ValueError, qs.QsUnavailable):
        kept = 0
    return back(f"/jobs/{jid}/qs?msg=" + quote(f"Approved: the tender price is now {value}. The Form of Tender is being updated."
                                               + (f" {kept} QS-decided rate(s) saved to your Price Library for future tenders." if kept else "")))


@app.get("/jobs/{jid}/qs/runs/{rid}/files/{name}")
def qs_file(jid: int, rid: int, name: str):
    with session_scope() as s:
        run = s.get(QsRun, rid)
        if not run or run.job_id != jid or not run.service_id:
            raise HTTPException(404)
        sid = run.service_id
    try:
        content, ctype = qs.file_stream(sid, name)
    except (ValueError, qs.QsUnavailable) as e:
        raise HTTPException(404, str(e)) from e
    return Raw(content, media_type=ctype, headers={"Content-Disposition": f'attachment; filename="job-{jid}-qs-run-{rid}-{name}"'})


# ---------------------------------------------------------------- build 2b: market prices, Price Library, Price Index

@app.get("/jobs/{jid}/qs/market", response_class=HTMLResponse)
def qs_market_page(request: Request, jid: int, msg: str = "", err: str = ""):
    org = request.state.org_id
    with session_scope() as s:
        job = s.get(Job, jid)
        company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
        running = s.query(pricelib.MarketSearch).filter_by(job_id=jid, state="running").first()
        running_id = running.id if running else None
        uplift = pricelib.org_settings(s, org).get("supply_only_uplift_pct", 0)
    poll = None
    if running_id:
        try:
            poll = pricelib.poll(running_id, org)
        except (ValueError, qs.QsUnavailable) as e:
            err = err or str(e)
    data, engine_error = {"lines": [], "searches": []}, None
    try:
        data = pricelib.proposals(jid, org)
    except (ValueError, qs.QsUnavailable) as e:
        engine_error = str(e)
    with session_scope() as s:
        job = s.get(Job, jid)
        return page(request, "qs_market.html", job=job, company=company, tender=tender, data=data, poll=poll, msg=msg, err=err,
                    cost=pricelib.workspace_cost(jid),
                    engine_error=engine_error, uplift=uplift, busy=bool(poll and poll.get("state") == "running"),
                    refresh=bool(poll and poll.get("state") == "running"), max_research=pricelib.MAX_RESEARCH)


@app.post("/jobs/{jid}/qs/market/research")
async def qs_market_research(request: Request, jid: int):
    form = await request.form()
    ids = form.getlist("item_ids") or None
    try:
        pricelib.research(jid, request.state.org_id, _user(request), ids)
    except (ValueError, qs.QsUnavailable) as e:
        return back(f"/jobs/{jid}/qs/market?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/qs/market?msg=" + quote("Market search started: identical lines are searched once. This page updates every few seconds."))


@app.get("/jobs/{jid}/qs/actions.json")
def qs_actions(request: Request, jid: int):
    """What the priced bill still needs (C05): supplied products (Price Library first, then the Market Agent),
    QS decisions, and the counts by reason."""
    try:
        return JSONResponse(pricelib.pricing_actions(jid, request.state.org_id))
    except (ValueError, qs.QsUnavailable) as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@app.post("/jobs/{jid}/qs/market/research-supplied")
def qs_market_research_supplied(request: Request, jid: int):
    """Market Agent on the supplied-product lines the diagnosis found, within the usual cost cap; QS confirms each price."""
    try:
        r = pricelib.research_supplied(jid, request.state.org_id, _user(request))
    except (ValueError, qs.QsUnavailable) as e:
        return back(f"/jobs/{jid}/qs/market?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/qs/market?msg=" + quote(f"Market search started for {min(r['requested'], r['cap'])} supplied product line(s)"
                                                      + (f"; {r['in_library']} already have Price Library prices to apply" if r['in_library'] else "")))


@app.post("/jobs/{jid}/qs/market/accept")
async def qs_market_accept(request: Request, jid: int):
    form = await request.form()
    choices = {k[7:]: v for k, v in form.items() if k.startswith("choice_") and v}
    try:
        pricelib.accept(jid, request.state.org_id, choices, _user(request))
    except (ValueError, qs.QsUnavailable) as e:
        return back(f"/jobs/{jid}/qs/market?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/qs?msg=" + quote(f"{len(choices)} market price(s) put on the bill as 'market' lines; the BoQ was re-priced. "
                                               "Approve the run when the QS is satisfied."))


@app.get("/price-library/legacy", response_class=HTMLResponse)
def price_library_page(request: Request, msg: str = "", err: str = "", preview: int = 0, basis: str = "", note: str = "", n: int = 0):
    org = request.state.org_id
    with session_scope() as s:
        own = (s.query(pricelib.PriceObservation.source, func.count()).filter_by(org_id=org)
               .group_by(pricelib.PriceObservation.source).all())
        shared = (s.query(pricelib.PriceObservation.source, func.count()).filter(pricelib.PriceObservation.scope.in_(pricelib.SHARED_SCOPES))
                  .group_by(pricelib.PriceObservation.source).all())
        lists = (s.query(pricelib.EvidenceRef).filter(pricelib.EvidenceRef.kind.in_(["price_list", "supplier_catalogue", "supplier_catalogue_private"]))
                 .filter((pricelib.EvidenceRef.org_id == org) | (pricelib.EvidenceRef.org_id.is_(None)))
                 .order_by(pricelib.EvidenceRef.id.desc()).limit(30).all())
        uplift = pricelib.org_settings(s, org).get("supply_only_uplift_pct", 0)
        from .models import CataloguePublication
        pubs = {p.evidence_id: p for p in s.query(CataloguePublication).filter_by(org_id=org, withdrawn_at=None).all()}
        return page(request, "price_library.html", own=dict(own), shared=dict(shared), lists=lists, uplift=uplift, msg=msg, err=err,
                    basis=pricelib.PUBLICATION_BASIS, pubs=pubs, preview=dict(id=preview, basis=basis, note=note, n=n))


@app.post("/price-library/publish")
def price_library_publish(request: Request, evidence_id: int = F(...), basis: str = F(""), note: str = F(""),
                          confirm_prices: str = F("")):
    """Two steps: the first shows exactly which prices would become shared; publishing needs that count confirmed."""
    try:
        if not confirm_prices:
            if request.state.role not in ("owner", "admin"):
                raise ValueError("Only owners and admins can publish a catalogue")
            if basis not in pricelib.PUBLICATION_BASIS or len(note.strip()) < 10:
                raise ValueError("Say on what authority the catalogue is published, with the evidence of it "
                                 "(for example the supplier's web address or letter)")
            pv = pricelib.catalogue_preview(request.state.org_id, evidence_id)
            rows = "; ".join(f"{x['description'][:60]} {x['unit']} KES {x['price']:,.0f}" for x in pv["sample"][:5])
            return back("/price-library?preview=" + str(evidence_id) + "&basis=" + quote(basis) + "&note=" + quote(note) +
                        "&n=" + str(pv["prices"]) + "&msg=" + quote(f"Preview: {pv['prices']} prices would become shared — {rows}"))
        n = pricelib.publish_catalogue(request.state.org_id, evidence_id, _user(request), request.state.role, basis, note,
                                       expected_prices=int(confirm_prices))
    except ValueError as e:
        return back("/price-library?err=" + quote(str(e)))
    return back("/price-library?msg=" + quote(f"{n} catalogue prices published as a verified supplier catalogue"))


@app.post("/price-library/withdraw")
def price_library_withdraw(request: Request, publication_id: int = F(...), reason: str = F("")):
    try:
        n = pricelib.withdraw_catalogue(request.state.org_id, publication_id, _user(request), request.state.role, reason)
    except ValueError as e:
        return back("/price-library?err=" + quote(str(e)))
    return back("/price-library?msg=" + quote(f"Withdrawn: {n} prices are private to your organisation again"))


@app.post("/price-library/import")
async def price_library_import(request: Request, kind: str = F(...), supplier: str = F(""), basis: str = F("supply"),
                               vat: str = F("incl"), region: str = F(""), file: UploadFile = File(...)):
    data = await file.read()
    try:
        n = pricelib.import_list(request.state.org_id, kind, data, file.filename or "prices.xlsx", _user(request), supplier,
                                 basis, vat, region or None)
    except (ValueError, qs.QsUnavailable) as e:
        return back("/price-library?err=" + quote(str(e)))
    return back("/price-library?msg=" + quote(f"{n} prices added to the library"))


@app.post("/price-library/settings")
def price_library_settings(request: Request, supply_only_uplift_pct: float = F(...)):
    if request.state.role not in ("owner", "admin"):
        raise HTTPException(403, "Only owners and admins change pricing policy")
    if not 0 <= supply_only_uplift_pct <= 100:
        return back("/price-library?err=" + quote("The uplift must be between 0 and 100%"))
    with session_scope() as s:
        o = s.get(Organisation, request.state.org_id)
        o.settings = dict(o.settings or {}, supply_only_uplift_pct=supply_only_uplift_pct)
    return back("/price-library?msg=" + quote(f"Supply-only uplift set to {supply_only_uplift_pct:g}%: it applies from the next pricing run"))


@app.get("/price-index/legacy", response_class=HTMLResponse)
def price_index_page(request: Request, q: str = ""):
    return page(request, "price_index.html", q=q, rows=pricelib.index(request.state.org_id, q))


# ---------------------------------------------------------------- build 3b: Company Vault and Evidence (on the three masters)

from . import evidence_intel as ei  # noqa: E402
from . import kgraph  # noqa: E402


@app.get("/companies/{cid}/vault", response_class=HTMLResponse)
def vault_page(request: Request, cid: int, msg: str = "", err: str = ""):
    kgraph.derive_relationships(cid)
    with session_scope() as s:
        c = s.get(Company, cid)
        docs = s.query(Document).filter_by(owner_type="company", owner_id=cid).order_by(Document.id).all()
        nfacts = dict(s.query(CompanyFact.document_id, func.count()).filter(CompanyFact.company_id == cid,
                                                                            CompanyFact.superseded_in.is_(None))
                      .group_by(CompanyFact.document_id).all())
        us = ei.units(s, cid)
        ents = {e.id: e for e in kgraph.entities(s, cid)}
        groups: dict = {}
        for u in us:
            groups.setdefault(u["entity_id"], []).append(u)
        order = {"company": 0, "certificate": 1, "person": 2, "project": 3, "equipment": 4, "financial_period": 5}
        grouped = sorted(((ents[k], v) for k, v in groups.items() if k in ents), key=lambda x: (order.get(x[0].kind, 9), x[0].name))
        history = s.query(ei.EvidenceUnit).filter_by(company_id=cid).order_by(ei.EvidenceUnit.id.desc()).limit(30).all()
        busy = bool(_running(s, kind="ingest_company", payload_key=("company_id", cid)))
        files = {d.id: d.filename for d in docs}
        return page(request, "vault.html", c=c, docs=docs, nfacts=nfacts, grouped=grouped, files=files, types=ev_types(),
                    history=history, ents=ents, msg=msg, err=err, busy=busy, refresh=busy)


def ev_types():
    return evidence.TYPES


@app.get("/documents/{did}/source")
def document_source(did: int):
    from fastapi.responses import FileResponse
    with session_scope() as s:
        d = s.get(Document, did)
        if not d or not d.path or not os.path.exists(d.path):
            raise HTTPException(404, "Source file not available")
        media = "application/pdf" if d.filename.lower().endswith(".pdf") else None
        return FileResponse(d.path, media_type=media, filename=d.filename, content_disposition_type="inline")


@app.get("/documents/{did}/selected.pdf")
def document_selected(did: int):
    """Build 1.8.1: a certificate found inside a bundled PDF, served as its own document — only its pages, cut on the
    fly from the original upload (no second copy is stored). /source keeps serving the whole file with its original
    page numbers, which evidence units and forms cite."""
    from fastapi.responses import Response as _R
    import fitz
    with session_scope() as s:
        d = s.get(Document, did)
        if not d or not d.path or not os.path.exists(d.path):
            raise HTTPException(404, "Source file not available")
        if not (d.owner_type == "company_section" and d.page_from and d.path.lower().endswith(".pdf")):
            return RedirectResponse(f"/documents/{did}/source", status_code=303)
        path, first, last, fname = d.path, d.page_from, d.page_to or d.page_from, d.filename
    with fitz.open(path) as src, fitz.open() as out:
        out.insert_pdf(src, from_page=first - 1, to_page=min(last, len(src)) - 1)
        data = out.tobytes()
    name = re.sub(r"[^\w .()-]+", " ", fname).strip()[:120] + ".pdf"
    return _R(data, media_type="application/pdf", headers={"Content-Disposition": f"inline; filename*=utf-8''{quote(name)}"})


@app.get("/documents/{did}/original")
def document_original(did: int):
    """The whole uploaded file a section was found in (the 'Original source' view)."""
    from fastapi.responses import FileResponse
    with session_scope() as s:
        d = s.get(Document, did)
        if not d or not d.path or not os.path.exists(d.path):
            raise HTTPException(404, "Source file not available")
        parent = s.get(Document, d.parent_id) if d.parent_id else d
        name = parent.filename if parent else d.filename
        return FileResponse(d.path, media_type="application/pdf" if d.path.lower().endswith(".pdf") else None, filename=name, content_disposition_type="inline")


@app.post("/companies/{cid}/evidence/confirm")
async def evidence_confirm(request: Request, cid: int):
    form = await request.form()
    changes = {k: form.get(k) for k in ("page_from", "page_to", "reference", "category", "issued_on", "expires_on") if form.get(k)}
    if form.get("certified") in ("yes", "no"):
        changes["certified"] = form.get("certified") == "yes"
    try:
        ei.confirm_unit(cid, request.state.org_id, _user(request), str(form.get("unit_key")), changes, note=str(form.get("note") or ""))
    except ValueError as e:
        return back(f"/companies/{cid}/vault?err=" + quote(str(e)))
    return back(f"/companies/{cid}/vault?msg=" + quote("Confirmed"))


@app.post("/companies/{cid}/evidence/withdraw")
def evidence_withdraw(request: Request, cid: int, unit_key: str = F(...), note: str = F("")):
    try:
        ei.confirm_unit(cid, request.state.org_id, _user(request), unit_key, withdraw=True, note=note)
    except ValueError as e:
        return back(f"/companies/{cid}/vault?err=" + quote(str(e)))
    return back(f"/companies/{cid}/vault?msg=" + quote("Withdrawn — its history is kept"))


@app.post("/companies/{cid}/entities/merge")
def entities_merge(request: Request, cid: int, keep_id: int = F(...), merge_id: int = F(...), reason: str = F("")):
    try:
        kgraph.merge_entities(cid, keep_id, merge_id, _user(request), reason)
    except ValueError as e:
        return back(f"/companies/{cid}/master?err=" + quote(str(e)))
    return back(f"/companies/{cid}/master?msg=" + quote("Recorded as the same — both histories are kept"))


@app.post("/companies/{cid}/entities/unmerge")
def entities_unmerge(request: Request, cid: int, merge_id: int = F(...), reason: str = F("")):
    try:
        kgraph.unmerge_entity(cid, merge_id, _user(request), reason)
    except ValueError as e:
        return back(f"/companies/{cid}/master?err=" + quote(str(e)))
    return back(f"/companies/{cid}/master?msg=" + quote("Separated again"))


@app.get("/jobs/{jid}/evidence", response_class=HTMLResponse)
def evidence_page(request: Request, jid: int, msg: str = "", err: str = "", view: str = "", ob: str = "", f: str = "mandatory"):
    with session_scope() as s:
        job = s.get(Job, jid)
        kgraph.derive_relationships(job.company_id)
    a = ei.assess(jid, request.state.org_id)
    reqs = ei.sync_requests(jid, request.state.org_id, a)
    with session_scope() as s:
        job = s.get(Job, jid)
        files = {d.id: d.filename for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).all()}
        events = {}
        for e in s.query(ei.EvidenceRequestEvent).filter(ei.EvidenceRequestEvent.request_id.in_([q.id for q in reqs] or [0])) \
                .order_by(ei.EvidenceRequestEvent.id).all():
            events.setdefault(e.request_id, []).append(e)
        by_doc: dict = {}
        for q in reqs:
            if q.status != "resolved":
                by_doc.setdefault(q.document, []).append(q)
        tpl = "evidence.html" if view == "register" else "office/ws_requirements.html"
        rows = a["rows"]
        sel = next((r for r in rows if r["key"] == ob), None)
        filt = {"mandatory": lambda r: r["stage"] == "mandatory",
                "technical": lambda r: r["stage"] != "mandatory" and not str(r["label"]).lower().startswith("financial"),
                "financial": lambda r: str(r["label"]).lower().startswith("financial"), "all": lambda r: True}.get(f, lambda r: True)
        shown = [r for r in rows if filt(r)]
        if sel is None and shown:
            sel = next((r for r in shown if r["status"] not in ("established", "not_applicable", "routed", "verified", "accepted")), shown[0])
        tdocs = {d.id: d.filename for d in s.query(Document).filter_by(owner_type="tender", owner_id=job.tender_id).all()}
        cdocs = [d for d in evidence.vault_docs(s, job.company_id)]
        return page(request, tpl, job=job, company=s.get(Company, job.company_id), tender=s.get(Tender, job.tender_id),
                    a=a, reqs=reqs, by_doc=by_doc, events=events, files=files, types=evidence.TYPES, msg=msg, err=err,
                    shown=shown, sel=sel, f=f, tdocs=tdocs, cdocs=cdocs)


@app.post("/jobs/{jid}/evidence/decide")
def evidence_decide(request: Request, jid: int, key: str = F(...), decision: str = F(...), note: str = F("")):
    try:
        ei.decide(jid, request.state.org_id, _user(request), key, decision, note)
    except ValueError as e:
        return back(f"/jobs/{jid}/evidence?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/evidence?msg=" + quote("Recorded"))


@app.post("/jobs/{jid}/evidence/person")
def evidence_choose_person(request: Request, jid: int, key: str = F(...), name: str = F(...)):
    try:
        ei.choose_person(jid, request.state.org_id, _user(request), key, name)
    except ValueError as e:
        return back(f"/jobs/{jid}/evidence?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/evidence?msg=" + quote(f"{name} recorded"))


@app.post("/jobs/{jid}/evidence/requests/{rid}")
def evidence_request_update(request: Request, jid: int, rid: int, status: str = F(...), note: str = F("")):
    try:
        ei.update_request(jid, rid, status, note, _user(request))
    except ValueError as e:
        return back(f"/jobs/{jid}/evidence?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/evidence")


@app.get("/api/jobs/{jid}/evidence-manifest")
def evidence_manifest(request: Request, jid: int):
    return JSONResponse(ei.manifest(jid, request.state.org_id))


# ---------------------------------------------------------------- build 4: Technical Proposal Studio

from . import technical_studio as ts  # noqa: E402


@app.get("/jobs/{jid}/technical", response_class=HTMLResponse)
def technical_page(request: Request, jid: int, msg: str = "", err: str = "", tab: str = "overview"):
    try:
        st = ts.state(jid, request.state.org_id)
    except RuntimeError as e:
        return HTMLResponse(f"<p>{e}</p>", status_code=503)
    busy = any(t["status"] in ("pending", "running") for t in st["tasks"])
    with session_scope() as s:
        job = s.get(Job, jid)
        return page(request, "technical.html", job=job, st=st, msg=msg, err=err, tab=tab, busy=busy, refresh=busy,
                    docs=ts.eng.DOCUMENTS)


def _project_organogram(request, jid: int):
    from . import organogram as og
    with session_scope() as s:
        job = s.get(Job, jid)
        c = s.get(Company, job.company_id) if job else None
        if not job or not c or c.org_id != request.state.org_id:
            raise HTTPException(404)
        return og.project(s, job)


@app.get("/jobs/{jid}/organogram.svg")
def project_organogram_svg(request: Request, jid: int):
    """CI10: the project organogram (Technical Agent deliverable), drawn from the current commitments - it changes when
    a nomination or commitment changes, with no regeneration step."""
    from . import organogram as og
    return Raw(og.render(_project_organogram(request, jid)), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@app.get("/jobs/{jid}/organogram.pdf")
def project_organogram_pdf(request: Request, jid: int):
    from . import organogram as og
    return Raw(og.pdf(_project_organogram(request, jid)), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="project-{jid}-organogram.pdf"'})


@app.post("/jobs/{jid}/technical/save")
async def technical_save(request: Request, jid: int):
    form = dict(await request.form())
    tab = str(form.pop("tab", "packages"))
    base = int(form["revision"]) if str(form.get("revision") or "").isdigit() else None
    try:
        st = ts.state(jid, request.state.org_id)
        model = ts.apply_form(st["model"], form, st["context"])
        ts.save(jid, request.state.org_id, model, _user(request), base, ctx=st["context"])
    except (ValueError, KeyError, TypeError) as e:
        return back(f"/jobs/{jid}/technical?tab={tab}&err=" + quote(str(e)))
    return back(f"/jobs/{jid}/technical?tab={tab}&msg=" + quote("Saved"))


@app.post("/jobs/{jid}/technical/generate")
def technical_generate(request: Request, jid: int, revision: str = F(""), mode: str = F("")):
    try:
        ts.queue(jid, request.state.org_id, _user(request), int(revision) if revision.isdigit() else None, mode or None)
    except ValueError as e:
        return back(f"/jobs/{jid}/technical?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/technical?msg=" + quote("The Technical Agent is drafting the proposal; live progress is in the Studio panel"))


@app.post("/jobs/{jid}/technical/approve")
def technical_approve(request: Request, jid: int, revision: int = F(...), note: str = F("")):
    try:
        ts.approve(jid, request.state.org_id, _user(request), request.state.role, revision, note)
    except ValueError as e:
        return back(f"/jobs/{jid}/technical?err=" + quote(str(e)))
    return back(f"/jobs/{jid}/technical?msg=" + quote("Approved: the assumptions and commitments are authorised"))


@app.get("/jobs/{jid}/technical/proposal", response_class=HTMLResponse)
def technical_proposal(request: Request, jid: int):
    return HTMLResponse(ts.proposal_html(ts.state(jid, request.state.org_id)))


@app.get("/api/jobs/{jid}/technical")
def technical_api(request: Request, jid: int):
    st = ts.state(jid, request.state.org_id)
    return JSONResponse(json.loads(json.dumps({k: st[k] for k in ("model", "result", "revision", "approval", "stale")}, default=str)))


@app.get("/jobs/{jid}/technical/export")
def technical_export(request: Request, jid: int):
    from fastapi.responses import Response as Raw
    st = ts.state(jid, request.state.org_id)
    return Raw(ts.pack(st), media_type="application/zip",
               headers={"Content-Disposition": f'attachment; filename="technical-proposal-{jid}-r{st["revision"] or 0}-{st["approval"]}.zip"'})


@app.get("/jobs/{jid}/technical/programme.xlsx")
def technical_xlsx(request: Request, jid: int):
    st = ts.state(jid, request.state.org_id)
    if not st["revision"]:
        raise HTTPException(409, "No technical proposal drafted yet")
    return Raw(ts.workbook(st), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
               headers={"Content-Disposition": f'attachment; filename="programme-{jid}-r{st["revision"]}.xlsx"'})


@app.get("/jobs/{jid}/technical/proposal.pdf")
def technical_pdf(request: Request, jid: int):
    st = ts.state(jid, request.state.org_id)
    if not st["revision"]:
        raise HTTPException(409, "No technical proposal drafted yet")
    with session_scope() as s:
        j = s.get(Job, jid)
        c, t = s.get(Company, j.company_id), s.get(Tender, j.tender_id)
        cname, title = c.name, t.title
    try:
        raw = ts.proposal_pdf(st, cname, title)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(409, str(e))
    return Raw(raw, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="technical-proposal-{jid}-r{st["revision"]}.pdf"'})


from .submission_routes import router as submission_router  # noqa: E402

app.include_router(submission_router)
from .execution_routes import router as execution_router  # noqa: E402
app.include_router(execution_router)
from .studio_api import router as studio_router  # noqa: E402
app.include_router(studio_router)
from .viewer import router as viewer_router  # noqa: E402
app.include_router(viewer_router)
from .office_routes import router as office_router  # noqa: E402
from .market_routes import router as market_router  # noqa: E402
app.include_router(market_router)
app.include_router(office_router)
from .company_routes import router as company_router  # noqa: E402
app.include_router(company_router)
from .workstation_routes import router as workstation_router  # noqa: E402
app.include_router(workstation_router)
from .cost_routes import router as cost_router  # noqa: E402
app.include_router(cost_router)
from .settings_routes import router as settings_router  # noqa: E402
app.include_router(settings_router)


@app.get("/api/version")
def api_version():
    from .version import BRANCH, COMMIT
    return {"version": VERSION, "core": CORE_VERSION, "name": BUILD_NAME, "commit": COMMIT, "branch": BRANCH}


@app.get("/health")
def health():
    return {"ok": True, "provider": settings.llm_provider, "version": VERSION, "core": CORE_VERSION}
