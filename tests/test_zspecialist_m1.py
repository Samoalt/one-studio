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


# ---------------------------------------------------------------- specialist build 02 (cross-audit B02, B04, B05)
def test_b04_outputs_are_isolated_by_organisation(engine_url):
    from app.models import Organisation
    jid, _ = _road_job()
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
        other = Organisation(name="Another office (isolation test)")
        s.add(other)
        s.flush()
        other_id = other.id
    assert so.outputs(jid, org)["job_id"] == jid
    for bad in (other_id, org + 10_000):
        with pytest.raises(LookupError):
            so.outputs(jid, bad)
    with pytest.raises(LookupError):
        so.outputs(10_000_000, org)


def test_b05_queue_never_reads_the_bill_in_the_request(engine_url, monkeypatch):
    jid, tid = _road_job()
    store_upload("tender", tid, "road_bill.pdf", _road_pdf())
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id

    def no_engine(*a, **k):
        raise AssertionError("the request must not call the QS engine")
    monkeypatch.setattr(qs, "_call", no_engine)
    task_id = ts.queue(jid, org, "tester", None)                     # accepted: a bill exists; the worker reads it
    monkeypatch.undo()
    with session_scope() as s:
        assert s.get(Task, task_id).status == "pending"
    run_pending()
    with session_scope() as s:
        t = s.get(Task, task_id)
        assert t.status == "completed", t.error
        assert qs.structural_boq(s, s.get(Job, jid), fetch=False) is not None   # read by the worker, cached


def test_b02_approval_enforces_the_reconciliation(engine_url):
    from app.models import QsRun, RateBook
    jid, _ = _road_job()
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
        rb = RateBook(org_id=org, name="x", filename="x.csv", path="/dev/null", sha256="0" * 64)
        s.add(rb)
        s.flush()
        bad = dict(total=1000.0, by_status={"matched": 3},
                   reconciliation=dict(complete=False, findings=[
                       dict(code="employer_sum_changed", severity="critical", detail="1 provisional / PC sum(s) differ from the printed amount"),
                       dict(code="tax_not_stated", severity="review", detail="VAT treatment not stated")]))
        run = QsRun(job_id=jid, rate_book_id=rb.id, document_id=0, status="completed", service_id="t1", summary=bad, total=1000.0)
        s.add(run)
        s.flush()
        rid = run.id
    with pytest.raises(ValueError, match="does not reconcile: 1 provisional"):
        qs.approve(jid, rid, "qs@test.example")
    with session_scope() as s:
        r = s.get(QsRun, rid)
        assert r.approved_at is None
        r.summary = dict(bad, reconciliation=dict(complete=True, findings=[bad["reconciliation"]["findings"][1]]))
    assert qs.approve(jid, rid, "qs@test.example") == "KES 1,000.00"   # a review-level finding does not block


# ---------------------------------------------------------------- C01 (approval, revisions, stored findings)
def _run(jid, summary, total=1000.0):
    from app.models import QsRun, RateBook
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
        rb = s.query(RateBook).filter_by(org_id=org).first() or RateBook(org_id=org, name="x", filename="x.csv", path="/dev/null", sha256="0" * 64)
        s.add(rb)
        s.flush()
        r = QsRun(job_id=jid, rate_book_id=rb.id, document_id=0, status="completed", service_id=f"t{jid}", summary=summary, total=total)
        s.add(r)
        s.flush()
        return r.id, org


CLEAN = dict(by_status={"matched": 3}, reconciliation=dict(complete=True, findings=[], summary_bills=[dict(bill="1", text="1 WORKS", amount=1000.0)]),
             subtotal=1000.0, tax=None, tax_treatment="inclusive")


def test_c01_legacy_runs_and_explicit_resolutions(engine_url):
    jid, _ = _road_job()
    legacy, org = _run(jid, dict(by_status={"matched": 3}))                     # priced before reconciliation existed
    with pytest.raises(ValueError, match="priced before the bill was reconciled"):
        qs.approve(jid, legacy, "qs@test.example")
    gap = dict(CLEAN, reconciliation=dict(complete=False, summary_bills=CLEAN["reconciliation"]["summary_bills"], findings=[
        dict(code="summary_line_without_bill", severity="blocking", detail="'2 EXTERNAL WORKS' has no priced pages")]))
    rid, _ = _run(jid, gap)
    out = {o["output_id"]: o for o in so.outputs(jid, org)["outputs"]}       # fetch=False: the stored findings decide
    assert out[f"job{jid}:qs:boq-priced"]["state"] == "blocked" and "EXTERNAL WORKS" in out[f"job{jid}:qs:boq-priced"]["why"]
    with pytest.raises(ValueError, match="EXTERNAL WORKS"):
        qs.approve(jid, rid, "qs@test.example")
    with pytest.raises(ValueError):                                             # an empty note resolves nothing
        qs.approve(jid, rid, "qs@test.example", {"summary_line_without_bill": " "})
    qs.approve(jid, rid, "qs@test.example", {"summary_line_without_bill": "External works priced under bill 1 per addendum 2"})
    with session_scope() as s:
        from app.models import QsRun
        r = s.get(QsRun, rid)
        assert r.approved_at and r.summary["resolutions"]["summary_line_without_bill"]["by"] == "qs@test.example"
    # a never-resolvable finding stays blocking whatever is written
    bad = dict(CLEAN, reconciliation=dict(complete=False, findings=[dict(code="employer_sum_changed", severity="critical", detail="PC sum changed")]))
    rid2, _ = _run(jid, bad)
    with pytest.raises(ValueError, match="PC sum changed"):
        qs.approve(jid, rid2, "qs@test.example", {"employer_sum_changed": "accept"})


def test_c01_approval_is_bound_to_the_revision(engine_url):
    jid, _ = _road_job()
    first, org = _run(jid, CLEAN)
    qs.approve(jid, first, "qs@test.example")
    with session_scope() as s:
        assert not qs.stale_approval(s, jid)
    second, _ = _run(jid, CLEAN)                                                  # re-priced: the same total, a new revision
    with session_scope() as s:
        assert qs.stale_approval(s, jid)
    out = {o["output_id"]: o for o in so.outputs(jid, org)["outputs"]}
    assert out[f"job{jid}:qs:boq-priced"]["state"] == "proposed"                 # the approved revision is not the latest
    gs = out[f"job{jid}:qs:boq-grand-summary"]["data"]
    assert gs["schema"] == "studio.grand-summary.v1" and gs["run_id"] == second and not gs["approved"]
    assert gs["bills"][0]["text"] == "1 WORKS" and gs["tax_treatment"] == "inclusive" and gs["reconciled"]
    with pytest.raises(ValueError, match="newer pricing run"):
        qs.approve(jid, first, "qs@test.example")
