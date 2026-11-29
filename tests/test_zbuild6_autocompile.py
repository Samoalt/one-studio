"""Build 6: the customer journey through the API — sign-up, a new contractor with individual documents, one project,
AutoCompile driving the engines, its questions answered, the working tender composed; and organisation isolation."""
import os

from fastapi.testclient import TestClient

import tests.test_pipeline  # noqa: F401  (test database, mock model, schema)

from app.db import session_scope
from app.main import app
from app.models import Project
from app.worker import run_pending

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def _signup(email, org):
    c = TestClient(app)
    r = c.post("/api/v2/signup", data={"name": "Amina Odhiambo", "email": email, "password": "long-enough-pass", "org": org})
    assert r.status_code == 200, r.text
    assert c.get("/api/v2/session").json()["signed_in"]
    return c


def _drain(c, pid, rounds=6):
    v = None
    for _ in range(rounds):
        run_pending()
        v = c.get(f"/api/v2/projects/{pid}").json()
    return v


def test_new_contractor_journey_and_isolation():
    c = _signup("amina@newco.example", "Odhiambo Builders office")
    assert c.post("/api/v2/signup", data={"name": "X Y", "email": "amina@newco.example", "password": "long-enough-pass"}).status_code == 409
    assert c.get("/").status_code == 200
    with open(os.path.join(FIX, "company_profile.txt"), "rb") as f1, open(os.path.join(FIX, "cr12.txt"), "rb") as f2, \
            open(os.path.join(FIX, "tender.txt"), "rb") as t:
        files = [("tender_files", ("tender.txt", t.read(), "text/plain")),
                 ("company_files", ("profile.txt", f1.read(), "text/plain")), ("company_files", ("cr12.txt", f2.read(), "text/plain"))]
    # no tender, no project: Studio reads the tender, it does not guess it
    assert c.post("/api/v2/projects", data={"title": "Kajiado market", "new_company": "Pavicon Construction Limited"}).status_code == 422
    r = c.post("/api/v2/projects", data={"title": "Kajiado market (B6)", "new_company": "Pavicon Construction Limited", "mode": "Independent",
                                         "signatory": "Peter Otieno", "declaration": "No", "scope": "qualify",
                                         "instructions": "Use our latest audited accounts"}, files=files)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    v = c.get(f"/api/v2/projects/{pid}").json()
    assert v["steps"][0]["key"] == "tender" and v["steps"][0]["status"] == "running"
    assert v["messages"][0]["text"] == "Use our latest audited accounts"
    v = _drain(c, pid)
    keys = {s["key"]: s for s in v["steps"]}
    assert keys["tender"]["status"] == "done" and "KJD/CG/T/017/2026" in keys["tender"]["detail"], keys["tender"]
    assert keys["company"]["status"] == "done" and "facts" in keys["company"]["detail"]
    assert v["job_id"], v
    # the wizard's answers were applied — no more than the customer said
    with session_scope() as s:
        from app.models import Question
        from app.preparation import latest_responses
        res = latest_responses(s, v["job_id"])
        assert res["bidder_structure"].value == "sole" and res["preparation_mandate"].value == "forms_compliance"
        assert res["eligibility_confirmed"].value == "unsure"
        site = s.query(Question).filter_by(job_id=v["job_id"], question_key="site_visit").first()
    # a question only the customer can answer stops the forms, with the question shown
    assert keys["forms"]["status"] == "needs_you" and any("site visit" in n.lower() for n in keys["forms"]["needs"]), keys["forms"]
    acts = c.get("/api/v2/actions").json()
    assert any(a["project"] == pid and "site visit" in a["item"].lower() for a in acts)
    fq = c.get(f"/api/v2/projects/{pid}/forms").json()
    assert any(q["id"] == site.id for q in fq["questions"])
    v = c.post(f"/api/v2/projects/{pid}/answers", json={"answers": {str(site.id): "yes"}}).json()
    v = _drain(c, pid, 8)
    keys = {s["key"]: s for s in v["steps"]}
    assert keys["forms"]["status"] in ("done", "needs_you") and "fields filled" in keys["forms"]["detail"], keys["forms"]
    assert keys["pricing"]["status"] == "skipped" and keys["technical"]["status"] == "skipped"  # 'check whether we qualify'
    assert keys["submission"]["status"] == "done", keys.get("submission")
    sub = c.get(f"/api/v2/projects/{pid}/submission").json()
    assert sub["status"] == "compiled" and sub["volumes"] and sub["sections"]
    png = c.get(f"/api/v2/projects/{pid}/page/{sub['volumes'][0]['name']}/1.png?w=300")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    forms = c.get(f"/api/v2/projects/{pid}/forms").json()["forms"]
    assert forms and any(f["fields"] for f in forms)
    req = c.get(f"/api/v2/projects/{pid}/requirements").json()
    assert req["rows"]
    assert [p["id"] for p in c.get("/api/v2/projects").json()] == [pid]
    # pause stops AutoCompile; resume continues
    assert c.post(f"/api/v2/projects/{pid}/state/pause").json()["status"] == "paused"
    assert c.post(f"/api/v2/projects/{pid}/state/resume").json()["status"] != "paused"

    # another organisation sees none of it
    other = _signup("bob@elsewhere.example", "Elsewhere Ltd")
    assert other.get("/api/v2/projects").json() == []
    assert other.get(f"/api/v2/projects/{pid}").status_code == 404
    assert other.get(f"/api/v2/projects/{pid}/submission").status_code == 404
    assert other.get(f"/api/v2/projects/{pid}/page/{sub['volumes'][0]['name']}/1.png").status_code == 404
    with session_scope() as s:
        p = s.get(Project, pid)
        cid = p.company_id
    assert other.get(f"/companies/{cid}/execution").status_code == 404
    assert other.get(f"/api/companies/{cid}/people").status_code == 404
    assert other.post(f"/api/v2/projects/{pid}/message", data={"text": "hi"}).status_code == 404


def test_office_workspaces_are_adopted_without_new_answers():
    from tests.test_pipeline import client
    from app.models import Company, Job, Response, Tender
    cid = int(client.post("/companies", data={"name": "Office Co"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    tid = int(client.post("/tenders", data={"title": "Office tender"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    with session_scope() as s:
        s.add(Job(company_id=cid, tender_id=tid, company_master_version=0, tender_version=1, spend_limit_usd=1.0))
    ps = client.get("/api/v2/projects").json()
    with session_scope() as s:
        jobs = {j.id for j in s.query(Job).all()}
        before = s.query(Response).count()
    adopted = [p for p in ps if p["job_id"] in jobs]
    assert adopted, "existing office workspaces appear as projects"
    v = client.get(f"/api/v2/projects/{adopted[0]['id']}").json()
    assert v["steps"] and v["intake"].get("adopted")
    with session_scope() as s:
        assert s.query(Response).count() == before  # nothing answered on the customer's behalf
