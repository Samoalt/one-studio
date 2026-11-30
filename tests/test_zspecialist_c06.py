"""Specialist C06: professional editable documents, data first. Clean documents state nothing Studio has not
established; review documents carry every reason and source."""
import io

from docx import Document as Docx

from app import commitments as cm
from app import qs, specialist_docs as sd
from app.db import session_scope
from app.models import Company, Job
from tests.test_pipeline import client
from tests.test_zspecialist_c03 import BASE, _company
from tests.test_zspecialist_m1 import CLEAN, _road_job, _run, engine_url  # noqa: F401


def text(raw):
    d = Docx(io.BytesIO(raw))
    return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])


def test_c06_grand_summary_states_only_what_is_established(engine_url):  # noqa: F811
    jid, _ = _road_job()
    summ = dict(CLEAN, reconciliation=dict(CLEAN["reconciliation"], summary_bills=[dict(bill="1", text="1 PRELIMINARIES", amount=400.0),
                                                                                     dict(bill="2", text="2 ROAD WORKS", amount=600.0)]))
    rid, org = _run(jid, summ)
    c = sd.data(jid, org)["grand-summary"]
    clean = text(sd.docx("grand-summary", c, "clean"))
    assert "PRELIMINARIES" in clean and "ROAD WORKS" in clean and "1,000.00" in clean and "(VAT inclusive)" in clean
    assert "Form of Tender." not in clean and "Amount in words" not in clean          # not approved: no claim, no words
    assert "Not reconciled" not in clean
    review = text(sd.docx("grand-summary", c, "review"))
    assert "Amount in words is written once the tender sum is approved" in review
    qs.approve(jid, rid, "qs@test.example")
    c2 = sd.data(jid, org)["grand-summary"]
    clean2 = text(sd.docx("grand-summary", c2, "clean"))
    assert "Amount in words:" in clean2 and "thousand" in clean2.lower()
    assert "The total above is the amount entered in the Form of Tender." not in clean2       # not until the rendered form is checked
    assert "The total above is the amount entered in the Form of Tender." in text(sd.docx("grand-summary", dict(c2, form_of_tender_verified=True), "clean"))
    r = client.get(f"/jobs/{jid}/specialist/grand-summary.docx")
    assert r.status_code == 200 and text(r.content) == clean2
    assert client.get(f"/jobs/{jid}/specialist/nonsense.docx").status_code == 404


def test_c06_financial_forms_never_print_a_contradicted_figure():
    cid, jid, _, _ = _company("Document Figures Ltd", BASE)
    with session_scope() as s:
        org = s.get(Company, cid).org_id
    c = sd.data(jid, org)
    f31 = text(sd.docx("fin-3.1", c["fin-3.1"], "clean"))
    assert "2024" in f31 and "2022" in f31 and "Year 1" not in f31
    assert "330,067,569.00" not in f31 and "337,309,077.00" not in f31        # 2022 assets: contradicted, withheld
    assert "1,271,200,683.00" in f31                                           # revenue 2024: consistent, printed
    rv = text(sd.docx("fin-3.1", c["fin-3.1"], "review"))
    assert "withheld: 2022: current assets" in rv and "audited accounts.pdf p3" in rv
    f32 = text(sd.docx("fin-3.2", c["fin-3.2"], "clean"))
    assert "1,271,200,683" not in f32                                           # revenue never printed as construction turnover
    assert "Reported revenue, not evidenced as construction turnover" in text(sd.docx("fin-3.2", c["fin-3.2"], "review"))
    risks = text(sd.docx("risk-register", c["risk-register"], "clean"))
    assert "Financial statements" in risks and "not priced" in risks


def test_c06_every_document_renders_and_is_isolated(engine_url):  # noqa: F811
    jid, _ = _road_job()
    _, org = _run(jid, CLEAN)
    docs = sd.documents(jid, org)
    # this run is a stored record with no engine job behind it: the technical context cannot be read, so the
    # scope-based documents (resources, procurement) are left out rather than built from nothing
    assert {d["key"] for d in docs} >= {"grand-summary", "fin-3.1", "fin-3.2", "risk-register"}
    assert all(d["docx"][:2] == b"PK" and d["content_hash"] and d["artifact_key"] == "specialist-" + d["key"] for d in docs)
    assert sd.documents(jid, org)[0]["content_hash"] == docs[0]["content_hash"]      # repeatable
    import pytest
    with pytest.raises(LookupError):
        sd.data(jid, org + 10_000)
    from app import specialist_outputs as so
    out = {o["output_id"]: o for o in so.outputs(jid, org)["outputs"]}
    gs = out[f"job{jid}:documents:grand-summary"]
    assert gs["artifact_key"] is None and gs["placement"] == "editable"      # E1: the volume carries the one core page


def test_c06_resource_register_from_a_real_proposal(engine_url):  # noqa: F811
    from app.documents import store_upload
    from app.worker import run_pending
    from tests.test_vault_technical import _road_pdf
    jid, tid = _road_job()
    store_upload("tender", tid, "road_bill.pdf", _road_pdf())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
    c = sd.data(jid, org)
    t = text(sd.docx("resources", c["resources"], "clean"))
    assert "Motor Grader" in t and "claimed, no evidence" in t
    risks = text(sd.docx("risk-register", c["risk-register"], "clean"))
    assert "claimed without ownership or hire evidence" in risks
    dep = text(sd.docx("equipment-deployment", c["equipment-deployment"], "clean"))
    assert "Equipment Deployment Schedule" in dep and ("Peak units" in dep or "No equipment is allocated" in dep)
    r = client.get(f"/jobs/{jid}/specialist/resources.docx?mode=review")
    assert r.status_code == 200 and "Motor Grader" in text(r.content)
