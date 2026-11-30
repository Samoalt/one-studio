"""Draft Factory M1, specialist stream: the technical proposal is prepared from the tender's structural bill
before any pricing; pricing later reconciles into the same work packages; the specialist outputs are exposed in
the shared producer interface."""
import pytest

from app import qs, specialist_outputs as so
from app import technical_studio as ts
from app.db import session_scope
from app.documents import store_upload
from app.models import Company, Document, Job, Task, Tender, TenderFact
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import _onboard
from tests.test_vault_technical import ROAD_RATES, _approve_qs, _price, _rate_book, _road_pdf, _state


@pytest.fixture(scope="module")
def engine_url(qs_engine):
    return qs_engine["url"]


def _road_job():
    cid = _onboard([("profile.txt", "legal_name: Njia Contractors Limited\nEQUIPMENT: Motor Grader | quantity=1")])
    with session_scope() as s:
        c = s.get(Company, cid)
        t = Tender(org_id=c.org_id, title="Gravelling and drainage of a rural access road (specialist test)")
        s.add(t)
        s.flush()
        tid = t.id
        s.add(Document(owner_type="tender", owner_id=tid, filename="conditions.pdf", path="/dev/null", sha256="c" * 64, status="extracted",
                       page_count=1, pages=["SPECIAL CONDITIONS OF CONTRACT. Time for Completion 1.1. 6 Months. The bidder shall submit "
                                            "a work programme and a construction methodology."]))
        s.add(TenderFact(tender_id=tid, key="closing_date", value="15/12/2026", page=1))
        job = Job(company_id=cid, tender_id=tid, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(job)
        s.flush()
        jid = job.id
    return jid, tid


def test_technical_before_pricing_then_priced(engine_url):
    jid, tid = _road_job()
    pdf = _road_pdf()
    store_upload("tender", tid, "road_bill.pdf", pdf)          # the bill is in the tender; nothing is priced
    with session_scope() as s:
        assert qs.latest_run(s, jid) is None
        assert qs.structural_boq(s, s.get(Job, jid), fetch=False) is None   # pages never call the engine
    r = client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""}, follow_redirects=False)
    assert "err=" not in r.headers.get("location", ""), r.headers.get("location")
    run_pending()
    with session_scope() as s:
        assert s.query(Task).filter_by(job_id=jid, kind="technical_propose", status="completed").count() == 1
        st = qs.structural_boq(s, s.get(Job, jid), fetch=False)
        assert st and st["structure"]["schema"] == "studio.boq-structure.v1" and st["structure"]["payable"] > 0
    state, org = _state(jid)
    assert state["context"]["qs"]["source"] == "structural"
    assert state["model"]["activities"] and state["result"]["working_days"]
    codes = {f["code"] for f in state["result"]["findings"]}
    assert "qs_unpriced" in codes and "no_boq" not in codes
    assert all(b.get("amount") is None for b in state["context"]["boq"])
    ids_before = {i for a in state["model"]["activities"] for i in a.get("boq_ids") or []}
    page = client.get(f"/jobs/{jid}/technical").text
    assert "read from the tender, not priced yet" in page

    # the shared producer interface: the structural bill is ready, pricing missing, technical proposed
    out = {o["output_id"]: o for o in so.outputs(jid, org)["outputs"]}
    assert out[f"job{jid}:qs:boq-structure"]["state"] == "ready" and out[f"job{jid}:qs:boq-structure"]["content_hash"]
    assert out[f"job{jid}:qs:boq-priced"]["state"] == "missing" and out[f"job{jid}:qs:boq-priced"]["artifact_key"] == "priced-boq"
    prog = out[f"job{jid}:technical:programme"]
    assert prog["state"] == "proposed" and prog["artifact_key"] == "technical-programme"
    assert prog["dependencies"] == [f"job{jid}:qs:boq-structure"]
    assert all(o["state"] in so.STATES for o in out.values())

    # pricing arrives: the same bill lines (same reader, same ids); the packages are kept and costs appear
    rb = _rate_book("Road rates (specialist)", "road_rates.csv", ROAD_RATES.encode())
    with session_scope() as s:
        doc_id = qs.boq_document(s, s.get(Job, jid)).id
    client.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": rb, "region": "", "document_id": doc_id})
    run_pending()
    _approve_qs(jid)
    state, _ = _state(jid)
    assert state["context"]["qs"]["source"] == "priced"
    priced_ids = {b["id"] for b in state["context"]["boq"]}
    assert ids_before <= priced_ids
    assert {i for a in state["model"]["activities"] for i in a.get("boq_ids") or []} >= ids_before
    assert any(b.get("amount") for b in state["context"]["boq"])
    out = {o["output_id"]: o for o in so.outputs(jid, org, fetch=True)["outputs"]}
    priced = out[f"job{jid}:qs:boq-priced"]
    assert priced["state"] in ("ready", "blocked") and priced["data"]["reconciliation"]["schema"] == "studio.boq-reconciliation.v1"


def test_no_bill_still_refuses(engine_url):
    jid, _ = _road_job()
    r = client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""}, follow_redirects=False)
    assert "err=" in r.headers["location"]
