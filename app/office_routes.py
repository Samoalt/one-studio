"""Build 7 — Your Office pages: Overview, Opportunities, My tenders, Action centre (part A)."""
import re
from collections import Counter
from datetime import date

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import office
from .db import session_scope
from .models import Company, Document, Job, Project, SubmissionRevision, Tender, TenderFact

router = APIRouter()

SECTORS = [
    ("building", "Building & construction", r"build|construct|market|house|housing|hospital|health cent|school|office block|renovat|refurb|hall|stall|toilet|ablution"),
    ("roads", "Roads & infrastructure", r"road|bridge|bitumen|gravel|drain|culvert|highway|street|pavement|tarmac|footbridge"),
    ("ict", "ICT & technology", r"\bict\b|software|computer|network|system|digital|cctv|server|laptop|website"),
    ("goods", "Goods & supplies", r"supply|supplies|delivery of|purchase|furniture|equipment|vehicle|drugs|stationery"),
    ("services", "Professional services", r"consult|design|supervis|audit|survey|study|training|advisory|services"),
    ("energy", "Energy & utilities", r"water|borehole|pan|dam|solar|electric|power|sewer|sanitation|energy|lighting"),
]


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


def actor(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


def sector_of(text: str) -> tuple[str, str]:
    t = (text or "").lower()
    for key, label, rx in SECTORS:
        if re.search(rx, t):
            return key, label
    return "other", "Other"


def opportunity(s, t: Tender) -> dict:
    facts = office.tender_facts(s, t.id)
    closing = office.closing_of(s, t, facts)
    o = t.office or {}
    sk, sl = (o.get("sector"), dict((k, l) for k, l, _ in SECTORS).get(o.get("sector"), "Other")) if o.get("sector") else sector_of(t.title + " " + " ".join(f.value[:200] for f in facts.values()))
    jobs = s.query(Job).filter_by(tender_id=t.id).all()
    return dict(tender=t, facts=facts, closing=closing, closing_text=office.fmt_date(closing), days=office.days_to(closing),
                open=bool(closing is None or closing >= date.today()), sector=sk, sector_label=sl,
                entity=(facts.get("procuring_entity").value if facts.get("procuring_entity") else o.get("procuring_entity")) or "",
                reference=t.reference or (facts.get("tender_reference").value if facts.get("tender_reference") else ""),
                security=facts.get("tender_security_amount").value if facts.get("tender_security_amount") else "",
                period=(facts.get("max_completion_period") or facts.get("contract_period")).value if (facts.get("max_completion_period") or facts.get("contract_period")) else "",
                documents=s.query(Document).filter_by(owner_type="tender", owner_id=t.id).order_by(Document.id).all(),
                jobs=jobs, shortlisted=bool(o.get("shortlisted")), source_url=o.get("source_url"), notice=o.get("notice"))


# ------------------------------------------------------------------ overview

@router.get("/office")
def overview(request: Request):
    org, scope = request.state.org_id, office.scope_of(request)
    with session_scope() as s:
        b = office.bids(s, org, scope)
        acts = office.actions(s, org, scope, request.state.user_email)
        short = office.shortlisted(s, org)
        ncomp = len(office.company_ids(s, org, scope, include_archived=False))
        running = [p for p in s.query(Project).filter(Project.org_id == org, Project.status.in_(["running", "needs_you"])).order_by(Project.updated_at.desc()).all()
                   if any(x["id"] == p.job_id and (x["running"] or p.status == "needs_you") for x in b)]
        deadlines = sorted([x for x in b if x["closing"] and x["days"] is not None and x["days"] >= 0 and x["group"] == "preparing"]
                           + [dict(title=o["tender"].title, company=None, closing=o["closing"], closing_text=o["closing_text"], days=o["days"], id=None, tender=o["tender"], label="Shortlisted")
                              for o in short if o["closing"] and o["days"] is not None and o["days"] >= 0], key=lambda x: x["closing"])[:6]
        drafts = s.query(SubmissionRevision).filter(SubmissionRevision.org_id == org, SubmissionRevision.status == "compiled").count()
        stats = dict(active=len([x for x in b if x["group"] == "preparing" and not x["historical"]]),
                     historical=len([x for x in b if x["group"] == "preparing" and x["historical"]]),
                     submitted=len([x for x in b if x["group"] == "submitted"]),
                     awarded=len([x for x in b if x["outcome"] == "awarded"]), unsuccessful=len([x for x in b if x["outcome"] == "unsuccessful"]),
                     companies=ncomp, attention=len([a for a in acts if a["kind"] != "problem"]), problems=len([a for a in acts if a["kind"] == "problem"]),
                     drafts=drafts, shortlisted=len(short))
        prio = {"mandatory": 0, "approval": 1, "decision": 2, "document": 3, "question": 4, "problem": 9}
        attention = sorted([a for a in acts if a["kind"] != "problem"], key=lambda a: prio.get(a["kind"], 5))[:6]
        return render(request, "office/overview.html", bids=b[:5], stats=stats, deadlines=deadlines, attention=attention, running=running)


# ------------------------------------------------------------------ my tenders

@router.get("/tenders")
def my_tenders(request: Request, f: str = "all", company: int = 0, assignee: str = "", stage: str = "", due: str = "", q: str = ""):
    org, scope = request.state.org_id, office.scope_of(request)
    with session_scope() as s:
        allb = office.bids(s, org, scope, include_archived=(f == "closed"))
        short = office.shortlisted(s, org) if not scope else []
        counts = Counter(x["group"] for x in allb)
        counts["all"] = len(allb)
        counts["shortlisted"] = len(short)
        rows = allb if f in ("all", "shortlisted") else [x for x in allb if x["group"] == f]
        if f == "shortlisted":
            rows = []
        if company:
            rows = [x for x in rows if x["company"].id == company]
        if assignee:
            rows = [x for x in rows if (x["assignee"] or "") == assignee]
        if stage:
            rows = [x for x in rows if x["stage_name"].lower() == stage.lower()]
        if due == "30":
            rows = [x for x in rows if x["days"] is not None and 0 <= x["days"] <= 30]
        elif due == "past":
            rows = [x for x in rows if x["historical"]]
        if q:
            ql = q.lower()
            rows = [x for x in rows if ql in (x["title"] + " " + (x["reference"] or "") + " " + x["company"].name).lower()]
        companies = s.query(Company).filter(Company.id.in_(office.company_ids(s, org, scope) or [0])).order_by(Company.name).all()
        members = [u.email for _, u in office.members(s, org) if u]
        dups = office.duplicate_candidates(s, org) if not scope else []
        return render(request, "office/tenders.html", rows=rows, short=short if f in ("all", "shortlisted") else [], counts=counts, f=f,
                      companies=companies, members=members, company=company, assignee=assignee, stage=stage, due=due, q=q,
                      dups=dups, stages=office.STAGES, outcomes=office.OUTCOMES)


@router.post("/jobs/{jid}/office")
def bid_office(request: Request, jid: int, assignee: str = Form(None), outcome: str = Form(None), note: str = Form(""),
               value: str = Form(""), archived: str = Form(None), lot: str = Form(None), next: str = Form("")):
    """Bid project metadata: assignee, recorded outcome (acknowledgement, award, unsuccessful), archive, lot."""
    from datetime import datetime, timezone
    with session_scope() as s:
        j = s.get(Job, jid)
        o = dict(j.office or {})
        if assignee is not None:
            o["assignee"] = assignee.strip() or None
        if outcome is not None:
            if outcome and outcome not in office.OUTCOMES:
                raise HTTPException(422, "Unknown outcome")
            if outcome:
                o["outcome"] = dict(state=outcome, at=datetime.now(timezone.utc).isoformat(timespec="minutes"), by=actor(request), note=note.strip()[:1000], value=value.strip()[:60])
                o.setdefault("outcomes", []).append(o["outcome"])
            else:
                o.pop("outcome", None)
        if archived is not None:
            o["archived"] = archived == "1"
        if lot is not None:
            o["lot"] = lot.strip()[:80] or None
        j.office = o
        office.audit(s, request.state.org_id, actor(request), "bid_updated", job_id=jid, fields=[k for k in ("assignee", "outcome", "archived", "lot") if locals().get(k) is not None])
    return RedirectResponse(next if next.startswith("/") and not next.startswith("//") else f"/jobs/{jid}", status_code=303)


# ------------------------------------------------------------------ opportunities

@router.get("/opportunities")
def opportunities(request: Request, tab: str = "open", sector: str = "", entity: str = "", closing: str = "", q: str = ""):
    org = request.state.org_id
    with session_scope() as s:
        allt = [opportunity(s, t) for t in s.query(Tender).filter_by(org_id=org).order_by(Tender.id.desc()).all()]
        rows = allt
        if tab == "open":
            rows = [o for o in rows if o["open"]]
        if sector:
            rows = [o for o in rows if o["sector"] == sector]
        if entity:
            rows = [o for o in rows if o["entity"] == entity]
        if closing == "14":
            rows = [o for o in rows if o["days"] is not None and 0 <= o["days"] <= 14]
        if q:
            rows = [o for o in rows if q.lower() in (o["tender"].title + " " + o["reference"] + " " + o["entity"]).lower()]
        b = office.bids(s, org, office.scope_of(request), include_archived=True)
        outcomes = [x for x in b if x["outcome"] in ("awarded", "unsuccessful")]
        entities: dict = {}
        for o in allt:
            e = entities.setdefault(o["entity"] or "Procuring entity not recorded", dict(name=o["entity"] or "Procuring entity not recorded", tenders=[], bids=0, awarded=0))
            e["tenders"].append(o)
            e["bids"] += len(o["jobs"])
        for x in b:
            if x["outcome"] == "awarded" and x["entity"] in entities:
                entities[x["entity"]]["awarded"] += 1
        sectors = Counter(o["sector_label"] for o in allt)
        open_by_sector = Counter(o["sector_label"] for o in allt if o["open"])
        return render(request, "office/opportunities.html", tab=tab, rows=rows, sectors=SECTORS, sector=sector, entity=entity, closing=closing, q=q,
                      entities=sorted(entities.values(), key=lambda e: -len(e["tenders"])), outcomes=outcomes, sector_counts=sectors,
                      open_by_sector=open_by_sector, total=len(allt), open_total=len([o for o in allt if o["open"]]))


@router.post("/opportunities")
def add_opportunity(request: Request, title: str = Form(...), reference: str = Form(""), entity: str = Form(""), closing_date: str = Form(""),
                    sector: str = Form(""), source_url: str = Form(""), notice: str = Form("")):
    """Record an opportunity from a published notice (its link and key dates). The tender documents are added later
    — Studio reads tenders from their documents, it never guesses them from a notice."""
    if source_url and not re.match(r"^https?://", source_url.strip()):
        raise HTTPException(422, "The notice link must start with http:// or https://")
    org = request.state.org_id
    with session_scope() as s:
        ref = re.sub(r"[^a-z0-9]", "", reference.lower())
        if ref:  # the same notice twice (or an addendum notice) is not a second tender
            for t in s.query(Tender).filter_by(org_id=org).all():
                if re.sub(r"[^a-z0-9]", "", (t.reference or "").lower()) == ref:
                    o = dict(t.office or {})
                    o.setdefault("notices", []).append(dict(url=source_url.strip(), note=notice.strip()[:500], title=title.strip()[:300]))
                    o["shortlisted"] = True
                    t.office = o
                    return RedirectResponse(f"/opportunities/{t.id}?msg=This+reference+is+already+recorded%3A+the+notice+was+added+to+it", status_code=303)
        t = Tender(org_id=org, title=title.strip()[:500] or "Untitled opportunity", reference=reference.strip()[:200] or None, status="notice",
                   office=dict(shortlisted=True, procuring_entity=entity.strip()[:300] or None, closing_date=closing_date.strip() or None,
                               sector=sector or None, source_url=source_url.strip() or None, notice=notice.strip()[:2000] or None))
        s.add(t)
        s.flush()
        tid = t.id
    return RedirectResponse(f"/opportunities/{tid}", status_code=303)


@router.get("/opportunities/{tid}")
def opportunity_page(request: Request, tid: int, msg: str = ""):
    from . import tender_intel
    org = request.state.org_id
    with session_scope() as s:
        t = s.get(Tender, tid)
        if not t or t.org_id != org:
            raise HTTPException(404)
        o = opportunity(s, t)
        companies = s.query(Company).filter(Company.id.in_(office.company_ids(s, org, office.scope_of(request), include_archived=False) or [0])).order_by(Company.name).all()
        bids = {j.company_id: office.bid(s, j) for j in o["jobs"]}
        req = o["facts"].get("mandatory_requirements")
        return render(request, "office/opportunity.html", o=o, companies=companies, bids=bids, msg=msg,
                      requirement_text=req.value if req else "")


@router.post("/opportunities/{tid}/shortlist")
def shortlist(request: Request, tid: int, on: str = Form("1")):
    with session_scope() as s:
        t = s.get(Tender, tid)
        o = dict(t.office or {})
        o["shortlisted"] = on == "1"
        t.office = o
    return RedirectResponse(f"/opportunities/{tid}", status_code=303)


@router.post("/opportunities/{tid}/prepare")
def prepare(request: Request, tid: int, company_id: int = Form(...), scope: str = Form("qualify")):
    """Assess / prepare this tender for one bidding company: an AutoCompile session on the existing tender records.
    The same tender can be assessed independently for several companies — each gets its own bid and answers."""
    from . import autocompile as ac
    org = request.state.org_id
    if request.state.role == "viewer":
        raise HTTPException(403, "Viewers cannot start preparation")
    with session_scope() as s:
        t, c = s.get(Tender, tid), s.get(Company, company_id)
        if not c or c.org_id != org or (office.scope_of(request) and company_id not in office.company_ids(s, org, office.scope_of(request))):
            raise HTTPException(404, "Company not found")
        if not s.query(Document).filter_by(owner_type="tender", owner_id=tid).count():
            return RedirectResponse(f"/opportunities/{tid}?msg=Add+the+tender+documents+first%3A+Studio+reads+the+tender+itself", status_code=303)
        existing = s.query(Project).filter_by(org_id=org, tender_id=tid, company_id=company_id).order_by(Project.id.desc()).first()
        if existing:
            return RedirectResponse(f"/studio-open/{existing.id}", status_code=303)
        title = t.title
    pid = ac.create(org, actor(request), title=title, company_id=company_id, tender_id=tid, scope=scope if scope in ac.SCOPES else "qualify", intake={})
    return RedirectResponse(f"/studio-open/{pid}", status_code=303)


@router.get("/studio-open/{pid}")
def studio_open(request: Request, pid: int):
    """Leave the office frame and open an AutoCompile session in Studio."""
    from fastapi.responses import HTMLResponse
    with session_scope() as s:
        p = s.get(Project, pid)
        if not p or p.org_id != request.state.org_id:
            raise HTTPException(404)
    return HTMLResponse(f'<!doctype html><script>(window.top||window).location.href="/#project={pid}";</script>'
                        f'<p>Opening the session in Studio… <a href="/#project={pid}" target="_top">continue</a></p>')


# ------------------------------------------------------------------ action centre

@router.get("/actions")
def action_centre(request: Request, kind: str = "all", company: int = 0, mine: int = 0):
    org, scope = request.state.org_id, office.scope_of(request)
    with session_scope() as s:
        acts = office.actions(s, org, scope, request.state.user_email)
        counts = Counter(a["kind"] for a in acts)
        counts["all"] = len([a for a in acts if a["kind"] != "problem"])
        rows = [a for a in acts if (kind == "all" and a["kind"] != "problem") or a["kind"] == kind]
        if company:
            rows = [a for a in rows if a.get("company") and a["company"].id == company]
        if mine:
            rows = [a for a in rows if a["assignee"] == request.state.user_email]
        prio = {"mandatory": 0, "approval": 1, "decision": 2, "document": 3, "question": 4, "problem": 5}
        rows.sort(key=lambda a: (prio.get(a["kind"], 6), a["due"] or "9999", a["title"]))
        members = [u.email for _, u in office.members(s, org) if u]
        companies = s.query(Company).filter(Company.id.in_(office.company_ids(s, org, scope) or [0])).order_by(Company.name).all()
        running = [p for p in s.query(Project).filter(Project.org_id == org, Project.status == "running").order_by(Project.updated_at.desc()).limit(5).all()]
        return render(request, "office/actions.html", rows=rows, counts=counts, kind=kind, kinds=office.ACTION_KINDS, members=members,
                      companies=companies, company=company, mine=mine, running=running)


@router.post("/actions/{key}")
def action_update(request: Request, key: str, assignee: str = Form(None), due: str = Form(None), status: str = Form(None), note: str = Form(""),
                  back: str = Form("/actions")):
    if not re.fullmatch(r"[0-9a-f]{24}", key):
        raise HTTPException(404)
    with session_scope() as s:
        if assignee:
            members = {u.email for _, u in office.members(s, request.state.org_id) if u}
            if assignee not in members:
                raise HTTPException(422, "Assign actions to a member of this organisation")
        office.set_action_state(s, request.state.org_id, key, actor(request), assignee=assignee, due=due, status=status, note=note)
    if request.headers.get("x-requested-with"):
        return JSONResponse({"ok": True})
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else "/actions", status_code=303)
