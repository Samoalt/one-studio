"""Build 7 — Settings: document templates (styles, company identity, live previews) and Organisation & team
(members, roles, titles, company and tender access, invitations with secure activation, revocation, audit)."""
import hashlib
import io
import re
import secrets
from datetime import datetime, timedelta, timezone

import pymupdf as fitz
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import auth, office
from .db import session_scope
from .models import AuditLog, Company, CompanyFact, Invitation, Job, Membership, Organisation, Tender, User

router = APIRouter()
TITLES = ["Organisation owner", "Administrator", "Tender preparer", "Reviewer", "Viewer", "External reviewer"]
ROLE_FOR = {"Organisation owner": "owner", "Administrator": "admin", "Tender preparer": "member", "Reviewer": "member", "Viewer": "viewer",
            "External reviewer": "viewer"}


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


def actor(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


def admin_only(request):
    if request.state.role not in ("owner", "admin"):
        raise HTTPException(403, "Only the organisation owner or an administrator manages this")


# ------------------------------------------------------------------ document templates

PREVIEWS = [("cover", "Submission cover"), ("letter", "Letterhead and covering letter"), ("glance", "Tender at a glance"),
            ("divider", "Section divider"), ("cv", "Company-standard CV"), ("profile", "Company profile"), ("projects", "Project experience sheet"),
            ("technical", "Technical proposal cover")]


@router.get("/templates")
def templates_page(request: Request, company: int = 0, msg: str = ""):
    from . import submission as sub
    org = request.state.org_id
    with session_scope() as s:
        cs = s.query(Company).filter(Company.id.in_(office.company_ids(s, org, office.scope_of(request), include_archived=False) or [0])).order_by(Company.name).all()
        c = next((x for x in cs if x.id == company), cs[0] if cs else None)
        st = (s.get(Organisation, org).settings or {})
        from .company_routes import logo_of
        return render(request, "office/templates.html", companies=cs, c=c, themes=sub.THEMES, theme=st.get("doc_theme", "forest"),
                      tpl_version=st.get("doc_template_version", 1), previews=PREVIEWS, logo=logo_of(s, c) if c else None, msg=msg)


@router.post("/templates/theme")
def set_theme(request: Request, theme: str = Form(...), company: int = Form(0)):
    from . import submission as sub
    admin_only(request)
    if theme not in sub.THEMES:
        raise HTTPException(422)
    with session_scope() as s:
        o = s.get(Organisation, request.state.org_id)
        st = dict(o.settings or {})
        if st.get("doc_theme") != theme:
            st["doc_theme"], st["doc_template_version"] = theme, int(st.get("doc_template_version", 1)) + 1
            o.settings = st
            office.audit(s, o.id, actor(request), "template_theme", theme=theme, version=st["doc_template_version"])
    return RedirectResponse(f"/templates?company={company}&msg=Default+style+saved+—+new+documents+use+it;+earlier+documents+keep+theirs", status_code=303)


@router.post("/templates/branding/{cid}")
def set_branding(request: Request, cid: int, primary: str = Form(""), accent: str = Form(""), letterhead: str = Form(""), tagline: str = Form("")):
    admin_only(request)
    for v in (primary, accent):
        if v and not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise HTTPException(422, "Colours are hex values such as #153D32")
    with session_scope() as s:
        c = s.get(Company, cid)
        if not c or c.org_id != request.state.org_id:
            raise HTTPException(404)
        c.branding = dict(c.branding or {}, primary=primary or None, accent=accent or None, letterhead=letterhead[:400], tagline=tagline[:120],
                          version=int((c.branding or {}).get("version", 1)) + 1)
        office.audit(s, request.state.org_id, actor(request), "company_branding", company_id=cid)
    return RedirectResponse(f"/templates?company={cid}&msg=Company+identity+saved", status_code=303)


def _sample(s, c: Company | None, long: bool) -> tuple[dict, dict]:
    name = c.name if c else "Your Company Limited"
    facts = {}
    if c:
        for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, entity_type="company").all():
            facts.setdefault(f.attribute, f.value)
    addr = [v for k, v in facts.items() if "address" in k][:2] or ["Physical address as recorded"]
    contacts = [v for k, v in facts.items() if re.search(r"phone|tel|email|mobile", k)][:2]
    title = ("Proposed construction, completion and commissioning of the modern market complex with 1,000 stalls, service building, "
             "mechanical and electrical installations and external works (representative long title)") if long else "Proposed construction of a modern market (representative)"
    data = dict(company=name, tender=title, reference="REF/0000/2026-27", closing="Closing date as in the tender")
    fm = dict(entity_lines=["The Accounting Officer", "Procuring Entity (representative)"], company_address=addr, company_contacts=contacts,
              closing="Closing date as in the tender", validity="the period stated in the tender", security_line="the amount required by the tender",
              signatory=dict(name="Authorised representative", position="Director"), company_tagline=(c.branding or {}).get("tagline") if c else None,
              tiles=[("Volumes", 1), ("Pages", 284 if long else 48), ("Sections", 7)])
    return data, fm


@router.get("/templates/preview/{kind}.pdf")
def preview(request: Request, kind: str, company: int = 0, theme: str = "", long: int = 0):
    from . import document_design as dd
    from . import submission as sub
    if kind not in dict(PREVIEWS):
        raise HTTPException(404)
    org = request.state.org_id
    with session_scope() as s:
        c = s.get(Company, company) if company else None
        if c and c.org_id != org:
            raise HTTPException(404)
        st = s.get(Organisation, org).settings or {}
        th = theme if theme in sub.THEMES else st.get("doc_theme", "forest")
        from . import cv as cvmod
        brand = cvmod.branding(s, c) if c else {}
        br = dd.brand_from(th, sub.THEMES, dict(primary=(c.branding or {}).get("primary") if c else None, accent=(c.branding or {}).get("accent") if c else None, logo=brand.get("logo")))
        data, fm = _sample(s, c, bool(long))
        if kind == "cv":
            from . import kgraph
            people = [e for e in kgraph.entities(s, c.id, "person") if cvmod.is_person_name(e.name)] if c else []
            pid = people[0].id if people else None
        projects = []
        if kind in ("projects", "profile") and c:
            for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, entity_type="project").all():
                projects.append((f.entity_name, f.attribute.replace("_", " "), f.value))
        facts = [(f.attribute.replace("_", " "), f.value) for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None, entity_type="company").all()][:24] if c else []
    if kind == "cv":
        if not pid:
            raise HTTPException(404, "This company has no people on record yet — upload CVs to preview the standard CV")
        raw, _ = cvmod.render(c.id, pid, org)
        return Response(raw, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="cv-preview.pdf"'})
    pdf = fitz.open()
    if kind == "cover":
        dd.cover(pdf, data, fm, br, 1, 1, "draft", 284 if long else 48)
    elif kind == "letter":
        dd.covering_letter(pdf, data, fm, br, "draft", fot_page=17)
    elif kind == "glance":
        rows = [("Tender price", "As stated in the Form of Tender, page 17"), ("Tender validity", "As stated in the tender"),
                ("Tender security", "As required by the tender"), ("Time for completion", "52 weeks against a programme of 63 working days"),
                ("Signatory", "Authorised representative, Director"), ("Bidding as", "Sole bidder"), ("Addenda", "None received")]
        if long:
            rows += [(f"Further commitment {i}", "A longer statement that wraps across lines to check spacing, alignment and page breaks " * 2) for i in range(1, 6)]
        dd.glance(pdf, data, fm, br, rows)
    elif kind == "divider":
        items = [(f"MR{i}", f"Mandatory requirement {i}" + (" with a long description that must wrap neatly on two lines" if long else ""), 8 + i * 2) for i in range(1, 22 if long else 8)]
        dd.divider(pdf, 1, "Mandatory requirements", items, br)
    else:
        title = {"profile": "Company profile", "projects": "Project experience", "technical": "Technical proposal"}[kind]
        p = pdf.new_page(width=dd.W, height=dd.H)
        dd.letterhead(p, data, fm, br)
        dd.put(p, 56, 140, title.upper(), 8, br["dark"], True)
        y = dd.para(p, 56, 160, data["company"] if kind != "technical" else data["tender"], dd.W - 112, 20, dd.INK, True) + 14
        rows = facts if kind == "profile" else (projects if kind == "projects" else [("Method statement", "Editable sections of the technical proposal"), ("Programme", "Gantt and critical path from the scheduling engine"), ("Resources", "Personnel and equipment allocations"), ("Plans", "Quality, health and safety, environmental")])
        if not rows:
            rows = [("Nothing on record yet", "Upload documents to the company; this sheet reads the company's records and never invents content.")]
        for r in rows[:30]:
            label, value = (r[0], r[-1]) if len(r) == 2 else (r[0], f"{r[1]}: {r[2]}")
            y = dd.para(p, 56, y, str(label)[:80], dd.W - 112, 10.5, br["dark"], True) + 2
            y = dd.para(p, 56, y, str(value)[:600], dd.W - 112, 10, dd.INK) + 10
            if y > dd.H - 90:
                p = pdf.new_page(width=dd.W, height=dd.H)
                dd.letterhead(p, data, fm, br)
                y = 130
    raw = pdf.tobytes()
    return Response(raw, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{kind}-preview.pdf"', "Cache-Control": "no-store"})


# ------------------------------------------------------------------ organisation & team

@router.get("/organisation")
def organisation(request: Request, tab: str = "team", msg: str = "", link: str = ""):
    org = request.state.org_id
    with session_scope() as s:
        o = s.get(Organisation, org)
        members = office.members(s, org)
        companies = s.query(Company).filter_by(org_id=org).order_by(Company.name).all()
        jobs = [(j, s.get(Tender, j.tender_id), s.get(Company, j.company_id)) for j in s.query(Job).filter(Job.company_id.in_([c.id for c in companies] or [0])).order_by(Job.id.desc()).all()]
        invites = s.query(Invitation).filter_by(org_id=org).order_by(Invitation.id.desc()).limit(30).all()
        audit = s.query(AuditLog).filter_by(org_id=org).order_by(AuditLog.id.desc()).limit(100).all()
        from .models import Signatory
        signatories = s.query(Signatory).filter(Signatory.company_id.in_([c.id for c in companies] or [0]), Signatory.status == "active").all()
        return render(request, "office/organisation.html", o=o, members=members, companies=companies, jobs=jobs, invites=invites, audit=audit,
                      tab=tab, msg=msg, link=link, titles=TITLES, roles=auth.ROLES, signatories=signatories, cmap={c.id: c.name for c in companies},
                      now=datetime.now(timezone.utc))


@router.post("/organisation/details")
def org_details(request: Request, name: str = Form(...), back: str = Form("")):
    admin_only(request)
    with session_scope() as s:
        o = s.get(Organisation, request.state.org_id)
        if name.strip():
            office.audit(s, o.id, actor(request), "organisation_renamed", before=o.name, after=name.strip()[:300])
            o.name = name.strip()[:300]
    if back in ("/office",):
        return RedirectResponse(back, status_code=303)
    return RedirectResponse("/organisation?tab=details&msg=Saved", status_code=303)


def _scope_from(form) -> dict:
    cs = [int(x) for x in form.getlist("companies") if str(x).isdigit()]
    js = [int(x) for x in form.getlist("jobs") if str(x).isdigit()]
    return {"companies": cs, "jobs": js} if (cs or js) else {}


@router.post("/organisation/invite")
async def invite(request: Request):
    admin_only(request)
    form = await request.form()
    email = str(form.get("email", "")).strip().lower()
    title = str(form.get("title", "Tender preparer"))
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or title not in ROLE_FOR:
        raise HTTPException(422, "Give a valid e-mail and access level")
    role = ROLE_FOR[title]
    if role == "owner" and request.state.role != "owner":
        raise HTTPException(403, "Only the owner can invite another owner")
    scope = _scope_from(form)
    if title == "External reviewer" and not scope:
        raise HTTPException(422, "Assign an external reviewer to the specific company or tender they review")
    token = secrets.token_urlsafe(24)
    with session_scope() as s:
        s.add(Invitation(org_id=request.state.org_id, email=email, role=role, title=title, scope=scope,
                         token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                         created_by=actor(request)))
        office.audit(s, request.state.org_id, actor(request), "invitation_created", email=email, title=title, scope=scope)
    link = f"{request.base_url}invite/{token}"
    return RedirectResponse("/organisation?tab=invitations&msg=Invitation+created+—+send+this+one-time+link+to+" + email + "&link=" + link, status_code=303)


@router.post("/organisation/invitations/{iid}/revoke")
def revoke_invite(request: Request, iid: int):
    admin_only(request)
    with session_scope() as s:
        i = s.get(Invitation, iid)
        if not i or i.org_id != request.state.org_id:
            raise HTTPException(404)
        i.revoked_at = datetime.now(timezone.utc)
        office.audit(s, i.org_id, actor(request), "invitation_revoked", email=i.email)
    return RedirectResponse("/organisation?tab=invitations&msg=Revoked", status_code=303)


def _invitation(s, token: str) -> Invitation | None:
    i = s.query(Invitation).filter_by(token_hash=hashlib.sha256(token.encode()).hexdigest()).first()
    if not i or i.revoked_at or i.accepted_at:
        return None
    exp = i.expires_at if i.expires_at.tzinfo else i.expires_at.replace(tzinfo=timezone.utc)
    return i if exp > datetime.now(timezone.utc) else None


@router.get("/invite/{token}")
def invite_page(request: Request, token: str):
    with session_scope() as s:
        i = _invitation(s, token)
        org = s.get(Organisation, i.org_id).name if i else None
        email = i.email if i else None
        exists = bool(i and s.query(User).filter_by(email=i.email).first())
    body = ("<h1>Invitation not valid</h1><p>This invitation has expired, was revoked, or was already used. Ask your administrator for a new one.</p>" if not org else
            f"""<h1>Join {org}</h1><p class="muted">You were invited as <b>{email}</b>.</p>
            <form method="post" class="auth" style="display:flex;flex-direction:column;gap:10px">
            {'' if exists else '<label>Your name<input type="text" name="name" required></label>'}
            <label>{'Your password' if exists else 'Choose a password (at least 10 characters)'}<input type="password" name="password" minlength="10" required></label>
            <button>{'Sign in and join' if exists else 'Activate account'}</button></form>""")
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>Invitation · AutoBonds Studio</title><link rel="icon" type="image/png" href="/static/studio/favicon-32.png"><link rel="stylesheet" href="/static/design/tokens.css">
      <link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/office.css"></head><body><main class="bare"><div class="card" style="width:420px;padding:28px">
      <img src="/static/studio/logo.png" style="height:24px;margin-bottom:16px" alt="AutoBonds">{body}</div></main></body></html>""")


@router.post("/invite/{token}")
def invite_accept(request: Request, token: str, password: str = Form(...), name: str = Form("")):
    with session_scope() as s:
        i = _invitation(s, token)
        if not i:
            raise HTTPException(410, "This invitation is no longer valid")
        u = s.query(User).filter_by(email=i.email).first()
        if u:
            if not auth.check_password(password, u.password_hash):
                raise HTTPException(403, "Wrong password for this account")
        else:
            if len(password) < 10:
                raise HTTPException(422, "Use at least 10 characters")
            u = User(email=i.email, name=name.strip() or i.email, password_hash=auth.hash_password(password))
            s.add(u)
            s.flush()
        m = s.query(Membership).filter_by(org_id=i.org_id, user_id=u.id).first()
        if not m:
            m = Membership(org_id=i.org_id, user_id=u.id, role=i.role, scope=i.scope or {}, title=i.title)
            s.add(m)
        i.accepted_at = datetime.now(timezone.utc)
        office.audit(s, i.org_id, i.email, "invitation_accepted", email=i.email, title=i.title)
        uid, oid = u.id, i.org_id
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(auth.COOKIE, auth.make_session(uid, oid), httponly=True, samesite="lax", max_age=auth.SESSION_SECONDS)
    return resp


@router.post("/organisation/members/{mid}")
async def update_member(request: Request, mid: int):
    admin_only(request)
    form = await request.form()
    with session_scope() as s:
        m = s.get(Membership, mid)
        if not m or m.org_id != request.state.org_id:
            raise HTTPException(404)
        if form.get("remove") == "1":
            if m.user_id == request.state.user_id:
                raise HTTPException(422, "You cannot remove yourself")
            if m.role == "owner" and s.query(Membership).filter_by(org_id=m.org_id, role="owner").count() < 2:
                raise HTTPException(422, "The organisation needs an owner")
            u = s.get(User, m.user_id)
            office.audit(s, m.org_id, actor(request), "access_revoked", email=u.email if u else None)
            s.delete(m)
            return RedirectResponse("/organisation?msg=Access+removed+—+effective+on+their+next+request", status_code=303)
        title = str(form.get("title") or m.title or "")
        if title in ROLE_FOR:
            role = ROLE_FOR[title]
            if (role == "owner" or m.role == "owner") and request.state.role != "owner":
                raise HTTPException(403, "Only an owner changes ownership")
            m.title, m.role = title, role
        m.scope = _scope_from(form)
        u = s.get(User, m.user_id)
        office.audit(s, m.org_id, actor(request), "access_changed", email=u.email if u else None, title=m.title, scope=m.scope)
    return RedirectResponse("/organisation?msg=Access+updated", status_code=303)


@router.post("/organisation/profile")
def my_profile(request: Request, name: str = Form(...)):
    with session_scope() as s:
        u = s.get(User, request.state.user_id)
        u.name = name.strip()[:300] or u.name
    return RedirectResponse("/organisation?tab=profile&msg=Saved", status_code=303)
