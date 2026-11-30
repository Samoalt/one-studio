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
