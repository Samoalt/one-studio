"""COM09 reproducible browser walkthrough: the Commercial Agent over the real QS engine (its own process) with the
deterministic research fixture (no web, no OpenAI, no cost) and the mock model for everything else.

Usage:  python scripts/com09_walkthrough.py
Output: OUT (default /tmp/com09): research in progress, completed outcome, Price Index reuse (desktop dark/light,
        mobile dark), the agent's processing detail, the authorise dialog, and report.json (contrast checks).
        Requires Playwright and Google Chrome."""

import json, os, socket, subprocess, sys, tempfile, threading, time
tmp = os.environ.get("COM09_DB", "/tmp/com09db")
import shutil; shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, REPO)
with socket.socket() as sk:
    sk.bind(("127.0.0.1", 0)); QPORT = sk.getsockname()[1]
FXP = f"{tmp}/market_fixture.json"
qenv = dict(os.environ, JOBS_DIR=f"{tmp}/jobs", KNOWLEDGE_DIR=f"{tmp}/k", RATE_LIBRARY_DIR=f"{tmp}/r", AGENT_PROVIDER="none",
            MARKET_PROVIDER="fixture", MARKET_FIXTURE=FXP, QS_PRICING_PROCESSES="1")
for k in ("DATABASE_URL", "STORAGE_DIR", "OPENAI_API_KEY"): qenv.pop(k, None)
qs_proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(QPORT), "--workers", "2"],
                           cwd=f"{REPO}/services/qs-boq", env=qenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.environ.update(LLM_PROVIDER="mock", DATABASE_URL=f"sqlite:///{tmp}/t.db", STORAGE_DIR=f"{tmp}/st", BOQ_SERVICE_URL=f"http://127.0.0.1:{QPORT}")
import httpx
for _ in range(150):
    try:
        if httpx.get(f"http://127.0.0.1:{QPORT}/health", timeout=1).status_code == 200: break
    except httpx.HTTPError: time.sleep(0.2)
from app.db import init_db, session_scope
from app import auth, commercial, qs, preparation
init_db(); auth.create_owner("o@x.example", "correct-horse-battery", "Owner", "Demo Office")
import uvicorn
from app.main import app
from app.worker import run_pending
from app.models import Job, MarketSearch, Organisation, Project, Task
from app.documents import store_upload
PORT = int(os.environ.get("PORT", "8232")); U = f"http://127.0.0.1:{PORT}"
threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start(); time.sleep(3)
c = httpx.Client(base_url=U, timeout=300); c.post("/login", data={"email": "o@x.example", "password": "correct-horse-battery"})
FIX = f"{REPO}/tests/fixtures"; QFX = f"{REPO}/services/qs-boq/tests/fixtures"


def proj(title, company):
    tender = open(f"{FIX}/tender.txt", "rb").read(); prof = open(f"{FIX}/company_profile.txt", "rb").read()
    pid = c.post("/api/v2/projects", data={"title": title, "new_company": company, "scope": "complete"},
                 files=[("tender_files", ("tender.txt", tender, "text/plain")), ("company_files", ("profile.txt", prof, "text/plain"))]).json()["id"]
    for _ in range(8): run_pending()
    for _ in range(6):
        v = c.get(f"/api/v2/projects/{pid}/command").json()
        qq = [d for d in v["decisions"] if d["action"]["type"] in ("answer", "decision")]
        if not qq: break
        c.post(f"/api/v2/projects/{pid}/answers", json={"confirm": True, "answers": {str(d["action"]["question"]): (d["action"]["options"][0]["value"] if d["action"]["options"] and isinstance(d["action"]["options"][0], dict) else "No") for d in qq}})
        for _ in range(3): run_pending()
    with session_scope() as s:
        p = s.get(Project, pid); return pid, p.job_id, p.tender_id


def price(jid, tid, rb):
    doc = store_upload("tender", tid, "kajiado_boq_sample.pdf", open(f"{QFX}/kajiado_boq_sample.pdf", "rb").read())
    c.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": rb, "region": "", "document_id": doc})


with session_scope() as s:
    o = s.query(Organisation).first()
    o.settings = dict(o.settings or {}, supply_only_uplift_pct=0, research={"auto_apply_web_regions": ["*"]})
c.post("/rate-books", data={"name": "Sample rate book"}, files={"file": ("SAMPLE_rate_library.xlsx", open(f"{QFX}/SAMPLE_rate_library.xlsx", "rb").read())})
from app.models import RateBook
with session_scope() as s: rb = s.query(RateBook).order_by(RateBook.id.desc()).first().id


def cand(v, url, p, **kw):
    d = dict(variant=v, supplier="Supplier " + url.rsplit("/", 1)[-1], product="Product " + v, url=url, price=p, currency="KES", vat="incl",
             price_basis="supply_and_fix", pack_qty=1, sold_as="each", as_of=None, spec_match="exact", differences="", _page_check=True); d.update(kw); return d
S = ["I0047", "I0048", "I0049", "I0050", "I0051"]
sock = [cand(i, f"https://sockets.example/{i}/a", 200 + 10 * n) for n, i in enumerate(S)] + [cand(i, f"https://sockets.example/{i}/b", 205 + 10 * n) for n, i in enumerate(S)]
sock[3] = cand("I0050", "https://sockets.example/I0050/a", 230, vat="unknown"); sock[8] = cand("I0050", "https://sockets.example/I0050/b", 236, vat="unknown")
json.dump({"rules": [
    {"match": r"^I0047 ", "candidates": [x for x in sock if x["variant"] == "I0047"], "tokens": {"input": 4200, "output": 600, "web_searches": 2}},
    {"match": r"I004[89] |I005[01] ", "candidates": [x for x in sock if x["variant"] != "I0047"], "tokens": {"input": 5000, "output": 700, "web_searches": 3}},
    {"match": r"I0052 |I0053 ", "candidates": [cand("I0052", "https://fit.example/65", 1200), cand("I0052", "https://fit.example/65b", 1260),
                                         cand("I0053", "https://fit.example/50", 700, _page_check=False)], "tokens": {"input": 3900, "output": 500, "web_searches": 2}},
    {"match": r"I0054 ", "candidates": [cand("I0054", "https://fit.example/32", 640, price_basis="supply")]},
    {"match": r"I0055 ", "candidates": []}]}, open(FXP, "w"))

# A: the first tender, research authorised within limits (the owner's decision, through the Studio endpoint)
pa, ja, ta = proj("Kajiado Water Supply Extension", "Olkejuado Pipeworks Ltd")
price(ja, ta, rb)
for _ in range(4): run_pending()
print("policy", c.post(f"/api/v2/projects/{pa}/commercial", data={"action": "authorise", "max_web_searches": "40", "max_tokens": "200000", "batch": "2"}).status_code)
for _ in range(10):  # the worker only, without the tick: the batch the QS service is researching stays 'running' in Studio
    run_pending()
    with session_scope() as s:
        if s.query(MarketSearch).filter_by(job_id=ja, state="running").count(): break
OUT = os.environ.get("OUT", "/tmp/com09"); os.makedirs(OUT, exist_ok=True)
CHECK = open(f"{REPO}/tests/theme/contrast.js").read()
from playwright.sync_api import sync_playwright
report = {}
pw = sync_playwright().start(); br = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])


def shoot(name, pid, dest="Workspace", js=None, ap="dark", vp=(1440, 900), full=True):
    ctx = br.new_context(viewport={"width": vp[0], "height": vp[1]}, device_scale_factor=1)
    ctx.add_init_script(f"try{{localStorage.setItem('studio.appearance', JSON.stringify({{studio:'{ap}',office:'light'}}))}}catch(e){{}}")
    pg = ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + "/"); pg.wait_for_function("typeof ccNav==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50"); time.sleep(0.5)
    pg.evaluate(f"openProject({pid})"); pg.wait_for_selector(".cc-nav", timeout=30000); time.sleep(1.5)
    pg.evaluate(f"ccNav('{dest}')"); time.sleep(2)
    if js: pg.evaluate(js); time.sleep(2)
    if not js: pg.evaluate("window.scrollTo(0,0)")
    key = f"{name}-{ap}-{'mobile' if vp[0] < 500 else 'desktop'}"
    report[key] = pg.evaluate(CHECK)
    if errs: report[key + "-errors"] = [{"kind": "js", "el": e[:300]} for e in errs]
    pg.screenshot(path=f"{OUT}/{key}.png", full_page=full and not js); ctx.close()


shoot("1-research-in-progress", pa)
shoot("1-research-in-progress", pa, ap="light")
shoot("1-research-in-progress", pa, vp=(390, 844), full=False)
shoot("1-research-in-progress-agent-detail", pa, js="ccAgent('commercial')")
for _ in range(16):  # the worker and its idle tick finish the work: collection, ingestion, application, reconciliation
    run_pending(); time.sleep(0.4); commercial.tick()
    with session_scope() as s:
        led = commercial.ledger(s.get(Job, ja))
        busy = s.query(Task).filter(Task.job_id == ja, Task.kind == "commercial_intel", Task.status.in_(["pending", "running"])).count()
    if led.get("state") in ("complete", "paused") and not busy: break
for _ in range(6): run_pending()
print("A", led.get("state"), led.get("counts"))
shoot("2-completed-outcome", pa)
shoot("2-completed-outcome", pa, ap="light")
shoot("2-completed-outcome", pa, vp=(390, 844), full=False)
shoot("2-completed-outcome-deliverables", pa, dest="Deliverables")
shoot("2-completed-outcome-agent-detail", pa, js="ccAgent('commercial')")
shoot("2-completed-outcome-unresolved", pa, js="ccUnresolved()")
shoot("2-completed-outcome-authorise", pa, js="ccAuthorise()")

# B: a second tender with the same products and no research authority: the Price Index answers it, at no cost
pb, jb, tb = proj("Isinya Borehole Reticulation", "Namanga Civils Ltd")
price(jb, tb, rb)
for _ in range(10):
    run_pending(); time.sleep(0.3); commercial.tick()
    with session_scope() as s:
        ledb = commercial.ledger(s.get(Job, jb))
        busy = s.query(Task).filter(Task.job_id == jb, Task.kind == "commercial_intel", Task.status.in_(["pending", "running"])).count()
    if ledb.get("state") in ("complete", "paused") and not busy: break
for _ in range(6): run_pending()
with session_scope() as s: nb = s.query(MarketSearch).filter_by(job_id=jb).count()
print("B", ledb.get("state"), ledb.get("counts"), "searches", nb)
shoot("3-price-index-reuse", pb)
shoot("3-price-index-reuse", pb, ap="light")
shoot("3-price-index-reuse-agent-detail", pb, js="ccAgent('commercial')")
br.close(); pw.stop(); qs_proc.kill()
json.dump(dict(report=report, first=dict(state=led.get("state"), counts=led.get("counts")), second=dict(state=ledb.get("state"), counts=ledb.get("counts"), searches=nb)),
          open(f"{OUT}/report.json", "w"), indent=1)
bad = {k: v for k, v in report.items() if v}
print("screens", len(report), "with failures", len(bad))
for k, v in bad.items(): print(k, [(f.get("el", "")[:70], f.get("ratio")) for f in v[:5]])
