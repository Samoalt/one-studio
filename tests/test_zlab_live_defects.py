"""2.0: production defects found in the live construction laboratory package (61e16a9), reproduced deterministically on
the shape the live AI produced - the tender's own (non-template) PER-2 and EQU forms, person decisions recorded as
plain text questions, and a tender that states two security amounts."""
import shutil

import pytest

from app import preparation as prep, submission as sub
from app.db import session_scope
from app.models import Answer, Company, Criterion, Document, Field, Form, Job, Question, Response, Tender, TenderFact  # noqa: F401
from tests.test_znyamache_forms import _own_org

needs_office = pytest.mark.skipif(not shutil.which("soffice") and not shutil.which("libreoffice"), reason="LibreOffice required")
PAGES = ["INVITATION TO TENDER\nBuilding works\nTender reference: TEST-LIVE\nTender security: KES 200,000 bank guarantee. "
         "Tender data sheet: KES 300,000 bank guarantee.",
         "PER-2 · Personnel details\nProposed position: ______\nName: ______\nAcademic qualification: ______",
         "EQU · Equipment\nEquipment type: ______\nQuantity: ______\nOwnership: ______"]


def _workspace():
    org = _own_org("live-defects@lab.example")
    with session_scope() as s:
        c = Company(org_id=org, name="Example Builders Ltd")
        t = Tender(org_id=org, title="Building works", reference="TEST-LIVE", version=1, status="analysed")
        s.add_all([c, t])
        s.flush()
        d = Document(owner_type="tender", owner_id=t.id, filename="tender.pdf", path="/none", sha256="7" * 64, pages=PAGES,
                     page_count=3, status="extracted")
        s.add(d)
        s.flush()
        per2 = Form(tender_id=t.id, code="PER-2", title="Personnel details", family="per_2", document_id=d.id, page_start=2, page_end=2, status="active")
        equ = Form(tender_id=t.id, code="EQU", title="Equipment", family="equ", document_id=d.id, page_start=3, page_end=3, status="active")
        s.add_all([per2, equ])
        s.flush()
        for fm, specs in ((per2, [("position", "Proposed position"), ("name", "Name"), ("qual", "Academic qualification")]),
                          (equ, [("type", "Equipment type"), ("qty", "Quantity")])):
            for i, (k, lab) in enumerate(specs):
                s.add(Field(form_id=fm.id, order=i, field_key=f"{fm.code}/{k}", label=lab, field_type="text",
                            source_class="decision" if fm is per2 else "company",
                            decision_key="key_personnel" if fm is per2 else None,
                            attribute_hint=None if fm is per2 else f"equipment.{k}"))
        for cat, subj in (("personnel", "Architect"), ("personnel", "Structural Engineer"), ("equipment", "Tower crane")):
            s.add(Criterion(tender_id=t.id, category=cat, subject=subj, requirement=f"{subj} required", rule={"quantity": 1} if cat == "equipment" else {}))
        s.add_all([TenderFact(tender_id=t.id, key="tender_security_required", value="yes"),
                   TenderFact(tender_id=t.id, key="tender_security_amount", value="KES 200,000")])
        j = Job(company_id=c.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        for key, who in (("key_personnel:architect", "A. Example"), ("key_personnel:structural_engineer", "B. Example")):
            q = Question(job_id=j.id, question_key=key, stage="B", group="Setup", text=key, answer_type="text", decision_authority="customer")
            s.add(q)
            s.flush()
            s.add(Response(job_id=j.id, question_id=q.id, question_key=key, value=who))
        return org, t.id, j.id


def test_person_choices_fill_only_name_and_position_and_every_role_gets_its_own_form():
    org, tid, jid = _workspace()
    prep.deterministic_refresh(jid)
    with session_scope() as s:
        job = s.get(Job, jid)
        per2 = [f for f in prep.job_forms(s, job).all() if (f.code or "").startswith("PER-2")]
        assert len(per2) == 2, [f.code for f in per2]                       # defect 2: one PER-2 per role
        seen = {}
        for fm in per2:
            vals = {fl.label: (s.query(Answer).filter_by(job_id=jid, field_id=fl.id).first() or Answer()).value for fl in fm.fields}
            seen[vals["Proposed position"]] = vals
        assert seen["Architect"]["Name"] == "A. Example" and seen["Structural Engineer"]["Name"] == "B. Example"
        for vals in seen.values():                                            # defect 3: never the name in other fields
            assert vals["Academic qualification"] not in ("A. Example", "B. Example")
        equ = [f for f in prep.job_forms(s, job).all() if (f.code or "").startswith("EQU")]
        etype = next(fl for fl in equ[0].fields if fl.label == "Equipment type")
        assert s.query(Answer).filter_by(job_id=jid, field_id=etype.id).one().value == "Tower crane"   # defect 4


@needs_office
def test_conflicting_security_amounts_are_never_printed_as_settled():
    import io
    import zipfile
    import fitz
    org, tid, jid = _workspace()
    prep.deterministic_refresh(jid)
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    assert data["security"]["amount"] is None and "200,000" in data["security"]["amount_conflict"]
    from independent_assurance.qualification_fixes import security_conflict
    assert security_conflict(data["findings"], [])  # the examiner states the conflict in words an observer can recognise
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    with fitz.open(stream=z.read(f"draft/{manifest['draft_volumes'][0]['name']}"), filetype="pdf") as d:
        text = [" ".join(p.get_text().split()) for p in d]
    letter, glance = text[1], text[2]
    assert "enclose" not in letter and "accompanies this tender" not in letter          # defect 7
    assert "KES 200,000" not in letter and "Amount not settled" in glance               # defect 6
    sec_page = next(t for t in text if "Tender security" in t and "awaiting the procuring entity" in t)
    assert "not settled" in sec_page


# ------------------------------------------------------------------ audit 2 (638a1f1): the live database's own shape
TENDER_P1 = ("INVITATION TO TENDER\nMandatory: certificate of incorporation; completed Form of Tender.\n"
             "Qualification: submit PER-1 and a separate PER-2 for Architect and Structural Engineer, with supporting qualifications.\n"
             "Submit Form EQU for one tower crane. Submit FIN-3.1 and FIN-3.2 for 2022, 2023 and 2024, with all audited statements.\n"
             "Provide works methodology, work programme and completed bill of quantities.\n")
COMPANY_DOCS = {"accounts.pdf": [f"Audited statements {y} · standalone · KES\nTotal assets: {a:,}\nTotal liabilities: 200,000\n"
                                 f"Equity: {a - 200_000:,}\nConstruction turnover: {t:,}\n" for y, a, t in
                                 ((2024, 1_100_000, 2_000_000), (2023, 900_000, 1_800_000), (2022, 800_000, 1_600_000))],
                 "architect_cv.pdf": ["CV · A. Example\nEmployer: Example Builders Ltd\nRole: Architect\nAcademic qualification: BArch\n"],
                 "engineer_cv.pdf": ["CV · B. Example\nEmployer: Example Builders Ltd\nRole: Structural Engineer\nAcademic qualification: BEng\n"],
                 "crane_record.pdf": ["Equipment register · Example Builders Ltd\nTower crane: 1 unit\nOwnership: owned\n"]}


def _live_shape():
    """No criteria rows; requirements only as Tender Master facts; the AI's own EQU form with decision-classified fields;
    turnover extracted under the generic name; documents without a type."""
    org = _own_org("live-shape@lab.example")
    with session_scope() as s:
        c = Company(org_id=org, name="Example Builders Ltd")
        t = Tender(org_id=org, title="Building works", reference="TEST-SHAPE", version=1, status="analysed")
        s.add_all([c, t])
        s.flush()
        td = Document(owner_type="tender", owner_id=t.id, filename="tender.pdf", path="/none", sha256="8" * 64,
                      pages=[TENDER_P1, "EQU · Equipment\nEquipment type: ____\nQuantity: ____\nOwnership: ____",
                             "FIN-3.2 · Average annual construction turnover\n2024 construction turnover: ____\nAverage: ____"], page_count=3, status="extracted")
        s.add(td)
        s.flush()
        equ = Form(tender_id=t.id, code="EQU", title="EQU \x07\x07Equipment", family="equipment_equ", document_id=td.id, page_start=2,
                   page_end=2, status="active")
        s.add(equ)
        s.flush()
        for i, lab in enumerate(["Equipment type:", "Quantity:", "Ownership:"]):
            s.add(Field(form_id=equ.id, order=i, field_key=f"EQU/f{i}", label=lab, field_type="text", source_class="decision",
                        decision_key="equipment_commitment"))
        fin = Form(tender_id=t.id, code="FIN-3.2", title="Average annual construction turnover", family="fin_3_2", document_id=td.id,
                   page_start=3, page_end=3, status="active")
        s.add(fin)
        s.flush()
        for i, (lab, hint) in enumerate([("Total revenue 2024", "fin:revenue@1"), ("2024 construction turnover", "fin:turnover@1"),
                                         ("2023 construction turnover", "fin:turnover@2"), ("2022 construction turnover", "fin:turnover@3"),
                                         ("Average", "calc:avg_turnover")]):
            s.add(Field(form_id=fin.id, order=i, field_key=f"FIN/f{i}", label=lab, field_type="text", source_class="derived", attribute_hint=hint))
        for k, v in (("mandatory_requirements", "certificate of incorporation; completed Form of Tender"),
                     ("key_personnel_requirements", "Architect: submit PER-1 and a separate PER-2 with supporting qualifications; "
                                                    "Structural Engineer: submit PER-1 and a separate PER-2 with supporting qualifications"),
                     ("equipment_requirements", "tower crane: 1"), ("financial_years_required", "3")):
            s.add(TenderFact(tender_id=t.id, key=k, value=v, document_id=td.id, page=1, excerpt=v[:60]))
        docs = {}
        for i, (fn, pages) in enumerate(COMPANY_DOCS.items()):
            d = Document(owner_type="company", owner_id=c.id, filename=fn, path="/none", sha256=f"{i}" * 64, pages=pages,
                         page_count=len(pages), status="facts_extracted")
            s.add(d)
            s.flush()
            docs[fn] = d.id
        from app.models import CompanyFact
        def fact(et, en, attr, val, doc, page, ex):
            s.add(CompanyFact(company_id=c.id, version=1, entity_type=et, entity_name=en, attribute=attr, value=val,
                              document_id=docs[doc], page=page, excerpt=ex, method="llm_extraction", verified_quote=True))
        for n, (y, a, tv) in enumerate(((2024, 1_100_000, 2_000_000), (2023, 900_000, 1_800_000), (2022, 800_000, 1_600_000)), 1):
            fact("financial_period", str(y), "total_assets", str(a), "accounts.pdf", n, f"Total assets: {a:,}")
            fact("financial_period", str(y), "total_liabilities", "200000", "accounts.pdf", n, "Total liabilities: 200,000")
            fact("financial_period", str(y), "net_worth", str(a - 200_000), "accounts.pdf", n, f"Equity: {a - 200_000:,}")
            fact("financial_period", str(y), "turnover", str(tv), "accounts.pdf", n, f"Construction turnover: {tv:,}")
        for who, role, q, doc in (("A. Example", "Architect", "BArch", "architect_cv.pdf"), ("B. Example", "Structural Engineer", "BEng", "engineer_cv.pdf")):
            fact("person", who, "role", role, doc, 1, f"Role: {role}")
            fact("person", who, "qualification", q, doc, 1, f"Academic qualification: {q}")
        fact("equipment", "Tower crane", "quantity", "1", "crane_record.pdf", 1, "Tower crane: 1 unit")
        fact("equipment", "Tower crane", "ownership", "owned", "crane_record.pdf", 1, "Ownership: owned")
        j = Job(company_id=c.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        for key, who in (("key_personnel:architect", "A. Example"), ("key_personnel:structural_engineer", "B. Example")):
            q = Question(job_id=j.id, question_key=key, stage="B", group="Setup", text=key, answer_type="text", decision_authority="customer")
            s.add(q)
            s.flush()
            s.add(Response(job_id=j.id, question_id=q.id, question_key=key, value=who))
        return org, t.id, j.id, docs


def test_extracted_requirements_become_the_register_and_equipment_binds_on_the_tenders_own_form():
    from app.criteria import criteria_for
    org, tid, jid, docs = _live_shape()
    prep.deterministic_refresh(jid)                                              # no AI
    with session_scope() as s:
        crit = {(c.category, c.subject): c for c in criteria_for(s, tid)}
        assert set(crit) == {("personnel", "Architect"), ("personnel", "Structural Engineer"), ("equipment", "tower crane"),
                             ("financial", "audited financial statements")}                       # audit 2 finding 1
        assert crit[("personnel", "Architect")].rule["qualifications"] == []                       # an instruction is not a qualification
        assert crit[("financial", "audited financial statements")].requirement == "Audited financial statements for 3 years"
        job = s.get(Job, jid)
        equ = [f for f in prep.job_forms(s, job).all() if (f.code or "").startswith("EQU")][0]
        vals = {fl.label: s.query(Answer).filter_by(job_id=jid, field_id=fl.id).one().value for fl in equ.fields}
        assert vals == {"Equipment type:": "tower crane", "Quantity:": "1", "Ownership:": "Owned"}  # finding 2 (L04)
        assert s.get(Document, docs["accounts.pdf"]).doc_type == "audited_accounts"                # finding 4
        assert s.get(Document, docs["engineer_cv.pdf"]).doc_type == "cv"
        from app import evidence_intel as ei
        rows, _ = ei.obligations(s, job)
        dl = {r["deliverable"]: r["clause"]["workflow"] for r in rows if r.get("deliverable")}
        assert dl == {"methodology": "technical", "programme": "technical", "boq": "pricing"}    # finding 1: from the source text


def test_construction_turnover_is_classified_from_its_evidence_and_never_printed_as_revenue():
    org, tid, jid, docs = _live_shape()
    prep.deterministic_refresh(jid)
    prep.deterministic_refresh(jid)  # a second run: kept answers never feed revenue back into the Company Master
    with session_scope() as s:
        from app.models import CompanyFact
        assert not s.query(CompanyFact).filter_by(company_id=s.get(Job, jid).company_id, attribute="revenue").count()
        got = {f.attribute_hint: (a.value, a.status) for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
               .filter(Answer.job_id == jid)}
    assert got["fin:turnover@1"] == ("2,000,000.00", "populated") and got["fin:turnover@3"][0] == "1,600,000.00"
    assert got["calc:avg_turnover"] == ("1,800,000.00", "populated")                               # finding 3
    from app import binding
    with session_scope() as s:
        from app.models import CompanyFact
        ps = binding.periods(s.query(CompanyFact).filter_by(company_id=s.get(Job, jid).company_id, superseded_in=None).all())
    assert "revenue" not in ps[0]["values"] and ps[0]["values"]["construction_turnover"][0] == 2_000_000  # a part is not the whole


def test_a_cv_is_matched_to_its_own_person_not_to_a_shared_surname():
    from app.evidence_intel import _names_person
    assert not _names_person("CV · A. Example\nEmployer: Example Builders Ltd", "B. Example")
    assert _names_person("CV · B. Example", "B. Example") and _names_person("John Kamau Mwangi", "John Mwangi")
    org, tid, jid, docs = _live_shape()
    prep.deterministic_refresh(jid)
    from app import evidence_intel as ei
    a = ei.assess(jid, org)
    cv = {c["entity"]: {u["document_id"] for u in c["units"] if u["holding"] == "original"}
          for r in a["rows"] for c in r.get("components") or [] if c.get("types") == ["cv"]}
    assert cv == {"A. Example": {docs["architect_cv.pdf"]}, "B. Example": {docs["engineer_cv.pdf"]}}


def test_audited_statements_are_classified_and_their_years_read():
    from app import evidence as ev
    from app.evidence_intel import _audited_runs
    assert ev.classify("accounts.pdf", COMPANY_DOCS["accounts.pdf"])[0] == "audited_accounts"
    assert ev.classify("statements.pdf", ["Audited financial statements for the year ended 31 December 2023"])[0] == "audited_accounts"
    runs = _audited_runs(1, COMPANY_DOCS["accounts.pdf"], ["audited_accounts"] * 3)
    assert [r[3] for r in runs] == ["2024", "2023", "2022"]
