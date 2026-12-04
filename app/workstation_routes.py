"""Build 7 — the tender workstation: output first, contributing components second, diagnostics third.

/jobs/{jid}              the bid's hub: the working tender and the next action
/jobs/{jid}/tender       Tender Master (also /tenders/{tid}): what Studio understood, each item linked to its page
/jobs/{jid}/forms        the prescribed forms, document-first, edited in place
/jobs/{jid}/questions    instructions and the questions only the customer can answer, in context
/jobs/{jid}/documents    every document of the bid: tender, company, generated
/jobs/{jid}/advanced     the engineering register, inspectors, gates, runs and spend (unchanged)
"""
import json
import re
from collections import Counter
from urllib.parse import quote

from fastapi import APIRouter, Form as F, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import office
from .db import session_scope
from .models import (Answer, Company, Criterion, Document, Field, Form, Job, Project, QsRun, Question, SubmissionRevision, Task,
                     TechnicalRevision, Tender, TenderFact)

router = APIRouter()

TENDER_SECTIONS = [
    ("scope", "Scope of works", "What the contractor is expected to deliver", ["tender_title", "scope_of_works", "project_description", "site_location", "lots"]),
    ("eligibility", "Eligibility requirements", "Who is allowed to participate", ["mandatory_requirements", "joint_ventures_allowed", "eligibility", "nca_category", "agpo"]),
    ("evaluation", "Evaluation criteria", "How the tender will be assessed", ["key_personnel_requirements", "equipment_requirements", "financial_years_required", "minimum_turnover", "similar_works", "evaluation_criteria"]),
    ("contract", "Contract conditions", "Duration, obligations and commercial conditions", ["max_completion_period", "contract_period", "bid_validity_days", "defects_liability_period", "advance_payment", "retention", "liquidated_damages", "site_visit_required"]),
    ("submission", "Submission instructions", "Document order, copies, envelopes and execution", ["closing_date", "submission_address", "number_of_copies", "submission_method"]),
    ("security", "Tender security", "Amount, validity and acceptable wording", ["tender_security_required", "tender_security_amount", "tender_security_validity_days", "tender_security_form"]),
]


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


def actor(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


def job_or_404(s, jid) -> Job:
    j = s.get(Job, jid)
    if not j:
        raise HTTPException(404)
    return j


# ------------------------------------------------------------------ hub

@router.get("/jobs/{jid}")
def hub(request: Request, jid: int, tab: str = "", status: str = ""):
    if tab:  # the engineering views keep their own addresses
        return RedirectResponse(f"/jobs/{jid}/advanced?tab={quote(tab)}" + (f"&status={quote(status)}" if status else ""), status_code=303)
    from .company_routes import apply_declarations
    with session_scope() as s:
        j = job_or_404(s, jid)
        cid = j.company_id
    try:
        apply_declarations(cid)
    except Exception:  # noqa: BLE001 — reuse is a convenience, never a reason the page fails
        pass
    with session_scope() as s:
        j = job_or_404(s, jid)
        b = office.bid(s, j)
        latest = b["latest"]
        findings = office.findings_of(latest) if latest else []
        sev = Counter(f.get("severity") for f in findings)
        by_domain: dict = {}
        for f in findings:
            if f.get("severity") in ("blocking", "exception"):
                by_domain.setdefault(f.get("domain", "other"), []).append(f)
        ans = Counter(a.status for a in s.query(Answer).filter_by(job_id=jid).all())
        qs_run = s.query(QsRun).filter_by(job_id=jid).order_by(QsRun.id.desc()).first()
        tech = s.query(TechnicalRevision).filter_by(job_id=jid).order_by(TechnicalRevision.id.desc()).first()
        tasks = s.query(Task).filter_by(job_id=jid).order_by(Task.id.desc()).limit(12).all()
        running = [t for t in tasks if t.status in ("pending", "running")]
        failed = [t for t in tasks if t.status == "failed"]
        proj = b["project"]
        open_q = s.query(Question).filter_by(job_id=jid, status="unanswered").count()
        snap = (latest.snapshot or {}).get("examiner", {}) if latest else {}
        security = snap.get("security") or {}
        comp = dict(
            requirements=dict(blocking=len([f for f in findings if f.get("domain") == "evidence" and f.get("severity") == "blocking"]),
                              review=len([f for f in findings if f.get("domain") == "evidence" and f.get("severity") == "exception"])),
            forms=dict(prepared=ans.get("populated", 0) + ans.get("approved", 0), missing=ans.get("missing_evidence", 0), decisions=ans.get("awaiting_decision", 0),
                       proposed=ans.get("proposed", 0), signature=ans.get("reserved_for_signature", 0), na=ans.get("not_applicable", 0),
                       conflicting=ans.get("conflicting_evidence", 0), total=sum(ans.values())),
            commercial=dict(run=qs_run, unpriced=((qs_run.summary or {}).get("by_status") or {}).get("none", 0) if qs_run and qs_run.summary else None,
                            approved=b["qs_approved"]),
            technical=dict(rev=tech, days=(tech.result or {}).get("working_days") if tech else None),
            security=security)
        rd = None
        try:  # UX03: the four measures, what was unlocked, and the most valuable next information
            from . import draft_plan, readiness
            org = request.state.org_id
            rd = readiness.state(s, j, draft_plan.plan(jid, org))
        except Exception:  # noqa: BLE001  (a convenience panel: never a reason the page fails)
            rd = None
        return render(request, "office/ws_hub.html", rd=rd, b=b, latest=latest, sev=sev, by_domain=by_domain, comp=comp, tasks=tasks, running=running,
                      failed=failed, proj=proj, open_q=open_q, refresh=bool(running) or bool(b["building"]))


# ------------------------------------------------------------------ Tender Master

def tender_brief(s, t: Tender) -> dict:
    from . import submission as sub
    facts = s.query(TenderFact).filter_by(tender_id=t.id).order_by(TenderFact.id).all()
    used = set()
    sections = []
    for key, title, sub_t, keys in TENDER_SECTIONS:
        rows = [f for f in facts if f.key in keys]
        used |= {f.id for f in rows}
        sections.append(dict(key=key, title=title, sub=sub_t, facts=rows))
    other = [f for f in facts if f.id not in used]
    if other:
        sections.append(dict(key="other", title="Other particulars", sub="Further details Studio read", facts=other))
    crit = s.query(Criterion).filter_by(tender_id=t.id).order_by(Criterion.category, Criterion.id).all()
    docs = s.query(Document).filter_by(owner_type="tender", owner_id=t.id).order_by(Document.id).all()
    forms = s.query(Form).filter(Form.tender_id == t.id, Form.job_id.is_(None)).order_by(Form.document_id, Form.page_start).all()
    ins = sub.instructions(s, t)
    fmap = {f.key: f for f in facts}
    closing = office.closing_of(s, t, fmap)
    from . import clarifications as clar, requirements as treq
    reqs = dict(treq.read_tender(s, t.id), clarifications=clar.for_tender(s, t.id))
    return dict(reqs=reqs, t=t, sections=sections, criteria=crit, docs=docs, forms=forms, ins=ins, facts=fmap, closing=closing,
                closing_text=office.fmt_date(closing), historical=bool(closing and office.days_to(closing) < 0))


@router.get("/tenders/{tid}")
def tender_master(request: Request, tid: int):
    from .form_register import apply as register_forms
    with session_scope() as s:
        if not s.get(Tender, tid):
            raise HTTPException(404)
    register_forms(tid)
    with session_scope() as s:
        t = s.get(Tender, tid)
        if not t:
            raise HTTPException(404)
        jobs = [office.bid(s, j) for j in s.query(Job).filter_by(tender_id=tid).all()]
        return render(request, "office/tender_master.html", tb=tender_brief(s, t), jobs=jobs, ch=changes(s, t), refresh=t.status == "analysing")


@router.get("/jobs/{jid}/plan")
def ws_plan(request: Request, jid: int, show: str = ""):
    """Draft Mission 03: what the draft will contain for every requirement, and why — before anything is composed."""
    from . import draft_plan
    with session_scope() as s:
        job_or_404(s, jid)
    p = draft_plan.plan(jid, request.state.org_id)
    if show:
        p["items"] = [i for i in p["items"] if any(o["state"] == show for o in i["outputs"])]
    return render(request, "office/ws_plan.html", p=p, jid=jid, show=show)


@router.get("/jobs/{jid}/plan.json")
def ws_plan_json(request: Request, jid: int):
    from . import draft_plan
    with session_scope() as s:
        job_or_404(s, jid)
    p = draft_plan.plan(jid, request.state.org_id)
    p.pop("clarifications", None)
    return JSONResponse(p)


@router.get("/jobs/{jid}/commitments.json")
def ws_commitments_json(request: Request, jid: int):
    """The canonical tender commitments (studio.tender-commitments.v1) with revision history; a read stores a new
    revision only when the commitments changed."""
    from . import commitments
    with session_scope() as s:
        job_or_404(s, jid)
    return JSONResponse(commitments.snapshot(jid, request.state.org_id, persist=True, actor=getattr(request.state, "user_email", None)))


@router.get("/jobs/{jid}/financials.json")
def ws_financials_json(request: Request, jid: int):
    """The canonical financial matrix with the tender's financial requirements applied (studio.financial-assessment.v1)."""
    from . import financials
    with session_scope() as s:
        job = job_or_404(s, jid)
        return JSONResponse(json.loads(json.dumps(financials.assess(s, job), default=str)))


@router.get("/jobs/{jid}/technical/scope.json")
def ws_technical_scope(request: Request, jid: int):
    """Applicability, specialist trades, long-lead items and the resource register (studio.technical-scope.v1)."""
    from . import technical_scope, technical_studio
    with session_scope() as s:
        job_or_404(s, jid)
        ctx = technical_studio.context(s, jid, request.state.org_id)
        row = technical_studio.latest(s, jid)
        return JSONResponse(json.loads(json.dumps(technical_scope.package(ctx, row.model if row else None, row.result if row else None), default=str)))


@router.get("/jobs/{jid}/technical/gantt.pdf")
def ws_technical_gantt(request: Request, jid: int):
    from fastapi.responses import Response as Raw
    from . import technical_scope, technical_studio
    with session_scope() as s:
        job_or_404(s, jid)
        row = technical_studio.latest(s, jid)
        pdf = technical_scope.gantt_pdf(row.result if row else None, f"Work programme — revision {row.revision}" if row else "Work programme")
    if not pdf:
        raise HTTPException(404, "No programme yet")
    return Raw(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="programme-{jid}.pdf"'})


@router.get("/jobs/{jid}/specialist/{key}.docx")
def ws_specialist_doc(request: Request, jid: int, key: str, mode: str = "clean"):
    """A specialist document as an editable Word file (C06): grand-summary, fin-3.1, fin-3.2, procurement, resources,
    risk-register. mode=review adds every reason and source."""
    from . import specialist_docs
    with session_scope() as s:
        job_or_404(s, jid)
    if key not in specialist_docs.TITLES:
        raise HTTPException(404)
    content = specialist_docs.data(jid, request.state.org_id)
    if key not in content:
        raise HTTPException(404, "Not available for this tender yet")
    raw = specialist_docs.docx(key, content[key], "review" if mode == "review" else "clean")
    return Response(raw, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{key}-{jid}{"-review" if mode == "review" else ""}.docx"'})


@router.post("/tenders/{tid}/clarifications")
def resolve_clarification(request: Request, tid: int, key: str = F(...), how: str = F(...), note: str = F("")):
    from urllib.parse import quote
    from . import clarifications as clar
    if request.state.role == "viewer":
        raise HTTPException(403)
    back = request.headers.get("referer") or f"/tenders/{tid}"
    back = back if "/tenders/" in back or "/jobs/" in back else f"/tenders/{tid}"
    try:
        with session_scope() as s:
            clar.resolve(s, tid, key, how, note, getattr(request.state, "user_email", None) or "unknown")
            office.audit(s, request.state.org_id, getattr(request.state, "user_email", None), "tender_clarification", tender=tid, key=key, how=how)
    except ValueError as e:
        return RedirectResponse(back.split("#")[0] + ("&" if "?" in back else "?") + "err=" + quote(str(e)) + "#clarifications", status_code=303)
    return RedirectResponse(back.split("#")[0] + "#clarifications", status_code=303)


@router.get("/jobs/{jid}/tender")
def ws_tender(request: Request, jid: int):
    with session_scope() as s:
        j = job_or_404(s, jid)
        t = s.get(Tender, j.tender_id)
        return render(request, "office/tender_master.html", tb=tender_brief(s, t), jobs=[], job=j, ch=changes(s, t))


# ------------------------------------------------------------------ forms (document-first)

def form_rows(s, j: Job):
    from . import preparation as prep
    res = prep.latest_responses(s, j.id)
    allf = prep.job_forms(s, j, status=None).order_by(Form.document_id, Form.page_start, Form.id).all()
    ans = {a.field_id: a for a in s.query(Answer).filter_by(job_id=j.id)}
    out, outcomes = [], Counter()
    for f in allf:
        inst = f.job_id is not None
        applicable = prep.form_applicable(f, res) if f.status == "active" else None
        if f.status != "active":
            outcome = {"routed": "Routed to its own workflow", "duplicate": "Duplicate copy", "reference": "Reference in a checklist",
                       "excluded": "Excluded", "deferred": "Deferred", "superseded": "Superseded by a validated template"}.get(f.status, f.status)
        elif applicable is False:
            outcome = "Not applicable to this bid"
        elif applicable is None:
            outcome = "Applicability undecided"
        else:
            outcome = "Repeat instance" if inst else "Prepared"
        outcomes[outcome] += 1
        st = Counter()
        for fld in f.fields:
            a = ans.get(fld.id)
            st[a.status if a else "pending"] += 1
        todo = st.get("missing_evidence", 0) + st.get("awaiting_decision", 0) + st.get("conflicting_evidence", 0) + st.get("pending", 0) + st.get("error", 0)
        if outcome not in ("Prepared", "Repeat instance"):
            state = ("neutral", outcome)
        elif not f.fields:
            state = ("neutral", "No fields")
        elif st.get("conflicting_evidence"):
            state = ("fail", "Conflicting")
        elif st.get("awaiting_decision"):
            state = ("review", "Needs a decision")
        elif todo:
            state = ("missing", "Needs information")
        elif st.get("proposed"):
            state = ("review", "Needs review")
        elif st.get("reserved_for_signature") and sum(st.values()) == st.get("reserved_for_signature", 0) + st.get("not_applicable", 0):
            state = ("blue", "For signing")
        else:
            state = ("pass", "Prepared")
        out.append(dict(form=f, instance=inst, outcome=outcome, counts=st, state=state, todo=todo,
                        label=(f.instance_label or "") if inst else ""))
    return out, outcomes, ans


@router.get("/jobs/{jid}/forms")
def forms_page(request: Request, jid: int, f: int = 0, view: str = "populated", msg: str = "", err: str = ""):
    with session_scope() as s:
        j = job_or_404(s, jid)
        rows, outcomes, ans = form_rows(s, j)
        live = [r for r in rows if r["outcome"] in ("Prepared", "Repeat instance")]
        sel = next((r for r in rows if r["form"].id == f), None) or (live[0] if live else (rows[0] if rows else None))
        fields, qmap = [], {}
        if sel:
            qs = {q.question_key: q for q in s.query(Question).filter(Question.job_id == jid, Question.status != "invalidated").all()}
            for fld in sel["form"].fields:
                a = ans.get(fld.id)
                q = qs.get(fld.decision_key) if fld.decision_key else None
                fields.append(dict(f=fld, a=a, q=q, sources=_sources(s, a)))
        doc = s.get(Document, sel["form"].document_id) if sel and sel["form"].document_id else None
        if not doc and sel:
            doc = s.query(Document).filter_by(owner_type="tender", owner_id=j.tender_id).order_by(Document.page_count.desc()).first()
        total = sum(r["counts"].get(k, 0) for r in live for k in r["counts"])
        sig = sum(r["counts"].get("reserved_for_signature", 0) for r in live)
        na = sum(r["counts"].get("not_applicable", 0) for r in live)
        prepared = sum(r["counts"].get("populated", 0) + r["counts"].get("approved", 0) for r in live)
        cov = dict(discovered=sum(1 for r in rows if not r["instance"]), instances=sum(1 for r in rows if r["instance"]), outcomes=dict(outcomes),
                   fields=total, signature=sig, na=na, prepared=prepared, base=total - sig - na)
        return render(request, "office/ws_forms.html", job=j, rows=rows, sel=sel, fields=fields, view=view, doc=doc, cov=cov, msg=msg, err=err)


def _sources(s, a: Answer | None) -> list:
    """Where an answer came from, as links: a company fact (its page), a tender fact, the customer's answer."""
    if not a:
        return []
    out = []
    from .models import CompanyFact, Response as Resp
    for ref in (a.source_refs or [])[:6]:
        kind, _, rid = str(ref).partition(":")
        if kind == "fact" and rid.isdigit():
            fct = s.get(CompanyFact, int(rid))
            if fct:
                out.append(dict(label=f"Company record · {fct.attribute.replace('_', ' ')}", doc=fct.document_id, page=fct.page,
                                hl=(fct.excerpt or fct.value)[:80], fact=fct.id))
        elif kind == "tender_fact" and rid.isdigit():
            tf = s.get(TenderFact, int(rid))
            if tf:
                out.append(dict(label=f"Tender · {tf.key.replace('_', ' ')}", doc=tf.document_id, page=tf.page, hl=(tf.excerpt or tf.value)[:80]))
        elif kind == "response" and rid.isdigit():
            r = s.get(Resp, int(rid))
            if r:
                out.append(dict(label=f"Your answer ({r.respondent})", doc=None))
        elif ref == "customer_edit":
            out.append(dict(label="Edited by you", doc=None))
    if not out and a.derivation:
        out.append(dict(label=a.derivation[:120], doc=None))
    return out


@router.post("/jobs/{jid}/forms/answer/{aid}")
def form_answer(request: Request, jid: int, aid: int, value: str = F(""), f: int = F(0)):
    """Edit a prepared answer in place: it becomes the customer's own (kept across recompilation)."""
    from . import preparation as prep
    if request.state.role == "viewer":
        raise HTTPException(403)
    try:
        prep.edit_answer(jid, aid, value.strip())
    except ValueError as e:
        raise HTTPException(404, str(e))
    if request.headers.get("x-requested-with"):
        return JSONResponse({"ok": True})
    return RedirectResponse(f"/jobs/{jid}/forms?f={f}&msg=Saved#a{aid}", status_code=303)


@router.post("/jobs/{jid}/forms/approve")
async def form_approve(request: Request, jid: int):
    """Approve the prepared answers shown on a form (only populated or proposed ones; nothing is invented)."""
    from . import preparation as prep
    form = await request.form()
    n = 0
    for aid in form.getlist("aid"):
        if str(aid).isdigit():
            prep.approve_answer(jid, int(aid))
            n += 1
    return RedirectResponse(f"/jobs/{jid}/forms?f={form.get('f', 0)}&msg=" + quote(f"{n} answer(s) approved"), status_code=303)


@router.post("/jobs/{jid}/questions/answer")
async def question_answer(request: Request, jid: int):
    """Answer one or more questions in context (the same Tender Response Master the questionnaire writes)."""
    from . import preparation as prep
    if request.state.role == "viewer":
        raise HTTPException(403)
    form = await request.form()
    answers = {}
    with session_scope() as s:
        qs = {q.id: q for q in s.query(Question).filter_by(job_id=jid).all()}
    for k in form.keys():
        m = re.fullmatch(r"q_(\d+)", k)
        if m and int(m.group(1)) in qs:
            q = qs[int(m.group(1))]
            v = form.getlist(k) if q.answer_type == "multi_selection" else form.get(k)
            if v == "__other__":
                v = form.get(f"{k}_other", "")
            if v not in (None, "", []):
                answers[q.id] = v.strip() if isinstance(v, str) else v
    if answers:
        prep.submit_responses(jid, answers, details=prep.office_confirmations(answers, bool(form.get("confirm_declarations")),
                                                                              getattr(request.state, "user_email", None)))
    back = form.get("back") or f"/jobs/{jid}/questions"
    if not str(back).startswith("/") or str(back).startswith("//"):
        back = f"/jobs/{jid}/questions"
    return RedirectResponse(str(back) + ("&" if "?" in str(back) else "?") + "msg=" + quote(f"{len(answers)} answer(s) saved. Affected forms are being refreshed."), status_code=303)


@router.get("/jobs/{jid}/forms/{fid}.docx")
def one_form_docx(request: Request, jid: int, fid: int):
    from . import exports
    with session_scope() as s:
        fm = s.get(Form, fid)
        j = job_or_404(s, jid)
        if not fm or fm.tender_id != j.tender_id or (fm.job_id and fm.job_id != jid):
            raise HTTPException(404)
        name = re.sub(r"[^A-Za-z0-9.-]+", "-", f"{fm.code}-{fm.instance_label or ''}").strip("-")
    raw = exports.forms_docx(jid, "clean", form_id=fid)
    return Response(raw, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'inline; filename="form-{name}.docx"'})


# ------------------------------------------------------------------ questions & instructions

@router.get("/jobs/{jid}/questions")
def questions(request: Request, jid: int, msg: str = "", show: str = "open"):
    from .preparation import condition_met, latest_responses
    with session_scope() as s:
        j = job_or_404(s, jid)
        resp = latest_responses(s, jid)
        qs = s.query(Question).filter(Question.job_id == jid, Question.status != "invalidated").order_by(Question.stage, Question.order).all()
        rows = []
        for q in qs:
            if not condition_met(q.condition, resp):
                continue
            r = resp.get(q.question_key)
            if show == "open" and r is not None:
                continue
            rows.append(dict(q=q, r=r))
        proj = s.query(Project).filter_by(job_id=jid).order_by(Project.id.desc()).first()
        groups: dict = {}
        for r in rows:
            groups.setdefault(r["q"].group, []).append(r)
        answered = sum(1 for q in qs if q.question_key in resp)
        return render(request, "office/ws_questions.html", job=j, groups=groups, show=show, msg=msg, proj=proj, answered=answered, total=len(qs))


@router.post("/jobs/{jid}/instructions")
def add_instruction(request: Request, jid: int, text: str = F(...)):
    """A further instruction to Studio for this bid (recorded on the AutoCompile session)."""
    from datetime import datetime, timezone
    with session_scope() as s:
        j = job_or_404(s, jid)
        p = s.query(Project).filter_by(job_id=jid).order_by(Project.id.desc()).first()
        if not p:
            p = Project(org_id=request.state.org_id, title=s.get(Tender, j.tender_id).title, company_id=j.company_id, tender_id=j.tender_id, job_id=jid,
                        intake={"_applied": ["*"], "adopted": True}, created_by=actor(request), status="running")
            s.add(p)
            s.flush()
        p.messages = (p.messages or []) + [dict(text=text.strip()[:4000], by=actor(request), kind="instruction", at=datetime.now(timezone.utc).isoformat(timespec="minutes"))]
    return RedirectResponse(f"/jobs/{jid}/questions?msg=Instruction+recorded", status_code=303)


# ------------------------------------------------------------------ documents of the bid

@router.get("/jobs/{jid}/documents")
def bid_documents(request: Request, jid: int):
    from . import evidence as ev
    from .company_routes import doc_view
    with session_scope() as s:
        j = job_or_404(s, jid)
        tdocs = s.query(Document).filter_by(owner_type="tender", owner_id=j.tender_id).order_by(Document.id).all()
        from .company_routes import active_closings
        cl = active_closings(s, j.company_id)
        cdocs = [doc_view(d, closings=cl) for d in ev.vault_docs(s, j.company_id)]
        revs = s.query(SubmissionRevision).filter_by(job_id=jid, status="compiled").order_by(SubmissionRevision.id.desc()).all()
        gen = [dict(title="Prepared forms (clean)", u=f"/jobs/{jid}/forms.docx", sub="Word · all applicable forms"),
               dict(title="Prepared forms (review copy)", u=f"/jobs/{jid}/forms-review.docx", sub="Word · highlights what needs action")]
        if s.query(TechnicalRevision).filter_by(job_id=jid).first():
            gen += [dict(title="Technical proposal", u=f"/jobs/{jid}/technical/proposal.pdf", sub="PDF"),
                    dict(title="Programme workbook", u=f"/jobs/{jid}/technical/programme.xlsx", sub="Excel")]
        run = s.query(QsRun).filter_by(job_id=jid, status="completed").order_by(QsRun.id.desc()).first()
        if run:
            gen += [dict(title="Priced BoQ workbook", u=f"/jobs/{jid}/qs/runs/{run.id}/files/priced_boq.xlsx", sub=f"Excel · run {run.id}"),
                    dict(title="Priced tender BoQ", u=f"/jobs/{jid}/qs/runs/{run.id}/files/tender_priced.pdf", sub="PDF")]
        for r in revs[:3]:
            for name, meta in (r.artifacts or {}).items():
                if name.endswith(".pdf"):
                    gen.append(dict(title=f"Revision {r.id}: {name.replace('-', ' ').replace('.pdf', '')}", u=f"/jobs/{jid}/submission/{r.id}/download/{name}", sub="PDF · immutable"))
        return render(request, "office/ws_documents.html", job=j, tdocs=tdocs, cdocs=cdocs, gen=gen)


# ------------------------------------------------------------------ addenda (tender versions)

from fastapi import File, UploadFile  # noqa: E402


def new_tender_version(s, tid: int, org: int, who: str) -> int:
    """A new version of a tender: its documents copied (already read; never re-uploaded), the earlier version, its
    requirements and the bids prepared on it kept unchanged. Used by addenda and by Studio's source recovery."""
    old = s.get(Tender, tid)
    if old is None or old.org_id != org:
        raise LookupError("Tender not found")
    t = Tender(title=old.title, reference=old.reference, version=old.version + 1, org_id=old.org_id,
               office=dict(old.office or {}, previous_version=old.id), status="analysing")
    s.add(t)
    s.flush()
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tid).all():
        s.add(Document(owner_type="tender", owner_id=t.id, filename=d.filename, path=d.path, sha256=d.sha256,
                       page_count=d.page_count, pages=d.pages, status=d.status))
    office.audit(s, org, who, "tender_addendum", tender_id=tid, new_version=t.id)
    return t.id


@router.post("/tenders/{tid}/addendum")
async def addendum(request: Request, tid: int, files: list[UploadFile] = File(...)):
    """An addendum makes a new tender version: the earlier version, its requirements and the bids prepared on it are
    kept unchanged; the new version is read again with the addendum, and its change summary lists what moved."""
    from . import preparation
    from .documents import store_upload
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        new_id = new_tender_version(s, tid, request.state.org_id, actor(request))
    for f in files:
        if f and f.filename:
            store_upload("tender", new_id, "ADDENDUM — " + f.filename, await f.read())
    with session_scope() as s:
        preparation.enqueue(s, "ingest_tender", None, {"tender_id": new_id})
    return RedirectResponse(f"/tenders/{new_id}", status_code=303)


def changes(s, t: Tender) -> dict | None:
    prev_id = (t.office or {}).get("previous_version")
    if not prev_id:
        return None
    prev = s.get(Tender, prev_id)
    a = {f.key: f.value for f in s.query(TenderFact).filter_by(tender_id=prev_id)}
    b = {f.key: f.value for f in s.query(TenderFact).filter_by(tender_id=t.id)}
    changed = [(k, a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if (a.get(k) or "").strip() != (b.get(k) or "").strip()]
    ca = {(c.category, c.requirement.strip()) for c in s.query(Criterion).filter_by(tender_id=prev_id)}
    cb = {(c.category, c.requirement.strip()) for c in s.query(Criterion).filter_by(tender_id=t.id)}
    affected = [office.bid(s, j) for j in s.query(Job).filter_by(tender_id=prev_id).all()]
    new_docs = [d for d in s.query(Document).filter_by(owner_type="tender", owner_id=t.id).all() if d.filename.startswith("ADDENDUM")]
    return dict(prev=prev, changed=changed, added=sorted(cb - ca), removed=sorted(ca - cb), affected=affected, new_docs=new_docs,
                reading=t.status == "analysing")
