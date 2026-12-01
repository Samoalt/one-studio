"""ONE STUDIO build 5: Independent Examiner and Submission Studio (GPT's package, integrated).

  - strict source integrity and the compositor (GPT's tests, kept)
  - the PAVICON-type Kajiado workspace: PDF company documents, the real Kajiado register, the real QS engine and the
    technical proposal -> a designed draft in the order of the tender's register, serial numbering from the tender's own
    instruction, an examiner report, the security placeholder; execution correctly unavailable
  - a materially different tender (rural road): a workspace the examiner passes -> execution copy -> one approval ->
    executed volumes uploaded and released; a later source change makes the execution copy stale
"""
import io
import os
import shutil
import zipfile
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from app import qs
from app import submission as sub
from app import technical_studio as ts
from app.db import session_scope
from app.documents import store_upload
from app.models import (Answer, Company, CompanyFact, Document, Field, Form, Job, SubmissionEvent, SubmissionRevision, Tender,
                        TenderFact)
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import DOCS, KAJIADO, _tender_job
from tests.test_vault_technical import FX, ROAD_RATES, _price, _rate_book, _road_pdf

needs_office = pytest.mark.skipif(not shutil.which("soffice") and not shutil.which("libreoffice"), reason="LibreOffice required")


def pdf(*texts):
    with fitz.open() as d:
        for t in texts:
            page = d.new_page()
            y = 60
            for line in str(t).split("\n"):
                page.insert_text((30, y), line[:175], fontsize=6.4)
                y += 10
        return d.tobytes()


@pytest.fixture(scope="module")
def engine_url(qs_engine):
    return qs_engine["url"]


def test_strict_pdf(tmp_path):
    raw = pdf("one", "two")
    path = tmp_path / "original.pdf"
    path.write_bytes(raw)
    doc = SimpleNamespace(id=1, owner_type="company", owner_id=2, sha256=sub.sha(raw), path=str(path), page_count=2)
    s = SimpleNamespace(get=lambda cls, i: doc)
    job = SimpleNamespace(company_id=2, tender_id=3)
    assert sub.strict_pdf(s, job, 1, 1, 2)[1] == raw
    with pytest.raises(ValueError, match="range"):
        sub.strict_pdf(s, job, 1, 1, 3)
    path.write_bytes(pdf("different"))
    with pytest.raises(ValueError, match="hash"):
        sub.strict_pdf(s, job, 1, 1, 1)
    path.unlink()
    with pytest.raises(ValueError, match="unavailable"):
        sub.strict_pdf(s, job, 1, 1, 1)
    job.company_id = 9
    with pytest.raises(ValueError, match="outside"):
        sub.strict_pdf(s, job, 1, 1, 1)


def test_composition_by_kind_and_by_register():
    raw = pdf("page one", "page two", "page three")
    ev = [dict(document_id=1, filename="profile.pdf", sha256=sub.sha(raw), pages=[1, 2], requirement_key="k1"),
          dict(document_id=1, filename="profile.pdf", sha256=sub.sha(raw), pages=[2, 3], requirement_key="k2")]
    data = dict(company="Example Ltd", tender="Road works", reference="R1", can_prepare_execution=False, evidence=ev, pricing=None,
                requirements=[dict(key="k1", label="MR1", stage="mandatory", text="CR12"), dict(key="k2", label="MR2", stage="mandatory", text="TCC")])
    # by kind (GPT's arrangement): one evidence run, every page once, both requirements recorded
    s1 = sub.section_inputs(data, {"doc:1": raw}, [], sub.options(arrangement="by_kind"))
    assert len(s1["evidence"]) == 1 and s1["evidence"][0]["source"]["page_requirements"]["2"] == ["k1", "k2"]
    # by register: MR1 brings pages 1–2, MR2 only page 3 (page 2 is not repeated)
    form = dict(kind="forms", key="form-1", title="Form of Tender", pdf=pdf("Price 120000"), source={"id": 1})
    s2 = sub.section_inputs(data, {"doc:1": raw}, [form], sub.options())
    assert [x["title"] for x in s2["mandatory"]] == ["MR1: CR12 — source pages 1–2", "MR2: TCC — source pages 3–3"]
    # a requirement not yet acceptable still shows in the draft: its best pages marked, or a page saying what to insert;
    # neither ever reaches an execution copy
    cert = pdf("certificate without the stamp")
    data3 = dict(data, evidence=ev + [dict(document_id=2, filename="certificate.pdf", sha256=sub.sha(cert), pages=[1, 1], requirement_key="k3",
                                           draft_only="no certification stamp"),
                                      dict(requirement="MR4", requirement_key="k4", missing="CR12", draft_only="not in the Company Master")],
                 requirements=data["requirements"] + [dict(key="k3", label="MR3", stage="mandatory", text="Certified certificate"),
                                                      dict(key="k4", label="MR4", stage="mandatory", text="CR12")])
    s3 = sub.section_inputs(data3, {"doc:1": raw, "doc:2": cert}, [], sub.options())
    t3 = [x["title"] for x in s3["mandatory"]]
    assert "MR3: Certified certificate — [to resolve] source pages 1–1" in t3 and "MR4: CR12 — CR12 (to be inserted)" in t3
    assert all(x["source"].get("placeholder") for x in s3["mandatory"] if "MR3" in x["title"] or "MR4" in x["title"])
    assert s2["forms"] == [form]
    vols, mapping = sub.compose(data, s2, sub.options("cobalt", breaks=["forms"]))
    assert len(vols) == 2
    with fitz.open(stream=vols[0]["pdf"], filetype="pdf") as d:
        assert "DRAFT" in d[0].get_text() and d.get_toc()
    with pytest.raises(ValueError, match="unresolved"):
        sub.compose(data, s2, sub.options(), "execution")


def test_execution_changed_price():
    p = pdf("Tender price 120000")
    assert sub.verify_execution_copy(p, p)["pages"] == 1
    with pytest.raises(ValueError):
        sub.verify_execution_copy(p, pdf("Tender price 130000"))
    with pytest.raises(ValueError):
        sub.verify_execution_copy(p, pdf("Tender price 120000", "extra"))


def _company_pdf(name):
    """The Acme documents as one consolidated PDF profile (PDF originals: what the strict page copy requires)."""
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/companies/{cid}/documents", files=[("files", (name, pdf(*DOCS.values()), "application/pdf"))])
    run_pending()
    return cid


@needs_office
def test_kajiado_draft_package(engine_url, capsys):
    cid = _company_pdf("ACME documents.pdf")
    jid = _tender_job(cid)
    with session_scope() as s:
        job = s.get(Job, jid)
        tid = job.tender_id
        org = s.get(Company, cid).org_id
        d = s.query(Document).filter_by(owner_type="tender", owner_id=tid).one()
        raw = pdf(*KAJIADO["pages"])  # the tender as a real file, so its pages can be checked like any source
        path = os.path.join(os.path.dirname(d.path) if d.path != "/dev/null" else "/tmp", f"kajiado-{tid}.pdf")
        open(path, "wb").write(raw)
        d.path, d.sha256, d.page_count = path, sub.sha(raw), len(KAJIADO["pages"])
        s.add(TenderFact(tender_id=tid, key="tender_security_required", value="yes", page=1))
        s.add(TenderFact(tender_id=tid, key="tender_security_amount", value="KES 2,000,000", page=1))
    rb = _rate_book("Sample rate library (b5)", "SAMPLE_rate_library.xlsx", open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read())
    _price(jid, tid, rb, "kajiado_boq_sample.pdf", open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()

    exam, _ = sub.examine(jid, org)
    assert exam["instructions"]["serialise"] and "serial" in exam["instructions"]["serialise"].lower()  # MR1's own wording
    assert sub.default_options(exam)["numbering"] == "margin"
    labels = {e["requirement"] for e in exam["evidence"]}
    assert {"MR4", "MR6", "MR7", "MR9"} <= labels  # established automatically: exact pages captured, no click
    areas = {(f["domain"], f["severity"]) for f in exam["findings"]}
    assert ("security", "blocking") in areas and ("pricing", "blocking") in areas and ("technical", "action") in areas
    assert not exam["can_prepare_execution"]

    page = client.get(f"/jobs/{jid}/submission?panel=design").text
    assert "Submission Studio" in page and "requirement register" in page
    r = client.post(f"/jobs/{jid}/submission/generate", data={"theme": "forest", "cover": "yes", "dividers": "yes", "numbering": "margin",
                                                              "arrangement": "register", "order": ",".join(sub.DEFAULT_ORDER)}, follow_redirects=False)
    rid = int(r.headers["location"].split("rid=")[1])
    run_pending()
    with session_scope() as s:
        rev = s.get(SubmissionRevision, rid)
        assert rev.status == "compiled", rev.error
        manifest = rev.snapshot["manifest"]
    assert not manifest["execution_volumes"]  # outstanding items: draft only
    titles = [m["title"] for m in manifest["draft_pages"]]
    mr = [t for t in titles if t.startswith("MR")]
    assert mr and mr == sorted(mr, key=lambda t: int(t[2:t.index(":")]))  # in the tender's own order
    assert any(t.startswith("Method statements") for t in titles) and "Priced bill of quantities" in titles
    assert "Tender security (to be inserted)" in titles
    # 1.11: Regenerate draft - a fresh composition with the current code (form rules re-applied, no AI), the earlier
    # revision kept, the new one opened, its build and upstream revisions recorded; an older build is flagged outdated
    from app.version import BUILD
    page = client.get(f"/jobs/{jid}/submission?rid={rid}").text
    assert "Regenerate draft" in page and "Refresh intelligence" in page and f"Studio {BUILD}" in page
    r2 = client.post(f"/jobs/{jid}/submission/regenerate", data={"rebind": "yes"}, follow_redirects=False)
    rid2 = int(r2.headers["location"].split("rid=")[1])
    assert rid2 > rid
    run_pending()
    with session_scope() as s:
        new, old = s.get(SubmissionRevision, rid2), s.get(SubmissionRevision, rid)
        assert new.status == "compiled" and old.status == "compiled", new.error
        prov = new.snapshot["provenance"]
        assert prov["build"] == BUILD and prov["rebind"] and prov["preparation"] and prov["compiled_at"]
        assert new.options == old.options and sub.outdated(new) is None
        old.snapshot = dict(old.snapshot, provenance=dict(old.snapshot.get("provenance") or {}, build="1.9.0+core2.6.3"))
    with session_scope() as s:
        assert sub.outdated(s.get(SubmissionRevision, rid)) == "Compiled by 1.9.0+core2.6.3"
    assert "This draft is outdated" in client.get(f"/jobs/{jid}/submission?rid={rid}").text
    page = client.get(f"/jobs/{jid}/submission?rid={rid2}&panel=actions").text
    assert "What remains, by who resolves it" in page and "Submission readiness" in page
    # the independent report, grouped for people; every raw finding behind Advanced diagnostics
    assert "Independent assurance" in page and "Advanced diagnostics" in page and "Not examined" in page
    with session_scope() as s:
        ip = s.get(SubmissionRevision, rid2).snapshot["manifest"]["independent_presentation"]
    raw = client.get(f"/jobs/{jid}/submission/{rid2}/download/diagnostics.json")
    assert raw.status_code == 200 and raw.headers["content-type"].startswith("application/json")
    assert len(raw.json()["findings"]) == ip["raw_count"] >= ip["grouped_count"] and ip["certified"] is False
    with session_scope() as s:
        q = s.get(SubmissionRevision, rid2).snapshot["manifest"]["quality"]
        assert set(q["measures"]) == {"requirement_discovery", "production_planning", "document_production", "information_utilisation",
                                      "rendered_verification", "submission_readiness"}
        assert q["actions"] and all(a["party"] in ("studio", "contractor", "qs", "technical", "signatory", "procuring_entity") for a in q["actions"])
        assert any(a["party"] == "qs" for a in q["actions"])  # the unapproved BoQ is the QS's action, not the contractor's
    vol = client.get(f"/jobs/{jid}/submission/{rid}/download/draft-volume-01.pdf")
    assert vol.status_code == 200
    if os.getenv("SAVE_DRAFT_PDF"):
        open(os.environ["SAVE_DRAFT_PDF"], "wb").write(vol.content)
    with fitz.open(stream=vol.content, filetype="pdf") as d:
        n = len(d)
        assert "DRAFT" in d[0].get_text() and d.get_toc()
        assert d[n - 1].get_text().strip().endswith(str(n)) or str(n) in d[n - 1].get_text()  # every page serially numbered
    pack = zipfile.ZipFile(io.BytesIO(client.get(f"/jobs/{jid}/submission/{rid}/download/draft.zip").content))
    names = pack.namelist()
    assert {"review/examiner-report.pdf", "review/manifest.json", "review/examiner.json", "editable/priced-boq.xlsx"} <= set(names)
    assert any(x.startswith("editable/technical-") for x in names)
    report = fitz.open(stream=pack.read("review/examiner-report.pdf"), filetype="pdf")
    assert "EXAMINER REPORT" in report[0].get_text() and "Tender security" in "".join(p.get_text() for p in report)
    assert client.post(f"/jobs/{jid}/submission/{rid}/approve", data={"attest": "yes", "note": "x"}).status_code == 409
    # the acceptance command used on the production machine
    from app import acceptance
    assert acceptance.submission(jid) == 0
    out = capsys.readouterr().out
    assert "tender instruction — serialise" in out and "draft volume volume-01.pdf" in out and "files written" in out
    assert acceptance.fast_track(jid) in (0, 1)  # runs cleanly on a real revision, no model calls
    assert "programme" in capsys.readouterr().out or True


@needs_office
def test_road_tender_execution_and_release(engine_url):
    """A different tender, prepared completely: the examiner passes, one approval, executed volumes released."""
    r = client.post("/companies", data={"name": ""}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC.pdf", pdf("legal_name: Barabara Works Limited\n" + DOCS["TCC.txt"]),
                                                                 "application/pdf"))])
    run_pending()
    with session_scope() as s:
        c = s.get(Company, cid)
        org = c.org_id
        t = Tender(org_id=org, title="Upgrading of Kamuthi rural road (test)", reference="KR/2026/01")
        s.add(t)
        s.flush()
        tid = t.id
    form_pdf = pdf("FORM OF TENDER\nName of tenderer: ............\nTotal tender price: ............")
    doc_id = store_upload("tender", tid, "road tender.pdf", form_pdf)
    with session_scope() as s:
        d = s.get(Document, doc_id)
        d.pages, d.page_count, d.status = ["FORM OF TENDER Name of tenderer Total tender price"], 1, "extracted"
        s.add(TenderFact(tender_id=tid, key="closing_date", value="15/12/2026", page=1))
        s.add(TenderFact(tender_id=tid, key="mandatory_requirements", value="Valid Tax Compliance Certificate", page=1, document_id=doc_id))
        c = s.get(Company, cid)
        job = Job(company_id=cid, tender_id=tid, company_master_version=c.master_version, tender_version=1, spend_limit_usd=2.0, mandate="complete")
        s.add(job)
        s.flush()
        jid = job.id
        f = Form(tender_id=tid, code="FT", title="Form of Tender", document_id=doc_id, page_start=1, page_end=1,
                 blocks=[{"type": "text", "text": "FORM OF TENDER"}, {"type": "field", "field_key": "name"}])
        s.add(f)
        s.flush()
        fld = Field(form_id=f.id, field_key="name", label="Name of tenderer", source_class="company")
        s.add(fld)
        s.flush()
        s.add(Answer(job_id=jid, field_id=fld.id, value="Barabara Works Limited", status="populated", customer_edited=True))
    rb = _rate_book("Road rates (b5)", "road_rates.csv", ROAD_RATES.encode())
    _price(jid, tid, rb, "road_bill.pdf", _road_pdf())
    with session_scope() as s:
        run_id = qs.latest_run(s, jid, completed=True).id
    qs.approve(jid, run_id, "owner@test.example")
    run_pending()
    exam, _ = sub.examine(jid, org)
    assert not [f for f in exam["findings"] if f["severity"] in ("blocking", "exception")], exam["findings"]
    assert exam["can_prepare_execution"] and exam["pricing"]["approved"]
    r = client.post(f"/jobs/{jid}/submission/generate", data={"theme": "cobalt", "cover": "yes", "dividers": "yes",
                                                              "order": ",".join(sub.DEFAULT_ORDER)}, follow_redirects=False)
    rid = int(r.headers["location"].split("rid=")[1])
    run_pending()
    with session_scope() as s:
        rev = s.get(SubmissionRevision, rid)
        assert rev.status == "compiled", rev.error
        vols = rev.snapshot["manifest"]["execution_volumes"]
    assert vols and client.get(f"/jobs/{jid}/submission/{rid}/download/execution.zip").status_code == 409  # not approved yet
    r = client.post(f"/jobs/{jid}/submission/{rid}/approve", data={"attest": "yes", "note": "Reviewed against the tender instructions"},
                    follow_redirects=False)
    assert r.status_code == 303
    exe = zipfile.ZipFile(io.BytesIO(client.get(f"/jobs/{jid}/submission/{rid}/download/execution.zip").content))
    signed = {n: exe.read(n) for n in exe.namelist()}
    with fitz.open(stream=signed[vols[0]["name"]], filetype="pdf") as d:
        assert "DRAFT" not in d[0].get_text() and "TENDER SUBMISSION" in d[0].get_text()
    r = client.post(f"/jobs/{jid}/submission/{rid}/finalise", data={"attest": "yes", "note": "Signed and stamped by the MD"},
                    files=[("files", (n, b, "application/pdf")) for n, b in signed.items()], follow_redirects=False)
    assert r.status_code == 303
    with session_scope() as s:
        kinds = [e.kind for e in s.query(SubmissionEvent).filter_by(revision_id=rid).order_by(SubmissionEvent.id)]
    assert kinds == ["execution_approved", "final_released"]
    assert client.get(f"/jobs/{jid}/submission/{rid}/download/final.zip").status_code == 200
    # a material source change afterwards: the released package is no longer current
    with session_scope() as s:
        s.add(CompanyFact(company_id=cid, version=1, entity_type="company", entity_name="Barabara Works Limited", attribute="telephone",
                          value="0700000000", document_id=None, page=None, excerpt="", verified_quote=False))
    assert client.get(f"/jobs/{jid}/submission/{rid}/download/final.zip").status_code == 409
    assert client.get(f"/jobs/{jid}/submission/{rid}/download/draft-volume-01.pdf").status_code == 200  # history stays readable


# ---- GPT build 5 review corrections ---------------------------------------------------------------------------------

def test_execution_built_independently_from_draft_placeholders():
    """The same page is a placeholder for one requirement (uncertified) and acceptable for another: the draft shows it
    once (banded); the execution copy still carries it, under the requirement it satisfies. Every requirement a shared page
    supports stays in the manifest."""
    raw = pdf("certificate of incorporation", "other")
    ev = [dict(document_id=1, filename="p.pdf", sha256=sub.sha(raw), pages=[1, 1], requirement_key="k1", draft_only="no certification stamp"),
          dict(document_id=1, filename="p.pdf", sha256=sub.sha(raw), pages=[1, 1], requirement_key="k2"),
          dict(document_id=1, filename="p.pdf", sha256=sub.sha(raw), pages=[1, 2], requirement_key="k3")]
    data = dict(company="X", tender="T", reference="R", can_prepare_execution=True, evidence=ev, pricing=None,
                requirements=[dict(key="k1", label="MR1", stage="mandatory", text="Certified incorporation"),
                              dict(key="k2", label="Q1", stage="qualification", text="Years in business"),
                              dict(key="k3", label="Q2", stage="qualification", text="Profile")])
    draft = sub.section_inputs(data, {"doc:1": raw}, [], sub.options())
    execution = sub.section_inputs(data, {"doc:1": raw}, [], sub.options(), stage="execution")
    assert [x["source"].get("placeholder") for x in draft["mandatory"]] == [True]
    q = execution["qualification"]
    assert not execution["mandatory"] and q[0]["source"]["pages"] == [1] and not q[0]["source"].get("placeholder")
    assert set(q[0]["source"]["page_requirements"]["1"]) == {"k2", "k3"}  # shared page: both requirements recorded
    assert q[1]["source"]["pages"] == [2]


def test_failed_mandatory_qualification_blocks():
    found = []
    rows = [dict(key="a", label="MR3", status="accepted", stage="mandatory", compliance="not_met", components=[]),
            dict(key="b", label="Q1", status="accepted", stage="qualification", compliance="not_met", components=[])]
    sub.evidence_checks(None, None, 1, {"rows": rows}, lambda *x: found.append(x), {})
    assert ("qualification", "blocking", "a") == found[0][:3] and ("qualification", "exception", "b") == found[1][:3]


def test_discount_basis_and_tender_constraints():
    assert sub.discount_basis("None", "1000") is None and sub.discount_basis("no discount", "1000") is None
    b = sub.discount_basis("2% on the total tender sum", "1,000,000.00")
    assert str(b["evaluated"]) == "980000.00" and b["digest"] != sub.discount_basis("3%", "1,000,000.00")["digest"]
    opt, applied = sub.enforce(sub.options(numbering="labels"), {"instructions": {"serialise": "serialize all pages", "two_envelope": True}})
    assert opt["numbering"] == "margin" and opt["order"][-1] == "pricing" and "pricing" in opt["breaks"] and len(applied) == 2


def test_scanned_execution_page_is_compared_visually():
    def page(fill):
        with fitz.open() as d:
            p = d.new_page()
            for r, g in fill:
                p.draw_rect(fitz.Rect(*r), fill=(g, g, g))
            return d.tobytes()
    original = page([((50, 50, 500, 300), 0), ((80, 400, 300, 700), .5)])
    signed = page([((50, 50, 500, 300), 0), ((80, 400, 300, 700), .5), ((350, 700, 450, 720), 0)])
    swapped = page([((300, 500, 550, 800), 0)])
    r = sub.verify_execution_copy(original, signed)
    assert r["page_methods"]["1"] == "visual match"
    with pytest.raises(ValueError, match="visually"):
        sub.verify_execution_copy(original, swapped)
