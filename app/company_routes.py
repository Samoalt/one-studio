"""Build 7 — My companies: the portfolio, the visual company profile, its categories, the document library, person
profiles, reusable declarations and the side-panel record editors used by the document viewer.

The profile is a view over the same canonical records as the Company Master (facts, entities, evidence units,
documents). Adding or correcting a record here writes a CompanyFact like extraction does — never a second database.
"""
import io
import re
from datetime import date, datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import evidence as ev
from . import office
from .db import session_scope
from .documents import store_upload
from .models import (Answer, Company, CompanyFact, Declaration, Document, Entity, Job, Project, Question, Response as Resp, Signatory,
                     ExecutionAsset, Tender)

router = APIRouter()

CATEGORIES = [
    ("corporate", "Corporate & KYC", "id", ["company"], ["certificate_of_incorporation", "cr12", "kra_pin", "tax_compliance", "business_permit", "agpo", "company_profile", "id_document"]),
    ("licences", "Licences & certificates", "cert", ["certificate"], ["nca_registration", "nca_practising", "professional_certificate"]),
    ("personnel", "Personnel & CVs", "users", ["person"], ["cv", "professional_certificate"]),
    ("projects", "Projects & experience", "briefcase", ["project"], ["completion_certificate", "award_letter"]),
    ("equipment", "Equipment & plant", "truck", ["equipment"], ["equipment_ownership"]),
    ("financial", "Financial information", "coins", ["financial_period", "bank"], ["audited_accounts", "bank_statement", "bank_facility"]),
    ("declarations", "Declarations", "scale", [], []),
    ("execution", "Stamps & signatures", "stamp", [], ["power_of_attorney"]),
]
CAT = {c[0]: c for c in CATEGORIES}

DECLARATIONS = [
    dict(key="litigation", title="Does your company have any pending litigation?",
         help="Tell us about any ongoing legal or arbitration proceedings involving your company.",
         legal="Litigation history: provide information on any history of litigation or arbitration resulting from contracts executed in the last five years or currently under execution.",
         period="Current and the last 5 years", reuse="litigation"),
    dict(key="non_performance", title="Has any contract been terminated for non-performance in the last five years?",
         help="Include contracts terminated by a client because of your company's performance.",
         legal="Non-performance of a contract did not occur as a result of contractor default since 1st January of the last five years.",
         period="Last 5 years", reuse=None),
    dict(key="debarment", title="Is your company currently debarred or suspended from public procurement?",
         help="A debarment by the PPRA or any public body.",
         legal="The tenderer is not debarred from participating in public procurement (Section 41 of the PPADA, 2015).",
         period="Current", reuse="debarment"),
    dict(key="insolvency", title="Is your company insolvent, in receivership or being wound up?",
         help="Includes administration, receivership, bankruptcy or winding-up proceedings.",
         legal="The tenderer is not insolvent, in receivership, bankrupt or in the process of being wound up.",
         period="Current", reuse=None),
    dict(key="integrity", title="Has the company or any director been convicted of corruption or fraud?",
         help="Convictions in relation to procurement, corruption, fraud or economic crime.",
         legal="Neither the tenderer nor its directors have been convicted of corrupt or fraudulent practices.",
         period="Any time", reuse=None),
    dict(key="public_officer", title="Is any director or shareholder a public officer or related to one at a procuring entity?",
         help="Relationships that could be a conflict of interest in public procurement generally.",
         legal="General declaration of interests. A conflict of interest in a particular procurement is answered in that tender — it is not the same declaration.",
         period="Current", reuse=None),
    dict(key="banking", title="Which banks does your company hold accounts or facilities with?",
         help="The banks a tender may ask you to name (for references or the tender security).",
         legal="Name of the tenderer's bankers.", period="Current", reuse=None, text=True),
    dict(key="ownership", title="Who are the beneficial owners of the company?",
         help="The people who ultimately own or control the company (usually as in the CR12).",
         legal="Beneficial ownership disclosure (Companies Act, 2015 and the PPADA beneficial ownership form).", period="Current", reuse=None, text=True),
]
DECL = {d["key"]: d for d in DECLARATIONS}


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


def actor(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


def company_or_404(s, request, cid) -> Company:
    c = s.get(Company, cid)
    if not c or c.org_id != request.state.org_id:
        raise HTTPException(404, "Company not found")
    return c


def doc_url(d: Document) -> str:
    return f"/documents/{d.id}/source"


def doc_view(d: Document, closing=None, closings=None) -> dict:
    """A company document as the customer sees it. A certificate found inside a bundled PDF opens as its own document
    (its pages only, cut on the fly) with the whole upload one click away as 'Original source'. Validity is told three
    ways: today, at the closing date of each active tender, and whether renewal is needed."""
    import json as _json
    state, note = ev.validity(d, closing) if d.doc_type else ("check", "type not confirmed")
    label = ev.TYPES.get(d.doc_type, (None,))[0] if d.doc_type else None
    section = d.owner_type == "company_section" and bool(d.page_from)
    url = f"/documents/{d.id}/selected.pdf" if section else doc_url(d)
    versions = None
    if section:
        pr = f"pages {d.page_from}–{d.page_to}" if d.page_to and d.page_to != d.page_from else f"page {d.page_from}"
        versions = _json.dumps([dict(label="Selected document", u=url, page=1),
                                dict(label=f"Original source · {pr}", u=f"/documents/{d.id}/original", page=d.page_from)])
    exp = ev.parse_date(d.expires_on) if d.expires_on else None
    today = date.today()
    at_close = []
    for c in closings or []:
        if c and c >= today:
            at_close.append(bool(exp is None or exp >= c))
    if exp:
        today_txt = f"Valid today · to {exp:%d %b %Y}" if exp >= today else f"Expired on {exp:%d %b %Y}"
    elif state == "permanent":
        today_txt = "Does not expire"
    else:
        today_txt = "Expiry date not found on the document — confirm it"
    close_txt = ""
    if at_close and exp:
        n_ok = sum(at_close)
        close_txt = (f"Valid at closing of all {len(at_close)} active tender{'s' if len(at_close) != 1 else ''}" if n_ok == len(at_close)
                     else f"Expires before closing of {len(at_close) - n_ok} of {len(at_close)} active tenders — renew")
    renew = bool(exp and (exp < today or (exp - today).days <= 45 or (at_close and not all(at_close))))
    if renew and state == "valid":
        state, note = "expiring", note
    return dict(doc=d, url=url, page=1 if section else (d.page_from or 1), title=label or d.filename,
                sub=d.filename if label else f"{d.page_count or 0} pages", section=section, versions=versions,
                today=today_txt, at_close=close_txt, renew=renew,
                state=state, note=note, chip={"valid": "pass", "permanent": "pass", "expiring": "review", "expired": "fail", "check": "missing"}[state],
                label={"valid": "Available", "permanent": "Available", "expiring": "Renewal needed", "expired": "Expired", "check": "Check details"}[state])


def active_closings(s, cid: int) -> list:
    out = []
    for j in s.query(Job).filter_by(company_id=cid).all():
        if (j.office or {}).get("archived"):
            continue
        t = s.get(Tender, j.tender_id)
        c = office.closing_of(s, t) if t else None
        if c and c >= date.today():
            out.append(c)
    return out


def documents_of(s, cid: int) -> list[Document]:
    docs = ev.vault_docs(s, cid)
    for d in docs:  # 1.8.1: re-read dates the earlier reader missed (e.g. a TCC "valid for 12 months up to …")
        if d.doc_type and d.type_method != "confirmed" and (not d.expires_on or (d.owner_type == "company" and d.doc_type == "company_profile")):
            try:
                ev.autofill(s, d)
            except Exception:
                pass
    return docs


def logo_of(s, c: Company):
    a = s.query(ExecutionAsset).filter_by(company_id=c.id, kind="logo", status="active").order_by(ExecutionAsset.id.desc()).first()
    return f"/companies/{c.id}/logo.png?v={a.id}" if a else None


@router.get("/companies/{cid}/logo.png")
def logo(request: Request, cid: int):
    """The company logo (branding, not an execution asset: shown clean)."""
    from .execution import _load
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        a = s.query(ExecutionAsset).filter_by(company_id=c.id, kind="logo", status="active").order_by(ExecutionAsset.id.desc()).first()
        if not a:
            raise HTTPException(404)
        raw, mime = _load(a), a.mime
    return Response(raw, media_type=mime or "image/png", headers={"Cache-Control": "private, max-age=3600"})


def summary(s, c: Company) -> dict:
    facts = s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).all()
    ents = s.query(Entity).filter_by(company_id=c.id).filter(Entity.merged_into.is_(None)).all() if hasattr(Entity, "merged_into") else s.query(Entity).filter_by(company_id=c.id).all()
    kinds = {}
    for e in ents:
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    activity = next((f.value for f in facts if f.entity_type == "company" and re.search(r"business|activit|nature|sector|categor|services", f.attribute, re.I)), None)
    jobs = s.query(Job).filter_by(company_id=c.id).all()
    return dict(facts=len(facts), kinds=kinds, activity=(activity or "")[:90], tenders=len(jobs),
                documents=s.query(Document).filter(Document.owner_type == "company", Document.owner_id == c.id).count(), jobs=jobs)


# ------------------------------------------------------------------ portfolio

@router.get("/companies")
def companies(request: Request, archived: int = 0):
    org, scope = request.state.org_id, office.scope_of(request)
    with session_scope() as s:
        ids = office.company_ids(s, org, scope)
        cs = [c for c in s.query(Company).filter(Company.id.in_(ids or [0])).order_by(Company.name).all()
              if ((c.status or "active") == "archived") == bool(archived)]
        rows = [dict(c=c, sm=summary(s, c), logo=logo_of(s, c)) for c in cs]
        dups = [d for d in office.duplicate_candidates(s, org) if d["kind"] == "company"] if not scope else []
        n_arch = len([c for c in s.query(Company).filter(Company.id.in_(ids or [0])).all() if (c.status or "active") == "archived"])
        return render(request, "office/companies.html", rows=rows, dups=dups, archived=archived, n_arch=n_arch)


@router.post("/companies")
async def create_company(request: Request, name: str = Form(""), registration: str = Form(""), files: list[UploadFile] = File(default=[])):
    """Start with the registered name; documents (a profile, individual certificates, or both) are optional and can
    follow at any time. Extraction and manual entry populate the same records."""
    from . import preparation
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        c = Company(name=name.strip()[:300] or "New company", org_id=request.state.org_id, status="active")
        s.add(c)
        s.flush()
        cid = c.id
        if registration.strip():
            c.master_version = 1
            s.add(CompanyFact(company_id=cid, version=1, entity_type="company", entity_name=c.name, attribute="registration_number",
                              value=registration.strip()[:80], method="manual", review_status="verified", excerpt=f"Entered by {actor(request)}"))
        office.audit(s, request.state.org_id, actor(request), "company_created", company_id=cid, name=c.name)
    got = False
    for f in files:
        if f and f.filename:
            store_upload("company", cid, f.filename, await f.read())
            got = True
    if got:
        with session_scope() as s:
            preparation.enqueue(s, "ingest_company", None, {"company_id": cid})
    return RedirectResponse(f"/companies/{cid}", status_code=303)


@router.post("/companies/{cid}/status")
def company_status(request: Request, cid: int, status: str = Form(...)):
    if status not in ("active", "archived") or request.state.role not in ("owner", "admin"):
        raise HTTPException(403 if status in ("active", "archived") else 422)
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        c.status = status
        office.audit(s, request.state.org_id, actor(request), f"company_{status}", company_id=cid)
    return RedirectResponse(f"/companies/{cid}", status_code=303)


@router.post("/companies/{cid}/rename")
def company_rename(request: Request, cid: int, name: str = Form(...)):
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        if name.strip():
            office.audit(s, request.state.org_id, actor(request), "company_renamed", company_id=cid, before=c.name, after=name.strip()[:300])
            c.name = name.strip()[:300]
    return RedirectResponse(f"/companies/{cid}", status_code=303)


# ------------------------------------------------------------------ profile

@router.get("/companies/{cid}")
def profile(request: Request, cid: int, msg: str = "", err: str = ""):
    from .models import Task
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        sm = summary(s, c)
        cl = active_closings(s, cid)
        docs = [doc_view(d, closings=cl) for d in documents_of(s, cid)]
        typed = {}
        for d in docs:
            if d["doc"].doc_type:
                typed.setdefault(d["doc"].doc_type, []).append(d)
        counts = {}
        for key, label, icon, kinds, types in CATEGORIES:
            n = sum(sm["kinds"].get(k, 0) for k in kinds) if kinds else 0
            if key == "declarations":
                n = s.query(Declaration).filter_by(company_id=cid, superseded_at=None).count()
            if key == "execution":
                n = s.query(Signatory).filter_by(company_id=cid, status="active").count()
            nd = sum(len(typed.get(t, [])) for t in types)
            counts[key] = (n, nd)
        # the core documents a contractor normally needs, with their state
        core = []
        for t in ["certificate_of_incorporation", "cr12", "kra_pin", "tax_compliance", "nca_registration", "nca_practising", "audited_accounts"]:
            have = typed.get(t) or []
            best = sorted(have, key=lambda d: (d["state"] not in ("valid", "permanent"), d["doc"].expires_on or ""), reverse=False)
            core.append(dict(type=t, label=ev.TYPES[t][0], doc=best[0] if best else None))
        bids = [office.bid(s, j, c) for j in sm["jobs"]]
        tasks = [t for t in s.query(Task).filter(Task.kind == "ingest_company").order_by(Task.id.desc()).limit(40).all() if (t.payload or {}).get("company_id") == cid][:3]
        busy = any(t.status in ("pending", "running") for t in tasks)
        dups = [d for d in office.duplicate_candidates(s, request.state.org_id) if d["kind"] == "company" and any(u == f"/companies/{cid}" for u, _ in d["links"])]
        # CI10: what the latest documents actually added (recorded when they were read, never estimated)
        contribs = [dict(doc=d, c=(d.ingest or {})["contribution"]) for d in
                    s.query(Document).filter_by(owner_type="company", owner_id=cid).order_by(Document.id.desc()).limit(40).all()
                    if (d.ingest or {}).get("contribution")][:6]
        return render(request, "office/company.html", c=c, sm=sm, docs=docs, core=core, counts=counts, cats=CATEGORIES, bids=bids,
                      logo=logo_of(s, c), tasks=tasks, busy=busy, refresh=busy, dups=dups, msg=msg, err=err, contribs=contribs)


@router.get("/companies/{cid}/c/{cat}")
def category(request: Request, cid: int, cat: str, q: str = ""):
    from . import company_master, kgraph
    if cat not in CAT or cat in ("declarations", "execution", "personnel"):
        target = {"declarations": f"/companies/{cid}/declarations", "execution": f"/companies/{cid}/execution", "personnel": f"/companies/{cid}/people"}.get(cat)
        if target:
            return RedirectResponse(target, status_code=303)
        raise HTTPException(404)
    key, label, icon, kinds, types = CAT[cat]
    with session_scope() as s:
        company_or_404(s, request, cid)
    kgraph.derive_relationships(cid)
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        cm = company_master.view(s, cid)
        sections = [sec for sec in cm["sections"] if sec["kind"] in kinds]
        if q:
            ql = q.lower()
            for sec in sections:
                sec["rows"] = [r for r in sec["rows"] if ql in ((r["entity"].name if r["entity"] else r.get("label", "")) + " " + " ".join(f.value for f in r["facts"])).lower()]
        docs = [doc_view(d) for d in documents_of(s, cid) if d.doc_type in types]
        docnames = {d.id: d.filename for d in s.query(Document).filter(Document.owner_type.in_(["company", "company_section"]), Document.owner_id == cid).all()}
        info = None
        if cat == "corporate":
            from .company_info import company_info
            info = company_info(s, c, request.state.role)
            sections = [sec for sec in sections if sec["kind"] != "company"]  # the company itself is shown structured above
        return render(request, "office/company_category.html", c=c, cat=CAT[cat], cats=CATEGORIES, sections=sections, docs=docs, docnames=docnames,
                      types=ev.TYPES, q=q, gaps=[g for g in cm["gaps"]] if cat == "corporate" else [], info=info)


@router.get("/companies/{cid}/documents")
def library(request: Request, cid: int, q: str = "", t: str = "", doc: int = 0):
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        cl = active_closings(s, cid)
        docs = [doc_view(d, closings=cl) for d in documents_of(s, cid)]
        if t:
            docs = [d for d in docs if (d["doc"].doc_type or "") == t]
        if q:
            ql = q.lower()
            docs = [d for d in docs if ql in (d["title"] + " " + d["doc"].filename + " " + (d["doc"].doc_ref or "")).lower()]
        used = {}
        for j in s.query(Job).filter_by(company_id=cid).all():
            used[j.id] = s.get(Tender, j.tender_id).title
        return render(request, "office/company_documents.html", c=c, docs=docs, q=q, t=t, types=ev.TYPES, open_doc=doc)


# ------------------------------------------------------------------ records: add, correct (canonical facts)

def _bump(s, c: Company) -> int:
    c.master_version = (c.master_version or 0) + 1
    return c.master_version


@router.post("/companies/{cid}/facts")
def add_fact(request: Request, cid: int, entity_type: str = Form(...), entity_name: str = Form(""), attribute: str = Form(...), value: str = Form(...),
             next: str = Form("")):
    """Manual entry: the same CompanyFact record extraction writes (method 'manual', verified by the person)."""
    if request.state.role == "viewer":
        raise HTTPException(403)
    attribute = re.sub(r"[^a-z0-9_]+", "_", attribute.strip().lower()).strip("_")[:120]
    if not attribute or not value.strip():
        raise HTTPException(422, "Give the detail and its value")
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        v = _bump(s, c)
        name = entity_name.strip() or (c.name if entity_type == "company" else "")
        if not name:
            raise HTTPException(422, "Name what this detail is about")
        s.add(CompanyFact(company_id=cid, version=v, entity_type=entity_type[:60], entity_name=name[:300], attribute=attribute, value=value.strip(),
                          method="manual", review_status="verified", excerpt=f"Entered by {actor(request)} on {date.today():%d %b %Y}"))
    _after_company_change(cid)
    if request.headers.get("x-requested-with"):
        return JSONResponse({"ok": True, "msg": "Added to the company record. CVs and tender forms that use it will refresh."})
    return RedirectResponse(next if next.startswith("/") and not next.startswith("//") else f"/companies/{cid}?msg=Added", status_code=303)


@router.post("/facts/{fid}/correct")
def correct_fact(request: Request, fid: int, value: str = Form(...), note: str = Form("")):
    """A correction is a new version of the fact; the original stays for audit (superseded, never rewritten)."""
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        f = s.get(CompanyFact, fid)
        if not f or f.superseded_in is not None:
            raise HTTPException(409, "This detail has already been changed — reopen it to see the current value")
        c = s.get(Company, f.company_id)
        if value.strip() == f.value.strip():
            return JSONResponse({"ok": True, "msg": "No change."})
        v = _bump(s, c)
        f.superseded_in = v
        nf = CompanyFact(company_id=f.company_id, version=v, entity_type=f.entity_type, entity_name=f.entity_name, attribute=f.attribute,
                         value=value.strip(), value_type=f.value_type, unit=f.unit, document_id=f.document_id, page=f.page,
                         excerpt=(f"Corrected by {actor(request)}: was “{f.value[:120]}”" + (f" — {note.strip()[:200]}" if note.strip() else "")),
                         method="manual_correction", review_status="verified", effective_date=f.effective_date)
        s.add(nf)
        s.flush()
        # keep the knowledge-graph link on the corrected fact
        from .models import FactEntity
        fe = s.query(FactEntity).filter_by(fact_id=fid).first()
        if fe:
            s.add(FactEntity(fact_id=nf.id, entity_id=fe.entity_id, **({"method": fe.method} if hasattr(fe, "method") else {})))
        cid, nid = f.company_id, nf.id
    stale = _after_company_change(cid)
    return JSONResponse({"ok": True, "fact_id": nid, "msg": f"Corrected. The previous value is kept in the history. {stale} tender workspace(s) will use it after their company records are refreshed; standard CVs already show it."})


@router.post("/facts/{fid}/confirm")
def confirm_fact(request: Request, fid: int):
    with session_scope() as s:
        f = s.get(CompanyFact, fid)
        if not f:
            raise HTTPException(404)
        f.review_status = "verified"
    return JSONResponse({"ok": True, "msg": "Confirmed as correct."})


def _after_company_change(cid: int) -> int:
    """Company records changed: tender workspaces are told (their snapshot is now older than the Company Master)."""
    with session_scope() as s:
        c = s.get(Company, cid)
        return sum(1 for j in s.query(Job).filter_by(company_id=cid).all() if j.company_master_version < c.master_version and not (j.office or {}).get("archived"))


@router.get("/view/context/fact/{fid}")
def fact_context(request: Request, fid: int):
    with session_scope() as s:
        f = s.get(CompanyFact, fid)
        if not f:
            raise HTTPException(404)
        c = company_or_404(s, request, f.company_id)
        history = []
        cur = f
        for x in s.query(CompanyFact).filter_by(company_id=f.company_id, entity_name=f.entity_name, attribute=f.attribute).order_by(CompanyFact.id).all():
            history.append(x)
        d = s.get(Document, f.document_id) if f.document_id else None
        used = [(j.id, s.get(Tender, j.tender_id).title) for j in s.query(Job).filter_by(company_id=f.company_id).all()
                if s.query(Answer).filter(Answer.job_id == j.id, Answer.value.isnot(None)).filter(Answer.value.like(f"%{f.value[:40]}%")).first()] if len(f.value) > 3 else []
        return render(request, "office/_fact_context.html", f=cur, c=c, d=d, history=history, used=used)


@router.get("/view/context/document/{did}")
def document_context(request: Request, did: int):
    with session_scope() as s:
        d = s.get(Document, did)
        if not d:
            raise HTTPException(404)
        if d.owner_type in ("company", "company_section"):
            c = company_or_404(s, request, d.owner_id)
            facts = s.query(CompanyFact).filter_by(document_id=d.parent_id or d.id, superseded_in=None).order_by(CompanyFact.page, CompanyFact.id).all()
            if d.page_from:
                facts = [f for f in facts if not f.page or d.page_from <= f.page <= (d.page_to or d.page_from)]
            jobs = [(j.id, s.get(Tender, j.tender_id).title) for j in s.query(Job).filter_by(company_id=c.id).all()]
            parent = s.get(Document, d.parent_id) if d.parent_id else None
            return render(request, "office/_doc_context.html", d=d, dv=doc_view(d, closings=active_closings(s, c.id)), c=c, facts=facts[:60], jobs=jobs,
                          types=ev.TYPES, tender=None, parent_name=parent.filename if parent else None)
        t = s.get(Tender, d.owner_id)
        if not t or t.org_id != request.state.org_id:
            raise HTTPException(404)
        from .models import TenderFact
        facts = s.query(TenderFact).filter_by(tender_id=t.id, document_id=d.id).order_by(TenderFact.page).all()
        return render(request, "office/_doc_context.html", d=d, dv=None, c=None, facts=facts, jobs=[], types=ev.TYPES, tender=t)


@router.post("/documents/{did}/details")
def document_details(request: Request, did: int, doc_type: str = Form(""), doc_ref: str = Form(""), issued_on: str = Form(""), expires_on: str = Form("")):
    """Confirm what a company document is and its dates (the same fields the evidence library reads)."""
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        d = s.get(Document, did)
        if not d or d.owner_type not in ("company", "company_section"):
            raise HTTPException(404)
        if doc_type and doc_type not in ev.TYPES:
            raise HTTPException(422, "Unknown document type")
        for k, v in (("issued_on", issued_on), ("expires_on", expires_on)):
            if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise HTTPException(422, "Dates as YYYY-MM-DD")
        d.doc_type = doc_type or d.doc_type
        d.doc_ref = doc_ref.strip()[:120] or d.doc_ref
        d.issued_on = issued_on or d.issued_on
        d.expires_on = expires_on or d.expires_on
        d.type_method, d.confirmed_by = "confirmed", actor(request)
    return JSONResponse({"ok": True, "msg": "Saved. Requirements that rely on this document are re-checked when each tender is next opened."})


@router.post("/companies/{cid}/documents/replace")
async def replace_document(request: Request, cid: int, document_id: int = Form(...), file: UploadFile = File(...), next: str = Form("")):
    """Add the new version of a document. The previous file stays on record (history, earlier submissions) — originals
    are never overwritten."""
    from . import preparation
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        old = s.get(Document, document_id)
        if not old or old.owner_id != cid or old.owner_type not in ("company", "company_section"):
            raise HTTPException(404)
        old_type = old.doc_type
    raw = await file.read()
    if not raw:
        raise HTTPException(422, "Choose the file")
    did = store_upload("company", cid, file.filename, raw)
    with session_scope() as s:
        nd = s.get(Document, did) if isinstance(did, int) else None
        if nd is not None and old_type and not nd.doc_type:
            nd.doc_type, nd.type_method = old_type, "replacement"
        preparation.enqueue(s, "ingest_company", None, {"company_id": cid})
        office.audit(s, request.state.org_id, actor(request), "document_replaced", company_id=cid, previous=document_id, filename=file.filename)
    if request.headers.get("x-requested-with"):
        return JSONResponse({"ok": True, "msg": "New version uploaded. Studio is reading it and will re-check every tender that uses it.",
                             **({"replaced_url": f"/documents/{did}/source"} if isinstance(did, int) else {})})
    return RedirectResponse(next if next.startswith("/") and not next.startswith("//") else f"/companies/{cid}/documents", status_code=303)


# ------------------------------------------------------------------ people

@router.get("/companies/{cid}/people/{eid}")
def person(request: Request, cid: int, eid: int):
    from . import cv as cvmod
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        try:
            r = cvmod.record(s, cid, eid)
        except LookupError as e:
            raise HTTPException(404, str(e))
        fact_ids = [x["fact"] for g in r["groups"].values() for x in g]
        facts = {f.id: f for f in s.query(CompanyFact).filter(CompanyFact.id.in_(fact_ids or [0])).all()}
        docs = {}
        for f in facts.values():
            if f.document_id and f.document_id not in docs:
                docs[f.document_id] = s.get(Document, f.document_id)
        # supporting documents: CVs / certificates with this person's name on their pages
        name_tokens = [t for t in re.findall(r"[a-z]{3,}", r["name"].lower())]
        support = []
        for d in documents_of(s, cid):
            text = " ".join(d.pages or []).lower()
            if d.doc_type in ("cv", "professional_certificate", "id_document") and name_tokens and sum(t in text for t in name_tokens) >= min(2, len(name_tokens)):
                support.append(doc_view(d))
        # tender assignments: workspaces whose prepared answers name this person
        assignments = []
        for j in s.query(Job).filter_by(company_id=cid).all():
            hit = s.query(Answer).filter(Answer.job_id == j.id, Answer.value.isnot(None), Answer.value.ilike(f"%{r['name'][:60]}%")).count() if len(r["name"]) > 5 else 0
            if hit:
                assignments.append(dict(job=j, tender=s.get(Tender, j.tender_id), fields=hit))
        return render(request, "office/person.html", c=c, r=r, facts=facts, docs=docs, support=support, assignments=assignments)


@router.get("/companies/{cid}/people/{eid}/cv.docx")
def cv_docx(request: Request, cid: int, eid: int, review: int = 0):
    from . import cv as cvmod
    try:
        raw, name = cvmod.render_docx(cid, eid, request.state.org_id, review=bool(review))
    except LookupError as e:
        raise HTTPException(404, str(e))
    return Response(raw, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ declarations (Company Readiness)

def current_declarations(s, cid: int) -> dict:
    return {d.key: d for d in s.query(Declaration).filter_by(company_id=cid, superseded_at=None).all()}


@router.get("/companies/{cid}/declarations")
def declarations(request: Request, cid: int, step: int = 0, msg: str = ""):
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        cur = current_declarations(s, cid)
        hist = s.query(Declaration).filter(Declaration.company_id == cid, Declaration.superseded_at.isnot(None)).order_by(Declaration.id.desc()).limit(30).all()
        step = max(0, min(step, len(DECLARATIONS)))
        return render(request, "office/declarations.html", c=c, decls=DECLARATIONS, cur=cur, hist=hist, step=step, msg=msg)


@router.post("/companies/{cid}/declarations/{key}")
def declare(request: Request, cid: int, key: str, answer: str = Form(...), detail: str = Form(""), step: int = Form(0), go: str = Form("next")):
    if key not in DECL:
        raise HTTPException(404)
    if request.state.role == "viewer":
        raise HTTPException(403)
    d = DECL[key]
    if d.get("text"):
        answer = "stated" if detail.strip() else "unsure"
    elif answer not in ("yes", "no", "unsure"):
        raise HTTPException(422, "Answer yes, no or not sure")
    if answer == "yes" and not d.get("text") and not detail.strip():
        raise HTTPException(422, "Give the details for a Yes answer")
    with session_scope() as s:
        company_or_404(s, request, cid)
        prev = s.query(Declaration).filter_by(company_id=cid, key=key, superseded_at=None).first()
        if prev and prev.answer == answer and (prev.detail or "") == detail.strip():
            pass
        else:
            if prev:
                prev.superseded_at = datetime.now(timezone.utc)
            s.add(Declaration(company_id=cid, key=key, answer=answer, detail=detail.strip()[:4000] or None, period=d["period"],
                              version=(prev.version + 1) if prev else 1, answered_by=actor(request)))
    applied = apply_declarations(cid)
    nxt = step + 1 if go == "next" else step
    msg = f"Saved.{f' Used in {applied} tender question(s).' if applied else ''}"
    if go == "later":
        return RedirectResponse(f"/companies/{cid}?msg=" + msg.replace(" ", "+") + "+Continue+the+declarations+any+time.", status_code=303)
    return RedirectResponse(f"/companies/{cid}/declarations?step={nxt}&msg=" + msg.replace(" ", "+"), status_code=303)


def apply_declarations(cid: int) -> int:
    """Reuse company declarations in tender questions that ask exactly the same thing (same legal meaning and
    period). 'Not sure' is never turned into an answer; a changed declaration updates the answers it supplied
    (and the preparation engine refreshes the forms that depend on them)."""
    from .preparation import latest_responses, submit_responses
    done = 0
    with session_scope() as s:
        cur = current_declarations(s, cid)
        jobs = [j for j in s.query(Job).filter_by(company_id=cid).all() if not (j.office or {}).get("archived")]
        plan = []
        for j in jobs:
            resp = latest_responses(s, j.id)
            for d in DECLARATIONS:
                dec = cur.get(d["key"])
                if not d["reuse"] or not dec or dec.answer not in ("yes", "no"):
                    continue
                q = s.query(Question).filter(Question.job_id == j.id, Question.question_key == d["reuse"], Question.status != "invalidated").first()
                if not q:
                    continue
                value = (dec.detail or "Yes") if dec.answer == "yes" else ("None" if q.answer_type in ("narrative", "text") else "no")
                if q.answer_type == "selection":
                    value = dec.answer
                from .decisions import spec as _spec
                detail = None
                if _spec(q.question_key)["response"] in ("declaration", "boolean"):
                    # UX09: the company's own declaration, made explicitly by a person (who and when kept), in the typed form
                    typed = _spec(q.question_key)["response"]
                    opts = {o["value"] for o in q.options or []}
                    if typed == "boolean":
                        value, structured = ("yes" if dec.answer == "yes" else "no"), dec.answer == "yes"
                    elif dec.answer == "no":
                        value, structured = ("none" if "none" in opts or not opts else "no"), dict(choice="none", details=None)
                    else:
                        value, structured = (dec.detail or "Yes"), dict(choice="yes", details=dec.detail)
                    detail = dict(structured=structured, response=typed, answered_by=dec.answered_by,
                                  confirmation=dict(by=dec.answered_by, source=f"company declaration v{dec.version}",
                                                    at=dec.answered_at.isoformat() if dec.answered_at else None))
                prev = resp.get(q.question_key)
                if prev is None or (prev.respondent == "declaration" and prev.value != value):
                    plan.append((j.id, q.id, value, detail))
    for jid, qid, value, detail in plan:
        submit_responses(jid, {qid: value}, respondent="declaration", details={qid: detail} if detail else None)
        done += 1
    return done


# ------------------------------------------------------------------ CI10: the company organogram (Company Master)
def _set_person_fact(s, c, entity_name: str, attribute: str, value: str, who: str):
    """A person's role / department / reporting line, entered or corrected here: a manual, verified fact; the previous
    value is superseded (kept in the history), never rewritten."""
    v = _bump(s, c)
    from . import kgraph
    for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, entity_type="person", attribute=attribute).all():
        if kgraph.norm(f.entity_name) == kgraph.norm(entity_name):
            f.superseded_in = v
    if value.strip():
        s.add(CompanyFact(company_id=c.id, version=v, entity_type="person", entity_name=entity_name[:300], attribute=attribute,
                          value=value.strip()[:300], method="manual", review_status="verified",
                          excerpt=f"Organogram: entered by {who} on {date.today():%d %b %Y}"))


@router.get("/companies/{cid}/organogram")
def company_organogram_page(request: Request, cid: int, msg: str = "", err: str = ""):
    from . import organogram as og
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        tree = og.company(s, cid)
        svg = og.render(tree)
        docs = [d for d in s.query(Document).filter_by(owner_type="company", owner_id=cid).all()
                if re.search(r"organ[io]gram|organi[sz]ation(al)?\s+(chart|structure)", (d.filename or "") + " " + " ".join((d.pages or [])[:3])[:4000], re.I)]
        return render(request, "office/organogram.html", c=c, tree=tree, svg=svg, people=tree["people"], originals=docs, msg=msg, err=err)


@router.get("/companies/{cid}/organogram.svg")
def company_organogram_svg(request: Request, cid: int):
    from fastapi.responses import Response as R
    from . import organogram as og
    with session_scope() as s:
        company_or_404(s, request, cid)
        return R(og.render(og.company(s, cid)), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.get("/companies/{cid}/organogram.pdf")
def company_organogram_pdf(request: Request, cid: int):
    from fastapi.responses import Response as R
    from . import organogram as og
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        data = og.pdf(og.company(s, cid))
        name = re.sub(r"[^A-Za-z0-9]+", "-", c.name).strip("-")[:60] or "company"
    return R(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}-organogram.pdf"'})


@router.post("/companies/{cid}/organogram/line")
def company_organogram_line(request: Request, cid: int, person: str = Form(...), reports_to: str = Form(""),
                            role: str = Form(None), department: str = Form(None)):
    """Edit one person's place in the structure: reporting line (empty: reports to the company), role, department."""
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        from . import organogram as og
        names = {p["name"] for p in og.company(s, cid)["people"]}
        if person not in names:
            raise HTTPException(422, "Choose a person from the company's records")
        if reports_to and (reports_to not in names or reports_to == person):
            return RedirectResponse(f"/companies/{cid}/organogram?err=" + quote("A person reports to someone else in the records"), status_code=303)
        _set_person_fact(s, c, person, "reports_to", reports_to, actor(request))
        if role and role.strip():
            _set_person_fact(s, c, person, "role", role, actor(request))
        if department and department.strip():
            _set_person_fact(s, c, person, "department", department, actor(request))
    _after_company_change(cid)
    return RedirectResponse(f"/companies/{cid}/organogram?msg=" + quote(f"Saved: {person}'s place in the organogram"), status_code=303)


@router.post("/companies/{cid}/organogram/confirm")
def company_organogram_confirm(request: Request, cid: int, fact_id: int = Form(...)):
    """Confirm a reporting line read from a document (it stays linked to its source page)."""
    if request.state.role == "viewer":
        raise HTTPException(403)
    with session_scope() as s:
        company_or_404(s, request, cid)
        f = s.get(CompanyFact, fact_id)
        if not f or f.company_id != cid or f.attribute != "reports_to":
            raise HTTPException(404)
        f.review_status = "verified"
    return RedirectResponse(f"/companies/{cid}/organogram?msg=" + quote("Reporting line confirmed"), status_code=303)


@router.post("/companies/{cid}/organogram/vacancy")
def company_organogram_vacancy(request: Request, cid: int, role: str = Form(...), department: str = Form(""), reports_to: str = Form("")):
    if request.state.role == "viewer":
        raise HTTPException(403)
    role = role.strip()
    if not role:
        raise HTTPException(422, "Give the position")
    with session_scope() as s:
        c = company_or_404(s, request, cid)
        name = f"Vacant — {role}"[:300]
        for a, v in (("role", role), ("engagement", "vacancy"), ("department", department), ("reports_to", reports_to)):
            if v.strip():
                _set_person_fact(s, c, name, a, v, actor(request))
    _after_company_change(cid)
    return RedirectResponse(f"/companies/{cid}/organogram?msg=" + quote(f"Vacancy added: {role}"), status_code=303)
