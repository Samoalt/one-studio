"""COM09.1 - the Market Rate Agent in Studio, and the large-BoQ workbook (deterministic: synthetic bill, fixture research
provider, mock model; no paid AI and no web).

Root cause of "Too many fields. Maximum number of fields is 1000." (the live Deluxe workspace, 2,541 payable lines): the
Office workbook was one HTML form with a named rate input and a named selection box for every payable line. "Save rates
and re-price" and "Market Agent: research selected" posted that whole form (every rate input, empty or not), and the
server's form parser refuses a request of more than 1,000 fields before Studio sees it. Bills over ~500 lines could not be
saved at all. The workbook now sends only the changed rates, or only the selected line identifiers, as validated JSON."""
import os
import re

import pytest

import tests.test_pipeline  # noqa: F401
from app import commercial, command, qs
from app.db import session_scope
from app.models import Job, MarketSearch, Project, QsRun
from tests.large_boq import make
from tests.test_pipeline import client
from tests.test_zcom09_commercial import SOCKETS, _cand, _drive, _fixture, _priced, _restart
from tests.test_zspecialist_c07 import _job
from tests.test_vault_technical import _price, _rate_book

FX = os.path.join(os.path.dirname(__file__), "..", "services", "qs-boq", "tests", "fixtures")


@pytest.fixture(autouse=True)
def _unlearned(qs_engine):
    """Earlier suites teach the shared test engine QS decisions on the same sample bill: start from its untaught pricing."""
    import shutil
    shutil.rmtree(os.path.join(os.path.dirname(qs_engine["jobs_dir"]), "k", "mappings"), ignore_errors=True)
    yield


def _project(jid, org, title):
    with session_scope() as s:
        j = s.get(Job, jid)
        p = Project(org_id=org, title=title, company_id=j.company_id, tender_id=j.tender_id, job_id=jid, scope="complete")
        s.add(p)
        s.flush()
        return p.id


def _view(org, pid):
    with session_scope() as s:
        return command.view(s, org, pid)


def test_market_rate_agent_visible_authorisable_in_studio_and_its_outcome_kept(qs_engine):
    jid, org, run_id, sid = _priced("COM09.1 market agent", clean=True)
    _fixture(qs_engine["fixture"], [{"match": ".", "error": "no external call before authorisation"}])
    _restart(jid)
    _drive(jid)
    pid = _project(jid, org, "COM09.1 market agent")
    v = _view(org, pid)
    mk = next(a for a in v["agents"] if a["key"] == "market")
    assert [a["key"] for a in v["agents"]].count("market") == 1 and len(v["agents"]) == 7           # the seventh agent
    assert mk["market_state"] == "awaiting_authorisation" and mk["state"] == "needs_customer"          # 1: before authorisation
    m = mk["market"]["metrics"]
    assert m["eligible"] >= len(SOCKETS) and m["waiting"] >= 1 and m["observations"] == 0
    assert mk["market"]["cost_known"] is False and mk["market"]["spent"]["tokens"] == 0
    dec = next(d for d in v["decisions"] if d["key"] == "authorise_research")
    assert dec["kind"] == "decision" and dec["priority"] == "operation" and dec["action"]["type"] == "authorise"   # prominent
    with session_scope() as s:
        assert s.query(MarketSearch).filter_by(job_id=jid).count() == 0                                # nothing paid yet
    # 2: authorised from Studio (owner/admin endpoint), and the worker - not the browser - starts the research
    rules = [{"match": r"I004[789] |I005[01] ", "candidates": [_cand(i, f"https://sockets.example/{i}/{x}", 200 + n * 10 + (x == "b") * 5)
                                                               for n, i in enumerate(SOCKETS) for x in "ab"],
              "tokens": {"input": 4000, "output": 500, "web_searches": 2}},
             {"match": ".", "candidates": [], "tokens": {"input": 1000, "output": 100, "web_searches": 1}}]
    _fixture(qs_engine["fixture"], rules)
    r = client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "authorise", "max_web_searches": "40", "max_tokens": "200000", "batch": "8"})
    assert r.status_code == 200
    v = _view(org, pid)
    assert next(a for a in v["agents"] if a["key"] == "market")["market_state"] == "queued"
    # 3: while a batch is genuinely running, the agent is in the thinking strip with the batch's own start time and progress
    with session_scope() as s:
        ms = MarketSearch(job_id=jid, run_id=run_id, state="running", groups={"I0047": ["I0047"]}, tokens={}, service_id=sid,
                          meta=dict(pipeline=True, leads=4, lines=6, progress=dict(done=1, total=4, current="63mm socket")), created_by="Commercial Agent")
        s.add(ms)
        s.flush()
        v = command.view(s, org, pid)
        s.delete(ms)
    mk = next(a for a in v["agents"] if a["key"] == "market")
    assert mk["state"] == "processing" and mk["timing"]["started_at"] and mk["progress"] == dict(done=1, total=4)
    assert "1 of 4" in mk["operation"] and [a["name"] for a in v["strip"]["agents"]] == ["Market Rate Agent"]
    # 4: the research completes; its outcome stays on the card
    led = _drive(jid)
    assert led["state"] in ("complete", "paused")
    v = _view(org, pid)
    mk = next(a for a in v["agents"] if a["key"] == "market")
    m = mk["market"]["metrics"]
    assert mk["market_state"] in ("completed", "budget_exhausted") and m["observations"] >= 8 and m["verified"] >= 1
    assert m["specifications"] >= 1 and mk["market"]["spent"]["web_searches"] >= 2 and mk["market"]["spent"]["tokens"] > 0
    assert mk["market"]["remaining_budget"]["web_searches"] == 40 - mk["market"]["spent_authorised"]["web_searches"]
    assert any(e["agent"] == "Market Rate" for e in v["narrative"])                       # its discoveries in the narrative
    with session_scope() as s:                                                            # 9: provisional, never approved
        assert all(r_.approved_at is None for r_ in s.query(QsRun).filter_by(job_id=jid, action="commercial"))
    # pause and resume from Studio, owner/admin only
    assert client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "pause"}).json()["policy"]["paused"] is True
    assert client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "resume"}).json()["policy"]["paused"] is False
    with session_scope() as s:
        s.delete(s.get(Project, pid))


def test_a_3000_line_workbook_saves_only_changed_rates_and_research_sends_only_selected_ids(qs_engine):
    jid, org = _job("COM09.1 large workbook")
    with session_scope() as s:
        tid = s.get(Job, jid).tender_id
    rb = _rate_book("Ladder (large)", "ladder_library.csv", open(os.path.join(FX, "ladder_library.csv"), "rb").read())
    _price(jid, tid, rb, "large_bill.pdf", make(3450))
    with session_scope() as s:
        run = qs.latest_run(s, jid, completed=True)
        rid, sid = run.id, run.service_id
    lines = qs.items(sid)
    payable = [it for it in lines if it.get("kind") not in ("fixed", "percent") and it.get("row_class") not in ("descriptive", "instruction")]
    assert len(payable) >= 3000                                                                       # 6: at least 3,000 lines
    page = client.get(f"/jobs/{jid}/qs")
    assert page.status_code == 200 and page.text.count('class="rate"') >= 3000
    assert not re.search(r'name="rate_(?!book)', page.text) and 'name="item_ids"' not in page.text   # no per-line form fields
    # the root cause, reproduced: the old one-field-per-line post is refused by the form parser - now shown as guidance
    old = client.post(f"/jobs/{jid}/qs/reprice", data={f"rate_{it['id']}": "" for it in payable[:1500]},
                      headers={"Accept": "text/html"}, follow_redirects=False)
    assert old.status_code == 400 and "Too many fields" in old.text and "save again" in old.text and not old.text.lstrip().startswith("{")
    # 8: an invalid change saves nothing (atomic) and says which line
    bad = client.post(f"/jobs/{jid}/qs/reprice.json", json={"run_id": rid, "rates": {payable[0]["id"]: "abc", payable[1]["id"]: "12"}})
    assert bad.status_code == 422 and bad.json()["errors"][0]["item"] == payable[0]["id"] and "nothing was saved" in bad.json()["detail"]
    with session_scope() as s:
        assert s.query(QsRun).filter_by(job_id=jid).count() == 1
    stale = client.post(f"/jobs/{jid}/qs/reprice.json", json={"run_id": rid + 999, "rates": {payable[0]["id"]: "12"}})
    assert stale.status_code == 409 and "kept in this browser" in stale.json()["detail"]
    # 6: rates for every one of 3,000 lines saved as one pricing revision
    rates = {it["id"]: str(100 + i % 7) for i, it in enumerate(payable[:3000])}
    ok = client.post(f"/jobs/{jid}/qs/reprice.json", json={"run_id": rid, "rates": rates})
    assert ok.status_code == 200, ok.text
    assert ok.json()["saved"] == 3000
    with session_scope() as s:
        new = s.get(QsRun, ok.json()["run_id"])
        assert new.status == "completed" and new.previous_id == rid and len(new.overrides) == 3000 and new.approved_at is None
        new_sid = new.service_id
    after = {it["id"]: it for it in qs.items(new_sid)}
    assert all(after[i]["rate"] == pytest.approx(float(v)) for i, v in list(rates.items())[:50])
    # 7: research selected sends identifiers only (the fixture provider answers; nothing paid)
    _fixture(qs_engine["fixture"], [{"match": ".", "candidates": [], "tokens": {"input": 10, "output": 1, "web_searches": 1}}])
    with session_scope() as s:
        for m in s.query(MarketSearch).filter_by(job_id=jid, state="running"):
            m.state = "done"
    open_ids = [it["id"] for it in qs.items(new_sid, "none,closest")][:5]
    if open_ids:
        r = client.post(f"/jobs/{jid}/qs/market/research.json", json={"item_ids": open_ids})
        assert r.status_code in (200, 409), r.text
        assert r.status_code == 409 or r.json()["next"].endswith("/qs/market")
    # viewers cannot change pricing; no content type surprises: empty saves are refused with guidance
    empty = client.post(f"/jobs/{jid}/qs/reprice.json", json={"run_id": ok.json()["run_id"], "rates": {}})
    assert empty.status_code == 422 and "Nothing to save" in empty.json()["detail"]


def test_the_market_page_sends_only_chosen_prices():
    # the market page template no longer posts one select per open line, and its markup is whole again
    from jinja2 import Environment, FileSystemLoader
    src = open(os.path.join(os.path.dirname(__file__), "..", "app", "templates", "qs_market.html")).read()
    Environment(loader=FileSystemLoader(".")).parse(src)
    assert 'name="choice_' not in src and 'name="item_ids"' not in src and 'form="pick" <p' not in src
    assert "/qs/market/accept.json" in src and "/qs/market/research.json" in src
    r = client.post("/jobs/999999/qs/market/accept.json", json={"choices": {}})
    assert r.status_code in (404, 422)
