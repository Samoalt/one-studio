"""CI10 reproducible walkthrough: company intelligence integrity, equipment and organograms on a synthetic company
(invented names, plates and invoices; mock model; no paid AI).

Usage:  python scripts/ci10_walkthrough.py
Output: OUT (default /tmp/ci10): screenshots (company page with each document's recorded contribution, the company
        organogram, the project organogram in the Technical workspace, the Studio equipment decision with inventory and
        specification-compatible numbers kept apart), the sample organogram PDFs, the compiled-inclusion record and
        report.json (contrast checks, before/after equipment numbers). Requires Playwright and Google Chrome."""
import json, os, sys, threading, time
tmp = os.environ.get("CI10_DB", "/tmp/ci10db")
import shutil; shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, REPO)
os.environ.update(LLM_PROVIDER="mock", DATABASE_URL=f"sqlite:///{tmp}/t.db", STORAGE_DIR=f"{tmp}/st", BOQ_SERVICE_URL="http://127.0.0.1:9")
from app.db import init_db, session_scope
from app import auth, preparation as prep, evidence_intel as ei, organogram as og, submission
from app.worker import run_pending
init_db(); _, ORG = auth.create_owner("o@x.example", "correct-horse-battery", "Owner", "Demo Office")
import uvicorn, httpx
from app.main import app
from app.models import Company, Criterion, Job, Project, Tender, TenderFact
PORT = int(os.environ.get("PORT", "8234")); U = f"http://127.0.0.1:{PORT}"
threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start(); time.sleep(3)
c = httpx.Client(base_url=U, timeout=120); c.post("/login", data={"email": "o@x.example", "password": "correct-horse-battery"})
OUT = os.environ.get("OUT", "/tmp/ci10"); os.makedirs(OUT, exist_ok=True)

PROFILE = """legal_name: Kilima Works Ltd (synthetic)
EQUIPMENT: TATA LPK 1613 Tipper | quantity=2 | ownership=owned
EQUIPMENT: FIAT water bowser 10000 litres | quantity=1 | ownership=owned
EQUIPMENT: Generator 45 kVA | quantity=4 | ownership=owned
EQUIPMENT: Concrete mixer 0.3 m3 | quantity=2 | ownership=owned
EQUIPMENT: Total station | quantity=1 | ownership=owned
PERSON: Hellen Wambui Kamau | role=Project Manager | department=Operations | qualification=BSc Civil Engineering | years_experience=14
PERSON: Brian Otieno Ouma | role=Site Agent | department=Operations | qualification=Diploma in Building Construction | years_experience=9 | reports_to=Hellen Wambui Kamau
PERSON: Grace Njeri Mwangi | role=Quantity Surveyor | department=Commercial | reports_to=Hellen Wambui Kamau
PERSON: Mercy Atieno Were | role=Witness to the declaration
"""
r = c.post("/companies", data={"name": ""}, follow_redirects=False); CID = int(r.headers["location"].rsplit("/", 1)[1])


def upload(name, text):
    c.post(f"/companies/{CID}/documents", files=[("files", (name, text.encode(), "text/plain"))]); run_pending()


upload("company-profile.txt", PROFILE)
with session_scope() as s:
    co = s.get(Company, CID)
    t = Tender(org_id=ORG, title="Construction of a market centre (synthetic)", reference="SYN/MC/010/2026", status="analysed"); s.add(t); s.flush()
    for k, v in {"tender_title": t.title, "max_completion_period": "270 calendar days", "bid_validity_days": "120 days"}.items():
        s.add(TenderFact(tender_id=t.id, key=k, value=v, page=4, excerpt=f"{k}: {v}"))
    for subj, req, q in [("Tipper truck", "Tipper truck: 3No", 3), ("Generator 100 kVA", "Generator (minimum 100 kVA): 1No", 1),
                         ("Generator", "Generator: 2No", 2), ("Concrete mixer", "Concrete mixer: 2No", 2), ("Water bowser", "Water bowser: 1No", 1)]:
        s.add(Criterion(tender_id=t.id, category="equipment", subject=subj, requirement=req, rule={"quantity": q}, page=31))
    for subj, req in [("Project Manager", "Degree in Civil Engineering, 10 years experience"), ("Site Agent", "Diploma in Building Construction, 5 years"),
                      ("Surveyor", "Degree in Land Surveying, ISK registered"), ("Quantity Surveyor", "Degree in Quantity Surveying"),
                      ("Health and Safety Officer", "Certificate in occupational safety")]:
        s.add(Criterion(tender_id=t.id, category="personnel", subject=subj, requirement=req, page=30))
    j = Job(company_id=CID, tender_id=t.id, company_master_version=co.master_version, tender_version=1, spend_limit_usd=1.0, stage="B"); s.add(j); s.flush()
    p = Project(org_id=ORG, title="Market centre (synthetic)", company_id=CID, tender_id=t.id, job_id=j.id, scope="qualify"); s.add(p); s.flush()
    JID, PID, TID = j.id, p.id, t.id
prep.generate_stage_a(JID); prep.generate_questions(JID)


def eq():
    return {r["subject"]: r["quantities"] for r in ei.assess(JID, ORG)["rows"] if r.get("category") == "equipment"}


report = {"before": eq()}
INV = "TAX INVOICE INV-77 from Mjengo Plant Supplies\nEQUIPMENT: Concrete mixer 0.3 m3 | quantity=1 | invoice_number=INV-77\n"
upload("invoice-INV-77.txt", INV)
upload("invoice-INV-77-highlighted-copy.txt", INV.replace("TAX INVOICE", "TAX INVOICE (copy, item highlighted)"))
upload("logbook-KBX123A.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: TATA LPK 1613 Tipper KBX 123A | registration_number=KBX 123A | engine_number=EN111 | registered_owner=Kilima Works Ltd\n")
upload("logbook-KBY456B.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: TATA LPK 1613 Tipper KBY 456B | registration_number=KBY 456B | engine_number=EN222 | registered_owner=Kilima Works Ltd\n")
upload("insurance-KBX123A.txt", "MOTOR INSURANCE SCHEDULE\nEQUIPMENT: Tipper truck KBX123A | registration_number=KBX123A | engine_number=EN999\n")
report["after"] = eq()
post = lambda key, body: c.post(f"/api/v2/projects/{PID}/decisions/{key}", json=body)  # noqa: E731
post("key_personnel:project_manager", {"value": "Hellen Wambui Kamau"})
post("key_personnel:site_agent", {"value": "Brian Otieno Ouma"})
c.post(f"/api/v2/projects/{PID}/decisions/key_personnel:surveyor/nominate",
       data={"name": "Malachi Odongo Otieno", "qualifications": "BSc Land Surveying; ISK registered", "engagement": "external"})
report["equipment_decision"] = post("equipment_commitment", {"action": "commit_equipment"}).status_code
with session_scope() as s:
    tree = og.project(s, s.get(Job, JID)); ctree = og.company(s, CID)
report["project_organogram"] = dict(og.layout_report(tree), positions=tree["positions"], confirmed=tree["confirmed"], provisional=tree["provisional"], vacant=tree["vacant"])
report["company_organogram"] = dict(og.layout_report(ctree), people=len(ctree["people"]), proposed_lines=len(ctree["proposed"]))
open(f"{OUT}/sample-project-organogram.pdf", "wb").write(og.pdf(tree))
open(f"{OUT}/sample-company-organogram.pdf", "wb").write(og.pdf(ctree))
open(f"{OUT}/sample-project-organogram.svg", "w").write(og.render(tree))
place, files = submission.specialist_inputs(JID, ORG, {})
report["compiled"] = [dict(kind=x["kind"], title=x["title"], key=x["key"], source=x["source"], pdf_bytes=len(x.get("pdf") or b"")) for x in place]
report["compiled_files"] = sorted(files)

CHECK = open(f"{REPO}/tests/theme/contrast.js").read()
from playwright.sync_api import sync_playwright
pw = sync_playwright().start(); br = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])


def office(name, path, vp=(1440, 900), js=None):
    ctx = br.new_context(viewport={"width": vp[0], "height": vp[1]}); pg = ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + path); time.sleep(1)
    if js:
        pg.evaluate(js); time.sleep(0.6)
    report[name] = dict(contrast=pg.evaluate(CHECK), errors=errs)
    pg.screenshot(path=f"{OUT}/{name}.png", full_page=True); ctx.close()


def studio(name, dest, scroll=None, ap="dark"):
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script(f"try{{localStorage.setItem('studio.appearance', JSON.stringify({{studio:'{ap}',office:'light'}}))}}catch(e){{}}")
    pg = ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + "/"); pg.wait_for_function("typeof ccNav==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50"); time.sleep(0.5)
    pg.evaluate(f"openProject({PID})"); pg.wait_for_selector(".cc-nav", timeout=30000); time.sleep(1.5)
    pg.evaluate(f"ccNav('{dest}')"); time.sleep(2)
    if scroll:
        pg.evaluate(f"(document.querySelector('{scroll}')||document.body).scrollIntoView({{block:'start'}})"); time.sleep(0.4)
    report[name] = dict(contrast=pg.evaluate(CHECK), errors=errs)
    pg.screenshot(path=f"{OUT}/{name}.png", full_page=not scroll); ctx.close()


office("1-company-contributions", f"/companies/{CID}", js="document.querySelectorAll('details.contrib').forEach((d,i)=>d.open=i<2)")
office("2-company-organogram", f"/companies/{CID}/organogram")
office("3-project-organogram-technical", f"/jobs/{JID}/technical?tab=organogram")
office("4-company-mobile", f"/companies/{CID}", vp=(390, 844), js="document.querySelector('details.contrib').open=true")
studio("5-studio-equipment-decision-dark", "Decisions", scroll="#dx-equipment-commitment")
studio("5-studio-equipment-decision-light", "Decisions", scroll="#dx-equipment-commitment", ap="light")
br.close(); pw.stop()
json.dump(report, open(f"{OUT}/report.json", "w"), indent=2, default=str)
print(json.dumps({k: (v if k in ("before", "after", "project_organogram", "company_organogram", "compiled_files") else
                      (len(v["contrast"]), v["errors"]) if isinstance(v, dict) and "contrast" in v else v) for k, v in report.items() if k != "compiled"}, indent=1, default=str))
print("compiled:", [(x["title"], x["pdf_bytes"]) for x in report["compiled"]])
