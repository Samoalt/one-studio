"""1.8.2 — Opportunities: the national tender market (AutoBonds feeds), watchlist, site visits, analytics and awards.

    /opportunities                       open tenders (search, sector, category, entity, closing, site visit, security)
    /opportunities?tab=watch|visits|analytics|awards
    /market/{id}                         one published tender: documents (view in Studio / download), what Studio read
                                         from them, the entity's award history and similar past awards
    POST /market/{id}/watch|adopt|read   watch it; take it into My tenders (documents fetched and read); read now
    /market/{id}/files/{key}/{name}      the document, fetched from the portal once and opened inside Studio
    /market/entity, /market/supplier     who buys, who wins
    /market/visits.ics                   site visits and pre-bid meetings as a calendar
"""
import os
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import func

from . import market, office
from .db import session_scope
from .models import MarketAward, MarketFile, MarketSync, MarketTender, MarketWatch, Task, Tender

router = APIRouter()
PER_PAGE = 40
# the market's sectors on the office's (older, coarser) tender sectors
OFFICE_SECTOR = dict(building="building", roads="roads", water="energy", energy="energy", ict="ict", consultancy="services", facilities="services",
                     printing="services", travel="services", finance="services", medical="goods", vehicles="goods", food="goods", furniture="goods",
                     agri="goods", other=None)


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


def _actor(request) -> str:
    return getattr(request.state, "user_email", None) or "unknown"


def _get(s, mid: int) -> MarketTender:
    t = s.get(MarketTender, mid)
    if not t:
        raise HTTPException(404, "This tender is not in the market feed")
    return t


def coverage(s) -> dict:
    t, a = market.last_sync(s, "tenders"), market.last_sync(s, "awards")
    tg, ag = market.last_good(s, "tenders"), market.last_good(s, "awards")
    active = s.query(MarketTender).filter(MarketTender.active.is_(True)).count()
    read = s.query(MarketTender).filter(MarketTender.active.is_(True), MarketTender.read_status.isnot(None)).count()
    pending = s.query(Task).filter(Task.kind == "market_sync", Task.status.in_(["pending", "running"])).first() is not None
    return dict(tenders=t, awards=a, tenders_good=tg, awards_good=ag, active=active, read=read, pending=pending,
                awards_n=s.query(MarketAward).count(), enabled=market.ENABLED)


def _week(d: date) -> date:
    return d - timedelta(days=d.weekday())


# ------------------------------------------------------------------ the market page

@router.get("/opportunities")
def opportunities(request: Request, tab: str = "tenders", q: str = "", sector: str = "", category: str = "", entity: str = "",
                  closing: str = "", method: str = "", has: str = "", sort: str = "closing", p: int = 1, watched: str = "",
                  supplier: str = ""):
    org = request.state.org_id
    with session_scope() as s:
        cov = coverage(s)
        w = market.watched_ids(s, org)
        mine = market.mine_map(s, org)
        today = date.today()
        ctx = dict(tab=tab, cov=cov, q=q, sector=sector, category=category, entity=entity, closing=closing, method=method, has=has,
                   sort=sort, p=p, watched=watched, supplier=supplier, sectors=market.SECTORS, sector_label=market.SECTOR_LABEL,
                   money=market.money, watch_n=len(w), notices=s.query(Tender).filter(Tender.org_id == org).count())
        live = [t for t in s.query(MarketTender).filter(MarketTender.active.is_(True)).all() if not t.closes_on or t.closes_on >= today.isoformat()]

        if tab in ("tenders", "watch"):
            rows = live if tab == "tenders" else [t for t in s.query(MarketTender).filter(MarketTender.id.in_(w or {0})).all()]
            facets = dict(sector=Counter(t.sector or "other" for t in rows), category=Counter(t.category or "Not stated" for t in rows),
                          method=Counter(t.method or "Not stated" for t in rows))
            if q:
                ql = q.lower()
                rows = [t for t in rows if ql in " ".join(filter(None, [t.title, t.reference, t.entity])).lower()]
            if sector:
                rows = [t for t in rows if (t.sector or "other") == sector]
            if category:
                rows = [t for t in rows if (t.category or "Not stated") == category]
            if method:
                rows = [t for t in rows if (t.method or "Not stated") == method]
            if entity:
                rows = [t for t in rows if t.entity == entity]
            if closing.isdigit():
                lim = (today + timedelta(days=int(closing))).isoformat()
                rows = [t for t in rows if t.closes_on and t.closes_on <= lim]
            if has == "visit":
                rows = [t for t in rows if any(e.get("kind") == "site_visit" for e in (t.findings or {}).get("events") or [])]
            elif has == "security":
                rows = [t for t in rows if (t.findings or {}).get("security")]
            elif has == "docs":
                rows = [t for t in rows if t.documents]
            elif has == "new":
                rows = [t for t in rows if t.first_seen and t.first_seen.replace(tzinfo=t.first_seen.tzinfo or timezone.utc) > datetime.now(timezone.utc) - timedelta(days=7)]
            key = {"closing": lambda t: (t.closes_on or "9999", t.id), "newest": lambda t: (-(int(t.published_on.replace("-", "")) if t.published_on else 0), t.id),
                   "fee": lambda t: (-(t.fee or 0), t.id)}.get(sort, lambda t: (t.closes_on or "9999", t.id))
            rows.sort(key=key)
            n = len(rows)
            p = max(1, min(p, (n + PER_PAGE - 1) // PER_PAGE or 1))
            ctx.update(rows=[market.row(t, w, mine) for t in rows[(p - 1) * PER_PAGE: p * PER_PAGE]], n=n, p=p, pages=(n + PER_PAGE - 1) // PER_PAGE,
                       facets=facets, entities=sorted({t.entity for t in live if t.entity}),
                       closing7=len([t for t in live if t.closes_on and t.closes_on <= (today + timedelta(days=7)).isoformat()]),
                       live_n=len(live), visit_n=len([t for t in live if any(e.get("kind") == "site_visit" and e.get("date") and e["date"] >= today.isoformat()
                                                                           for e in (t.findings or {}).get("events") or [])]))
        elif tab == "visits":
            events, seen = [], set()
            for t in live if not watched else [t for t in live if t.id in w]:
                for e in (t.findings or {}).get("events") or []:
                    if e.get("date") and e["date"] >= today.isoformat() and (t.id, e["kind"], e["date"]) not in seen:
                        seen.add((t.id, e["kind"], e["date"]))
                        events.append(dict(e, t=t, d=office.parse_date(e["date"]), watched=t.id in w, sector=market.SECTOR_LABEL.get(t.sector or "other")))
            if sector:
                events = [e for e in events if (e["t"].sector or "other") == sector]
            events.sort(key=lambda e: (e["date"], e.get("time") or "", e["t"].id))
            weeks = defaultdict(list)
            for e in events:
                weeks[_week(e["d"])].append(e)
            undated = [t for t in live if any(not e.get("date") for e in (t.findings or {}).get("events") or [])
                       and not any(e.get("date") for e in (t.findings or {}).get("events") or [])]
            ctx.update(weeks=sorted(weeks.items()), events=events, undated=undated[:30], undated_n=len(undated),
                       unread=len([t for t in live if not t.read_status]), live_n=len(live), today=today)
        elif tab == "analytics":
            ctx.update(analytics(s, live, today))
        elif tab == "awards":
            qa = s.query(MarketAward)
            if q:
                like = f"%{q}%"
                qa = qa.filter((MarketAward.title.ilike(like)) | (MarketAward.supplier.ilike(like)) | (MarketAward.entity.ilike(like)) | (MarketAward.reference.ilike(like)))
            if sector:
                qa = qa.filter(MarketAward.sector == sector)
            n = qa.count()
            p = max(1, p)
            awards = qa.order_by(MarketAward.awarded_on.desc().nullslast(), MarketAward.id.desc()).offset((p - 1) * 50).limit(50).all()
            total_v = qa.with_entities(func.sum(MarketAward.value)).scalar() or 0
            ctx.update(awards=awards, n=n, p=p, pages=(n + 49) // 50, total_v=total_v)
        return render(request, "office/market.html", **ctx)


def analytics(s, live: list, today: date) -> dict:
    sc = Counter(t.sector or "other" for t in live)
    by_sector = [(market.SECTOR_LABEL.get(k, "Other"), n, str(n), k) for k, n in sc.most_common()]
    by_cat = Counter(t.category or "Not stated" for t in live)
    by_method = Counter(t.method or "Not stated" for t in live)
    by_entity = Counter(t.entity for t in live if t.entity)
    weeks = Counter()
    for t in live:
        d = office.parse_date(t.closes_on)
        if d and d <= today + timedelta(days=55):
            weeks[_week(d)] += 1
    closing_weeks = [(wk, weeks.get(wk, 0)) for wk in [_week(today) + timedelta(days=7 * i) for i in range(8)]]
    pub = Counter()
    for t in live:
        d = office.parse_date(t.published_on)
        if d and d >= today - timedelta(days=84):
            pub[_week(d)] += 1
    published_weeks = [(wk, pub.get(wk, 0)) for wk in [_week(today) - timedelta(days=7 * i) for i in range(11, -1, -1)]]
    visits = sum(1 for t in live if any(e.get("kind") == "site_visit" and e.get("date") and e["date"] >= today.isoformat() for e in (t.findings or {}).get("events") or []))
    sec = [f["security"][0]["amount"] for t in live for f in [t.findings or {}] if f.get("security")]
    # awards
    A = MarketAward
    since = (today - timedelta(days=365)).isoformat()
    a12 = s.query(func.count(A.id), func.sum(A.value)).filter(A.awarded_on >= since).one()
    by_fy = s.query(A.financial_year, func.count(A.id), func.sum(A.value)).group_by(A.financial_year).all()
    by_fy = sorted([(re.sub(r"-", "/", fy or "Not stated"), n, v or 0) for fy, n, v in by_fy], key=lambda x: x[0])
    fy_merged = defaultdict(lambda: [0, 0.0])
    for fy, n, v in by_fy:
        fy_merged[fy][0] += n
        fy_merged[fy][1] += v
    top_entities = s.query(A.entity, func.count(A.id), func.sum(A.value)).filter(A.awarded_on >= since, A.value.isnot(None)).group_by(A.entity).order_by(func.sum(A.value).desc()).limit(10).all()
    top_suppliers = s.query(A.supplier, func.count(A.id), func.sum(A.value)).filter(A.awarded_on >= since, A.value.isnot(None)).group_by(A.supplier).order_by(func.sum(A.value).desc()).limit(10).all()
    sector_awards = s.query(A.sector, func.count(A.id), func.sum(A.value)).filter(A.awarded_on >= since).group_by(A.sector).all()
    from sqlalchemy import literal_column
    month = func.substr(A.awarded_on, literal_column("1"), literal_column("7")).label("month")  # same SQL text in SELECT and GROUP BY (Postgres)
    months = s.query(month, func.count(A.id), func.sum(A.value)).filter(A.awarded_on >= (today - timedelta(days=400)).isoformat()).group_by(month).all()
    months = sorted([(m, n, v or 0) for m, n, v in months if m])[-12:]
    return dict(live_n=len(live), closing7=len([t for t in live if t.closes_on and t.closes_on <= (today + timedelta(days=7)).isoformat()]),
                new7=len([t for t in live if t.published_on and t.published_on >= (today - timedelta(days=7)).isoformat()]),
                visits=visits, sec_n=len(sec), sec_median=statistics.median(sec) if sec else None,
                by_sector=by_sector, by_cat=by_cat.most_common(), by_method=by_method.most_common(8), by_entity=by_entity.most_common(10),
                closing_weeks=closing_weeks, published_weeks=published_weeks,
                a12_n=a12[0] or 0, a12_v=a12[1] or 0, by_fy=sorted(((k, v[0], v[1]) for k, v in fy_merged.items()), key=lambda x: x[0])[-6:],
                top_entities=top_entities, top_suppliers=top_suppliers, months=months,
                sector_awards=sorted([(market.SECTOR_LABEL.get(k or "other"), n, v or 0) for k, n, v in sector_awards], key=lambda x: -x[2]))


# ------------------------------------------------------------------ refresh, entity, supplier, calendar

@router.post("/market/refresh")
def refresh(request: Request):
    from .preparation import enqueue
    if request.state.role not in ("owner", "admin"):
        raise HTTPException(403, "Only an administrator refreshes the market feeds")
    with session_scope() as s:
        if not s.query(Task).filter(Task.kind == "market_sync", Task.status.in_(["pending", "running"])).first():
            enqueue(s, "market_sync", None, {"kinds": ["tenders", "awards"]})
    return RedirectResponse("/opportunities?msg=refreshing", status_code=303)


@router.get("/market/entity")
def entity_page(request: Request, name: str):
    org = request.state.org_id
    with session_scope() as s:
        A = MarketAward
        w, mine = market.watched_ids(s, org), market.mine_map(s, org)
        open_t = [market.row(t, w, mine) for t in s.query(MarketTender).filter(MarketTender.entity == name, MarketTender.active.is_(True)).order_by(MarketTender.closes_on).all()]
        n, v = s.query(func.count(A.id), func.sum(A.value)).filter(A.entity == name).one()
        top = s.query(A.supplier, func.count(A.id), func.sum(A.value)).filter(A.entity == name).group_by(A.supplier).order_by(func.sum(A.value).desc().nullslast()).limit(12).all()
        by_sector = s.query(A.sector, func.count(A.id), func.sum(A.value)).filter(A.entity == name).group_by(A.sector).all()
        recent = s.query(A).filter(A.entity == name).order_by(A.awarded_on.desc().nullslast()).limit(40).all()
        return render(request, "office/market_party.html", kind="entity", party=name, open_t=open_t, n=n or 0, v=v or 0, top=top, recent=recent,
                      by_sector=sorted([(market.SECTOR_LABEL.get(k or "other"), c, x or 0) for k, c, x in by_sector], key=lambda r: -r[1]), money=market.money)


@router.get("/market/supplier")
def supplier_page(request: Request, name: str):
    with session_scope() as s:
        A = MarketAward
        n, v = s.query(func.count(A.id), func.sum(A.value)).filter(A.supplier == name).one()
        top = s.query(A.entity, func.count(A.id), func.sum(A.value)).filter(A.supplier == name).group_by(A.entity).order_by(func.sum(A.value).desc().nullslast()).limit(12).all()
        by_sector = s.query(A.sector, func.count(A.id), func.sum(A.value)).filter(A.supplier == name).group_by(A.sector).all()
        recent = s.query(A).filter(A.supplier == name).order_by(A.awarded_on.desc().nullslast()).limit(60).all()
        return render(request, "office/market_party.html", kind="supplier", party=name, open_t=[], n=n or 0, v=v or 0, top=top, recent=recent,
                      by_sector=sorted([(market.SECTOR_LABEL.get(k or "other"), c, x or 0) for k, c, x in by_sector], key=lambda r: -r[1]), money=market.money)


def _ics(text: str) -> str:
    return re.sub(r"([,;\\])", r"\\\1", text or "").replace("\n", " ")


@router.get("/market/visits.ics")
def visits_ics(request: Request, watched: str = "1"):
    """Site visits and pre-bid meetings (the office's watched tenders by default) as a calendar file."""
    org = request.state.org_id
    with session_scope() as s:
        w = market.watched_ids(s, org)
        q = s.query(MarketTender).filter(MarketTender.active.is_(True))
        if watched == "1":
            q = q.filter(MarketTender.id.in_(w or {0}))
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AutoBonds Studio//Site visits//EN", "CALSCALE:GREGORIAN"]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for t in q.all():
            for i, e in enumerate((t.findings or {}).get("events") or []):
                if not e.get("date"):
                    continue
                d = e["date"].replace("-", "")
                nd = (date.fromisoformat(e["date"]) + timedelta(days=1)).isoformat().replace("-", "")
                lines += ["BEGIN:VEVENT", f"UID:market-{t.feed_id}-{e['kind']}-{i}@autobonds-studio", f"DTSTAMP:{stamp}",
                          f"DTSTART;VALUE=DATE:{d}", f"DTEND;VALUE=DATE:{nd}",
                          f"SUMMARY:{_ics(e['label'] + (' (mandatory)' if e.get('mandatory') else '') + ' — ' + t.title[:120])}",
                          f"DESCRIPTION:{_ics((t.entity or '') + ' · ' + (t.reference or '') + (' · ' + e['time'] if e.get('time') else '') + ' · ' + e['text'][:300] + ' (' + e['doc'] + ' p' + str(e['page']) + ')')}",
                          "END:VEVENT"]
        lines.append("END:VCALENDAR")
    return Response("\r\n".join(lines) + "\r\n", media_type="text/calendar", headers={"Content-Disposition": 'attachment; filename="site-visits.ics"'})


# ------------------------------------------------------------------ one tender

STOP = set("the of and for to in a an on at by with from supply delivery provision tender proposed lot works services goods".split())


def _words(title: str) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", (title or "").lower()) if w not in STOP}


@router.get("/market/{mid}")
def tender_page(request: Request, mid: int, msg: str = ""):
    org = request.state.org_id
    with session_scope() as s:
        t = _get(s, mid)
        r = market.row(t, market.watched_ids(s, org), market.mine_map(s, org))
        A = MarketAward
        ent = None
        if t.entity:
            n, v = s.query(func.count(A.id), func.sum(A.value)).filter(A.entity == t.entity).one()
            top = s.query(A.supplier, func.count(A.id), func.sum(A.value)).filter(A.entity == t.entity).group_by(A.supplier).order_by(func.count(A.id).desc()).limit(5).all()
            recent = s.query(A).filter(A.entity == t.entity).order_by(A.awarded_on.desc().nullslast()).limit(6).all()
            ent = dict(n=n or 0, v=v or 0, top=top, recent=recent,
                       open=s.query(MarketTender).filter(MarketTender.entity == t.entity, MarketTender.active.is_(True), MarketTender.id != t.id).count())
        words = _words(t.title)
        similar, values = [], []
        if words:
            cand = s.query(A).filter(A.sector == t.sector) if t.sector and t.sector != "other" else s.query(A)
            from sqlalchemy import or_
            cand = cand.filter(or_(*[A.title.ilike(f"%{w}%") for w in list(words)[:6]])).limit(3000).all()
            scored = sorted(((len(words & _words(a.title)), a) for a in cand), key=lambda x: (-x[0], x[1].awarded_on or ""), reverse=False)
            similar = [a for sc, a in scored if sc >= max(2, min(3, len(words) // 2))][:8]
            values = sorted(a.value for sc, a in scored if sc >= max(2, min(3, len(words) // 2)) and a.value)
        files = {f.doc_key: f for f in s.query(MarketFile).filter_by(market_tender_id=t.id).all()}
        reading = s.query(Task).filter(Task.kind == "market_read", Task.status.in_(["pending", "running"])).all()
        reading = any((x.payload or {}).get("market_id") == t.id for x in reading)
        return render(request, "office/market_tender.html", r=r, t=t, ent=ent, similar=similar, msg=msg, files=files, reading=reading,
                      price=dict(n=len(values), median=statistics.median(values), low=values[0], high=values[-1]) if len(values) >= 3 else None,
                      money=market.money, sector_label=market.SECTOR_LABEL, fname=_fname)


def _fname(d: dict) -> str:
    n = re.sub(r"[^A-Za-z0-9._-]+", "_", d.get("name") or "document")[:120]
    return n if re.search(r"\.[A-Za-z0-9]{2,5}$", n) else n + ".pdf"


@router.get("/market/{mid}/files/{key}/{name}")
def tender_file(request: Request, mid: int, key: str, name: str, download: int = 0):
    with session_scope() as s:
        t = _get(s, mid)
        d = market.doc_of(t, key)
        if not d:
            raise HTTPException(404, "No such document on this tender")
        try:
            f = market.fetch_doc(s, t, key)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except Exception as e:
            raise HTTPException(502, f"The portal did not return this document ({type(e).__name__}). Try again later, or open the original: {d['url']}")
        path, fname = f.path, _fname(d)
    ext = os.path.splitext(fname)[1].lower()
    media = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".doc": "application/msword",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xls": "application/vnd.ms-excel", ".zip": "application/zip"}.get(ext, "application/octet-stream")
    with open(path, "rb") as fh:
        if fh.read(4) == b"%PDF":
            media = "application/pdf"
    return FileResponse(path, media_type=media, filename=fname, content_disposition_type="attachment" if download else "inline")


@router.post("/market/{mid}/watch")
def watch(request: Request, mid: int, on: str = Form("1"), back: str = Form("")):
    org = request.state.org_id
    with session_scope() as s:
        _get(s, mid)
        w = s.query(MarketWatch).filter_by(org_id=org, market_tender_id=mid).first()
        if on == "1" and not w:
            s.add(MarketWatch(org_id=org, market_tender_id=mid, added_by=_actor(request)))
            office.audit(s, org, _actor(request), "market.watch", market_tender=mid)
        elif on != "1" and w:
            s.delete(w)
            office.audit(s, org, _actor(request), "market.unwatch", market_tender=mid)
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else f"/market/{mid}", status_code=303)


@router.post("/market/{mid}/read")
def read_now(request: Request, mid: int):
    from .preparation import enqueue
    with session_scope() as s:
        _get(s, mid)
        if not any((x.payload or {}).get("market_id") == mid for x in s.query(Task).filter(Task.kind == "market_read", Task.status.in_(["pending", "running"])).all()):
            enqueue(s, "market_read", None, {"market_id": mid})
    return RedirectResponse(f"/market/{mid}?msg=" + quote("Studio is reading the tender's documents. Refresh in a minute."), status_code=303)


@router.post("/market/{mid}/adopt")
def adopt(request: Request, mid: int):
    """Take a published tender into My tenders: one tender record for the office (the same reference is never taken
    twice), its documents fetched from the portal and read by Studio. The bidding company is chosen afterwards."""
    if request.state.role == "viewer":
        raise HTTPException(403, "Viewers cannot add tenders")
    with session_scope() as s:
        tid, existed = take_into_office(s, request.state.org_id, mid, _actor(request))
    if existed:
        return RedirectResponse(f"/opportunities/{tid}?msg=" + quote("This tender is already in your tenders."), status_code=303)
    return RedirectResponse(f"/opportunities/{tid}?msg=" + quote("Added to your tenders. Studio is fetching the tender documents from the portal and will read them; choose the bidding company below."), status_code=303)


def norm_ref(v: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (v or "").lower())


def take_into_office(s, org: int, mid: int, actor: str) -> tuple[int, bool]:
    """(the office's tender id, whether it already existed). Shared by Opportunities and the AutoCompile wizard."""
    from .preparation import enqueue
    m = _get(s, mid)
    existing = market.mine_map(s, org).get(mid)
    if not existing and m.reference and norm_ref(m.reference):
        ref = norm_ref(m.reference)
        existing = next((t.id for t in s.query(Tender).filter_by(org_id=org).all()
                         if norm_ref(t.reference) == ref and not (t.office or {}).get("superseded_by")), None)
        if existing:
            t = s.get(Tender, existing)
            t.office = dict(t.office or {}, market_id=mid)
    if existing:
        return existing, True
    t = Tender(org_id=org, title=(m.title.title() if m.title.isupper() else m.title)[:500], reference=m.reference, status="notice",
               office=dict(shortlisted=True, market_id=mid, procuring_entity=m.entity, closing_date=m.closes_on, sector=OFFICE_SECTOR.get(m.sector or "other"),
                           source="AutoBonds tender feed", fetching=True, notice=f"Published {office.fmt_date(office.parse_date(m.published_on))}; "
                           f"{m.category or ''} · {m.method or ''}".strip()))
    s.add(t)
    s.flush()
    if not s.query(MarketWatch).filter_by(org_id=org, market_tender_id=mid).first():
        s.add(MarketWatch(org_id=org, market_tender_id=mid, added_by=actor))
    enqueue(s, "market_adopt", None, {"tender_id": t.id, "market_id": mid})
    office.audit(s, org, actor, "market.adopt", tender=t.id, market_id=mid)
    return t.id, False


def adopt_documents(tid: int, mid: int, progress=None) -> int:
    """Worker: copy the tender's documents from the portal into the office's tender and start reading it."""
    from .documents import store_upload
    from .preparation import enqueue
    with session_scope() as s:
        m = s.get(MarketTender, mid)
        docs = [d for d in m.documents or [] if not market.SKIP_TYPES.search(d["type"] or "")]
        got = []
        for d in docs:
            try:
                f = market.fetch_doc(s, m, d["key"])
                got.append((_fname(d), f.path))
            except Exception as e:
                if progress:
                    progress(f"{d['name']}: {type(e).__name__}")
    n = 0
    for name, path in got:
        with open(path, "rb") as fh:
            store_upload("tender", tid, name, fh.read())
        n += 1
    with session_scope() as s:
        t = s.get(Tender, tid)
        o = dict(t.office or {})
        o["fetching"] = False
        o["fetched"] = dict(n=n, of=len(got) if got else 0, at=datetime.now(timezone.utc).isoformat()[:16])
        t.office = o
        if n:
            enqueue(s, "ingest_tender", None, {"tender_id": tid})
            t.status = "analysing"
    return n
