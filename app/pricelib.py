"""ONE STUDIO build 2b: the Price Library and Construction Price Index.

Every BoQ line goes down one ladder; the first source that fits wins:
  1. the contractor's own rates (private price lists, quotes, QS-approved rates from earlier tenders)
  2. the rate book (Costs Handbook) — done deterministically by the QS engine
  3. market prices: the Price Library first (shared web prices, supplier catalogues), the Market Agent only for what
     the library cannot answer — and identical lines are searched once.

Researching an item once improves every later matching line and every future tender: each usable market price, each
imported price list and each QS-approved rate is kept as a dated, source-linked PriceObservation.

Scope: public web prices and supplier catalogues are 'shared' (every organisation; the Construction Price Index);
a contractor's quotes, price lists and approved rates are 'private' (that organisation only; never in the shared index).
The QS approves every price before it reaches the bill; the engine prices; ONE STUDIO keeps the knowledge.
"""
import csv
import hashlib
import io
import json
import os
import re
import statistics
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_

from . import qs
from .config import settings
from .db import session_scope
from .models import EvidenceRef, Job, MarketSearch, Organisation, PriceObservation, QsRun, Tender

VOLATILE = re.compile(r"\b(steel|reinforcement|rebar|bars?|brc|mesh|cement|cable|copper|bitumen|diesel|fuel|timber|"
                      r"aggregate|ballast|sand)\b", re.I)
FRESH_DAYS = {"web": 90, "supplier_catalogue": 90, "supplier_quote": 60, "contractor_rate": 365, "approved_tender_rate": 365}
DEFAULT_UPLIFT = 0.0
MAX_RESEARCH = 20  # Market Agent lines per search (cost control)
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "as", "c/w", "approved", "equivalent", "equal",
         "complete", "similar", "including", "all", "necessary", "type", "no", "nr"}


PRODUCT = re.compile(
    r"\b(fittings?|luminaires?|lamps?|led|bulbs?|batten|socket|switch(es)?|mcbs?|rccbs?|isolators?|consumer unit|"
    r"distribution board|cables?|conduits?|trunking|poles?|flood ?lights?|highmast|solar|photovoltaic|pv|inverters?|batter(y|ies)|"
    r"cameras?|cctv|surveillance|pumps?|tanks?|valves?|taps?|basins?|water closets?|wc|urinals?|sinks?|showers?|doors?|locks?|"
    r"hinges?|ironmongery|transformers?|meters?|earth(ing)? rods?|fans?|extractors?|air ?condition\w*|cookers?|refrigerat\w*|"
    r"cold room|freezers?|fire extinguishers?|hose reels?|alarms?|detectors?|contactors?|photocell|breakers?|sockets?|"
    r"gate valve|union|elbow|tee|reducer|bib ?cock|cistern|mirror|towel rail|signage|bollard)\b"
    r"|or approved equal|or equivalent", re.I)
BRAND = re.compile(r"\b(?:as|by)\s+(?:[A-Z][A-Za-z]+|[A-Z]{2,})\b")  # "as Schneider", "as MK Logic", "by THORN" (case matters)
WORK = re.compile(
    r"\b(screeds?|plaster\w*|render\w*|backings?|formwork|shuttering|concrete|excavat\w*|fillings?|hardcore|blinding|"
    r"masonry|walling|brick\w*|block ?work|paint\w*|emulsion|skim\w*|terrazzo|granolithic|tiling|laid|pointing|"
    r"damp.?proof|reinforcement|cart away|ramm\w*|compact\w*|backfill\w*|demoli\w*|grout\w*|waterproof\w*|"
    r"treads|risers|soffits?|beds?|surface bed)\b", re.I)
PRODUCT_UNITS = {"nr", "no", "item", "set", "pair", "each"}


def line_kind(ln: dict) -> str:
    """'product' — a shop or supplier price means something (fittings, equipment, cable, sanitary ware, named brands);
    'work' — the rate is mostly labour and method (screeds, plaster, formwork, concrete…): a web price for the
    material is not the cost of the finished work, so it needs a QS rate or a build-up, not a market search."""
    t = " ".join([ln.get("description") or "", ln.get("search_hint") or ""])
    if PRODUCT.search(t) or BRAND.search(t):
        return "product"
    if WORK.search(t):
        return "work"
    return "product" if (ln.get("unit") or "").lower() in PRODUCT_UNITS else "work"


def norm_key(text: str) -> str:
    t = re.sub(r"^\s*(?:[ivx]+|[a-z])\s*[).]\s*", "", (text or "").lower())
    t = re.sub(r"[^a-z0-9.]+", " ", t)
    return " ".join(w for w in t.split() if w not in _STOP)[:300]


def _words(text: str) -> set:
    return set(norm_key(text).split())


def fresh_days(obs_source: str, text: str) -> int:
    d = FRESH_DAYS.get(obs_source, 90)
    if obs_source in ("web", "supplier_catalogue", "supplier_quote") and VOLATILE.search(text or ""):
        d = min(d, 30)  # steel, cement, cable … move fast
    return d


def is_fresh(o: PriceObservation, today: date | None = None) -> bool:
    today = today or date.today()
    try:
        seen = date.fromisoformat(o.observed_on[:10])
    except ValueError:
        return False
    return (today - seen).days <= fresh_days(o.source, o.description)


def visible(s, org_id: int):
    return s.query(PriceObservation).filter(or_(PriceObservation.scope.in_(SHARED_SCOPES), PriceObservation.org_id == org_id))


def org_settings(s, org_id: int) -> dict:
    o = s.get(Organisation, org_id)
    return dict(o.settings or {}) if o else {}


def engine_policy(s, org_id: int) -> dict:
    """The organisation's market-price policy, sent with every pricing run (the engine itself serves everyone)."""
    st = org_settings(s, org_id)
    return {"market_prices": {"supply_only_uplift_pct": float(st.get("supply_only_uplift_pct", DEFAULT_UPLIFT)),
                              "vat_pct": 16.0, "max_age_days": 90}}


# ------------------------------------------------------------------ engine helpers

def describe(items: list[dict]) -> list[dict]:
    if not items:
        return []
    return qs._call("POST", "/v1/qs/describe", json={"items": items}, timeout=120).json()["items"]


def open_lines(service_id: str, statuses: str = "none,closest") -> tuple[list[dict], dict]:
    r = qs._call("GET", f"/v1/boq/{service_id}/sourcing", params={"status": statuses}, timeout=60).json()
    return r["items"], r.get("rate_basis") or {}


# ------------------------------------------------------------------ matching

def _spec_fit(line_spec: dict, obs_spec: dict) -> float | None:
    """None = incompatible (a size, amp or class that differs); otherwise a bonus for each attribute that agrees and a
    penalty for each the line has but the price does not state."""
    score = 0.0
    for k, v in (line_spec or {}).items():
        if k in (obs_spec or {}):
            if sorted(obs_spec[k]) != sorted(v):
                return None
            score += 0.1
        else:
            score -= 0.15
    return score


def score(line: dict, o: PriceObservation, region: str | None) -> float | None:
    if (o.unit or "") != (line.get("unit") or ""):
        return None
    fit = _spec_fit(line.get("spec") or {}, o.spec or {})
    if fit is None:
        return None
    lk = norm_key(line.get("search_hint") or line.get("description") or "")
    if lk and lk == o.key:
        base = 1.0
    else:
        a, b = _words(line.get("search_hint") or ""), set((o.key or "").split())
        if not a or not b:
            return None
        base = len(a & b) / len(a | b)
        if base < 0.45:
            return None
    bonus = 0.05 if region and o.region == region else 0.0
    bonus += 0.05 if o.approval == "qs_approved" else 0.0
    return round(base + fit + bonus, 3)


def find_for_lines(s, org_id: int, lines: list[dict], region: str | None) -> dict:
    """item_id -> ranked fresh matches [(score, obs)]."""
    obs = [o for o in visible(s, org_id).all() if is_fresh(o)]
    out = {}
    for ln in lines:
        ranked = sorted(((sc, o) for o in obs if (sc := score(ln, o, region)) is not None), key=lambda x: (-x[0], -x[1].id))
        if ranked:
            out[ln["item_id"]] = ranked[:6]
    return out


def suggestion(matches: list) -> dict | None:
    """Median of the best-scoring group (same wording), with the sources it rests on."""
    if not matches:
        return None
    top = matches[0][0]
    group = [o for sc, o in matches if sc >= top - 0.1]
    prices = [o.price for o in group]
    spread = max(prices) / min(prices) if min(prices) > 0 else None
    return {"price": round(statistics.median(prices), 2), "n": len(prices), "low": min(prices), "high": max(prices),
            "spread": round(spread, 1) if spread else None, "agree": bool(spread and spread <= 2.0),
            "ids": [o.id for o in group], "basis": "complete rate" if all(o.price_basis == "rate" for o in group) else
            ("supply and fix" if all(o.price_basis in ("supply_and_fix", "rate") for o in group) else "supply")}


# ------------------------------------------------------------------ proposals for a workspace

def proposals(job_id: int, org_id: int) -> dict:
    """Open lines of the latest run (no rate / closest), each with what the library already knows."""
    with session_scope() as s:
        run = qs.latest_run(s, job_id, completed=True)
        if not run:
            return {"lines": [], "searches": []}
        lines, basis = open_lines(run.service_id)
        items = {i["id"]: i for i in qs.items(run.service_id, "none,closest")}
        found = find_for_lines(s, org_id, lines, run.region)
        out = []
        for ln in lines:
            it = items.get(ln["item_id"], {})
            m = found.get(ln["item_id"], [])
            out.append(dict(line=ln, kind=line_kind(ln), stake=qs.at_stake(it) if it else 0, matches=[
                dict(id=o.id, score=sc, price=o.price, unit=o.unit, supplier=o.supplier, source=o.source, scope=o.scope,
                     observed_on=o.observed_on, description=o.description[:140], basis=o.price_basis, approval=o.approval,
                     url=(s.get(EvidenceRef, o.evidence_id).url if o.evidence_id and s.get(EvidenceRef, o.evidence_id) else None))
                for sc, o in m[:3]], suggested=suggestion(m)))
        out.sort(key=lambda x: (not x["matches"], -x["stake"]))
        searches = [dict(id=m.id, state=m.state, ingested=m.ingested, lines=len(m.groups or {}), cost=search_cost(m.tokens),
                         covers=sum(len(v) for v in (m.groups or {}).values()), tokens=m.tokens or {}, error=m.error,
                         created_at=m.created_at, created_by=m.created_by)
                    for m in s.query(MarketSearch).filter_by(job_id=job_id).order_by(MarketSearch.id.desc()).all()]
        return {"lines": out, "rate_basis": basis, "searches": searches, "run_id": run.id}


# ------------------------------------------------------------------ Market Agent (research) — batched

def batch(lines: list[dict]) -> dict:
    """Identical wording + unit + spec = one search. Returns representative item_id -> [all item_ids]."""
    groups: dict = {}
    for ln in lines:
        k = (norm_key(ln.get("search_hint") or ""), ln.get("unit"), json.dumps(ln.get("spec") or {}, sort_keys=True))
        groups.setdefault(k, []).append(ln["item_id"])
    return {ids[0]: ids for ids in groups.values()}


FAMILY_MAX = 6


def family_key(ln: dict) -> tuple:
    """The same product in different sizes or ratings: wording without its numbers, same unit, same kinds of spec."""
    words = [w for w in norm_key(ln.get("search_hint") or "").split() if not re.search(r"\d", w)]
    return (" ".join(words), ln.get("unit"), tuple(sorted((ln.get("spec") or {}).keys())))


def families(lines: list[dict], groups: dict) -> dict:
    """Identical-line groups (from batch) gathered into product families: lead representative -> sibling
    representatives. One web search then prices the whole family; each size still gets its own prices."""
    by_id = {ln["item_id"]: ln for ln in lines}
    fam: dict = {}
    for rep in groups:
        k = family_key(by_id[rep])
        if not k[0]:
            fam[(rep,)] = [rep]
            continue
        fam.setdefault(k, []).append(rep)
    out = {}
    for reps in fam.values():
        for i in range(0, len(reps), FAMILY_MAX):
            chunk = reps[i:i + FAMILY_MAX]
            out[chunk[0]] = chunk[1:]
    return out


def research(job_id: int, org_id: int, user: str | None, item_ids: list[str] | None = None, max_lines: int = MAX_RESEARCH) -> int:
    """Search the web for the open lines the library cannot answer (or the chosen ones), one search per group of
    identical lines, highest money at stake first."""
    with session_scope() as s:
        run = qs.latest_run(s, job_id, completed=True)
        if not run:
            raise ValueError("Price the BoQ first")
        if s.query(MarketSearch).filter_by(job_id=job_id, state="running").first():
            raise ValueError("A market search is already running for this workspace")
        lines, _ = open_lines(run.service_id)
        found = find_for_lines(s, org_id, lines, run.region)
        stake = {i["id"]: qs.at_stake(i) for i in qs.items(run.service_id, "none,closest")}
        # by default only product lines the library cannot answer; the QS can tick any line to search it anyway
        todo = [ln for ln in lines if (ln["item_id"] in item_ids if item_ids else
                                      ln["item_id"] not in found and line_kind(ln) == "product")]
        todo.sort(key=lambda ln: -stake.get(ln["item_id"], 0))
        groups = batch(todo)
        fams = families(todo, groups)
        leads = list(fams)[:max_lines]  # one web search per family, highest stake first
        reps = leads
        if not reps:
            raise ValueError("Nothing to search: every open product line already has a library price. Workmanship lines "
                             "(screeds, plaster, formwork …) need a QS rate or build-up; tick a line to search it anyway.")
        run_id, sid = run.id, run.service_id
    qs._call("POST", f"/v1/boq/{sid}/market/run", timeout=60,
             json={"item_ids": leads, "max_lines": len(leads), "families": {l: fams[l] for l in leads if fams[l]}})
    covered = {l: [x for r in [l] + fams[l] for x in groups[r]] for l in leads}
    with session_scope() as s:
        ms = MarketSearch(job_id=job_id, run_id=run_id, service_id=sid, groups=covered, created_by=user)
        s.add(ms)
        s.flush()
        return ms.id


def poll(search_id: int, org_id: int) -> dict:
    """Check a running search; when the Market Agent has finished, every usable price joins the Price Library."""
    with session_scope() as s:
        ms = s.get(MarketSearch, search_id)
        if ms.state != "running":
            return {"state": ms.state}
        sid, groups, job_id = ms.service_id, ms.groups, ms.job_id
        job = s.get(Job, job_id)
        region = qs.latest_run(s, job_id, completed=True).region if qs.latest_run(s, job_id, completed=True) else None
        tender_id = job.tender_id
    st = qs._call("GET", f"/v1/boq/{sid}/market", timeout=60).json()
    run = st.get("run") or {}
    state = run.get("state")
    if state in ("queued", "running"):
        with session_scope() as s:
            s.get(MarketSearch, search_id).tokens = run.get("tokens") or {}
        return {"state": "running", "done": run.get("done"), "total": run.get("total")}
    lines = {ln["item_id"]: ln for ln in open_lines(sid)[0]}
    added = 0
    with session_scope() as s:
        for res in st.get("lines") or []:
            ln = lines.get(res.get("item_id"))
            if not ln:
                continue
            for c in res.get("candidates") or []:
                if not c.get("usable") or not c.get("unit_price"):
                    continue
                ev = EvidenceRef(org_id=None, kind="web_page", title=(c.get("url_title") or c.get("product") or "")[:500] or None,
                                 url=(c.get("url") or "")[:1000] or None, supplier=(c.get("supplier") or "")[:300] or None,
                                 as_of=(c.get("as_of") or "")[:10] or None,
                                 excerpt=f"{c.get('product')} — {c.get('currency', 'KES')} {c.get('price')} ({c.get('sold_as') or 'each'})")
                s.add(ev)
                s.flush()
                s.add(PriceObservation(
                    scope="shared", org_id=None, source="web", description=c.get("product") or ln["description"],
                    hint=ln["search_hint"][:300], key=norm_key(ln["search_hint"]), spec=ln.get("spec") or {}, unit=ln["unit"],
                    price=float(c["unit_price"]), price_as_given=c.get("price"), vat_as_given=c.get("vat"),
                    price_basis="supply_and_fix" if c.get("price_basis") == "supply_and_fix" else "supply",
                    region=(region or "")[:80] or None, supplier=(c.get("supplier") or "")[:300] or None,
                    observed_on=(c.get("as_of") or date.today().isoformat())[:10],
                    category=(ln.get("bill") or "")[:300] or None, tender_id=tender_id, job_id=job_id, item_id=ln["item_id"][:20],
                    evidence_id=ev.id))
                added += 1
        ms = s.get(MarketSearch, search_id)
        ms.state = "failed" if state == "error" else "done"
        ms.ingested, ms.tokens, ms.error = added, run.get("tokens") or {}, run.get("error")
    return {"state": "done", "ingested": added}


# ------------------------------------------------------------------ cost of market searches

def search_cost(tokens: dict) -> dict:
    """Tokens and web-search calls, and their cost when the prices are configured (.env MARKET_PRICE_*; check OpenAI's
    current pricing for the model you use). Without prices, tokens only — never a guessed figure."""
    t = tokens or {}
    tin, tout, calls = t.get("input") or 0, t.get("output") or 0, t.get("web_searches") or 0
    pin, pout = settings.market_price_in, settings.market_price_out
    usd = None
    if pin or pout or settings.market_price_search:
        usd = tin / 1e6 * pin + tout / 1e6 * pout + calls * settings.market_price_search
    return {"tokens": tin + tout, "web_searches": calls, "usd": usd,
            "kes": usd * settings.usd_to_kes if usd is not None and settings.usd_to_kes else None}


def workspace_cost(job_id: int) -> dict:
    with session_scope() as s:
        tok = {"input": 0, "output": 0, "web_searches": 0}
        n = 0
        for m in s.query(MarketSearch).filter_by(job_id=job_id).all():
            n += 1
            for k in tok:
                tok[k] += (m.tokens or {}).get(k) or 0
        spent = s.get(Job, job_id).spent_usd or 0.0
    c = search_cost(tok)
    c.update(searches=n, forms_usd=spent, forms_kes=spent * settings.usd_to_kes if settings.usd_to_kes else None)
    return c


# ------------------------------------------------------------------ accept → the bill (QS decision)

def accept(job_id: int, org_id: int, choices: dict, user: str | None) -> int:
    """choices: item_id -> "obs:<id>" (one price) or "median:<id>,<id>…" (the suggested median). Each goes on the bill
    as a 'market' line through the engine; supply-only prices get the organisation's fixing uplift there."""
    with session_scope() as s:
        run = qs.latest_run(s, job_id, completed=True)
        lines, basis = open_lines(run.service_id, "none,closest,market")
        by_id = {ln["item_id"]: ln for ln in lines}
        vat_in = basis.get("vat_inclusive", True)
        prices = []
        for iid, choice in choices.items():
            ln = by_id.get(iid)
            if not ln or not choice:
                continue
            kind, _, ids = choice.partition(":")
            obs = [o for o in (visible(s, org_id).filter(PriceObservation.id.in_([int(x) for x in ids.split(",") if x.isdigit()])).all())]
            if not obs or any(o.unit != ln["unit"] for o in obs):
                continue
            price = statistics.median([o.price for o in obs]) if kind == "median" else obs[0].price
            if not vat_in:
                price = price / 1.16
            pb = "supply" if all(o.price_basis == "supply" for o in obs) else "supply_and_fix"
            srcs = []
            for o in obs:
                ev = s.get(EvidenceRef, o.evidence_id) if o.evidence_id else None
                srcs.append({"supplier": o.supplier or ("own rate" if o.scope == "private" else None),
                             "url": ev.url if ev else None, "price": o.price, "as_of": o.observed_on})
            prices.append({"item_id": iid, "price": round(price, 2), "unit": ln["unit"], "vat": "incl" if vat_in else "excl",
                           "price_basis": pb, "confidence": 0.8 if len(obs) > 1 or obs[0].approval == "qs_approved" else 0.7,
                           "sources": srcs, "library_ids": [o.id for o in obs]})
        if not prices:
            raise ValueError("Choose a price for at least one line")
        base = dict(prev_id=run.id, sid=run.service_id, rb=run.rate_book_id, region=run.region, doc=run.document_id)
    ans = qs._call("POST", f"/v1/boq/{base['sid']}/market-prices", timeout=600, json={"prices": prices, "force": True}).json()
    with session_scope() as s:
        new = QsRun(job_id=job_id, previous_id=base["prev_id"], rate_book_id=base["rb"], region=base["region"],
                    document_id=base["doc"], action="market", overrides={p["item_id"]: p["price"] for p in prices}, created_by=user)
        qs._apply(new, ans)
        s.add(new)
        s.flush()
        return new.id


# ------------------------------------------------------------------ feedback: approved rates become private knowledge

def record_approved(run_id: int, org_id: int, user: str | None) -> int:
    """When the QS approves a run, every line the QS decided (typed rates, chosen market prices) becomes a private,
    QS-approved rate for this organisation's future tenders. Re-approving replaces the earlier record for the line."""
    with session_scope() as s:
        run = s.get(QsRun, run_id)
        job = s.get(Job, run.job_id)
        sid, job_id, region, tender_id = run.service_id, run.job_id, run.region, job.tender_id
        tender_title = s.get(Tender, tender_id).title
    lines, _ = open_lines(sid, "user,market")
    rates = {i["id"]: i for i in qs.items(sid, "user,market")}
    n = 0
    with session_scope() as s:
        ev = EvidenceRef(org_id=org_id, kind="qs_decision", title=f"QS-approved pricing run {run_id} — {tender_title}"[:500],
                         captured_by=user, excerpt=f"Approved BoQ total; {len(lines)} QS-decided line(s)")
        s.add(ev)
        s.flush()
        for ln in lines:
            it = rates.get(ln["item_id"])
            if not it or not it.get("rate"):
                continue
            s.query(PriceObservation).filter_by(org_id=org_id, job_id=job_id, item_id=ln["item_id"],
                                                source="approved_tender_rate").delete()
            s.add(PriceObservation(
                scope="private", org_id=org_id, source="approved_tender_rate", description=ln["description"][:2000],
                hint=ln["search_hint"][:300], key=norm_key(ln["search_hint"]), spec=ln.get("spec") or {}, unit=ln["unit"],
                price=float(it["rate"]), price_basis="rate", installation_scope="complete bill rate as approved",
                region=(region or "")[:80] or None, observed_on=date.today().isoformat(), approval="qs_approved",
                category=(ln.get("bill") or "")[:300] or None,
                tender_id=tender_id, job_id=job_id, item_id=ln["item_id"], evidence_id=ev.id, created_by=user))
            n += 1
    return n


# ------------------------------------------------------------------ imports: own price lists and supplier catalogues

HEAD = {"description": r"^(description|item|product|product name|name|item description|particulars)$",
        "unit": r"^(unit|uom|units|unit of measure)$", "price": r"^(price|rate|unit price|amount|price \(kes\)|rate \(kes\)|cost)$",
        "vat": r"^(vat|tax|vat incl(usive)?\??)$", "supplier": r"^(supplier|vendor|source)$", "region": r"^(region|branch|location|county)$",
        "spec": r"^(spec|specification|size)$"}


def _rows(data: bytes, filename: str) -> list[dict]:
    if filename.lower().endswith(".csv"):
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
    else:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    for i, r in enumerate(rows[:15]):
        cols = {}
        for j, h in enumerate(r):
            for k, rx in HEAD.items():
                if h is not None and k not in cols and re.match(rx, str(h).strip(), re.I):
                    cols[k] = j
        if {"description", "unit", "price"} <= set(cols):
            out = []
            for row in rows[i + 1:]:
                get = lambda k: row[cols[k]] if k in cols and cols[k] < len(row) else None  # noqa: E731
                if get("description") in (None, "") or get("price") in (None, ""):
                    continue
                try:
                    price = float(str(get("price")).replace(",", "").replace("KES", "").replace("Ksh", "").strip())
                except ValueError:
                    continue
                out.append({k: get(k) for k in cols} | {"price": price})
            return out
    raise ValueError("No header row with Description, Unit and Price (or Rate) found in the first 15 rows")


# Three pricing domains, never mixed:
#   private   a contractor's own price lists, quotes received and approved rates — that organisation only
#   shared    public market observations the Market Agent collected from the web, each linked to its source page
#   supplier  supplier-published catalogues, verified: shared only once someone with authority records that the
#             supplier published them (or authorised their publication)
# A catalogue a contractor uploads is private until it is published that way.
SHARED_SCOPES = ("shared", "supplier")
PUBLICATION_BASIS = {
    "published_by_supplier": "The supplier publishes this catalogue publicly (website, printed price list)",
    "supplier_authorised": "The supplier authorised its publication in writing",
    "uploaded_by_supplier": "Uploaded by the supplier's own account",
}


def catalogue_preview(org_id: int, evidence_id: int) -> dict:
    """Exactly what would become shared if this catalogue were published: the number of prices and the rows themselves
    (descriptions and supplier only — the person checks nothing confidential is in them)."""
    with session_scope() as s:
        ev = s.get(EvidenceRef, evidence_id)
        if not ev or ev.org_id != org_id:
            raise ValueError("Catalogue not found")
        if ev.kind != "supplier_catalogue_private":
            raise ValueError("Only a supplier catalogue can be published; quotes and your own price lists stay private")
        rows = s.query(PriceObservation).filter_by(evidence_id=ev.id, org_id=org_id, source="supplier_catalogue").all()
        return dict(evidence_id=ev.id, title=ev.title, supplier=ev.supplier, prices=len(rows),
                    sample=[dict(description=o.description[:160], unit=o.unit, price=o.price, supplier=o.supplier) for o in rows[:12]])


def publish_catalogue(org_id: int, evidence_id: int, user: str | None, role: str | None, basis: str, note: str,
                      expected_prices: int | None = None) -> int:
    """Move a private catalogue into the verified supplier domain, with its publication authority on record
    (CataloguePublication). Quotes and the contractor's own price lists can never be published. When the person
    published from a preview, the number of prices must still match what they saw."""
    if role not in ("owner", "admin"):
        raise ValueError("Only owners and admins can publish a catalogue")
    if basis not in PUBLICATION_BASIS:
        raise ValueError("Say on what authority the catalogue is published")
    if len(note.strip()) < 10:
        raise ValueError("Record the evidence of that authority (for example the supplier's web address or letter)")
    from .models import CataloguePublication
    with session_scope() as s:
        ev = s.get(EvidenceRef, evidence_id)
        if not ev or ev.org_id != org_id:
            raise ValueError("Catalogue not found")
        if ev.kind != "supplier_catalogue_private":
            raise ValueError("Only a supplier catalogue can be published; quotes and your own price lists stay private")
        rows = s.query(PriceObservation).filter_by(evidence_id=ev.id, org_id=org_id, source="supplier_catalogue").all()
        if expected_prices is not None and expected_prices != len(rows):
            raise ValueError("The catalogue changed since the preview; preview it again")
        pub = CataloguePublication(org_id=org_id, evidence_id=ev.id, supplier=ev.supplier, basis=basis, authority_note=note.strip(),
                                   prices=len(rows), published_by=user or "unknown")
        s.add(pub)
        s.flush()
        s.add(EvidenceRef(org_id=org_id, kind="publication_authority", title=f"Publication of {ev.title}"[:500],
                          supplier=ev.supplier, as_of=date.today().isoformat(), captured_by=user,
                          excerpt=f"{PUBLICATION_BASIS[basis]}. {note.strip()} (publication {pub.id})"[:2000]))
        ev.kind = "supplier_catalogue"
        ev.excerpt = ((ev.excerpt or "") + f"; published by {user} (publication {pub.id})")[:2000]
        for o in rows:
            o.scope, o.org_id = "supplier", None
        return len(rows)


def withdraw_catalogue(org_id: int, publication_id: int, user: str | None, role: str | None, reason: str) -> int:
    """Take a published catalogue out of the shared library: its prices return to the publishing organisation only."""
    if role not in ("owner", "admin"):
        raise ValueError("Only owners and admins can withdraw a catalogue")
    if not reason.strip():
        raise ValueError("Give the reason for withdrawing")
    from datetime import datetime, timezone

    from .models import CataloguePublication
    with session_scope() as s:
        pub = s.get(CataloguePublication, publication_id)
        if not pub or pub.org_id != org_id or pub.withdrawn_at:
            raise ValueError("Publication not found")
        pub.withdrawn_at, pub.withdrawn_by, pub.withdrawn_reason = datetime.now(timezone.utc), user, reason.strip()
        ev = s.get(EvidenceRef, pub.evidence_id)
        if ev:
            ev.kind, ev.org_id = "supplier_catalogue_private", org_id
        n = 0
        for o in s.query(PriceObservation).filter_by(evidence_id=pub.evidence_id, source="supplier_catalogue", scope="supplier").all():
            o.scope, o.org_id = "private", org_id
            n += 1
        return n


def import_list(org_id: int, kind: str, data: bytes, filename: str, user: str | None, supplier: str = "",
                basis: str = "supply", vat_default: str = "incl", region: str | None = None) -> int:
    """kind: 'contractor_rate' (your price list, past rates), 'supplier_quote' (a quote you received) or
    'supplier_catalogue' (a supplier's prices, named as theirs). Every upload is private to the organisation; a
    catalogue becomes shared only through publish_catalogue, with its publication authority recorded."""
    if kind not in ("contractor_rate", "supplier_quote", "supplier_catalogue"):
        raise ValueError("Unknown price list kind")
    if kind == "supplier_catalogue" and not supplier.strip():
        raise ValueError("Name the supplier whose catalogue this is")
    rows = _rows(data, filename)
    if not rows:
        raise ValueError("No priced rows found")
    desc = describe([{"text": str(r["description"]) + (" " + str(r["spec"]) if r.get("spec") else ""), "unit": r.get("unit")} for r in rows])
    shared = False  # contractor uploads are private by default (publish_catalogue moves a catalogue to the supplier domain)
    digest = hashlib.sha256(data).hexdigest()
    folder = os.path.join(settings.storage_dir, "price-lists", "shared" if shared else str(org_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{digest[:12]}_{re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.basename(filename))[:120]}")
    with open(path, "wb") as f:
        f.write(data)
    today = date.today().isoformat()
    with session_scope() as s:
        ev = EvidenceRef(org_id=org_id, kind="supplier_catalogue_private" if kind == "supplier_catalogue" else "price_list",
                         title=filename[:500], supplier=(supplier or "")[:300] or None, as_of=today, path=path, sha256=digest, captured_by=user,
                         excerpt=f"{len(rows)} priced rows")
        s.add(ev)
        s.flush()
        for r, d in zip(rows, desc):
            vat = str(r.get("vat") or vat_default).strip().lower()
            vat = "excl" if vat.startswith(("ex", "no", "n", "0")) else "incl"
            price = r["price"] * (1.16 if vat == "excl" else 1)
            if not d["unit"]:
                continue
            s.add(PriceObservation(
                scope="shared" if shared else "private", org_id=None if shared else org_id, source=kind,
                description=str(r["description"])[:2000], hint=d["hint"][:300], key=norm_key(d["hint"]), spec=d["spec"],
                unit=d["unit"][:20], price=round(price, 2), price_as_given=r["price"], vat_as_given=vat,
                price_basis="rate" if basis == "rate" else ("supply_and_fix" if basis == "supply_and_fix" else "supply"),
                region=str(r.get("region") or region or "")[:80] or None, supplier=str(r.get("supplier") or supplier or "")[:300] or None,
                observed_on=today, approval="observed", evidence_id=ev.id, created_by=user))
        return len(rows)


# ------------------------------------------------------------------ Construction Price Index

def index(org_id: int, q: str = "", limit: int = 200) -> list[dict]:
    """Items with their price history: shared prices for everyone; this organisation's private prices shown to it only,
    marked, and never mixed into the shared figures."""
    with session_scope() as s:
        qry = visible(s, org_id)
        for w in _words(q):
            qry = qry.filter(or_(PriceObservation.key.contains(w), PriceObservation.description.ilike(f"%{w}%")))
        groups: dict = {}
        for o in qry.order_by(PriceObservation.observed_on).limit(5000).all():
            g = groups.setdefault((o.key, o.unit, o.region or "", o.scope), dict(
                key=o.key, hint=o.hint, unit=o.unit, region=o.region, scope=o.scope, spec=o.spec, obs=[]))
            g["obs"].append(o)
        out = []
        for g in groups.values():
            prices = [o.price for o in g["obs"]]
            months: dict = {}
            for o in g["obs"]:
                months.setdefault(o.observed_on[:7], []).append(o.price)
            out.append(dict(
                hint=g["hint"], unit=g["unit"], region=g["region"], scope=g["scope"], spec=g["spec"], n=len(prices),
                median=round(statistics.median(prices), 2), low=min(prices), high=max(prices),
                latest=max(o.observed_on for o in g["obs"]),
                fresh=sum(1 for o in g["obs"] if is_fresh(o)),
                suppliers=sorted({o.supplier for o in g["obs"] if o.supplier})[:6],
                sources=sorted({o.source for o in g["obs"]}),
                trend=[(m, round(statistics.median(v), 2)) for m, v in sorted(months.items())][-12:]))
        out.sort(key=lambda r: (-r["n"], r["hint"]))
        return out[:limit]


# ------------------------------------------------------------------ specialist C05: act on the unpriced-row diagnosis
def pricing_actions(job_id: int, org_id: int) -> dict:
    """What the latest priced run needs, from the engine's own diagnosis (structure.unpriced_rows): supplied products
    (Price Library first, then the Market Agent), rate-book gaps by trade and unit, and QS decisions. Read-only."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        from .models import Company
        c = s.get(Company, job.company_id) if job else None
        if not c or c.org_id != org_id:
            raise LookupError("Workspace not found")
        run = qs.latest_run(s, job_id, completed=True)
        if not run or not run.service_id:
            raise ValueError("Price the BoQ first")
        sid, region = run.service_id, run.region
    rec = qs._call("GET", f"/v1/boq/{sid}", timeout=60).json().get("reconciliation") or {}
    rows = rec.get("unpriced") or []
    supplied = [r for r in rows if r["reason"] == "market_candidate"]
    lines, _ = open_lines(sid)
    by_id = {ln["item_id"]: ln for ln in lines}
    with session_scope() as s:
        lib = find_for_lines(s, org_id, [by_id[r["id"]] for r in supplied if r["id"] in by_id], region)
    return dict(run_id=run.id, pricing=rec.get("pricing") or {},
                supplied=dict(total=len(supplied), in_library=sorted(lib), to_research=[r["id"] for r in supplied if r["id"] not in lib]),
                qs_decisions=[r["id"] for r in rows if r["reason"] == "qs_decision"],
                by_reason=(rec.get("pricing") or {}).get("by_reason") or {})


def research_supplied(job_id: int, org_id: int, user: str | None) -> dict:
    """The Market Agent on the supplied products the library cannot answer (highest stake first, within MAX_RESEARCH:
    the same cost control as a QS-initiated search). Prices come back as proposals for the QS; none is applied."""
    acts = pricing_actions(job_id, org_id)
    ids = acts["supplied"]["to_research"]
    if not ids:
        raise ValueError("No supplied-product line needs a market search: " + (
            f"{len(acts['supplied']['in_library'])} already have Price Library prices to apply" if acts["supplied"]["in_library"]
            else "none is open"))
    search_id = research(job_id, org_id, user, ids, max_lines=MAX_RESEARCH)
    return dict(search_id=search_id, requested=len(ids), cap=MAX_RESEARCH, in_library=len(acts["supplied"]["in_library"]))
