"""Build 1.8.1 — organisation-first office and intelligence presentation.

The acceptance scenario: a consultancy office ("Demo Tender Consultancy") with three independent companies, two tenders
each. One opportunity compared and assessed for all three; a company document change touching only that company's
tenders; no leakage between companies (UI and API) for a member scoped to one company; correct aggregates; findings
consolidated into one task per need; derivable details filled by Studio; records reconciled by registration number
only; a certificate inside a bundle viewed on its own; the TCC's "valid … up to" date read; corporate officers complete
without technical evidence; the professional CV without source notes.
"""
import re
from datetime import date, timedelta

import pymupdf as fitz
from fastapi.testclient import TestClient

import tests.test_pipeline  # noqa: F401  (initialises the database and the shared sign-in)
from app import auth, evidence as ev, office, reconcile
from app.db import session_scope
from app.main import app
from app.models import (Answer, Company, CompanyFact, Document, Field, Form, Job, Membership, Project, SubmissionRevision, Tender,
                        TenderFact)

OWNER, PW = "lead@demo-consult.example", "demo-consultancy-pw"


def _pdf(*pages):
    with fitz.open() as d:
        for t in pages:
            d.new_page().insert_text((40, 60), t, fontsize=11)
        return d.tobytes()


def _office():
    """Demo Tender Consultancy: 3 companies × 2 tenders each (one bid per company per tender)."""
    if not auth.users_exist() or not _user_exists(OWNER):
        auth.create_owner(OWNER, PW, "Demo Lead", "Demo Tender Consultancy")
    c = TestClient(app)
    assert c.post("/login", data={"email": OWNER, "password": PW}, follow_redirects=False).status_code == 303
    with session_scope() as s:
        org = s.query(Membership).join(auth.User, Membership.user_id == auth.User.id).filter(auth.User.email == OWNER).one().org_id
        have = s.query(Company).filter_by(org_id=org).count()
    if have < 3:
        for i, name in enumerate(["Mlima Builders Limited", "Pwani Roads Limited", "Kati Supplies Limited"]):
            r = c.post("/companies", data={"name": name, "registration": f"PVT-DEMO-00{i + 1}"}, follow_redirects=False)
            cid = int(r.headers["location"].rsplit("/", 1)[1])
            with session_scope() as s:
                for k in range(2):
                    t = Tender(org_id=org, title=f"{name.split()[0]} tender {k + 1}", reference=f"DEMO/{i}/{k}", version=1)
                    s.add(t)
                    s.flush()
                    s.add(TenderFact(tender_id=t.id, key="closing_date", value=(date.today() + timedelta(days=20 + k)).strftime("%d/%m/%Y")))
                    s.add(Job(company_id=cid, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={}))
    with session_scope() as s:
        cids = [x.id for x in s.query(Company).filter_by(org_id=org).order_by(Company.id).all()]
    return c, org, cids


def _user_exists(email):
    with session_scope() as s:
        return s.query(auth.User).filter_by(email=email).first() is not None


def test_office_is_the_organisation_and_filter_never_changes_it():
    c, org, cids = _office()
    page = c.get("/office").text
    assert "Demo Tender Consultancy" in page and "Office · 3 companies" in page
    assert "All companies" in page  # the company filter, defaulting to all
    for cid in cids:  # every company is listed under the office
        with session_scope() as s:
            assert s.get(Company, cid).name in page
    # focusing one company narrows the view, the office is unchanged
    r = c.post("/office/company", data={"company": str(cids[1]), "back": "/tenders"}, follow_redirects=False)
    assert r.status_code == 303
    t = c.get("/tenders").text
    assert "Pwani tender 1" in t and "Mlima tender 1" not in t and "Demo Tender Consultancy" in t
    c.post("/office/company", data={"company": "0", "back": "/tenders"})
    t = c.get("/tenders").text
    assert "Pwani tender 1" in t and "Mlima tender 1" in t and "Kati tender 2" in t
    # aggregates: 6 active bids across the 3 companies, 2 each
    with session_scope() as s:
        b = office.bids(s, org)
        assert len(b) == 6 and {x["company"].id for x in b} == set(cids)
        assert all(sum(1 for x in b if x["company"].id == cid) == 2 for cid in cids)


def test_office_named_after_a_company_is_prompted_to_rename():
    auth.create_owner("pav@named.example", "named-office-pw-1", "Pav Owner", "PAVICON")
    c = TestClient(app)
    c.post("/login", data={"email": "pav@named.example", "password": "named-office-pw-1"})
    c.post("/companies", data={"name": "PAVICON (K) LIMITED"})
    assert "the same as one of its companies" in c.get("/office").text
    c.post("/organisation/details", data={"name": "Pavicon Tender Office", "back": "/office"})
    page = c.get("/office").text
    assert "the same as one of its companies" not in page and "Pavicon Tender Office" in page


def test_scoped_member_sees_one_company_in_ui_and_api():
    c, org, cids = _office()
    r = c.post("/organisation/invite", data={"email": "preparer@demo-consult.example", "title": "Tender preparer",
                                             "companies": [str(cids[0])]}, follow_redirects=False)
    token = r.headers["location"].split("link=")[1].rsplit("/", 1)[1]
    m = TestClient(app)
    m.post(f"/invite/{token}", data={"name": "Scoped Preparer", "password": "scoped-preparer-pw"})
    with session_scope() as s:
        jobs = {j.company_id: j.id for j in s.query(Job).filter(Job.company_id.in_(cids)).all()}
        s.add(Project(org_id=org, title="Other company session", company_id=cids[2], tender_id=s.get(Job, jobs[cids[2]]).tender_id,
                      job_id=jobs[cids[2]], status="running", steps={}))
    ui = m.get("/tenders").text
    assert "Mlima tender 1" in ui and "Pwani tender" not in ui and "Kati tender" not in ui
    assert m.get(f"/jobs/{jobs[cids[1]]}").status_code in (403, 404)
    assert m.get(f"/companies/{cids[2]}").status_code == 404
    me = m.get("/api/v2/me").json()
    assert [x["id"] for x in me["companies"]] == [cids[0]]
    assert all(p["company_id"] == cids[0] for p in m.get("/api/v2/projects").json())
    assert "Kati" not in m.get("/actions").text


def test_company_document_change_affects_only_that_companys_tenders():
    c, org, cids = _office()
    with session_scope() as s:
        s.add(Document(owner_type="company", owner_id=cids[1], filename="tcc.pdf", path="/nonexistent", sha256="x" * 64, page_count=1,
                       doc_type="tax_compliance", expires_on=(date.today() + timedelta(days=10)).isoformat()))
    with session_scope() as s:
        rows = office.actions(s, org)
        exp = [a for a in rows if a["title"].startswith("Renew") and a.get("company") and a["company"].id in cids]
        assert len(exp) == 1
        a = exp[0]
        assert a["level"] == "company" and a["company"].id == cids[1]
        assert {j.company_id for j in a["jobs"]} == {cids[1]} and len(a["jobs"]) == 2


def _form_with_findings(s, org, job, n_equipment=12):
    t = s.get(Tender, job.tender_id)
    f = Form(tender_id=t.id, code="EQU-1", title="Equipment holding", page_start=1, page_end=1)
    g = Form(tender_id=t.id, code="ELI-1.1", title="Tenderer information form", page_start=2, page_end=2)
    s.add_all([f, g])
    s.flush()
    eq = [Field(form_id=f.id, field_key=f"EQU/{i}", label=f"Item {i} make and model", source_class="company") for i in range(n_equipment)]
    name = Field(form_id=g.id, field_key="ELI/name", label="Name of the tenderer", source_class="company")
    s.add_all(eq + [name])
    s.flush()
    findings = [dict(domain="forms", severity="blocking", key=str(x.id), message=f"EQU-1: {x.label}: missing answer record") for x in eq]
    findings.append(dict(domain="forms", severity="blocking", key=str(name.id), message="ELI-1.1: Name of the tenderer: missing answer record"))
    findings.append(dict(domain="forms", severity="blocking", key="99999", message="EQU-1: original source unavailable: Source is not a readable PDF"))
    s.add(SubmissionRevision(org_id=org, job_id=job.id, created_by="test", status="compiled", snapshot={"examiner": {"findings": findings}}))
    return name.id


def test_findings_consolidate_into_one_task_and_studio_fills_known_details():
    c, org, cids = _office()
    with session_scope() as s:
        job = s.query(Job).filter_by(company_id=cids[0]).order_by(Job.id).first()
        s.add(CompanyFact(company_id=cids[0], version=2, entity_type="company", entity_name="Mlima Builders Limited", attribute="legal_name",
                          value="MLIMA BUILDERS LIMITED", method="manual", review_status="verified"))
        name_field = _form_with_findings(s, org, job)
        jid = job.id
    assert office.autofill_org(org) >= 1
    with session_scope() as s:
        rep = office.actions_report(s, org)
        mine = [a for a in rep["rows"] if a.get("jobs") and a["jobs"][0].id == jid]
        eq = [a for a in mine if a["title"].startswith("Complete your equipment information")]
        assert len(eq) == 1 and eq[0]["n"] == 12 and eq[0]["kind"] == "mandatory"
        assert "not answered yet" in eq[0]["parts"][0] and "missing answer record" not in eq[0]["parts"][0]
        # the tenderer's name is not asked: Studio filled it from the Company Master, with its source
        assert not any("Name of the tenderer" in p for a in mine for p in a["parts"])
        a = s.query(Answer).filter_by(job_id=jid, field_id=name_field).one()
        assert a.value == "MLIMA BUILDERS LIMITED" and a.source_refs and a.source_refs[0].startswith("fact:") and "Filled by Studio" in a.derivation
        # Studio's own failure is not the customer's task
        assert any(x["kind"] == "problem" and "could not complete its checks" in x["title"] for x in mine)
        m = rep["metrics"]
        assert m["raw"] >= 14 and m["auto"] >= 1 and m["customer"] < m["raw"]
    page = c.get("/actions").text
    assert "Complete your equipment information — 12 details" in page and "Individual checks behind them" in page


def test_historical_work_is_left_out_of_default_counts():
    c, org, cids = _office()
    with session_scope() as s:
        t = Tender(org_id=org, title="Old Kajiado tender", reference="OLD/1", version=1)
        s.add(t)
        s.flush()
        s.add(TenderFact(tender_id=t.id, key="closing_date", value="11/06/2026"))
        old = Job(company_id=cids[2], tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(old)
        s.flush()
        old.created_at = old.created_at.replace(year=2026, month=5, day=1) if old.created_at else None
        from app.models import Question
        s.add(Question(job_id=old.id, question_key="q.old", stage="A", order=1, text="Old question?", status="unanswered", group="General",
                       answer_type="yes_no", decision_authority="confirmation"))
        oid = old.id
    with session_scope() as s:
        default = office.actions_report(s, org)
        assert not any(oid in [j.id for j in a["jobs"]] for a in default["rows"])
        assert default["metrics"]["history"] >= 1 and default["metrics"]["history_jobs"] >= 1
        full = office.actions_report(s, org, include_history=True)
        assert any(oid in [j.id for j in a["jobs"]] and a["historical"] for a in full["rows"])


def test_tcc_validity_wording_is_read():
    d = ev.read_dates(["TAX COMPLIANCE CERTIFICATE ... This certificate is valid for twelve (12) months up to 11/09/2026."])
    assert d["expires_on"] == date(2026, 9, 11)


def test_certificate_inside_a_bundle_opens_on_its_own(tmp_path):
    c, org, cids = _office()
    p = tmp_path / "profile.pdf"
    p.write_bytes(_pdf("Company profile page 1", "About us", "CERTIFICATE OF INCORPORATION No. PVT-DEMO-001", "Our projects"))
    with session_scope() as s:
        parent = Document(owner_type="company", owner_id=cids[0], filename="profile.pdf", path=str(p), sha256="p" * 64, page_count=4,
                          pages=["Company profile page 1", "About us", "CERTIFICATE OF INCORPORATION", "Our projects"])
        s.add(parent)
        s.flush()
        sec = Document(owner_type="company_section", owner_id=cids[0], parent_id=parent.id, page_from=3, page_to=3, filename="Certificate — profile.pdf p3",
                       path=str(p), sha256="q" * 64, page_count=1, doc_type="certificate_of_incorporation")
        s.add(sec)
        s.flush()
        sid = sec.id
    r = c.get(f"/documents/{sid}/selected.pdf")
    assert r.status_code == 200
    with fitz.open(stream=r.content, filetype="pdf") as d:
        assert len(d) == 1 and "CERTIFICATE OF INCORPORATION" in d[0].get_text()
    with fitz.open(stream=c.get(f"/documents/{sid}/original").content, filetype="pdf") as d:
        assert len(d) == 4
    lib = c.get(f"/companies/{cids[0]}/documents").text
    assert f"/documents/{sid}/selected.pdf" in lib and "Original source" in lib


def test_reconciliation_never_merges_on_names():
    c, org, cids = _office()
    a = c.post("/companies", data={"name": "Twin Contractors Limited"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1]
    b = c.post("/companies", data={"name": "TWIN CONTRACTORS LTD"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1]
    a, b = int(a), int(b)
    with session_scope() as s:
        cand = [x for x in reconcile.candidates(s, org) if set(x["ids"]) == {a, b}]
        assert cand and not cand[0]["same_reg"]
    # names alone: refused
    r = c.post("/reconcile/companies", data={"keep": a, "merge": b}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    with session_scope() as s:
        assert s.get(Company, b).merged_into is None
    # different registration numbers: different companies, refused even when attested
    with session_scope() as s:
        s.add(CompanyFact(company_id=a, version=1, entity_type="company", entity_name="Twin", attribute="registration_number", value="PVT-111111", method="manual"))
        s.add(CompanyFact(company_id=b, version=1, entity_type="company", entity_name="Twin", attribute="registration_number", value="PVT-222222", method="manual"))
    r = c.post("/reconcile/companies", data={"keep": a, "merge": b, "registration": "PVT-111111", "attest": "1"}, follow_redirects=False)
    assert "differ" in r.headers["location"]
    # the same registration number: consolidated, the other archived, history kept
    with session_scope() as s:
        f = s.query(CompanyFact).filter_by(company_id=b, attribute="registration_number").one()
        f.superseded_in = 2
        s.add(CompanyFact(company_id=b, version=2, entity_type="company", entity_name="Twin", attribute="registration_number", value="PVT 111111", method="manual"))
        s.add(Document(owner_type="company", owner_id=b, filename="cr12.pdf", path="/x", sha256="r" * 64))
    r = c.post("/reconcile/companies", data={"keep": a, "merge": b, "registration": "PVT-111111", "attest": "1"}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/companies/{a}?msg=")
    with session_scope() as s:
        gone = s.get(Company, b)
        assert gone.merged_into == a and gone.status == "archived"
        assert s.query(Document).filter_by(owner_type="company", owner_id=a, filename="cr12.pdf").count() == 1
        assert s.query(CompanyFact).filter_by(company_id=b).count() == 0
    assert "companies consolidated" in c.get("/organisation?tab=audit").text.lower().replace("_", " ")


def test_company_information_is_structured_and_flags_contamination():
    c, org, cids = _office()
    cid = cids[2]
    with session_scope() as s:
        for attr, val in [("email", "info@katisupplies.co.ke"), ("email", "tenders@elitekenya.com"), ("physical_address", "Plot 4, Industrial Area, Nairobi"),
                          ("contact_person", "For all enquiries please contact the office using the details provided on our website"),
                          ("bankers", "Equity Bank"), ("account_number", "0123456789012")]:
            s.add(CompanyFact(company_id=cid, version=1, entity_type="company", entity_name="Kati Supplies Limited", attribute=attr, value=val, method="manual"))
        s.add(CompanyFact(company_id=cid, version=1, entity_type="person", entity_name="Jane Wanjiru", attribute="role", value="Director", method="manual"))
    page = c.get(f"/companies/{cid}/c/corporate").text
    for h in ("Legal identity", "Contact", "Addresses", "Directors and ownership", "Banking"):
        assert h in page
    assert "Physical address" in page and "physical_address" not in page.split("Company information")[1].split("</div></div>")[0]
    assert "elitekenya.com, not the company" in page.replace("on elitekenya.com", "elitekenya.com")
    assert "Reads like a sentence" in page and "Jane Wanjiru" in page
    assert "0123456789012" in page  # the owner sees the account
    from app.company_info import company_info
    with session_scope() as s:
        info = company_info(s, s.get(Company, cid), role="member")
        acct = [r for sec in info["sections"] for r in sec["rows"] if r["label"] == "Account number"][0]
        assert acct["value"].endswith("9012") and "0123" not in acct["value"]


def test_officers_complete_and_professional_cv_has_no_sources():
    from app import cv as cvmod, kgraph
    c, org, cids = _office()
    cid = cids[0]
    with session_scope() as s:
        for name, attr, val in [("Alexander Otieno", "role", "Company Secretary"), ("Grace Mwangi", "role", "Site Engineer"),
                                ("Grace Mwangi", "qualification", "BSc Civil Engineering"), ("Grace Mwangi", "professional_registration", "EBK Graduate Engineer")]:
            s.add(CompanyFact(company_id=cid, version=1, entity_type="person", entity_name=name, attribute=attr, value=val, method="manual"))
    kgraph.sync_entities(cid)
    with session_scope() as s:
        ppl = {p["name"]: p for p in cvmod.people(s, cid)}
    alex, grace = ppl["Alexander Otieno"], ppl["Grace Mwangi"]
    assert alex["corporate_only"] and not alex["missing"]  # a secretary is not "4 to add"
    assert not grace["corporate_only"] and grace["missing"]
    page = c.get(f"/companies/{cid}/people").text
    assert "Technical personnel" in page and "Directors, shareholders and secretary" in page and "No linked project experience" in page
    pro = c.get(f"/companies/{cid}/people/{grace['id']}/cv.pdf")
    rev = c.get(f"/companies/{cid}/people/{grace['id']}/cv.pdf?review=1")
    text = lambda raw: "".join(p.get_text() for p in fitz.open(stream=raw, filetype="pdf"))  # noqa: E731
    assert "Source:" not in text(pro.content) and "evidence to add" not in text(pro.content).lower()
    assert "Source:" in text(rev.content) and "evidence to add" in text(rev.content).lower()


def test_one_opportunity_compared_and_assessed_for_several_companies(monkeypatch):
    from app import autocompile as ac
    c, org, cids = _office()
    with session_scope() as s:
        t = Tender(org_id=org, title="Shared opportunity", reference="SHARED/1", version=1)
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="t.pdf", path="/x", sha256="s" * 64))
        tid = t.id
    page = c.get(f"/opportunities/{tid}").text
    assert "How your companies compare" in page and all(n in page for n in ("Mlima Builders", "Pwani Roads", "Kati Supplies"))
    created = []
    monkeypatch.setattr(ac, "create", lambda org_, actor, **kw: created.append(kw["company_id"]) or 1)
    r = c.post(f"/opportunities/{tid}/assess-many", data={"company_ids": [str(x) for x in cids[:3]]}, follow_redirects=False)
    assert r.status_code == 303 and sorted(created) == sorted(cids[:3])


def test_a_company_profile_bundle_never_expires_its_certificates_do():
    from app import evidence as ev2
    c, org, cids = _office()
    with session_scope() as s:
        p = Document(owner_type="company", owner_id=cids[0], filename="profile.pdf", doc_type="company_profile", type_method="auto",
                     expires_on="2026-09-11", pages=["COMPANY PROFILE", "TAX COMPLIANCE CERTIFICATE valid for twelve (12) months up to 11/09/2026"],
                     sha256="b" * 64, path="x")
        s.add(p)
        s.flush()
        s.add(Document(owner_type="company_section", owner_id=cids[0], parent_id=p.id, filename="TCC — profile.pdf p2",
                       doc_type="tax_compliance", expires_on="2026-09-11", type_method="auto", sha256="b" * 64, path="x"))
        s.flush()
        ev2.autofill(s, p)
        assert p.expires_on is None
        pid = p.id
    with session_scope() as s:
        titles = [a["title"] for a in office.actions(s, org)]
        assert not any("company profile" in x.lower() for x in titles)
        assert any("tax compliance" in x.lower() for x in titles)


def test_consolidation_of_two_read_companies_merges_their_identities():
    """Both records already read (each has its own company identity and the same director): consolidation must not
    collide on the knowledge graph's one-live-identity-per-key rule (the 1.8.1 Internal Server Error)."""
    from app import kgraph
    from app.models import Entity, EntityMerge
    c, org, cids = _office()
    a = int(c.post("/companies", data={"name": "Pavicon (k) limited"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    b = int(c.post("/companies", data={"name": "PAVICON (K) LIMITED"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    with session_scope() as s:
        for cid in (a, b):
            s.add(CompanyFact(company_id=cid, version=1, entity_type="company", entity_name="Pavicon", attribute="registration_number", value="PVT-AAA9XY", method="manual"))
            s.add(CompanyFact(company_id=cid, version=1, entity_type="person", entity_name="John Kamau", attribute="role", value="Director", method="manual"))
    for cid in (a, b):
        kgraph.sync_entities(cid)
    with session_scope() as s:
        assert s.query(Entity).filter_by(company_id=b, kind="company").count() == 1
    r = c.post("/reconcile/companies", data={"keep": a, "merge": b}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/companies/{a}?msg="), r.headers.get("location")
    with session_scope() as s:
        live = s.query(Entity).filter_by(company_id=a, merged_into=None).all()
        keys = [(e.kind, e.key) for e in live]
        assert len(keys) == len(set(keys)) and ("company", "company") in keys
        assert s.query(Entity).filter_by(company_id=b).count() == 0
        assert s.query(EntityMerge).filter_by(company_id=a, action="merge").count() >= 2  # the company and the director
        assert s.get(Company, b).merged_into == a
    assert c.get(f"/companies/{a}").status_code == 200 and c.get(f"/companies/{a}/people").status_code == 200
