"""ONE STUDIO - QS BoQ Service (HTTP API).

Reads the Bills of Quantities in a tender PDF, prices every line the way a QS would (rate book, conversions,
build-ups, scaling, extra-over, policy) and returns a priced Excel BoQ, a priced tender PDF and a QS work queue.

Studio owns tenders, users and storage. This service only keeps:
  JOBS_DIR       one folder per priced run (inputs + outputs + report.json)
  KNOWLEDGE_DIR  the company's QS knowledge (thesaurus, recipes, policy, learned mappings)
  RATE_LIBRARY_DIR optional named rate books (library_id=<file stem>)
"""
import json
import os
import re
import time
import uuid

from starlette.concurrency import run_in_threadpool  # noqa: F401  (light reads)

from . import offload
from collections import Counter

import pymupdf as fitz
from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

VERSION = "1.2.0"


def _load_env(path=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")):
    """Local runs: read KEY=value lines from .env next to the app (real environment variables win)."""
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v:
            os.environ.setdefault(k.strip(), v)
    for a, b in (("QS_AGENT_PROVIDER", "AGENT_PROVIDER"), ("QS_AGENT_MODEL", "AGENT_MODEL")):
        if os.environ.get(a) and not os.environ.get(b):
            os.environ[b] = os.environ[a]


_load_env()
JOBS = os.environ.get("JOBS_DIR", "/data/boq-jobs")
API_KEY = os.environ.get("BOQ_API_KEY")          # optional shared secret between Studio and this service
os.makedirs(JOBS, exist_ok=True)

app = FastAPI(title="ONE STUDIO QS BoQ Service", version=VERSION,
              description="Tender BoQ reading and pricing. See README.md and INTEGRATION.md.")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:3100").split(","),
                   allow_methods=["*"], allow_headers=["*"])

FILES = {"priced_boq.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "tender_priced.pdf": "application/pdf", "boq_pages.pdf": "application/pdf",
         "boq_review.pdf": "application/pdf", "report.json": "application/json"}
KNOW = {"synonyms": "synonyms.json", "recipes": "recipes.json", "policy": "policy.json"}
SOURCEABLE = {"none", "closest"}      # statuses the sourcing module may price without force=true


# ------------------------------------------------------------------------ helpers
def _auth(key):
    if API_KEY and key != API_KEY:
        raise HTTPException(401, "Invalid API key")


def _json(s, name):
    if s in (None, ""):
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError as e:
        raise HTTPException(422, f"{name} is not valid JSON: {e}") from e


def _library(library_id, upload_bytes, upload_name):
    if upload_bytes is not None:
        return upload_bytes, upload_name
    if not library_id:
        raise HTTPException(422, "rate_library file or library_id is required")
    if not re.fullmatch(r"[\w.\- ]+", library_id):
        raise HTTPException(422, "Invalid library_id")
    d = os.environ.get("RATE_LIBRARY_DIR", "/data/rate-library")
    for ext in (".xlsx", ".csv", ".json", ".pdf"):
        p = os.path.join(d, library_id + ext)
        if os.path.exists(p):
            return open(p, "rb").read(), os.path.basename(p)
    raise HTTPException(422, f"No rate library '{library_id}' in {d}")


def _dir(job):
    if not re.fullmatch(r"[a-f0-9]{32}", job) or not os.path.isdir(os.path.join(JOBS, job)):
        raise HTTPException(404, "Unknown priced BoQ")
    return os.path.join(JOBS, job)


def _report(job):
    return json.load(open(os.path.join(_dir(job), "report.json")))


def _save_job(job, outs, report, inputs, overrides):
    d = os.path.join(JOBS, job)
    os.makedirs(d)
    for k, v in list(outs.items()) + list(inputs.items()):
        with open(os.path.join(d, k), "wb") as fh:
            fh.write(v)
    with open(os.path.join(d, "overrides.json"), "w") as fh:
        json.dump(overrides or {}, fh)
    with open(os.path.join(d, "report.json"), "w") as fh:
        json.dump(report, fh, default=str)


def _answer(job, report, **extra):
    return dict({"id": job, "summary": report["summary"], "needs_qs": len(report["needs_qs"]),
                 "library_key": report["library_key"], "files": {k: f"/v1/boq/{job}/files/{k}" for k in FILES}}, **extra)


def _rerun(job, new_overrides, remember, full=False, force_ids=()):
    """Re-price an existing job with its previous overrides plus new ones. Returns a NEW job (runs are immutable).
    By default only the changed lines are re-priced (about a second); full=True runs the whole engine again
    (re-reads the bill, applies newly learned mappings everywhere, renders the PDFs). A value of null removes an
    earlier override (the line goes back to the engine)."""
    from .boq.service import reprice_fast, run
    d = _dir(job)
    rep = _report(job)
    names = os.listdir(d)
    lib = next(f for f in names if f.startswith("library"))
    comp = next((f for f in names if f.startswith("company")), None)
    prev = json.load(open(os.path.join(d, "overrides.json"))) if "overrides.json" in names else {}
    merged = dict(prev)
    changed = set()
    for k, v in (new_overrides or {}).items():
        if v is None:
            if merged.pop(k, None) is not None:
                changed.add(k)
        elif merged.get(k) != v:
            merged[k] = v
            changed.add(k)
    changed |= set(force_ids)
    inputs = {f: open(os.path.join(d, f), "rb").read() for f in ("tender.pdf", lib, comp) if f}
    if full or not rep.get("items"):
        outs, report = run(inputs["tender.pdf"], inputs[lib], rep["library"], rep["tender"], merged, rep.get("region"),
                           inputs.get(comp), comp, rep.get("policy_overrides"), remember=False)
    else:
        outs, report = reprice_fast(rep, inputs[lib], inputs.get(comp), comp, merged, changed, rep.get("policy_overrides"))
    if remember and new_overrides:          # learn only the decisions made in THIS call
        from .boq.kb import Knowledge, signature
        kb = Knowledge()
        for it in report["items"]:
            ov = new_overrides.get(it["id"])
            if ov is None or (isinstance(ov, dict) and ov.get("source") in ("market", "agent")):
                continue
            dd = ov if isinstance(ov, dict) else {"rate": float(ov)}
            dd = {k: v for k, v in dd.items() if k in ("code", "rate", "factor", "note")}
            kb.remember(report["library_key"], signature(it), dict(dd, example=(it.get("resolved") or it["text"])[:120], unit=it["unit"]))
            report["learned_now"].append(it["id"])
    new = uuid.uuid4().hex
    report.update(id=new, previous=job, policy_overrides=rep.get("policy_overrides"),
                  created=time.strftime("%Y-%m-%dT%H:%M:%S"), changed=sorted(changed))
    if not report.get("totals") and rep.get("totals"):
        report["totals"] = rep["totals"]
    _save_job(new, outs, report, inputs, merged)
    _copy_agent(job, new)
    return new, report


# ------------------------------------------------------------------------ health
@app.exception_handler(offload.PricingProcessStopped)
async def _pricing_stopped(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse({"detail": str(exc), "retryable": True}, status_code=503)


@app.get("/health")
def health():
    return {"ok": True, "service": "qs-boq", "version": VERSION}


# ------------------------------------------------------------------------ BoQ
@app.post("/v1/boq/extract")
async def boq_extract(tender_pdf: UploadFile = File(...), x_api_key: str | None = Form(None)):
    """Read the Bills of Quantities only: bills, items, units, quantities, PC/provisional sums. No pricing."""
    _auth(x_api_key)
    from .boq.extract import extract, full_description
    data = await tender_pdf.read()
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Not a readable PDF: {e}") from e
    from .boq.structure import structure
    b = extract(doc)
    for it in b["items"]:
        it["full_description"] = full_description(it)
    return {"items": b["items"], "structure": structure(b, doc),
            "summary": {"items": len(b["items"]), "by_kind": Counter(i["kind"] for i in b["items"]),
                        "by_class": Counter(i["row_class"] for i in b["items"]), "groups": Counter(i["group"] for i in b["items"])}}


@app.post("/v1/boq/price", status_code=201)
async def boq_price(tender_pdf: UploadFile = File(...), rate_library: UploadFile | None = File(None),
                    library_id: str | None = Form(None),
                    company_rates: UploadFile | None = File(None, description="Company price list / supplier quotes (.xlsx/.csv/.json); checked before the rate book"),
                    rate_overrides: str | None = Form(None, description='JSON {item_id: rate} or {item_id: {"code": "R0041", "factor": 1}}'),
                    region: str | None = Form(None, description='Rate-book region column, e.g. "S. Rift" for Kajiado'),
                    policy: str | None = Form(None, description="JSON policy overrides for this run (see knowledge/policy.json)"),
                    remember: bool = Form(False, description="Save the QS decisions in rate_overrides as learned mappings"),
                    x_api_key: str | None = Form(None)):
    """Price a tender's BoQ. Returns a job id, the summary and links to the priced files."""
    _auth(x_api_key)
    from .boq.service import run
    data = await tender_pdf.read()
    lib_bytes, lib_name = _library(library_id, await rate_library.read() if rate_library else None,
                                   rate_library.filename if rate_library else None)
    comp = await company_rates.read() if company_rates else None
    overrides = _json(rate_overrides, "rate_overrides")
    try:
        # the pricing is CPU work: run it off the event loop so /health and the item reads of other requests are answered
        # while a large bill is priced (before, one pricing blocked this worker's every request until it finished)
        outs, report = await offload.run(run, data, lib_bytes, lib_name, tender_pdf.filename or "tender.pdf", overrides, region, comp,
                                               company_rates.filename if company_rates else None, _json(policy, "policy"), remember=remember)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    job = uuid.uuid4().hex
    report.update(id=job, policy_overrides=_json(policy, "policy"), created=time.strftime("%Y-%m-%dT%H:%M:%S"))
    inputs = {"tender.pdf": data, "library" + os.path.splitext(lib_name or ".xlsx")[1]: lib_bytes}
    if comp:
        inputs["company" + os.path.splitext(company_rates.filename or ".xlsx")[1]] = comp
    _save_job(job, outs, report, inputs, overrides)
    return _answer(job, report)


@app.get("/v1/boq/{job}")
def boq_get(job: str):
    """Full report: every line with status, rate, amount, basis, components and alternatives."""
    return JSONResponse(_report(job))


@app.get("/v1/boq/{job}/items")
def boq_items(job: str, status: str | None = Query(None, description="Comma list, e.g. closest,none,market")):
    """The QS work queue (filter by status)."""
    items = _report(job)["items"]
    if status:
        want = set(status.split(","))
        items = [i for i in items if i["status"] in want]
    return {"id": job, "count": len(items), "items": items}


@app.post("/v1/boq/{job}/reprice", status_code=201)
async def boq_reprice(job: str, rate_overrides: str = Form(...), remember: bool = Form(True),
                      full: bool = Form(False, description="Run the whole engine again (slower; renders PDFs, applies learned mappings)"),
                      x_api_key: str | None = Form(None)):
    """QS rates / rate-book choices from Studio. Keeps earlier overrides on the job, re-prices, and (by default)
    learns the new decisions so the same wording is priced the same way on future tenders."""
    _auth(x_api_key)
    new, report = await offload.run(_rerun, job, _json(rate_overrides, "rate_overrides"), remember, full=full)
    return _answer(new, report, previous=job, learned=report["learned_now"])


@app.get("/v1/boq/{job}/files/{name}")
def boq_file(job: str, name: str):
    if name not in FILES:
        raise HTTPException(404, "Unknown file")
    d = _dir(job)
    p = os.path.join(d, name)
    if not os.path.exists(p) and name.endswith(".pdf"):          # fast re-prices render the PDFs on first download
        from .boq.service import render_pdfs, run
        rep = _report(job)
        pdf = open(os.path.join(d, "tender.pdf"), "rb").read()
        if rep.get("totals") is not None:
            outs = render_pdfs(pdf, rep)
        else:
            names = os.listdir(d)
            lib = next(f for f in names if f.startswith("library"))
            comp = next((f for f in names if f.startswith("company")), None)
            ov = json.load(open(os.path.join(d, "overrides.json")))
            outs, _ = run(pdf, open(os.path.join(d, lib), "rb").read(), rep["library"], rep["tender"], ov, rep.get("region"),
                          open(os.path.join(d, comp), "rb").read() if comp else None, comp, rep.get("policy_overrides"))
            outs = {k: v for k, v in outs.items() if k.endswith(".pdf")}
        for k, v in outs.items():
            with open(os.path.join(d, k), "wb") as fh:
                fh.write(v)
    if not os.path.exists(p):
        raise HTTPException(404, f"{name} is not available for this job")
    return FileResponse(p, media_type=FILES[name], filename=name)


# ------------------------------------------------------------------------ sourcing hook (for the search module)
@app.get("/v1/boq/{job}/sourcing")
def boq_sourcing(job: str, status: str = Query("none,closest", description="Which lines need a market price")):
    """Lines the sourcing module should look up, with a clean search hint and the spec attributes the price must
    respect. The search module returns prices to POST /v1/boq/{job}/market-prices."""
    from .market.lines import sourcing_lines
    rep = _report(job)
    out = sourcing_lines(rep, statuses=status)
    pol = rep.get("policy", {})
    return {"id": job, "count": len(out), "region": rep.get("region"),
            "rate_basis": {"vat_inclusive": pol.get("rates_include_vat", True), "currency": "KES"}, "items": out}


@app.post("/v1/boq/{job}/market-prices", status_code=201)
async def boq_market_prices(job: str, body: dict = Body(..., examples=[{"prices": [{
        "item_id": "I0457", "price": 2150, "unit": "nr", "vat": "incl", "price_basis": "supply", "confidence": 0.8,
        "sources": [{"supplier": "Example Electricals", "url": "https://example.co.ke/p/123", "price": 2150, "as_of": "2026-11-20"}]}],
        "force": False}]), x_api_key: str | None = Header(None, description="Sent as the X-API-Key header (JSON endpoint)")):
    """Prices found by the sourcing module. Each becomes a 'market' line (flagged for the QS to confirm), with its
    sources in the basis. Firm lines are not overwritten unless force=true. Market prices are never learned."""
    _auth(x_api_key)
    from .boq.extract import unit_of
    rep = _report(job)
    by_id = {i["id"]: i for i in rep["items"]}
    accepted, rejected = {}, []
    for p in body.get("prices", []):
        it = by_id.get(p.get("item_id"))
        why = None
        if not it:
            why = "unknown item_id"
        elif p.get("price") is None and p.get("rate") is None:
            why = "price missing"
        elif p.get("unit") and (unit_of(p["unit"]) or p["unit"]) != it["unit"]:
            why = f"unit {p['unit']} does not match the bill unit {it['unit']}"
        elif it["status"] not in SOURCEABLE and not body.get("force"):
            why = f"line is already {it['status']}; send force=true to replace"
        if why:
            rejected.append({"item_id": p.get("item_id"), "reason": why})
            continue
        accepted[it["id"]] = dict({k: v for k, v in p.items() if k != "item_id"}, source="market")
    if not accepted:
        raise HTTPException(422, {"accepted": 0, "rejected": rejected})
    new, report = await offload.run(_rerun, job, accepted, remember=False)
    return _answer(new, report, previous=job, accepted=len(accepted), rejected=rejected)


@app.post("/v1/qs/describe")
def qs_describe(body: dict = Body(..., examples=[{"items": [{"text": "32A SP MCB", "unit": "No"}]}])):
    """How the engine reads a description: the search hint, spec attributes (sizes, amps, cores, bar, class) and the
    normalised unit. ONE STUDIO uses it so price-list and catalogue entries are matched to bill lines exactly the way
    the engine matches them."""
    from .boq.extract import unit_of
    from .boq.match import attrs
    from .market.lines import hint
    out = []
    for it in (body.get("items") or [])[:5000]:
        t = str(it.get("text") or "")
        a = attrs(t)
        out.append({"hint": hint({"text": t, "resolved": t}), "spec": {k: sorted(v) for k, v in a.items() if isinstance(v, set) and v},
                    "unit": unit_of(str(it.get("unit") or "")) or (str(it.get("unit") or "").strip().lower() or None)})
    return {"items": out}


# ------------------------------------------------------------------------ QS knowledge (company layer)
@app.get("/v1/qs/knowledge/{name}")
def qs_get(name: str):
    """The effective knowledge (shipped defaults + company layer)."""
    from .boq.kb import Knowledge
    k = Knowledge()
    if name == "synonyms":
        return {"groups": k.groups, "phrases": k.phrases}
    if name == "recipes":
        return {"recipes": k.recipes}
    if name == "policy":
        return k.policy
    raise HTTPException(404, "synonyms | recipes | policy")


@app.put("/v1/qs/knowledge/{name}")
async def qs_put(name: str, body: str = Form(..., description="JSON for the company layer of this file"),
                 x_api_key: str | None = Form(None)):
    """Company additions: synonyms {groups, phrases}, recipes {recipes}, policy {key: value}. Shipped defaults stay."""
    _auth(x_api_key)
    if name not in KNOW:
        raise HTTPException(404, "synonyms | recipes | policy")
    data = _json(body, name)
    d = os.environ.get("KNOWLEDGE_DIR", "/data/qs-knowledge")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, KNOW[name]), "w") as fh:
        json.dump(data, fh, indent=1)
    return {"saved": name}


@app.get("/v1/qs/mappings/{library_key}")
def qs_mappings(library_key: str):
    from .boq.kb import Knowledge
    m = Knowledge().mappings(library_key)
    return {"library_key": library_key, "count": len(m), "mappings": m}


@app.post("/v1/qs/mappings/{library_key}")
async def qs_add_mapping(library_key: str, description: str = Form(...), unit: str = Form(...),
                         code: str | None = Form(None), rate: float | None = Form(None), factor: float = Form(1.0),
                         note: str | None = Form(None), x_api_key: str | None = Form(None)):
    """Teach a mapping directly: this bill wording (lead-in > item) = this rate-book item or rate."""
    _auth(x_api_key)
    from .boq.extract import unit_of
    from .boq.kb import Knowledge, signature
    if not code and rate is None:
        raise HTTPException(422, "code or rate is required")
    parts = [p.strip() for p in description.split(">")]
    item = {"leadin": parts[0] if len(parts) > 1 else "", "sub": parts[1] if len(parts) > 2 else None,
            "text": parts[-1], "resolved": parts[-1], "unit": unit_of(unit) or unit}
    dec = {k: v for k, v in {"code": code, "rate": rate, "factor": factor, "note": note}.items() if v is not None}
    Knowledge().remember(library_key, signature(item), dict(dec, example=description[:120], unit=item["unit"]))
    return {"saved": signature(item)}


# ------------------------------------------------------------------------ QS agent
def _copy_agent(src_job, dst_job):
    import shutil
    s = os.path.join(_dir(src_job), "agent")
    if os.path.isdir(s):
        shutil.copytree(s, os.path.join(JOBS, dst_job, "agent"), dirs_exist_ok=True)


@app.get("/v1/agent/tools")
def agent_tools():
    """Tool definitions (JSON schema) for an external agent - e.g. Studio's assistant - to drive the QS tools."""
    from .agent.tools import manifest
    return {"tools": manifest(), "call": "POST /v1/boq/{job}/agent/tools/{name} with the arguments as JSON"}


@app.post("/v1/boq/{job}/agent/tools/{name}")
async def agent_tool_call(job: str, name: str, args: dict = Body(default={}), x_api_key: str | None = Header(None)):
    """Run one QS tool on a priced job. Rates are always computed by the service, never accepted from the caller."""
    _auth(x_api_key)
    from .agent.tools import Job, call
    return call(Job(_dir(job)), name, args)


@app.post("/v1/boq/{job}/agent/run", status_code=202)
async def agent_run(job: str, body: dict = Body(default={}, examples=[{"max_lines": 40, "statuses": "none,closest",
                                                                      "bill": None, "provider": "openai", "model": "gpt-4.1"}]),
                    x_api_key: str | None = Header(None)):
    """Start the built-in agent on the job's open lines (background). Needs AGENT_PROVIDER + key on the server."""
    _auth(x_api_key)
    from .agent.runner import start
    st = start(_dir(job), provider=body.get("provider"), model=body.get("model"), max_lines=int(body.get("max_lines", 40)),
               statuses=body.get("statuses", "none,closest"), bill=body.get("bill"), item_ids=body.get("item_ids"))
    if st.get("state") == "error":
        raise HTTPException(422, st["error"])
    return st


@app.get("/v1/boq/{job}/agent")
def agent_state(job: str):
    """Run status, proposals, questions for the QS, and lines routed to sourcing / provisional sums."""
    from .agent.tools import Job
    j = Job(_dir(job))
    return {"run": j.load("run.json", {}), "proposals": list(j.load("proposals.json", {}).values()),
            "questions": list(j.load("questions.json", {}).values()), "routed": list(j.load("routed.json", {}).values()),
            "rejected": list(j.load("rejected.json", {}).values())}


@app.post("/v1/boq/{job}/agent/apply", status_code=201)
async def agent_apply(job: str, body: dict = Body(default={}), x_api_key: str | None = Header(None)):
    """Put the agent's proposals on the bill as 'Agent proposal - confirm' lines (own colour, own total row).
    Nothing is learned. body: {"item_ids": [...]} or {} for all proposals."""
    _auth(x_api_key)
    from .agent.tools import Job
    props = Job(_dir(job)).load("proposals.json", {})
    ids = body.get("item_ids") or list(props)
    ov = {i: {"source": "agent", **{k: props[i][k] for k in ("rate", "components", "allowances", "rationale", "confidence",
                                                             "spec_refs", "proposal_id")}} for i in ids if i in props}
    if not ov:
        raise HTTPException(422, "No proposals to apply")
    new, report = await offload.run(_rerun, job, ov, remember=False)
    _copy_agent(job, new)
    return _answer(new, report, previous=job, applied=len(ov))


@app.post("/v1/boq/{job}/agent/accept", status_code=201)
async def agent_accept(job: str, body: dict = Body(...), x_api_key: str | None = Header(None)):
    """The QS accepts agent lines. They become QS decisions (status 'user') and are learned for future tenders:
    a single like-for-like rate-book item is remembered as that code, a build-up as its computed rate and recipe."""
    _auth(x_api_key)
    from .agent.tools import Job
    j = Job(_dir(job))
    props = j.load("proposals.json", {})
    ids = body.get("item_ids") or []
    dec = {}
    for i in ids:
        p = props.get(i)
        if not p:
            continue
        cs = p["components"]
        note = f"Agent {p['method']} accepted by QS: {p['rationale'][:160]}"
        if any(c.get("market_evidence") for c in cs):
            dec[i] = {"rate": p["rate"], "note": note, "components": cs, "allowances": p["allowances"]}
            continue
        if len(cs) == 1 and not p["allowances"] and not cs[0].get("market_evidence"):
            dec[i] = {"code": cs[0]["code"], "factor": cs[0]["qty"], "note": note}
        else:
            dec[i] = {"rate": p["rate"], "note": note + " | " + " + ".join(f"{c['code']} x {c['qty']:g}" for c in cs)}
    if not dec:
        raise HTTPException(422, "None of the item_ids has a proposal")
    new, report = await offload.run(_rerun, job, dec, remember=bool(body.get("remember", True)) and not any(c.get("market_evidence") for i in dec for c in props[i]["components"]))
    _copy_agent(job, new)
    acc = j.load("accepted.json", {})
    acc.update({i: {"proposal": props[i], "at": time.strftime("%Y-%m-%dT%H:%M:%S")} for i in dec})
    Job(_dir(new)).save("accepted.json", acc)
    return _answer(new, report, previous=job, accepted=list(dec), learned=report["learned_now"])


@app.post("/v1/boq/{job}/agent/reject")
async def agent_reject(job: str, body: dict = Body(...), x_api_key: str | None = Header(None)):
    """Reject proposals (kept in rejected.json with the reason, so the agent does not propose them again)."""
    _auth(x_api_key)
    from .agent.tools import Job
    j = Job(_dir(job))
    props, rej = j.load("proposals.json", {}), j.load("rejected.json", {})
    for i in body.get("item_ids") or []:
        if i in props:
            rej[i] = dict(props.pop(i), reason=body.get("reason"), rejected_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    j.save("proposals.json", props)
    j.save("rejected.json", rej)
    return {"rejected": len(body.get("item_ids") or []), "open_proposals": len(props)}


@app.post("/v1/boq/{job}/agent/answer")
async def agent_answer(job: str, body: dict = Body(...), x_api_key: str | None = Header(None)):
    """The QS answers one of the agent's questions. The answer is kept on the job and given to the agent when it
    works the line again (POST /agent/run with {"item_ids": [...]})."""
    _auth(x_api_key)
    from .agent.tools import Job
    j = Job(_dir(job))
    iid, ans = body.get("item_id"), (body.get("answer") or "").strip()
    qs = j.load("questions.json", {})
    if iid not in qs or not ans:
        raise HTTPException(422, "item_id must have an open question, and answer is required")
    a = j.load("answers.json", {})
    a[iid] = {"question": qs.pop(iid)["question"], "answer": ans, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    j.save("answers.json", a)
    j.save("questions.json", qs)
    return {"answered": iid, "open_questions": len(qs)}


# ------------------------------------------------------------------------ market-price agent (step 2)
@app.post("/v1/boq/{job}/market/run", status_code=202)
async def market_run(job: str, body: dict = Body(default={}, examples=[{"item_ids": None, "statuses": None, "max_lines": 20}]),
                     x_api_key: str | None = Header(None)):
    """Search the web for supplier prices: the lines the QS agent routed to sourcing, plus item_ids, plus any lines
    in `statuses` (e.g. "none"). Runs in the background; poll GET /market."""
    _auth(x_api_key)
    from .market.agent import start
    st = start(_dir(job), model=body.get("model"), item_ids=body.get("item_ids"), include_statuses=body.get("statuses"),
               max_lines=int(body.get("max_lines", 20)), families=body.get("families"),
               max_tokens=body.get("max_tokens"), max_web_searches=body.get("max_web_searches"))
    if st.get("state") == "error":
        raise HTTPException(422, st["error"])
    return st


@app.get("/v1/boq/{job}/market")
def market_state(job: str):
    from .agent.tools import Job
    j = Job(_dir(job))
    return {"run": j.load("market_run.json", {}), "lines": list(j.load("market.json", {}).values())}


@app.post("/v1/boq/{job}/market/accept", status_code=201)
async def market_accept(job: str, body: dict = Body(..., examples=[{"item_id": "I0654", "candidate": 0}]),
                        x_api_key: str | None = Header(None)):
    """The QS picks a market price for a line: a candidate index, "suggested" (the median), or {"price": n} for their own
    quote. It goes on the bill as a 'market' line (VAT and the fixing uplift from policy). Returns the new job."""
    _auth(x_api_key)
    from .agent.tools import Job
    j = Job(_dir(job))
    m = j.load("market.json", {})
    iid = body.get("item_id")
    res = m.get(iid) or {}
    vat_in = (j.report.get("policy") or {}).get("rates_include_vat", True)
    pick = body.get("candidate", "suggested")
    if body.get("price") is None and body.get("confirm_complete_rate") is not True:
        raise HTTPException(422, "Send supplier evidence to QS first; direct application requires explicit confirmation of complete BoQ scope")
    if body.get("price") is not None:
        ov = {"price": float(body["price"]), "vat": body.get("vat") or ("incl" if vat_in else "excl"),
              "price_basis": body.get("price_basis", "supply"), "supplier": body.get("supplier") or "QS quote",
              "source_url": body.get("url"), "as_of": time.strftime("%Y-%m-%d"), "source": "market"}
        chosen = "own"
    elif isinstance(pick, int) and 0 <= pick < len(res.get("candidates") or []):
        c = res["candidates"][pick]
        if c.get("unit_price") is None:
            raise HTTPException(422, "That candidate has no usable KES unit price")
        ov = {"price": c["unit_price"], "vat": "incl" if vat_in else "excl",   # unit_price is already on the rate-book VAT basis
              "price_basis": "supply_and_fix" if c.get("price_basis") == "supply_and_fix" else "supply",
              "sources": [{"supplier": c.get("supplier"), "url": c.get("url"), "price": c.get("price"),
                           "as_of": c.get("as_of")}], "confidence": 0.8 if c.get("spec_match") == "exact" else 0.6,
              "source": "market"}
        chosen = pick
    elif pick == "suggested" and res.get("suggested"):
        use = [c for c in res["candidates"] if c.get("usable")]
        ov = {"price": res["suggested"]["rate"], "vat": "incl" if vat_in else "excl", "price_basis": "supply",
              "sources": [{"supplier": c.get("supplier"), "url": c.get("url"), "price": c.get("price"), "as_of": c.get("as_of")}
                          for c in use], "confidence": 0.7, "source": "market"}
        chosen = "suggested"
    else:
        raise HTTPException(422, "No market price to accept for this line")
    if iid not in {i["id"] for i in j.report["items"]}:
        raise HTTPException(422, "unknown item_id")
    new, report = await offload.run(_rerun, job, {iid: ov}, remember=False)
    nj = Job(_dir(new))
    nm = nj.load("market.json", {})
    nm.setdefault(iid, {"item_id": iid, "candidates": []})["chosen"] = chosen
    nj.save("market.json", nm)
    return _answer(new, report, previous=job, accepted=iid)


@app.post("/v1/qs/market-policy")
async def market_policy(body: dict = Body(..., examples=[{"supply_only_uplift_pct": 15, "job": None}]),
                        x_api_key: str | None = Header(None)):
    """How supply prices become bill rates: the fixing uplift (labour, accessories, transport, margin) added to a
    supply-only market price, and VAT. Saved in the company policy. With "job", re-prices that job's market lines."""
    _auth(x_api_key)
    from .boq.kb import Knowledge
    d = os.environ.get("KNOWLEDGE_DIR", "/data/qs-knowledge")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "policy.json")
    cur = json.load(open(p)) if os.path.exists(p) else {}
    mp = dict(Knowledge().policy.get("market_prices") or {})
    for k in ("supply_only_uplift_pct", "vat_pct", "max_age_days"):
        if body.get(k) is not None:
            v = float(body[k])
            if not 0 <= v <= (365 if k == "max_age_days" else 100):
                raise HTTPException(422, f"{k} out of range")
            mp[k] = v
    cur["market_prices"] = mp
    with open(p, "w") as fh:
        json.dump(cur, fh, indent=1)
    out = {"market_prices": mp}
    if body.get("job"):
        ids = [i["id"] for i in _report(body["job"])["items"] if i["status"] == "market"]
        if ids:
            new, report = await offload.run(_rerun, body["job"], {}, remember=False, force_ids=ids)
            out.update(_answer(new, report, previous=body["job"], repriced=len(ids)))
    return out


# ------------------------------------------------------------------------ local QS app (spreadsheet UI)
@app.get("/v1/jobs")
def jobs_list():
    """Priced BoQs on this machine, newest first; only the latest version of each line of edits."""
    out, prevs = [], set()
    for d in os.listdir(JOBS):
        p = os.path.join(JOBS, d, "report.json")
        if not os.path.exists(p):
            continue
        try:
            r = json.load(open(p))
        except (json.JSONDecodeError, OSError):
            continue
        prevs.add(r.get("previous"))
        out.append({"id": d, "tender": r.get("tender"), "library": r.get("library"), "total": r["summary"].get("total"),
                    "items": len(r.get("items") or []), "previous": r.get("previous"),
                    "created": r.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(p)))})
    out = [o for o in out if o["id"] not in prevs]
    out.sort(key=lambda o: o["created"], reverse=True)
    return {"jobs": out}


@app.get("/v1/boq/{job}/sheet")
def boq_sheet(job: str):
    """Everything the spreadsheet screen needs, in one call."""
    from .sheet import sheet
    return sheet(_dir(job))


@app.get("/v1/config")
def config():
    """What is configured on this machine (never the keys themselves)."""
    from .boq.kb import Knowledge
    return {"qs_agent": {"provider": os.environ.get("AGENT_PROVIDER") or None, "model": os.environ.get("AGENT_MODEL") or "gpt-5.4",
                         "key_set": bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))},
            "market_agent": {"model": os.environ.get("MARKET_AGENT_MODEL") or os.environ.get("AGENT_MODEL") or "gpt-5.4",
                             "key_set": bool(os.environ.get("OPENAI_API_KEY")),
                             "country": os.environ.get("MARKET_COUNTRY", "KE"),
                             "policy": Knowledge().policy.get("market_prices")},
            "rate_libraries": sorted(os.path.splitext(f)[0] for f in os.listdir(os.environ.get("RATE_LIBRARY_DIR", "/data/rate-library"))
                                     if f.endswith((".xlsx", ".csv", ".json"))) if os.path.isdir(os.environ.get("RATE_LIBRARY_DIR", "/data/rate-library")) else []}


_UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
if os.path.isdir(_UI):
    from fastapi.staticfiles import StaticFiles
    app.mount("/ui", StaticFiles(directory=_UI), name="ui")

    @app.get("/", include_in_schema=False)
    def ui_home():
        return FileResponse(os.path.join(_UI, "index.html"))
