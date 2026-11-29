"""1.8.2 — the public procurement market, from the AutoBonds feeds.

    GET {MARKET_FEED_URL}/tenders/active   open tenders published on the national portal, with their document links
    GET {MARKET_FEED_URL}/awardees/all     published contract awards (supplier, entity, value, date)

Rules:
  * Everything shown comes from the feed or from the tender's own documents — Studio never invents a tender, a site
    visit or an award. What Studio read from a document carries the document and the page.
  * The feed is paged. The page parameter is discovered (several common styles are tried and the one that actually
    returns new records is kept); if none advances, the run is recorded as partial with what was received.
  * Documents are fetched only from the hosts the feed points at (MARKET_DOC_HOSTS), over HTTPS, size-capped, and
    kept once (MarketFile), so they open inside Studio.
  * Market data is shared across offices (it is public); watchlists and tenders taken into an office are the office's.
"""
import hashlib
import io
import logging
import os
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

from . import office
from .config import settings
from .db import session_scope
from .models import MarketAward, MarketFile, MarketSync, MarketTender, MarketWatch

log = logging.getLogger("market")

FEED = os.getenv("MARKET_FEED_URL", "https://api.autobonds.co.ke").rstrip("/")
DOC_HOSTS = {h.strip().lower() for h in os.getenv("MARKET_DOC_HOSTS", "tenders.go.ke,www.tenders.go.ke,api.autobonds.co.ke").split(",") if h.strip()}
MAX_DOC_BYTES = int(os.getenv("MARKET_MAX_DOC_MB", "80")) * 1024 * 1024
SYNC_HOURS = float(os.getenv("MARKET_SYNC_HOURS", "6"))
AWARD_SYNC_HOURS = float(os.getenv("MARKET_AWARD_SYNC_HOURS", "24"))
READ_PER_TICK = int(os.getenv("MARKET_READ_PER_TICK", "4"))
ENABLED = os.getenv("MARKET_FEED", "1") == "1"
MAX_PAGES = 2000

# ------------------------------------------------------------------ sectors (Studio's reading of the title; the feed's
# own procurement category is kept and shown separately)
SECTORS = [
    ("finance", "Insurance & financial services", r"insurance|medical cover|cover\b|banking|financial services|actuar"),
    ("medical", "Medical & laboratory", r"medic|pharma|drug|hospital equipment|laborator|reagent|surgical|dental|x-?ray|vaccine|clinical|theatre|diagnostic|health products"),
    ("roads", "Roads, bridges & drainage", r"\broad|bridge|bitumen|gravel|culvert|drainage|highway|street|pavement|tarmac|footbridge|murram|grading"),
    ("water", "Water & sanitation", r"water|borehole|\bpans?\b|\bdams?\b|sewer|sanitation|pipeline|irrigation|toilet|ablution|latrine"),
    ("energy", "Energy & electrical", r"solar|electric|power|transformer|cable|conductor|lighting|generator|substation|energy|meter"),
    ("ict", "ICT & technology", r"\bict\b|software|computer|network|digital|cctv|server|laptop|website|system|licen[cs]e|internet|data cent|printer|toner"),
    ("building", "Building & construction", r"build|construct|renovat|refurb|rehabilitat|office block|classroom|hostel|market|hall|stall|fenc|perimeter wall|civil works|works\b|completion"),
    ("vehicles", "Vehicles, plant & fuel", r"vehicle|motor|tyre|fuel|lubricant|spare parts|tractor|ambulance|truck|bus\b|garage|car hire|plant hire"),
    ("facilities", "Cleaning, security & facilities", r"clean|security services|guard|fumigat|pest|garbage|waste|landscap|laundry|maintenance of|janitor"),
    ("food", "Food & catering", r"food|catering|ration|foodstuff|meat|milk|bread|cereals|vegetable|beverage|meals"),
    ("printing", "Printing, stationery & branding", r"print|stationer|branding|publicat|advertis|promotional|banner"),
    ("furniture", "Furniture & equipment", r"furniture|desk|chair|equipment|tools|kitchen|uniform|textile|bedding|cloth"),
    ("consultancy", "Consultancy & professional services", r"consult|design|supervis|audit|survey|study|training|advisory|feasibility|valuation|legal services|research"),
    ("agri", "Agriculture & livestock", r"seed|fertili[sz]|livestock|veterinar|agricult|animal feed|crop|fish"),
    ("travel", "Travel, events & hospitality", r"travel|air ticket|hotel|conference|accommodat|event"),
]
SECTOR_LABEL = dict((k, l) for k, l, _ in SECTORS) | {"other": "Other"}


def sector_of(title: str, category: str = "") -> str:
    t = (title or "").lower()
    cat = (category or "").lower()
    if cat.startswith("consult"):  # not "Non Consultancy Services"
        return "consultancy"
    for key, _, rx in SECTORS:
        if re.search(rx, t):
            return key
    if "works" in cat:
        return "building"
    return "other"


# ------------------------------------------------------------------ http (one place, replaceable in tests)

def _client():
    import httpx
    return httpx.Client(timeout=httpx.Timeout(60, connect=20), follow_redirects=True,
                        headers={"User-Agent": "AutoBonds-Studio/1.8 (+https://autobonds.co.ke)", "Accept": "application/json, */*"})


def _get_json(path: str, params: dict | None = None) -> dict | list:
    with _client() as c:
        r = c.get(FEED + path, params=params or None)
        r.raise_for_status()
        return r.json()


def _get_bytes(url: str) -> tuple[bytes, str]:
    with _client() as c, c.stream("GET", url) as r:
        r.raise_for_status()
        size = int(r.headers.get("content-length") or 0)
        if size > MAX_DOC_BYTES:
            raise ValueError(f"document larger than {MAX_DOC_BYTES // 1048576} MB")
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) > MAX_DOC_BYTES:
                raise ValueError(f"document larger than {MAX_DOC_BYTES // 1048576} MB")
        return bytes(buf), r.headers.get("content-type", "")


def _records(resp) -> tuple[list, dict]:
    if isinstance(resp, list):
        return resp, {}
    if isinstance(resp, dict):
        for k in ("data", "results", "items", "tenders", "awards"):
            if isinstance(resp.get(k), list):
                return resp[k], {k2: v for k2, v in resp.items() if k2 != k}
    return [], {}


PAGE_STYLES = [  # tried in order; the first one that returns new records is kept
    ("perpage={n}", lambda p, n: {"perpage": n}), ("per_page={n}", lambda p, n: {"per_page": n}), ("limit={n}", lambda p, n: {"limit": n}),
    ("page={p}", lambda p, n: {"page": p}), ("page={p}&perpage", lambda p, n: {"page": p, "perpage": n}),
    ("page={p}&per_page", lambda p, n: {"page": p, "per_page": n}), ("p={p}", lambda p, n: {"p": p}), ("pg={p}", lambda p, n: {"pg": p}),
    ("offset", lambda p, n: {"offset": (p - 1) * n}), ("skip", lambda p, n: {"skip": (p - 1) * n}), ("start", lambda p, n: {"start": (p - 1) * n}),
    ("page_no={p}", lambda p, n: {"page_no": p}), ("pageNo={p}", lambda p, n: {"pageNo": p}),
]


def fetch_all(path: str, id_of, progress=None) -> tuple[list, dict]:
    """Every record of a paged feed. Returns (records, info{total, paging, complete})."""
    first, meta = _records(_get_json(path))
    total = int(meta.get("total") or len(first) or 0)
    per = int(meta.get("perpage") or meta.get("per_page") or len(first) or 25)
    got = {id_of(r): r for r in first}
    info = dict(total=total, paging="single page", complete=len(got) >= total)
    if info["complete"] or not first:
        return list(got.values()), info
    forced = os.getenv("MARKET_FEED_PAGE_PARAM")  # e.g. "page" — skips discovery
    styles = [(f"{forced}={{p}}", lambda p, n: {forced: p})] if forced else PAGE_STYLES
    for name, make in styles:
        size_style = "{n}" in name and "{p}" not in name
        try:
            if size_style:  # ask for everything at once
                recs, _ = _records(_get_json(path, make(1, total)))
                new = [r for r in recs if id_of(r) not in got]
                if len(recs) > len(first) and new:
                    for r in recs:
                        got[id_of(r)] = r
                    info["paging"] = name.replace("{n}", str(total))
                    if len(got) >= total:
                        break
                continue
            recs, _ = _records(_get_json(path, make(2, per)))
        except Exception as e:  # an unsupported parameter can fail: try the next style
            log.info("paging style %s failed: %s", name, e)
            continue
        new = [r for r in recs if id_of(r) not in got]
        if not new:
            continue
        info["paging"] = name.replace("{p}", "N").replace("{n}", str(per))
        for r in recs:
            got[id_of(r)] = r
        page = 3
        while len(got) < total and page <= MAX_PAGES:
            recs, _ = _records(_get_json(path, make(page, per)))
            fresh = [r for r in recs if id_of(r) not in got]
            if not fresh:
                break
            for r in recs:
                got[id_of(r)] = r
            if progress:
                progress(f"{len(got)} of {total}")
            page += 1
        break
    info["complete"] = len(got) >= total
    return list(got.values()), info


# ------------------------------------------------------------------ sync

def _iso(v) -> str | None:
    d = office.parse_date(v)
    return d.isoformat() if d else None


def _num(v) -> float | None:
    try:
        x = float(re.sub(r"[^\d.]", "", str(v))) if v not in (None, "") else None
        return x
    except ValueError:
        return None


def _str(v, n=400):
    return str(v).strip()[:n] if v not in (None, "") else None


def _docs(raw) -> list:
    out = []
    for i, d in enumerate(raw or []):
        if isinstance(d, str):
            d = {"url": d}
        url = d.get("url") or d.get("link") or d.get("file_url")
        if not url:
            continue
        name = d.get("file_name") or d.get("name") or os.path.basename(urlparse(url).path) or f"document-{i + 1}"
        out.append(dict(key=str(d.get("id") or hashlib.sha1(url.encode()).hexdigest()[:12]), type=_str(d.get("doc_type"), 80) or "Document",
                        name=_str(name, 300), url=url, published=_str(d.get("downloaded_at"), 40)))
    return out


def apply_tender(s, r: dict, when: datetime) -> bool:
    """Insert or update one feed record. Returns True when new."""
    fid = str(r.get("tender_id") or r.get("id") or "")
    if not fid:
        return False
    t = s.query(MarketTender).filter_by(feed_id=fid).first()
    new = t is None
    if new:
        t = MarketTender(feed_id=fid, title="", first_seen=when)
        s.add(t)
    t.reference = _str(r.get("tender_ref"), 300)
    t.title = _str(r.get("tender_title"), 1000) or "Untitled tender"
    t.entity = _str(r.get("procuring_entity"))
    t.category = _str(r.get("procurement_category"), 120)
    t.method = _str(r.get("procurement_method"), 160)
    t.financial_year = _str(r.get("financial_year_name"), 20)
    t.published_on = _iso(r.get("publish_date"))
    t.closes_raw = _str(r.get("close_date"), 80)
    t.closes_on = _iso(r.get("close_date"))
    t.fee = _num(r.get("tender_fee"))
    t.validity_days = int(_num(r.get("tender_validity_days")) or 0) or None
    t.venue = _str(r.get("venue"), 500)
    t.reservation = _str(r.get("reservation_scheme"), 200)
    t.submission_method = _str(r.get("submission_method"), 200)
    docs = _docs(r.get("documents"))
    if [d["url"] for d in docs] != [d["url"] for d in (t.documents or [])]:
        if not new and t.read_status:
            t.read_status = None  # new or changed documents (an addendum): read again
        t.documents = docs
    t.sector = sector_of(t.title, t.category or "")
    t.active, t.last_seen, t.raw = True, when, r
    return new


def _award_key(r: dict) -> str:
    return hashlib.sha256("|".join(str(r.get(k) or "") for k in ("tender_ref", "clean_reference_no", "supplier_name", "contract_number",
                                                                     "contract_value", "award_date", "procuring_entity")).encode()).hexdigest()


def apply_award(s, r: dict) -> bool:
    k = _award_key(r)
    a = s.query(MarketAward).filter_by(key=k).first()
    new = a is None
    if new:
        a = MarketAward(key=k)
        s.add(a)
    a.reference, a.clean_reference = _str(r.get("tender_ref"), 300), _str(r.get("clean_reference_no"), 300)
    a.title, a.entity, a.supplier = _str(r.get("tender_title"), 1000), _str(r.get("procuring_entity")), _str(r.get("supplier_name"))
    a.supplier_email, a.supplier_phone = _str(r.get("supplier_email"), 300), _str(r.get("supplier_phone"), 60)
    v = _num(r.get("contract_value"))
    a.value = v if v else None
    a.awarded_on, a.financial_year = _iso(r.get("award_date")), _str(r.get("financial_year_name"), 20)
    a.contract_number = _str(r.get("contract_number"), 60)
    a.sector = sector_of(a.title or "")
    return new


def sync(kind: str = "tenders", progress=None) -> dict:
    """Fetch one feed completely and store it. Safe to run repeatedly."""
    with session_scope() as s:
        run = MarketSync(kind=kind)
        s.add(run)
        s.flush()
        rid = run.id
    path, id_of = (("/tenders/active", lambda r: str(r.get("tender_id") or r.get("id")))
                   if kind == "tenders" else ("/awardees/all", _award_key))
    try:
        recs, info = fetch_all(path, id_of, progress)
    except Exception as e:
        with session_scope() as s:
            run = s.get(MarketSync, rid)
            run.status, run.error, run.finished_at = "failed", f"{type(e).__name__}: {e}"[:2000], datetime.now(timezone.utc)
        log.warning("market %s sync failed: %s", kind, e)
        return dict(status="failed", error=str(e))
    when = datetime.now(timezone.utc)
    added = 0
    with session_scope() as s:
        for i in range(0, len(recs), 500):
            for r in recs[i:i + 500]:
                added += (apply_tender(s, r, when) if kind == "tenders" else apply_award(s, r))
            s.flush()
        if kind == "tenders" and info["complete"]:  # only a complete run may say a tender left the active list
            for t in s.query(MarketTender).filter(MarketTender.active.is_(True), MarketTender.last_seen < when).all():
                t.active = False
        run = s.get(MarketSync, rid)
        run.status = "complete" if info["complete"] else "partial"
        run.fetched, run.total, run.added, run.paging = len(recs), info["total"], added, info["paging"]
        if not info["complete"]:
            run.error = (f"The feed reports {info['total']} records but only {len(recs)} could be retrieved: no paging parameter it "
                         f"accepts was found. Set MARKET_FEED_PAGE_PARAM to the feed's page parameter.")
        run.finished_at = datetime.now(timezone.utc)
    return dict(status="complete" if info["complete"] else "partial", fetched=len(recs), total=info["total"], added=added)


def last_sync(s, kind: str) -> MarketSync | None:
    return s.query(MarketSync).filter_by(kind=kind).order_by(MarketSync.id.desc()).first()


def last_good(s, kind: str) -> MarketSync | None:
    return s.query(MarketSync).filter(MarketSync.kind == kind, MarketSync.status.in_(["complete", "partial"])).order_by(MarketSync.id.desc()).first()


# ------------------------------------------------------------------ documents

def allowed_url(url: str) -> bool:
    u = urlparse(url or "")
    return u.scheme == "https" and (u.hostname or "").lower() in DOC_HOSTS


def doc_of(t: MarketTender, key: str) -> dict | None:
    return next((d for d in t.documents or [] if d["key"] == key), None)


def fetch_doc(s, t: MarketTender, key: str) -> MarketFile:
    """The document's stored copy, fetched from the portal the first time it is needed."""
    f = s.query(MarketFile).filter_by(market_tender_id=t.id, doc_key=key).first()
    if f and f.path and os.path.exists(f.path):
        return f
    d = doc_of(t, key)
    if not d:
        raise LookupError("No such document on this tender")
    if not allowed_url(d["url"]):
        raise PermissionError(f"Documents are fetched only from {', '.join(sorted(DOC_HOSTS))} over HTTPS")
    if not f:
        f = MarketFile(market_tender_id=t.id, doc_key=key, url=d["url"], filename=d["name"])
        s.add(f)
    try:
        data, ctype = _get_bytes(d["url"])
    except Exception as e:
        f.error = f"{type(e).__name__}: {e}"[:300]
        s.flush()
        raise
    sha = hashlib.sha256(data).hexdigest()
    folder = os.path.join(settings.storage_dir, "market", t.feed_id)
    os.makedirs(folder, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", d["name"])[:150] or "document"
    if "." not in name[-6:]:
        name += {"application/pdf": ".pdf"}.get(ctype.split(";")[0].strip(), "") if ctype else ""
    path = os.path.join(folder, f"{sha[:12]}_{name}")
    with open(path, "wb") as fh:
        fh.write(data)
    f.path, f.sha256, f.size, f.error, f.filename, f.fetched_at = path, sha, len(data), None, name, datetime.now(timezone.utc)
    s.flush()
    return f


def text_pages(path: str, limit: int = 80) -> list[str]:
    low = path.lower()
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"%PDF") or low.endswith(".pdf"):
        import pymupdf as fitz
        with fitz.open(path) as d:
            return [d[i].get_text() for i in range(min(len(d), limit))]
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf8", "ignore")
            txt = re.sub(r"<w:p[ >].*?</w:p>", lambda m: re.sub(r"<[^>]+>", "", m.group(0)) + "\n", xml, flags=re.S)
            txt = re.sub(r"<[^>]+>", "", txt)
            return [txt[i:i + 4000] for i in range(0, min(len(txt), 4000 * limit), 4000)]
        except (KeyError, zipfile.BadZipFile):
            return []
    return []


# ------------------------------------------------------------------ reading a tender's documents

_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
DATE_RX = re.compile(rf"(\d{{1,2}}(?:st|nd|rd|th)?[\s,]+(?:of\s+)?{_MON}[\s,]+\d{{4}}|{_MON}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}})", re.I)
TIME_RX = re.compile(r"\b(\d{1,2}(?:[.:]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?|hrs|hours)|\d{1,2}[.:]\d{2}\s*(?:hrs|h\b)?)", re.I)
EVENTS = [
    ("site_visit", "Site visit", re.compile(r"site\s+(?:visit|inspection|survey|familiari[sz]ation)|visit\s+(?:to\s+)?the\s+site|inspect(?:ion of)?\s+the\s+site", re.I)),
    ("pre_bid", "Pre-bid meeting", re.compile(r"pre[\s-]*(?:bid|tender|proposal)\s+(?:meeting|conference|clarification)|bidders'?\s+conference|clarification\s+meeting", re.I)),
]
SECURITY_RX = re.compile(r"(tender|bid)\s+(security|bond|guarantee)(?!\s+declaration)", re.I)
AMOUNT_RX = re.compile(r"(?:k\.?\s?shs?\.?|kes|ksh)\s*\.?\s*([\d,]{4,}(?:\.\d{2})?)|([\d,]{5,}(?:\.\d{2})?)\s*(?:/=|k\.?shs?|kes|shillings)", re.I)
DECL_RX = re.compile(r"tender[\s-]+securing\s+declaration", re.I)


def _sentence(txt: str, i: int, j: int, width: int = 280) -> str:
    """The sentence holding the match (from its start), up to `width` characters past it."""
    lo = max(0, i - 200)
    cut = max(txt.rfind(". ", lo, i), txt.rfind("\n", lo, i), txt.rfind(".\n", lo, i))
    a, b = (cut + 1 if cut >= 0 else lo), min(len(txt), j + width)
    return re.sub(r"\s+", " ", txt[a:b]).strip()


def read_findings(pages: list[str], doc: dict) -> dict:
    """Site visits, pre-bid meetings and tender security as the document states them (each with its page)."""
    events, security, declaration = [], [], None
    seen = set()
    for pno, page in enumerate(pages, 1):
        txt = page or ""
        for kind, label, rx in EVENTS:
            for m in rx.finditer(txt):
                win = txt[m.start(): m.end() + 320]
                dm = DATE_RX.search(win)
                d = office.parse_date(dm.group(0)) if dm else None
                snippet = _sentence(txt, m.start(), m.end())
                k = (kind, d, pno if not d else 0)
                if k in seen:
                    continue
                seen.add(k)
                tm = TIME_RX.search(win[dm.end():dm.end() + 60]) if dm else None
                events.append(dict(kind=kind, label=label, date=d.isoformat() if d else None, time=tm.group(1).strip() if tm else None,
                                   mandatory=bool(re.search(r"mandatory|compulsory|shall attend|must attend", win + snippet, re.I)),
                                   text=snippet[:300], page=pno, doc=doc["name"], doc_key=doc["key"]))
        for m in SECURITY_RX.finditer(txt):
            win = txt[m.start(): m.end() + 260]
            am = AMOUNT_RX.search(win)
            if am:
                v = _num(am.group(1) or am.group(2))
                if v and v >= 1000:
                    security.append(dict(amount=v, text=_sentence(txt, m.start(), m.end(), 200)[:260], page=pno, doc=doc["name"], doc_key=doc["key"]))
        if not declaration and DECL_RX.search(txt):
            m = DECL_RX.search(txt)
            declaration = dict(text=_sentence(txt, m.start(), m.end(), 160)[:220], page=pno, doc=doc["name"], doc_key=doc["key"])
    # a dated event beats an undated mention of the same kind
    dated = {e["kind"] for e in events if e["date"]}
    events = [e for e in events if e["date"] or e["kind"] not in dated][:12]
    return dict(events=events, security=security[:5], declaration=declaration)


READ_ORDER = ["tender notice", "tender document", "addendum", "additional documents"]
SKIP_TYPES = re.compile(r"minutes|evaluation report|award|opening", re.I)


def read_tender(mid: int) -> dict:
    """Fetch the tender's notice and tender document and read them. One tender at a time; the result is stored."""
    with session_scope() as s:
        t = s.get(MarketTender, mid)
        docs = sorted([d for d in t.documents or [] if not SKIP_TYPES.search(d["type"] or "")],
                      key=lambda d: next((i for i, k in enumerate(READ_ORDER) if k in (d["type"] or "").lower()), 9))[:4]
        if not docs:
            t.read_status, t.read_at = "no_document", datetime.now(timezone.utc)
            return {}
        events, security, declaration, read, errors = [], [], None, [], []
        for d in docs:
            try:
                f = fetch_doc(s, t, d["key"])
                pages = text_pages(f.path)
            except Exception as e:
                errors.append(f"{d['name']}: {type(e).__name__}")
                continue
            if not any(p.strip() for p in pages):
                errors.append(f"{d['name']}: no readable text (scanned)")
                continue
            got = read_findings(pages, d)
            events += got["events"]
            security += got["security"]
            declaration = declaration or got["declaration"]
            read.append(dict(name=d["name"], pages=len(pages)))
        dated = {e["kind"] for e in events if e["date"]}
        events = [e for e in events if e["date"] or e["kind"] not in dated]
        t.findings = dict(events=events, security=security[:5], declaration=declaration, read=read, errors=errors)
        t.read_status = "read" if read else ("unreadable" if not errors or all("scanned" in x for x in errors) else "failed")
        t.read_at = datetime.now(timezone.utc)
        return t.findings


def tick(progress=None) -> str:
    """Called by the worker when idle: refresh the feeds when due, then read a few tenders' documents."""
    if not ENABLED:
        return "disabled"
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        due = {}
        for kind, hours in (("tenders", SYNC_HOURS), ("awards", AWARD_SYNC_HOURS)):
            last = last_sync(s, kind)
            started = last.started_at.replace(tzinfo=last.started_at.tzinfo or timezone.utc) if last else None
            due[kind] = not last or (now - started) > timedelta(hours=hours if last.status != "failed" else min(hours, 1))
    for kind in ("tenders", "awards"):
        if due[kind]:
            sync(kind, progress)
            return f"synced {kind}"
    with session_scope() as s:
        todo = [t.id for t in s.query(MarketTender).filter(MarketTender.active.is_(True), MarketTender.read_status.is_(None))
                .order_by(MarketTender.closes_on).limit(READ_PER_TICK).all() if not t.closes_on or t.closes_on >= date.today().isoformat()]
    for mid in todo:
        try:
            read_tender(mid)
        except Exception as e:
            log.warning("reading market tender %s failed: %s", mid, e)
            with session_scope() as s:
                s.get(MarketTender, mid).read_status = "failed"
    return f"read {len(todo)}"


# ------------------------------------------------------------------ views

def row(t: MarketTender, watched: set | None = None, mine: dict | None = None) -> dict:
    d = office.parse_date(t.closes_on)
    f = t.findings or {}
    upcoming = []  # one per kind: the earliest upcoming date, flagged when the documents give different dates
    for kind in ("site_visit", "pre_bid"):
        evs = sorted([e for e in f.get("events") or [] if e.get("kind") == kind and e.get("date") and e["date"] >= date.today().isoformat()], key=lambda e: e["date"])
        if evs:
            upcoming.append(dict(evs[0], differ=len({e["date"] for e in evs}) > 1))
    sec = (f.get("security") or [None])[0]
    return dict(t=t, closing=d, closing_text=office.fmt_date(d), days=office.days_to(d), sector_label=SECTOR_LABEL.get(t.sector or "other", "Other"),
                watched=bool(watched and t.id in watched), mine=(mine or {}).get(t.id), events=f.get("events") or [], upcoming=upcoming,
                security=sec, declaration=f.get("declaration"), docs=t.documents or [])


def watched_ids(s, org: int) -> set:
    return {w.market_tender_id for w in s.query(MarketWatch).filter_by(org_id=org).all()}


def mine_map(s, org: int) -> dict:
    """market tender id -> the office's own Tender id (taken into My tenders)."""
    from .models import Tender
    out = {}
    for t in s.query(Tender).filter_by(org_id=org).all():
        mid = (t.office or {}).get("market_id")
        if mid:
            out[int(mid)] = t.id
    return out


def money(v) -> str:
    if v is None:
        return "—"
    if v >= 1e9:
        return f"KES {v / 1e9:.2f}bn"
    if v >= 1e6:
        return f"KES {v / 1e6:.1f}M"
    if v >= 1e3:
        return f"KES {v / 1e3:.0f}K"
    return f"KES {v:,.0f}"
