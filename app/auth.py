"""Organisations, users and sign-in (ONE STUDIO build 1).

- Passwords: scrypt with a per-user salt.
- Sessions: an HMAC-signed cookie {user id, organisation id, expiry}; the secret comes from STUDIO_SECRET_KEY or is
  generated once and kept in the storage directory.
- Organisation boundary: one middleware resolves which organisation owns any company, tender, job, fact or task named
  in the URL and answers 404 to everyone else. Every route under those prefixes is covered, including future ones.
- First run: STUDIO_OWNER_EMAIL / STUDIO_OWNER_PASSWORD create the owner and organisation; without them, /setup asks
  once (only while no user exists).
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse

from .config import settings
from .db import session_scope
from .models import Company, CompanyFact, Job, Membership, Organisation, Task, Tender, User

COOKIE = "studio_session"
SESSION_SECONDS = 12 * 3600
OPEN = re.compile(r"^/($|favicon\.ico$|login|logout|setup|health|api/version|static/|invite/|api/v2/(signup|login|session)$)")
ROLES = ("owner", "admin", "member", "viewer")


def _secret() -> bytes:
    if os.getenv("STUDIO_SECRET_KEY"):
        return os.environ["STUDIO_SECRET_KEY"].encode()
    path = os.path.join(settings.storage_dir, ".session-secret")
    os.makedirs(settings.storage_dir, exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        os.chmod(path, 0o600)
    return open(path).read().strip().encode()


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def make_session(user_id: int, org_id: int) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"u": user_id, "o": org_id, "e": int(time.time()) + SESSION_SECONDS}).encode()).decode()
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest(), sig):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body.encode()))
    except Exception:
        return None
    return data if data.get("e", 0) > time.time() else None


def create_owner(email: str, password: str, name: str, org_name: str) -> tuple[int, int]:
    with session_scope() as s:
        org = Organisation(name=org_name or "My organisation")
        s.add(org)
        s.flush()
        u = User(email=email.strip().lower(), name=name or email, password_hash=hash_password(password))
        s.add(u)
        s.flush()
        s.add(Membership(org_id=org.id, user_id=u.id, role="owner"))
        return u.id, org.id


def bootstrap_owner() -> None:
    """First run without the setup page: create the owner from the environment."""
    email, pw = os.getenv("STUDIO_OWNER_EMAIL"), os.getenv("STUDIO_OWNER_PASSWORD")
    if not email or not pw:
        return
    with session_scope() as s:
        if s.query(User).count():
            return
    create_owner(email, pw, os.getenv("STUDIO_OWNER_NAME", "Workspace owner"), os.getenv("STUDIO_ORG_NAME", "My organisation"))


def users_exist() -> bool:
    with session_scope() as s:
        return s.query(User).count() > 0


def authenticate(email: str, password: str) -> tuple[int, int] | None:
    with session_scope() as s:
        u = s.query(User).filter_by(email=email.strip().lower()).first()
        if not u or not check_password(password, u.password_hash):
            return None
        m = s.query(Membership).filter_by(user_id=u.id).order_by(Membership.id).first()
        return (u.id, m.org_id) if m else None


# ------------------------------------------------------------------ organisation boundary

_OWNED = [
    (re.compile(r"^/(?:api/)?companies/(\d+)"), "company"), (re.compile(r"^/tenders/(\d+)"), "tender"),
    (re.compile(r"^/(?:api/)?jobs/(\d+)"), "job"), (re.compile(r"^/facts/(\d+)"), "fact"), (re.compile(r"^/tasks/(\d+)"), "task"),
    (re.compile(r"^/rate-books/(\d+)"), "rate_book"), (re.compile(r"^/documents/(\d+)"), "document"),
    (re.compile(r"^/api/v2/projects/(\d+)"), "project"), (re.compile(r"^/opportunities/(\d+)"), "tender"),
]


def owner_org(s, kind: str, oid: int) -> int | None:
    """Which organisation owns this record (None: not found)."""
    if kind == "company":
        c = s.get(Company, oid)
        return c.org_id if c else None
    if kind == "tender":
        t = s.get(Tender, oid)
        return t.org_id if t else None
    if kind == "job":
        j = s.get(Job, oid)
        return owner_org(s, "company", j.company_id) if j else None
    if kind == "fact":
        f = s.get(CompanyFact, oid)
        return owner_org(s, "company", f.company_id) if f else None
    if kind == "document":
        from .models import Document
        d = s.get(Document, oid)
        if not d:
            return None
        return owner_org(s, "company" if d.owner_type in ("company", "company_section") else "tender", d.owner_id)
    if kind == "rate_book":
        from .models import RateBook
        rb = s.get(RateBook, oid)
        return rb.org_id if rb else None
    if kind == "project":
        from .models import Project
        p = s.get(Project, oid)
        return p.org_id if p else None
    if kind == "task":
        t = s.get(Task, oid)
        if not t:
            return None
        if t.job_id:
            return owner_org(s, "job", t.job_id)
        p = t.payload or {}
        if p.get("company_id"):
            return owner_org(s, "company", p["company_id"])
        if p.get("tender_id"):
            return owner_org(s, "tender", p["tender_id"])
    return None


def scope_allows(s, scope: dict, kind: str, oid: int) -> bool:
    """Build 7: a member limited to assigned companies and bids (Membership.scope) reaches only those records and the
    documents, facts, tasks and tenders under them. Enforced here, server-side, for every route."""
    if not scope or not (scope.get("companies") or scope.get("jobs")):
        return True
    from .models import Document, Project
    companies = set(scope.get("companies") or [])
    jobs = [s.get(Job, j) for j in scope.get("jobs") or []]
    jobs = [j for j in jobs if j]
    job_companies = {j.company_id for j in jobs}
    job_tenders = {j.tender_id for j in jobs}
    if kind == "company":
        return oid in companies or oid in job_companies
    if kind == "job":
        j = s.get(Job, oid)
        return bool(j) and (oid in {x.id for x in jobs} or j.company_id in companies)
    if kind == "tender":
        if oid in job_tenders:
            return True
        return s.query(Job).filter(Job.tender_id == oid, Job.company_id.in_(companies or [0])).first() is not None
    if kind == "fact":
        f = s.get(CompanyFact, oid)
        return bool(f) and scope_allows(s, scope, "company", f.company_id)
    if kind == "document":
        d = s.get(Document, oid)
        if not d:
            return False
        if d.owner_type in ("company", "company_section"):
            return scope_allows(s, scope, "company", d.owner_id)
        return scope_allows(s, scope, "tender", d.owner_id)
    if kind == "project":
        p = s.get(Project, oid)
        return bool(p) and (scope_allows(s, scope, "job", p.job_id) if p.job_id else scope_allows(s, scope, "company", p.company_id))
    if kind == "task":
        t = s.get(Task, oid)
        if not t:
            return False
        if t.job_id:
            return scope_allows(s, scope, "job", t.job_id)
        pl = t.payload or {}
        if pl.get("company_id"):
            return scope_allows(s, scope, "company", pl["company_id"])
        if pl.get("tender_id"):
            return scope_allows(s, scope, "tender", pl["tender_id"])
        return False
    return True


async def guard(request: Request, call_next):
    path = request.url.path
    if OPEN.match(path):
        return await call_next(request)
    sess = read_session(request.cookies.get(COOKIE))
    if not sess:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Sign in required"}, status_code=401)
        if not users_exist():
            return RedirectResponse("/setup", status_code=303)
        return RedirectResponse("/login?next=" + path, status_code=303)
    with session_scope() as s:
        u = s.get(User, sess["u"])
        m = s.query(Membership).filter_by(user_id=sess["u"], org_id=sess["o"]).first()
        if not u or not m:
            return RedirectResponse("/login", status_code=303)
        request.state.user_id, request.state.org_id, request.state.role = u.id, m.org_id, m.role
        request.state.scope = (m.scope or {}) if m.role not in ("owner", "admin") else {}
        request.state.user_name, request.state.user_email = u.name, u.email
        request.state.org_name = s.get(Organisation, m.org_id).name
        for rx, kind in _OWNED:
            mm = rx.match(path)
            if mm and owner_org(s, kind, int(mm.group(1))) != m.org_id:
                # another organisation's record — or none: the same answer, so existence is not revealed
                return JSONResponse({"detail": "Not found"}, status_code=404)
            if mm and request.state.scope and not scope_allows(s, request.state.scope, kind, int(mm.group(1))):
                # outside the member's assigned companies and bids: the same answer as a record that does not exist
                return JSONResponse({"detail": "Not found"}, status_code=404)
    if request.method == "POST" and m.role == "viewer" and not path.startswith(("/logout",)):
        return JSONResponse({"detail": "Viewers cannot change data"}, status_code=403)
    return await call_next(request)
