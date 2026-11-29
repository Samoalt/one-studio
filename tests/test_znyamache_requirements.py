"""Nyamache Level IV Hospital (negotiation no. 2682756-2026/2027) — permanent regression benchmark for the Tender
Master's requirement register and the Tender Clarifications Register (acceptance criteria AC01–AC04).

The fixture is the tender's own page text (tests/fixtures/nyamache_tender_pages.json.gz). Nothing here is
Nyamache-specific in the code under test: the readers are general and Kajiado (MR-labelled) keeps working."""
import gzip
import json
import os

import tests.test_pipeline  # noqa: F401  (database and sign-in)
from app import clarifications, requirements
from app.db import session_scope
from app.models import Company, Document, Job, Tender

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
PAGES = json.loads(gzip.open(os.path.join(FIX, "nyamache_tender_pages.json.gz"), "rt").read())


def test_ac01_all_sixteen_mandatory_requirements_with_their_page():
    m = requirements.mandatory(PAGES)
    assert [r["label"] for r in m] == [f"MR{i:02d}" for i in range(1, 17)]
    assert all(r["page"] == 35 for r in m)
    assert "tender security" in m[2]["text"].lower() and "180 days" in m[2]["text"].replace("for180", "for 180")
    assert "CR12" in m[3]["text"] and "power of attorney" in m[6]["text"].lower()
    assert "serialized" in m[15]["text"].lower()


def test_ac02_ac03_scorecard_eight_categories_hundred_marks_seventy_percent():
    sc = requirements.scorecard(PAGES)
    assert [(p["no"], p["points"]) for p in sc["parameters"]] == [(1, 3), (2, 20), (3, 12), (4, 20), (5, 3), (6, 17), (7, 23), (8, 2)]
    assert sc["total"] == 100 and sc["stated_total"] == 100 and sc["minimum_pct"] == 70 and sc["page"] == 36
    assert [p["category"] for p in sc["parameters"]] == ["presentation", "personnel", "technical", "experience", "experience", "equipment", "financial", "litigation"]


def test_personnel_and_equipment_the_scoring_asks_for():
    ppl = requirements.personnel(PAGES)
    assert [p["role"] for p in ppl if p["level"] == "degree"] == ["Architect", "Structural Engineer", "Quantity Surveyor", "Biomedical Engineer",
                                                                  "Electrical Engineer", "Mechanical Engineer building services"]
    assert len([p for p in ppl if p["level"] == "diploma"]) == 3 and [p["role"] for p in ppl if p["level"] == "certificate"] == ["Masonry", "Steel fixing"]
    eq = [e["item"] for e in requirements.equipment(PAGES)]
    assert len(eq) == 8 and "Tower cranes" in eq and "Dumper trucks" in eq and any("scaffolding" in x for x in eq)


def test_ac04_contradictions_are_surfaced_never_silently_resolved():
    items = {c["kind"]: c for c in clarifications.build(PAGES)}
    amt = items["security_amount"]
    assert amt["severity"] == "critical" and {s["value"] for s in amt["statements"]} == {2_500_000, 4_000_000}
    assert {s["page"] for s in amt["statements"]} == {6, 26, 35} and "4,000,000" in amt["safe"]
    val = items["security_validity"]
    assert {s["value"] for s in val["statements"]} == {150, 180} and "180" in val["safe"]
    assert items["boq_format"]["severity"] == "critical" and "electronically" in items["boq_format"]["title"]
    assert items["physical_delivery"]["decision"] is False
    assert {s["value"] for s in items["experience_period"]["statements"]} == {3, 10}
    assert "5" in items["personnel_degree"]["title"] and "6" in items["personnel_degree"]["title"]
    assert "blank_turnover" in items and "blank_contracts" in items


def test_register_is_repeatable():
    assert requirements.read(PAGES) == requirements.read(PAGES)
    assert clarifications.build(PAGES) == clarifications.build(PAGES)


def test_obligations_carry_the_register_and_critical_clarifications_block_release():
    from fastapi.testclient import TestClient
    from app import auth, evidence_intel as ei
    from app.main import app
    email, pw = "benchmark@nyamache.example", "nyamache-benchmark-pw"
    if not auth.authenticate(email, pw):
        auth.create_owner(email, pw, "Benchmark Lead", "Benchmark Office")
    c = TestClient(app)
    assert c.post("/login", data={"email": email, "password": pw}, follow_redirects=False).status_code == 303
    with session_scope() as s:
        from app.models import Membership, User
        org = s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == email).one().org_id
        co = Company(org_id=org, name="Benchmark Contractors Limited")
        s.add(co)
        s.flush()
        cids = [co.id]
    with session_scope() as s:
        t = Tender(org_id=org, title="Nyamache benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="9" * 64, pages=PAGES,
                       page_count=len(PAGES), status="extracted"))
        j = Job(company_id=cids[0], tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
        rows, check = ei.obligations(s, s.get(Job, jid))
    labels = [r["label"] for r in rows]
    assert labels[:16] == [f"MR{i:02d}" for i in range(1, 17)] and check["checklist_rows"] == 16 and check["technical_minimum"] == 70
    assert sum(1 for x in labels if x.startswith("Equipment · ")) == 8 and sum(1 for x in labels if x.startswith("Personnel · ")) == 11
    routed = {r["label"]: (r["clause"] or {}).get("workflow") for r in rows}
    assert routed["MR03"] == "security" and routed["MR13"] == "pricing" and routed["MR16"] == "submission"
    assert routed["MR12"] == "forms" and routed["MR15"] == "forms"
    # the Tender Master page shows the register and the clarifications; recording a resolution closes an item
    page = c.get(f"/tenders/{tid}").text
    assert "What the tender requires" in page and "Tender clarifications" in page and "release blocked" in page
    with session_scope() as s:
        crit = [x for x in clarifications.for_tender(s, tid) if x["severity"] == "critical"]
    assert len(crit) == 3 and all(x["open"] for x in crit)
    r = c.post(f"/tenders/{tid}/clarifications", data={"key": crit[0]["key"], "how": "clarified", "note": "PE confirmed KES 2.5M by email on 18 Nov"},
               headers={"referer": f"/tenders/{tid}"}, follow_redirects=False)
    assert r.status_code == 303
    with session_scope() as s:
        after = {x["key"]: x for x in clarifications.for_tender(s, tid)}
    assert not after[crit[0]["key"]]["open"] and after[crit[0]["key"]]["resolution"]["note"].startswith("PE confirmed")
    assert c.post(f"/tenders/{tid}/clarifications", data={"key": crit[1]["key"], "how": "decided", "note": ""},
                  headers={"referer": f"/tenders/{tid}"}, follow_redirects=False).headers["location"].find("err=") > 0


def test_no_false_contradictions_on_kajiado():
    """False positives are measured too: Kajiado's own pages state one period for completed projects (5 years); its
    audited-accounts, practising-years, turnover and litigation periods are different rules, not a contradiction."""
    d = json.load(open(os.path.join(FIX, "kajiado_p33_40.json")))
    assert clarifications.build(d["pages"]) == []
    r = requirements.read(d["pages"])
    assert len(r["mandatory"]) == 10 and len(r["scorecard"]["parameters"]) == 9 and r["scorecard"]["minimum_pct"] == 70
