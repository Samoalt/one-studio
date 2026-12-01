"""UX03 — progressive company intelligence, as a customer journey (mock model): a company with only its name, a tender
read by Studio, a working draft prepared from the tender alone; then a detail typed in, then one document uploaded on
its own. Each step fills more, verified answers are kept, and only the new document is read by the model."""
import os

from tests.test_pipeline import FIX, client, _questions
from app.db import session_scope
from app.models import Answer, Company, CompanyFact, Document, Field, Job, Usage
from app.worker import run_pending


def test_no_profile_then_details_then_one_document():
    from app import draft_plan, preparation, readiness
    r = client.post("/companies", data={"name": "Progressive Builders Ltd"}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    r = client.post("/tenders", data={"title": ""}, follow_redirects=False)
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        client.post(f"/tenders/{tid}/documents", files=[("files", ("tender.txt", f.read(), "text/plain"))])
    client.post(f"/tenders/{tid}/analyse")
    run_pending()
    r = client.post("/jobs", data={"company_id": cid, "tender_id": tid}, follow_redirects=False)
    jid = int(r.headers["location"].rsplit("/", 1)[1])
    qa = _questions(jid, "A")
    client.post(f"/jobs/{jid}/answers", data={f"q_{qa['preparation_mandate'].id}": "forms_compliance", f"q_{qa['bidder_structure'].id}": "sole",
                                              f"q_{qa['eligibility_confirmed'].id}": "yes", f"q_{qa['site_visit'].id}": "yes"})
    run_pending()
    with session_scope() as s:
        org = s.get(Company, cid).org_id
    # 1. no company documents at all: a working draft can still be compiled
    with session_scope() as s:
        st = readiness.state(s, s.get(Job, jid), draft_plan.plan(jid, org))
    assert st["compile"]["ready"] and st["company"]["records"] == 0 and not st["submission"]["ready"]
    assert st["next"] and st["tender"]["fields"]["applicable"] > 0
    filled0 = st["tender"]["fields"]["filled"]
    page = client.get(f"/jobs/{jid}").text
    assert "Can be compiled" in page and "Most valuable next" in page
    # 2. a detail typed in by hand feeds the same Company Master and fills the forms that ask for it
    with session_scope() as s:
        c = s.get(Company, cid)
        c.master_version = (c.master_version or 0) + 1
        s.add(CompanyFact(company_id=cid, version=c.master_version, entity_type="company", entity_name=c.name, attribute="telephone",
                          value="+254 700 000 111", method="manual", review_status="verified", excerpt="Entered by the owner"))
        s.get(Job, jid).company_master_version = c.master_version
    preparation.deterministic_refresh(jid)
    with session_scope() as s:
        st = readiness.state(s, s.get(Job, jid), draft_plan.plan(jid, org))
        # a person's answer: kept through every later refresh
        a = (s.query(Answer).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == jid, Field.source_class == "company",
                                                                            Answer.status != "populated").first())
        if a is not None:
            a.value, a.status, a.customer_edited = "Answered by the customer", "approved", True
            kept = a.id
        else:
            kept = None
    assert st["company"]["sources"].get("entered by hand") == 1
    assert any(u["source"] == "Details entered by hand" and u["fields"] >= 1 for u in st["unlocked"])
    assert st["tender"]["fields"]["filled"] > filled0
    # 3. one document on its own: only it is read, and it adds to what is there
    with session_scope() as s:
        before_calls = s.query(Usage).filter_by(scope="company", scope_id=cid).count()
    with open(os.path.join(FIX, "cr12.txt"), "rb") as f:
        client.post(f"/companies/{cid}/documents", files=[("files", ("cr12.txt", f.read(), "text/plain"))])
    run_pending()
    with session_scope() as s:
        calls = s.query(Usage).filter_by(scope="company", scope_id=cid).count() - before_calls
        docs = s.query(Document).filter_by(owner_type="company", owner_id=cid).all()
        assert len(docs) == 1 and docs[0].status == "facts_extracted" and 1 <= calls <= max(1, docs[0].page_count or 1)
        c = s.get(Company, cid)
        s.get(Job, jid).company_master_version = c.master_version
    preparation.deterministic_refresh(jid)
    with session_scope() as s:
        st = readiness.state(s, s.get(Job, jid), draft_plan.plan(jid, org))
        if kept:
            a = s.get(Answer, kept)
            assert a.value == "Answered by the customer" and a.customer_edited
    assert st["company"]["records"] > 1 and st["company"]["sources"].get("read from documents", 0) >= 1
    assert st["compile"]["ready"]


def test_autocompile_opens_the_workspace_for_a_company_with_only_its_name():
    """UX03: AutoCompile used to stop at 'I have no records' until documents or a profile arrived."""
    from app import autocompile as ac
    from app.models import Project, Tender
    r = client.post("/companies", data={"name": "Name Only Contractors Ltd"}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    r = client.post("/tenders", data={"title": ""}, follow_redirects=False)
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        client.post(f"/tenders/{tid}/documents", files=[("files", ("tender.txt", f.read(), "text/plain"))])
    client.post(f"/tenders/{tid}/analyse")
    run_pending()
    with session_scope() as s:
        org, status = s.get(Company, cid).org_id, s.get(Tender, tid).status
    assert status == "analysed"
    pid = ac.create(org, "test", title="", company_id=cid, tender_id=tid, scope="qualify")
    ac.advance(pid)
    with session_scope() as s:
        p = s.get(Project, pid)
        assert p.job_id, p.steps
        assert p.steps["company"]["status"] == "needs_you" and "preparing the working draft" in p.steps["company"]["detail"]


def test_studio_assesses_a_tender_for_a_new_company_and_reassesses_as_documents_arrive():
    """UX03 in Studio (UX06): a newly registered company with no profile picks a tender in Studio; the agent assesses it,
    says what is satisfied and missing, what to supply next, lets the customer compile now, and reassesses after one
    document is added. Compiling, eligibility and final submission are three separate answers."""
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        r = client.post("/api/v2/projects", data={"title": "Studio journey tender", "new_company": "Fresh Start Builders Ltd", "scope": "qualify"},
                        files=[("tender_files", ("tender.txt", f.read(), "text/plain"))])
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    a = {}
    for _ in range(10):
        run_pending()
        client.get(f"/api/v2/projects/{pid}")
        a = client.get(f"/api/v2/projects/{pid}/readiness").json()
        if a["state"] == "assessed":
            break
    assert a["state"] == "assessed", a
    assert a["records"] == 0 and a["compile"]["ready"]                         # no profile, no gate: a draft can be compiled
    assert a["eligibility"]["met"] is False and a["missing_count"] >= 1         # eligibility is a separate answer
    assert a["submission"]["ready"] is False and a["next"]
    assert "percent" not in str(a["compile"]).lower()
    if a["partial"]:  # decisions only the customer can make come first; then the full register is assessed
        assert a["decisions"] and a["partial_note"]
        ans = {str(x["id"]): (x["options"][0]["value"] if x["options"] and isinstance(x["options"][0], dict) else
                              x["options"][0][0] if x["options"] else "No") for x in a["decisions"]}
        assert client.post(f"/api/v2/projects/{pid}/answers", json={"answers": ans}).status_code == 200
        for _ in range(8):
            run_pending()
            client.get(f"/api/v2/projects/{pid}")
            a = client.get(f"/api/v2/projects/{pid}/readiness").json()
            if a["state"] == "assessed" and not a["partial"]:
                break
        assert a["state"] == "assessed" and not a["partial"] and a["requirements"] > 3, a
        assert a["compile"]["ready"] and a["eligibility"]["met"] is False and a["records"] == 0
    first_missing = a["missing_count"]
    with open(os.path.join(FIX, "cr12.txt"), "rb") as f:
        r = client.post(f"/api/v2/projects/{pid}/documents", data={"target": "company"}, files=[("files", ("cr12.txt", f.read(), "text/plain"))])
    assert r.status_code == 200
    for _ in range(4):
        run_pending()
        client.get(f"/api/v2/projects/{pid}")
    from app import preparation
    with session_scope() as s:
        jid = s.get(Job, a["job_id"]).id
        c = s.get(Company, s.get(Job, jid).company_id)
        s.get(Job, jid).company_master_version = c.master_version
    preparation.deterministic_refresh(jid)
    b = client.get(f"/api/v2/projects/{pid}/readiness").json()
    assert b["records"] > 0 and b["sources"].get("read from documents", 0) > 0     # reassessed with the new document
    assert b["missing_count"] <= first_missing
    r = client.post(f"/api/v2/projects/{pid}/compile")
    assert r.status_code == 200 and r.json()["revision"]
    assert "Studio's assessment" in open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "studio", "live.js")).read()
