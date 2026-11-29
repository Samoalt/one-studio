"""End-to-end test of the knowledge core (Forms Lab pipeline) inside ONE STUDIO, with the mock model.

Run: LLM_PROVIDER=mock pytest -q
"""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.setdefault("LLM_PROVIDER", "mock")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ.setdefault("STORAGE_DIR", f"{_tmp}/storage")

from fastapi.testclient import TestClient  # noqa: E402

from app.db import init_db, session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Answer, Field, Form, Job, Question, Response, Tender  # noqa: E402
from app.worker import run_pending  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
init_db()
client = TestClient(app)
# ONE STUDIO: every page needs a signed-in member of an organisation
from app import auth  # noqa: E402

TEST_EMAIL, TEST_PASSWORD = "owner@test.example", "correct-horse-battery"
if not auth.users_exist():
    auth.create_owner(TEST_EMAIL, TEST_PASSWORD, "Test Owner", "Test Organisation")
assert client.post("/login", data={"email": TEST_EMAIL, "password": TEST_PASSWORD}, follow_redirects=False).status_code == 303


def _answers(job_id):
    with session_scope() as s:
        return {f.field_key: a for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all()}


def _questions(job_id, stage=None):
    with session_scope() as s:
        q = s.query(Question).filter_by(job_id=job_id)
        if stage:
            q = q.filter_by(stage=stage)
        return {x.question_key: x for x in q.all()}


def test_full_flow():
    # Company Master
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "company_profile.txt"), "rb") as f1, open(os.path.join(FIX, "cr12.txt"), "rb") as f2:
        client.post(f"/companies/{cid}/documents", files=[("files", ("profile.txt", f1.read(), "text/plain")),
                                                          ("files", ("cr12.txt", f2.read(), "text/plain"))])
    run_pending()
    page = client.get(f"/companies/{cid}/master?tab=person").text
    assert "Pavicon Construction Limited" in page and "Peter Otieno" in page
    from app.models import CompanyFact

    with session_scope() as s:  # entity matching: one company entity, spelling variants are not conflicts
        cf = s.query(CompanyFact).filter_by(company_id=cid, entity_type="company").all()
        assert len({f.entity_name for f in cf}) == 1
        assert not [f for f in cf if f.attribute == "legal_name" and f.review_status == "conflicting"]

    # Tender Master + Form Master
    r = client.post("/tenders", data={"title": ""}, follow_redirects=False)
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        client.post(f"/tenders/{tid}/documents", files=[("files", ("tender.txt", f.read(), "text/plain"))])
    client.post(f"/tenders/{tid}/analyse")
    run_pending()
    with session_scope() as s:
        allf = s.query(Form).filter_by(tender_id=tid).all()
        forms = {f.code: f for f in allf if f.status == "active"}
        status = {(f.code, f.status) for f in allf}
        # Only applicable bidder forms are active; everything else has a documented status and reason
        # the CBQ is replaced by its validated template at analysis; its other copy (TEBQ) is superseded with it
        assert set(forms) == {"ELI-1.1", "CI-1", "KP-1", "JV-1", "TSD", "FOT", "CBQ", "QF", "CV-2", "CON-2", "FS-1", "EQU"}, set(forms)
        assert forms["CBQ"].template_family == "CBQ"
        assert forms["JV-1"].applicability == "if_joint_venture"
        assert forms["TSD"].applicability == "if_security_declaration"
        assert any(c.startswith("ELI-1.1#") and st == "duplicate" for c, st in status)  # appendix copy de-duplicated
        assert any(c.startswith("ELI-1.1") and st == "reference" for c, st in status)  # checklist reference
        assert ("TAXCERT", "routed") in status and ("TS-1", "routed") in status
        assert ("FORMNO.5", "deferred") in status and ("FORMNO.1", "excluded") in status
        assert not [f for f in allf if "BOQ" in f.code]  # BoQ section never searched for forms
        assert all(f.status_reason for f in allf)
        assert all(not f.fields for f in allf if f.status != "active" and "template" not in (f.status_reason or ""))  # only active forms are transcribed
        from app.models import TenderFact

        eq = s.query(TenderFact).filter_by(tender_id=tid, key="equipment_requirements").one()
        assert "Excavator" in eq.value and "Fire" not in eq.value  # specification/BoQ pages never feed requirements
        sections = {r["section_type"] for r in s.get(Tender, tid).sections}
        assert {"front_matter", "qualification", "tender_forms", "boq", "contract_forms"} <= sections
        classes = {f.source_class for f in s.query(Field).all()}
        assert {"company", "tender", "decision", "authorisation", "derived"} <= classes
    assert "KJD/CG/T/017/2026" in client.get(f"/tenders/{tid}").text
    with session_scope() as s:
        per = s.query(Form).filter_by(tender_id=tid, code="KP-1").one()
        kinds = [b["type"] for b in per.blocks]
        assert kinds[0] == "text" and "table" in kinds
        table = next(b for b in per.blocks if b["type"] == "table")
        assert table["rows"][0][0] == "Project Manager" and "0:1" in table["cells"]
        cell_fields = [f for f in per.fields if f.cell]
        assert len(cell_fields) == 4 and all(f.source_class == "decision" for f in cell_fields)

    # Stage A
    r = client.post("/jobs", data={"company_id": cid, "tender_id": tid}, follow_redirects=False)
    jid = int(r.headers["location"].rsplit("/", 1)[1])
    qa = _questions(jid, "A")
    assert {"preparation_mandate", "bidder_structure", "eligibility_confirmed", "site_visit"} <= set(qa)
    assert qa["bidder_structure"].suggested is None  # never infer intent
    client.post(f"/jobs/{jid}/answers", data={
        f"q_{qa['preparation_mandate'].id}": "forms_compliance",
        f"q_{qa['bidder_structure'].id}": "sole",
        f"q_{qa['eligibility_confirmed'].id}": "yes",
        f"q_{qa['site_visit'].id}": "yes",
    })
    run_pending()

    # Title mismatch: the 'Equipment' form held the foreign-tenderer table; it is re-transcribed before preparation
    with session_scope() as s:
        equ = s.query(Form).filter_by(tender_id=tid, code="EQU").one()
        assert equ.discovery_status == "retranscribed"
        assert any(f.decision_key == "equipment_commitment" for f in equ.fields)

    # Refinement (2.1.1): fixes the model's classification mistakes without re-analysing the tender
    with session_scope() as s:
        allf = s.query(Form).filter_by(tender_id=tid).all()
        st = {f.code: (f.status, f.applicability) for f in allf if not f.template_family}
        tpl = {f.template_family: f for f in allf if f.template_family}
        # 2.3: the questionnaire is located by content and replaced by the validated template
        assert "CBQ" in tpl and tpl["CBQ"].status == "active"
        ai_cbq = next(f for f in allf if f.code == "CBQ" and not f.template_family)
        assert ai_cbq.status == "duplicate" and "template" in ai_cbq.status_reason
        assert st["TEBQ"][0] == "duplicate"  # same questionnaire under another name
        assert st["QF"][0] == "excluded"  # checklist with nothing for the bidder to fill

    # Initial preparation results
    a = _answers(jid)
    assert "TEBQ/company_legal_name" not in a  # duplicates are never prepared
    assert a["CBQ/tenderer_name"].status == "populated"
    assert a["CBQ/sp_name"].status == "not_applicable" and "sole proprietor" in a["CBQ/sp_name"].reason
    assert a["CBQ/partners"].status == "not_applicable"
    assert a["FOT/date"].status == "reserved_for_signature"  # zero-width 'Date:' is the signing date
    assert a["FOT/page"].status == "not_applicable"
    assert a["FOT/tender_price_3"].status == "not_applicable"  # foreign currency in a KES tender
    assert a["FOT/lots"].status == "not_applicable"  # single-lot tender
    assert a["ELI-1.1/tender_reference"].status == "populated"
    assert a["ELI-1.1/tender_reference"].value == "KJD/CG/T/017/2026"
    assert a["ELI-1.1/company_legal_name"].value == "Pavicon Construction Limited"
    assert a["ELI-1.1/company_legal_name"].source_refs[0].startswith("fact:")
    assert a["ELI-1.1/signature"].status == "reserved_for_signature"
    assert a["JV-1/jv_partner"].status == "not_applicable"  # sole bidder: JV form excluded
    assert a["CI-1/conflict_of_interest"].status == "awaiting_decision"
    assert a["KP-1/validity"].status == "populated" and "April 2027" in a["KP-1/validity"].value  # 15 Dec 2026 + 120 days
    # Evidence first: a value missing from the facts is found in the original documents, quote-verified
    assert a["ELI-1.1/company_bankers"].status == "populated" and "KCB Bank" in a["ELI-1.1/company_bankers"].value
    assert a["ELI-1.1/company_bankers"].source_refs[0].startswith(("doc:", "fact:"))  # 2.5: recovered facts join the Company Master
    # A company-data field the model mislabelled as a decision is resolved from evidence, never asked
    assert a["ELI-1.1/custom_fin"].status == "missing_evidence"

    # Stage B questions: consolidated, structured, with evidence-based suggestions
    with session_scope() as s:
        assert s.get(Job, jid).stage == "B"
    qb = _questions(jid, "B")
    assert "conflict_of_interest" in qb and qb["conflict_of_interest"].suggested is None
    assert qb["key_personnel:project_manager"].suggested == "Peter Otieno"
    assert "key_personnel:safety_officer" in qb and qb["key_personnel:safety_officer"].suggested is None
    assert qb["authorised_representative"].suggested == "Jane Wanjiku"
    assert "Excavator" in (qb["equipment_commitment"].help_text or "")
    assert "jv_partner" not in qb  # condition: only for joint ventures
    qc = _questions(jid, "C")
    assert "tender_security_route" not in qb and qc["tender_security_route"].decision_authority == "explicit_authorisation"
    # Question validation and consolidation
    customs = [k for k in qb if k.startswith("custom:")]
    assert customs == ["custom:location_of_site_office_in_kajiado"], customs  # same wording in two forms = one question
    with session_scope() as s:
        from app.models import QuestionDependency

        assert s.query(QuestionDependency).filter_by(question_id=qb[customs[0]].id).count() == 2
    a = _answers(jid)
    assert a["KP-1/custom_guarantor"].status == "out_of_scope"  # guarantor detail never asked
    assert not any("guarantor" in k or "fin" == k[-3:] for k in qb)

    # Answer Stage B; only dependent fields re-run
    answers = {
        f"q_{qb['conflict_of_interest'].id}": "no", f"q_{qb['debarment'].id}": "no",
        f"q_{qb['authorised_representative'].id}": "Jane Wanjiku",
        f"q_{qb['key_personnel:project_manager'].id}": "Peter Otieno",
        f"q_{qb['key_personnel:site_engineer'].id}": "Amina Hassan",
        f"q_{qb['key_personnel:safety_officer'].id}": "__other__",
        f"q_{qb['key_personnel:safety_officer'].id}_other": "Grace Muthoni",
        f"q_{qb['equipment_commitment'].id}": "Excavator 2; Concrete mixer 2; Tipper truck 3 owned + 1 hired",
        f"q_{qc['tender_security_route'].id}": "autobonds",
        f"q_{qc['tender_security_reference'].id}": "AB-PENDING",
        f"q_{qb['litigation'].id}": "No",
        f"q_{qb['non_performance'].id}": "none",
        f"q_{qb['custom:location_of_site_office_in_kajiado'].id}": "Kajiado town, Plot 12",
        f"q_{qb['tender_price'].id}": "KES 352,240,115.50",
    }
    client.post(f"/jobs/{jid}/answers", data=answers)
    run_pending()
    a = _answers(jid)
    assert a["CI-1/conflict_of_interest"].status == "populated" and a["CI-1/conflict_of_interest"].value == "No"
    assert a["ELI-1.1/authorised_representative"].value == "Jane Wanjiku"
    assert a["CI-1/capacity"].value == "Managing Director"  # signatory capacity from confirmed representative
    assert a["KP-1/key_personnel_project_manager"].value == "Peter Otieno"  # table cell: Name
    assert a["KP-1/key_personnel_site_engineer"].value == "Amina Hassan"
    years = a["KP-1/key_personnel_project_manager_2"]  # table cell: Years of experience (rendered from person facts)
    assert years.status == "populated" and years.value == "12"
    # A CV field about the person is never filled with the person's name
    assert a["CV-2/key_personnel_project_manager"].value == "Peter Otieno"
    assert a["CV-2/key_personnel_project_manager_2"].value == "Project Manager"  # Position -> role, not name
    assert a["CV-2/key_personnel_project_manager_3"].value != "Peter Otieno"  # Date of birth
    assert a["FOT/tender_price"].value == "KES 352,240,115.50"
    # 2.2 entity binding: each attribute of the selected representative from the person record, never the name
    assert a["ELI-1.1/authorised_representative_3"].value == "+254 722 000111"
    assert a["ELI-1.1/authorised_representative_4"].value == "jane@pavicon.example"
    assert a["ELI-1.1/authorised_representative_2"].status == "missing_evidence"  # address not on record: flagged alone
    # Form Reasoner: mutually exclusive litigation statements -> exactly one selected
    # 2.6: CON-2 is a validated template — the litigation alternatives follow the customer's explicit answer
    assert a["CON-2/pending"].value == "none" and a["CON-2/history"].value == "none"
    assert a["CON-2/pending_details"].value == [{"_none": "None declared"}]
    assert a["CON-2/since_year"].value and a["CON-2/since_year"].status in ("populated", "proposed")
    # Financial history limited to the years the tender requires
    assert a["FS-1/financial_period_turnover"].status == "populated"
    assert a["FS-1/financial_period_turnover_2"].status == "not_applicable" and "3 years" in a["FS-1/financial_period_turnover_2"].reason
    assert a["FOT/tender_price_2"].value.startswith("Kenya Shillings Three hundred and fifty-two million")
    assert any(r.startswith("response:") for r in a["KP-1/key_personnel_project_manager"].source_refs)

    with session_scope() as s:
        assert s.get(Job, jid).stage == "C"
        assert s.query(Response).filter_by(job_id=jid).count() == 17  # price_boq hidden: mandate is forms only
    a = _answers(jid)
    assert a["CI-1/custom_site_office"].value == "Kajiado town, Plot 12"  # one answer fills both forms
    assert a["TSD/signature"].status == "not_applicable"  # security via AutoBonds: declaration form drops out

    # Readiness: two separate measures
    api = client.get(f"/api/jobs/{jid}").json()
    rd = api["readiness"]
    assert rd["completeness"] > 60
    assert rd["eligible"] is False and any("signature" in b for b in rd["blockers"])

    # Customer edit is preserved across follow-up passes
    eid = a["ELI-1.1/company_registration_number"].id
    client.post(f"/jobs/{jid}/answers/{eid}/edit", data={"value": "PVT-2012-001234 (verified)"})
    client.post(f"/jobs/{jid}/answers", data={f"q_{_questions(jid,'A')['bidder_structure'].id}": "joint_venture"})
    run_pending()
    a = _answers(jid)
    assert a["ELI-1.1/company_registration_number"].value == "PVT-2012-001234 (verified)"
    assert a["JV-1/jv_partner"].status == "awaiting_decision"  # JV form now applies; new targeted question
    assert a["ELI-1.1/bidder_structure"].status != "not_applicable"  # JV member line re-opened after the switch
    assert "jv_partner" in _questions(jid, "B")

    # Exports: the DOCX is rebuilt from the verbatim transcription with answers in their slots
    d = client.get(f"/jobs/{jid}/forms.docx")
    assert d.status_code == 200 and d.content[:2] == b"PK"
    import io

    import docx as _docx

    dd = _docx.Document(io.BytesIO(d.content))
    body = "\n".join(p.text for p in dd.paragraphs)
    assert "[MISSING" not in body and "AWAITING" not in body and "Tender document pages" not in body  # clean copy
    assert "Pavicon Construction Limited" in body.split("Form of Tender")[0]  # letterhead above the Form of Tender
    assert "N/A" in body
    landscape = [s_ for s_ in dd.sections if s_.page_width > s_.page_height]
    rv = client.get(f"/jobs/{jid}/forms-review.docx")
    rbody = "\n".join(p.text for p in _docx.Document(io.BytesIO(rv.content)).paragraphs)
    assert "MISSING" in rbody and "REVIEW COPY" in rbody
    cells = [c.text for t in dd.tables for r in t.rows for c in r.cells]
    assert "declare that we have no conflict of interest in this procurement" in body  # verbatim declaration kept
    assert "No alterations to its format shall be permitted." in body
    assert "Peter Otieno" in cells and "Project Manager" in cells  # fixed cell + answered blank cell
    assert any("Kitui Market" in c for c in cells)  # repeating table rows from Company Master

    # Validated accuracy: reviewer verdicts imported from the register
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(client.get(f"/jobs/{jid}/register.xlsx").content))
    ws = wb["Field coverage register"]
    head = [c.value for c in ws[1]]
    fi, si, vi = head.index("Field ID"), head.index("Status"), len(head) - 1
    for row in ws.iter_rows(min_row=2):
        if row[si].value in ("populated", "approved"):
            row[vi].value = "incorrect" if row[fi].value == "ELI-1.1/tender_reference" else "correct"
    buf = io.BytesIO()
    wb.save(buf)
    client.post(f"/jobs/{jid}/verdicts", files={"file": ("r.xlsx", buf.getvalue(), "application/octet-stream")})
    acc = client.get(f"/api/jobs/{jid}").json()["readiness"]["accuracy"]
    eli = next(d for d in acc["forms"] if d["code"] == "ELI-1.1")
    assert eli["benchmark"] and eli["incorrect"] == 1 and not eli["passed"]
    assert next(d for d in acc["forms"] if d["code"] == "CI-1")["passed"]
    assert client.get(f"/jobs/{jid}?tab=accuracy").status_code == 200
    x = client.get(f"/jobs/{jid}/register.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    for tab in ("prepare", "register", "blockers", "usage"):
        assert client.get(f"/jobs/{jid}?tab={tab}").status_code == 200


def test_budget_hard_stop():
    from app import llm

    with session_scope() as s:
        job = s.query(Job).first()
        job.spent_usd, job.spend_limit_usd = 5.0, 5.0
        jid = job.id
    try:
        llm.call(name="x", version="1", system="", user="", schema={}, mock=lambda u: {}, job_id=jid)
        raise AssertionError("expected BudgetExceeded")
    except llm.BudgetExceeded:
        pass


def test_quote_verification():
    from app.extraction import verify_excerpt

    pages = {(1, 2): "Registered office:\n  Mombasa   Road,\nNairobi. Directors: Jane Wanjiku"}
    assert verify_excerpt(pages, 1, 2, "Mombasa Road, Nairobi")
    assert verify_excerpt(pages, 1, 2, "Registered office: ... Jane Wanjiku")
    assert not verify_excerpt(pages, 1, 2, "Thika Road")  # not on the page
    assert not verify_excerpt(pages, 1, 3, "Mombasa Road")  # wrong page
    assert not verify_excerpt(pages, 1, 2, "")


def test_fabricated_fact_rejected(monkeypatch):
    from app import extraction

    real = extraction._mock_company

    def with_fabrication(user):
        out = real(user)
        out["facts"].append(dict(entity_type="company", entity_name="X", attribute="kra_pin", value="P999",
                                 value_type="text", unit=None, document_id=out["facts"][0]["document_id"], page=1,
                                 excerpt="KRA PIN: P999999999Z", effective_date=None))
        return out

    monkeypatch.setattr(extraction, "_mock_company", with_fabrication)
    r = client.post("/companies", data={"name": "Fabrication test"}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "company_profile.txt"), "rb") as f:
        client.post(f"/companies/{cid}/documents", files=[("files", ("p.txt", f.read(), "text/plain"))])
    run_pending()
    from app.models import CompanyFact, Task

    with session_scope() as s:
        vals = [f.value for f in s.query(CompanyFact).filter_by(company_id=cid).all()]
        assert "P999" not in vals and "P051234567X" in vals
        assert all(f.verified_quote for f in s.query(CompanyFact).filter_by(company_id=cid).all())
        t = s.query(Task).filter_by(kind="ingest_company").order_by(Task.id.desc()).first()
        assert "'rejected_unverified': 1" in t.progress


def test_amount_in_words():
    from app.preparation import amount_in_words

    assert amount_in_words("KES 2,000,000") == "Kenya Shillings Two million only"
    assert amount_in_words("Kshs 352,240,115.50") == ("Kenya Shillings Three hundred and fifty-two million, two hundred and forty "
                                                     "thousand, one hundred and fifteen and fifty cents only")


def test_rerun_keeps_answers_and_applies_rules():
    from app.models import Task

    with session_scope() as s:
        job = s.query(Job).order_by(Job.id).first()
        job.spent_usd, job.spend_limit_usd = 0.0, 10.0  # undo the budget test
        jid = job.id
        before = s.query(Response).filter_by(job_id=jid).count()
    assert client.post(f"/jobs/{jid}/rerun").status_code == 200
    run_pending()
    with session_scope() as s:
        t = s.query(Task).filter_by(job_id=jid, kind="prepare_rerun").one()
        assert t.status == "completed", t.error
        assert s.query(Response).filter_by(job_id=jid).count() == before  # answers untouched
    a = _answers(jid)
    assert a["ELI-1.1/company_registration_number"].value == "PVT-2012-001234 (verified)"  # edit kept
    assert a["CI-1/conflict_of_interest"].value == "No"


def test_examiner_rules():
    from app.form_agent import examine_value, exclusive_conflicts

    names = {"Joel Kanyi Kimani"}
    assert examine_value("Address of representative", "Joel Kanyi Kimani", person_names=names)
    assert examine_value("Name of representative", "Joel Kanyi Kimani", person_names=names) is None
    assert examine_value("E-mail", "Joel Kanyi Kimani")
    assert examine_value("E-mail", "joel@pavicon.co.ke") is None
    assert examine_value("Telephone", "Joel")
    assert examine_value("Telephone", "+254 722 000 111") is None
    assert examine_value("Date of birth", "Alexander Kimani Kanyi")
    assert examine_value("Date of birth", "12 May 1980") is None
    assert examine_value("Shares held (%)", "300")
    assert examine_value("Shares held (%)", "60") is None
    assert examine_value("Year of incorporation", "2011") is None
    assert examine_value("ITT No. and title", "SDHUD/784", multi_tender_key=True)
    assert examine_value("Completion date", "2022") is None and examine_value("Completion date", "Ongoing") is None
    assert examine_value("Names of Director", "Joel Kanyi Kimani", person_names=names) is None
    from app.form_agent import examine_cells

    rows = [{"Name": "Joel Kanyi Kimani", "% Shares owned": "300"}, {"Name": "Ann", "% Shares owned": "40"}]
    probs = examine_cells(["Name", "% Shares owned"], rows, names)
    assert len(probs) == 1 and rows[0]["% Shares owned"] == "" and rows[1]["% Shares owned"] == "40"  # only the bad cell
    pair = [(1, "No pending litigation", "No"), (2, "Pending litigation", "No")]
    assert exclusive_conflicts(pair) == {1, 2}
    assert not exclusive_conflicts([(1, "No pending litigation", "Selected"), (2, "Pending litigation", "N/A")])


def test_reasoner_limits():
    from types import SimpleNamespace

    from app import form_agent

    f_sig = SimpleNamespace(id=1, field_key="F/date", label="Date", field_type="text", source_class="authorisation", decision_key=None)
    f_tel = SimpleNamespace(id=2, field_key="F/tel", label="Telephone of representative", field_type="text",
                            source_class="decision", decision_key="authorised_representative")
    f_price = SimpleNamespace(id=3, field_key="F/price", label="Amount in figures", field_type="text",
                              source_class="decision", decision_key="tender_price")
    form = SimpleNamespace(code="F", title="Form", blocks=[])
    job = SimpleNamespace(id=None)
    orig = form_agent.llm.call
    form_agent.llm.call = lambda **k: {"fields": [
        dict(key="date", action="clear", value=None, sources=[], reason="x"),
        dict(key="tel", action="set", value="0721 000 000", sources=["F9"], reason="company phone"),
        dict(key="price", action="clear", value=None, sources=[], reason="x")]}
    try:
        out = form_agent.reason_form(job, form, [f_sig, f_tel, f_price],
                                     {1: {"status": "reserved_for_signature"}, 2: {"status": "missing_evidence"},
                                      3: {"status": "awaiting_decision"}},
                                     "[F9] company | X | telephone = 0721 000 000\n[F5] person | Joel | email = j@x.co", "", {"Joel"},
                                     None, person_fact_ids={"5"})
    finally:
        form_agent.llm.call = orig
    assert out == {}  # signing date untouched, company phone not given to the person, pending decision left open
