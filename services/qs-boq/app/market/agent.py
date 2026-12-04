"""Market-price agent: finds supplier prices on the web for BoQ lines the rate book cannot price.

Flow for each line (routed to 'sourcing' by the QS agent, or chosen by the QS):
  1. The model gets the bill description, unit, quantity and the spec attributes, and searches the web with OpenAI's
     hosted `web_search` tool (Responses API), located in Kenya.
  2. It returns candidate offers as JSON: supplier, product, URL, price, currency, VAT, pack size, date, spec match.
  3. The code keeps the model honest:
       * a candidate is kept only if its URL is one the search actually returned (a cited or listed source);
       * the unit price is computed here (price / pack size), and VAT is aligned to the rate-book basis here;
       * non-KES prices are listed but never used for a rate unless policy gives an exchange rate;
       * optionally (MARKET_VERIFY_PAGES=1) the page is fetched and the price looked for in its text.
  4. The suggested market rate is the median of the usable candidates. Nothing reaches the bill until the QS picks a
     price; then it goes through POST /v1/boq/{job}/market-prices as a 'market' line (VAT and fixing uplift from policy).

Config (server side only): OPENAI_API_KEY, MARKET_AGENT_MODEL (falls back to AGENT_MODEL), MARKET_COUNTRY (KE),
MARKET_CITY (Nairobi), MARKET_MAX_TOKENS_PER_RUN, MARKET_VERIFY_PAGES.
"""
import json
import os
import re
import statistics
import threading
import time
import traceback
import urllib.parse
import urllib.request

from ..agent.runner import Runner
from ..agent.tools import Job
from .lines import sourcing_lines

SYSTEM = """You are a procurement assistant for a Kenyan building contractor pricing a tender Bill of Quantities.
For the bill line you are given, search the web for CURRENT prices of the product from suppliers that sell in Kenya
(online shops, supplier price lists, manufacturer distributors, marketplaces). Prefer Kenyan suppliers and prices in
KES. Search several phrasings (brand-neutral description, key specification, common trade names).

Return ONLY a JSON object with this shape:
{"candidates": [{"supplier": str, "product": str, "url": str, "price": number, "currency": "KES"|other ISO code,
  "vat": "incl"|"excl"|"unknown", "price_basis": "supply"|"supply_and_fix"|"unknown",
  "pack_qty": number (how many bill units the price buys; 1 unless sold in packs, rolls, boxes),
  "sold_as": str (e.g. "each", "box of 10", "roll of 100 m"),
  "as_of": "YYYY-MM-DD" or null (the date shown on the page, if any),
  "spec_match": "exact"|"close"|"different", "differences": str (what differs from the specification, or "")}],
 "search_notes": str}

If the request lists several variants (the same product in different sizes or ratings), find prices for EACH variant
and set "variant" on every candidate to that variant's item_id; with a single line, set "variant" to its item_id.
Rules: every price and URL must come from a page you found in this search; never estimate, average or invent a
price; the url must be the product or price-list page itself. Up to 5 candidates, best matches first. If you find
nothing usable, return an empty candidates list and say why in search_notes."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["candidates", "search_notes"], "properties": {
    "search_notes": {"type": "string"},
    "candidates": {"type": "array", "items": {"type": "object", "additionalProperties": False,
        "required": ["variant", "supplier", "product", "url", "price", "currency", "vat", "price_basis", "pack_qty", "sold_as",
                     "as_of", "spec_match", "differences"],
        "properties": {"variant": {"type": "string"}, "supplier": {"type": "string"}, "product": {"type": "string"}, "url": {"type": "string"},
                       "price": {"type": "number"}, "currency": {"type": "string"},
                       "vat": {"type": "string", "enum": ["incl", "excl", "unknown"]},
                       "price_basis": {"type": "string", "enum": ["supply", "supply_and_fix", "unknown"]},
                       "pack_qty": {"type": "number"}, "sold_as": {"type": "string"},
                       "as_of": {"type": ["string", "null"]},
                       "spec_match": {"type": "string", "enum": ["exact", "close", "different"]},
                       "differences": {"type": "string"}}}}}}


# ------------------------------------------------------------------------------------------------ helpers
def _norm_url(u):
    try:
        p = urllib.parse.urlsplit((u or "").strip())
    except ValueError:
        return ""
    host = (p.netloc or "").lower().removeprefix("www.")
    path = re.sub(r"/+$", "", p.path or "")
    return f"{host}{path}"


def _sources(resp):
    """Every URL the search returned: listed sources on web_search_call actions + url_citation annotations."""
    urls = {}
    for o in resp.get("output") or []:
        if o.get("type") == "web_search_call":
            act = o.get("action") or {}
            for s in act.get("sources") or []:
                if s.get("url"):
                    urls[_norm_url(s["url"])] = s.get("title") or ""
            if act.get("url"):
                urls[_norm_url(act["url"])] = ""
        if o.get("type") == "message":
            for c in o.get("content") or []:
                for a in c.get("annotations") or []:
                    if a.get("type") == "url_citation" and a.get("url"):
                        urls[_norm_url(a["url"])] = a.get("title") or ""
    return urls


def _text(resp):
    return "".join(c.get("text", "") for o in resp.get("output") or [] if o.get("type") == "message"
                   for c in o.get("content") or [] if c.get("type") in ("output_text", "text"))


def _parse(text):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        m = re.search(r"\{.*\}", text or "", re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"candidates": [], "search_notes": "Model output was not valid JSON"}


def _price_variants(p):
    out = {f"{p:,.0f}", f"{p:.0f}", f"{p:,.2f}", f"{p:.2f}"}
    return {v for v in out if len(v) >= 2}


def verify_page(url, price, timeout=10):
    """Fetch the page and look for the price in its text. True / False / None (could not tell, e.g. JS-rendered)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (QS market check)"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            html = r.read(1_500_000).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None
    txt = re.sub(r"<[^>]+>", " ", html)
    txt = re.sub(r"&nbsp;|\s+", " ", txt)
    if any(v in txt for v in _price_variants(float(price))):
        return True
    return False if len(txt) > 3000 else None


def assess(cands, sources, policy, today=None):
    """Code-side checks on the model's candidates. Returns (kept, dropped)."""
    mp = policy.get("market_prices", {})
    vat_pct = float(mp.get("vat_pct", 16.0))
    vat_in = policy.get("rates_include_vat", True)
    fx = mp.get("fx_to_kes") or {}
    max_age = int(mp.get("max_age_days", 90))
    today = today or time.strftime("%Y-%m-%d")
    kept, dropped = [], []
    for c in cands or []:
        c = dict(c)
        why = None
        nu = _norm_url(c.get("url"))
        try:
            price = float(c.get("price"))
        except (TypeError, ValueError):
            price = None
        if not nu or nu not in sources:
            why = "URL was not among the pages the search returned"
        elif not price or price <= 0:
            why = "no price"
        if why:
            dropped.append({"supplier": c.get("supplier"), "url": c.get("url"), "reason": why})
            continue
        pack = float(c.get("pack_qty") or 1) or 1
        cur = (c.get("currency") or "KES").upper()
        warn = []
        kes = price
        if cur != "KES":
            if cur in fx:
                kes = price * float(fx[cur])
                warn.append(f"converted from {cur} at {fx[cur]} (policy)")
            else:
                kes = None
                warn.append(f"price in {cur}; no exchange rate in policy, not used for a rate")
        unit_price = None
        if kes is not None:
            unit_price = kes / pack
            if c.get("vat") == "excl" and vat_in:
                unit_price *= 1 + vat_pct / 100
                warn.append(f"+{vat_pct:g}% VAT added to match the rate book")
            elif c.get("vat") == "incl" and not vat_in:
                unit_price /= 1 + vat_pct / 100
                warn.append("VAT removed to match the rate book")
            elif c.get("vat") == "unknown":
                warn.append("VAT basis not stated on the page")
        if pack != 1:
            warn.append(f"price is for {c.get('sold_as') or pack}; divided by {pack:g}")
        if c.get("as_of"):
            try:
                age = (time.mktime(time.strptime(today, "%Y-%m-%d")) - time.mktime(time.strptime(c["as_of"][:10], "%Y-%m-%d"))) / 86400
                if age > max_age:
                    warn.append(f"price dated {c['as_of'][:10]}, older than {max_age} days")
            except ValueError:
                pass
        if c.get("spec_match") == "different":
            warn.append("product differs from the specification")
        c.update(url_title=sources.get(nu, ""), unit_price=round(unit_price, 2) if unit_price else None,
                 usable=unit_price is not None and c.get("spec_match") in ("exact", "close"), warnings=warn)
        kept.append(c)
    return kept, dropped


def suggest(kept):
    ups = [c["unit_price"] for c in kept if c.get("usable")]
    if not ups:
        return None
    return {"rate": round(statistics.median(ups), 2), "n": len(ups), "low": min(ups), "high": max(ups),
            "basis": "median of usable candidates"}


# ------------------------------------------------------------------------------------------------ runner
FUNDING = re.compile(r"insufficient_quota|exceeded your current quota|billing|payment required|\b402\b|invalid_api_key|"
                     r"incorrect api key|\b401\b", re.I)
STALE_SECONDS = int(os.environ.get("MARKET_STALE_SECONDS", "900"))  # a run with no progress for this long has died


def _fixture_response(ln, siblings, path):
    """Deterministic research fixture (MARKET_PROVIDER=fixture, for tests and demonstrations - never production): the
    first rule whose regex matches the line's search hint gives the candidates the 'search' returns, as a Responses API
    answer with web_search_call sources and token usage, so every code-side check runs exactly as for a live search."""
    rules = json.load(open(path)).get("rules") or []
    members = [ln] + list(siblings)
    hint = " | ".join(f"{m['item_id']} {m.get('search_hint') or ''}" for m in members)
    rule = next((r for r in rules if re.search(r.get("match", "$^"), hint, re.I)), None) or {"candidates": []}
    if rule.get("error"):
        raise RuntimeError(rule["error"])
    cands = []
    for c in rule.get("candidates") or []:
        c = dict(c)
        c.setdefault("variant", ln["item_id"])
        cands.append(c)
    t = rule.get("tokens") or {"input": 4000, "output": 600, "web_searches": 2}
    out = [{"type": "web_search_call", "action": {"query": hint[:80], "sources": [{"url": c["url"], "title": c.get("product", "")}
                                                                                 for c in cands if c.get("url")]}}
           for _ in range(int(t.get("web_searches") or 0))] or [{"type": "web_search_call", "action": {"sources": []}}]
    clean = [{k: v for k, v in c.items() if not k.startswith("_")} for c in cands]
    out.append({"type": "message", "content": [{"type": "output_text", "text": json.dumps({"candidates": clean, "search_notes": "fixture"})}]})
    return {"output": out, "usage": {"input_tokens": t.get("input", 0), "output_tokens": t.get("output", 0)},
            "_page_checks": {c["url"]: c.get("_page_check") for c in cands if c.get("url")}}


class MarketRunner:
    def __init__(self, job_dir, model=None, item_ids=None, include_statuses=None, max_lines=20, families=None,
                 max_tokens=None, max_web_searches=None):
        self.job = Job(job_dir)
        self.model = model or os.environ.get("MARKET_AGENT_MODEL") or os.environ.get("AGENT_MODEL") or "gpt-5.4"
        self.effort = os.environ.get("MARKET_REASONING_EFFORT") or os.environ.get("AGENT_REASONING_EFFORT")
        self.base = os.environ.get("AGENT_BASE_URL") or "https://api.openai.com/v1"
        self.budget = int(os.environ.get("MARKET_MAX_TOKENS_PER_RUN", "1500000"))
        if max_tokens:  # the workspace's research policy can only lower the server's ceiling, never raise it
            self.budget = min(self.budget, int(max_tokens))
        self.max_searches = int(max_web_searches) if max_web_searches else None
        self.provider = os.environ.get("MARKET_PROVIDER", "openai")
        self.fixture = os.environ.get("MARKET_FIXTURE")
        self.verify = os.environ.get("MARKET_VERIFY_PAGES", "1") == "1"
        self.country = os.environ.get("MARKET_COUNTRY", "KE")
        self.city = os.environ.get("MARKET_CITY", "Nairobi")
        self.item_ids, self.include, self.max_lines = item_ids, include_statuses, max_lines
        self.tokens = {"input": 0, "output": 0, "web_searches": 0, "requests": 0}
        self.families = families or {}  # lead item_id -> [sibling item_ids]: one search prices the whole family
        self.post = Runner._post

    def status(self, **kw):
        st = self.job.load("market_run.json", {})
        st.update(kw, model=self.model if self.provider != "fixture" else "fixture", provider=self.provider,
                  location={"country": self.country, "city": self.city}, budget={"tokens": self.budget, "web_searches": self.max_searches},
                  updated=time.strftime("%Y-%m-%dT%H:%M:%S"))
        self.job.save("market_run.json", st)
        return st

    def lines(self):
        """Lines to search: each family lead once (its siblings ride along in the same search)."""
        sib = {x for v in self.families.values() for x in v}
        out = [ln for ln in sourcing_lines(self.job.report, self.job.load("routed.json", {}),
                                           (self.item_ids or []) + sorted(sib) if self.item_ids else None, self.include)]
        return [ln for ln in out if ln["item_id"] not in sib][: self.max_lines]

    def _siblings(self, ln):
        want = set(self.families.get(ln["item_id"]) or [])
        if not want:
            return []
        return [x for x in sourcing_lines(self.job.report, None, sorted(want), None) if x["item_id"] in want]

    def run(self):
        lines = self.lines()
        self.status(state="running", total=len(lines), done=0, started=time.strftime("%Y-%m-%dT%H:%M:%S"), log=[])
        failed = 0
        for k, ln in enumerate(lines, 1):
            if self.tokens["input"] + self.tokens["output"] >= self.budget:
                return self.status(state="stopped", reason="budget", error=f"Token budget reached ({self.budget:,})", tokens=self.tokens)
            if self.max_searches is not None and self.tokens["web_searches"] >= self.max_searches:
                return self.status(state="stopped", reason="budget", error=f"Web-search limit reached ({self.max_searches:,})", tokens=self.tokens)
            try:
                res = self.search(ln, self._siblings(ln))
                outcome = f"{len(res['candidates'])} prices" + (f", rate {res['suggested']['rate']:,.2f}" if res["suggested"] else "")
            except Exception as e:  # noqa: BLE001
                if FUNDING.search(str(e)):
                    # COM09: exhausted credit or a rejected key is not cured by trying the next line - stop, keep what is done
                    return self.status(state="stopped", reason="provider_unavailable", done=k - 1, tokens=self.tokens,
                                       error="The research provider refused the request (account credit or access): research stopped; "
                                             "completed lines are kept")
                traceback.print_exc()
                failed += 1
                res, outcome = None, f"error: {e}"
                m = self.job.load("market.json", {})
                m[ln["item_id"]] = {"item_id": ln["item_id"], "state": "error", "error": str(e)[:300],
                                    "searched_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                self.job.save("market.json", m)
            st = self.job.load("market_run.json", {})
            self.status(done=k, failed=failed, succeeded=k-failed, log=((st.get("log") or []) + [{"item_id": ln["item_id"], "outcome": outcome}])[-200:],
                        tokens=self.tokens)
        return self.status(state="error" if failed and failed == len(lines) else "partial" if failed else "finished", error="Market search failures; see run log" if failed else None, tokens=self.tokens)

    def _ask(self, ln, structured=True, siblings=()):
        if self.provider == "fixture":
            return _fixture_response(ln, siblings, self.fixture)
        prompt = {"item_id": ln["item_id"], "bill": ln.get("bill"), "description": ln.get("description"),
                  "search_hint": ln.get("search_hint"), "unit": ln["unit"], "quantity": ln["qty"],
                  "specification_attributes": ln.get("spec"), "why_routed": ln.get("routed_reason"),
                  "qs_note": ln.get("qs_note")}
        if siblings:
            prompt = {"variants": [prompt] + [{"item_id": x["item_id"], "description": x.get("description"),
                                               "search_hint": x.get("search_hint"), "unit": x["unit"], "quantity": x["qty"],
                                               "specification_attributes": x.get("spec")} for x in siblings],
                      "note": "Same product family in different sizes or ratings: search once, price each variant."}
        body = {"model": self.model, "instructions": SYSTEM, "store": False,
                "input": [{"role": "user", "content": ("Find current market prices for each of these bill lines (variants):\n"
                                                       if siblings else "Find current market prices for this bill line:\n") + json.dumps(prompt)}],
                "tools": [{"type": "web_search", "user_location": {"type": "approximate", "country": self.country, "city": self.city}}],
                "include": ["web_search_call.action.sources"]}
        if structured:
            body["text"] = {"format": {"type": "json_schema", "name": "market_prices", "schema": SCHEMA, "strict": True}}
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        return self.post(f"{self.base}/responses", body, {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})

    def search(self, ln, siblings=()):
        try:
            resp = self._ask(ln, siblings=siblings)
        except RuntimeError as e:          # some models reject json_schema together with web_search: ask for plain JSON
            if "400" not in str(e):
                raise
            resp = self._ask(ln, structured=False, siblings=siblings)
        u = resp.get("usage") or {}
        self.tokens["input"] += u.get("input_tokens") or 0
        self.tokens["output"] += u.get("output_tokens") or 0
        self.tokens["requests"] += 1
        self.tokens["web_searches"] += sum(1 for o in resp.get("output") or [] if o.get("type") == "web_search_call")
        out = _parse(_text(resp))
        srcs = _sources(resp)
        queries = [((o.get("action") or {}).get("query") or ", ".join((o.get("action") or {}).get("queries") or []))
                   for o in resp.get("output") or [] if o.get("type") == "web_search_call"]
        members = [ln] + list(siblings)
        ids = {m["item_id"] for m in members}
        m = self.job.load("market.json", {})
        first = None
        for mem in members:
            cands = [c for c in out.get("candidates") or []
                     if (c.get("variant") or ln["item_id"]) == mem["item_id"] or (c.get("variant") not in ids and mem is ln)]
            kept, dropped = assess(cands, srcs, self.job.report.get("policy") or {})
            if self.provider == "fixture":
                for c in kept:
                    c["page_check"] = (resp.get("_page_checks") or {}).get(c["url"])
                    if c["page_check"] is False:
                        c["warnings"].append("price not found in the page text; check the link")
            elif self.verify:
                for c in kept:
                    c["page_check"] = verify_page(c["url"], c["price"])
                    if c["page_check"] is False:
                        c["warnings"].append("price not found in the page text; check the link")
            res = {"item_id": mem["item_id"], "state": "found" if kept else "nothing_found", "unit": mem["unit"], "qty": mem["qty"],
                   "candidates": kept, "dropped": dropped, "suggested": suggest(kept), "queries": [q for q in queries if q],
                   "notes": out.get("search_notes"), "sources_seen": len(srcs), "model": self.model,
                   "family_lead": ln["item_id"] if siblings else None, "searched_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            prev = m.get(mem["item_id"]) or {}
            if prev.get("chosen") is not None:
                res["chosen_before"] = prev.get("chosen")
            m[mem["item_id"]] = res
            first = first or res
        self.job.save("market.json", m)
        return first


def start(job_dir, **kw):
    fixture = os.environ.get("MARKET_PROVIDER") == "fixture"
    if fixture and not os.environ.get("MARKET_FIXTURE"):
        return {"state": "error", "error": "MARKET_PROVIDER=fixture needs MARKET_FIXTURE"}
    if not fixture and not os.environ.get("OPENAI_API_KEY"):
        return {"state": "error", "error": "OPENAI_API_KEY is not set on the server (the market agent uses OpenAI web search)"}
    r = MarketRunner(job_dir, **kw)
    prev = r.job.load("market_run.json", {}) or {}
    if prev.get("state") in ("queued", "running") and prev.get("updated") and \
            time.time() - time.mktime(time.strptime(prev["updated"], "%Y-%m-%dT%H:%M:%S")) < STALE_SECONDS:
        return dict(prev, state="error", error="A market search is already running for this job")
    if not r.lines():
        return {"state": "error", "error": "No lines to search: run the QS agent first (it routes product lines), or pick lines"}
    st = r.status(state="queued", total=len(r.lines()), done=0, log=[])
    threading.Thread(target=r.run, daemon=True).start()
    return st
