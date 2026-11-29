"""Build 7 — Cost intelligence: browsable rate books, the price library of individual observations, and a comparable,
transparent construction price index. Nothing here re-prices anything or writes observations; it reads the records
the QS engine, the Market Agent and the price-list imports already keep."""
import csv
import io
import re
import statistics
from datetime import date
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request

from . import pricelib
from .db import session_scope
from .models import EvidenceRef, PriceObservation, QsRun, RateBook

router = APIRouter()
DITTO = re.compile(r"^\s*(ditto|do\.?|-do-|“|\")\s*$", re.I)


def render(request, name, **ctx):
    from .main import page
    return page(request, name, **ctx)


# ------------------------------------------------------------------ rate books

@lru_cache(maxsize=12)
def _entries(path: str, sha: str) -> tuple:
    """Every priced row of a rate book: (sheet, row, code, description as written, resolved description, unit,
    {column: rate}, category). 'Ditto' descriptions resolve to the line above for search, the original kept."""
    out = []
    if path.lower().endswith(".csv"):
        text = open(path, "rb").read().decode("utf-8-sig", errors="replace")
        sheets = [("CSV", list(csv.reader(io.StringIO(text))))]
    else:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = [(name, [list(r) for r in wb[name].iter_rows(values_only=True)]) for name in wb.sheetnames]
        wb.close()
    for name, rows in sheets:
        head_i = None
        for i, r in enumerate(rows[:20]):
            low = [str(c).strip().lower() if c is not None else "" for c in r]
            if any("desc" in c for c in low) and any(c == "unit" or c.startswith("unit") for c in low):
                head_i = i
                break
        if head_i is None:
            continue
        head = [str(c).strip() if c is not None else "" for c in rows[head_i]]
        low = [h.lower() for h in head]
        di = next(i for i, h in enumerate(low) if "desc" in h)
        ui = next(i for i, h in enumerate(low) if h == "unit" or h.startswith("unit"))
        ci = next((i for i, h in enumerate(low) if h in ("code", "item", "ref", "item no", "item code", "table id") or h.startswith("code")), None)
        rate_cols = [i for i, h in enumerate(head) if i > ui and h and not re.match(r"(?i)^(notes?|handbook page|page|source pdf|table id)$", h)]
        if not rate_cols:
            rate_cols = [i for i, h in enumerate(low) if "rate" in h or "price" in h]
        category, last = "", ""
        for rn, r in enumerate(rows[head_i + 1:], start=head_i + 2):
            cells = list(r) + [None] * (len(head) - len(r))
            desc = str(cells[di]).strip() if cells[di] is not None else ""
            rates = {}
            for i in rate_cols:
                v = cells[i] if i < len(cells) else None
                if isinstance(v, (int, float)):
                    rates[head[i]] = float(v)
                elif isinstance(v, str) and re.fullmatch(r"[\d,]+(\.\d+)?", v.strip()):
                    rates[head[i]] = float(v.replace(",", ""))
            if not rates:
                first = next((str(c).strip() for c in cells if c not in (None, "")), "")
                if first and not desc.lower().startswith("sample"):
                    category = first[:120]
                continue
            resolved = last if DITTO.match(desc) and last else desc
            if not DITTO.match(desc) and desc:
                last = desc
            out.append((name, rn, str(cells[ci]).strip() if ci is not None and cells[ci] is not None else "", desc, resolved,
                        str(cells[ui]).strip() if cells[ui] is not None else "", rates, category))
    return tuple(out)


@router.get("/rate-books")
def rate_books(request: Request):
    from . import qs
    with session_scope() as s:
        books = s.query(RateBook).filter_by(org_id=request.state.org_id).order_by(RateBook.id.desc()).all()
        qs.refresh_regions(books)
        rows = []
        for b in books:
            try:
                n = len(_entries(b.path, b.sha256))
            except Exception:  # noqa: BLE001
                n = None
            used = s.query(QsRun).filter_by(rate_book_id=b.id).count()
            same = [x.id for x in books if x.sha256 == b.sha256 and x.id != b.id]
            rows.append(dict(b=b, n=n, used=used, same=same))
        return render(request, "office/rate_books.html", rows=rows)


@router.get("/rate-books/{rid}")
def rate_book(request: Request, rid: int, q: str = "", region: str = "", cat: str = "", p: int = 1, compare: int = 0):
    with session_scope() as s:
        b = s.get(RateBook, rid)
        if not b or b.org_id != request.state.org_id:
            raise HTTPException(404)
        try:
            entries = _entries(b.path, b.sha256)
        except Exception as e:  # noqa: BLE001
            return render(request, "office/rate_book.html", b=b, error=f"This rate book could not be read ({e.__class__.__name__}).", rows=[], cols=[],
                          cats=[], q=q, region=region, cat=cat, p=1, pages=1, total=0, compare=compare)
        cols = []
        for e in entries:
            for k in e[6]:
                if k not in cols:
                    cols.append(k)
        cats = sorted({e[7] for e in entries if e[7]})
        words = [w for w in re.findall(r"[a-z0-9]+", q.lower())]
        rows = [e for e in entries if (not cat or e[7] == cat) and all(w in (e[2] + " " + e[4] + " " + e[5] + " " + e[7]).lower() for w in words)]
        if region and region in cols:
            rows = [e for e in rows if region in e[6]]
        per = 50
        pages = max(1, (len(rows) + per - 1) // per)
        p = max(1, min(p, pages))
        runs = s.query(QsRun).filter_by(rate_book_id=b.id).order_by(QsRun.id.desc()).limit(10).all()
        return render(request, "office/rate_book.html", b=b, rows=rows[(p - 1) * per:p * per], total=len(rows), cols=cols, cats=cats, q=q, region=region,
                      cat=cat, p=p, pages=pages, compare=compare, runs=runs, error=None, ditto=DITTO)


# ------------------------------------------------------------------ price library

SOURCE_LABEL = {"web": "Public market price", "supplier_catalogue": "Supplier catalogue", "supplier_quote": "Supplier quote",
                "contractor_rate": "Our price list", "approved_tender_rate": "Our QS-approved rate"}
BASIS_LABEL = {"supply": "Supply only", "supply_and_fix": "Supply and fix", "rate": "Complete bill rate"}


def _flags(o: PriceObservation, dup_keys: set) -> list:
    f = []
    if not pricelib.is_fresh(o):
        f.append(("review", "Stale"))
    if (o.key, o.unit, round(o.price, 2), o.supplier or "", o.observed_on) in dup_keys:
        f.append(("neutral", "Duplicate"))
    if not o.unit or o.vat_as_given in (None, "unknown"):
        f.append(("review", "Basis incomplete"))
    return f


@router.get("/price-library")
def price_library(request: Request, tab: str = "all", q: str = "", basis: str = "", p: int = 1, msg: str = "", err: str = "", preview: int = 0,
                  pbasis: str = "", note: str = "", n: int = 0, obs: int = 0):
    from .models import CataloguePublication
    org = request.state.org_id
    with session_scope() as s:
        qry = pricelib.visible(s, org)
        if tab == "ours":
            qry = qry.filter(PriceObservation.org_id == org, PriceObservation.scope == "private")
        elif tab == "public":
            qry = qry.filter(PriceObservation.source == "web", PriceObservation.scope.in_(pricelib.SHARED_SCOPES))
        elif tab == "suppliers":
            qry = qry.filter(PriceObservation.source.in_(["supplier_catalogue", "supplier_quote"]))
        if basis:
            qry = qry.filter(PriceObservation.price_basis == basis)
        for w in re.findall(r"[a-z0-9]+", q.lower()):
            qry = qry.filter(PriceObservation.description.ilike(f"%{w}%"))
        allrows = qry.order_by(PriceObservation.observed_on.desc(), PriceObservation.id.desc()).all()
        seen, dups = set(), set()
        for o in allrows:
            k = (o.key, o.unit, round(o.price, 2), o.supplier or "", o.observed_on)
            (dups.add(k) if k in seen else seen.add(k))
        per = 50
        pages = max(1, (len(allrows) + per - 1) // per)
        p = max(1, min(p, pages))
        rows = []
        for o in allrows[(p - 1) * per:p * per]:
            ev = s.get(EvidenceRef, o.evidence_id) if o.evidence_id else None
            rows.append(dict(o=o, url=ev.url if ev else None, ev=ev, flags=_flags(o, dups)))
        counts = dict(all=pricelib.visible(s, org).count(), ours=s.query(PriceObservation).filter_by(org_id=org, scope="private").count(),
                      public=pricelib.visible(s, org).filter(PriceObservation.source == "web").count(),
                      suppliers=pricelib.visible(s, org).filter(PriceObservation.source.in_(["supplier_catalogue", "supplier_quote"])).count())
        lists = (s.query(EvidenceRef).filter(EvidenceRef.kind.in_(["price_list", "supplier_catalogue", "supplier_catalogue_private"]))
                 .filter((EvidenceRef.org_id == org) | (EvidenceRef.org_id.is_(None))).order_by(EvidenceRef.id.desc()).limit(30).all())
        uplift = pricelib.org_settings(s, org).get("supply_only_uplift_pct", 0)
        pubs = {x.evidence_id: x for x in s.query(CataloguePublication).filter_by(org_id=org, withdrawn_at=None).all()}
        return render(request, "office/price_library.html", tab=tab, q=q, basis=basis, rows=rows, counts=counts, p=p, pages=pages, total=len(allrows),
                      labels=SOURCE_LABEL, blabels=BASIS_LABEL, lists=lists, uplift=uplift, pubs=pubs, pub_basis=pricelib.PUBLICATION_BASIS,
                      preview=dict(id=preview, basis=pbasis, note=note, n=n), msg=msg, err=err, obs=obs)


# ------------------------------------------------------------------ price index (comparable groups only)

def index_groups(s, org: int, q: str = "", region: str = "", basis: str = "", category: str = "") -> list:
    """Groups of genuinely comparable observations: same normalised item and specification, same unit, same price
    basis (supply / supply and fix / bill rate), same region and same visibility. A repeated observation of the same
    source on the same day is counted once. Fewer than three independent observations or one source only = insufficient."""
    qry = pricelib.visible(s, org)
    for w in re.findall(r"[a-z0-9]+", q.lower()):
        qry = qry.filter(PriceObservation.description.ilike(f"%{w}%"))
    if region:
        qry = qry.filter(PriceObservation.region == region)
    if basis:
        qry = qry.filter(PriceObservation.price_basis == basis)
    groups: dict = {}
    for o in qry.order_by(PriceObservation.observed_on).limit(8000).all():
        if category and (o.category or "") != category:
            continue
        spec = tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in (o.spec or {}).items()))
        g = groups.setdefault((o.key, o.unit, o.price_basis, o.region or "", o.scope, spec), dict(
            key=o.key, hint=o.hint, unit=o.unit, basis=o.price_basis, region=o.region, scope=o.scope, spec=o.spec, obs=[], seen=set()))
        ident = (o.supplier or o.evidence_id or o.source, o.observed_on, round(o.price, 2))
        if ident in g["seen"]:
            g.setdefault("dups", 0)
            g["dups"] = g.get("dups", 0) + 1
            continue
        g["seen"].add(ident)
        g["obs"].append(o)
    out = []
    for gid, g in enumerate(groups.values()):
        prices = [o.price for o in g["obs"]]
        srcs = {o.supplier or (o.evidence_id and f"ev{o.evidence_id}") or o.source for o in g["obs"]}
        months: dict = {}
        for o in g["obs"]:
            months.setdefault(o.observed_on[:7], []).append(o.price)
        trend = [(m, round(statistics.median(v), 2), len(v)) for m, v in sorted(months.items())][-12:]
        ages = [(date.today() - date.fromisoformat(o.observed_on[:10])).days for o in g["obs"] if re.match(r"\d{4}-\d{2}-\d{2}", o.observed_on)]
        spread = (max(prices) / min(prices)) if prices and min(prices) > 0 else None
        out.append(dict(id=f"{abs(hash((g['key'], g['unit'], g['basis'], g['region'], g['scope']))) % 10**9}", hint=g["hint"], unit=g["unit"], basis=g["basis"],
                        region=g["region"], scope=g["scope"], spec=g["spec"], n=len(prices), sources=len(srcs), dups=g.get("dups", 0),
                        median=round(statistics.median(prices), 2), low=min(prices), high=max(prices),
                        first=min(o.observed_on for o in g["obs"]), latest=max(o.observed_on for o in g["obs"]),
                        age=min(ages) if ages else None, insufficient=len(prices) < 3 or len(srcs) < 2,
                        wide=bool(spread and spread > 2.5), trend=trend, obs=sorted(g["obs"], key=lambda o: o.observed_on, reverse=True),
                        handbook=any(o.source == "approved_tender_rate" for o in g["obs"])))
    out.sort(key=lambda r: (r["insufficient"], -r["n"], r["hint"]))
    return out


@router.get("/price-index")
def price_index(request: Request, q: str = "", region: str = "", basis: str = "", category: str = "", item: str = ""):
    with session_scope() as s:
        rows = index_groups(s, request.state.org_id, q, region, basis, category)
        regions = sorted({r for (r,) in pricelib.visible(s, request.state.org_id).with_entities(PriceObservation.region).distinct() if r})
        cats = sorted({c for (c,) in pricelib.visible(s, request.state.org_id).with_entities(PriceObservation.category).distinct() if c})[:60]
        sel = next((r for r in rows if r["id"] == item), None) or (rows[0] if rows else None)
        return render(request, "office/price_index.html", rows=rows[:200], sel=sel, q=q, region=region, basis=basis, category=category,
                      regions=regions, cats=cats, blabels=BASIS_LABEL, labels=SOURCE_LABEL)


@router.get("/rate-books/{rid}/file")
def rate_book_file(request: Request, rid: int):
    from fastapi.responses import FileResponse
    with session_scope() as s:
        b = s.get(RateBook, rid)
        if not b or b.org_id != request.state.org_id:
            raise HTTPException(404)
        return FileResponse(b.path, filename=b.filename)
