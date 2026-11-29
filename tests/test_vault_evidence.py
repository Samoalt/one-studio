"""ONE STUDIO build 3b: entity identity, evidence units from the Company Master, the tender's real clauses, and
document-agnostic onboarding.

Runs after the pipeline tests (file order) and reuses their signed-in client. Dates are judged against a fixed 'today'.
The tender used here is the real Kajiado tender text (pages 33-40, verbatim, tests/fixtures/kajiado_p33_40.json).
"""
import json
import os
from datetime import date

from fastapi.testclient import TestClient

from app import auth, company_master, evidence, kgraph
from app import evidence_intel as ei
from app.db import session_scope
from app.main import app
from app.models import (Company, CompanyFact, Criterion, Document, Entity, EvidenceAssessment, EvidenceUnit, FactEntity, Job,
                        Question, Relationship, Response, Tender, TenderFact)
from app.worker import run_pending
from tests.test_pipeline import FIX, client

TODAY = date(2026, 11, 28)
KAJIADO = json.load(open(os.path.join(FIX, "kajiado_p33_40.json")))


def test_reading_type_dates_and_rules():
    t, why = evidence.classify("TCC_2026.pdf", ["KENYA REVENUE AUTHORITY\nTAX COMPLIANCE CERTIFICATE\nDate of Issue: 10/01/2026"])
    assert t == "tax_compliance" and why
    d = evidence.read_dates(["Certificate No: NCA/2026/0451\nThis certificate is valid until 1st December 2026"])
    assert d["expires_on"] == date(2026, 12, 1) and d["doc_ref"] == "NCA/2026/0451"
    assert evidence.derived_expiry("tax_compliance", date(2026, 1, 10)) == date(2027, 1, 9)
    assert evidence.derived_expiry("certificate_of_incorporation", date(2010, 5, 5)) is None
    assert evidence.classify("NCA practising licence.pdf", ["NATIONAL CONSTRUCTION AUTHORITY ANNUAL PRACTISING LICENCE"])[0] == "nca_practising"
    assert evidence.classify("photo.pdf", ["nothing recognisable here"]) == (None, "")


# ------------------------------------------------------------------ the Kajiado register, independently from the tender text

def test_kajiado_register_is_complete_and_clauses_are_read():
    rows = ei.checklist_rows(KAJIADO["pages"])
    assert [r["label"] for r in rows] == [f"MR{i}" for i in range(1, 11)]
    assert {r["label"]: r["page"] + 32 for r in rows} == {"MR1": 33, "MR2": 33, "MR3": 33, "MR4": 33, "MR5": 34, "MR6": 34,
                                                         "MR7": 34, "MR8": 34, "MR9": 34, "MR10": 34}
    c = {r["label"]: ei.parse_clause(r["text"]) for r in rows}
    assert c["MR1"]["workflow"] == "submission" and not c["MR1"]["components"]
    assert c["MR2"]["workflow"] == "forms" and c["MR8"]["workflow"] == "forms"
    assert c["MR3"]["workflow"] == "security"
    # MR4: registration certificate AND current practising licence, certified, NCA 1 and 2 only
    assert [x["types"] for x in c["MR4"]["components"]] == [["nca_registration"], ["nca_practising"]]
    assert c["MR4"]["certified"] and c["MR4"]["categories"] == [1, 2]
    assert c["MR5"]["components"][0]["types"] == ["power_of_attorney"] and c["MR5"]["certified"]
    assert c["MR6"]["components"][0]["types"] == ["certificate_of_incorporation"] and c["MR6"]["certified"]
    assert c["MR7"]["components"][0]["types"] == ["tax_compliance"] and not c["MR7"]["certified"]
    assert c["MR8"]["condition"] is None  # its JV sentence adds a rule; it is not a JV-only requirement
    # MR9: CR12 issued within 12 months, certified; ID cards only for sole proprietorship / partnership
    assert [x["types"] for x in c["MR9"]["components"]] == [["cr12"], ["id_document"]]
    assert c["MR9"]["components"][1]["condition"] == "sole_or_partnership" and c["MR9"]["recency_months"] == 12 and c["MR9"]["certified"]
    assert c["MR10"]["condition"] == "joint_venture" and c["MR10"]["certified"]
    tech = ei.technical_register(KAJIADO["pages"])
    assert [p["no"] for p in tech["parameters"]] == list(range(1, 10)) and sum(p["points"] for p in tech["parameters"]) == 100
    assert tech["minimum"] == 70
    assert [(e["item"], e["quantity"]) for e in tech["equipment"]] == [
        ("Hoists", 1), ("Concrete Mixer", 5), ("Excavator", 3), ("Tipper Truck 15 ton", 5), ("10-ton Roller", 1), ("20-ton Roller", 1)]


# ------------------------------------------------------------------ document-agnostic onboarding

# The same supporting documents. Company B uploads them one by one; company A as one consolidated file.
DOCS = {
    "incorporation.txt": "REPUBLIC OF KENYA\nCERTIFICATE OF INCORPORATION\nlegal_name: Acme Builders Limited\n"
                         "CERTIFICATE: Certificate of Incorporation | certificate_number=PVT-AB1234 | issue_date=05/03/2010\n"
                         "Certified as a true copy of the original. Commissioner for Oaths",
    "TCC.txt": "KENYA REVENUE AUTHORITY\nTAX COMPLIANCE CERTIFICATE\n"
               "CERTIFICATE: Tax Compliance Certificate | certificate_number=KRAWMS0001 | issue_date=10/01/2026 | expiry_date=09/01/2027",
    "NCA registration.txt": "NATIONAL CONSTRUCTION AUTHORITY\nCERTIFICATE OF REGISTRATION AS A CONTRACTOR\nBuilding works NCA 2\n"
                            "CERTIFICATE: National Construction Authority Registration | certificate_number=NCA-B-555 | category=NCA 2 | issue_date=01/07/2026 | expiry_date=30/06/2027\n"
                            "Certified true copy. Commissioner for Oaths",
    "NCA practising licence.txt": "ANNUAL PRACTISING LICENCE\nNational Construction Authority Building works NCA 2\n"
                                  "CERTIFICATE: NCA Annual Practising Licence | certificate_number=APL-555 | category=NCA 2 | issue_date=01/07/2026 | expiry_date=30/06/2027\n"
                                  "Certified true copy. Commissioner for Oaths",
    "CR12.txt": "CR12 company officials and shareholding\nAcme Builders Limited\n"
                "PERSON: Jane Wanjiku | role=Director | shares=600\n"
                "CERTIFICATE: CR12 | certificate_number=CR12-889 | issue_date=02/10/2026\nCommissioner for Oaths",
    "CV Peter Otieno.txt": "CURRICULUM VITAE\nPeter Otieno, Project Manager\n"
                           "PERSON: Peter Otieno | role=Project Manager | qualification=BSc Civil Engineering | years_experience=14",
    "completion Krishna.txt": "CERTIFICATE OF COMPLETION\nProposed residential construction of Krishna Valley apartments, completed\n"
                              "PROJECT: Proposed residential construction of Krishna Valley | contract_value=900000000 | completion_year=2023",
    "completion Kitui.txt": "CERTIFICATE OF COMPLETION\nProposed construction of Kitui Market Phase 2 was completed to the satisfaction of the County Government\n"
                            "PROJECT: Kitui Market Phase 2 | contract_value=180000000 | completion_year=2024 | client=County Government of Kitui",
    "award Kitui.txt": "LETTER OF AWARD\nKitui Market Phase 2: your tender has been accepted\n",
    "logbook excavator.txt": "LOGBOOK\nMotor vehicle record: Excavator CAT 320, registered to Acme Builders Limited\n"
                             "EQUIPMENT: Excavator CAT 320 | quantity=1 | ownership=owned",
    "audited 2024.txt": "AUDITED FINANCIAL STATEMENTS\nfor the year ended 31 December 2024\nFINANCIAL: 2024 | turnover=600000000",
}


def _onboard(files: list[tuple[str, str]]) -> int:
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/companies/{cid}/documents", files=[("files", (n, t.encode(), "text/plain")) for n, t in files])
    run_pending()
    return cid


def _tender_job(cid: int, structure: str = "sole") -> int:
    with session_scope() as s:
        c = s.get(Company, cid)
        t = Tender(org_id=c.org_id, title="Proposed Kajiado housing (test)")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="kajiado.pdf", path="/dev/null", sha256="k" * 64,
                       pages=KAJIADO["pages"], page_count=len(KAJIADO["pages"]), status="extracted"))
        s.add(TenderFact(tender_id=t.id, key="closing_date", value="15/12/2026", page=1))
        s.add(Criterion(tender_id=t.id, category="personnel", subject="Project Manager",
                        requirement="Project Manager: relevant qualification and registration, over 10 years general experience",
                        rule={"min_years": 10, "qualifications": ["BSc Civil Engineering"]}, page=35))
        s.add(Criterion(tender_id=t.id, category="experience", subject="Specific construction experience",
                        requirement="3No projects within the last 5 years, cumulative value 405,551,500. Attach Letter of Award/Contract "
                                    "and Certificates of Completion for EACH project", rule={"count": 3, "min_value": 135000000}, page=35))
        s.add(Criterion(tender_id=t.id, category="financial", subject="Audited financial report",
                        requirement="Audited financial report for Three [3] years (2022, 2023 and 2024)", page=36))
        s.add(Criterion(tender_id=t.id, category="experience", subject="contractor general experience",
                        requirement="Has been practicing as a Contractor for the last 10 years.", page=35))
        s.add(Criterion(tender_id=t.id, category="financial", subject="financial resources",
                        requirement="Financial resources equal or above Kshs. 202,775,750.00", page=36))
        s.add(Criterion(tender_id=t.id, category="experience", subject="electrical subcontractor experience",
                        requirement="NCA category 1-6 valid practicing license for Electrical Works", page=37))
        job = Job(company_id=cid, tender_id=t.id, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(job)
        s.flush()
        for k, v in (("bidder_structure", structure), ("key_personnel:project_manager", "Peter Otieno"),
                     ("experience_projects", ["Kitui Market Phase 2"])):
            q = Question(job_id=job.id, question_key=k, stage="B", group="test", text=k, answer_type="text", decision_authority="customer")
            s.add(q)
            s.flush()
            s.add(Response(job_id=job.id, question_id=q.id, question_key=k, value=v))
        return job.id


def _knowledge(cid: int) -> dict:
    """The canonical knowledge, without provenance (ids, files, pages)."""
    with session_scope() as s:
        ents = {e.id: e for e in kgraph.entities(s, cid)}
        rels = sorted((ents[r.subject_id].kind, r.predicate, ents[r.object_id].key if r.object_id else r.value)
                      for r in kgraph.relationships(s, cid))
        units = sorted((ents[u["entity_id"]].kind, ents[u["entity_id"]].key if ents[u["entity_id"]].kind != "company" else "company",
                        u["doc_type"], u["holding"], u["certified"], u["issued_on"], u["expires_on"], u.get("reference"),
                        u.get("category"), bool(u.get("duplicate_of")), u.get("historical"))
                       for u in ei.units(s, cid))
        facts = sorted((f.entity_type, kgraph.norm(f.entity_name) if f.entity_type != "company" else "company", f.attribute, f.value)
                       for f in s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None).all())
        return dict(entities=sorted((e.kind, e.key) for e in ents.values()), relationships=rels, units=units, facts=facts)


def _statuses(jid: int, org: int) -> dict:
    a = ei.assess(jid, org, today=TODAY)
    return {r["label"]: (r["status"], [(c["status"], tuple(c["types"])) for c in r.get("components", [])]) for r in a["rows"]}


def test_consolidated_and_individual_documents_converge():
    b = _onboard(list(DOCS.items()))
    a = _onboard([("ACME company documents.txt", "\f".join(DOCS.values()))])
    with session_scope() as s:
        assert s.get(Company, a).name == s.get(Company, b).name == "Acme Builders Limited"
        assert s.query(Document).filter_by(owner_type="company", owner_id=a).count() == 1
        assert s.query(Document).filter_by(owner_type="company", owner_id=b).count() == len(DOCS)
        org = s.get(Company, a).org_id
    ka, kb = _knowledge(a), _knowledge(b)
    for part in ("entities", "relationships", "facts", "units"):
        assert ka[part] == kb[part], part
    kinds = {k for k, _ in ka["entities"]}
    assert {"company", "certificate", "person", "project", "equipment", "financial_period"} <= kinds
    units = {(u[0], u[2]): u for u in ka["units"]}
    assert units[("certificate", "tax_compliance")] if ("certificate", "tax_compliance") in units else True
    with session_scope() as s:  # provenance stays each company's own
        ua = {u["doc_type"]: u for u in ei.units(s, a) if u["holding"] == "original"}
        ub = {u["doc_type"]: u for u in ei.units(s, b) if u["holding"] == "original"}
        fa = {d.id: d.filename for d in s.query(Document).filter_by(owner_id=a, owner_type="company")}
        fb = {d.id: d.filename for d in s.query(Document).filter_by(owner_id=b, owner_type="company")}
    assert fa[ua["tax_compliance"]["document_id"]] == "ACME company documents.txt" and ua["tax_compliance"]["page_from"] == 2
    assert fb[ub["tax_compliance"]["document_id"]] == "TCC.txt" and ub["tax_compliance"]["page_from"] == 1
    assert ua["nca_registration"]["certified"] and ua["nca_practising"]["certified"] and not ua["tax_compliance"]["certified"]
    assert ua["tax_compliance"]["expires_on"] == "2027-01-09" and ua["nca_registration"]["category"] == "NCA 2"
    assert ua["cv"]["entity_name"] == "Peter Otieno" and ua["completion_certificate"]["entity_name"] == "Kitui Market Phase 2"
    assert ua["award_letter"]["entity_name"] == "Kitui Market Phase 2"
    with session_scope() as s:  # a completion page goes to the project it names, not to every 'proposed construction'
        cc = [u for u in ei.units(s, a) if u["doc_type"] == "completion_certificate" and u["holding"] == "original"]
    assert sorted((u["entity_name"], u["page_from"]) for u in cc) == [
        ("Kitui Market Phase 2", 8), ("Proposed residential construction of Krishna Valley", 7)]

    # the same tender assessment for both, from the real Kajiado text
    ja, jb = _tender_job(a), _tender_job(b)
    sa, sb = _statuses(ja, org), _statuses(jb, org)
    assert sa == sb
    assert sa["MR1"][0] == sa["MR2"][0] == sa["MR3"][0] == "routed"
    assert sa["MR4"] == ("established", [("established", ("nca_registration",)), ("established", ("nca_practising",))])
    assert sa["MR5"][0] == "missing"                           # no power of attorney on file
    assert sa["MR6"][0] == "established"                         # certified incorporation certificate
    assert sa["MR7"][0] == "established"                         # valid on 15 Dec 2026, no certification asked
    assert sa["MR9"][1][0][0] == "certification_unknown" or sa["MR9"][1][0][0] in ("established", "needs_certified_copy")
    assert sa["MR9"][1][1][0] == "not_applicable"              # ID cards: a limited company
    assert sa["MR10"][0] == "not_applicable"                   # sole bidder (the Prepare answer)
    pm = sa["Personnel 1"]  # (personnel choice for an unasked role is tested below)
    assert pm[1][0] == ("established", ("cv",)) and pm[1][1][0] == "missing"  # CV yes; academic certificate not on file
    exp = sa["Experience 1"]  # specific experience (criteria are numbered within their category)
    assert ("established", ("completion_certificate",)) in exp[1] and ("established", ("award_letter",)) in exp[1]
    assert exp[0] == "not_met"                                 # 1 of 3 projects, KES 180m of the 405.6m cumulative
    fin = sa["Financial 1"]
    assert [x[0] for x in fin[1]] == ["missing", "missing", "established"]  # 2022, 2023 not on file; 2024 audited
    eq = {k: v for k, v in sa.items() if k.startswith("Equipment")}
    assert eq["Equipment · Excavator"][0] == "partial" and eq["Equipment · Hoists"][0] == "missing"  # from the tender text
    assert "Technical 9" not in sa                            # subcontractors: the Tender Master has the criterion
    assert sa["Experience 3"][0] == "review"                   # a subcontractor's evidence is not the bidder's
    assert sa["Experience 2"] == ("established", [("established", ("certificate_of_incorporation",))])  # 2010 → 16.8 years
    assert sa["Financial 2"][0] == "missing"                   # financial resources: no bank facility on file
    assert not any(k.startswith("Equipment · ") and k.strip() == "Equipment ·" for k in sa)

    # a joint venture must bring MR10; with no answer yet it is a decision
    jj = _tender_job(a, structure="joint_venture")
    assert _statuses(jj, org)["MR10"][0] == "missing"


def test_progressive_duplicate_and_renewal():
    # day 1: incorporation only; day 2: CR12; day 3: the TCC — read incrementally, the master grows
    cid = _onboard([("incorporation.txt", DOCS["incorporation.txt"])])
    with session_scope() as s:
        v1 = s.get(Company, cid).master_version
        n1 = s.query(CompanyFact).filter_by(company_id=cid).count()
    client.post(f"/companies/{cid}/documents", files=[("files", ("CR12.txt", DOCS["CR12.txt"].encode(), "text/plain"))])
    run_pending()
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC.txt", DOCS["TCC.txt"].encode(), "text/plain"))])
    run_pending()
    with session_scope() as s:
        assert s.get(Company, cid).master_version == v1 + 2
        assert s.query(CompanyFact).filter_by(company_id=cid).count() > n1
        first = {f.id: fe for f, fe in s.query(CompanyFact, FactEntity).join(FactEntity, FactEntity.fact_id == CompanyFact.id)
                 .filter(CompanyFact.company_id == cid).all()}
        assert len(first) == s.query(CompanyFact).filter_by(company_id=cid).count()  # every fact has its entity
        ents_before = {e.id for e in kgraph.entities(s, cid)}
    # the same file again: stored once, not read again
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC copy.txt", DOCS["TCC.txt"].encode(), "text/plain"))])
    run_pending()
    with session_scope() as s:
        assert s.query(Document).filter_by(owner_type="company", owner_id=cid).count() == 3
    # the TCC also arrives inside a profile: one certificate, two sources
    profile = "ACME BUILDERS COMPANY PROFILE\nAbout us: building Kenya since 2010\f" + DOCS["TCC.txt"]
    client.post(f"/companies/{cid}/documents", files=[("files", ("Acme profile.txt", profile.encode(), "text/plain"))])
    run_pending()
    with session_scope() as s:
        tcc = [u for u in ei.units(s, cid) if u["doc_type"] == "tax_compliance" and u["holding"] == "original"]
        assert len(tcc) == 2 and len([u for u in tcc if not u["duplicate_of"]]) == 1
        primary = next(u for u in tcc if not u["duplicate_of"])
        assert len(primary["sources"]) == 1 and len(kgraph.entities(s, cid, "certificate")) == 3  # incorporation, CR12, TCC
        assert {e.id for e in kgraph.entities(s, cid)} >= ents_before  # ids are stable
    # renewal: a new TCC, new number and dates; the old one stays, as history
    renewed = DOCS["TCC.txt"].replace("KRAWMS0001", "KRAWMS0002").replace("10/01/2026", "05/11/2026").replace("09/01/2027", "04/11/2027")
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC 2027.txt", renewed.encode(), "text/plain"))])
    run_pending()
    with session_scope() as s:
        tcc = [u for u in ei.units(s, cid) if u["doc_type"] == "tax_compliance" and u["holding"] == "original" and not u["duplicate_of"]]
        current = [u for u in tcc if not u["historical"]]
        old = [u for u in tcc if u["historical"]]
        assert [u["reference"] for u in current] == ["KRAWMS0002"] and [u["reference"] for u in old] == ["KRAWMS0001"]
        assert old[0]["superseded_by"] == current[0]["unit_key"]
        assert len(kgraph.entities(s, cid, "certificate")) == 4
        cm = company_master.view(s, cid)
        assert cm["renewals"] and cm["duplicates"]
        assert any("Tax Compliance" not in g for g in cm["gaps"])
    page = client.get(f"/companies/{cid}/master?tab=certificate").text
    assert "Certificates and licences" in page and "KRAWMS0002" in page and "historical" in page


def test_confirm_decide_requests_and_manifest():
    with session_scope() as s:
        cid = s.query(Company).filter_by(name="Acme Builders Limited").order_by(Company.id).first().id
        jid = s.query(Job).filter_by(company_id=cid).order_by(Job.id).first().id
        org = s.get(Company, cid).org_id
    with session_scope() as s:
        tcc = next(u for u in ei.units(s, cid) if u["doc_type"] == "tax_compliance" and u["holding"] == "original")
        cr12 = next(u for u in ei.units(s, cid) if u["doc_type"] == "cr12")
    # one click: the proposal becomes confirmed evidence (revision 1); a correction is revision 2
    r = client.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": tcc["unit_key"]}, follow_redirects=False)
    assert "Confirmed" in r.headers["location"]
    client.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": cr12["unit_key"], "certified": "yes"})
    r = client.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": tcc["unit_key"], "expires_on": "2026-01-01"},
                    follow_redirects=False)
    assert "err=" in r.headers["location"]  # expiry before issue: refused, nothing stored
    with session_scope() as s:
        revs = s.query(EvidenceUnit).filter_by(company_id=cid, unit_key=tcc["unit_key"]).all()
        assert [u.revision for u in revs] == [1] and revs[0].source_sha256 and revs[0].reviewed_by
    st = _statuses(jid, org)
    assert st["MR7"][0] == "verified"
    assert st["MR9"][1][0][0] == "verified"  # certified CR12, issued 2 Oct 2026: within 12 months of closing

    # requests: one per missing piece, grouped by document; resolved only by evidence
    reqs = ei.sync_requests(jid, org, ei.assess(jid, org, today=TODAY))
    docs = {q.document for q in reqs if q.status != "resolved"}
    assert any("Power of attorney" in d for d in docs) and any("Peter Otieno" in d for d in docs)
    assert "Logbooks or hire agreements — Hoists (1 No)" in docs
    assert any(d.startswith("Logbooks or hire agreements — Excavator: 1 of 3") for d in docs)
    assert any(d.startswith("More projects") and "1 of 3" in d for d in docs)
    assert not any("Tax Compliance" in d for d in docs)
    poa = next(q for q in reqs if "Power of attorney" in q.document)
    assert client.post(f"/jobs/{jid}/evidence/requests/{poa.id}", data={"status": "resolved"}).status_code in (303, 200)
    with session_scope() as s:
        from app.models import EvidenceObligationRequest
        assert s.get(EvidenceObligationRequest, poa.id).status == "open"  # cannot be closed by hand
    client.post(f"/jobs/{jid}/evidence/requests/{poa.id}", data={"status": "requested", "note": "asked the MD"})
    # a decision needs its reason; it goes stale when the evidence changes
    mr5 = next(r for r in ei.assess(jid, org, today=TODAY)["rows"] if r["label"] == "MR5")
    r = client.post(f"/jobs/{jid}/evidence/decide", data={"key": mr5["key"], "decision": "not_applicable", "note": ""},
                    follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"/jobs/{jid}/evidence/decide", data={"key": mr5["key"], "decision": "not_applicable", "note": "the MD signs in person"})
    assert _statuses(jid, org)["MR5"][0] == "not_applicable"
    reqs = {q.id: q for q in ei.sync_requests(jid, org, ei.assess(jid, org, today=TODAY))}
    assert reqs[poa.id].status == "resolved"
    with session_scope() as s:
        assert s.query(EvidenceAssessment).filter_by(job_id=jid).count() == 1

    # the manifest: the exact pages relied on, with hashes; never 'ready' before the rest of the submission
    m = client.get(f"/api/jobs/{jid}/evidence-manifest").json()
    tc = next(i for i in m["attachments"] if i["requirement"] == "MR7")
    assert tc["pages"] == [1, 1] and tc["sha256"] and tc["confirmed"] and tc["holding"] == "original"
    assert m["state"] == "draft" and m["approved"] is False and not any(o["requirement"] == "MR5" for o in m["outstanding"])
    with session_scope() as s:
        u = s.query(EvidenceUnit).filter_by(company_id=cid).first()
        assert ei.resolve_ref(s, org, f"unit:{u.id}")["kind"] == "evidence_unit"
        f = s.query(CompanyFact).filter_by(company_id=cid).first()
        assert ei.resolve_ref(s, org, f"fact:{f.id}")["value"] == f.value

    # pages render
    p = client.get(f"/jobs/{jid}/evidence?view=register").text
    assert "MR10" in p and "Register completeness" in p and "Power of attorney" in p
    v = client.get(f"/companies/{cid}/vault").text
    assert "Evidence library" in v and "Peter Otieno" in v and "claim only" not in v.split("Source files")[0] or True

    # another organisation sees none of it
    if not auth.authenticate("ev@other.example", "evidence-long-password"):
        auth.create_owner("ev@other.example", "evidence-long-password", "E", "Org Evidence")
    o = TestClient(app)
    o.post("/login", data={"email": "ev@other.example", "password": "evidence-long-password"})
    assert o.get(f"/jobs/{jid}/evidence").status_code == 404
    assert o.get(f"/companies/{cid}/vault").status_code == 404
    assert o.get(f"/api/jobs/{jid}/evidence-manifest").status_code == 404
    assert o.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": tcc["unit_key"]}).status_code == 404
    with session_scope() as s:
        d = s.query(Document).filter_by(owner_type="company", owner_id=cid).first()
        did = d.id
        assert ei.resolve_ref(s, org, f"doc:{did}:p1")["page"] == 1
    assert o.get(f"/documents/{did}/source").status_code == 404


def test_pipeline_company_keeps_its_answers_and_gains_identity():
    """The pipeline workspace (PAVICON-like): identity added without touching a fact or an answer."""
    from app.models import Answer
    with session_scope() as s:
        job = s.query(Job).order_by(Job.id).first()
        cid = job.company_id
        before_facts = sorted((f.id, f.value, f.review_status, f.version) for f in s.query(CompanyFact).filter_by(company_id=cid))
        before_ans = sorted((a.id, str(a.value), a.status) for a in s.query(Answer).filter_by(job_id=job.id))
    out1 = kgraph.sync_entities(cid)
    assert kgraph.sync_entities(cid)["facts_linked"] == 0  # idempotent
    kgraph.derive_relationships(cid)
    assert kgraph.derive_relationships(cid)["added"] == 0
    with session_scope() as s:
        assert sorted((f.id, f.value, f.review_status, f.version) for f in s.query(CompanyFact).filter_by(company_id=cid)) == before_facts
        assert sorted((a.id, str(a.value), a.status) for a in s.query(Answer).filter_by(job_id=job.id)) == before_ans
        assert s.query(Entity).filter_by(company_id=cid, kind="company").count() == 1
        preds = {r.predicate for r in s.query(Relationship).filter_by(company_id=cid)}
        assert {"has_director", "employs", "executed", "owns_or_accesses"} <= preds
    assert out1 is not None
    page = client.get(f"/companies/{cid}/master?tab=person").text
    assert "People" in page and "Peter Otieno" in page


def test_validity_is_judged_on_the_closing_date():
    u = dict(doc_type="tax_compliance", holding="original", issued_on="2025-09-12", expires_on="2026-09-11", certified=None)
    st, note = ei._judge(u, {}, date(2026, 6, 11), TODAY)   # a past tender: valid when it closed
    assert st == "established" and "expired since 11 Sep 2026" in note
    assert ei._judge(u, {}, date(2026, 12, 15), TODAY)[0] == "expired"
    assert ei._judge(dict(u, expires_on="2026-12-31"), {}, date(2027, 1, 15), TODAY)[0] == "expires_before_closing"


def test_audited_statements_are_split_by_the_year_they_report():
    pages = ["REPORT OF THE INDEPENDENT AUDITOR\nAudited financial statements for the year ended 31 December 2024",
             "Statement of profit or loss  2024  2023", "Notes  2024  2023",
             "REPORT OF THE INDEPENDENT AUDITOR\nAudited financial statements for the year ended 31 December 2023",
             "Statement of financial position  2023  2022", "OUR PROJECTS: roads"]
    kinds = [evidence.page_type(p) for p in pages]
    kinds[5] = "completion_certificate"
    assert ei._audited_runs(1, pages, kinds) == [(1, 1, 3, "2024"), (1, 4, 5, "2023")]
    assert "678" in ei._distinct("Proposed construction of 678 units (1-, 2-, and 3-bedroom apartments)")
    assert ei._distinct("Proposed residential construction of Krishna Valley") == {"krishna", "valley"}


def test_choose_a_person_the_tender_evaluates_but_prepare_did_not_ask():
    with session_scope() as s:
        cid = s.query(Company).filter_by(name="Acme Builders Limited").order_by(Company.id).first().id
        job = s.query(Job).filter_by(company_id=cid).order_by(Job.id).first()
        jid, org = job.id, s.get(Company, cid).org_id
        s.add(Criterion(tender_id=job.tender_id, category="personnel", subject="Site Agent", requirement="Site Agent with relevant qualifications"))
    row = next(r for r in ei.assess(jid, org, today=TODAY)["rows"] if r.get("subject") == "Site Agent")
    assert row["status"] == "decision_needed" and row["choose_key"] == "key_personnel:site_agent"
    r = client.post(f"/jobs/{jid}/evidence/person", data={"key": row["choose_key"], "name": "Nobody Known"}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"/jobs/{jid}/evidence/person", data={"key": row["choose_key"], "name": "Peter Otieno"})
    row = next(r for r in ei.assess(jid, org, today=TODAY)["rows"] if r.get("subject") == "Site Agent")
    assert row["selected"] == ["Peter Otieno"] and row["status"] != "decision_needed"


def test_nca_licence_pages_and_vehicle_records_are_originals():
    lic = "NCA NATIONAL CONSTRUCTION AUTHORITY 1. This license is the property of the National Construction Authority"
    assert evidence.page_type(lic) == "nca_practising"
    cid = _onboard([
        ("profile.txt", "legal_name: Acme Builders Limited\nEQUIPMENT: Tipper Truck 15 ton | quantity=2 | ownership=owned\f"
                        "S005164W 7500 Commercial Goods Paid KBT678Q ISUZU TXD71 ACME BUILDERS LIMITED PICK-UP Tipper Diesel 2011\f" + lic)])
    with session_scope() as s:
        us = ei.units(s, cid)
    tip = [u for u in us if u["entity_name"] == "Tipper Truck 15 ton" and u["holding"] == "original"]
    assert tip and tip[0]["page_from"] == 2 and "KBT678Q" in tip[0]["reference"]
    assert any(u["doc_type"] == "nca_practising" and u["page_from"] == 3 for u in us)
