"""UX07 reproducible browser walkthrough (synthetic data, mock model, deterministic task events, no paid AI).

Usage:  python scripts/ux07_walkthrough.py            seed four synthetic projects and shoot every state and destination
        SHOOTONLY=1 python scripts/ux07_walkthrough.py re-shoot an existing seed
Output: OUT (default /tmp/ux07): desktop and mobile screenshots, Studio dark/light, Your Office light, contrast
        report.json and ux07-walkthrough.webm. Requires Playwright and Google Chrome."""

import json, os, sys, tempfile, threading, time
from datetime import datetime, timedelta, timezone
tmp = os.environ.get("UX07_DB", "/tmp/ux07db")
SEED = not os.environ.get("SHOOTONLY")
if SEED:
    import shutil; shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
os.environ.update(LLM_PROVIDER="mock", DATABASE_URL=f"sqlite:///{tmp}/t.db", STORAGE_DIR=f"{tmp}/st", BOQ_SERVICE_URL="http://127.0.0.1:9")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, REPO)
from app.db import init_db, session_scope
from app import auth
init_db()
if SEED: auth.create_owner("o@x.example", "correct-horse-battery", "Owner", "Demo Office")
import uvicorn, httpx
from app.main import app
from app.worker import run_pending
from app.models import Task, Project, Job, Document, QsRun, TechnicalRevision
PORT = int(os.environ.get("PORT", "8231")); U = f"http://127.0.0.1:{PORT}"
threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start(); time.sleep(3)
c = httpx.Client(base_url=U, timeout=120); c.post("/login", data={"email": "o@x.example", "password": "correct-horse-battery"})
FIX = f"{REPO}/tests/fixtures"
BOQ = ("BILLS OF QUANTITIES\nBILL NO. 1 PRELIMINARIES\n1.01 Allow for site establishment  Item 1\n\f"
       "BILLS OF QUANTITIES\nBILL NO. 2 SUBSTRUCTURE\n2.01 Excavate to reduced levels  m3 450\n")
def proj(title, company, files, scope="complete"):
    return c.post("/api/v2/projects", data={"title": title, "new_company": company, "scope": scope}, files=files).json()["id"]
def settle(pid, n=10):
    for _ in range(n):
        run_pending(); v = c.get(f"/api/v2/projects/{pid}/command").json()
    return v
def answer_all(pid):
    for _ in range(6):
        v = c.get(f"/api/v2/projects/{pid}/command").json()
        qs = [d for d in v["decisions"] if d["action"]["type"] in ("answer", "decision")]
        if not qs: break
        ans = {str(d["action"]["question"]): (d["action"]["options"][0]["value"] if d["action"]["options"] and isinstance(d["action"]["options"][0], dict) else "No") for d in qs}
        c.post(f"/api/v2/projects/{pid}/answers", json={"answers": ans, "confirm": True}); settle(pid, 3)
if SEED:
    tender = open(f"{FIX}/tender.txt", "rb").read(); prof = open(f"{FIX}/company_profile.txt", "rb").read(); cr12 = open(f"{FIX}/cr12.txt", "rb").read()
    # completed: a working draft, a synthetic priced run and technical revision for the outputs
    done = proj("Kisumu County Market Rehabilitation", "Lakeside Builders Ltd", [("tender_files", ("tender.txt", tender, "text/plain")), ("company_files", ("profile.txt", prof, "text/plain"))])
    settle(done, 6); answer_all(done); settle(done, 8)
    v = c.get(f"/api/v2/projects/{done}/command").json(); jdone = v["project"]["job_id"]
    # processing: deterministic running tasks with real timestamps and reported phases
    live = proj("Nakuru Bus Terminus Upgrade", "Rift Valley Contractors Ltd", [("tender_files", ("tender.txt", tender, "text/plain")), ("company_files", ("cr12.txt", cr12, "text/plain"))])
    settle(live, 6); answer_all(live); settle(live, 4)
    jl = c.get(f"/api/v2/projects/{live}/command").json()["project"]["job_id"]
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        for t in s.query(Task).filter(Task.job_id == jl, Task.kind == "submission_compile"): s.delete(t)
        def run_(kind, secs, msgs, payload=None):
            st = now - timedelta(seconds=secs)
            log = [dict(at=(st + timedelta(seconds=i * secs / max(1, len(msgs)))).isoformat(), msg=m, shape=m) for i, m in enumerate(msgs)]
            s.add(Task(job_id=jl, kind=kind, status="running", attempts=1, created_at=st - timedelta(seconds=3), started_at=st, heartbeat_at=now,
                       progress=msgs[-1], payload=dict(payload or {}, _log=log)))
        doc = s.query(Document).filter_by(owner_type="tender").first()
        run = QsRun(job_id=jl, rate_book_id=1, document_id=doc.id, status="running", region="Nakuru"); s.add(run); s.flush()
        run_("qs_price", 32, ["Sending the tender (84 KB) and the rate book (Nakuru rates) to the QS engine", "QS engine: reading the bill and matching rates"], {"run_id": run.id})
        run_("technical_propose", 18, ["Work packages: batch 2 of 5", "Overall sequence across all packages"])
        run_("submission_compile", 6, ["Examining the response against the tender"])
    # intervention: a bill of quantities alone
    boq = proj("Bomet-style Modern Market (BoQ only)", "Shoe Street Africa Ltd", [("tender_files", ("boq.txt", BOQ.encode(), "text/plain")), ("company_files", ("profile.txt", prof, "text/plain"))])
    settle(boq, 8)
    # interrupted: provider credit exhaustion on company extraction (recorded as the worker records it)
    intr = proj("Eldoret Water Works", "Highland Pipes Ltd", [("tender_files", ("tender.txt", tender, "text/plain"))])
    settle(intr, 4)
    with session_scope() as s:
        cid = s.get(Project, intr).company_id
        from app.documents import store_upload
    store_upload("company", cid, "audited-accounts-2025.txt", b"Audited financial statements 2025. Turnover KES 12,000,000.")
    with session_scope() as s:
        st = now - timedelta(seconds=95)
        s.add(Task(job_id=None, kind="ingest_company", status="failed", attempts=1, created_at=st, started_at=st, finished_at=now - timedelta(seconds=40),
                   error="[provider:funding] Error code: 429 - insufficient_quota", progress="Extracting facts: batch 2 of 3",
                   payload=dict(company_id=cid, _log=[dict(at=st.isoformat(), msg="Reading document 1 of 1", shape="r"), dict(at=(st + timedelta(seconds=20)).isoformat(), msg="Extracting facts: batch 2 of 3", shape="e")],
                                _attempts=[dict(n=1, started=st.isoformat(), ended=(now - timedelta(seconds=40)).isoformat(), outcome="provider_unavailable", error="processing service unavailable")])))
    json.dump(dict(done=done, live=live, boq=boq, intr=intr), open(tmp + '/ids.json', 'w'))
else:
    _ids = json.load(open(tmp + '/ids.json')); done, live, boq, intr = _ids['done'], _ids['live'], _ids['boq'], _ids['intr']
    with session_scope() as s_: jl, jdone = s_.get(Project, live).job_id, s_.get(Project, done).job_id
print(json.dumps(dict(done=done, live=live, boq=boq, intr=intr)))
for _pid in (done, live, boq, intr):
    _t = time.time(); _r = c.get(f"/api/v2/projects/{_pid}/command"); print("CMD", _pid, _r.status_code, round(time.time() - _t, 2), _r.text[:200] if _r.status_code != 200 else "")
import sys as _s; _s.stdout.flush()
if os.environ.get("ONLYSEED"): raise SystemExit
CHECK = open(f"{REPO}/tests/theme/contrast.js").read()
OUT = os.environ.get("OUT", "/tmp/ux07"); os.makedirs(OUT, exist_ok=True)
from playwright.sync_api import sync_playwright
report = {}
SHOTS = [("processing", live, "Workspace"), ("processing", live, "Activity"), ("intervention", boq, "Workspace"), ("intervention", boq, "Decisions"),
         ("interrupted", intr, "Workspace"), ("interrupted", intr, "Decisions"), ("completed", done, "Workspace"), ("completed", done, "Deliverables"),
         ("completed", done, "Activity"), ("completed", done, "Decisions")]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    for vpn, vp in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
        for ap in ("dark", "light"):
            ctx = b.new_context(viewport=vp, device_scale_factor=1)
            ctx.add_init_script(f"try{{localStorage.setItem('studio.appearance', JSON.stringify({{studio:'{ap}',office:'light'}}))}}catch(e){{}}")
            pg = ctx.new_page(); errs = []
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "TUNNEL" not in m.text else None)
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
            for state, pid, dest in SHOTS:
                if pid == live:  # deterministic running steps: their recorded start a fixed time ago, alive now
                    with session_scope() as s_:
                        n_ = datetime.now(timezone.utc)
                        for t_ in s_.query(Task).filter(Task.job_id == jl, Task.status == "running"):
                            secs = {"qs_price": 32, "technical_propose": 18, "submission_compile": 6}.get(t_.kind, 10)
                            t_.started_at, t_.heartbeat_at, t_.created_at = n_ - timedelta(seconds=secs), n_, n_ - timedelta(seconds=secs + 3)
                            lg = (t_.payload or {}).get("_log") or []
                            t_.payload = dict(t_.payload, _log=[dict(e, at=(n_ - timedelta(seconds=secs - i * secs / max(1, len(lg)))).isoformat()) for i, e in enumerate(lg)])
                if ap == "light" and dest not in ("Workspace",): continue
                pg.goto(U + "/"); pg.wait_for_function("typeof ccNav==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50"); time.sleep(0.5)
                pg.evaluate(f"openProject({pid})")
                try: pg.wait_for_selector(".cc-nav", timeout=20000)
                except Exception: print("NONAV", state, dest, ap, vpn, errs[-3:], pg.evaluate("document.querySelector('#app').innerHTML.slice(0,200)")); continue
                time.sleep(1.5)
                pg.evaluate(f"ccNav('{dest}')"); time.sleep(2.2); pg.evaluate("window.scrollTo(0,0)")
                key = f"{state}-{dest.lower()}-{ap}-{vpn}"
                report[key] = pg.evaluate(CHECK)
                pg.screenshot(path=f"{OUT}/{key}.png", full_page=vpn == "desktop")
            if errs: report[f"errors-{ap}-{vpn}"] = [{"kind": "js", "el": e[:300]} for e in errs]
            ctx.close()
    # Your Office stays the light professional environment over the same records
    ctx = b.new_context(viewport={"width": 1440, "height": 900}); pg = ctx.new_page()
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    for path, name in ((f"/jobs/{jdone}", "office-workspace"), (f"/jobs/{jdone}/submission", "office-submission")):
        pg.goto(U + path); time.sleep(1.5); report[name] = pg.evaluate(CHECK); pg.screenshot(path=f"{OUT}/{name}-light-desktop.png")
    ctx.close()
    # a short recording of the synthetic journey (completed project through the four destinations, then live agents)
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=OUT, record_video_size={"width": 1440, "height": 900})
    pg = ctx.new_page(); pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + "/"); pg.wait_for_function("typeof ccNav==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50"); time.sleep(1.5)
    for js, wait in ((f"openProject({done})", 3), ("ccNav('Activity')", 2.5), ("ccNav('Decisions')", 2.5), ("ccIntake('main_tender')", 2), ("closeModal()", 1),
                     ("ccNav('Deliverables')", 2.5), ("ccNav('Workspace')", 2), (f"openProject({boq})", 3), (f"openProject({live})", 6), ("ccAgent('commercial')", 3)):
        pg.evaluate(js); time.sleep(wait)
    video = pg.video.path(); ctx.close()
    os.replace(video, f"{OUT}/ux07-walkthrough.webm")
    b.close()
json.dump(report, open(f"{OUT}/report.json", "w"), indent=1)
bad = {k: v for k, v in report.items() if v}
print("screens", len(report), "with failures", len(bad))
for k, v in bad.items(): print(k, [(f.get("el", "")[:70], f.get("ratio")) for f in v[:5]])
