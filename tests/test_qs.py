"""ONE STUDIO build 2: pricing a workspace's BoQ through the real QS engine (services/qs-boq), end to end.

Starts the QS engine as a separate process (as in Docker), prices the Kajiado BoQ sample with the sample rate
library, saves QS decisions (re-price), approves the total and checks it becomes the tender price.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time

import httpx
import pytest

from app import qs
from app.config import settings
from app.db import session_scope
from app.documents import store_upload
from app.models import Answer, Field, Job, QsRun, RateBook
from app.preparation import latest_responses
from app.worker import run_pending
from tests.test_pipeline import client

ROOT = os.path.dirname(os.path.dirname(__file__))
QS_DIR = os.path.join(ROOT, "services", "qs-boq")
FX = os.path.join(QS_DIR, "tests", "fixtures")


@pytest.fixture(scope="module")
def engine_url():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    tmp = tempfile.mkdtemp()
    env = dict(os.environ, JOBS_DIR=f"{tmp}/jobs", KNOWLEDGE_DIR=f"{tmp}/k", RATE_LIBRARY_DIR=f"{tmp}/r", AGENT_PROVIDER="none")
    for k in ("DATABASE_URL", "STORAGE_DIR"):
        env.pop(k, None)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=QS_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        p.kill()
        raise RuntimeError("QS engine did not start: " + p.stderr.read().decode()[-800:])
    old = settings.boq_service_url
    object.__setattr__(settings, "boq_service_url", url)
    yield url
    object.__setattr__(settings, "boq_service_url", old)
    p.kill()


def _job():
    with session_scope() as s:
        j = s.query(Job).order_by(Job.id).first()
        return j.id, j.tender_id


def test_price_review_approve(engine_url):
    jid, tid = _job()
    # the QS tab works before anything is set up
    r = client.get(f"/jobs/{jid}/qs")
    assert r.status_code == 200 and "Upload the Costs Handbook" in r.text

    # rate book: uploaded once for the organisation
    with open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb") as f:
        r = client.post("/rate-books", data={"name": "Sample rate library"}, files={"file": ("SAMPLE_rate_library.xlsx", f)},
                        follow_redirects=False)
    assert r.status_code == 303
    with session_scope() as s:
        rb = s.query(RateBook).order_by(RateBook.id.desc()).first()
        rb_id = rb.id
        assert rb.regions == []  # a single-rate library
    assert "Sample rate library" in client.get("/rate-books").text

    # the tender's BoQ document
    with open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb") as f:
        doc_id = store_upload("tender", tid, "kajiado_boq_sample.pdf", f.read())

    # price: queued for the worker, then run
    r = client.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": rb_id, "region": "", "document_id": doc_id}, follow_redirects=False)
    assert r.status_code == 303
    assert "Pricing the BoQ" in client.get(f"/jobs/{jid}/qs").text
    run_pending()
    with session_scope() as s:
        run = qs.latest_run(s, jid)
        assert run.status == "completed", run.error
        assert run.total == pytest.approx(77429010.0)
        first_id, unpriced = run.id, run.summary["by_status"]["none"]
    assert unpriced == 12

    page = client.get(f"/jobs/{jid}/qs?status=none").text
    assert "77,429,010.00" in page and "I0027" in page and "still have no rate" in page
    assert "built-in method" not in page
    # money at stake first: an unpriced line is ranked by quantity x its nearest rate-book line
    ranked = qs.sort_lines(qs.items(run_service_id(jid), "market,closest,none,policy"), "stake")
    stakes = [i["_stake"] for i in ranked]
    assert stakes == sorted(stakes, reverse=True) and stakes[0] > 0
    assert "money at stake" in client.get(f"/jobs/{jid}/qs").text

    # approval is refused while lines have no rate
    r = client.post(f"/jobs/{jid}/qs/approve", data={"run_id": first_id}, follow_redirects=False)
    assert "no+rate" in r.headers["location"] or "no%20rate" in r.headers["location"]

    # QS decisions: a typed rate for every unpriced line, and a rate-book alternative for one closest line
    none_ids = [i["id"] for i in qs.items(run_service_id(jid), "none")]
    closest = qs.items(run_service_id(jid), "closest")[0]
    form = {f"rate_{i}": "1,000" for i in none_ids}
    form[f"alt_{closest['id']}"] = closest["alternatives"][1]["code"]
    r = client.post(f"/jobs/{jid}/qs/reprice", data=form, follow_redirects=False)
    assert "Saved+13" in r.headers["location"] or "Saved%2013" in r.headers["location"], r.headers["location"]
    with session_scope() as s:
        run = qs.latest_run(s, jid)
        assert run.previous_id == first_id and run.action == "reprice"
        assert run.summary["by_status"].get("none", 0) == 0
        second_id, total = run.id, run.total
        assert len(run.overrides) == 13

    # a bad rate is reported, not saved
    r = client.post(f"/jobs/{jid}/qs/reprice", data={f"rate_{none_ids[0]}": "abc"}, follow_redirects=False)
    assert "err=" in r.headers["location"]

    # the first run can no longer be approved (not the latest); the latest can
    r = client.post(f"/jobs/{jid}/qs/approve", data={"run_id": first_id}, follow_redirects=False)
    assert "newer+pricing+run" in r.headers["location"] or "newer%20pricing%20run" in r.headers["location"]
    r = client.post(f"/jobs/{jid}/qs/approve", data={"run_id": second_id}, follow_redirects=False)
    assert "Approved" in r.headers["location"]
    expected = f"KES {total:,.2f}"
    with session_scope() as s:
        resp = latest_responses(s, jid)["tender_price"]
        assert resp.value == expected and resp.respondent == "qs"
        assert s.get(QsRun, second_id).approved_by
    run_pending()  # the follow-up re-resolves the price fields
    with session_scope() as s:
        price_fields = (s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                        .filter(Answer.job_id == jid, Field.decision_key == "tender_price").all())
        filled = [(f.field_key, a.value) for a, f in price_fields if a.status == "populated"]
        assert filled, [(f.field_key, a.status, a.reason) for a, f in price_fields]
        for a, f in price_fields:
            assert a.status in ("populated", "not_applicable"), (f.field_key, a.status, a.reason)
            if a.status == "populated":
                assert a.value == expected or a.value.startswith("Kenya Shillings"), (f.field_key, a.value)
        print("Form of Tender price fields:", filled)
    page = client.get(f"/jobs/{jid}/qs").text
    assert expected in page and "This run is the approved price" in page

    # downloads are proxied by ONE STUDIO
    r = client.get(f"/jobs/{jid}/qs/runs/{second_id}/files/priced_boq.xlsx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert client.get(f"/jobs/{jid}/qs/runs/{second_id}/files/../../etc").status_code == 404

    # repricing after approval flags the approved price as out of date
    client.post(f"/jobs/{jid}/qs/reprice", data={f"rate_{none_ids[0]}": "2000"})
    assert "out of date" in client.get(f"/jobs/{jid}/qs").text


def test_budget_control_on_the_pricing_page(engine_url):
    """Kajiado's evaluation criteria state an estimate and a cost cap per m²; the QS sees the BoQ total against both."""
    from app.budget import assess, find_controls
    from app.models import Document
    pages = ["Evaluation. d) Conformance with the estimated cost: The estimate for the project is Kshs 405,551,500 with a "
             "plinth area of 11,111 Sqm. The development cost (all-inclusive) shall be up to Ksh. 40,000 per square metre "
             "based on the plinth areas.", "Form of Tender. Amount: Kshs ..........."]
    c = find_controls(pages)
    assert c["estimate"]["amount"] == 405551500 and c["estimate"]["page"] == 1
    assert c["rate_cap"]["ceiling"] == 444440000 and "budget" not in c
    rows = {r["kind"]: r for r in assess(364210522, c)}
    assert rows["estimate"]["pct"] == 89.8 and rows["estimate"]["level"] == "ok"
    assert assess(500_000_000, c)[0]["level"] == "over"
    assert find_controls(["The approved project budget is Ksh 100,000,000. Works over 24 months."])["budget"]["amount"] == 100_000_000
    assert find_controls(["Tender security of Kshs 50,000 shall be provided."]) == {}  # not a budget
    jid, tid = _job()
    doc_path = os.path.join(settings.storage_dir, "tender", str(tid), "evaluation.pdf")
    os.makedirs(os.path.dirname(doc_path), exist_ok=True)
    open(doc_path, "wb").write(b"%PDF-1.4")
    with session_scope() as s:
        s.add(Document(owner_type="tender", owner_id=tid, filename="evaluation.pdf", path=doc_path, sha256="x",
                       page_count=2, pages=["Introduction"] + pages[:1], status="extracted"))
    page = client.get(f"/jobs/{jid}/qs").text
    assert "Budget control" in page and "405,551,500.00" in page and "page 2" in page and "evaluation.pdf" in page


def run_service_id(jid):
    with session_scope() as s:
        return qs.latest_run(s, jid, completed=True).service_id


def test_qs_is_organisation_scoped(engine_url):
    from app import auth
    from fastapi.testclient import TestClient
    from app.main import app
    jid, _ = _job()
    with session_scope() as s:
        rb_id = s.query(RateBook).order_by(RateBook.id).first().id
    if not auth.authenticate("c@third.example", "third-long-password"):
        auth.create_owner("c@third.example", "third-long-password", "C", "Org C")
    c = TestClient(app)
    c.post("/login", data={"email": "c@third.example", "password": "third-long-password"})
    assert c.get(f"/jobs/{jid}/qs").status_code == 404
    assert c.post(f"/jobs/{jid}/qs/approve", data={"run_id": 1}).status_code == 404
    assert "Sample rate library" not in c.get("/rate-books").text
    assert c.get(f"/rate-books/{rb_id}").status_code == 404


def test_engine_down_is_explained():
    jid, _ = _job()
    old = settings.boq_service_url
    object.__setattr__(settings, "boq_service_url", "http://127.0.0.1:9")
    try:
        assert "QS engine is not running" in client.get(f"/jobs/{jid}/qs").text
    finally:
        object.__setattr__(settings, "boq_service_url", old)
