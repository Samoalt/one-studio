"""2.0: production defects found in the live construction laboratory package (61e16a9), reproduced deterministically on
the shape the live AI produced - the tender's own (non-template) PER-2 and EQU forms, person decisions recorded as
plain text questions, and a tender that states two security amounts."""
import shutil

import pytest

from app import preparation as prep, submission as sub
from app.db import session_scope
from app.models import Answer, Company, Criterion, Document, Field, Form, Job, Question, Response, Tender, TenderFact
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
