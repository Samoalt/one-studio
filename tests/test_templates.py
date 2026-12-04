"""Forms Lab 2.3–2.4: template library, records, declarations, criteria, proposals and the Knowledge Inspector."""
import io
import os

from tests.test_pipeline import FIX, _answers, _questions, client  # shared app, DB and helpers
from app.db import session_scope
from app.models import Form, Job
from app.worker import run_pending


def _new(kind, name, files):
    r = client.post(f"/{kind}", data={"name": name, "title": name}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    up = [("files", (fn, open(os.path.join(FIX, fn), "rb").read(), "text/plain")) for fn in files]
    client.post(f"/{kind}/{oid}/documents", files=up)
    return oid


def test_template_flow():
    cid = _new("companies", "", ["company_sbd.txt"])
    run_pending()
    tid = _new("tenders", "", ["tender_sbd.txt"])
    client.post(f"/tenders/{tid}/analyse")
    run_pending()

    with session_scope() as s:
        forms = s.query(Form).filter_by(tender_id=tid).all()
        tpl = {f.template_family: f for f in forms if f.template_family}
        # Located by content, in the Tendering Forms section (not the checklist reference on page 2)
        assert set(tpl) == {"ELI-1.1", "PER-1", "PER-2", "FIN-3.1", "FIN-3.2", "EXP-4.2(a)", "CBQ", "FORM OF TENDER", "CITD",
                            "SD1", "SD2", "CODE OF ETHICS", "FIN-3.3", "EQU", "FIN-3.4", "CON-2"}
        assert tpl["FIN-3.4"].page_start == 18  # FIN-3.3 never takes the FIN-3.4 page (run 9-11)
        assert tpl["FIN-3.3"].page_start == 16  # the real form, not the mislabelled heading on the turnover page
        assert tpl["ELI-1.1"].page_start == 4
        assert tpl["FORM OF TENDER"].page_start == 3  # not the tender-securing declaration on page 12
        assert tpl["FIN-3.2"].page_start == 8
        fin33 = [f for f in forms if f.code.startswith("FIN-3.3") and not f.template_family and f.page_start == 8]
        assert all(f.status in ("duplicate", "excluded") for f in fin33)  # the discovery label on the turnover page is superseded
        assert all(f.status == "active" for f in tpl.values())

    r = client.post("/jobs", data={"company_id": cid, "tender_id": tid}, follow_redirects=False)
    jid = int(r.headers["location"].rsplit("/", 1)[1])
    qa = _questions(jid, "A")
    client.post(f"/jobs/{jid}/answers", data={
        f"q_{qa['preparation_mandate'].id}": "complete", f"q_{qa['bidder_structure'].id}": "sole",
        f"q_{qa["eligibility_confirmed"].id}": "yes", f"q_{qa["price_boq"].id}": "own"})
    run_pending()
    a = _answers(jid)

    # Deterministic company binding
    assert a["ELI-1.1/year_incorporated"].value == "2011"
    assert a["ELI-1.1/country"].value == "Kenya"
    assert a["ELI-1.1/jv_members"].status == "not_applicable"
    # 2.4 propose, then confirm: the signatory is proposed (a director), signatures stay reserved
    assert a["FORM OF TENDER/signatory_name"].status == "proposed" and a["FORM OF TENDER/signatory_name"].value == "Joel Kanyi Kimani"
    assert "proposal:authorised_representative" in a["FORM OF TENDER/signatory_name"].source_refs
    assert a["FORM OF TENDER/signature"].status == "reserved_for_signature"
    # The team is proposed against the tender's personnel criteria, before any question is answered
    team = {r["Title of position"]: r for r in a["PER-1/team"].value}
    assert a["PER-1/team"].status == "proposed"
    assert team["Project Manager"]["Name of candidate"] == "Alexander Kimani Kanyi"
    assert team["Site Agent"]["Name of candidate"] == "Grace Wambui"  # one person per role
    assert team["Site Agent"]["Time commitment for this position"] == "Full time"  # proposed commitment
    # Similar projects proposed by criteria (min KES 1bn, 2 contracts, last 10 years), with the similarity described
    rows = a["EXP-4.2(a)/similar"].value
    assert a["EXP-4.2(a)/similar"].status == "proposed" and len(rows) == 2
    assert [r["Contract Identification"] for r in rows] == ["Kiambu Road Apartments", "Dennis Pritt Road Apartments"]
    assert "minimum KES 1,000,000,000 — met" in rows[0]["Description of the similarity in accordance with Sub-Factor 4.2(a) of Section III"]
    assert rows[0]["If member in a JV or sub-contractor, participation in total contract amount"] == "Not applicable (prime contractor)"
    # Legal declarations are never proposed
    assert a["CITD/disclosure"].status == "awaiting_decision" and a["SD1/not_debarred"].status == "awaiting_decision"
    # Company particulars proposed from the records when no document states them
    assert a["CBQ/stock_exchange"].status == "proposed" and a["CBQ/stock_exchange"].value == "No"
    assert a["CBQ/max_value"].value == "KES 2,303,872,945.70"
    # Inline blanks on the sworn declarations, written into the sentence
    assert a["SD1/po_box"].value == "P.O. Box 2365-01000 Thika" and a["SD1/declarant"].value == "Joel Kanyi Kimani"
    assert a["SD2/pe2"].value == "State Department for Housing and Urban Development"
    # 2.5 Form Instance Compiler: one Equipment form per required item, one attribute per field
    assert a["EQU/item"].value == "Excavator (required: 1)" and a["EQU/manufacturer"].value == "Caterpillar"
    assert a["EQU/source"].value == "Owned" and a["EQU/owner"].status == "not_applicable"  # omitted for owned equipment
    assert a["EQU#concrete_mixer/item"].value == "Concrete mixer (required: 2)"
    assert a["EQU#concrete_mixer/manufacturer"].status == "missing_evidence"  # identified even without evidence
    # ... and one PER-2 per assignment: the Site Agent's CV does not wait for anyone else
    assert a["PER-2#site_agent/name"].value == "Grace Wambui" and a["PER-2#site_agent/name"].status == "proposed"
    assert a["PER-2#site_agent/position"].value == "Site Agent"
    assert a["PER-2/name"].value == "Alexander Kimani Kanyi"  # the tender's own PER-2: the first role (Project Manager)
    # Personnel-to-project relationships from the project records
    exp = a["PER-2/experience"].value
    assert exp and exp[0]["Project"] == "Kiambu Road Apartments" and exp[0]["Role"] == "Project Manager"
    # Coverage at attribute level, evidence requests consolidated by document
    from app.quality import coverage, evidence_requests

    cv = coverage(jid)
    assert cv["form_coverage"]["generated"] >= cv["form_coverage"]["required"]
    assert 0 < cv["preparation"]["pct"] < 100 and cv["evidence_coverage"]["pct"] > 50
    reqs = {r["document"]: r for r in evidence_requests(jid)}
    eqr = reqs["Equipment register with logbooks, or hire / lease agreements"]
    assert any("EQU#concrete_mixer" in x for x in eqr["resolves"]) and eqr["count"] >= 4
    # Financial matrix: latest year first, calculations, limited to 3 required years
    assert a["FIN-3.1/year_1"].value == "2024" and a["FIN-3.1/year_3"].value == "2022"
    assert a["FIN-3.1/total_assets_1"].value == "500,000,000.00"
    assert a["FIN-3.1/working_capital_1"].value == "180,000,000.00" and "calculated" in a["FIN-3.1/working_capital_1"].derivation
    assert a["FIN-3.1/net_worth_2"].value == "260,000,000.00"
    assert a["FIN-3.1/total_assets_4"].status == "not_applicable"
    assert a["FIN-3.1/currency"].value.startswith("Kenya Shillings")
    assert a["FIN-3.1/revenue_1"].value == "337,338,776.00" and a["FIN-3.1/revenue_1"].status == "populated"  # reported revenue
    # Construction turnover (integration I01, canonical financial matrix): reported revenue is never put in FIN-3.2 -
    # not even as a proposal that would print in the draft - until construction turnover is evidenced or confirmed
    assert a["FIN-3.2/average"].value is None and a["FIN-3.2/average"].status == "missing_evidence"
    assert "Reported revenue, not evidenced as construction turnover" in a["FIN-3.2/average"].reason
    assert a["FIN-3.2/amount_1"].value is None and a["FIN-3.2/amount_1"].status == "missing_evidence"
    assert "construction" in a["FIN-3.2/amount_1"].reason
    assert a["FIN-3.2/fx_1"].value == "1.00" and a["FIN-3.2/kes_2"].value is None
    assert a["FIN-3.2/amount_4"].status == "not_applicable"  # beyond the 3 years required
    # 2.4.1 knowledge feedback loop: 2023 current assets/liabilities are only in the statement text. The Form Agent
    # recovers them (quote verified), they join the Company Master as candidates, and working capital is recalculated.
    assert a["FIN-3.1/current_assets_2"].value == "250,000,000.00"  # re-bound from the Company Master, formatted
    wc = a["FIN-3.1/working_capital_2"]
    assert wc.value == "150,000,000.00" and "calculated" in wc.derivation
    assert any(t["step"] == "knowledge_feedback" for t in wc.trace)
    from app.models import CompanyFact

    with session_scope() as s:
        cand = s.query(CompanyFact).filter_by(company_id=cid, method="form_agent_retrieval").all()
        assert {(c.entity_name, c.attribute, c.review_status) for c in cand} >= {("2023", "current_assets", "candidate"),
                                                                                 ("2023", "current_liabilities", "candidate")}
    # Typed addresses: a building from another record than the location is proposed with the reason, not merged silently
    assert a["CBQ/building"].status == "proposed" and "different address record" in a["CBQ/building"].derivation
    # Directors as typed records with ownership calculated from shares
    d = {r["Names of Director"]: r for r in a["CBQ/directors"].value}
    assert d["Joel Kanyi Kimani"]["% Shares owned"] == "60.0" and d["Josephine Njeri Ngugi"]["% Shares owned"] == "40.0"
    assert d["Joel Kanyi Kimani"]["Nationality"] == "Kenyan"

    qb = _questions(jid, "B")
    assert {"key_personnel:project_manager", "key_personnel:site_agent", "experience_projects",
            "independent_determination", "state_owned", "commissions", "authorised_representative",
            "no_corrupt_practice", "code_of_ethics", "financial_resources"} <= set(qb)
    assert qb["experience_projects"].suggested == ["Kiambu Road Apartments", "Dennis Pritt Road Apartments"]  # same as the draft
    assert qb["key_personnel:project_manager"].suggested == "Alexander Kimani Kanyi"
    assert qb["independent_determination"].suggested is None and qb["code_of_ethics"].suggested is None  # never pre-answered
    assert qb["addenda_acknowledged"].suggested is None  # no generic clause suggested

    # Criteria on the Tender Master: from the tender page and from Tender Master facts
    from app.models import Criterion

    with session_scope() as s:
        cats = {(c.category, c.source) for c in s.query(Criterion).filter_by(tender_id=tid).all()}
    assert ("experience", "tender_document") in cats and ("personnel", "tender_master") in cats and ("equipment", "tender_master") in cats

    # Knowledge Inspector: the history of an unresolved field and a proposed one
    from app.inspector import inspect, summary

    with session_scope() as s:
        from app.models import Answer, Field

        aid = s.query(Answer).join(Field, Answer.field_id == Field.id).filter(
            Answer.job_id == jid, Field.field_key == "CBQ/licence").one().id
        avg = s.query(Answer).join(Field, Answer.field_id == Field.id).filter(
            Answer.job_id == jid, Field.field_key == "FIN-3.2/average").one().id
    d = inspect(jid, aid)
    steps = [t["step"] for t in d["steps"]]
    assert steps[:3] == ["field_contract", "company_master", "document_search"] and d["diagnosis"]["code"] == "never_extracted"
    d = inspect(jid, avg)
    assert d["fin"] and all(c["status"] == "verify metric" for c in d["fin"])
    assert client.get(f"/jobs/{jid}/inspect/{aid}").status_code == 200
    assert client.get(f"/jobs/{jid}?tab=inspector").status_code == 200 and summary(jid)["items"]
    assert client.get(f"/jobs/{jid}?tab=scorecard").status_code == 200

    client.post(f"/jobs/{jid}/answers", data={
        f"q_{qb['key_personnel:project_manager'].id}": "Alexander Kimani Kanyi",
        f"q_{qb['key_personnel:site_agent'].id}": "Grace Wambui",
        f"q_{qb['personnel_commitment'].id}": "Full contract duration; Full time",
        f"q_{qb['authorised_representative'].id}": "Joel Kanyi Kimani",
        "q_%d" % qb["experience_projects"].id: ["Kiambu Road Apartments", "Dennis Pritt Road Apartments"],
        f"q_{qb['independent_determination'].id}": "a",
        f"q_{qb['state_owned'].id}": "no",
        f"q_{qb['commissions'].id}": "none",
        f"q_{qb['conflict_of_interest'].id}": "no",
        f"q_{qb['debarment'].id}": "no",
        f"q_{qb['no_corrupt_practice'].id}": "yes",
        f"q_{qb['code_of_ethics'].id}": "yes",
        f"q_{qb['financial_resources'].id}": "Cash at bank: KES 50,000,000; Overdraft facility (KCB): KES 100,000,000",
        f"q_{qb['non_performance'].id}": "none",
        f"q_{qb['litigation'].id}": "no",
        f"q_{qb['current_workload'].id}": "None",
        # UX09: the signatory's residence is the customer's answer - never assumed from the company's office address
        f"q_{qb['signatory_residence'].id}": "Nairobi, Kenya",
    })
    run_pending()
    a = _answers(jid)

    # Explicit declarations: the exact option, from the customer's answer
    assert a["CITD/disclosure"].value == "a"
    assert a["CBQ/coi_1_yn"].value == "No" and a["CBQ/coi_1_details"].value == "None"
    assert a["FORM OF TENDER/eligibility"].value == "affirm" and a["FORM OF TENDER/not_suspended"].value == "affirm"
    assert a["FORM OF TENDER/state_owned"].value == "no"
    # Declaration gates confirmed explicitly
    assert a["SD1/not_debarred"].value == "affirm" and a["SD2/no_corruption"].value == "affirm"
    assert a["CODE OF ETHICS/commitment"].value == "affirm"
    res = a["FIN-3.3/resources"].value
    assert res[1]["Source of financing"] == "Overdraft facility (KCB)" and res[1]["Amount (Kenya Shilling equivalent)"] == "KES 100,000,000"
    # Records built from confirmed decisions + company records: confirmed, no longer proposed
    assert a["PER-1/team"].status == "populated" and a["EXP-4.2(a)/similar"].status == "populated"
    team = {r["Title of position"]: r for r in a["PER-1/team"].value}
    assert team["Project Manager"]["Name of candidate"] == "Alexander Kimani Kanyi"
    assert team["Site Agent"]["Time commitment for this position"] == "Full time"
    rows = a["EXP-4.2(a)/similar"].value
    assert [r["Contract Identification"] for r in rows] == ["Kiambu Road Apartments", "Dennis Pritt Road Apartments"]
    assert rows[0]["Total Contract Amount (Kenya Shilling)"] == "2,303,872,945.70"
    assert rows[0]["Procuring Entity's Name"] == "Meera Construction Company"
    # Signatory particulars now prepared from the confirmed representative
    assert a["FORM OF TENDER/signatory_name"].value == "Joel Kanyi Kimani"
    assert a["FORM OF TENDER/signatory_title"].value == "Director"
    assert a["ELI-1.1/rep_telephone"].value == "+254 721 344 498"
    # PER-2 for the first role, from the person's own record
    assert a["PER-2/name"].value == "Alexander Kimani Kanyi" and a["PER-2/position"].value == "Project Manager"
    assert a["PER-2/email"].value == "kimani.kanyi@gmail.com"

    # Clean copy: explicit ticks on the chosen option only, no markers
    import docx as _docx

    dd = _docx.Document(io.BytesIO(client.get(f"/jobs/{jid}/forms.docx").content))
    body = "\n".join(p.text for p in dd.paragraphs)
    cells = "\n".join(c.text for t in dd.tables for r in t.rows for c in r.cells)
    assert "☒ a) The Tenderer has arrived at the Tender independently" in body
    assert "☐ b) The Tenderer has entered into consultations" in body
    assert "☒ We are not a state-owned enterprise" in body and "☐ We are a state-owned" in body
    assert "None declared" in cells  # commissions: explicit, not an empty table
    assert "===" not in body and "[MISSING" not in body
    # Inline blanks written in place; the residence is proposed from the company's address until confirmed
    assert "I, Joel Kanyi Kimani, of Post Office Box 2365-01000 Thika being a resident of Nairobi in the Republic of Kenya" in body
    assert "PROPOSED" not in body  # proposals print plainly in the clean copy
    assert "Declaration that the bidder is not debarred" not in body  # declaration gates print nothing
    rv = _docx.Document(io.BytesIO(client.get(f"/jobs/{jid}/forms-review.docx").content))
    rbody = "\n".join(p.text for p in rv.paragraphs)
    assert "PROPOSED" in rbody or "proposed" in rbody  # signatory residence etc. flagged until confirmed
    assert "PAVICON (K) LIMITED" in body.split("Form of Tender")[0]  # letterhead above the Form of Tender

    # Acceptance gates
    page = client.get(f"/jobs/{jid}?tab=acceptance")
    assert page.status_code == 200 and "EXP-4.2(a)" in page.text
    client.post(f"/jobs/{jid}/gates", data={"family": "ELI-1.1", "gate": "schema", "status": "passed", "note": "checked vs p51"})
    from app.preparation import acceptance_matrix

    eli = next(g for g in acceptance_matrix(jid) if g["family"] == "ELI-1.1")
    assert eli["template"] and eli["schema"]["status"] == "passed"

    # Re-run with the latest rules: customer decisions kept, nothing verified silently lost, history recorded
    before = {k: (v.status, v.value) for k, v in _answers(jid).items()}
    client.post(f"/jobs/{jid}/rerun")
    run_pending()
    after = _answers(jid)
    lost = [k for k, (st, v) in before.items() if st in ("populated", "approved") and after[k].status not in ("populated", "approved")]
    assert not lost, lost
    assert after["CITD/disclosure"].value == "a" and after["PER-1/team"].status == "populated"
    assert all(len(x.trace or []) >= 2 for x in after.values())
    from app.preparation import scorecard

    sc = {m["metric"]: m for m in scorecard(jid)}
    assert sc["Unsupported legal declarations"]["value"] == "0"
    assert sc["Unresolved fields with visible resolution history"]["ok"]
    reg = client.get(f"/jobs/{jid}/register.xlsx").content
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(reg))
    assert "Scorecard" in wb.sheetnames and wb["Field coverage register"]["Q1"].value == "Resolution history"
    from app.version import VERSION as _V
    assert client.get("/api/version").json()["version"] == _V

    # 2.4.2: an answer an earlier run replaced with nothing is restored as a proposal and reaches the Company Master
    from app.models import Answer as A_, CompanyFact as CF, Field as F_

    with session_scope() as s:
        a_ = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "CBQ/licence").one()
        assert a_.status == "missing_evidence"
        a_.trace = [{"step": "regression_guard", "status": "missing_evidence", "note": "Previous answer replaced",
                     "previous": {"status": "populated", "value": "BP-2024-118833, expires 31/12/2026"}}]
    client.post(f"/jobs/{jid}/rerun")
    run_pending()
    a = _answers(jid)
    assert a["CBQ/licence"].status == "proposed" and a["CBQ/licence"].value == "BP-2024-118833, expires 31/12/2026"
    with session_scope() as s:
        assert s.query(CF).filter_by(company_id=cid, method="restored_answer", attribute="trade_licence").count() == 1
    client.post(f"/jobs/{jid}/rerun")  # next run: bound from the Company Master, still a proposal (unverified source)
    run_pending()
    assert _answers(jid)["CBQ/licence"].status == "proposed"

    # 2.5 repeatability: two consecutive runs compared field by field
    from app.quality import benchmark_xlsx, compare

    c = compare(jid)
    assert c["summary"].get("retained", 0) > 50 and not any(k.startswith("VERIFIED") for k in c["summary"])
    assert not c["summary"].get("withdrawn"), [r for r in c["rows"] if r["change"] == "withdrawn"][:5]
    assert client.get(f"/jobs/{jid}/comparison.xlsx").status_code == 200 and client.get(f"/jobs/{jid}?tab=runs").status_code == 200
    # Benchmark accuracy worksheet: answer, evidence, automated check, verdict column; uploading it records verdicts
    wb = load_workbook(io.BytesIO(benchmark_xlsx(jid)))
    ws = wb["Benchmark accuracy"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][7] == "Automated check" and any(r[7] and "matches the evidence" in r[7] for r in rows[1:])
    name_row = next(i for i, r in enumerate(rows) if r[1] == "ELI-1.1/tenderer_name")
    ws.cell(row=name_row + 1, column=9, value="correct")
    buf = io.BytesIO()
    wb.save(buf)
    client.post(f"/jobs/{jid}/verdicts", files={"file": ("b.xlsx", buf.getvalue())})
    assert _answers(jid)["ELI-1.1/tenderer_name"].verdict == "correct"
    # Evidence requests and coverage on the job page
    page = client.get(f"/jobs/{jid}/advanced")
    assert "Documents that would complete this tender" in page.text and "Form coverage" in page.text

    # Financial Examiner: current assets above total assets are flagged on both figures, never corrected silently
    from app.quality import financial_examiner

    with session_scope() as s:
        ca = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "FIN-3.1/current_assets_1").one()
        ca.value = "600,000,000.00"
    found = financial_examiner(jid)
    assert any("exceed total assets" in x for x in found)
    a = _answers(jid)
    assert a["FIN-3.1/total_assets_1"].status == "conflicting_evidence" and a["FIN-3.1/current_assets_1"].status == "conflicting_evidence"
    assert a["FIN-3.1/total_assets_1"].value == "500,000,000.00"  # kept for the reviewer, not overwritten
    # 2.6: a calculation inherits the conflict of its inputs (working capital from conflicting current assets)
    assert a["FIN-3.1/working_capital_1"].status == "conflicting_evidence"  # never left "populated"
    with session_scope() as s:  # run 10: current liabilities in conflict, working capital from it left 'populated'
        cl2 = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "FIN-3.1/current_liabilities_2").one()
        cl2.status = "conflicting_evidence"
    financial_examiner(jid)
    wc2 = _answers(jid)["FIN-3.1/working_capital_2"]
    assert wc2.status == "conflicting_evidence" and "in conflict" in wc2.reason
    # total assets exactly equal to current assets: flagged as a likely misread (run 10, 2024)
    with session_scope() as s:
        ca2 = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "FIN-3.1/current_assets_2").one()
        ta2 = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "FIN-3.1/total_assets_2").one()
        ca2.value, ca2.status = ta2.value, "populated"
    assert any("equal current assets exactly" in x for x in financial_examiner(jid))

    # 2.5.1: a year captured as a figure (run 9: operating cash flow "2,023.00") is flagged as implausible
    with session_scope() as s:
        cf = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "FIN-3.1/operating_cash_flow_2").one()
        cf.value, cf.status = "2,023.00", "populated"
    found_ = financial_examiner(jid)
    assert any("implausible" in x for x in found_)
    assert _answers(jid)["FIN-3.1/operating_cash_flow_2"].status == "conflicting_evidence"

    # 2.5.1: the tender stating a role twice gives one PER-2 for it, and an existing duplicate is withdrawn
    from app.instances import compile_instances
    from app.models import Criterion as Cr, Form as Fm

    with session_scope() as s:
        s.add(Cr(tender_id=tid, category="personnel", subject="Site Agent", requirement="degree, 5 years", rule={}, source="tender_document"))
        inst = s.query(Fm).filter_by(job_id=jid, instance_key="key_personnel:site_agent", status="active").one()
        dup = Fm(tender_id=tid, code=inst.code, title=inst.title, page_start=inst.page_start, page_end=inst.page_end, status="active",
                 job_id=jid, instance_of=inst.instance_of, instance_key=inst.instance_key, blocks=[])
        s.add(dup)
    rep = compile_instances(jid)
    with session_scope() as s:
        assert s.query(Fm).filter_by(job_id=jid, instance_key="key_personnel:site_agent", status="active").count() == 1
    assert not rep["created"]

    # ---------------- 2.6 Knowledge Integrity: the real run 9-11 defects as regression tests
    from app.integrity import integrity_pass
    from app.models import CompanyFact as CF2

    with session_scope() as s:
        alex = s.query(CF2).filter_by(company_id=cid, entity_name="Alexander Kimani Kanyi", attribute="qualification").first()
        q = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "PER-2#site_agent/acad_qual").one()
        q.status, q.value, q.source_refs, q.derivation = "populated", alex.value, [f"fact:{alex.id}"], "Form Reasoner: the site agent holds this degree"
        # owned equipment restored after the search missed it: the owner field must still become N/A
        src = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "EQU#concrete_mixer/source").one()
        own = s.query(A_).join(F_, A_.field_id == F_.id).filter(A_.job_id == jid, F_.field_key == "EQU#concrete_mixer/owner").one()
        src.status, src.value, src.source_refs = "populated", "owned", []  # evidence-free: independent of test order
        own.status, own.value = "populated", "PAVICON (K) LIMITED, Thika"
    rep = integrity_pass(jid)
    a = _answers(jid)
    assert a["PER-2#site_agent/acad_qual"].status == "missing_evidence"  # David/Alexander: another person's degree withdrawn
    assert "belongs to Alexander Kimani Kanyi" in a["PER-2#site_agent/acad_qual"].reason
    assert a["EQU#concrete_mixer/owner"].status == "not_applicable"  # applicability re-evaluated after all evidence
    assert "validation" in [t["step"] for t in a["ELI-1.1/tenderer_name"].trace]
    # the job title is the person's current job from their record, not the role proposed in this tender
    assert a["PER-2#site_agent/job_title"].value == "Site Agent" and any(r.startswith("fact:") for r in a["PER-2#site_agent/job_title"].source_refs)
    # PER-1 lists every required role; the unfilled Site Agent → none here, but the CON-2 year fills the statements
    assert a["CON-2/since_year"].value == "2021" and a["CON-2/since_year"].status == "proposed"  # 2026 − 5 (period not stated)
    dd = _docx.Document(io.BytesIO(client.get(f"/jobs/{jid}/forms.docx").content))
    body = "\n".join(p.text for p in dd.paragraphs)
    assert "since 1st January 2021" in body and "[insert year]" not in body
    hdr = dd.sections[0].header.paragraphs[0].text
    assert hdr.startswith("DRAFT — not for submission")
    rb = "\n".join(p.text for p in _docx.Document(io.BytesIO(client.get(f"/jobs/{jid}/forms-review.docx").content)).paragraphs)
    assert "Print the clean copy for submission" not in rb and "DRAFT" in rb
    # readiness carries the integrity and financial findings
    from app.preparation import readiness

    assert any(b.startswith("Integrity check withdrew") for b in readiness(jid)["blockers"])

    # 2.6.1 Recompile: same knowledge and decisions, no AI calls — two recompiles give identical registers
    from app import llm as _llm2

    calls = {"n": 0}
    real = _llm2.call

    def counting(**k):
        calls["n"] += 1
        return real(**k)

    from app.models import RunSnapshot as RS, Task as TK

    with session_scope() as s:
        n_snap = s.query(RS).filter_by(job_id=jid).count()
    _llm2.call = counting
    try:
        for _ in range(2):
            client.post(f"/jobs/{jid}/recompile")
            run_pending()
    finally:
        _llm2.call = real
    assert calls["n"] == 0  # no AI decisions in a recompile
    with session_scope() as s:  # both recompiles really ran (a failed task adds no snapshot)
        assert s.query(RS).filter_by(job_id=jid).count() == n_snap + 2
        assert not [t.error for t in s.query(TK).filter_by(job_id=jid, kind="recompile").all() if t.status != "completed"]
    c = compare(jid)
    assert set(c["summary"]) <= {"retained", "unresolved", "not applicable"}, c["summary"]


def test_binding_edge_cases():
    from types import SimpleNamespace as N

    from app import binding
    from app.form_agent import examine_value

    F = lambda i, et, en, a, v: N(id=i, entity_type=et, entity_name=en, attribute=a, value=v, review_status="extracted")  # noqa: E731
    # Same year under different names is merged into one period
    ps = binding.periods([F(1, "financial_period", "2023", "turnover", "KES 319,752,469"),
                          F(2, "financial_period", "Year ended 31st December 2023", "total_assets", "KES 450,000,000"),
                          F(3, "financial_period", "FY2022/2023", "profit_before_tax", "KES 1,000")])
    assert len(ps) == 1 and set(ps[0]["values"]) == {"revenue", "total_assets", "profit_before_tax"}
    # A partial share register never produces 100%
    rows, _, note = binding.directors([F(4, "person", "Joel", "role", "Director"), F(5, "person", "Joel", "shares", "1"),
                                       F(6, "person", "Josephine", "role", "Director")])
    assert all(r["% Shares owned"] == "" for r in rows) and "incomplete" in note
    # 2.4 financial reconciliation: two different figures for one year are a conflict, never the first one silently
    ps = binding.periods([F(7, "financial_period", "2022", "revenue", "KES 84,477,954"),
                          F(8, "financial_period", "Year ended 31 December 2022", "turnover", "KES 748,014,777"),
                          F(9, "financial_period", "2023", "revenue", "KES 319,752,469"),
                          F(10, "financial_period", "FY2023", "total_revenue", "KES 319,752,469.00")])
    p22 = next(p for p in ps if p["year"] == 2022)
    assert "revenue" in p22["conflicts"] and "revenue" not in p22["values"]
    assert binding.fin_value(ps, "revenue", 2, 3)["status"] == "conflicting_evidence"
    assert binding.fin_value(ps, "revenue", 1, 3)["status"] == "populated"  # same figure twice is consistent
    assert binding.average_turnover(ps, 2)["status"] == "conflicting_evidence"
    # A year missing from the records never shifts the following years
    ps = binding.periods([F(11, "financial_period", "2024", "revenue", "KES 10"), F(12, "financial_period", "2022", "revenue", "KES 30")])
    assert binding.fin_value(ps, "year", 2, 3)["value"] == "2023" and binding.fin_value(ps, "revenue", 2, 3) is None
    assert binding.fin_value(ps, "revenue", 3, 3)["value"] == "30.00"
    # Construction turnover stated in the statements is verified, not a proxy
    ps = binding.periods([F(13, "financial_period", "2024", "construction_turnover", "KES 99"), F(14, "financial_period", "2024", "revenue", "KES 120")])
    assert binding.fin_value(ps, "turnover", 1, 3)["status"] == "populated" and binding.fin_value(ps, "turnover", 1, 3)["value"] == "99.00"
    # Regression guard: a fact-backed answer survives a run that fails to find it again; a reviewer-verified one too
    from app.preparation import _regression_guard

    old = N(status="populated", value="P.O. Box 1", source_refs=["fact:5"], verdict=None)
    fld = N(source_class="company")
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, fld, {5})
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, fld, set()) is None  # evidence withdrawn
    old.verdict = "correct"
    assert _regression_guard(old, {"status": "populated", "value": "other"}, fld, {5}).startswith("Kept the reviewer-verified")
    # 2.4.2: a figure quoted from a company document that is still uploaded is kept when a run fails to find it again
    old = N(status="populated", value="797,503,008", source_refs=["doc:4:p12"], verdict=None)
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, N(source_class="derived"), set(), None, {4})
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, N(source_class="derived"), set(), None, {5}) is None
    # ... but an answer the Examiner proves wrong is withdrawn
    assert _regression_guard(old, {"status": "failed_validation", "value": None, "reason": "Examiner: Not a valid year"},
                             N(source_class="derived"), set(), None, {4}) is None
    # The AI's "not found" prose is never accepted as an answer
    assert examine_value("Name and email of contact person", "Name and email of contact person not found explicitly in the "
                         "provided pages; however, company email is info@pavicon.co.ke") is not None
    # One person per role, even when the profile spells the name differently from the customer's answer
    from app.preparation import build_proposals

    tf = {"key_personnel_requirements": N(value="Contractor's Representative: degree, 10 years; Site Agent: degree, 5 years", id=1)}
    people = [F(40, "person", "Alexander Kimani Kangi", "role", "Site Agent"), F(41, "person", "Alexander Kimani Kangi", "years_experience", "12"),
              F(42, "person", "Peter Mwangi", "role", "Site Agent"), F(43, "person", "Peter Mwangi", "years_experience", "8")]
    props, _ = build_proposals(people, tf, [], {"key_personnel:contractors_representative": N(value="Alexander Kimani Kanyi", id=1)}, "Market")
    assert props["key_personnel:site_agent"].value == "Peter Mwangi"
    # 2.5 AI review restrictions: no applicability calls, no notes, no tables or financial figures
    from app.form_agent import reason_form
    from app import llm as _llm

    fields = [N(id=1, field_key="X/a", label="Total assets", field_type="text", source_class="derived", attribute_hint="fin:total_assets@1",
                decision_key=None), N(id=2, field_key="X/b", label="Key activities", field_type="table", source_class="decision",
                                      attribute_hint=None, decision_key="custom:x"),
              N(id=3, field_key="X/c", label="Contact", field_type="text", source_class="company", attribute_hint="company.contact_person",
                decision_key=None), N(id=4, field_key="X/d", label="Bankers", field_type="text", source_class="company",
                                      attribute_hint="company.bankers", decision_key=None)]
    out = {"fields": [{"key": "a", "action": "set", "value": "330,067,569", "sources": ["F1"], "reason": "r"},
                      {"key": "b", "action": "not_applicable", "value": None, "sources": [], "reason": "no subcontractor"},
                      {"key": "c", "action": "set", "value": "Not found in the provided pages", "sources": ["F1"], "reason": "r"},
                      {"key": "d", "action": "set", "value": "Not Applicable", "sources": ["F1"], "reason": "r"}]}
    orig = _llm.call
    _llm.call = lambda **k: out
    try:
        ch = reason_form(N(id=1), N(code="X", title="X", template_family=None, blocks=[]), fields,
                         {i: {"status": "missing_evidence"} for i in (1, 2, 3, 4)}, "[F1] company | X | a = b", "", set(), None)
    finally:
        _llm.call = orig
    assert ch == {}
    # 2.6.1 declaration authority: 'no litigation' can never answer 'no contract non-performance' (run 11, CON-2)
    np_field = N(id=5, field_key="X/e", label="Contract non-performance did not occur since 1st January", field_type="selection",
                 source_class="decision", attribute_hint=None, decision_key="non_performance")
    np_text = N(id=6, field_key="X/f", label="No contract non-performance", field_type="text",
                source_class="decision", attribute_hint=None, decision_key="non_performance")
    out = {"fields": [{"key": "e", "action": "select", "value": "Selected", "sources": ["litigation"], "reason": "no litigation"},
                      {"key": "f", "action": "set", "value": "Yes", "sources": ["litigation"], "reason": "no litigation"}]}
    _llm.call = lambda **k: out
    try:
        ch = reason_form(N(id=1), N(code="X", title="X", template_family=None, blocks=[]), [np_field, np_text],
                         {5: {"status": "missing_evidence"}, 6: {"status": "missing_evidence"}}, "", "DECISION litigation = no",
                         set(), None)
    finally:
        _llm.call = orig
    assert ch == {}
    # Person reconciliation: names merge only with corroborating evidence
    canon, possible = binding.person_clusters([
        F(50, "person", "Alexander Kimani Kangi", "email", "kimani.kanyi@gmail.com"),
        F(51, "person", "Alexander Kimani Kanyi", "email", "Kimani.Kanyi@gmail.com"),
        F(52, "person", "Alexander Kimani Otieno", "role", "Foreman")])
    assert canon["Alexander Kimani Kangi"] == canon["Alexander Kimani Kanyi"]
    assert canon["Alexander Kimani Otieno"] == "Alexander Kimani Otieno" and possible  # similar name only: flagged, not merged
    # 2.6: a roller never takes a truck's record because both say 'ton' (run 11)
    eqf = [F(60, "equipment", "Tipper Truck 15 ton", "manufacturer", "SHACMAN"), F(61, "equipment", "Concrete Mixer", "manufacturer", "MEENGOTTI")]
    assert binding.equipment_record(eqf, "10-ton Roller") is None
    assert binding.equipment_record(eqf, "Tipper Truck 15 ton (required: 5)")[0] == "Tipper Truck 15 ton"
    assert binding.equipment_record(eqf, "Concrete Mixer")[0] == "Concrete Mixer"
    # quarantined candidate facts are ignored by every binding
    qf = F(62, "financial_period", "2023", "operating_cash_flow", "2,023")
    qf.review_status = "quarantined"
    assert not binding.periods([qf])
    # Accounting relationships within one period, with the formula recorded
    ps = binding.periods([F(20, "financial_period", "2024", "total_assets", "KES 797,503,008"),
                          F(21, "financial_period", "2024", "net_worth", "KES 715,881,971")])
    tl = binding.fin_value(ps, "total_liabilities", 1, 3)
    assert tl["value"] == "81,621,037.00" and "797,503,008.00 − 715,881,971.00" in tl["derivation"]
    # Untyped 'address' is postal only when it is a P.O. Box
    fa = [F(30, "company", "X", "address", "P.O. Box 2365-01000 Thika"), F(31, "company", "X", "location", "Nyati Drive, Nairobi")]
    assert binding.company_attr(fa, "postal_address")[0].startswith("P.O. Box") and binding.company_attr(fa, "physical_address")[0] == "Nyati Drive, Nairobi"
    # The representative's telephone survives a run that fails to find it, while the same person and fact stand
    old = N(status="populated", value="+254 721 344 498", source_refs=["response:7", "fact:9"], verdict=None)
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, N(source_class="decision"), {9}, {7})
    assert _regression_guard(old, {"status": "missing_evidence", "value": None}, N(source_class="decision"), {9}, {8}) is None  # person changed
    # Several numbers in one telephone field are valid; "I, …" asks for the declarant's name
    assert examine_value("Telephone", "+254 110 000 086 | +254 725 504 838") is None
    assert examine_value("I, ……………", "JOEL KANYI KIMANI", person_names={"JOEL KANYI KIMANI"}) is None
