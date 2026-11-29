"""Build 6: company execution identity, execution requirements and Submission Studio's execution mode; the standard CV.

A road tender that asks for the form to be signed and stamped, every page initialled, certified copies and a sworn
declaration: placements found on the execution copy, the signatory alone authorises, Studio applies the images,
externally executed documents gate the release, and moving a placement or changing a price lapses the authorisation.
"""
import io
import os
import zipfile

import pymupdf as fitz
import pytest

from app import cv as cvmod
from app import execution as xe
from app import qs
from app import submission as sub
from app.db import session_scope
from app.documents import store_upload
from app.models import (Answer, Company, CompanyFact, Document, ExecutionLog, Field, Form, Job, Membership, SubmissionEvent,
                        SubmissionRevision, Tender, TenderFact, User)
from app.worker import run_pending
from tests.test_pipeline import TEST_EMAIL, client
from tests.test_vault_evidence import DOCS
from tests.test_vault_submission import pdf
from tests.test_vault_technical import ROAD_RATES, _price, _rate_book, _road_pdf


def png(colour=(0.1, 0.2, 0.6), text="J.Mwangi"):
    with fitz.open() as d:
        p = d.new_page(width=200, height=70)
        p.insert_text((10, 45), text, fontsize=26, color=colour)
        return p.get_pixmap(dpi=72).tobytes("png")


@pytest.fixture(scope="module")
def engine_url(qs_engine):
    return qs_engine["url"]


INSTRUCTIONS = ("INSTRUCTIONS TO TENDERERS. The Form of Tender shall be signed and stamped with the official company stamp. "
                "The tenderer shall initial every page of the tender. Certified true copies of the registration certificates shall be "
                "provided. The declaration shall be sworn before a Commissioner for Oaths.")


def test_tender_requirements_and_wet_signature_rule():
    class D:  # a tender document's pages, as read
        def __init__(self, pages):
            self.id, self.pages = 1, pages
    rx = {k: r for k, _, r in xe.TENDER_RULES}
    import re
    assert re.search(rx["initial_every_page"], "The tenderer shall initial every page", re.I)
    assert re.search(rx["stamp"], "signed and stamped with the official company stamp", re.I)
    assert re.search(rx["wet_signature"], "bear an original handwritten signature", re.I)
    assert not re.search(rx["stamp"], "submitted in a sealed envelope", re.I)


def _owner_org():
    with session_scope() as s:
        u = s.query(User).filter_by(email=TEST_EMAIL).one()
        return s.query(Membership).filter_by(user_id=u.id).first().org_id


def test_execution_mode_end_to_end(engine_url):
    org = _owner_org()
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC.pdf", pdf("legal_name: Njia Contractors Limited\n" + DOCS["TCC.txt"]),
                                                                 "application/pdf"))])
    run_pending()
    from app import evidence_intel as ei
    with session_scope() as s:  # the customer confirms the certificate's dates in the evidence library
        units = [u for u in ei.units(s, cid) if u["doc_type"] == "tax_compliance"]
    for u in units:
        ei.confirm_unit(cid, org, TEST_EMAIL, u["unit_key"], {"issued_on": "2026-01-10", "expires_on": "2027-01-09"}, note="Read from the certificate")

    # ---- company execution identity: administrator only, versioned, audited
    with pytest.raises(PermissionError):
        xe.upload_asset(org, cid, "member@x", "member", "stamp", "stamp.png", png())
    with pytest.raises(ValueError):
        xe.upload_asset(org, cid, TEST_EMAIL, "owner", "stamp", "stamp.txt", b"not an image")
    other = xe.save_signatory(org, cid, TEST_EMAIL, "owner", name="Grace Wanjiru", position="Company Secretary",
                              user_email="grace@test.example")
    md = xe.save_signatory(org, cid, TEST_EMAIL, "owner", name="Joseph Mwangi", position="Managing Director", user_email=TEST_EMAIL)
    assert client.post(f"/companies/{cid}/execution/assets", data={"kind": "stamp"}, files={"file": ("stamp.png", png((.6, .1, .1), "PAID"), "image/png")},
                       follow_redirects=False).status_code == 303
    a2 = xe.upload_asset(org, cid, TEST_EMAIL, "owner", "stamp", "stamp-v2.png", png((.6, .1, .1), "STAMP"))
    xe.upload_asset(org, cid, TEST_EMAIL, "owner", "signature", "sig.png", png(), signatory_id=md)
    xe.upload_asset(org, cid, TEST_EMAIL, "owner", "initials", "ini.png", png(text="JM"), signatory_id=md)
    with pytest.raises(ValueError):  # a signature belongs to a signatory
        xe.upload_asset(org, cid, TEST_EMAIL, "owner", "signature", "sig.png", png())
    with session_scope() as s:
        live = xe.assets(s, org, cid)
        assert [a.version for a in live if a.kind == "stamp"] == [2] and any(a.id == a2 for a in live)
        assert len(xe.assets(s, org, cid, all_versions=True)) == 4
    page = client.get(f"/companies/{cid}/execution")
    assert page.status_code == 200 and "Joseph Mwangi" in page.text and "Authorised representatives" in page.text
    spec = client.get(f"/companies/{cid}/execution/assets/{a2}/specimen.png")
    assert spec.status_code == 200 and spec.content[:4] == b"\x89PNG"

    # ---- a tender whose form asks for a signature and a stamp, and whose instructions ask for more
    with session_scope() as s:
        t = Tender(org_id=org, title="Rehabilitation of Njia access road (test)", reference="NJ/2026/07")
        s.add(t)
        s.flush()
        tid = t.id
    form_pdf = pdf("FORM OF TENDER\nName of tenderer: ............\nTotal tender price: ............\n\n\n"
                   "Signature: ..................................\nOfficial stamp:\nDate: ..........")
    doc_id = store_upload("tender", tid, "njia tender.pdf", form_pdf)
    with session_scope() as s:
        d = s.get(Document, doc_id)
        d.pages, d.page_count, d.status = [INSTRUCTIONS + " FORM OF TENDER Name of tenderer Total tender price Signature Official stamp"], 1, "extracted"
        s.add(TenderFact(tender_id=tid, key="closing_date", value="15/12/2026", page=1))
        s.add(TenderFact(tender_id=tid, key="mandatory_requirements", value="Valid Tax Compliance Certificate", page=1, document_id=doc_id))
        c = s.get(Company, cid)
        job = Job(company_id=cid, tender_id=tid, company_master_version=c.master_version, tender_version=1, spend_limit_usd=2.0, mandate="complete")
        s.add(job)
        s.flush()
        jid = job.id
        f = Form(tender_id=tid, code="FT", title="Form of Tender", document_id=doc_id, page_start=1, page_end=1,
                 blocks=[{"type": "text", "text": "FORM OF TENDER"}, {"type": "field", "field_key": "name"},
                         {"type": "text", "text": "Signature:"}, {"type": "text", "text": "Official stamp:"}])
        s.add(f)
        s.flush()
        fld = Field(form_id=f.id, field_key="name", label="Name of tenderer", source_class="company")
        s.add(fld)
        s.flush()
        s.add(Answer(job_id=jid, field_id=fld.id, value="Njia Contractors Limited", status="populated", customer_edited=True))
    rb = _rate_book("Road rates (b6)", "road_rates.csv", ROAD_RATES.encode())
    _price(jid, tid, rb, "road_bill.pdf", _road_pdf())
    with session_scope() as s:
        run_id = qs.latest_run(s, jid, completed=True).id
    qs.approve(jid, run_id, TEST_EMAIL)
    run_pending()
    exam, _ = sub.examine(jid, org)
    keys = {x["key"] for x in exam["execution"]}
    assert {"stamp", "initial_every_page", "certified_copy", "commissioner"} <= keys, keys
    acts = [f for f in exam["findings"] if f["domain"] == "execution"]
    assert any("Commissioner" in f["message"] for f in acts) and all(f["severity"] == "action" for f in acts)
    assert exam["can_prepare_execution"], [f["message"] for f in exam["findings"] if f["severity"] in ("blocking", "exception")]

    r = client.post(f"/jobs/{jid}/submission/generate", data={"theme": "forest", "cover": "yes", "dividers": "yes",
                                                              "order": ",".join(sub.DEFAULT_ORDER)}, follow_redirects=False)
    rid = int(r.headers["location"].split("rid=")[1])
    run_pending()
    with session_scope() as s:
        rev = s.get(SubmissionRevision, rid)
        assert rev.status == "compiled", rev.error
        plan = rev.snapshot["execution"]
        npages = sum(v["pages"] for v in rev.snapshot["manifest"]["execution_volumes"])
    kinds = [p["kind"] for p in plan["placements"]]
    assert kinds.count("signature") >= 1 and kinds.count("stamp") >= 1, plan["placements"]
    assert kinds.count("initial") == npages  # every page of the execution copy
    assert any(p["kind"] == "signature" and p["page"] == 2 for p in plan["placements"])  # the covering letter is signed too
    assert any(p["kind"] == "stamp" and p["page"] == 2 for p in plan["placements"])
    sig = next(p for p in plan["placements"] if p["kind"] == "signature" and p["section"])
    assert sig["rect"][0] > 30

    # ---- execution mode: review before signing
    page = client.get(f"/jobs/{jid}/submission/{rid}/execution")
    assert page.status_code == 200 and "consolidated review comes first" in page.text
    assert client.get(f"/jobs/{jid}/submission/{rid}/download/signing-guide.pdf").status_code == 409
    client.post(f"/jobs/{jid}/submission/{rid}/approve", data={"attest": "yes", "note": "Consolidated review done"})
    page = client.get(f"/jobs/{jid}/submission/{rid}/execution")
    assert "How would you like to sign?" in page.text and "Joseph Mwangi" in page.text
    assert client.get(f"/jobs/{jid}/submission/{rid}/execution/page/{sig['volume']}/{sig['page']}.png").content[:4] == b"\x89PNG"
    guide = client.get(f"/jobs/{jid}/submission/{rid}/download/signing-guide.pdf")
    assert guide.status_code == 200
    with fitz.open(stream=guide.content, filetype="pdf") as g:
        assert "Signing guide" in g[0].get_text() and len(g) >= 2

    # nobody signs for someone else — not even the organisation owner for another signatory
    with pytest.raises(PermissionError):
        xe.authorise(jid, org, rid, TEST_EMAIL, other, "electronic_image", "ok", "yes")
    with pytest.raises(ValueError):  # attestation required
        xe.authorise(jid, org, rid, TEST_EMAIL, md, "electronic_image", "", "")
    eid = xe.authorise(jid, org, rid, TEST_EMAIL, md, "electronic_image", "Reviewed and authorised", "yes")
    with session_scope() as s:
        e = s.get(SubmissionEvent, eid)
        assert e.basis["cryptographic"] is False and e.basis["signature_type"] == "image" and len(e.basis["assets"]) == 3
        signed_name = "signed-" + next(iter(e.basis["signed"]))
    signed = client.get(f"/jobs/{jid}/submission/{rid}/download/{signed_name}")
    assert signed.status_code == 200
    with fitz.open(stream=signed.content, filetype="pdf") as d:
        assert sum(len(p.get_images()) for p in d) >= npages + 2  # initials on every page + signature + stamp
        assert "not a cryptographic digital signature" in (d.metadata.get("keywords") or "")

    # release waits for the externally executed documents
    r = client.post(f"/jobs/{jid}/submission/{rid}/execution/release", data={"attest": "yes", "note": "Release"}, follow_redirects=False)
    assert "err=" in r.headers["location"] and "Commissioner" in r.headers["location"].replace("%20", " ")
    for key in ("certified_copy", "commissioner"):
        r = client.post(f"/jobs/{jid}/submission/{rid}/execution/external", data={"key": key},
                        files={"file": (f"{key}.pdf", pdf(f"{key} executed"), "application/pdf")}, follow_redirects=False)
        assert "msg=" in r.headers["location"]

    # moving a placement lapses the authorisation; the signed volume is withheld
    assert client.post(f"/jobs/{jid}/submission/{rid}/execution/adjust", json={"moved": {sig["id"]: [60, 300, 210, 338]}}).status_code == 200
    with session_scope() as s:
        st = xe.state(s, s.get(SubmissionRevision, rid), sub.current_for(s.get(SubmissionRevision, rid))["fingerprint"])
        assert st["valid"] is None and "positions changed" in st["authorisations"][-1]["why"][0]
    assert client.get(f"/jobs/{jid}/submission/{rid}/download/{signed_name}").status_code == 409
    # the signatory authorises again on the new positions, and the release goes through
    xe.authorise(jid, org, rid, TEST_EMAIL, md, "electronic_image", "Re-authorised after moving the signature", "yes")
    r = client.post(f"/jobs/{jid}/submission/{rid}/execution/release", data={"attest": "yes", "note": "Release signed volumes"}, follow_redirects=False)
    assert r.headers["location"].endswith(f"rid={rid}"), r.headers["location"]
    with session_scope() as s:
        kinds = [e.kind for e in s.query(SubmissionEvent).filter_by(revision_id=rid).order_by(SubmissionEvent.id)]
        assert kinds[-1] == "final_released" and kinds.count("execution_authorised") == 2
        actions = {l.action for l in s.query(ExecutionLog).filter_by(company_id=cid)}
    assert {"asset_uploaded", "asset_replaced", "asset_viewed", "execution_authorised", "execution_applied", "placements_adjusted",
            "external_uploaded"} <= actions

    # a material change (a new company fact): every authorisation lapses
    with session_scope() as s:
        s.add(CompanyFact(company_id=cid, version=1, entity_type="company", entity_name="Njia Contractors Limited", attribute="telephone",
                          value="0711000000", document_id=None, page=None, excerpt="", verified_quote=False))
    with pytest.raises(ValueError):
        xe.authorise(jid, org, rid, TEST_EMAIL, md, "electronic_image", "again", "yes")
    with session_scope() as s:
        st = xe.state(s, s.get(SubmissionRevision, rid), None)
        assert st["valid"] is None and all("changed after authorisation" in a["why"][0] for a in st["authorisations"])
    assert "can no longer be executed" in client.get(f"/jobs/{jid}/submission/{rid}/execution").text


def test_standard_cv_reads_the_company_master():
    org = _owner_org()
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    with session_scope() as s:
        for e, a, v in [("Mary Achieng Otieno", "position", "Site Engineer"), ("Mary Achieng Otieno", "qualification", "BSc Civil Engineering, JKUAT (2012)"),
                        ("Mary Achieng Otieno", "registration_number", "EBK A-1234"), ("Mary Achieng Otieno", "years_experience", "11"),
                        ("Mary Achieng Otieno", "employment", "Site Engineer, Njia Contractors (2019–present)"),
                        ("Mary Achieng Otieno", "id_number", "12345678"),
                        ("Peter Kamau Njoroge", "role", "Director")]:
            s.add(CompanyFact(company_id=cid, version=1, entity_type="person", entity_name=e, attribute=a, value=v, document_id=None, page=None,
                              excerpt="", verified_quote=False))
        # a CV in a company profile: the person on page 4, an employer-and-role block on page 5 (read as a "person")
        d = Document(owner_type="company", owner_id=cid, filename="profile.pdf", path="/nonexistent", sha256="0" * 64, page_count=6)
        s.add(d)
        s.flush()
        for e, a, v, pg in [("Alexander Kimani Kanyi", "qualification", "BSc Civil Engineering", 4),
                            ("Alexander Kimani Kagyi", "registration", "Registered Engineer", 2),
                            ("Adrian Kenya Ltd BTS Rollout Project Manager", "role", "BTS Rollout Project Manager", 5),
                            ("Adrian Kenya Ltd BTS Rollout Project Manager", "project", "KPLC Powerline Safaricom BTS Rollout (2016-2019)", 5)]:
            s.add(CompanyFact(company_id=cid, version=1, entity_type="person", entity_name=e, attribute=a, value=v, document_id=d.id,
                              page=pg, excerpt="", verified_quote=False))
    from app import kgraph
    kgraph.sync_entities(cid)
    with session_scope() as s:
        ppl = {p["name"]: p for p in cvmod.people(s, cid)}
    mary, peter = ppl["Mary Achieng Otieno"], ppl["Peter Kamau Njoroge"]
    assert not any("Ltd" in n for n in ppl)  # an employer-and-role block is not a person
    alex = ppl["Alexander Kimani Kanyi"]
    assert "Alexander Kimani Kagyi" in alex["possibly_same"]
    with fitz.open(stream=client.get(f"/companies/{cid}/people/{alex['id']}/cv.pdf").content, filetype="pdf") as d:
        t = " ".join(p.get_text() for p in d)
    assert "EMPLOYMENT HISTORY" in t and "Adrian Kenya Ltd" in t and "KPLC Powerline Safaricom" in t
    assert mary["position"] == "Site Engineer" and not mary["corporate_only"]
    # 1.8.1: a corporate officer is complete with the office on record — technical evidence is not asked of them
    assert peter["corporate_only"] and not peter["missing"]
    raw = client.get(f"/companies/{cid}/people/{mary['id']}/cv.pdf?review=1")  # the internal review copy lists evidence to add
    assert raw.status_code == 200
    with fitz.open(stream=raw.content, filetype="pdf") as d:
        text = " ".join(p.get_text() for p in d)
    assert "BSc Civil Engineering" in text and "EBK A-1234" in text and "11 years' experience" in text
    assert "12345678" not in text  # identity numbers never go on a CV
    assert "EVIDENCE TO ADD" in text and "2019-present" in text and "Project experience naming this person" in text
    assert "Personnel &amp; CVs" in client.get(f"/companies/{cid}/people").text or "Personnel" in client.get(f"/companies/{cid}/people").text
    # branding applies to the CV; it is an administrator's setting
    assert client.post(f"/companies/{cid}/branding", data={"primary": "#203E69", "accent": "#75A9D9"}, follow_redirects=False).status_code == 303
    with session_scope() as s:
        assert s.get(Company, cid).branding["primary"] == "#203E69"


def test_tender_security_from_an_external_provider():
    """The issued guarantee is uploaded to the workspace and replaces the placeholder; no live provider is assumed."""
    from app.models import Job
    with session_scope() as s:
        jobs = [(j.id, s.get(Company, j.company_id).org_id) for j in s.query(Job).order_by(Job.id)]
    hit = None
    for jid, org in jobs:
        try:
            exam, _ = sub.examine(jid, org)
        except Exception:  # noqa: BLE001
            continue
        if exam.get("security") and exam["security"].get("required"):
            hit = (jid, org, exam)
            break
    if not hit:
        pytest.skip("no workspace in this run requires tender security")
    jid, org, exam = hit
    assert any(f["key"] == "guarantee" and "external provider" in f["message"] for f in exam["findings"])
    assert client.post(f"/jobs/{jid}/submission/security", files={"file": ("guarantee.txt", b"not a pdf", "text/plain")}).status_code == 409
    r = client.post(f"/jobs/{jid}/submission/security", files={"file": ("bank-guarantee.pdf", pdf("BANK GUARANTEE\nAmount KES 2,000,000"), "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303
    exam, blobs = sub.examine(jid, org, include_bytes=True)
    assert exam["security"]["document"] and exam["security"]["filename"] == "bank-guarantee.pdf"
    assert not any(f["key"] == "guarantee" for f in exam["findings"])
    secs = sub.section_inputs(exam, blobs, [], sub.default_options(exam))
    assert secs["security"] and secs["security"][0]["key"] == "security"


def test_technical_exports_and_cost_reconciliation():
    import io as _io
    import shutil
    import openpyxl
    from app.models import TechnicalRevision
    with session_scope() as s:
        row = s.query(TechnicalRevision).order_by(TechnicalRevision.id.desc()).first()
        if not row:
            pytest.skip("no technical proposal in this run")
        jid = row.job_id
    r = client.get(f"/jobs/{jid}/technical/programme.xlsx")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(_io.BytesIO(r.content))
    assert {"Programme", "Work packages", "Resources", "Cash flow", "Findings"} <= set(wb.sheetnames)
    assert wb["Programme"].max_row > 2
    from app import technical_studio as ts
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
    st = ts.state(jid, org)
    rec = st["result"]["cost_reconciliation"]
    from decimal import Decimal
    total, inpk, outpk = (Decimal(rec[k]) for k in ("boq_priced_total", "in_packages", "priced_not_in_a_package"))
    assert abs(total - inpk - outpk) < Decimal("1")  # every priced shilling is either phased or reported as unmapped
    phased = sum(Decimal(v) for v in st["result"]["phased_cost"].values())
    assert abs(phased - inpk) < Decimal("1")
    if shutil.which("soffice") or shutil.which("libreoffice"):
        pdf_ = client.get(f"/jobs/{jid}/technical/proposal.pdf")
        assert pdf_.status_code == 200 and pdf_.content[:5] == b"%PDF-"
        if os.getenv("SAVE_TECH_PDF"):
            open(os.environ["SAVE_TECH_PDF"], "wb").write(pdf_.content)


def test_designed_document_grand_summary_equals_the_priced_total():
    from app import document_design as dd
    from app.models import QsRun
    with session_scope() as s:
        run = s.query(QsRun).filter(QsRun.status == "completed", QsRun.service_id.isnot(None)).order_by(QsRun.id.desc()).first()
        if not run:
            pytest.skip("no priced bill in this run")
        sid, total = run.service_id, run.total
    bills = dd.bills_from_items(qs.items(sid))
    assert bills and abs(sum(a for _, a, _ in bills) - float(total)) < 1.0
