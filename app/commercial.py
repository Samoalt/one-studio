"""COM09 — the Commercial Agent: one coordinated commercial preparation over the existing capabilities.

No new engine, index or orchestrator. After the QS engine's initial pricing run, the existing persistent task system
runs one job-scoped step ('commercial_intel', resumable and idempotent) that coordinates what already exists:

  1. the unresolved payable lines (QS engine sourcing view; prescribed and fixed amounts, QS-typed and approved rates
     are never offered - the engine refuses to replace them without force, and the agent never forces)
  2. existing intelligence first (pricelib.find_for_lines over the Price Library / Construction Price Index), in the
     order: A tender-prescribed (untouched) > B the organisation's approved rates and quotations > C validated reusable
     observations > D new research
  3. strict automatic application (auto_choice): identity, specification, unit, currency, pack, freshness, geography, VAT,
     supply-vs-installed basis and provenance must all hold; anything uncertain stays a proposal for the QS
  4. the Market Agent (QS service) for the remaining product gaps, in bounded batches within the workspace's research
     policy (authorisation, token / search / expenditure limits, batch size, pause); identical and same-family lines are
     searched once (pricelib.batch / families); every eligible gap is attempted batch after batch
  5. ingestion (collect): every candidate becomes a validated or unverified PriceObservation with its evidence and
     provenance, deduplicated; rejected candidates stay in the search's research history only
  6. the provisional rates the evidence supports, as one new QS run per batch (never approval), then reconciliation,
     the technical cost re-examination and the working-draft refresh once, when the commercial revision is coherent

Server-side: the worker runs the step and, while idle, collects finished searches (tick) - no browser needed. The state
lives in Job.office["commercial"] (the ledger): what each unresolved line is and why, the phases with their real times,
the counts, tokens, web searches and expenditure (unknown when provider prices are not configured, never zero)."""
from __future__ import annotations

import re
import statistics
from datetime import date, datetime, timedelta, timezone

from . import pricelib, qs
from .config import settings
from .db import session_scope
from .models import EvidenceRef, Job, MarketSearch, Organisation, PriceObservation, QsRun, Task, TechnicalRevision

RESEARCH_DEFAULTS = dict(authorised=False, paused=False, max_usd=None, max_tokens=400_000, max_web_searches=80, batch=8,
                         auto_apply_web_regions=["Nairobi"])
CATEGORIES = {  # code -> customer wording (why a payable line is, or is not, priced)
    "existing_price": "Priced from existing price intelligence",
    "existing_proposal": "Existing price available for your review",
    "research_needed": "External research needed",
    "research_running": "Being researched",
    "research_applied": "Priced from new market research",
    "research_proposed": "Research completed with usable evidence (for your review)",
    "quotation_required": "Supplier quotation required",
    "composite_rate": "Composite construction rate required",
    "qs_decision": "Specialist QS decision required",
    "spec_insufficient": "Specification insufficient",
    "budget_exhausted": "Research budget exhausted",
    "research_failed": "Research failed",
    "not_authorised": "External research not authorised",
}
OPEN_STATES = ("indexing", "researching", "applying")
INSTALLED = re.compile(r"\b(fix|fixing|fixed|install\w*|erect\w*|lay(ing)?|connect\w*|commission\w*|complete)\b", re.I)
SUPPLY_ONLY = re.compile(r"\bsupply only\b|\bdeliver(y|ed)? only\b|\bsupply and deliver\b(?!.{0,20}(fix|install))", re.I)


def _now():
    return datetime.now(timezone.utc)


def _iso(d=None):
    return (d or _now()).isoformat()


# ------------------------------------------------------------------ research policy (organisation default, workspace override)
def policy(s, job: Job) -> dict:
    from .models import Company
    c = s.get(Company, job.company_id) if job else None
    org = s.get(Organisation, c.org_id) if c else None
    out = dict(RESEARCH_DEFAULTS)
    out.update(((org.settings or {}) if org else {}).get("research") or {})
    out.update((job.office or {}).get("research") or {})
    return out


def set_policy(job_id: int, changes: dict, actor: str) -> dict:
    allowed = {"authorised", "paused", "max_usd", "max_tokens", "max_web_searches", "batch"}
    with session_scope() as s:
        j = s.get(Job, job_id)
        cur = dict((j.office or {}).get("research") or {})
        for k, v in changes.items():
            if k in allowed:
                cur[k] = v
        cur.update(updated_by=actor, updated_at=_iso())
        j.office = dict(j.office or {}, research=cur)
        _log(j, _policy_words(actor, {k: v for k, v in changes.items() if k in allowed}), "you")
        return policy(s, j)


def _policy_words(actor: str, ch: dict) -> str:
    """The research decision in the customer's words, for the narrative."""
    if ch.get("authorised") is False:
        return f"{actor} withdrew the authority for market research"
    if ch.get("paused") is True:
        return f"{actor} paused market research"
    limits = [f"{int(ch['max_web_searches'])} web searches" if ch.get("max_web_searches") else "",
              f"{int(ch['max_tokens']):,} AI tokens" if ch.get("max_tokens") else "",
              f"USD {float(ch['max_usd']):.2f}" if ch.get("max_usd") not in (None, "") else "",
              f"{int(ch['batch'])} specifications per batch" if ch.get("batch") else ""]
    limits = [x for x in limits if x]
    if ch.get("authorised"):
        return f"{actor} authorised market research" + (" within " + ", ".join(limits) if limits else "")
    if ch.get("paused") is False:
        return f"{actor} resumed market research"
    return f"{actor} changed the research limits: " + ", ".join(limits)


# ------------------------------------------------------------------ the ledger
def ledger(job: Job) -> dict:
    return dict((job.office or {}).get("commercial") or {})


def _save(job: Job, led: dict) -> None:
    led["updated_at"] = _iso()
    job.office = dict(job.office or {}, commercial=led)


def _log(job: Job, text: str, kind: str = "ok", **extra) -> None:
    led = ledger(job)
    ev = list(led.get("events") or [])
    ev.append(dict(at=_iso(), text=text[:300], kind=kind, **extra))
    led["events"] = ev[-200:]
    _save(job, led)


def _phase(job: Job, name: str, done: bool = False, **counts) -> None:
    led = ledger(job)
    ph = dict(led.get("phases") or {})
    p = dict(ph.get(name) or {})
    if not p.get("started_at"):
        p["started_at"] = _iso()
    if done:
        p["finished_at"] = _iso()
    p.update(counts)
    ph[name] = p
    led["phases"] = ph
    _save(job, led)


def in_progress(s, job: Job) -> bool:
    return ledger(job).get("state") in OPEN_STATES


# ------------------------------------------------------------------ the line's basis and the strict automatic rule
def line_basis(ln: dict) -> str:
    t = " ".join([ln.get("leadin") or "", ln.get("description") or ""])
    if SUPPLY_ONLY.search(t):
        return "supply"
    return "installed"


def _same_spec(line_spec: dict, obs_spec: dict) -> bool:
    """Every attribute the line states is stated identically by the price (a different or missing size, rating or class
    is not the same product)."""
    for k, v in (line_spec or {}).items():
        if k not in (obs_spec or {}) or sorted(obs_spec[k]) != sorted(v):
            return False
    return True


def _jaccard(a: str, b: str) -> float:
    x, y = set(a.split()), set(b.split())
    return len(x & y) / len(x | y) if x and y else 0.0


def check(ln: dict, o: PriceObservation, run_region: str | None, pol: dict, uplift_pct: float, today: date | None = None) -> str | None:
    """None when the observation may be applied automatically (provisionally) to the line; otherwise the reason it stays
    a proposal for the QS. Approximate wording alone never qualifies."""
    meta = o.meta or {}
    key = pricelib.norm_key(ln.get("search_hint") or ln.get("description") or "")
    if (o.unit or "") != (ln.get("unit") or ""):
        return "unit differs"
    if not (key and key == o.key) and not (_jaccard(key, o.key or "") >= 0.8 and ln.get("spec")):
        return "item identity not certain (wording only approximately the same)"
    if not _same_spec(ln.get("spec") or {}, o.spec or {}):
        return "specification differs or is not stated"
    if (meta.get("currency") or "KES").upper() != "KES":
        return "not priced in KES"
    if meta.get("pack_qty") not in (None, 1, 1.0):
        return "sold in packs: the per-unit price needs checking"
    if not pricelib.is_fresh(o, today):
        return "stale"
    private = o.scope == "private"
    if not private:
        if o.validation != "validated":
            return "evidence not validated (" + (meta.get("why_unverified") or "unverified") + ")"
        if meta.get("date_basis") != "published" and meta.get("page_check") is not True:
            return "price date not established"
        if (o.vat_as_given or "unknown") not in ("incl", "excl"):
            return "VAT basis unknown"
        where = (meta.get("location") or {}).get("city")
        regions = pol.get("auto_apply_web_regions") or []
        if "*" not in regions and (not run_region or (run_region not in regions and run_region != where)):
            return f"price observed in {where or 'an unstated market'}; the site's delivery and transport costs are not established"
    elif o.region and run_region and o.region != run_region:
        return "your rate is for another region"
    if o.source == "approved_tender_rate" and o.approval != "qs_approved":
        return "not an approved rate"
    want = line_basis(ln)
    have = o.price_basis or "supply"
    if have == "rate":
        return None
    if want == "supply" and have != "supply":
        return "the price includes fixing; the line is supply only"
    if want == "installed" and have == "supply" and not uplift_pct:
        return "supply-only price for an installed item, and no fixing allowance is configured"
    return None


TIER = {"approved_tender_rate": 1, "supplier_quote": 1, "contractor_rate": 1, "supplier_catalogue": 2, "web": 3}


def auto_choice(ln: dict, matches: list, run_region: str | None, pol: dict, uplift_pct: float) -> tuple[str | None, str, list]:
    """(choice for pricelib.accept or None, why, ids). Organisation rates and quotations first, then validated reusable
    observations; one median only over agreeing prices on one basis."""
    ok, reasons = [], []
    for sc, o in matches:
        why = check(ln, o, run_region, pol, uplift_pct)
        (reasons.append(why) if why else ok.append(o))
    if not ok:
        return None, (reasons[0] if reasons else "no compatible price"), []
    best_tier = min(TIER.get(o.source, 4) for o in ok)
    tier = [o for o in ok if TIER.get(o.source, 4) == best_tier]
    if best_tier == 1:
        o = sorted(tier, key=lambda x: (x.observed_on, x.id), reverse=True)[0]
        return f"obs:{o.id}", "your own rate or quotation", [o.id]
    by_basis: dict = {}
    for o in tier:
        by_basis.setdefault(o.price_basis, []).append(o)
    pref = ["rate", "supply_and_fix", "supply"] if line_basis(ln) == "installed" else ["supply"]
    group = next((by_basis[b] for b in pref if by_basis.get(b)), None)
    if not group:
        return None, "no price on the line's basis", []
    prices = [o.price for o in group]
    if len(group) == 1:
        o = group[0]
        if pricelib.norm_key(ln.get("search_hint") or "") != o.key:
            return None, "a single observation of an approximately described item", [o.id]
        return f"obs:{o.id}", "one validated price for exactly this item", [o.id]
    if max(prices) / max(min(prices), 0.01) > 1.6:
        return None, f"prices disagree ({min(prices):,.0f} to {max(prices):,.0f})", [o.id for o in group]
    return "median:" + ",".join(str(o.id) for o in group), f"median of {len(group)} agreeing validated prices", [o.id for o in group]


# ------------------------------------------------------------------ ingestion (one path; idempotent)
def _norm_url(u):
    return re.sub(r"^https?://(www\.)?", "", (u or "").strip().lower()).rstrip("/")


def _parse_local(ts: str | None):
    try:
        return datetime.fromisoformat(ts).replace(tzinfo=timezone.utc) if ts else None
    except ValueError:
        return None


def collect(search_id: int) -> dict:
    """Read a search's state from the QS service; once it has stopped (finished, partial, stopped, error - or died
    without progress), ingest its results exactly once."""
    with session_scope() as s:
        ms = s.get(MarketSearch, search_id)
        if ms is None:
            return {"state": "unknown"}
        if ms.state != "running":
            return {"state": ms.state, "ingested": ms.ingested}
        sid = ms.service_id
    try:
        st = qs._call("GET", f"/v1/boq/{sid}/market", timeout=60).json()
    except Exception as e:  # noqa: BLE001  (the service is down: try again on the next tick; nothing is lost)
        return {"state": "running", "unreachable": str(e)[:200]}
    run = st.get("run") or {}
    state = run.get("state")
    upd = _parse_local(run.get("updated"))
    from .config import settings as cfg
    stale = state in ("queued", "running") and upd and (_now() - upd).total_seconds() > getattr(cfg, "market_stale_seconds", 900)
    if state in ("queued", "running") and not stale:
        with session_scope() as s:
            m = s.get(MarketSearch, search_id)
            m.tokens = run.get("tokens") or {}
            # COM09.1: the agent's own progress as last reported, so Studio shows it without calling the service
            m.meta = dict(m.meta or {}, progress=dict(done=run.get("done"), total=run.get("total"), state=state,
                                                      current=run.get("current") or run.get("item"), at=_iso()))
        return {"state": "running", "done": run.get("done"), "total": run.get("total")}
    return ingest(search_id, st, interrupted=bool(stale))


def ingest(search_id: int, st: dict, interrupted: bool = False) -> dict:
    run = st.get("run") or {}
    with session_scope() as s:
        ms = s.get(MarketSearch, search_id)
        q = s.query(MarketSearch).filter_by(id=search_id)
        if s.bind.dialect.name == "postgresql":
            ms = q.with_for_update().one()       # two workers collecting at once: one ingests, the other sees it done
        if ms.state != "running":
            return {"state": ms.state, "ingested": ms.ingested}
        covered = {x for ids in (ms.groups or {}).values() for x in ids}
        since = ms.created_at.replace(tzinfo=ms.created_at.tzinfo or timezone.utc) - timedelta(minutes=2)
        job = s.get(Job, ms.job_id)
        lines = {ln["item_id"]: ln for ln in pricelib.open_lines(ms.service_id, "none,closest,market")[0]}
        added, dup, rejected, results = 0, 0, list((ms.meta or {}).get("rejected") or []), {}
        loc = run.get("location") or {}
        model, provider = run.get("model"), run.get("provider", "openai")
        for res in st.get("lines") or []:
            iid = res.get("item_id")
            when = _parse_local(res.get("searched_at"))
            if iid not in covered or (when and when < since):
                continue                                  # another (older) search's result for this line
            ln = lines.get(iid)
            if not ln:
                continue
            outcome = dict(state=res.get("state"), usable=0, unverified=0, rejected=0, error=res.get("error"))
            for c in res.get("candidates") or []:
                why = None
                if not c.get("unit_price") or not c.get("usable", True):
                    why = "; ".join(c.get("warnings") or []) or "not usable (no unit price, another currency or a different specification)"
                elif c.get("page_check") is False:
                    why = "price not found on the page"
                elif c.get("spec_match") == "different":
                    why = "a different product"
                if why:
                    rejected.append(dict(item_id=iid, supplier=c.get("supplier"), url=c.get("url"), price=c.get("price"), why=why))
                    outcome["rejected"] += 1
                    continue
                unverified = [w for w, bad in (("page price not confirmed", c.get("page_check") is not True),
                                               ("VAT basis not stated", (c.get("vat") or "unknown") == "unknown"),
                                               ("sold in packs", float(c.get("pack_qty") or 1) != 1),
                                               ("supply/fix basis not stated", c.get("price_basis") == "unknown"),
                                               ("specification only close", c.get("spec_match") != "exact")) if bad]
                observed = (c.get("as_of") or "")[:10] or date.today().isoformat()
                price = float(c["unit_price"])
                k = pricelib.norm_key(ln["search_hint"])
                exists = [o for o in s.query(PriceObservation).filter_by(scope="shared", source="web", key=k, unit=ln["unit"],
                                                                         observed_on=observed)
                          if abs(o.price - price) < 0.005 and _norm_url((o.meta or {}).get("url")) == _norm_url(c.get("url"))]
                if exists:
                    dup += 1                       # the same price on the same page on the same day: kept once
                    continue
                ev = EvidenceRef(org_id=None, kind="web_page", title=(c.get("url_title") or c.get("product") or "")[:500] or None,
                                 url=(c.get("url") or "")[:1000] or None, supplier=(c.get("supplier") or "")[:300] or None,
                                 as_of=(c.get("as_of") or "")[:10] or None, captured_by=f"Market Agent ({provider})",
                                 excerpt=f"{c.get('product')} — {c.get('currency', 'KES')} {c.get('price')} ({c.get('sold_as') or 'each'})")
                s.add(ev)
                s.flush()
                s.add(PriceObservation(
                    scope="shared", org_id=None, source="web", description=(c.get("product") or ln["description"])[:2000],
                    hint=ln["search_hint"][:300], key=k, spec=ln.get("spec") or {}, unit=ln["unit"], price=price,
                    price_as_given=c.get("price"), vat_as_given=c.get("vat") or "unknown",
                    price_basis="supply_and_fix" if c.get("price_basis") == "supply_and_fix" else "supply",
                    region=None, supplier=(c.get("supplier") or "")[:300] or None, observed_on=observed,
                    category=(ln.get("bill") or "")[:300] or None, tender_id=job.tender_id, job_id=job.id, item_id=iid[:20],
                    evidence_id=ev.id, validation="unverified" if unverified else "validated",
                    meta=dict(url=c.get("url"), currency=(c.get("currency") or "KES").upper(), price_as_given=c.get("price"),
                              pack_qty=c.get("pack_qty"), sold_as=c.get("sold_as"), page_check=c.get("page_check"),
                              date_basis="published" if c.get("as_of") else "retrieved", retrieved_on=date.today().isoformat(),
                              spec_match=c.get("spec_match"), basis_as_given=c.get("price_basis"), warnings=c.get("warnings") or [],
                              why_unverified=", ".join(unverified), search_id=search_id, model=model, provider=provider,
                              location=loc, delivery="supplier's listed price (delivery to site not included)")))
                added += 1
                outcome["unverified" if unverified else "usable"] += 1
            results[iid] = outcome
        stop = run.get("reason")
        ms.state = ("interrupted" if interrupted else "failed" if run.get("state") == "error" else
                    "stopped" if run.get("state") == "stopped" else "done")
        ms.ingested, ms.tokens, ms.error = added, run.get("tokens") or {}, run.get("error")
        ms.meta = dict(ms.meta or {}, rejected=rejected[-500:], duplicates=dup, results=results, stop_reason=stop,
                       ingested_at=_iso(), provider=provider, model=model, location=loc)
        return {"state": ms.state, "ingested": added, "duplicates": dup, "rejected": len(rejected), "stop_reason": stop}


# ------------------------------------------------------------------ the step (worker task 'commercial_intel')
def _apply(job_id: int, org_id: int, choices: dict, label: str) -> int | None:
    if not choices:
        return None
    try:
        return pricelib.accept(job_id, org_id, choices, "Commercial Agent (provisional, not approved)", force=False, action="commercial")
    except ValueError:
        return None


def _base_run(s, job_id: int):
    """The fresh pricing the agent builds on: the latest completed run from the engine's own pricing (not a run the agent
    or the QS derived from it)."""
    return s.query(QsRun).filter(QsRun.job_id == job_id, QsRun.status == "completed", QsRun.action == "price").order_by(QsRun.id.desc()).first()


def needs_start(s, job: Job) -> bool:
    base = _base_run(s, job.id)
    return bool(base) and ledger(job).get("base_run") != base.id


def _reasons(sid: str) -> dict:
    try:
        rec = qs._call("GET", f"/v1/boq/{sid}", timeout=60).json().get("reconciliation") or {}
    except Exception:  # noqa: BLE001
        return {}
    return {r["id"]: r.get("reason") for r in rec.get("unpriced") or []}


def step(task, progress=None) -> dict:
    """One resumable step of the commercial preparation. Safe to run again at any point: each phase checks what is
    already done (base run, applied lines, searches started and ingested)."""
    jid = task.job_id
    say = progress or (lambda m: None)
    with session_scope() as s:
        job = s.get(Job, jid)
        from .models import Company
        org_id = s.get(Company, job.company_id).org_id
        base = _base_run(s, jid)
        if not base:
            return {"state": "no_pricing"}
        led = ledger(job)
        if led.get("base_run") != base.id:     # a fresh pricing: a new ledger (the old one stays in the history)
            hist = list((job.office or {}).get("commercial_history") or [])
            if led:
                hist.append({k: v for k, v in led.items() if k != "lines"})
            led = dict(base_run=base.id, state="indexing", started_at=_iso(), value_start=base.total, lines={}, batches=[], runs=[],
                       events=[], phases={})
            job.office = dict(job.office or {}, commercial=led, commercial_history=hist[-10:])
        approved = bool(qs.approved_run(s, jid))
        pol = policy(s, job)
        uplift = float(pricelib.org_settings(s, org_id).get("supply_only_uplift_pct", 0) or 0)
        running = s.query(MarketSearch).filter_by(job_id=jid, state="running").all()
        mine = [m for m in running if (m.meta or {}).get("pipeline")]
    # a search of ours still running: collect it if it has stopped; otherwise the worker's tick resumes us later
    for m in mine:
        r = collect(m.id)
        if r.get("state") == "running":
            with session_scope() as s:
                j = s.get(Job, jid)
                led = ledger(j)
                led["state"] = "researching"
                _save(j, led)
            return {"state": "researching", "search": m.id}
    with session_scope() as s:
        j = s.get(Job, jid)
        led = ledger(j)
        todo_absorb = [(x.id, dict(state=x.state, ingested=x.ingested, duplicates=(x.meta or {}).get("duplicates", 0),
                                   rejected=len((x.meta or {}).get("rejected") or []), stop_reason=(x.meta or {}).get("stop_reason")))
                       for x in s.query(MarketSearch).filter(MarketSearch.id.in_(led.get("batches") or [0]), MarketSearch.state != "running")
                       if x.id not in (led.get("absorbed") or [])]
    for mid, r in todo_absorb:
        with session_scope() as s:
            j = s.get(Job, jid)
            m = s.get(MarketSearch, mid)
            # each line of the batch: what its search found; a line the search never reached goes back to the queue
            # (a budget or provider stop, a service restart) - twice without an answer and it is reported as failed
            ms_ = s.get(MarketSearch, m.id)
            results = (ms_.meta or {}).get("results") or {}
            led = ledger(j)
            for lead, ids in (ms_.groups or {}).items():
                for x in ids:
                    cur = dict(led["lines"].get(x) or {})
                    res = results.get(x) or results.get(lead)
                    if res:
                        cur.update(research=res, researched=True, category="research_proposed" if (res.get("usable") or res.get("unverified")) else
                                   ("research_failed" if res.get("error") else "quotation_required"))
                    else:
                        tries = int(cur.get("tries") or 0) + 1
                        cur.update(researched=tries >= 2, tries=tries, research={"error": "the search did not reach this line"} if tries >= 2 else None,
                                   category="research_failed" if tries >= 2 else "research_needed")
                    led["lines"][x] = cur
            _save(j, led)
            _log(j, f"I've saved {r.get('ingested', 0)} supplier price observation(s) to the Price Index"
                    + (f" ({r['duplicates']} already known)" if r.get("duplicates") else "")
                    + (f"; {r['rejected']} candidate(s) rejected and kept in the research history" if r.get("rejected") else ""), "ok", search=m.id)
            if r.get("stop_reason") == "provider_unavailable":
                _log(j, "The research provider refused further work (account credit or access): research is paused; "
                        "completed results are kept and existing prices remain usable.", "fail")
                led = ledger(j)
                led["provider_stopped"] = True
                _save(j, led)
            led = ledger(j)
            led["absorbed"] = list(led.get("absorbed") or []) + [mid]
            _save(j, led)
            _phase(j, "research", done=True)
    with session_scope() as s:
        job = s.get(Job, jid)
        led = ledger(job)
        run = qs.latest_run(s, jid, completed=True)
        sid, region, total0 = run.service_id, run.region, run.total
    say("Reading the unresolved payable lines of the priced bill")
    lines, _basis = pricelib.open_lines(sid, "none,closest")
    reasons = _reasons(sid)
    stake = {i["id"]: qs.at_stake(i) for i in qs.items(sid, "none,closest")}
    unpriced = [ln for ln in lines if ln.get("status") == "none"]
    closest = [ln for ln in lines if ln.get("status") == "closest"]
    with session_scope() as s:
        job = s.get(Job, jid)
        led = ledger(job)
        cats = dict(led.get("lines") or {})
        if not led.get("indexed"):
            _phase(job, "index")
            summ = (s.get(QsRun, led["base_run"]).summary or {})
            bs = summ.get("by_status") or {}
            payable = sum(v for k, v in bs.items() if k != "descriptive") or None
            led = ledger(job)
            led["counts"] = dict(payable=payable, initial_priced=(payable - bs.get("none", 0)) if payable else None,
                                 initial_unpriced=len(unpriced), closest=len(closest))
            _log(job, f"I'm checking the Price Index for {len(unpriced)} outstanding item(s)", "live")
            _save(job, led)
        found = pricelib.find_for_lines(s, org_id, unpriced, region)
        choices, proposals = {}, 0
        for ln in unpriced:                       # every still-unpriced line is assessed afresh on every step
            iid = ln["item_id"]
            prev = cats.get(iid) or {}
            m = found.get(iid) or []
            ch, why, ids = auto_choice(ln, m, region, pol, uplift) if m else (None, "", [])
            if ch and not approved:
                choices[iid] = ch
                cats[iid] = dict(prev, category="existing_price" if not prev.get("researched") else "research_applied", why=why, ids=ids)
            elif m and prev.get("researched") and not ((prev.get("research") or {}).get("usable") or (prev.get("research") or {}).get("unverified")):
                cats[iid] = dict(prev, category="quotation_required", ids=[o.id for _, o in m[:3]],
                                 why="no published price was found for this item; the closest known price is for a similar item (for your review)")
            elif m:
                proposals += 1
                cats[iid] = dict(prev, category="research_proposed" if prev.get("researched") else "existing_proposal",
                                 why=why or "for your review", ids=[o.id for _, o in m[:3]],
                                 # more evidence helps an uncertain identity, specification, date or validation - not a basis,
                                 # region or allowance question, which new prices would meet again
                                 research_helps=not re.search(r"observed in|supply-only|includes fixing|another region|approved rate|protected", why or ""))
            elif prev.get("category") in ("existing_proposal", "research_proposed", "existing_price", "research_applied", "research_running"):
                cats[iid] = {k: v for k, v in prev.items() if k not in ("category", "why", "ids", "research_helps")}
        led = ledger(job)
        led["lines"] = cats
        _save(job, led)
        first_index = not led.get("indexed")
    if choices:
        say(f"Applying {len(choices)} provisional rate(s) from existing price intelligence")
        new_run = _apply(jid, org_id, choices, "index")
        with session_scope() as s:
            job = s.get(Job, jid)
            led = ledger(job)
            if new_run:
                led["runs"] = list(led.get("runs") or []) + [new_run]
                from_research = sum(1 for i in choices if (led["lines"].get(i) or {}).get("researched"))
                c = dict(led.get("counts") or {})
                c["index_applied"] = c.get("index_applied", 0) + len(choices) - from_research
                c["research_applied"] = c.get("research_applied", 0) + from_research
                led["counts"] = c
                _save(job, led)
                _log(job, f"I've applied {len(choices)} provisional rate(s)" + (" from existing price intelligence" if not from_research else
                                                                               " from the research evidence") + " (not approved: for your review)",
                     "ok", run=new_run)
            else:
                for i in choices:
                    led["lines"][i] = dict(led["lines"][i], category="existing_proposal", why="the engine kept the line protected")
                _save(job, led)
    with session_scope() as s:
        job = s.get(Job, jid)
        if first_index:
            n_found = sum(1 for v in ledger(job).get("lines", {}).values() if v.get("category") in ("existing_price", "existing_proposal"))
            _log(job, f"I found compatible existing prices for {n_found} item(s)", "ok")
            led = ledger(job)
            led["indexed"] = True
            _save(job, led)
            _phase(job, "index", done=True, found=n_found)
    # research: the product gaps the library cannot answer, batch after batch within the policy
    run_now = None
    with session_scope() as s:
        job = s.get(Job, jid)
        led = ledger(job)
        cats = dict(led.get("lines") or {})
        run_now = qs.latest_run(s, jid, completed=True)
    lines, _ = pricelib.open_lines(run_now.service_id, "none")
    todo, others = [], []
    for ln in lines:
        iid = ln["item_id"]
        c = cats.get(iid) or {}
        if c.get("category") in ("existing_price", "research_applied") or \
                (c.get("category") in ("existing_proposal", "research_proposed") and (c.get("researched") or not c.get("research_helps"))):
            continue
        kind = pricelib.line_kind(ln)
        if reasons.get(iid) == "qs_decision":
            cats[iid] = dict(c, category="qs_decision", why="the engine needs a quantity surveyor's decision for this line")
        elif kind == "work":
            cats[iid] = dict(c, category="composite_rate", why="workmanship: a supplier price is not the cost of the finished work")
        elif len(pricelib.norm_key(ln.get("search_hint") or "").split()) < 2:
            cats[iid] = dict(c, category="spec_insufficient", why="the description is too short to identify the product")
        elif c.get("researched"):
            res = c.get("research") or {}
            if c.get("category") == "research_proposed" and (res.get("usable") or res.get("unverified")):
                cats[iid] = dict(c, why=c.get("why") or "evidence found, not strong enough to apply automatically: for your review")
            else:
                cats[iid] = dict(c, category="research_failed" if res.get("error") else "quotation_required",
                                 why=res.get("error") or "the search found no usable published price: ask suppliers for a quotation")
        else:
            todo.append(ln)
    todo.sort(key=lambda ln: -stake.get(ln["item_id"], 0))
    with session_scope() as s:
        job = s.get(Job, jid)
        pol = policy(s, job)
        led = ledger(job)
        spent = _spent(s, led)
        block = None
        if not todo:
            block = None
        elif approved:
            block = ("not_authorised", "the priced bill is already approved: new research would need a fresh review")
        elif not pol.get("authorised"):
            block = ("not_authorised", "automatic external research is not authorised for this workspace")
        elif pol.get("paused"):
            block = ("not_authorised", "research is paused")
        elif led.get("provider_stopped"):
            block = ("research_failed", "the research provider is unavailable (account credit or access)")
        else:
            over = _over_budget(pol, spent)
            if over:
                block = ("budget_exhausted", over)
        for ln in todo:
            cur = dict(cats.get(ln["item_id"]) or {})
            if block and cur.get("category") in ("existing_proposal", "research_proposed"):
                cur["why"] = f"{cur.get('why')}; more research would help but {block[1]}"   # the proposal stays for review
                cats[ln["item_id"]] = cur
                continue
            cats[ln["item_id"]] = dict(cur, category=block[0] if block else "research_needed",
                                       why=block[1] if block else "a product the Price Index cannot answer yet")
        led["lines"] = cats
        _save(job, led)
    if todo and not block:
        return _start_batch(jid, org_id, run_now.id, todo, pol, spent, say)
    return _finish(jid, org_id, total0, block)


def _spent(s, led: dict) -> dict:
    tok = {"input": 0, "output": 0, "web_searches": 0}
    for sid in led.get("batches") or []:
        m = s.get(MarketSearch, sid)
        for k in tok:
            tok[k] += ((m.tokens if m else {}) or {}).get(k) or 0
    c = pricelib.search_cost(tok)
    return dict(c, input=tok["input"], output=tok["output"])


def _over_budget(pol: dict, spent: dict) -> str | None:
    if pol.get("max_tokens") and spent["tokens"] >= int(pol["max_tokens"]):
        return f"token limit reached ({spent['tokens']:,} of {int(pol['max_tokens']):,})"
    if pol.get("max_web_searches") and spent["web_searches"] >= int(pol["max_web_searches"]):
        return f"web-search limit reached ({spent['web_searches']} of {pol['max_web_searches']})"
    if pol.get("max_usd") not in (None, ""):
        if spent.get("usd") is None:
            return "an expenditure limit is set but provider prices are not configured, so spending cannot be measured"
        if spent["usd"] >= float(pol["max_usd"]):
            return f"expenditure limit reached (USD {spent['usd']:.2f} of {float(pol['max_usd']):.2f})"
    return None


def _start_batch(jid, org_id, run_id, todo, pol, spent, say) -> dict:
    groups = pricelib.batch(todo)
    fams = pricelib.families(todo, groups)
    leads = list(fams)[: max(1, int(pol.get("batch") or 8))]
    covered = {l: [x for r in [l] + fams[l] for x in groups[r]] for l in leads}
    with session_scope() as s:
        if s.query(MarketSearch).filter_by(job_id=jid, state="running").first():
            return {"state": "researching"}       # never two paid searches for one workspace
        run = s.get(QsRun, run_id)
        sid = run.service_id
    limits = {}
    if pol.get("max_tokens"):
        limits["max_tokens"] = max(1, int(pol["max_tokens"]) - spent["tokens"])
    if pol.get("max_web_searches"):
        limits["max_web_searches"] = max(1, int(pol["max_web_searches"]) - spent["web_searches"])
    say(f"Researching {len(leads)} distinct product specification(s) covering {sum(len(v) for v in covered.values())} line(s)")
    try:
        qs._call("POST", f"/v1/boq/{sid}/market/run", timeout=60,
                 json=dict(item_ids=leads, max_lines=len(leads), families={l: fams[l] for l in leads if fams[l]}, **limits))
    except Exception as e:  # noqa: BLE001  (no key, a search already running in the service, the service down)
        with session_scope() as s:
            job = s.get(Job, jid)
            led = ledger(job)
            for l in leads:
                for x in covered[l]:
                    led["lines"][x] = dict(led["lines"].get(x) or {}, category="research_failed", why=f"the search could not start: {str(e)[:160]}")
            _save(job, led)
            _log(job, f"I could not start the market research: {str(e)[:200]}", "fail")
        return _finish(jid, org_id, None, ("research_failed", "the search could not start"))
    with session_scope() as s:
        ms = MarketSearch(job_id=jid, run_id=run_id, service_id=sid, groups=covered, created_by="Commercial Agent",
                          meta=dict(pipeline=True, limits=limits, leads=len(leads), lines=sum(len(v) for v in covered.values())))
        s.add(ms)
        s.flush()
        job = s.get(Job, jid)
        led = ledger(job)
        led["batches"] = list(led.get("batches") or []) + [ms.id]
        led["state"] = "researching"
        for l in leads:
            for x in covered[l]:
                led["lines"][x] = dict(led["lines"].get(x) or {}, category="research_running", researched=True, search=ms.id,
                                       why="being researched now")
        c = dict(led.get("counts") or {})
        c["groups"] = c.get("groups", 0) + len(leads)
        led["counts"] = c
        _save(job, led)
        _phase(job, "research")
        _log(job, f"I'm researching {len(leads)} distinct product specification(s) for {sum(len(v) for v in covered.values())} line(s)",
             "live", search=ms.id)
        return {"state": "researching", "search": ms.id}


def _finish(jid: int, org_id: int, total0, block) -> dict:
    """Reconcile, record the outcome and refresh the downstream costs once the commercial revision is coherent."""
    with session_scope() as s:
        job = s.get(Job, jid)
        led = ledger(job)
        if led.get("state") in ("complete", "paused") and not led.get("runs_pending_refresh"):
            pass
        run = qs.latest_run(s, jid, completed=True)
        summ = run.summary or {}
        bs = summ.get("by_status") or {}
        rec = summ.get("reconciliation") or {}
        blocking = [f.get("code") for f in rec.get("findings") or [] if f.get("severity") in ("blocking", "critical")]
        payable = sum(v for k, v in bs.items() if k != "descriptive") or None
        cats = led.get("lines") or {}
        by_cat: dict = {}
        for v in cats.values():
            by_cat[v.get("category")] = by_cat.get(v.get("category"), 0) + 1
        for k in ("research_running",):
            by_cat.pop(k, None)
        c = dict(led.get("counts") or {})
        researched = [s.get(MarketSearch, x) for x in led.get("batches") or []]
        c.update(final_priced=(payable - bs.get("none", 0)) if payable else None, remaining=bs.get("none", 0),
                 researched_lines=sum(1 for v in cats.values() if v.get("researched")),
                 observations=sum((m.ingested or 0) for m in researched if m), quotations=by_cat.get("quotation_required", 0),
                 proposals=by_cat.get("existing_proposal", 0) + by_cat.get("research_proposed", 0))
        led["counts"] = c
        led["by_category"] = by_cat
        led["value_now"] = run.total
        led["run_now"] = run.id
        led["reconciliation"] = dict(complete=bool(rec.get("complete")), blocking=blocking)
        led["spent"] = _spent(s, led)
        changed = bool(led.get("runs")) and led.get("refreshed_run") != run.id
        led["state"] = "paused" if block and block[0] in ("not_authorised", "budget_exhausted", "research_failed") and by_cat.get(block[0]) else "complete"
        led["pause_reason"] = block[1] if led["state"] == "paused" else None
        led["finished_at"] = _iso()
        _save(job, led)
        _phase(job, "reconcile", done=True, complete=bool(rec.get("complete")), blocking=len(blocking))
        _log(job, "I've recalculated the bill totals: " + ("the commercial reconciliation is complete." if rec.get("complete") and not blocking
                                                           else f"{len(blocking) or 'some'} reconciliation item(s) remain open for the QS."), "ok")
        if led["state"] == "paused":
            _log(job, f"Commercial preparation paused: {block[1]}.", "pending")
        tech = s.query(TechnicalRevision).filter_by(job_id=jid).order_by(TechnicalRevision.revision.desc()).first()
    if changed:
        _refresh_downstream(jid, org_id, run.id, bool(tech))
    return {"state": led["state"], "remaining": c.get("remaining"), "by_category": by_cat}


def _refresh_downstream(jid: int, org_id: int, run_id: int, has_tech: bool) -> None:
    """Once per coherent commercial revision: the technical costs and cash flow re-examined against it (the programme's
    logic is kept: the same model, re-examined), then the working draft follows through AutoCompile's own refresh."""
    if has_tech:
        from . import technical as eng, technical_studio as ts
        try:
            with session_scope() as s:
                row = ts.latest(s, jid)
                ctx = ts.context(s, jid, org_id, fetch=False)
                model, _changes = eng.reconcile(row.model, ctx)
                base = row.revision
            ts.save(jid, org_id, model, "Commercial Agent", base, origin="pricing", ctx=ctx,
                    note=f"Costs and cash flow re-examined against pricing run {run_id} (programme logic unchanged)")
        except Exception as e:  # noqa: BLE001  (reported; the costs show as stale until re-checked)
            with session_scope() as s:
                _log(s.get(Job, jid), f"I could not re-examine the technical costs yet: {str(e)[:160]}", "pending")
    with session_scope() as s:
        job = s.get(Job, jid)
        led = ledger(job)
        led["refreshed_run"] = run_id
        _save(job, led)
        _log(job, f"The technical costs and cash flow now use pricing run {run_id}; the working draft is refreshed next.", "ok")


# ------------------------------------------------------------------ server-side progression (worker idle tick)
def tick() -> str:
    """Collect stopped searches without anyone watching: the Commercial Agent's own searches resume their pipeline;
    searches the QS started in Your Office are ingested the same way."""
    from . import preparation as prep
    with session_scope() as s:
        running = [(m.id, m.job_id, bool((m.meta or {}).get("pipeline"))) for m in s.query(MarketSearch).filter_by(state="running")]
    n = 0
    for sid, jid, pipeline in running:
        r = collect(sid)
        if r.get("state") == "running":
            continue
        n += 1
        if pipeline:
            with session_scope() as s:
                prep.enqueue(s, "commercial_intel", jid, {})
    return f"collected {n}"


# ------------------------------------------------------------------ the view for Studio
def view(s, job: Job) -> dict | None:
    led = ledger(job)
    if not led:
        return None
    pol = policy(s, job)
    spent = _spent(s, led)
    live = s.query(MarketSearch).filter_by(job_id=job.id, state="running").first()
    out = {k: led.get(k) for k in ("base_run", "state", "started_at", "finished_at", "value_start", "value_now", "run_now", "counts",
                                   "by_category", "reconciliation", "pause_reason", "phases", "batches", "runs")}
    if out.get("state") != "paused":  # a reason from an earlier pause is history (in the events), not the present state
        out["pause_reason"] = None
    out["events"] = (led.get("events") or [])[-60:]
    out["policy"] = {k: pol.get(k) for k in ("authorised", "paused", "max_usd", "max_tokens", "max_web_searches", "batch")}
    out["spent"] = spent
    out["cost_known"] = spent.get("usd") is not None
    out["remaining_budget"] = dict(tokens=(int(pol["max_tokens"]) - spent["tokens"]) if pol.get("max_tokens") else None,
                                   web_searches=(int(pol["max_web_searches"]) - spent["web_searches"]) if pol.get("max_web_searches") else None,
                                   usd=(float(pol["max_usd"]) - spent["usd"]) if pol.get("max_usd") not in (None, "") and spent.get("usd") is not None else None)
    if live:
        st = (live.meta or {})
        out["live"] = dict(search=live.id, started_at=(live.created_at.replace(tzinfo=live.created_at.tzinfo or timezone.utc)).isoformat(),
                           leads=st.get("leads"), lines=st.get("lines"), tokens=live.tokens or {}, pipeline=bool(st.get("pipeline")))
    out["categories"] = {k: dict(label=CATEGORIES.get(k, k), n=v) for k, v in (led.get("by_category") or {}).items()}
    return out


# ------------------------------------------------------------------ COM09.1: the Market Rate Agent as Studio shows it
RESEARCH_CATS = ("research_needed", "not_authorised", "budget_exhausted", "research_running", "research_applied", "research_proposed",
                 "quotation_required", "research_failed")
MARKET_STATES = {
    "idle": "Idle", "awaiting_authorisation": "Awaiting your authorisation", "queued": "Queued", "researching": "Researching",
    "paused": "Paused", "interrupted": "Interrupted", "budget_exhausted": "Budget exhausted", "completed": "Completed",
}


def market_view(s, job: Job) -> dict:
    """The Market Rate Agent: a presentation of the research the Commercial Agent coordinates (its policy, ledger, batches
    and the QS service's searches) - never a second agent or a second execution path. Always present for a workspace,
    so research can be authorised before it is needed and its outcome stays visible after it finishes."""
    led = ledger(job)
    pol = policy(s, job)
    cats = led.get("by_category") or {}
    lines_ = led.get("lines") or {}
    if lines_:  # the live categories (the summary is refreshed only when a pass finishes)
        cats = {}
        for v in lines_.values():
            cats[v.get("category")] = cats.get(v.get("category"), 0) + 1
    counts = led.get("counts") or {}
    searches = s.query(MarketSearch).filter_by(job_id=job.id).order_by(MarketSearch.id).all()
    live = next((m for m in searches if m.state == "running"), None)
    tok = {"input": 0, "output": 0, "web_searches": 0}
    for m in searches:  # every search of this tender (the agent's batches and any the QS started in Your Office)
        for k in tok:
            tok[k] += ((m.tokens or {}).get(k) or 0)
    spent_all = dict(pricelib.search_cost(tok), input=tok["input"], output=tok["output"])
    spent = _spent(s, led) if led else dict(pricelib.search_cost({"input": 0, "output": 0, "web_searches": 0}), input=0, output=0)
    batches = [s.get(MarketSearch, x) for x in led.get("batches") or []]
    batches = [m for m in batches if m]
    sids = [m.id for m in searches]
    obs = verified = 0
    if sids:  # the observations this tender's research saved (each keeps its search in its provenance)
        for o in s.query(PriceObservation).filter(PriceObservation.source == "web", PriceObservation.job_id == job.id).all():
            if (o.meta or {}).get("search_id") in sids:
                obs += 1
                verified += o.validation == "validated"
    eligible = sum(cats.get(k, 0) for k in RESEARCH_CATS)
    waiting = cats.get("research_needed", 0) + cats.get("not_authorised", 0)
    task = s.query(Task).filter(Task.job_id == job.id, Task.kind == "commercial_intel", Task.status.in_(["pending", "running"])).first()
    over = _over_budget(pol, spent) if led else None
    interrupted = bool(batches and batches[-1].state == "interrupted" and not live and not task)
    if live:
        state, reason = "researching", None
    elif pol.get("paused") and pol.get("authorised"):
        state, reason = "paused", "Paused by you: the current batch finishes, no new batch starts"
    elif cats.get("budget_exhausted") or (over and pol.get("authorised") and waiting):
        state, reason = "budget_exhausted", over or led.get("pause_reason")
    elif interrupted:
        state, reason = "interrupted", "The last research batch stopped before finishing (the pricing service restarted); its unfinished lines are queued again"
    elif task and pol.get("authorised") and waiting:
        state, reason = "queued", "Authorised: the next research batch starts on the worker"
    elif waiting and not pol.get("authorised"):
        state, reason = "awaiting_authorisation", (f"{waiting} product line(s) have no usable price in the Price Index: "
                                                   "research can proceed once you authorise it")
    elif led.get("state") == "paused" and led.get("pause_reason"):
        state, reason = "paused", led.get("pause_reason")
    elif batches or counts.get("groups"):
        state, reason = "completed", None
    else:
        state, reason = "idle", ("Waiting for the bill to be priced: research is only for the product lines the rate book and "
                                 "the Price Index cannot price" if not led else "No product line needs external research")
    prog = None
    if live:
        pm = (live.meta or {}).get("progress") or {}
        prog = dict(done=pm.get("done") or 0, total=pm.get("total") or (live.meta or {}).get("leads") or len(live.groups or {}) or None,
                    current=pm.get("current"), reported_at=pm.get("at"))
    stage = {"researching": "Searching supplier prices on the web for this batch" + (f" ({prog['done']} of {prog['total']} specification(s) done)"
                                                                                       if prog and prog.get("total") else ""),
             "queued": "Preparing the next batch: deduplicating the product specifications",
             "completed": "Research complete: evidence saved to the Price Index and assessed under the evidence rules"}.get(state, reason or "")
    rb = dict(tokens=(int(pol["max_tokens"]) - spent["tokens"]) if pol.get("max_tokens") else None,
              web_searches=(int(pol["max_web_searches"]) - spent["web_searches"]) if pol.get("max_web_searches") else None,
              usd=(float(pol["max_usd"]) - spent["usd"]) if pol.get("max_usd") not in (None, "") and spent.get("usd") is not None else None)
    events = [e for e in (led.get("events") or []) if re.search(r"research|supplier|web|market|observation|batch|budget|authori", e.get("text", ""), re.I)]
    return dict(
        state=state, label=MARKET_STATES[state], reason=reason, stage=stage, progress=prog,
        live=dict(search=live.id, started_at=live.created_at.replace(tzinfo=live.created_at.tzinfo or timezone.utc).isoformat(),
                  pipeline=bool((live.meta or {}).get("pipeline")), leads=(live.meta or {}).get("leads") or len(live.groups or {}),
                  lines=(live.meta or {}).get("lines") or sum(len(v) for v in (live.groups or {}).values())) if live else None,
        metrics=dict(eligible=eligible, waiting=waiting, specifications=counts.get("groups") or 0,
                     index_matches=(counts.get("index_applied") or 0) + cats.get("existing_proposal", 0),
                     observations=obs, verified=verified, applied=cats.get("research_applied", 0), proposed=cats.get("research_proposed", 0),
                     quotations=cats.get("quotation_required", 0), batches=len(batches), searches=len(searches)),
        spent=dict(tokens=spent_all["tokens"], web_searches=spent_all["web_searches"], usd=spent_all.get("usd"), kes=spent_all.get("kes")),
        spent_authorised=dict(tokens=spent["tokens"], web_searches=spent["web_searches"], usd=spent.get("usd")),
        cost_known=spent_all.get("usd") is not None, remaining_budget=rb,
        policy={k: pol.get(k) for k in ("authorised", "paused", "max_usd", "max_tokens", "max_web_searches", "batch")},
        can_authorise=state in ("awaiting_authorisation", "budget_exhausted", "completed", "paused", "interrupted") and bool(waiting or state == "paused"),
        last_search=dict(id=searches[-1].id, state=searches[-1].state, at=searches[-1].created_at.isoformat()) if searches else None,
        events=events[-30:])


def lines(job_id: int) -> list[dict]:
    with session_scope() as s:
        led = ledger(s.get(Job, job_id))
    return [dict(item_id=k, category=v.get("category"), label=CATEGORIES.get(v.get("category"), v.get("category")), why=v.get("why"),
                 ids=v.get("ids") or []) for k, v in sorted((led.get("lines") or {}).items())]
