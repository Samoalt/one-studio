"""Build 6 routes: Stamps & signatures (company), personnel CVs and branding, and Submission Studio's execution mode."""
import json

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import cv as cvmod
from . import execution as xe
from . import submission as sub
from .db import session_scope
from .models import Company, ExecutionLog

router = APIRouter()


def who(request):
    st = request.state
    return st.org_id, st.user_email, st.role


def fail(e):
    if isinstance(e, PermissionError):
        return HTTPException(403, str(e))
    if isinstance(e, LookupError):
        return HTTPException(404, str(e))
    return HTTPException(409 if isinstance(e, ValueError) else 422, str(e))


# ------------------------------------------------------------------ company: stamps & signatures
def company_state(org, cid):
    with session_scope() as s:
        c = xe.company_of(s, org, cid)
        sigs = s.query(xe.Signatory).filter_by(org_id=org, company_id=c.id).order_by(xe.Signatory.status, xe.Signatory.id).all()
        current = xe.assets(s, org, c.id)
        history = xe.assets(s, org, c.id, all_versions=True)
        logs = s.query(ExecutionLog).filter_by(org_id=org, company_id=c.id).order_by(ExecutionLog.id.desc()).limit(60).all()
        probs = {g.id: xe.authority_problems(s, g) for g in sigs}
        return dict(c=c, sigs=sigs, assets=current, history=history, logs=logs, problems=probs, kinds=xe.KINDS)


@router.get("/companies/{cid}/execution")
def execution_page(request: Request, cid: int, msg: str = "", err: str = ""):
    from .main import page
    org, _, _ = who(request)
    try:
        return page(request, "execution_company.html", msg=msg, err=err, **company_state(org, cid))
    except LookupError as e:
        raise fail(e)


@router.get("/api/companies/{cid}/execution")
def execution_api(request: Request, cid: int):
    org, _, _ = who(request)
    try:
        st = company_state(org, cid)
    except LookupError as e:
        raise fail(e)
    return JSONResponse(dict(
        company=dict(id=st["c"].id, name=st["c"].name, branding={k: v for k, v in (st["c"].branding or {}).items()}),
        signatories=[dict(id=g.id, name=g.name, position=g.position, authority=g.authority, limits=g.limits, user_email=g.user_email,
                          valid_until=g.valid_until, basis_asset_id=g.basis_asset_id, status=g.status, problems=st["problems"][g.id]) for g in st["sigs"]],
        assets=[dict(id=a.id, kind=a.kind, label=a.label, version=a.version, signatory_id=a.signatory_id, uploaded_by=a.uploaded_by,
                     created_at=a.created_at.isoformat()) for a in st["assets"]],
        log=[dict(actor=l.actor, action=l.action, at=l.created_at.isoformat(), detail=l.detail) for l in st["logs"]]))


@router.post("/companies/{cid}/execution/assets")
async def upload(request: Request, cid: int, kind: str = Form(...), file: UploadFile = File(...), signatory_id: str = Form(""), label: str = Form("")):
    org, actor, role = who(request)
    raw = await file.read(15 * 1024 * 1024 + 1)
    try:
        xe.upload_asset(org, cid, actor, role, kind, file.filename, raw, signatory_id=int(signatory_id) if signatory_id else None, label=label)
    except (PermissionError, LookupError, ValueError) as e:
        if "json" in request.headers.get("accept", ""):
            raise fail(e)
        return RedirectResponse(f"/companies/{cid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/companies/{cid}/execution?msg=Saved", 303)


@router.get("/companies/{cid}/execution/assets/{aid}/specimen.png")
def specimen(request: Request, cid: int, aid: int):
    org, actor, _ = who(request)
    try:
        png = xe.specimen_png(org, cid, aid, actor)
    except (LookupError, ValueError) as e:
        raise fail(e)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/companies/{cid}/execution/signatories")
def signatory(request: Request, cid: int, name: str = Form(...), position: str = Form(...), authority: str = Form("tender_signing"),
              limits: str = Form(""), user_email: str = Form(""), valid_until: str = Form(""), basis_asset_id: str = Form(""), signatory_id: str = Form("")):
    org, actor, role = who(request)
    try:
        xe.save_signatory(org, cid, actor, role, name=name, position=position, authority=authority, limits=limits, user_email=user_email,
                          valid_until=valid_until, basis_asset_id=int(basis_asset_id) if basis_asset_id else None,
                          signatory_id=int(signatory_id) if signatory_id else None)
    except (PermissionError, LookupError, ValueError) as e:
        return RedirectResponse(f"/companies/{cid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/companies/{cid}/execution?msg=Signatory saved", 303)


@router.post("/companies/{cid}/execution/signatories/{gid}/withdraw")
def withdraw(request: Request, cid: int, gid: int):
    org, actor, role = who(request)
    try:
        xe.withdraw_signatory(org, cid, actor, role, gid)
    except (PermissionError, LookupError, ValueError) as e:
        return RedirectResponse(f"/companies/{cid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/companies/{cid}/execution?msg=Signatory withdrawn", 303)


@router.post("/companies/{cid}/branding")
def save_branding(request: Request, cid: int, primary: str = Form(""), accent: str = Form(""), letterhead: str = Form("")):
    import re
    org, actor, role = who(request)
    if role not in ("owner", "admin"):
        raise HTTPException(403, "Only an administrator changes company branding")
    for v in (primary, accent):
        if v and not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise HTTPException(422, "Colours are hex values such as #153D32")
    with session_scope() as s:
        c = xe.company_of(s, org, cid)
        c.branding = dict(c.branding or {}, primary=primary or None, accent=accent or None, letterhead=letterhead[:400])
        xe.log(s, org, c.id, actor, "branding_saved", primary=primary, accent=accent)
    return RedirectResponse(f"/companies/{cid}/people?msg=Branding saved", 303)


# ------------------------------------------------------------------ personnel and CVs
@router.get("/companies/{cid}/people")
def people_page(request: Request, cid: int, msg: str = ""):
    from .main import page
    org, _, _ = who(request)
    with session_scope() as s:
        c = s.get(Company, cid)
        if not c or c.org_id != org:
            raise HTTPException(404, "Company not found")
        ppl = cvmod.people(s, cid)
    return page(request, "people.html", c=c, people=ppl, msg=msg)


@router.get("/api/companies/{cid}/people")
def people_api(request: Request, cid: int):
    org, _, _ = who(request)
    with session_scope() as s:
        c = s.get(Company, cid)
        if not c or c.org_id != org:
            raise HTTPException(404, "Company not found")
        return JSONResponse(cvmod.people(s, cid))


@router.get("/companies/{cid}/people/{eid}/cv.pdf")
def cv_pdf(request: Request, cid: int, eid: int, download: bool = False, review: int = 0):
    org, _, _ = who(request)
    try:
        raw, name = cvmod.render(cid, eid, org, review=bool(review))
        if review:
            name = name.replace(".pdf", "-review.pdf")
    except LookupError as e:
        raise fail(e)
    return Response(raw, media_type="application/pdf", headers={"Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"',
                                                                "Cache-Control": "private, no-store"})


# ------------------------------------------------------------------ Submission Studio: execution mode
def revision_state(org, jid, rid):
    with session_scope() as s:
        r = sub.record(s, jid, org, rid)
        job, company, tender = sub.owned(s, jid, org)
        try:
            current = sub.current_for(r)["fingerprint"]
            problem = None
        except ValueError as e:
            current, problem = None, str(e)
        st = xe.state(s, r, current)
        return dict(r=r, job=job, company=company, tender=tender, problem=problem, approved=bool(sub.approval(s, r)),
                    released=any(e.kind == "final_released" for e in sub.events(s, r)), **st)


@router.get("/jobs/{jid}/submission/{rid}/execution")
def execution_mode(request: Request, jid: int, rid: int, msg: str = "", err: str = ""):
    from .main import page
    org, email, _ = who(request)
    try:
        st = revision_state(org, jid, rid)
    except (LookupError, ValueError) as e:
        raise fail(e)
    mine = next((g for g in st["signatories"] if (g.user_email or "") == (email or "").lower() and g.status == "active"), None)
    return page(request, "execution_mode.html", msg=msg, err=err, me_signatory=mine, methods=xe.METHODS,
                placements_json=json.dumps(st["placements"]), **st)


@router.get("/jobs/{jid}/submission/{rid}/execution/page/{vol}/{n}.png")
def execution_page_png(request: Request, jid: int, rid: int, vol: str, n: int):
    import fitz
    org, _, _ = who(request)
    with session_scope() as s:
        r = sub.record(s, jid, org, rid)
        if not sub.approval(s, r):
            raise HTTPException(409, "Approve the execution copy first")
        meta = r.artifacts.get("execution-" + vol)
        if not meta:
            raise HTTPException(404, "Volume not found")
        raw = sub.read_blob(r, meta)
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        if not 1 <= n <= len(pdf):
            raise HTTPException(404, "Page not found")
        png = pdf[n - 1].get_pixmap(dpi=96).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.post("/jobs/{jid}/submission/{rid}/execution/adjust")
async def adjust(request: Request, jid: int, rid: int):
    org, actor, role = who(request)
    body = await request.json()
    try:
        xe.adjust(jid, org, rid, actor, role, moved=body.get("moved"), removed=body.get("removed"), added=body.get("added"))
    except (PermissionError, LookupError, ValueError) as e:
        raise fail(e)
    return JSONResponse({"ok": True})


@router.post("/jobs/{jid}/submission/{rid}/execution/request")
def request_exec(request: Request, jid: int, rid: int, signatory_id: int = Form(...), note: str = Form("")):
    org, actor, role = who(request)
    try:
        xe.request_execution(jid, org, rid, actor, role, signatory_id, note)
    except (PermissionError, LookupError, ValueError) as e:
        return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?msg=Request sent to the signatory", 303)


@router.post("/jobs/{jid}/submission/{rid}/execution/authorise")
def authorise(request: Request, jid: int, rid: int, signatory_id: int = Form(...), method: str = Form(...), note: str = Form(""), attest: str = Form("")):
    org, actor, _ = who(request)
    try:
        xe.authorise(jid, org, rid, actor, signatory_id, method, note, attest)
    except (PermissionError, LookupError, ValueError) as e:
        return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?msg=Authorised", 303)


@router.post("/jobs/{jid}/submission/{rid}/execution/external")
async def external(request: Request, jid: int, rid: int, key: str = Form(...), file: UploadFile = File(...), note: str = Form("")):
    org, actor, role = who(request)
    raw = await file.read(60 * 1024 * 1024 + 1)
    try:
        xe.record_external(jid, org, rid, actor, role, key, file.filename, raw, note)
    except (PermissionError, LookupError, ValueError) as e:
        return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?msg=Executed document recorded", 303)


@router.post("/jobs/{jid}/submission/{rid}/execution/release")
def release(request: Request, jid: int, rid: int, note: str = Form(""), attest: str = Form("")):
    org, actor, role = who(request)
    if role not in ("owner", "admin"):
        raise HTTPException(403, "An authorised owner or administrator releases the submission")
    if attest != "yes":
        return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?err=Confirm the release", 303)
    try:
        sub.release_signed(jid, org, rid, actor, note)
    except (LookupError, ValueError) as e:
        return RedirectResponse(f"/jobs/{jid}/submission/{rid}/execution?err={str(e)[:300]}", 303)
    return RedirectResponse(f"/jobs/{jid}/submission?rid={rid}", 303)
