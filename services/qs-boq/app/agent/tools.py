"""QS agent tools: what a quantity surveyor needs to resolve a line the engine could not price.

The model reasons and chooses; the code reads, searches and computes. Hard rules enforced here, not in the prompt:
  * a proposed rate is ALWAYS computed by `evaluate` from rate-book codes x quantities (+ capped, named allowances);
    the model never supplies a number that becomes a rate
  * every component code must exist in this job's rate book; units are checked
  * proposals are stored, never applied to the bill until the job is re-priced with them (status 'agent'),
    and never learned until a person accepts them
Every tool takes plain JSON and returns plain JSON, so the same functions back the built-in runner, the HTTP tool
endpoints (for an external agent such as Studio's assistant) and tests.
"""
import json
import math
import hashlib
import os
import re
import threading
import time
import uuid
from functools import lru_cache

import pymupdf as fitz
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process as dp

from ..boq.library import load
from ..boq.match import COMPAT

ALLOWANCE_MAX_PCT = 25.0          # waste / labour / sundries on top of components, each named, total capped
_LOCK = threading.Lock()


# ------------------------------------------------------------------------------------------------ job access
class Job:
    def __init__(self, job_dir):
        self.dir = job_dir
        self.report = json.load(open(os.path.join(job_dir, "report.json")))
        self.items = {i["id"]: i for i in self.report["items"]}
        self.order = [i["id"] for i in self.report["items"]]
        self.agent_dir = os.path.join(job_dir, "agent")
        os.makedirs(self.agent_dir, exist_ok=True)

    # rate book of this job (cached by file content)
    @property
    def rates(self):
        lib = next(f for f in os.listdir(self.dir) if f.startswith("library"))
        comp = next((f for f in os.listdir(self.dir) if f.startswith("company")), None)
        return _rates(os.path.join(self.dir, lib), self.report.get("library"), self.report.get("region"),
                      os.path.join(self.dir, comp) if comp else None)

    @property
    def by_code(self):
        return {r["code"]: r for r in self.rates if r.get("code")}

    def tender_pages(self):
        return _tender_text(os.path.join(self.dir, "tender.pdf"))

    # agent state ------------------------------------------------------------------------------
    def _path(self, name):
        return os.path.join(self.agent_dir, name)

    def load(self, name, default):
        p = self._path(name)
        return json.load(open(p)) if os.path.exists(p) else default

    def save(self, name, data):
        with _LOCK:
            tmp = self._path(name + ".tmp")
            json.dump(data, open(tmp, "w"), indent=1, default=str)
            os.replace(tmp, self._path(name))


@lru_cache(maxsize=8)
def _rates(lib_path, lib_name, region, comp_path):
    rates = load(open(lib_path, "rb").read(), lib_name or os.path.basename(lib_path), region)
    if comp_path:
        for r in load(open(comp_path, "rb").read(), os.path.basename(comp_path)):
            r = dict(r, code=r.get("code") or f"CO-{abs(hash(r['description'])) % 10**6}", source="company price list")
            rates.append(r)
    for r in rates:
        r["_key"] = f"{r.get('trade') or ''} | {r['description']}"
    return rates


@lru_cache(maxsize=4)
def _tender_text(path):
    doc = fitz.open(path)
    return [p.get_text() for p in doc]


def _unit_ok(a, b):
    return a is None or b is None or b in COMPAT.get(a, {a})


def _brief(it):
    return {"item_id": it["id"], "page": it["page"], "ref": it["ref"], "bill": it.get("group"), "unit": it["unit"],
            "qty": it["qty"], "status": it["status"], "rate": it["rate"], "amount": it["amount"],
            "description": (it.get("full_description") or it["text"])[:400]}


# ------------------------------------------------------------------------------------------------ tools
def open_lines(job, statuses="none,closest", bill=None, limit=40, offset=0):
    """Lines still needing a QS, largest value at risk first. Value at risk = qty x (current or best alternative rate)."""
    want = set(statuses.split(","))
    done = set(job.load("proposals.json", {})) | set(job.load("routed.json", {})) | set(job.load("questions.json", {})) \
        | set(job.load("rejected.json", {}))
    out = []
    for iid in job.order:
        it = job.items[iid]
        if it["status"] not in want or it["kind"] != "measured" or iid in done:
            continue
        if bill and bill.lower() not in (it.get("group") or "").lower():
            continue
        ref = it["rate"] or next((a["rate"] for a in it.get("alternatives") or [] if a.get("rate")), 0)
        out.append(dict(_brief(it), value_at_risk=round((it["qty"] or 1) * ref, 0)))
    out.sort(key=lambda x: -x["value_at_risk"])
    return {"count": len(out), "lines": out[offset:offset + limit]}


def market_components(job, item_id):
    """Return line-scoped supplier evidence as server-priced component codes, not installed rates."""
    result = job.load("market.json", {}).get(item_id) or {}
    rows = []
    for c in result.get("candidates", []):
        rate = c.get("unit_price")
        if not c.get("usable") or not c.get("url") or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0 or c.get("page_check") is False:
            continue
        key = hashlib.sha256(json.dumps([item_id, result.get("searched_at"), c], sort_keys=True).encode()).hexdigest()[:16]
        rows.append({"code": "MK-" + key, "description": c.get("product"), "unit": result.get("unit"),
                     "rate": rate, "source": c["url"], "supplier": c.get("supplier"),
                     "price_basis": c.get("price_basis"), "vat": c.get("vat"), "spec_match": c.get("spec_match"),
                     "differences": c.get("differences"), "warnings": c.get("warnings", []),
                     "sold_as": c.get("sold_as"), "pack_qty": c.get("pack_qty"), "listed_price": c.get("price"),
                     "as_of": c.get("as_of"), "searched_at": result.get("searched_at"), "page_check": c.get("page_check")})
    return rows


def item_context(job, item_id):
    """Everything a QS reads before pricing a line: the item, its lead-in and headings, the engine's reasoning and
    alternatives, neighbouring priced lines in the same bill, and the specification passages it refers to."""
    it = job.items.get(item_id)
    if not it:
        return {"error": f"unknown item_id {item_id}"}
    k = job.order.index(item_id)
    near = []
    for j in list(range(max(0, k - 6), k)) + list(range(k + 1, min(len(job.order), k + 7))):
        o = job.items[job.order[j]]
        if o.get("group") == it.get("group") and o["rate"] is not None and o["status"] not in ("none",):
            near.append({"item_id": o["id"], "ref": o["ref"], "unit": o["unit"], "rate": o["rate"], "status": o["status"],
                         "description": (o.get("resolved") or o["text"])[:140]})
    words = [w for w in re.findall(r"[a-z]{5,}", (it.get("resolved") or it["text"]).lower())
             if w not in {"supply", "install", "complete", "approved", "including", "provide", "fixing", "equal"}][:6]
    spec = spec_search(job, " ".join(words), k=3, item_page=it["page"]) if words else {"hits": []}
    refs = re.findall(r"(?:clause|section|specification|spec\.?|drawing|dwg\.?)\s*(?:no\.?\s*)?([A-Z0-9][\w./-]{0,12})",
                      it.get("full_description") or "", re.I)
    return {"item": _brief(it), "leadin": it.get("leadin"), "sub": it.get("sub"), "headings": it.get("headings"),
            "engine": {"status": it["status"], "basis": it.get("basis"), "score": it.get("score"),
                       "alternatives": it.get("alternatives")},
            "neighbours": near[:8], "spec_references": refs[:5], "spec_passages": spec["hits"],
            "qs_answer": job.load("answers.json", {}).get(item_id), "market_components": market_components(job, item_id)}


def _stem(w):
    return re.sub(r"(ies|es|s)$", "", w) if len(w) > 4 else w


def search_rates(job, query, unit=None, trade=None, k=12):
    """Rate-book search by words, with unit compatibility marked. Use several phrasings; look across trades."""
    pool = [r for r in job.rates if not trade or trade.lower() in (r.get("trade") or "").lower()]
    qw = {_stem(w) for w in dp(query).split() if len(w) > 2 or w.isdigit()}
    out = []
    for r in pool:
        kw = {_stem(w) for w in dp(r["_key"]).split()}
        share = len(qw & kw) / max(1, len(qw))
        if share == 0:
            continue
        score = 70 * share + 0.3 * fuzz.token_set_ratio(dp(query), dp(r["_key"]))
        out.append({"code": r.get("code"), "description": r["description"], "trade": r.get("trade"),
                    "unit": r["unit"], "rate": r["rate"], "source": r.get("source"),
                    "unit_compatible": _unit_ok(unit, r["unit"]) if unit else None, "score": round(score)})
    out.sort(key=lambda x: (-(x["unit_compatible"] is not False), -x["score"]))
    return {"query": query, "results": out[:k]}


def spec_search(job, query, k=5, item_page=None):
    """Search the tender (specification, preambles, drawings schedule) for passages about the query."""
    pages = job.tender_pages()
    q = dp(query)
    scored = []
    for i, t in enumerate(pages):
        if item_page and abs(i + 1 - item_page) < 1:
            continue                                     # the bill page itself is already in the context
        s = fuzz.token_set_ratio(q, dp(t[:6000])) if len(t) > 200 else 0
        if s >= 55:
            scored.append((s, i))
    hits = []
    for s, i in sorted(scored, reverse=True)[:k]:
        t = re.sub(r"\s+", " ", pages[i])
        pos = max(0, max((t.lower().find(w) for w in q.split() if len(w) > 4), default=0) - 200)
        hits.append({"page": i + 1, "score": s, "excerpt": t[pos:pos + 700]})
    return {"query": query, "hits": hits}


def evaluate(job, item_id, components, allowances=None):
    """Compute a rate for the bill unit from rate-book components. components: [{code, qty, note}] where qty is the
    quantity of that component per ONE bill unit (e.g. 0.15 m3 of concrete per m2 of 150mm slab). allowances:
    [{name, pct, reason}] on the component subtotal (waste, cutting, small labour), total capped."""
    it = job.items.get(item_id)
    if not it:
        return {"ok": False, "errors": [f"unknown item_id {item_id}"]}
    book = dict(job.by_code)
    market = {r["code"]: r for r in market_components(job, item_id)}
    book.update(market)
    errors, warnings, rows = [], [], []
    sub = 0.0
    for c in components or []:
        r = book.get(str(c.get("code")))
        if not r:
            errors.append(f"code {c.get('code')} is not in this rate book or line market evidence")
            continue
        try:
            q = float(c.get("qty"))
        except (TypeError, ValueError):
            errors.append(f"qty for {c.get('code')} is not a number")
            continue
        if not math.isfinite(q) or q <= 0 or q > 10000:
            errors.append(f"qty {q} for {c.get('code')} is out of range")
            continue
        amt = r["rate"] * q
        sub += amt
        rows.append({"code": r["code"], "description": r.get("display") or r["description"], "unit": r["unit"],
                     "rate": r["rate"], "qty": q, "amount": round(amt, 2), "note": c.get("note"), "source": r.get("source")})
        if r["code"] in market:
            if not c.get("note"):
                errors.append("Market component requires a note explaining quantity, scope and VAT assumptions")
            rows[-1]["market_evidence"] = r
            warnings.append("Market component: verify unit, scope, VAT, price freshness and installation before approval")
        if q != 1 and r["unit"] == it["unit"] and not c.get("note"):
            warnings.append(f"{r['code']} is already per {r['unit']}; explain qty {q:g} in a note")
    if not rows and not errors:
        errors.append("no components")
    pct = 0.0
    alls = []
    for a in allowances or []:
        p = float(a.get("pct") or 0)
        if not math.isfinite(p) or p < 0:
            errors.append("negative allowance")
            continue
        pct += p
        alls.append({"name": a.get("name") or "allowance", "pct": p, "reason": a.get("reason")})
    if pct > ALLOWANCE_MAX_PCT:
        errors.append(f"allowances total {pct:g}% exceed the {ALLOWANCE_MAX_PCT:g}% cap")
    if rows and all(r.get("market_evidence") for r in rows):
        if any(r["market_evidence"].get("price_basis") != "supply_and_fix" or r["market_evidence"].get("spec_match") != "exact" for r in rows):
            errors.append("Supply-only or partial market evidence cannot be the entire BoQ build-up; add rate-book components or ask the QS")
    rate = round(sub * (1 + pct / 100), 2) if not errors else None
    if rate:
        refs = [a["rate"] for a in it.get("alternatives") or [] if a.get("rate")]
        if refs and (rate > 5 * max(refs) or rate < min(refs) / 5):
            warnings.append(f"rate {rate:,.2f} is far from the engine's nearest rates {', '.join(f'{x:,.0f}' for x in refs)}")
    return {"ok": not errors, "rate": rate, "unit": it["unit"], "subtotal": round(sub, 2), "allowances": alls,
            "components": rows, "errors": errors, "warnings": warnings,
            "amount": round(rate * (it["qty"] or 1), 2) if rate else None}


def propose(job, item_id, components, rationale, confidence, allowances=None, spec_refs=None, method="build_up"):
    """Store a proposal. The rate is recomputed here from the components; nothing else is trusted."""
    ev = evaluate(job, item_id, components, allowances)
    if not ev["ok"]:
        return {"stored": False, "errors": ev["errors"]}
    if not rationale or len(rationale) < 15:
        return {"stored": False, "errors": ["rationale is required (what the item is and why these components)"]}
    conf = max(0.0, min(1.0, float(confidence)))
    if any(c.get("market_evidence") for c in ev["components"]):
        conf = min(conf, 0.79)  # mandatory individual review
    props = job.load("proposals.json", {})
    pid = uuid.uuid4().hex[:10]
    props[item_id] = {"proposal_id": pid, "item_id": item_id, "method": method, "rate": ev["rate"], "unit": ev["unit"],
                      "components": ev["components"], "allowances": ev["allowances"], "rationale": rationale.strip(),
                      "confidence": conf, "spec_refs": spec_refs or [], "warnings": ev["warnings"],
                      "engine_status": job.items[item_id]["status"], "engine_rate": job.items[item_id]["rate"],
                      "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "by": job.load("run.json", {}).get("model", "agent")}
    job.save("proposals.json", props)
    return {"stored": True, "proposal_id": pid, "rate": ev["rate"], "warnings": ev["warnings"]}


def ask_qs(job, item_id, question, options=None):
    """A specific question for the QS when the line cannot be priced defensibly from the evidence."""
    qs = job.load("questions.json", {})
    qs[item_id] = {"item_id": item_id, "question": question, "options": options or [], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    job.save("questions.json", qs)
    return {"stored": True}


def route(job, item_id, to, reason):
    """Send a line elsewhere: 'sourcing' (supplier / market price needed), 'provisional' (should be a PC sum), 'qs'."""
    rt = job.load("routed.json", {})
    rt[item_id] = {"item_id": item_id, "to": to, "reason": reason}
    job.save("routed.json", rt)
    return {"stored": True}


TOOLS = {
    "open_lines": (open_lines, {"statuses": {"type": "string"}, "bill": {"type": "string"}, "limit": {"type": "integer"},
                                "offset": {"type": "integer"}}, []),
    "item_context": (item_context, {"item_id": {"type": "string"}}, ["item_id"]),
    "search_rates": (search_rates, {"query": {"type": "string"}, "unit": {"type": "string"}, "trade": {"type": "string"},
                                    "k": {"type": "integer"}}, ["query"]),
    "spec_search": (spec_search, {"query": {"type": "string"}, "k": {"type": "integer"}}, ["query"]),
    "evaluate": (evaluate, {"item_id": {"type": "string"},
                            "components": {"type": "array", "items": {"type": "object", "properties": {
                                "code": {"type": "string"}, "qty": {"type": "number"}, "note": {"type": "string"}},
                                "required": ["code", "qty"]}},
                            "allowances": {"type": "array", "items": {"type": "object", "properties": {
                                "name": {"type": "string"}, "pct": {"type": "number"}, "reason": {"type": "string"}},
                                "required": ["name", "pct"]}}}, ["item_id", "components"]),
    "propose": (propose, {"item_id": {"type": "string"},
                          "components": {"type": "array", "items": {"type": "object", "properties": {
                              "code": {"type": "string"}, "qty": {"type": "number"}, "note": {"type": "string"}},
                              "required": ["code", "qty"]}},
                          "allowances": {"type": "array", "items": {"type": "object", "properties": {
                              "name": {"type": "string"}, "pct": {"type": "number"}, "reason": {"type": "string"}},
                              "required": ["name", "pct"]}},
                          "rationale": {"type": "string"}, "confidence": {"type": "number"},
                          "spec_refs": {"type": "array", "items": {"type": "string"}},
                          "method": {"type": "string", "enum": ["build_up", "equivalent_item", "scaled", "composite"]}},
                ["item_id", "components", "rationale", "confidence"]),
    "ask_qs": (ask_qs, {"item_id": {"type": "string"}, "question": {"type": "string"},
                        "options": {"type": "array", "items": {"type": "string"}}}, ["item_id", "question"]),
    "route": (route, {"item_id": {"type": "string"}, "to": {"type": "string", "enum": ["sourcing", "provisional", "qs"]},
                      "reason": {"type": "string"}}, ["item_id", "to", "reason"]),
}

DESCRIPTIONS = {k: (v[0].__doc__ or "").strip().split("\n\n")[0].replace("\n", " ") for k, v in TOOLS.items()}


def manifest():
    """JSON-schema tool list (OpenAI / Anthropic / MCP style) for any agent that drives these tools over HTTP."""
    return [{"name": n, "description": DESCRIPTIONS[n],
             "input_schema": {"type": "object", "properties": props, "required": req}}
            for n, (_, props, req) in TOOLS.items()]


def call(job, name, args):
    if name not in TOOLS:
        return {"error": f"unknown tool {name}"}
    fn, props, req = TOOLS[name]
    missing = [r for r in req if r not in (args or {})]
    if missing:
        return {"error": f"missing arguments: {', '.join(missing)}"}
    clean = {k: v for k, v in (args or {}).items() if k in props}
    try:
        return fn(job, **clean)
    except Exception as e:  # noqa: BLE001 — tool errors go back to the model, they never crash the run
        return {"error": f"{type(e).__name__}: {e}"}
