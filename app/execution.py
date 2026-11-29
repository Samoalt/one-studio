"""Build 6 — execution identity and execution mode.

Company level: stamps, seals, signature specimens, initials, powers of attorney and board resolutions, and the
authorised representatives (signatories) of each legal company. Stored by hash, outside the web root, versioned,
never served raw: Studio shows a watermarked specimen. Every upload, replacement, view and use is logged.

Tender level: what the tender requires of execution (sign, stamp, initial every page, witness, commissioner for oaths,
certified copies, power of attorney, wet-ink only, electronic permitted), read from the tender's own words, and where
on the composed execution copy each signature, stamp, initial and witness goes, found on the pages themselves.

The rules that do not bend:
  * Preparation and authorisation are separate. AutoCompile and preparers place; only the signatory authorises.
  * Nothing stored is ever applied because it is stored. Use needs an authorisation by that signatory, for this
    revision, these placements and these asset versions.
  * Authorisation binds to the examiner fingerprint (prices, declarations, forms, evidence), the execution archive hash
    and the placement digest. Any material change makes it lapse: it is reported as invalidated, never re-used.
  * A signature image is not a digital signature. Applied images are labelled as images; a cryptographically verifiable
    signature is outside Studio and stays the signatory's own act.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path

import fitz

from .config import settings
from .db import session_scope
from .models import Company, ExecutionAsset, ExecutionLog, Signatory, SubmissionEvent, Document

KINDS = {
    "stamp": ("Company stamp", ("image/png", "image/jpeg")),
    "seal": ("Company seal", ("image/png", "image/jpeg")),
    "signature": ("Signature specimen", ("image/png", "image/jpeg")),
    "initials": ("Initials specimen", ("image/png", "image/jpeg")),
    "power_of_attorney": ("Power of attorney", ("application/pdf", "image/png", "image/jpeg")),
    "board_resolution": ("Board resolution", ("application/pdf", "image/png", "image/jpeg")),
    "logo": ("Company logo", ("image/png", "image/jpeg")),
}
PERSONAL = ("signature", "initials")  # belong to a signatory, not to the company at large
METHODS = {
    "electronic_image": "Apply signature images through Studio",
    "print_sign": "Print and sign by hand",
    "request": "Send to an authorised representative",
}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def digest(x) -> str:
    return sha(json.dumps(x, sort_keys=True, default=str, separators=(",", ":")).encode())


def log(s, org, company_id, actor, action, *, job_id=None, revision_id=None, asset_id=None, **detail):
    s.add(ExecutionLog(org_id=org, company_id=company_id, job_id=job_id, revision_id=revision_id, asset_id=asset_id,
                       actor=(actor or "")[:300], action=action[:40], detail=detail))


# ------------------------------------------------------------------ storage
def _root(org: int, company_id: int) -> Path:
    return Path(settings.storage_dir) / "execution" / str(int(org)) / str(int(company_id))


def _sniff(raw: bytes) -> str | None:
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:5] == b"%PDF-":
        return "application/pdf"
    return None


def _store(org, company_id, raw) -> str:
    root = _root(org, company_id)
    root.mkdir(parents=True, exist_ok=True)
    h = sha(raw)
    target = root / h
    if not target.exists():
        fd, tmp = tempfile.mkstemp(dir=root, prefix=".w-")
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    return h


def _load(a: ExecutionAsset) -> bytes:
    raw = (_root(a.org_id, a.company_id) / a.sha256).read_bytes()
    if sha(raw) != a.sha256 or len(raw) != a.bytes:
        raise ValueError(f"{KINDS[a.kind][0]} (version {a.version}) is corrupted or was replaced on disk")
    return raw


def company_of(s, org, company_id) -> Company:
    c = s.get(Company, int(company_id))
    if not c or c.org_id != org:
        raise LookupError("Company not found in this organisation")
    return c


def _admin(role):
    if role not in ("owner", "admin"):
        raise PermissionError("Only a company administrator (owner or administrator) manages execution assets and signatories")


# ------------------------------------------------------------------ signatories
def save_signatory(org, company_id, actor, role, *, name, position, authority="tender_signing", limits="",
                   user_email="", valid_until="", basis_asset_id=None, signatory_id=None) -> int:
    _admin(role)
    name, position = (name or "").strip(), (position or "").strip()
    if len(name) < 3 or len(position) < 2:
        raise ValueError("A signatory needs a full name and a position")
    if authority not in ("tender_signing", "limited", "none"):
        raise ValueError("Unknown authority")
    if valid_until and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valid_until):
        raise ValueError("Authority expiry must be a date (YYYY-MM-DD)")
    with session_scope() as s:
        company_of(s, org, company_id)
        if basis_asset_id:
            b = s.get(ExecutionAsset, int(basis_asset_id))
            if not b or b.company_id != int(company_id) or b.kind not in ("power_of_attorney", "board_resolution"):
                raise ValueError("The basis of authority must be this company's power of attorney or board resolution")
        if signatory_id:
            g = s.get(Signatory, int(signatory_id))
            if not g or g.company_id != int(company_id) or g.org_id != org:
                raise LookupError("Signatory not found")
            before = dict(name=g.name, position=g.position, authority=g.authority, user_email=g.user_email, valid_until=g.valid_until)
        else:
            g = Signatory(org_id=org, company_id=int(company_id), created_by=actor[:300])
            s.add(g)
            before = None
        g.name, g.position, g.authority, g.limits = name[:300], position[:200], authority, (limits or "")[:2000]
        g.user_email = (user_email or "").strip().lower()[:300] or None
        g.valid_until = valid_until or None
        g.basis_asset_id = int(basis_asset_id) if basis_asset_id else None
        g.status = "active"
        s.flush()
        log(s, org, int(company_id), actor, "signatory_saved", signatory=g.id, before=before,
            after=dict(name=g.name, position=g.position, authority=g.authority, user_email=g.user_email, valid_until=g.valid_until))
        return g.id


def withdraw_signatory(org, company_id, actor, role, signatory_id):
    _admin(role)
    with session_scope() as s:
        g = s.get(Signatory, int(signatory_id))
        if not g or g.company_id != int(company_id) or g.org_id != org:
            raise LookupError("Signatory not found")
        g.status = "withdrawn"
        for a in s.query(ExecutionAsset).filter_by(company_id=g.company_id, signatory_id=g.id, status="active"):
            a.status = "retired"
        log(s, org, g.company_id, actor, "signatory_withdrawn", signatory=g.id)


def authority_problems(s, g: Signatory, today: str | None = None) -> list[str]:
    today = today or date.today().isoformat()
    out = []
    if g.status != "active":
        out.append(f"{g.name} has been withdrawn as a signatory")
    if g.authority != "tender_signing":
        out.append(f"{g.name} has no tender signing authority" + (f" ({g.limits})" if g.limits else ""))
    if g.valid_until and g.valid_until < today:
        out.append(f"{g.name}'s authority expired on {g.valid_until}")
    if not g.user_email:
        out.append(f"{g.name} is not linked to a Studio user, so nobody can authorise their signature")
    return out


# ------------------------------------------------------------------ assets
def upload_asset(org, company_id, actor, role, kind, filename, raw, *, signatory_id=None, label="") -> int:
    _admin(role)
    if kind not in KINDS:
        raise ValueError("Unknown execution asset")
    if not raw or len(raw) > 15 * 1024 * 1024:
        raise ValueError("The file is empty or larger than 15 MB")
    mime = _sniff(raw)
    if mime not in KINDS[kind][1]:
        raise ValueError(f"{KINDS[kind][0]}: upload " + " or ".join(m.split('/')[1].upper() for m in KINDS[kind][1]))
    if mime.startswith("image/"):
        try:
            with fitz.open(stream=raw, filetype=mime.split("/")[1]) as d:
                if not len(d):
                    raise ValueError
        except Exception as e:  # noqa: BLE001
            raise ValueError("The image could not be read") from e
    with session_scope() as s:
        company_of(s, org, company_id)
        if kind in PERSONAL:
            g = s.get(Signatory, int(signatory_id or 0))
            if not g or g.company_id != int(company_id) or g.status != "active":
                raise ValueError("A signature or initials specimen belongs to an active signatory of this company")
        else:
            signatory_id = None
        h = _store(org, company_id, raw)
        prev = s.query(ExecutionAsset).filter_by(company_id=int(company_id), kind=kind, signatory_id=signatory_id).order_by(ExecutionAsset.version.desc()).first()
        for a in s.query(ExecutionAsset).filter_by(company_id=int(company_id), kind=kind, signatory_id=signatory_id, status="active"):
            a.status = "retired"
        a = ExecutionAsset(org_id=org, company_id=int(company_id), kind=kind, signatory_id=signatory_id, label=(label or KINDS[kind][0])[:300],
                           filename=os.path.basename(filename or kind)[:300], mime=mime, sha256=h, bytes=len(raw),
                           version=(prev.version + 1) if prev else 1, uploaded_by=actor[:300])
        s.add(a)
        s.flush()
        log(s, org, int(company_id), actor, "asset_replaced" if prev else "asset_uploaded", asset_id=a.id, kind=kind,
            version=a.version, sha256=h, signatory=signatory_id)
        if kind == "logo":
            c = s.get(Company, int(company_id))
            c.branding = dict(c.branding or {}, logo_asset=a.id)
        return a.id


def assets(s, org, company_id, *, all_versions=False):
    q = s.query(ExecutionAsset).filter_by(org_id=org, company_id=int(company_id))
    if not all_versions:
        q = q.filter_by(status="active")
    return q.order_by(ExecutionAsset.kind, ExecutionAsset.version.desc()).all()


def specimen_png(org, company_id, asset_id, actor) -> bytes:
    """What people see: the asset at preview size behind a SPECIMEN watermark. The clean file never leaves Studio
    except inside an authorised execution copy."""
    with session_scope() as s:
        a = s.get(ExecutionAsset, int(asset_id))
        if not a or a.org_id != org or a.company_id != int(company_id):
            raise LookupError("Asset not found")
        raw = _load(a)
        log(s, org, a.company_id, actor, "asset_viewed", asset_id=a.id)
        kind, mime = a.kind, a.mime
    with fitz.open() as out:
        page = out.new_page(width=360, height=200)
        if mime == "application/pdf":
            with fitz.open(stream=raw, filetype="pdf") as src:
                page.show_pdf_page(fitz.Rect(10, 10, 350, 190), src, 0)
        else:
            page.insert_image(fitz.Rect(20, 20, 340, 180), stream=raw, keep_proportion=True)
        for i in range(-2, 4):
            page.insert_text((i * 120, 200 - i * 10), "SPECIMEN · NOT FOR USE", fontsize=15, color=(.75, .15, .1),
                             fill_opacity=.35, rotate=0, morph=(fitz.Point(180, 100), fitz.Matrix(-20)))
        return page.get_pixmap(dpi=110).tobytes("png")


# ------------------------------------------------------------------ tender requirements
TENDER_RULES = [
    ("initial_every_page", "Initial every page", r"initial(l?ed|l?ing)?\s+(on\s+)?(each|every|all)\s+(page|sheet)s?|(each|every|all)\s+(page|sheet)s?[^.]{0,60}\binitial"),
    ("witness", "Witness signature", r"\bin\s+the\s+presence\s+of\b|\bwitness(ed)?\s+by\b|signature\s+of\s+(a\s+)?witness"),
    ("commissioner", "Commissioner for Oaths", r"commissioner\s+for\s+oaths|sworn\s+(before|at)\b|notary\s+public"),
    ("certified_copy", "Certified true copies", r"certified\s+(true\s+)?cop(y|ies)"),
    ("power_of_attorney", "Power of attorney", r"power\s+of\s+attorney|written\s+confirmation\s+of\s+authori[sz]ation|authori[sz]ation\s+to\s+sign"),
    ("wet_signature", "Original handwritten signature", r"original\s+(hand\s*written|wet|ink)\s+signature|signed\s+in\s+(blue\s+|black\s+)?ink|manually\s+signed|hand\s*written\s+signature"),
    ("electronic_permitted", "Electronic signature permitted", r"electronic(ally)?\s+sign(ed|ature)s?\s+(is|are|shall\s+be|will\s+be)\s+(accepted|permitted|allowed)|e-signatures?\s+(is|are)\s+(accepted|permitted)"),
    ("stamp", "Company stamp", r"\b(signed\s+and\s+stamped|stamp(ed)?\s+(with|by)\s+the\s+(official|company)|official\s+(rubber\s+)?stamp|company\s+(stamp|seal))\b"),
]


def tender_requirements(s, tender_id) -> list[dict]:
    """The tender's own execution instructions, each with the page it is read from."""
    found = {}
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id):
        for n, text in enumerate(d.pages or [], 1):
            flat = re.sub(r"\s+", " ", text or "")
            for key, label, rx in TENDER_RULES:
                if key in found:
                    found[key]["pages"] = (found[key]["pages"] + [f"{d.id}:{n}"])[:12]
                    continue
                m = re.search(rx, flat, re.I)
                if m:
                    a, b = max(0, m.start() - 90), min(len(flat), m.end() + 110)
                    found[key] = dict(key=key, label=label, excerpt=flat[a:b].strip(), document_id=d.id, page=n, pages=[f"{d.id}:{n}"])
    # a stricter instruction prevails: an original handwritten signature excludes signing through Studio
    if "wet_signature" in found:
        found.pop("electronic_permitted", None)
    return [found[k] for k, _, _ in TENDER_RULES if k in found]


# ------------------------------------------------------------------ placements on the execution copy
LINE_RULES = [
    ("witness", re.compile(r"^\s*(name\s+and\s+)?signature\s+of\s+(the\s+)?witness|^\s*witness(ed)?\b", re.I)),
    ("commissioner", re.compile(r"commissioner\s+for\s+oaths|^\s*before\s+me\b", re.I)),
    ("stamp", re.compile(r"^\s*(official\s+|company\s+|rubber\s+)?(stamp|seal)\b|\b(stamp|seal)\s*(of|:)", re.I)),
    ("signature", re.compile(r"^\s*(authori[sz]ed\s+)?signature\b(?!\s+of\s+(the\s+)?witness)|^\s*signed\s*(:|\b(for|on\s+behalf))|^\s*sign\s*:", re.I)),
]
NOT_A_PLACE = re.compile(r"sealed\s+envelope|seal(ed)?\s+bid|stamp\s+duty|signature\s+page", re.I)
BOX = {"signature": (150, 38), "stamp": (110, 70), "witness": (150, 38), "commissioner": (150, 60), "initial": (46, 22)}


def _place(page, line_rect, kind):
    w, h = BOX[kind]
    pr = page.rect
    x = line_rect.x1 + 8
    if x + w > pr.width - 20:  # no room on the line: under it
        x, y = max(24, line_rect.x0), line_rect.y1 + 4
    else:
        y = line_rect.y0 - (h - line_rect.height) / 2
    y = min(max(18, y), pr.height - h - 18)
    return [round(x, 1), round(y, 1), round(x + w, 1), round(y + h, 1)]


def find_placements(volumes: dict[str, bytes], mapping: list[dict], reqs: list[dict]) -> list[dict]:
    """Every place on the execution copy that asks for a signature, stamp, witness or commissioner, read from the page,
    plus initials on every page when the tender requires it. Positions are proposals for the preparer to adjust."""
    keys = {r["key"] for r in reqs}
    out = []
    for vname in sorted(volumes):
        with fitz.open(stream=volumes[vname], filetype="pdf") as pdf:
            for i, page in enumerate(pdf, 1):
                sect = next((m for m in mapping if m.get("volume") == int(re.sub(r"\D", "", vname) or 0) and m["page_from"] <= i <= m["page_to"]), None)
                seen = set()
                for block in page.get_text("dict")["blocks"]:
                    for line in block.get("lines", []):
                        txt = " ".join(sp["text"] for sp in line["spans"]).strip()
                        if not txt or len(txt) > 90 or NOT_A_PLACE.search(txt):
                            continue
                        for kind, rx in LINE_RULES:
                            if rx.search(txt):
                                r = fitz.Rect(line["bbox"])
                                k = (kind, round(r.y0 / 12))
                                if k in seen:
                                    break
                                seen.add(k)
                                out.append(dict(volume=vname, page=i, kind=kind, label=txt[:80], rect=_place(page, r, kind),
                                                section=(sect or {}).get("title"), key=(sect or {}).get("key"),
                                                external=kind in ("witness", "commissioner")))
                                break
                if "initial_every_page" in keys:
                    pr = page.rect
                    out.append(dict(volume=vname, page=i, kind="initial", label="Initial (every page)",
                                    rect=[round(pr.width - 70, 1), round(pr.height - 40, 1), round(pr.width - 24, 1), round(pr.height - 18, 1)],
                                    section=(sect or {}).get("title"), key=(sect or {}).get("key"), external=False, batch=True))
    for p in out:
        p["id"] = digest([p["volume"], p["page"], p["kind"], p["label"]])[:16]
    return out


def apply_adjustments(placements, adjustments):
    """The preparer's moves, removals and additions, applied over the found placements."""
    adj = adjustments or {}
    moved, removed = adj.get("moved", {}), set(adj.get("removed", []))
    out = []
    for p in placements:
        if p["id"] in removed:
            continue
        q = dict(p)
        if p["id"] in moved:
            q["rect"], q["adjusted"] = [float(v) for v in moved[p["id"]]], True
        out.append(q)
    for a in adj.get("added", []):
        out.append(dict(a, added=True))
    return out


def summary(placements, reqs):
    k = lambda kind: [p for p in placements if p["kind"] == kind]  # noqa: E731
    external = len(k("witness")) + len(k("commissioner")) + sum(1 for r in reqs if r["key"] == "certified_copy")
    return dict(signatures=len(k("signature")), stamps=len(k("stamp")), initial_pages=len(k("initial")),
                witness=len(k("witness")), commissioner=len(k("commissioner")), external=external,
                wet_only=any(r["key"] == "wet_signature" for r in reqs),
                electronic_permitted=any(r["key"] == "electronic_permitted" for r in reqs),
                power_of_attorney=any(r["key"] == "power_of_attorney" for r in reqs))


# ------------------------------------------------------------------ the execution state of one revision
def _events(s, r, kinds=None):
    q = s.query(SubmissionEvent).filter_by(revision_id=r.id, org_id=r.org_id)
    if kinds:
        q = q.filter(SubmissionEvent.kind.in_(kinds))
    return q.order_by(SubmissionEvent.id).all()


def state(s, r, current_fingerprint: str | None):
    """Requirements, placements (with the preparer's adjustments), signatories, assets and the authorisations of a
    compiled revision, with each authorisation's validity against the current sources."""
    from . import submission as sub
    snap = r.snapshot or {}
    ex = snap.get("execution") or {}
    reqs = ex.get("requirements", [])
    adj = next((e.basis for e in reversed(_events(s, r, ["placements_adjusted"]))), {})
    placements = apply_adjustments(ex.get("placements", []), adj)
    pdig = digest([[p["id"], p["kind"], p["rect"], p["volume"], p["page"]] for p in placements])
    job = sub.owned(s, r.job_id, r.org_id)[0]
    sigs = s.query(Signatory).filter_by(org_id=r.org_id, company_id=job.company_id).order_by(Signatory.id).all()
    acts = assets(s, r.org_id, job.company_id)
    auths = []
    for e in _events(s, r, ["execution_authorised"]):
        why = []
        if current_fingerprint is None or e.basis.get("fingerprint") != current_fingerprint:
            why.append("the tender response changed after authorisation (prices, declarations, forms or evidence)")
        if e.basis.get("placements") != pdig:
            why.append("signature or stamp positions changed after authorisation")
        for aid, h in (e.basis.get("assets") or {}).items():
            a = s.get(ExecutionAsset, int(aid))
            if not a or a.status != "active" or a.sha256 != h:
                why.append("an execution asset was replaced or retired")
                break
        g = s.get(Signatory, e.basis.get("signatory"))
        if g:
            why += authority_problems(s, g)
        auths.append(dict(event=e, valid=not why, why=why, signatory=g))
    requests = _events(s, r, ["execution_requested"])
    externals = _events(s, r, ["external_executed"])
    return dict(requirements=reqs, placements=placements, placements_digest=pdig, adjusted=bool(adj),
                summary=summary(placements, reqs), signatories=sigs, assets=acts, authorisations=auths,
                requests=requests, externals=externals,
                valid=next((a for a in reversed(auths) if a["valid"]), None))


def prepare(s, job, tender, volumes: dict[str, bytes], mapping) -> dict:
    """Called while composing: execution requirements and placements for the execution copy (stored in the snapshot)."""
    reqs = tender_requirements(s, tender.id)
    return dict(requirements=reqs, placements=find_placements(volumes, mapping, reqs) if volumes else [])


def examiner_findings(s, job, tender, issue):
    """Execution readiness as examiner findings: who can sign, on what authority, and what the tender asks of signing."""
    reqs = tender_requirements(s, tender.id)
    sigs = [g for g in s.query(Signatory).filter_by(company_id=job.company_id, status="active") if g.authority == "tender_signing"]
    if not sigs:
        issue("execution", "action", "signatory", "No authorised signatory recorded for this company (My companies → Stamps & signatures)")
    for g in sigs:
        for p in authority_problems(s, g):
            issue("execution", "action", f"signatory:{g.id}", p)
        if any(r["key"] == "power_of_attorney" for r in reqs) and not g.basis_asset_id:
            issue("execution", "action", f"poa:{g.id}", f"The tender asks for written authority to sign: attach {g.name}'s power of attorney or board resolution")
    if not s.query(ExecutionAsset).filter_by(company_id=job.company_id, kind="stamp", status="active").first() and any(r["key"] == "stamp" for r in reqs):
        issue("execution", "action", "stamp", "The tender asks for the company stamp; none is on file (needed for signing through Studio, not for hand signing)")
    for r in reqs:
        if r["key"] in ("commissioner", "certified_copy", "witness"):
            issue("execution", "action", f"external:{r['key']}", f"{r['label']}: executed outside Studio — upload the executed document before release")
    return [dict(key=r["key"], label=r["label"], page=r["page"]) for r in reqs]


# ------------------------------------------------------------------ acts on a revision
def _revision(s, jid, org, rid, lock=False):
    from . import submission as sub
    return sub.record(s, jid, org, rid, lock=lock)


def adjust(jid, org, rid, actor, role, moved=None, removed=None, added=None):
    """A preparer moves, removes or adds placements. Never signs. Lapses any authorisation given on the old positions."""
    if role == "viewer":
        raise PermissionError("Read-only workspace")
    with session_scope() as s:
        r = _revision(s, jid, org, rid, lock=True)
        prev = next((e.basis for e in reversed(_events(s, r, ["placements_adjusted"]))), {}) or {}
        basis = dict(moved=dict(prev.get("moved", {}), **{k: [float(x) for x in v][:4] for k, v in (moved or {}).items()}),
                     removed=sorted(set(prev.get("removed", [])) | set(removed or [])),
                     added=list(prev.get("added", [])) + [dict(a, id=digest([a, len(prev.get("added", []))])[:16]) for a in (added or [])])
        for a in basis["added"]:
            if a.get("kind") not in BOX or len(a.get("rect", [])) != 4:
                raise ValueError("A placement needs a kind (signature, stamp, initial, witness, commissioner) and a position")
        s.add(SubmissionEvent(revision_id=r.id, org_id=org, actor=actor[:300], kind="placements_adjusted", basis=basis, note=""))
        log(s, org, _company(s, r), actor, "placements_adjusted", job_id=jid, revision_id=rid,
            moved=len(moved or {}), removed=len(removed or []), added=len(added or []))


def _company(s, r):
    from . import submission as sub
    return sub.owned(s, r.job_id, r.org_id)[1].id


def request_execution(jid, org, rid, actor, role, signatory_id, note):
    if role == "viewer":
        raise PermissionError("Read-only workspace")
    with session_scope() as s:
        r = _revision(s, jid, org, rid)
        g = s.get(Signatory, int(signatory_id))
        cid = _company(s, r)
        if not g or g.company_id != cid:
            raise LookupError("Signatory not found for this company")
        probs = authority_problems(s, g)
        if probs:
            raise ValueError("; ".join(probs))
        s.add(SubmissionEvent(revision_id=r.id, org_id=org, actor=actor[:300], kind="execution_requested",
                              basis=dict(signatory=g.id, to=g.user_email, fingerprint=r.snapshot["examiner"]["fingerprint"]), note=(note or "")[:2000]))
        log(s, org, cid, actor, "execution_requested", job_id=jid, revision_id=rid, signatory=g.id)


def pending_requests(s, org, email):
    """Execution requests waiting for this user as signatory (the Action Centre's approvals)."""
    out = []
    mine = {g.id for g in s.query(Signatory).filter_by(org_id=org, status="active") if (g.user_email or "") == (email or "").lower()}
    if not mine:
        return out
    for e in s.query(SubmissionEvent).filter_by(org_id=org, kind="execution_requested").order_by(SubmissionEvent.id.desc()).limit(200):
        if e.basis.get("signatory") in mine and not s.query(SubmissionEvent).filter(SubmissionEvent.revision_id == e.revision_id,
                                                                                      SubmissionEvent.kind == "execution_authorised", SubmissionEvent.id > e.id).first():
            out.append(e)
    return out


def authorise(jid, org, rid, actor_email, signatory_id, method, note, attest):
    """The signatory's own act: authorise execution of this revision, with these placements, by this method.
    For electronic_image, Studio then applies the images and stores the signed volumes."""
    from . import submission as sub
    if attest != "yes" or not (note or "").strip():
        raise ValueError("Confirm that you have reviewed the execution copy and authorise its execution")
    if method not in METHODS or method == "request":
        raise ValueError("Choose how to sign: through Studio or by hand")
    with session_scope() as s:
        r = _revision(s, jid, org, rid, lock=True)
        sub.current_for(r)  # sources unchanged, examiner clear
        if not sub.approval(s, r):
            raise ValueError("The consolidated review (execution copy approval) comes before signing")
        g = s.get(Signatory, int(signatory_id))
        cid = _company(s, r)
        if not g or g.company_id != cid:
            raise LookupError("Signatory not found for this company")
        if (g.user_email or "") != (actor_email or "").lower():
            raise PermissionError(f"Only {g.name} can authorise use of their signature. Send them a request instead.")
        probs = authority_problems(s, g)
        if probs:
            raise ValueError("; ".join(probs))
        st = state(s, r, r.snapshot["examiner"]["fingerprint"])
        sm = st["summary"]
        used = {}
        if method == "electronic_image":
            if sm["wet_only"]:
                raise ValueError("The tender requires an original handwritten signature: print and sign by hand")
            sig = next((a for a in st["assets"] if a.kind == "signature" and a.signatory_id == g.id), None)
            if not sig:
                raise ValueError(f"No signature specimen on file for {g.name}")
            used[str(sig.id)] = sig.sha256
            if sm["stamps"]:
                stamp = next((a for a in st["assets"] if a.kind == "stamp"), None) or next((a for a in st["assets"] if a.kind == "seal"), None)
                if not stamp:
                    raise ValueError("The execution copy has stamp locations and no company stamp is on file")
                used[str(stamp.id)] = stamp.sha256
            if sm["initial_pages"]:
                ini = next((a for a in st["assets"] if a.kind == "initials" and a.signatory_id == g.id), None)
                if not ini:
                    raise ValueError(f"The tender requires every page initialled and no initials specimen is on file for {g.name}")
                used[str(ini.id)] = ini.sha256
        basis = dict(fingerprint=r.snapshot["examiner"]["fingerprint"], archive_sha256=r.artifacts["execution.zip"]["sha256"],
                     placements=st["placements_digest"], signatory=g.id, method=method, assets=used,
                     signature_type="image" if method == "electronic_image" else "handwritten",
                     cryptographic=False)
        e = SubmissionEvent(revision_id=r.id, org_id=org, actor=actor_email[:300], kind="execution_authorised", basis=basis, note=note.strip()[:2000])
        s.add(e)
        s.flush()
        log(s, org, cid, actor_email, "execution_authorised", job_id=jid, revision_id=rid, signatory=g.id, method=method, assets=list(used))
        if method == "electronic_image":
            signed = {}
            for name, meta in r.artifacts.items():
                if name.startswith("execution-volume-"):
                    raw = sub.read_blob(r, meta)
                    vname = name[len("execution-"):]
                    signed[vname] = apply_images(s, raw, [p for p in st["placements"] if p["volume"] == vname and not p.get("external")],
                                                 {k: s.get(ExecutionAsset, int(k)) for k in used}, g, e.id)
            metas = {v: sub.persist_blob(r, "signed-" + v, raw) for v, raw in signed.items()}
            r.artifacts = dict(r.artifacts, **{"signed-" + v: m for v, m in metas.items()})
            e.basis = dict(basis, signed=metas)
            log(s, org, cid, actor_email, "execution_applied", job_id=jid, revision_id=rid, volumes=list(metas))
        return e.id


def apply_images(s, raw, placements, used, g, event_id) -> bytes:
    by = {a.kind: a for a in used.values()}
    imgs = {k: _load(a) for k, a in by.items()}
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        for p in placements:
            kind = {"signature": "signature", "stamp": "stamp" if "stamp" in imgs else "seal", "initial": "initials"}.get(p["kind"])
            if kind not in imgs:
                continue
            page = pdf[p["page"] - 1]
            page.insert_image(fitz.Rect(*p["rect"]), stream=imgs[kind], keep_proportion=True, overlay=True)
        pdf.set_metadata(dict(pdf.metadata or {}, keywords=f"Signature images applied through Studio on the authority of {g.name} ({g.position}); "
                                                         f"authorisation {event_id}. Images, not a cryptographic digital signature."))
        return pdf.tobytes(garbage=3, deflate=True)


def record_external(jid, org, rid, actor, role, key, filename, raw, note):
    """An externally executed document (sworn, witnessed, certified) uploaded against its requirement."""
    from . import submission as sub
    if role == "viewer":
        raise PermissionError("Read-only workspace")
    if _sniff(raw or b"") != "application/pdf":
        raise ValueError("Upload the executed document as a PDF")
    with session_scope() as s:
        r = _revision(s, jid, org, rid, lock=True)
        meta = sub.persist_blob(r, f"external-{re.sub(r'[^a-z0-9_]', '', key)[:30]}.pdf", raw)
        s.add(SubmissionEvent(revision_id=r.id, org_id=org, actor=actor[:300], kind="external_executed",
                              basis=dict(key=key, file=meta, filename=os.path.basename(filename or "")[:200]), note=(note or "")[:2000]))
        log(s, org, _company(s, r), actor, "external_uploaded", job_id=jid, revision_id=rid, key=key, sha256=meta["sha256"])


def signing_guide(r, placements, reqs, summ) -> bytes:
    """Print-and-sign: every page that needs a hand, with the place marked on a reduced copy of the page. The execution
    copy itself stays clean; this guide never goes into the submission."""
    from . import submission as sub
    vols = {n[len("execution-"):]: sub.read_blob(r, m) for n, m in r.artifacts.items() if n.startswith("execution-volume-")}
    colours = {"signature": (.07, .45, .55), "stamp": (.85, .6, .04), "initial": (.3, .55, .35), "witness": (.6, .2, .1), "commissioner": (.6, .2, .1)}
    with fitz.open() as out:
        cover = out.new_page(width=595, height=842)
        cover.insert_text((50, 70), "Signing guide", fontsize=24, fontname="hebo")
        cover.insert_text((50, 92), "Not part of the submission. Marks show where to sign, stamp and initial.", fontsize=10, color=(.35, .4, .38))
        y = 130
        for label, n in [("Signatures", summ["signatures"]), ("Stamps", summ["stamps"]), ("Pages to initial", summ["initial_pages"]),
                         ("Witness signatures", summ["witness"]), ("Commissioner for Oaths", summ["commissioner"])]:
            cover.insert_text((50, y), f"{label}: {n}", fontsize=12)
            y += 20
        y += 10
        for q in reqs:
            for line in [f"• {q['label']} — tender page {q['page']}: “{q['excerpt'][:150]}”"]:
                cover.insert_textbox(fitz.Rect(50, y, 545, y + 40), line, fontsize=9, color=(.2, .25, .22))
                y += 40
        pages = {}
        for p in placements:
            if p["kind"] != "initial":
                pages.setdefault((p["volume"], p["page"]), []).append(p)
        for (v, n), ps in sorted(pages.items()):
            with fitz.open(stream=vols[v], filetype="pdf") as src:
                sp = src[n - 1]
                page = out.new_page(width=595, height=842)
                page.insert_text((40, 36), f"{v} · page {n} · " + ", ".join(sorted({x['kind'] for x in ps})), fontsize=10, fontname="hebo")
                z = min(515 / sp.rect.width, 760 / sp.rect.height)
                dst = fitz.Rect(40, 50, 40 + sp.rect.width * z, 50 + sp.rect.height * z)
                page.show_pdf_page(dst, src, n - 1)
                for x in ps:
                    rr = fitz.Rect(dst.x0 + x["rect"][0] * z, dst.y0 + x["rect"][1] * z, dst.x0 + x["rect"][2] * z, dst.y0 + x["rect"][3] * z)
                    page.draw_rect(rr, color=colours[x["kind"]], width=1.6, dashes="[3 2] 0")
                    page.insert_text((rr.x0, rr.y0 - 3), x["kind"].upper(), fontsize=7, color=colours[x["kind"]])
        return out.tobytes(garbage=3, deflate=True)
