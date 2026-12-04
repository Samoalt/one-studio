"""UX09 reproducible browser walkthrough: intelligent customer decisions on a synthetic workspace (invented names; the
Deluxe Ventures / Huduma Centres findings reproduced generically), mock model, no paid AI.

Usage:  python scripts/ux09_walkthrough.py
Output: OUT (default /tmp/ux09): Decisions and Workspace screens (desktop dark and light, mobile dark), the nomination
        dialog, the screens after the bulk actions, report.json with the contrast checks, the persisted responses and the
        forms populated from them. Requires Playwright and Google Chrome."""
import json, os, sys, threading, time
tmp = os.environ.get("UX09_DB", "/tmp/ux09db")
import shutil; shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, REPO)
os.environ.update(LLM_PROVIDER="mock", DATABASE_URL=f"sqlite:///{tmp}/t.db", STORAGE_DIR=f"{tmp}/st", BOQ_SERVICE_URL="http://127.0.0.1:9")
from app.db import init_db, session_scope
from app import auth, preparation as prep, commitments as cm
init_db(); _, ORG = auth.create_owner("o@x.example", "correct-horse-battery", "Owner", "Demo Office")
import uvicorn, httpx
from app.main import app
from app.models import (Answer, Company, CompanyFact, Criterion, Document, Field, Form, Job, Project, Response, Tender, TenderFact)
PORT = int(os.environ.get("PORT", "8233")); U = f"http://127.0.0.1:{PORT}"
threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="error"), daemon=True).start(); time.sleep(3)
c = httpx.Client(base_url=U, timeout=120); c.post("/login", data={"email": "o@x.example", "password": "correct-horse-battery"})
sys.path.insert(0, os.path.join(REPO, "tests"))
from test_zux09_decisions import PEOPLE, PROJECTS, CV_PROJECT, EQUIPMENT  # the same synthetic records as the tests

with session_scope() as s:
    co = Company(org_id=ORG, name="Mvuli Builders Ltd (synthetic)", master_version=1)
    s.add(co); s.flush()
    doc = Document(owner_type="company", owner_id=co.id, filename="profile.pdf", path="/dev/null", sha256="p" * 64, status="extracted")
    cv = Document(owner_type="company", owner_id=co.id, filename="cv-peter.pdf", path="/dev/null", sha256="c" * 64, status="extracted", doc_type="cv")
    s.add_all([doc, cv]); s.flush()
    for n, a, v, _d in PEOPLE:
        s.add(CompanyFact(company_id=co.id, version=1, entity_type="person", entity_name=n, attribute=a, value=v, document_id=doc.id, page=3))
    for n, attrs in PROJECTS + [CV_PROJECT]:
        for a, v in attrs.items():
            s.add(CompanyFact(company_id=co.id, version=1, entity_type="project", entity_name=n, attribute=a, value=v,
                              document_id=cv.id if n == CV_PROJECT[0] else doc.id, page=5))
    for n, attrs in EQUIPMENT:
        for a, v in attrs.items():
            s.add(CompanyFact(company_id=co.id, version=1, entity_type="equipment", entity_name=n, attribute=a, value=v, document_id=doc.id, page=7))
    s.add(CompanyFact(company_id=co.id, version=1, entity_type="company", entity_name=co.name, attribute="physical_address",
                      value="Kenyatta Avenue, Nairobi", document_id=doc.id, page=1))
    t = Tender(org_id=ORG, title="Construction of Huduma Centre (synthetic)", reference="SYN/HC/001/2026", status="analysed")
    s.add(t); s.flush()
    for k, v in {"tender_title": t.title, "bid_validity_days": "120 days", "max_completion_period": "270 calendar days",
                 "site_visit_required": "Yes", "joint_ventures_allowed": "Yes", "mandatory_requirements": "Certificate of incorporation; Valid tax compliance certificate",
                 "key_personnel_requirements": "Surveyor: Degree in Land Surveying, ISK registered, 5 years experience; Site Agent: Diploma in Building Construction and 5 years experience",
                 "equipment_requirements": "Concrete mixer: 2; Tipper truck: 3", "lots": "Lot 1 Nairobi, Lot 2 Mombasa"}.items():
        s.add(TenderFact(tender_id=t.id, key=k, value=v, page=4, excerpt=f"{k}: {v}"))
    s.add_all([Criterion(tender_id=t.id, category="personnel", subject="Surveyor", requirement="Degree in Land Surveying, ISK registered, 5 years experience"),
               Criterion(tender_id=t.id, category="personnel", subject="Site Agent", requirement="Diploma in Building Construction and 5 years experience"),
               Criterion(tender_id=t.id, category="experience", subject="Similar works", requirement="At least 2 similar projects of KES 50 million each completed in the last 5 years",
                         rule={"count": 2, "min_value": 50_000_000, "period_years": 5, "scope": ["building", "office", "centre"]}),
               Criterion(tender_id=t.id, category="equipment", subject="Concrete mixer", requirement="Concrete mixer: 2", rule={"quantity": 2}),
               Criterion(tender_id=t.id, category="equipment", subject="Tipper truck", requirement="Tipper truck: 3", rule={"quantity": 3})])
    j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=1.0, stage="B")
    s.add(j); s.flush()
    p = Project(org_id=ORG, title="Huduma Centre (synthetic)", company_id=co.id, tender_id=t.id, job_id=j.id, scope="qualify")
    s.add(p); s.flush()
    JID, PID, TID = j.id, p.id, t.id
prep.generate_stage_a(JID)
with session_scope() as s:
    from app.catalogue import DECISIONS
    for k in ("litigation", "debarment", "conflict_of_interest", "bid_validity", "signatory_residence", "experience_projects",
              "personnel_commitment", "authorised_representative", "lots"):
        if not s.query(__import__("app.models", fromlist=["Question"]).Question).filter_by(job_id=JID, question_key=k).first():
            prep._add_question(s, JID, k, "B", DECISIONS[k], options=[("Lot 1 Nairobi", "Lot 1 Nairobi"), ("Lot 2 Mombasa", "Lot 2 Mombasa")] if k == "lots" else None)
prep.generate_questions(JID)


def form(family, title, hint, decision, columns):
    with session_scope() as s:
        fm = Form(tender_id=TID, code=family, title=title, page_start=1, page_end=1, template_family=family); s.add(fm); s.flush()
        f = Field(form_id=fm.id, field_key=f"{family}/{hint}", label=title, field_type="table", columns=columns, source_class="decision",
                  attribute_hint=hint, decision_key=decision); s.add(f); s.flush(); return f.id
F = dict(spec=form("EXP-4.2(a)", "Specific Construction Experience", "records:projects_selected", "experience_projects", ["Contract Identification", "Total Contract Amount (Kenya Shilling)"]),
         gen=form("EXP-4.1", "General Construction Experience", "records:projects_selected", "experience_projects", ["Contract name", "Amount of contract"]),
         team=form("PER-1", "Personnel schedule", "records:team", "key_personnel", ["Title of position", "Name of candidate", "Duration of appointment", "Time commitment for this position"]),
         equ=form("EQU-SCHED", "Equipment schedule", "records:equipment", "equipment_commitment", ["Item", "Number", "Source"]))

OUT = os.environ.get("OUT", "/tmp/ux09"); os.makedirs(OUT, exist_ok=True)
CHECK = open(f"{REPO}/tests/theme/contrast.js").read()
from playwright.sync_api import sync_playwright
report = {}
pw = sync_playwright().start(); br = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])


def shoot(name, dest="Decisions", js=None, ap="dark", vp=(1440, 900), full=True, scroll=None):
    ctx = br.new_context(viewport={"width": vp[0], "height": vp[1]}, device_scale_factor=1)
    ctx.add_init_script(f"try{{localStorage.setItem('studio.appearance', JSON.stringify({{studio:'{ap}',office:'light'}}))}}catch(e){{}}")
    pg = ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.request.post(U + "/login", form={"email": "o@x.example", "password": "correct-horse-battery"}, max_redirects=0)
    pg.goto(U + "/"); pg.wait_for_function("typeof ccNav==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50"); time.sleep(0.5)
    pg.evaluate(f"openProject({PID})"); pg.wait_for_selector(".cc-nav", timeout=30000); time.sleep(1.5)
    pg.evaluate(f"ccNav('{dest}')"); pg.wait_for_function("typeof CCD!=='undefined' && CCD && CCD.decisions", timeout=30000); time.sleep(1.2)
    pg.evaluate("ccPaint(true)"); time.sleep(0.6)
    if scroll:
        pg.evaluate(f"(document.querySelector('{scroll}')||document.body).scrollIntoView({{block:'start'}})"); time.sleep(0.4)
    if js:
        pg.evaluate(js); time.sleep(1)
    key = f"{name}-{ap}-{'mobile' if vp[0] < 500 else 'desktop'}"
    report[key] = pg.evaluate(CHECK)
    if errs:
        report[key + "-errors"] = [{"kind": "js", "el": e[:300]} for e in errs]
    pg.screenshot(path=f"{OUT}/{key}.png", full_page=full and not js and not scroll); ctx.close()


shoot("1-decisions")
shoot("1-decisions", ap="light")
shoot("1-decisions", vp=(390, 844), full=False, scroll="#dx-key-personnel-surveyor")
shoot("1-decisions-personnel", scroll="#dx-key-personnel-surveyor", full=False)
shoot("1-decisions-projects", scroll="#dx-experience-projects", full=False)
shoot("1-decisions-equipment", scroll="#dx-equipment-commitment", full=False)
shoot("2-workspace", dest="Workspace")
shoot("3-nominate-dialog", js="dxNominate('key_personnel:surveyor')")

# the customer's actions, through the same endpoints the controls use
post = lambda key, body: c.post(f"/api/v2/projects/{PID}/decisions/{key}", json=body)  # noqa: E731
log = {}
log["nominate"] = c.post(f"/api/v2/projects/{PID}/decisions/key_personnel:surveyor/nominate",
                         data={"name": "Malachi Odongo Otieno", "qualifications": "BSc Land Surveying; ISK registered", "engagement": "external"}).json()["state"]
log["site_agent"] = post("key_personnel:site_agent", {"value": "Amos Wekesa Barasa"}).json()["state"]
log["lots"] = post("lots", {"value": ["Lot 1 Nairobi", "Lot 2 Mombasa"]}).json()["state"]
log["commit_personnel"] = post("personnel_commitment", {"action": "commit_personnel"}).json()["state"]
r = post("personnel_commitment", {"value": {"default": {"appointment": {"mode": "full_contract"}, "time": {"mode": "full_time"}},
                                            "people": {"key_personnel:surveyor": {"appointment": {"mode": "custom", "days": 450}, "time": {"mode": "full_time"}}}}}).json()
log["surveyor_450_days"] = dict(state=r["state"], note=r["state_note"])
log["projects"] = post("experience_projects", {"action": "select_applicable_projects"}).json()["projects"]["position"]
log["equipment"] = post("equipment_commitment", {"action": "commit_equipment"}).json()["state"]
log["litigation_without_confirmation"] = post("litigation", {"value": {"choice": "none"}}).status_code
log["litigation"] = post("litigation", {"value": {"choice": "none"}, "confirm": True}).json()["state"]
shoot("4-after-actions")
shoot("4-after-actions", vp=(390, 844), full=False, scroll="#dx-personnel-commitment")
shoot("4-after-actions-commitments", scroll="#dx-personnel-commitment", full=False)
shoot("4-after-actions-equipment", scroll="#dx-equipment-commitment", full=False)
shoot("5-recorded", js="document.querySelectorAll('details.dx-done').forEach(d=>d.open=true);document.querySelector('details.dx-done').scrollIntoView()")

prep.resolve_fields(JID, list(F.values()))
with session_scope() as s:
    res = prep.latest_responses(s, JID)
    persisted = {k: dict(value=r.value, revision=r.revision, structured=(r.detail or {}).get("structured"), confirmation=(r.detail or {}).get("confirmation"))
                 for k, r in res.items() if k in ("key_personnel:surveyor", "key_personnel:site_agent", "personnel_commitment", "experience_projects",
                                                  "equipment_commitment", "litigation", "lots")}
    forms = {k: s.query(Answer).filter_by(job_id=JID, field_id=fid).one().value for k, fid in F.items()}
    commits = [dict(id=x["id"], status=x["status"], value=x["value"], note=x["note"]) for x in cm.build(s, s.get(Job, JID))
               if x["id"].startswith(("commit:personnel", "commit:equipment", "commit:experience"))]
br.close(); pw.stop()
json.dump(dict(actions=log, persisted=persisted, forms=forms, commitments=commits, contrast=report), open(f"{OUT}/report.json", "w"), indent=1, default=str)
bad = {k: v for k, v in report.items() if v}
print(json.dumps(log, default=str)[:1500])
print("screens", len(report), "with failures", len(bad))
for k, v in bad.items(): print(k, [(f.get("el", "")[:70], f.get("ratio")) for f in v[:5]])
