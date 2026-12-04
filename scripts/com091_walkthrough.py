"""COM09.1 reproducible browser walkthrough: the Market Rate Agent's states in Studio (before authorisation, researching,
completed) and the large-BoQ Office workbook (3,450 synthetic lines; a refused change, then a save of only the changed
rates). Real QS engine in its own process, deterministic research fixture (no web, no OpenAI, no cost), mock model.

Usage:  python scripts/com091_walkthrough.py        Output: OUT (default /tmp/com091) + report.json (contrast checks)."""
import json, os, socket, subprocess, sys, tempfile, threading, time
tmp = os.environ.get("COM091_DB", "/tmp/com091db")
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
PORT = int(os.environ.get("PORT", "8234")); U = f"http://127.0.0.1:{PORT}"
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

OUT = os.environ.get("OUT", "/tmp/com091"); os.makedirs(OUT, exist_ok=True)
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



def office(name, path, js=None, ap="light", vp=(1440, 900), wait=None, then=None):
    ctx = br.new_context(viewport={"width": vp[0], "height": vp[1]}, device_scale_factor=1)
    pg = ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + path); time.sleep(1.5)
    if js:
        pg.evaluate(js); time.sleep(0.5)
    if wait:
        pg.wait_for_selector(wait, timeout=120000); time.sleep(0.5)
    key = f"{name}-{ap}-desktop"
    report[key] = pg.evaluate(CHECK)
    if errs: report[key + "-errors"] = [{"kind": "js", "el": e[:300]} for e in errs]
    pg.screenshot(path=f"{OUT}/{key}.png", full_page=False)
    if then:  # the same browser after a reload: the unsaved rates come back from this browser's session storage
        name2, wait2 = then
        pg.reload(); pg.wait_for_selector(wait2, timeout=60000); time.sleep(0.5)
        report[f"{name2}-{ap}-desktop"] = pg.evaluate(CHECK)
        pg.screenshot(path=f"{OUT}/{name2}-{ap}-desktop.png", full_page=False)
    ctx.close()


# A: priced, nothing authorised: the Market Rate Agent is visible and asks for authorisation on Workspace
pa, ja, ta = proj("Kajiado Water Supply Extension", "Olkejuado Pipeworks Ltd")
price(ja, ta, rb)
for _ in range(8): run_pending()
shoot("1-awaiting-authorisation", pa)
shoot("1-awaiting-authorisation", pa, ap="light")
shoot("1-awaiting-authorisation", pa, vp=(390, 844), full=False)
shoot("1-awaiting-authorisation-dialog", pa, js="ccAuthorise()")
# B: authorised from Studio; a batch genuinely running in the QS service (the worker only, no tick yet)
print("authorise", c.post(f"/api/v2/projects/{pa}/commercial", data={"action": "authorise", "max_web_searches": "40", "max_tokens": "200000", "batch": "3"}).status_code)
for _ in range(10):
    run_pending()
    with session_scope() as s:
        if s.query(MarketSearch).filter_by(job_id=ja, state="running").count(): break
shoot("2-researching", pa)
shoot("2-researching-activity", pa, dest="Activity")
shoot("2-researching", pa, vp=(390, 844), full=False)
# C: the research completes; the outcome stays on the card
for _ in range(20):
    run_pending(); time.sleep(0.4); commercial.tick()
    with session_scope() as s:
        led = commercial.ledger(s.get(Job, ja))
        busy = s.query(Task).filter(Task.job_id == ja, Task.kind == "commercial_intel", Task.status.in_(["pending", "running"])).count()
    if led.get("state") in ("complete", "paused") and not busy: break
for _ in range(6): run_pending()
shoot("3-completed", pa)
shoot("3-completed", pa, ap="light")
shoot("3-completed-detail", pa, js="ccAgent('market')")
# D: the large workbook in Your Office: 3,450 lines; a refused change keeps every entry; then only the changed rates are saved
sys.path.insert(0, f"{REPO}/tests")
from large_boq import make
with session_scope() as s:
    tid = s.get(Job, ja).tender_id
c.post("/rate-books", data={"name": "Ladder"}, files={"file": ("ladder_library.csv", open(f"{QFX}/ladder_library.csv", "rb").read())})
with session_scope() as s: rb2 = s.query(RateBook).order_by(RateBook.id.desc()).first().id
pb, jb, tb = proj("Huduma Centre Finishes (large bill)", "Mvuli Builders Ltd")
doc = store_upload("tender", tb, "large_bill.pdf", make(3450))
c.post(f"/jobs/{jb}/qs/price", data={"rate_book_id": rb2, "region": "", "document_id": doc})
for _ in range(4): run_pending()
with session_scope() as s:
    r = qs.latest_run(s, jb, completed=True); n_lines = len(qs.items(r.service_id))
print("large bill lines", n_lines)
fill = "const ins=[...document.querySelectorAll('input.rate')];ins.slice(0,40).forEach((i,n)=>{i.value=String(150+n);i.dispatchEvent(new Event('input',{bubbles:true}))});"
office("4-workbook-error", f"/jobs/{jb}/qs#workbook", js=fill + "document.querySelectorAll('input.rate')[2].value='12,5x';document.getElementById('wb').dispatchEvent(new Event('input'));wbSave();", wait="#wberr:not([hidden])",
       then=("4-workbook-restored", "#wbrestored:not([hidden])"))
office("4-workbook-saved", f"/jobs/{jb}/qs#workbook", js="sessionStorage.clear();" + fill + "wbSave();", wait="text=QS decision(s)")
br.close(); pw.stop(); qs_proc.kill()
json.dump(dict(report=report, lines=n_lines), open(f"{OUT}/report.json", "w"), indent=1)
bad = {k: v for k, v in report.items() if v}
print("screens", len(report), "with failures", len(bad))
for k, v in bad.items(): print(k, [(f.get("el", "")[:70], f.get("ratio")) for f in v[:5]])
