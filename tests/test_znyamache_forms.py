"""Nyamache benchmark — the form register (Draft Mission 04) and the template locator on space-stripped text.

The forms below are the ones Studio held for the 1.8.3 baseline draft (its contents page, draft p4), at the tender pages
they came from. Expected: no evaluation-table "forms", no duplicate canonical forms, no form that is not in the tender,
no post-award forms, the securing declaration set aside (the mandatory requirement asks for a bank guarantee), the bank
guarantee kept as an instrument, every Section IV bidder form kept once, and PER-1 found by the template library."""
import gzip
import json
import os

import tests.test_pipeline  # noqa: F401
from app import form_register as fr, template_engine as te
from app.db import session_scope
from app.form_templates import TEMPLATES
from app.models import Company, Document, Field, Form, Tender

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
PAGES = json.loads(gzip.open(os.path.join(FIX, "nyamache_tender_pages.json.gz"), "rt").read())

BASELINE = [  # (code, title, page_start, page_end, expected class)
    ("QUALIFICATIONFORM", "QUALIFICATIONFORM*", 33, 34, "evaluation_table"),
    ("FORMCON-2", "FormCON– 2: Historical Contract Non-Performance, Pending Litigation and Litigation History", 33, 33, "evaluation_table"),
    ("FORMFIN-3.2", "FormFIN-3.2", 34, 34, "evaluation_table"),
    ("FORMEXP-4.1", "FormEXP-4.1", 34, 34, "evaluation_table"),
    ("FORMEXP4.2(a)", "FormEXP4.2(a)", 34, 34, "evaluation_table"),
    ("EQU", "Equipment", 41, 41, "bidder_form"),
    ("PER-2", "Resume and Declaration - Contractor's Representative and Key Personnel", 43, 44, "bidder_form"),
    ("FORMELI-1.1", "Tenderer Information Form", 45, 45, "bidder_form"),
    ("CON-2", "Historical Contract Non-Performance, Pending Litigation and Litigation History", 47, 48, "bidder_form"),
    ("FORMFIN-3.1", "Financial Situation and Performance", 49, 50, "bidder_form"),
    ("FORMFIN-3.2", "Average Annual Construction Turnover", 51, 51, "bidder_form"),
    ("FORMFIN-3.3", "Financial Resources", 52, 52, "bidder_form"),
    ("FORMFIN-3.4", "Current Contract Commitments/Works in Progress", 52, 52, "bidder_form"),
    ("FORMEXP-4.1", "General Construction Experience", 53, 53, "bidder_form"),
    ("FORMEXP-4.2(a)", "Specific Construction and Contract Management Experience", 54, 54, "bidder_form"),
    ("FORMOFTENDER", "FORM OF TENDER (Amended and issued pursuant to PPRA CIRCULAR No. 02/2022)", 58, 61, "bidder_form"),
    ("tenderers_eligibility_confidential_business_questi", "TENDERER'S ELIGIBILITY-CONFIDENTIAL BUSINESS QUESTIONNAIRE", 62, 64, "bidder_form"),
    ("certificate_of_independent_tender_determination", "CERTIFICATE OF INDEPENDENT TENDER DETERMINATION", 66, 66, "bidder_form"),
    ("SD1", "Self Declaration that the Person/Tenderer is not Debarred", 67, 67, "bidder_form"),
    ("SD2", "Self Declaration that the Person/Tenderer will not Engage in any Corrupt or Fraudulent Practice", 68, 68, "bidder_form"),
    ("declaration_commitment_code_of_ethics", "DECLARATION AND COMMITMENT TO THE CODE OF ETHICS", 69, 69, "bidder_form"),
    ("epf_common_fund_investment_record_insurance", "EPF COMMON FUND INVESTMENT RECORD-INSURANCE", 70, 70, "not_in_tender"),
    ("FORMOFTENDERSECURITY", "FORM OF TENDER SECURITY - Demand Bank Guarantee", 72, 72, "instrument"),
    ("FORMOFTENDERSECURITY#2", "FORMAT OF TENDER SECURITY (Insurance Guarantee)", 73, 73, "alternative"),
    ("FORMOFTENDER-SECURINGDECLARATION", "FORM OF TENDER-SECURING DECLARATION", 74, 74, "alternative"),
    ("PERFORMANCE-SECURITY", "Performance Security - Demand Bank Guarantee", 154, 154, "post_award"),
]


def _own_org(email="forms@nyamache.example"):
    """A separate office for the benchmark, so other tests' counts are never affected."""
    from app import auth
    from app.models import Membership, User
    if not auth.authenticate(email, "nyamache-forms-pw"):
        auth.create_owner(email, "nyamache-forms-pw", "Forms Benchmark", "Forms Benchmark Office")
    with session_scope() as s:
        return s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == email).one().org_id


def _tender():
    org = _own_org()
    with session_scope() as s:
        t = Tender(org_id=org, title="Nyamache forms benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        d = Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="8" * 64, pages=PAGES,
                     page_count=len(PAGES), status="extracted")
        s.add(d)
        s.flush()
        for code, title, a, b, _ in BASELINE:
            s.add(Form(tender_id=t.id, code=code, title=title, document_id=d.id, page_start=a, page_end=b, status="active"))
        s.add(Form(tender_id=t.id, code="FIN-3.2#2", title="Average Annual Construction Turnover", document_id=d.id, page_start=51,
                   page_end=51, status="active"))  # the same form found twice
        return t.id


def test_sections_are_read_from_the_tender():
    secs = fr.sections(PAGES)
    assert secs["evaluation"] == (30, 39) and secs["forms"][0] == 40 and secs["contract_forms"][0] == 147


def test_form_register_classifies_the_baseline_forms():
    tid = _tender()
    report = fr.apply(tid)
    with session_scope() as s:
        reg = {(r["form"].code, r["form"].page_start): r for r in fr.register(s, tid)}
        forms = {(f.code, f.page_start): f for f in s.query(Form).filter_by(tender_id=tid).all()}
    for code, title, a, b, want in BASELINE:
        assert reg[(code, a)]["cls"] == want, (code, reg[(code, a)]["cls"], reg[(code, a)]["why"])
    assert reg[("FIN-3.2#2", 51)]["cls"] == "duplicate"
    # what reaches the draft: every Section IV bidder form exactly once, nothing else
    active = [f for f in forms.values() if f.status == "active"]
    keys = [fr.canonical(f.code, f.title, None) for f in active if not fr.SECURITY_FORM.search(f.title)]
    assert len(keys) == len(set(keys)), keys
    assert forms[("epf_common_fund_investment_record_insurance", 70)].status == "excluded"
    assert "not found on tender page 70" in forms[("epf_common_fund_investment_record_insurance", 70)].status_reason
    assert forms[("FORMOFTENDER-SECURINGDECLARATION", 74)].status == "excluded"
    assert forms[("QUALIFICATIONFORM", 33)].status == "reference"
    assert forms[("PERFORMANCE-SECURITY", 154)].status == "excluded"
    assert set(report) >= {"bidder_form", "evaluation_table", "not_in_tender", "alternative", "post_award", "duplicate", "instrument"}
    # idempotent and reversible: a second pass changes nothing; a hand decision is never overridden
    with session_scope() as s:
        f = s.query(Form).filter_by(tender_id=tid, code="SD1").one()
        f.status, f.status_reason = "excluded", "Set aside by the customer"
    assert fr.apply(tid) == report
    with session_scope() as s:
        assert s.query(Form).filter_by(tender_id=tid, code="SD1").one().status == "excluded"


def test_templates_are_found_on_space_stripped_pages():
    pages = [(1, i + 1, t) for i, t in enumerate(PAGES)]
    found = {t["family"]: te.locate(t, pages, None) for t in TEMPLATES}
    assert found["PER-1"] == (1, 42) and found["PER-2"] == (1, 43) and found["EQU"] == (1, 41)
    assert found["FIN-3.3"] == (1, 52) and found["CODE OF ETHICS"] == (1, 69) and found["FORM OF TENDER"] == (1, 58)
    assert all(found.values()), [k for k, v in found.items() if not v]


def test_required_instances_come_from_the_tender_requirements():
    """Mission 05: PER-1 once, PER-2 × 11 (every role the scoring lists), EQU × 8 (every equipment item) — from the
    tender's own requirements, with no AI criteria at all."""
    from app import instances
    from app.models import Job
    org = _own_org()
    with session_scope() as s:
        co = Company(org_id=org, name="Instance Benchmark Builders Ltd")
        s.add(co)
        t = Tender(org_id=org, title="Nyamache instances benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="7" * 64, pages=PAGES,
                       page_count=len(PAGES), status="extracted"))
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
    applied = te.apply_templates(tid)
    assert not applied["not_found"] and len(applied["applied"]) == 17
    assert set(fr.apply(tid)) == {"bidder_form"}
    instances.compile_instances(jid)
    with session_scope() as s:
        active = [f for f in s.query(Form).filter_by(tender_id=tid, status="active").all() if f.job_id in (None, jid)]
        per2 = [f for f in active if f.code.split("#")[0] == "PER-2"]
        equ = [f for f in active if f.code.split("#")[0] == "EQU"]
        assert len([f for f in active if f.code == "PER-1"]) == 1
        assert len(per2) == 11 and len(equ) == 8
        assert {f.instance_label for f in equ} >= {"Tower cranes", "Dumper trucks", "Hoisting machines"}
        assert any(f.instance_key == "key_personnel:biomedical_engineer" for f in per2)


def test_draft_plan_answers_every_requirement_and_separates_customer_work_from_studio_gaps():
    """Mission 03: every requirement has a planned output; Studio's own gaps are counted apart from the customer's."""
    from fastapi.testclient import TestClient
    from app import auth, draft_plan, instances
    from app.main import app
    from app.models import Job, Membership, User
    email, pw = "planner@nyamache.example", "nyamache-planner-pw"
    if not auth.authenticate(email, pw):
        auth.create_owner(email, pw, "Planner", "Planner Office")
    c = TestClient(app)
    assert c.post("/login", data={"email": email, "password": pw}, follow_redirects=False).status_code == 303
    with session_scope() as s:
        org = s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == email).one().org_id
        co = Company(org_id=org, name="Plan Benchmark Builders Ltd")
        s.add(co)
        t = Tender(org_id=org, title="Nyamache plan benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="6" * 64, pages=PAGES,
                       page_count=len(PAGES), status="extracted"))
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
    te.apply_templates(tid)
    fr.apply(tid)
    instances.compile_instances(jid)
    p = draft_plan.plan(jid, org)
    assert p["measures"]["requirements"] == 42 and p["measures"]["coverage"] == 100.0
    items = {i["label"]: i for i in p["items"]}
    assert [o["title"] for o in items["MR08"]["outputs"]] == ["Form of Tender"]
    assert items["MR03"]["state"] == "blocked"  # security amount and validity contradict themselves
    assert any(o["kind"] == "rule" and o["state"] == "blocked" for o in items["MR13"]["outputs"])  # handwritten BoQ
    assert [o["state"] for o in items["Personnel · Architect"]["outputs"]][0] != "system"  # the tender's own PER-2 is the first role
    assert all(o["state"] == "system" for o in items["Technical 3"]["outputs"])  # technical proposal not drafted: Studio's gap
    assert p["counts"]["system"] == 4 and p["counts"]["customer"] > 50
    extra = items.get("Tender forms")
    assert extra and [o["title"].split(" — ")[0] for o in extra["outputs"]] == ["Declaration and Commitment to the Code of Ethics"]
    page = c.get(f"/jobs/{jid}/plan").text
    assert "What the draft will contain" in page and "Studio gap" in page and "Needs you" in page
    assert c.get(f"/jobs/{jid}/plan.json").json()["measures"]["coverage"] == 100.0


def test_a_validated_template_and_the_copy_it_superseded_never_set_each_other_aside():
    """Real-world qualification A1 (Nyamache live, 25 production gaps): the template engine superseded the AI's copy, the
    form register then kept that superseded copy and set the template aside - no PER-1, EQU, ELI-1.1, CON-2, EXP-4.2(a),
    CBQ or Form of Tender was left active. A PER-1 sharing page 42 with PER-2 was also 'superseded' by PER-2. And a
    generic 'Contractors equipment' criterion hid the eight items the scoring lists."""
    from app import instances
    from app.form_register import canonical
    from app.models import Criterion, Job
    org = _own_org()
    with session_scope() as s:
        co = Company(org_id=org, name="Cycle Benchmark Builders Ltd")
        t = Tender(org_id=org, title="Nyamache cycle benchmark", reference="2682756-2026/2027", version=1, status="analysed")
        s.add_all([co, t])
        s.flush()
        d = Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="5" * 64, pages=PAGES,
                     page_count=len(PAGES), status="extracted")
        s.add(d)
        s.flush()
        live = [("FORMEQU", "FORMEQU: EQUIPMENT", 40, 41), ("FORMPER-1", "Contractor's Representative and Key Personnel Schedule", 42, 42),
                ("FORMPER-2", "Resume and Declaration-Contractor's Representative and Key Personnel", 43, 44),
                ("FORMELI-1.1", "Tenderer Information Form", 45, 45),
                ("FORMCON-2#2", "Historical Contract Non-Performance, Pending Litigation and Litigation History", 47, 48),
                ("FORMEXP-4.2(a)", "Specific Construction and Contract Management Experience", 54, 55),
                ("FORMOFTENDER", "FORM OF TENDER (Amended and issued pursuant to PPRA CIRCULAR No. 02/2022)", 58, 60),
                ("tenderers_eligibility_confidential", "TENDERER'S ELIGIBILITY-CONFIDENTIAL BUSINESS QUESTIONNAIRE", 62, 65)]
        for code, title, a, b in live:
            fm = Form(tender_id=t.id, code=code, title=title, document_id=d.id, page_start=a, page_end=b, status="active")
            s.add(fm)
            s.flush()
            for i in range(30):  # the AI's copies carry many fields: 'most fields' must not beat a validated template
                s.add(Field(form_id=fm.id, order=i, field_key=f"{code}/f{i}", label=f"Field {i}", field_type="text", source_class="company"))
        s.add(Criterion(tender_id=t.id, category="equipment", subject="Contractors equipment", requirement="Contractors equipment", rule={}))
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
    for _ in range(2):  # and stays so on every refresh
        te.apply_templates(tid)
        fr.apply(tid)
    instances.compile_instances(jid)
    with session_scope() as s:
        act = {}
        for f in s.query(Form).filter(Form.tender_id == tid, Form.job_id.is_(None), Form.status == "active"):
            act.setdefault(canonical(f.code or "", f.title or "", f.template_family or f.family), []).append(f)
        for fam in ("PER-1", "PER-2", "EQU", "ELI-1.1", "CON-2", "EXP-4.2(a)", "CBQ", "FORM OF TENDER"):
            assert len(act.get(fam) or []) == 1, (fam, [(f.code, f.status_reason) for f in act.get(fam) or []])
            assert act[fam][0].template_family, fam                                       # the validated template is the one used
        equ = [f for f in s.query(Form).filter_by(tender_id=tid, status="active") if f.code.split("#")[0] == "EQU" and f.job_id in (None, jid)]
        assert len(equ) == 8 and "Metal scaffolding" in {f.instance_label for f in equ}
