"""ONE STUDIO build 3: Company Vault and Evidence Manager.

Runs after the pipeline tests (file order) and uses their workspace. Dates are judged against a fixed 'today' so the
test does not age.
"""
import os
from datetime import date

from fastapi.testclient import TestClient

from app import auth, evidence
from app.config import settings
from app.db import session_scope
from app.main import app
from app.models import Document, EvidenceLink, EvidenceRef, EvidenceRequest, Job, TenderFact
from tests.test_pipeline import client

TODAY = date(2026, 11, 28)


def test_reading_type_dates_and_rules():
    t, why = evidence.classify("TCC_2026.pdf", ["KENYA REVENUE AUTHORITY\nTAX COMPLIANCE CERTIFICATE\nDate of Issue: 10/01/2026"])
    assert t == "tax_compliance" and why
    d = evidence.read_dates(["Certificate No: NCA/2026/0451\nThis certificate is valid until 1st December 2026"])
    assert d["expires_on"] == date(2026, 12, 1) and d["doc_ref"] == "NCA/2026/0451"
    assert evidence.read_dates(["Date of issue: 10 Jan 2026"])["issued_on"] == date(2026, 1, 10)
    assert evidence.derived_expiry("tax_compliance", date(2026, 1, 10)) == date(2027, 1, 9)   # 12 months
    assert evidence.derived_expiry("business_permit", date(2025, 2, 1)) == date(2025, 12, 31)  # calendar year
    assert evidence.derived_expiry("certificate_of_incorporation", date(2010, 5, 5)) is None    # does not expire
    assert evidence.max_age_months("Copy of CR12 not older than six (6) months") == 6
    assert evidence.max_age_months("CR12 not older than 1 year") == 12
    assert evidence.requirement_types("Valid Tax Compliance Certificate") == (["tax_compliance"], None)
    assert evidence.requirement_types("NCA registration certificate NCA 4 and above")[0] == ["nca_registration"]
    assert evidence.requirement_types("Tender security of KES 2,000,000 in the form of a bank guarantee") == ([], "tender_security")
    assert evidence.classify("photo.pdf", ["nothing recognisable here"]) == (None, "")


class _by_start(dict):
    """Requirements looked up by the start of their wording."""
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def __getitem__(self, k):
        return next(r for r in self.rows if r["text"].startswith(k))


def _doc(cid, name, text, **kw):
    path = os.path.join(settings.storage_dir, "company", str(cid), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(text)
    with session_scope() as s:
        import hashlib
        d = Document(owner_type="company", owner_id=cid, filename=name, path=path, sha256=hashlib.sha256(name.encode()).hexdigest(),
                     page_count=1, pages=[text],
                     status="extracted", **kw)
        s.add(d)
        s.flush()
        return d.id


def test_evidence_for_a_tender():
    with session_scope() as s:
        job = s.query(Job).order_by(Job.id).first()
        jid, cid, tid = job.id, job.company_id, job.tender_id
        for k in ("mandatory_requirements", "closing_date"):
            s.query(TenderFact).filter_by(tender_id=tid, key=k).delete()
        s.add(TenderFact(tender_id=tid, key="closing_date", value="15/01/2027", page=2))
        s.add(TenderFact(tender_id=tid, key="mandatory_requirements", page=38, value=(
            "Copy of certificate of incorporation; Valid Tax Compliance Certificate; Copy of CR12 not older than six (6) months; "
            "NCA registration certificate NCA 4 and above; Valid single business permit; AGPO certificate; "
            "Tender security of KES 2,000,000; Evidence of ISO 9001 certification")))
    _doc(cid, "incorporation.txt", "CERTIFICATE OF INCORPORATION ... incorporated under the Companies Act")
    _doc(cid, "TCC.txt", "TAX COMPLIANCE CERTIFICATE\nDate of Issue: 10/01/2026")                  # valid to 9 Jan 2027
    _doc(cid, "cr12.txt", "CR12 company officials and shareholding. Dated: 01/01/2026")           # older than 6 months at closing
    nca = _doc(cid, "nca.txt", "NATIONAL CONSTRUCTION AUTHORITY NCA 4 Valid until 01/12/2026")     # expires before closing
    _doc(cid, "permit.txt", "COUNTY GOVERNMENT SINGLE BUSINESS PERMIT. Date of issue: 01/02/2025")  # expired 31 Dec 2025
    iso = _doc(cid, "quality-cert.txt", "ISO 9001:2015 certificate of conformity")

    a = evidence.assess(jid, today=TODAY)
    st = _by_start(a["rows"])
    assert a["closing"] == date(2027, 1, 15)
    assert st["Copy of certificate of i"]["status"] == "satisfied"
    assert st["Valid Tax Compliance Cer"]["status"] == "expiring"  # 9 Jan 2027 is before the 15 Jan closing
    cr12 = st["Copy of CR12 not older t"]
    notes = {d["filename"]: d for d in cr12["docs"]}
    assert notes["cr12.txt"]["state"] == "expired" and "older than 6 months" in notes["cr12.txt"]["note"]
    undated = [d for d in cr12["docs"] if d["filename"] != "cr12.txt"]  # the pipeline fixture's CR12 has no date
    assert all(d["state"] == "check" for d in undated) and cr12["status"] in ("expired", "check")
    assert st["NCA registration certifi"]["status"] == "expiring"
    assert st["Valid single business p"]["status"] == "expired"
    assert st["AGPO certificate"]["status"] == "missing"
    assert st["Tender security of KES "]["status"] == "elsewhere"
    assert st["Evidence of ISO 9001 cer"]["status"] == "unmatched"
    assert not a["ready"]

    # decisions: AGPO not applicable (not a special group), the ISO certificate linked by hand
    agpo = st["AGPO certificate"]["key"]
    iso_key = st["Evidence of ISO 9001 cer"]["key"]
    assert client.post(f"/jobs/{jid}/evidence/link", data={"req_key": agpo, "document_id": "na", "note": "not AGPO"},
                       follow_redirects=False).status_code == 303
    client.post(f"/jobs/{jid}/evidence/link", data={"req_key": iso_key, "document_id": str(iso)})
    # the NCA certificate is renewed: the person confirms the new expiry in the vault
    client.post(f"/documents/{nca}/vault", data={"doc_type": "nca_registration", "doc_ref": "NCA/2027/1", "issued_on": "2026-12-01",
                                                 "expires_on": "2027-11-30"})
    a = evidence.assess(jid, today=TODAY)
    st = _by_start(a["rows"])
    assert st["AGPO certificate"]["status"] == "not_applicable"
    assert st["Evidence of ISO 9001 cer"]["status"] == "permanent" or st["Evidence of ISO 9001 cer"]["status"] in ("check", "satisfied")
    assert st["NCA registration certifi"]["status"] == "satisfied"
    with session_scope() as s:
        lk = s.query(EvidenceLink).filter_by(job_id=jid, req_key=iso_key).one()
        assert lk.evidence_ref_id and s.get(EvidenceRef, lk.evidence_ref_id).document_id == iso  # the shared evidence contract
        assert s.get(Document, nca).type_method == "confirmed"

    # requests: the gaps become things to ask for; a person's status survives; resolved when the gap closes
    reqs = {q.title: q for q in evidence.sync_requests(jid, a)}
    assert "CR12 (company officials and shareholding)" in reqs and "AGPO certificate" not in reqs
    permits = [t for t in reqs if "permit" in t.lower()]
    assert permits == ["Single business permit / trade licence"]  # one request, whichever part of ONE STUDIO asked
    q = reqs["CR12 (company officials and shareholding)"]
    client.post(f"/jobs/{jid}/evidence/requests/{q.id}", data={"status": "requested", "note": "asked Jane"})
    reqs = {q.title: q for q in evidence.sync_requests(jid, evidence.assess(jid, today=TODAY))}
    assert reqs["CR12 (company officials and shareholding)"].status == "requested"
    _doc(cid, "cr12-new.txt", "CR12 company officials and shareholding. Dated: 20/11/2026")
    reqs = {q.title: q for q in evidence.sync_requests(jid, evidence.assess(jid, today=TODAY))}
    cr = next(r for r in evidence.assess(jid, today=TODAY)["rows"] if r["text"].startswith("Copy of CR12"))
    assert cr["status"] == "satisfied"  # the new, dated CR12 is within 6 months of closing
    assert reqs["CR12 (company officials and shareholding)"].status == "resolved"

    # pages
    page = client.get(f"/jobs/{jid}/evidence").text
    assert "Requirements met" in page and "AGPO certificate" in page and "not applicable" in page
    v = client.get(f"/companies/{cid}/vault").text
    assert "Company Vault" in v and "TCC.txt" in v and "2027-01-09" in v  # expiry worked out from the issue date

    # another organisation sees none of it
    if not auth.authenticate("ev@other.example", "evidence-long-password"):
        auth.create_owner("ev@other.example", "evidence-long-password", "E", "Org Evidence")
    o = TestClient(app)
    o.post("/login", data={"email": "ev@other.example", "password": "evidence-long-password"})
    assert o.get(f"/jobs/{jid}/evidence").status_code == 404
    assert o.get(f"/companies/{cid}/vault").status_code == 404
    assert o.post(f"/documents/{nca}/vault", data={"doc_type": "cv"}).status_code == 404
    with session_scope() as s:
        assert s.get(Document, nca).doc_type == "nca_registration"


BUNDLE = [
    "PAVICON (K) LIMITED Company Profile. About us: we are NCA 2 registered and hold a valid tax compliance certificate.",
    "CONTENTS 1. Certificate of incorporation 2. Tax compliance certificate 3. National Construction Authority 4. CR12",
    "REPUBLIC OF KENYA CERTIFICATE OF INCORPORATION No. PVT-123 is incorporated under the Companies Act",
    "KENYA REVENUE AUTHORITY TAX COMPLIANCE CERTIFICATE Date of Issue: 10/01/2026",
    "NATIONAL CONSTRUCTION AUTHORITY Contractor registration certificate NCA 2 valid until 30/06/2027",
    "Conditions of registration (continued from the previous page)",
    "CR12 company officials and shareholding. Dated: 20/11/2026. Certificate of incorporation PVT-123",
    "Our projects: market stalls, roads. NCA works category.",
]


def test_certificates_inside_a_bundled_profile():
    assert evidence.find_sections(BUNDLE) == [("certificate_of_incorporation", 3, 3), ("tax_compliance", 4, 4),
                                              ("nca_registration", 5, 5), ("cr12", 7, 7)]
    with session_scope() as s:
        cid = s.query(Job).order_by(Job.id).first().company_id
    did = _doc(cid, "PAVICON COMPANY PROFILE 2026.pdf", "x")
    with session_scope() as s:
        d = s.get(Document, did)
        d.pages, d.page_count = BUNDLE, len(BUNDLE)
    page = client.get(f"/companies/{cid}/vault").text
    assert "Tax Compliance Certificate — PAVICON COMPANY PROFILE 2026.pdf p4" in page and "A certificate inside it" in page
    with session_scope() as s:
        secs = {x.doc_type: x for x in s.query(Document).filter_by(owner_type="company_section", parent_id=did).all()}
        assert set(secs) == {"certificate_of_incorporation", "tax_compliance", "nca_registration", "cr12"}
        assert secs["tax_compliance"].expires_on == "2027-01-09" and secs["nca_registration"].expires_on == "2027-06-30"
        assert secs["cr12"].issued_on == "2026-11-20"
        assert s.get(Document, did).sections_scanned
        # the Forms engine reads company documents only: sections never reach fact extraction or document search
        assert not s.query(Document).filter_by(owner_type="company", parent_id=did).count()
        tcc_id = secs["tax_compliance"].id
    client.get(f"/companies/{cid}/vault")  # scanned once: no duplicates on the next visit
    with session_scope() as s:
        assert s.query(Document).filter_by(owner_type="company_section", parent_id=did).count() == 4
    # the person adds a certificate the reader missed (here: page 6), then removes it again
    r = client.post(f"/documents/{did}/sections", data={"doc_type": "agpo", "first": 6, "last": 6}, follow_redirects=False)
    assert "Added" in r.headers["location"]
    assert client.post(f"/documents/{did}/sections", data={"doc_type": "agpo", "first": 9}).status_code == 400
    with session_scope() as s:
        agpo = s.query(Document).filter_by(owner_type="company_section", parent_id=did, doc_type="agpo").one()
        assert agpo.type_method == "confirmed"
        agpo_id = agpo.id
    client.post(f"/documents/{agpo_id}/remove-section")
    with session_scope() as s:
        assert s.get(Document, agpo_id) is None
    # a section satisfies a requirement like any document
    with session_scope() as s:
        jid = s.query(Job).order_by(Job.id).first().id
    rows = evidence.assess(jid, today=TODAY)["rows"]
    tax = next(r for r in rows if r["text"].startswith("Valid Tax Compliance"))
    assert any(d["id"] == tcc_id for d in tax["docs"])
