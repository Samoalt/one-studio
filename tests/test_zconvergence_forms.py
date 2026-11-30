"""2.0 WS3: the live PAVICON job held the tender's forms as discovered in 1.8 (codes FORMFIN-3.1, FORMELI-1.1 ...; no
validated templates for PER-1, EQU or CON-2), so the 174-page draft had no PER-1, no EQU and no CON-2 and FIN-3.1 never
read the financial matrix. Regenerate with "Re-apply form rules" must reach the same production as a fresh tender,
deterministically (no AI), keeping a customer's edit."""
import shutil

import pytest

from app import preparation as prep, submission as sub
from app.db import session_scope
from app.models import Answer, Company, Field, Form, Job
from tests.test_znyamache_forms import _own_org, _tender

needs_office = pytest.mark.skipif(not shutil.which("soffice") and not shutil.which("libreoffice"), reason="LibreOffice required")


def _legacy_job():
    tid = _tender()  # the 1.8.3 baseline forms of the real Nyamache tender, no templates applied
    org = _own_org()
    with session_scope() as s:
        co = Company(org_id=org, name="Legacy Forms Builders Ltd")
        s.add(co)
        s.flush()
        j = Job(company_id=co.id, tender_id=tid, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        eli = s.query(Form).filter_by(tender_id=tid, code="FORMELI-1.1").one()
        f = Field(form_id=eli.id, field_key="FORMELI-1.1/name", label="Tenderer's name", source_class="company", order=1)
        s.add(f)
        s.flush()
        s.add(Answer(job_id=j.id, field_id=f.id, value="Legacy Forms Builders Limited", status="approved", customer_edited=True))
        return org, tid, j.id


@needs_office
def test_regenerate_with_form_rules_produces_per1_equ_con2_without_ai(monkeypatch):
    from app import llm

    def no_ai(*a, **k):
        raise AssertionError("AI must not be called by the deterministic refresh")
    for name in ("complete", "chat", "call", "structured", "complete_json"):
        if hasattr(llm, name):
            monkeypatch.setattr(llm, name, no_ai)
    org, tid, jid = _legacy_job()
    report = prep.deterministic_refresh(jid)
    assert {"PER-1", "EQU", "CON-2", "FIN-3.1"} <= {a.split(" pp ")[0] for a in report["templates"]["applied"]}, report["templates"]
    assert report["edits_carried"] == 1
    with session_scope() as s:
        job = s.get(Job, jid)
        active = prep.job_forms(s, job).all()
        fams = [f.template_family for f in active]
        eli = next(f for f in active if f.template_family == "ELI-1.1")
        name = next(x for x in eli.fields if x.label == "Tenderer's name")
        a = s.query(Answer).filter_by(job_id=jid, field_id=name.id).one()
        assert a.value == "Legacy Forms Builders Limited" and a.customer_edited  # the customer's edit followed the form
    assert fams.count("PER-1") == 1 and fams.count("CON-2") == 1
    assert fams.count("EQU") == 8, fams.count("EQU")       # one per equipment item the tender scores
    assert fams.count("PER-2") == 11                         # one per required role
    data, manifest, _ = sub.compile_package(jid, org, sub.default_options())
    titles = [m["title"] for m in manifest["draft_pages"]]
    assert sum("PER-1" in t for t in titles) == 1 and sum("CON-2" in t for t in titles) == 1
    assert sum(t.split(":")[0].startswith("Equipment") or "EQU" in t for t in titles) >= 8
    gaps = [u["title"] for u in manifest["rendered_audit"]["unverified"] if u["reason"] == "studio_gap"]
    assert not [g for g in gaps if g.startswith(("PER-1", "EQU", "CON-2"))], gaps
    # review findings on the 61-page benchmark, fixed universally:
    import fitz
    vol = manifest["draft_volumes"][0]
    with session_scope() as s:
        from app.models import SubmissionRevision  # noqa: F401
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(_["draft.zip"]))
    pdf = z.read(f"draft/{vol['name']}")
    with fitz.open(stream=pdf, filetype="pdf") as d:
        text = [p.get_text() for p in d]
    full = "\n".join(text)
    assert "field register unavailable" not in full.lower()              # 1: EXP-4.1 is a template; no stub forms
    assert "priced Bills of Quantities" not in text[1]                    # 5: the letter states only what the volume holds
    assert "FORMOFTENDERSECURITY" not in full and not any("TENDER SECURITY - Demand" in m["title"] for m in manifest["draft_pages"])  # 6
    with session_scope() as s:
        job = s.get(Job, jid)
        forms = prep.job_forms(s, job).all()
        se = next(f for f in forms if f.instance_label == "Structural Engineer")
        pos = next(x for x in se.fields if "title of position" in x.label.lower())
        assert s.query(Answer).filter_by(job_id=jid, field_id=pos.id).one().value == "Structural Engineer"   # 2
        itt = [x for f in forms for x in f.fields if x.label == "ITT No. and title"]
        vals = {s.query(Answer).filter_by(job_id=jid, field_id=x.id).one().value for x in itt}
        assert itt and vals == {"2682756-2026/2027 — Nyamache forms benchmark"}, vals                            # 3
    rows = {m["title"]: m for m in manifest["draft_pages"]}
    per2_se = next(m for m in manifest["draft_pages"] if "PER-2" in m["title"] and "Structural Engineer" in m["title"])
    idx = " ".join(text[4:12])
    key = next(r["key"] for r in data["requirements"] if (r.get("label") or "").endswith("Structural Engineer"))
    assert key in (per2_se["source"].get("requirement_keys") or [])
    assert str(per2_se["global_from"]) in idx                                                                # 4: index cites the PER-2 page


def test_internal_identifiers_never_reach_the_tender():
    from app.external_text import clean, form_title, leaks
    # the PAVICON 174-page draft printed these in its contents and technical proposal
    assert form_title("PER-2#structural_engineer", "Resume and Declaration", "Structural Engineer") == "PER-2 — Resume and Declaration — Structural Engineer"
    assert form_title("tenderers_eligibility_confidential_business_questi", "TENDERER'S ELIGIBILITY-CONFIDENTIAL BUSINESS QUESTIONNAIRE") \
        == "TENDERER'S ELIGIBILITY-CONFIDENTIAL BUSINESS QUESTIONNAIRE"
    assert form_title("FORMFIN-3.1", "Financial Situation and Performance") == "FIN-3.1 — Financial Situation and Performance"
    assert form_title("SD1", "Self Declaration") == "SD1 — Self Declaration"
    t = clean("direction from the Director (entity:3); support from entity:4 and entity:5. The Registered Engineer (entity:19) "
              "addresses the requirement for a Structural Engineer (req:aa286dc2f9f58d2f).", {"entity:4": "Jane Wanjiku", "entity:5": "Ann Kamau"})
    assert t == ("direction from the Director; support from Jane Wanjiku and Ann Kamau. The Registered Engineer addresses the "
                 "requirement for a Structural Engineer.")
    assert not leaks(t) and leaks("Site Engineer (entity:20) and PER-2#masonry") == ["PER-2#masonry", "entity:20"]


def test_a_registry_cr12_inside_a_profile_is_read_as_a_cr12_with_its_date():
    # PAVICON: the CR12 (BRS letter dated 6 Nov 2025) sat on profile page 40 and was placed as the certificate of
    # incorporation, while MR04 reported "no CR12"; it is a CR12, and too old for "issued within six months"
    import os
    from datetime import date
    from app import evidence as ev
    cr = open(os.path.join(os.path.dirname(__file__), "fixtures", "pavicon_cr12_page.txt")).read()
    inc = "No. CPR/2011/52865 CERTIFICATE OF INCORPORATION I hereby CERTIFY, that - PAVICON (K) LIMITED is this day Incorporated"
    assert ev.page_type(cr) == "cr12" and ev.page_type(inc) == "certificate_of_incorporation"
    assert ev.find_sections([inc, cr]) == [("certificate_of_incorporation", 1, 1), ("cr12", 2, 2)]
    assert ev.read_dates([cr])["issued_on"] == date(2025, 11, 6)
    assert "issued_on" not in ev.read_dates(["Statement of financial position as at 31 December 2024"])


def test_cr12_officers_and_shareholding_are_read_into_the_company_master():
    import os
    from app import registry_reader
    from app.models import CompanyFact, Document
    text = open(os.path.join(os.path.dirname(__file__), "fixtures", "pavicon_cr12_page.txt")).read()
    r = registry_reader.read(text)
    assert r["company_number"] == "CPR/2011/52865" and r["issued_shares"] == 1000 and r["as_at"] == "2025-11-06"
    assert [(p["name"], p["shares"]) for p in r["people"][:3]] == [("Joel Kanyi Kimani", 300), ("Josephine Njeri Ngugi", 700),
                                                                    ("Charles N. Njenga", 0)]
    org = _own_org("cr12@registry.example")
    with session_scope() as s:
        c = Company(org_id=org, name="Registry Reader Ltd")
        s.add(c)
        s.flush()
        s.add(Document(owner_type="company", owner_id=c.id, filename="profile.pdf", path="/none", sha256="c" * 64,
                       pages=["Company profile. About us.", text], page_count=2, status="extracted"))
        s.flush()
        first = registry_reader.apply(s, c.id)
        again = registry_reader.apply(s, c.id)
        shares = {f.entity_name: f.value for f in s.query(CompanyFact).filter_by(company_id=c.id, attribute="shares")}
    assert first["cr12_pages"] == 1 and first["facts_added"] >= 10 and again["facts_added"] == 0  # never repeated
    assert shares == {"Joel Kanyi Kimani": "300", "Josephine Njeri Ngugi": "700", "Charles N. Njenga": "0"}


def test_verified_commercial_defects_block_execution_not_the_draft():
    from app.submission import critical_findings
    rep = {"stages": {"commercial": {"state": "completed", "result": {
        "state": "completed", "reported_approved": True, "total_matches": False, "reported_total": "100.00",
        "recalculated_partial_total": "90.00", "findings": [{"code": "cached_amount_mismatch"}]}}}}
    codes = [c["code"] for c in critical_findings(rep)]
    assert codes == ["approved_total_mismatch", "line_amount_mismatch"]
    rep["stages"]["commercial"]["result"]["reported_approved"] = False  # a provisional draft: reported, never blocking
    assert critical_findings(rep) == []


def test_project_organisation_is_the_canonical_team_not_whoever_the_narrative_named():
    from docx import Document as Docx
    from app.submission import _organisation_doc
    ctx = {"requirements": [{"label": "Personnel · Structural Engineer"}, {"label": "Personnel · Quantity Surveyor"},
                            {"label": "MR01", "text": "Incorporation"}],
           "resources": [{"kind": "person", "name": "Grace Wairimu", "selected": "chosen as structural engineer"},
                         {"kind": "person", "name": "Emily Nafula", "selected": None, "role": "Secretary"}]}
    d = _organisation_doc(lambda title: Docx(), ctx)
    text = "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells) + "\n".join(p.text for p in d.paragraphs)
    assert "Grace Wairimu" in text and "Structural Engineer" in text and "To be named" in text
    assert "Emily Nafula" not in text and "Secretary" not in text


@needs_office
def test_selective_regeneration_reuses_unchanged_renderings_only():
    import io
    from docx import Document as Docx
    from app.submission import convert_docx

    def docx(text):
        d = Docx()
        d.add_paragraph(text)
        b = io.BytesIO()
        d.save(b)
        return b.getvalue()
    a = [dict(title="A", docx=docx("Form A, unchanged")), dict(title="B", docx=docx("Form B, first wording"))]
    convert_docx(a)
    b = [dict(title="A", docx=docx("Form A, unchanged")), dict(title="B", docx=docx("Form B, corrected wording"))]
    convert_docx(b)
    assert b[0]["source"]["render"] == "reused" and b[0]["pdf"] == a[0]["pdf"]
    assert b[1]["source"]["render"] == "rendered" and b"corrected" not in b[1]["pdf"] or b[1]["pdf"] != a[1]["pdf"]


def test_cross_company_isolation_check_catches_foreign_evidence_facts_and_names():
    from app.assurance_adapter import cross_company_check
    from app.models import CompanyFact, Document
    org = _own_org("isolation@lab.example")
    tid = _tender()
    with session_scope() as s:
        a, b = Company(org_id=org, name="Company A Ltd"), Company(org_id=org, name="Company B Ltd")
        s.add_all([a, b])
        s.flush()
        da = Document(owner_type="company", owner_id=a.id, filename="a_incorporation.pdf", path="/none", sha256="a" * 64, pages=["A"], page_count=1)
        db = Document(owner_type="company", owner_id=b.id, filename="b_incorporation.pdf", path="/none", sha256="b" * 64, pages=["B"], page_count=1)
        s.add_all([da, db])
        s.flush()
        fa = CompanyFact(company_id=a.id, version=1, entity_type="company", entity_name="Company A Ltd", attribute="legal_name", value="Company A Ltd")
        s.add(fa)
        jb = Job(company_id=b.id, tender_id=tid, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(jb)
        s.flush()
        f = Field(form_id=s.query(Form).filter_by(tender_id=tid).first().id, field_key="x/name", label="Name", source_class="company")
        s.add(f)
        s.flush()
        s.add(Answer(job_id=jb.id, field_id=f.id, value="Company A Ltd", status="populated", source_refs=[f"fact:{fa.id}"]))
        s.flush()
        others = {"Company A Ltd": a.id, "Company B Ltd": b.id}
        clean = {"draft_pages": [{"key": f"evidence-{db.id}-1", "source": {"document_id": db.id}}]}
        leaked = {"draft_pages": [{"key": f"evidence-{da.id}-1", "source": {"document_id": da.id}}]}
        r = cross_company_check(s, jb.id, b.id, leaked, "Tenderer: Company A Ltd", others)
        assert not r["passed"] and r["foreign_documents"] and r["foreign_facts"] and r["other_company_named"] == ["Company A Ltd"]
        s.query(Answer).filter_by(job_id=jb.id).delete()
        assert cross_company_check(s, jb.id, b.id, clean, "Tenderer: Company B Ltd", others)["passed"]


def test_operational_events_label_mocked_ai_and_never_infer_spend():
    from datetime import datetime, timedelta, timezone
    from app.assurance_adapter import telemetry
    from app.models import Task, Usage
    org = _own_org("telemetry@lab.example")
    tid = _tender()
    with session_scope() as s:
        c = Company(org_id=org, name="Telemetry Ltd")
        s.add(c)
        s.flush()
        j = Job(company_id=c.id, tender_id=tid, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        now = datetime.now(timezone.utc)
        t1 = Task(job_id=None, kind="ingest_tender", payload={"tender_id": tid}, status="completed", started_at=now, finished_at=now + timedelta(seconds=2))
        t2 = Task(job_id=j.id, kind="recompile", payload={}, status="completed", started_at=now, finished_at=now + timedelta(seconds=1))
        s.add_all([t1, t2])
        s.flush()
        s.add(Usage(task_id=t1.id, scope="tender", scope_id=tid, prompt_name="x", prompt_version="1", model="mock", level=2, cost_usd=0.0))
        s.flush()
        ev = {e["stage"]: e for e in telemetry(s, j.id)}
    assert ev["ingest_tender"]["mode"] == "mocked_ai" and "cost" not in ev["ingest_tender"]
    assert ev["recompile"]["mode"] == "deterministic"


def test_a_required_but_absent_priced_workbook_is_a_production_gap_not_a_pass():
    from app.quality_report import actions
    data = {"job_id": 1, "requirements": [{"key": "r1", "workflow": "pricing"}], "findings": []}
    ia = {"stages": {"commercial": {"state": "completed", "result": {"state": "not_run", "reason": "No priced workbook"}}}}
    acts = actions(data, {}, ia)
    assert any(a["kind"] == "required_workbook_missing" and a["severity"] == "blocking" for a in acts)
    ia2 = {"stages": {"commercial": {"state": "not_run", "reason": "No priced workbook"}}}  # the integrated (L11) stage shape
    assert any(a["kind"] == "required_workbook_missing" for a in actions(data, {}, ia2))
    assert not any(a["kind"] == "required_workbook_missing" for a in actions(dict(data, requirements=[]), {}, ia))
