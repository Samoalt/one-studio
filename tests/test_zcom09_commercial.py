"""COM09 — the Commercial Agent over the real QS engine (separate process) and a deterministic research fixture.

The Market Agent runs in the QS service exactly as in production, but its 'web search' answers from a fixture (no web,
no OpenAI, no cost): every code-side check (sources, VAT, packs, page checks, families) runs for real. Studio's side is
driven only by the worker (run_pending) and its idle tick (commercial.tick): no browser, no polling client."""
import json
import os
import time
from datetime import date, timedelta

import pytest

from app import commercial, pricelib, qs
from app.db import session_scope
from app.models import Company, EvidenceRef, Job, MarketSearch, Organisation, PriceObservation, QsRun, Task
from app.worker import run_pending
from tests.test_vault_technical import FX, _price, _rate_book
from tests.test_zspecialist_c07 import _job

SOCKETS = ["I0047", "I0048", "I0049", "I0050", "I0051"]


@pytest.fixture(autouse=True)
def _unlearned(qs_engine):
    """Earlier suites teach the shared test engine QS decisions on this same sample bill (learned mappings); these tests
    need the engine's untaught pricing so the open lines are the bill's own."""
    import shutil
    shutil.rmtree(os.path.join(os.path.dirname(qs_engine["jobs_dir"]), "k", "mappings"), ignore_errors=True)
    yield


def _priced(title, clean=False):
    jid, org = _job(title)
    with session_scope() as s:
        if clean:
            s.query(PriceObservation).delete()          # a clean Price Index for this test
        tid = s.get(Job, jid).tender_id
        o = s.get(Organisation, org)
        # no fixing allowance; the observed Nairobi market prices accepted for this (synthetic) site - an explicit policy
        o.settings = dict(o.settings or {}, supply_only_uplift_pct=0, research={"auto_apply_web_regions": ["*"]})
    rb = _rate_book("Sample (COM09)", "SAMPLE_rate_library.xlsx", open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read())
    _price(jid, tid, rb, "kajiado_boq_sample.pdf", open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read())
    with session_scope() as s:
        run = qs.latest_run(s, jid, completed=True)
        return jid, org, run.id, run.service_id


def _lines(sid, statuses="none"):
    return {ln["item_id"]: ln for ln in pricelib.open_lines(sid, statuses)[0]}


def _obs(**kw):
    base = dict(scope="shared", org_id=None, source="web", description="x", spec={}, unit="nr", price=100.0, vat_as_given="incl",
                price_basis="supply_and_fix", observed_on=date.today().isoformat(), validation="validated",
                meta=dict(page_check=True, date_basis="retrieved", currency="KES", pack_qty=1, location={"city": "Nairobi"}))
    base.update(kw)
    base["hint"] = base.get("hint") or base["key"]
    return PriceObservation(**base)


def _fixture(path, rules):
    json.dump({"rules": rules}, open(path, "w"))


def _cand(variant, url, price, **kw):
    c = dict(variant=variant, supplier="Shop " + url[-1], product="Product " + variant, url=url, price=price, currency="KES",
             vat="incl", price_basis="supply_and_fix", pack_qty=1, sold_as="each", as_of=None, spec_match="exact", differences="",
             _page_check=True)
    c.update(kw)
    return c


def _drive(jid, rounds=12):
    """The worker alone: tasks, and the idle tick that collects finished searches (the QS service searches in its own
    thread; the fixture answers in milliseconds)."""
    from app import preparation
    with session_scope() as s:
        preparation.enqueue(s, "commercial_intel", jid, {})     # a policy change or a new tender: Studio queues the step
    for _ in range(rounds):
        run_pending()
        time.sleep(0.4)
        commercial.tick()
        with session_scope() as s:
            led = commercial.ledger(s.get(Job, jid))
            busy = s.query(Task).filter(Task.job_id == jid, Task.kind == "commercial_intel", Task.status.in_(["pending", "running"])).count()
        if led.get("state") in ("complete", "paused") and not busy:
            return led
    return led


def _restart(jid):
    """The test seeded the Price Index after the pricing: let the agent start again from the engine's pricing run."""
    with session_scope() as s:
        j = s.get(Job, jid)
        j.office = {k: v for k, v in (j.office or {}).items() if k != "commercial"}
        for r in s.query(QsRun).filter(QsRun.job_id == jid, QsRun.action == "commercial"):
            s.delete(r)


def _rate(sid, iid):
    return next(i for i in qs.items(sid) if i["id"] == iid)


def test_existing_intelligence_first_strict_rules_and_no_external_call_without_authority(qs_engine):
    jid, org, run_id, sid = _priced("COM09 price index first", clean=True)
    open_ = _lines(sid)
    fixed_before = {i["id"]: i["rate"] for i in qs.items(sid, "fixed")}
    k = lambda iid: pricelib.norm_key(open_[iid]["search_hint"])  # noqa: E731
    with session_scope() as s:
        # B: the organisation's own approved rate for a transition fitting (private)
        s.add(_obs(scope="private", org_id=org, source="contractor_rate", key=k("I0052"), price=880.0, price_basis="rate",
                   validation="unverified", meta={}))
        # C: a validated, fresh web price on the installed basis for another fitting
        s.add(_obs(key=k("I0054"), price=1450.0))
        # F/stale: an old price for I0053 is never applied (not even proposed: outside its freshness window)
        s.add(_obs(key=k("I0053"), price=999.0, observed_on=(date.today() - timedelta(days=400)).isoformat()))
        # D: a 50mm socket price must not price the 63mm socket
        s.add(_obs(key=k("I0048"), spec=open_["I0048"]["spec"], price=310.0))
        # VAT ambiguity / unverified: proposed only
        s.add(_obs(key=k("I0049"), spec=open_["I0049"]["spec"], price=280.0, vat_as_given="unknown", validation="unverified",
                   meta=dict(page_check=None, why_unverified="VAT basis not stated", currency="KES", location={"city": "Nairobi"})))
        # G: a supply-only price for an installed line, with no fixing allowance configured: proposed, never applied
        s.add(_obs(key=k("I0051"), spec=open_["I0051"]["spec"], price=150.0, price_basis="supply"))
        # S: another organisation's private rate is invisible
        foreign = _obs(scope="private", org_id=org + 999, source="contractor_rate", key=k("I0055"), price=1.0, price_basis="rate", meta={})
        s.add(foreign)
        s.flush()
        foreign_id = foreign.id
    _fixture(qs_engine["fixture"], [{"match": ".", "error": "this fixture must not be called"}])
    _restart(jid)
    led = _drive(jid)
    with session_scope() as s:
        assert s.query(MarketSearch).filter_by(job_id=jid).count() == 0          # A: no external call
        run = qs.latest_run(s, jid, completed=True)
        assert run.action == "commercial" and run.approved_at is None             # R: provisional, never approved
        new_sid = run.service_id
    cats = {x["item_id"]: x for x in commercial.lines(jid)}
    assert cats["I0052"]["category"] == "existing_price" and _rate(new_sid, "I0052")["rate"] == pytest.approx(880.0)
    assert cats["I0054"]["category"] == "existing_price" and _rate(new_sid, "I0054")["rate"] == pytest.approx(1450.0)
    assert _rate(new_sid, "I0047")["status"] == "none"                             # D: 63mm not priced from 50mm
    assert cats["I0048"]["category"] == "existing_price" and _rate(new_sid, "I0048")["rate"] == pytest.approx(310.0)
    assert cats["I0049"]["category"] == "existing_proposal" and "not validated" in cats["I0049"]["why"]
    assert cats["I0051"]["category"] == "existing_proposal" and "supply-only" in cats["I0051"]["why"]
    # the stale price is ignored; a similar-but-not-identical fitting is only proposed, never applied (O: nothing invented)
    assert cats["I0053"]["category"] == "existing_proposal" and "identity" in cats["I0053"]["why"]
    assert _rate(new_sid, "I0053")["status"] == "none"
    assert foreign_id not in cats["I0055"]["ids"] and _rate(new_sid, "I0055")["status"] == "none"   # S: org isolation
    assert cats["I0027"]["category"] == "spec_insufficient"
    assert {i["id"]: i["rate"] for i in qs.items(new_sid, "fixed")} == fixed_before    # H: fixed amounts untouched
    assert led["state"] == "paused" and "not authorised" in led["pause_reason"]
    # P: the new run reconciles on its own: quantity x rate = amount, line by line
    for it in qs.items(new_sid):
        if it.get("rate") is not None and it.get("qty") and it.get("amount") is not None:
            assert it["amount"] == pytest.approx(it["qty"] * it["rate"], rel=1e-6, abs=0.02), it["id"]
    # the median over a supply-only and an installed price is never formed
    with session_scope() as s:
        a = _obs(key="mixbasis", price=100.0, price_basis="supply")
        b = _obs(key="mixbasis", price=300.0, price_basis="supply_and_fix")
        s.add_all([a, b])
        s.flush()
        sug = pricelib.suggestion([(1.0, a), (0.99, b)])
        assert sug["n"] == 1 and sug["price"] == 100.0


def test_authorised_research_is_bounded_deduplicated_ingested_server_side_and_applied_strictly(qs_engine):
    jid, org, run_id, sid = _priced("COM09 research", clean=True)
    open_ = _lines(sid)
    fx = qs_engine["fixture"]
    sock = [_cand(iid, f"https://sockets.example/{iid}/a", 200 + 10 * n) for n, iid in enumerate(SOCKETS)]
    sock += [_cand(iid, f"https://sockets.example/{iid}/b", 205 + 10 * n) for n, iid in enumerate(SOCKETS)]
    sock[3] = _cand("I0050", "https://sockets.example/I0050/a", 230, vat="unknown")       # VAT not stated: proposal only
    sock[8] = _cand("I0050", "https://sockets.example/I0050/b", 236, vat="unknown")
    s63 = [c for c in sock if c["variant"] == "I0047"]
    s_rest = [c for c in sock if c["variant"] != "I0047"]
    _fixture(fx, [
        {"match": r"^I0047 ", "candidates": s63},
        {"match": r"I004[89] |I005[01] ", "candidates": s_rest, "tokens": {"input": 5000, "output": 700, "web_searches": 3}},
        # transition fittings: 65mm and 50mm are one family (one request); 32mm and 25mm are worded differently (their own)
        {"match": r"I0052 |I0053 ", "candidates": [_cand("I0052", "https://fit.example/65", 1200), _cand("I0052", "https://fit.example/65b", 1260),
                                             _cand("I0053", "https://fit.example/50", 700, _page_check=False)]},   # failed page check
        {"match": r"I0054 ", "candidates": [_cand("I0054", "https://fit.example/32", 640, price_basis="supply")]},
        {"match": r"I0055 ", "candidates": []},                                                                   # nothing published
    ])
    commercial.set_policy(jid, dict(authorised=True, batch=1, max_web_searches=40, max_tokens=200_000), "qs@test.example")
    led = _drive(jid)
    assert led["state"] == "complete", led
    with session_scope() as s:
        searches = s.query(MarketSearch).filter_by(job_id=jid).order_by(MarketSearch.id).all()
        # bounded batches (one family each), resumed batch after batch: the 63mm socket (its own wording), the 25-50mm
        # sockets (one family: one request for four sizes), the 65/50mm transition fittings (one family), 32mm and 25mm
        assert len(searches) == 5 and all(m.state == "done" for m in searches)
        fam = next(m for m in searches if "I0048" in {x for v in m.groups.values() for x in v})
        assert sorted(x for v in fam.groups.values() for x in v) == SOCKETS[1:] and fam.tokens["requests"] == 1   # C
        web = s.query(PriceObservation).filter_by(source="web", job_id=jid).all()
        assert web and all(o.evidence_id and (o.meta or {}).get("search_id") and o.meta.get("url") for o in web)   # E
        assert {o.validation for o in web if o.item_id == "I0050"} == {"unverified"}
        assert not [o for o in web if o.item_id == "I0053"]                                     # failed page check: not reusable
        assert any(r["item_id"] == "I0053" and "page" in r["why"] for m in searches for r in (m.meta or {}).get("rejected") or [])
        n_obs = len(web)
        new_sid = qs.latest_run(s, jid, completed=True).service_id
        assert all(m.meta.get("ingested_at") for m in searches)
    cats = {x["item_id"]: x for x in commercial.lines(jid)}
    for n, iid in enumerate(["I0047", "I0048", "I0049", "I0051"]):
        assert cats[iid]["category"] == "research_applied", (iid, cats[iid])
    rates = {i: _rate(new_sid, i)["rate"] for i in ["I0047", "I0048", "I0049", "I0051"]}
    assert len(set(rates.values())) == 4                                                       # D: each size its own price
    assert rates["I0047"] == pytest.approx(202.5) and rates["I0051"] == pytest.approx(242.5)
    assert cats["I0050"]["category"] == "research_proposed" and _rate(new_sid, "I0050")["status"] == "none"   # F
    assert cats["I0052"]["category"] == "research_applied" and _rate(new_sid, "I0052")["rate"] == pytest.approx(1230.0)
    assert cats["I0054"]["category"] == "research_proposed"                                     # G: supply-only, no allowance
    assert cats["I0055"]["category"] == "quotation_required"
    assert cats["I0053"]["category"] == "quotation_required"
    assert led["counts"]["final_priced"] > led["counts"]["initial_priced"]                      # N
    # J/K: collecting again, a repeated tick, a re-run step: nothing new, nothing paid
    for m in [x for x in led["batches"]]:
        assert commercial.collect(m)["state"] == "done"
    commercial.tick()
    with session_scope() as s:
        t = s.query(Task).filter_by(job_id=jid, kind="commercial_intel").first()
    commercial.step(t, None)
    with session_scope() as s:
        assert s.query(MarketSearch).filter_by(job_id=jid).count() == 5
        assert s.query(PriceObservation).filter_by(source="web", job_id=jid).count() == n_obs
    v = None
    with session_scope() as s:
        v = commercial.view(s, s.get(Job, jid))
    assert v["spent"]["web_searches"] >= 3 and v["spent"]["tokens"] > 0 and v["cost_known"] is False   # unknown, never zero
    assert v["spent"]["usd"] is None and v["categories"]["quotation_required"]["n"] == 2


def test_a_second_project_reuses_the_research_and_concurrent_ingestion_never_duplicates(qs_engine):
    """Every tender makes the next one cheaper: the same bill, another project - the Price Index answers, no research."""
    jid, org, run_id, sid = _priced("COM09 reuse")
    _fixture(qs_engine["fixture"], [{"match": ".", "error": "no research expected: the Price Index should answer"}])
    commercial.set_policy(jid, dict(authorised=True, batch=3), "qs@test.example")
    with session_scope() as s:
        before = s.query(PriceObservation).filter_by(source="web").count()
    led = _drive(jid)
    cats = {x["item_id"]: x for x in commercial.lines(jid)}
    assert cats["I0047"]["category"] == "existing_price" and cats["I0052"]["category"] == "existing_price"
    with session_scope() as s:
        researched = s.query(MarketSearch).filter_by(job_id=jid).all()
        # what still needed research went out (the never-found items) - the reused ones did not
        assert all(not ({"I0047", "I0052"} & {x for v in m.groups.values() for x in v}) for m in researched)
        assert s.query(PriceObservation).filter_by(source="web").count() >= before
    # the same page, price and day ingested twice (two projects at once): kept once
    with session_scope() as s:
        o = s.query(PriceObservation).filter_by(source="web", item_id="I0047").first()
        url, key = o.meta["url"], o.key
        ms = MarketSearch(job_id=jid, run_id=run_id, service_id=sid, groups={"I0047": ["I0047"]}, meta={"pipeline": False})
        s.add(ms)
        s.flush()
        mid = ms.id
    st = {"run": {"state": "finished", "tokens": {}}, "lines": [{"item_id": "I0047", "searched_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
          "candidates": [dict(_cand("I0047", url, o.price_as_given or o.price), unit_price=o.price, usable=True, page_check=True)]}]}
    r = commercial.ingest(mid, st)
    assert r["ingested"] == 0 and r["duplicates"] == 1
    assert commercial.ingest(mid, st)["state"] == "done"                                     # and only once


def test_provider_funding_failure_and_budget_exhaustion_stop_paid_work_and_keep_results(qs_engine):
    jid, org, run_id, sid = _priced("COM09 funding", clean=True)
    _fixture(qs_engine["fixture"], [
        {"match": r"^I0047 ", "candidates": [_cand("I0047", "https://f.example/I0047", 300)]},
        {"match": r"I004[89] |I005[01] ", "candidates": [_cand(i, f"https://f.example/{i}", 300) for i in SOCKETS[1:]]},
        {"match": ".", "error": "Error code: 429 - insufficient_quota: You exceeded your current quota"}])
    commercial.set_policy(jid, dict(authorised=True, batch=6), "qs@test.example")
    led = _drive(jid)
    assert led["state"] == "paused", led
    with session_scope() as s:
        ms = s.query(MarketSearch).filter_by(job_id=jid).all()
        assert len(ms) == 1 and ms[0].meta.get("stop_reason") == "provider_unavailable"     # stopped at once, not retried
        kept = s.query(PriceObservation).filter_by(source="web", job_id=jid).count()
        assert kept == ms[0].ingested                                                          # completed results kept
    cats = {x["item_id"]: x for x in commercial.lines(jid)}
    assert (kept >= 1) == any(v["category"] == "research_applied" for v in cats.values())
    assert any(v["category"] == "research_failed" and "provider" in (v["why"] or "") for v in cats.values())
    _drive(jid, 3)
    with session_scope() as s:
        assert s.query(MarketSearch).filter_by(job_id=jid).count() == 1                       # no further paid attempt
    # budget: a workspace that already spent its web-search allowance starts nothing
    jid2, org2, _, _ = _priced("COM09 budget", clean=True)
    commercial.set_policy(jid2, dict(authorised=True, max_web_searches=1, batch=1), "qs@test.example")
    _fixture(qs_engine["fixture"], [{"match": ".", "candidates": [], "tokens": {"input": 100, "output": 10, "web_searches": 2}}])
    led2 = _drive(jid2)
    with session_scope() as s:
        assert s.query(MarketSearch).filter_by(job_id=jid2).count() == 1
    assert led2["state"] == "paused" and "web-search limit" in led2["pause_reason"]
    assert any(v["category"] == "budget_exhausted" for v in commercial.lines(jid2))


def test_a_search_that_died_with_the_service_is_collected_and_its_unfinished_lines_resume(qs_engine):
    jid, org, run_id, sid = _priced("COM09 restart", clean=True)
    with session_scope() as s:
        ms = MarketSearch(job_id=jid, run_id=run_id, service_id=sid, groups={"I0052": ["I0052"], "I0053": ["I0053"]},
                          meta={"pipeline": True}, created_by="Commercial Agent")
        s.add(ms)
        s.flush()
        mid = ms.id
        job = s.get(Job, jid)
        job.office = dict(job.office or {}, commercial=dict(base_run=run_id, state="researching", lines={}, batches=[mid], runs=[],
                                                            events=[], phases={}, indexed=True, counts={}))
    jdir = os.path.join(qs_engine["jobs_dir"], sid, "agent")
    os.makedirs(jdir, exist_ok=True)
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 3600))
    json.dump({"state": "running", "updated": old, "total": 2, "done": 1}, open(os.path.join(jdir, "market_run.json"), "w"))
    json.dump({"I0052": {"item_id": "I0052", "searched_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                         "candidates": [dict(_cand("I0052", "https://r.example/1", 900), unit_price=900.0, usable=True, page_check=True)]}},
              open(os.path.join(jdir, "market.json"), "w"))
    r = commercial.collect(mid)
    assert r["state"] == "interrupted" and r["ingested"] == 1                                 # the finished line is kept
    t = Task(job_id=jid, kind="commercial_intel", payload={})
    t.id = 0
    commercial.step(t, None)
    cats = {x["item_id"]: x for x in commercial.lines(jid)}
    assert cats["I0052"]["category"] in ("existing_price", "research_applied", "research_proposed")
    assert cats["I0053"]["category"] in ("not_authorised", "research_needed")                 # back in the queue, not 'failed'


def test_studio_presents_the_commercial_agent_operations_decisions_and_policy_endpoints(qs_engine):
    """§11-§14 in Studio: the specialist operations with their real times, the Market Rate Agent in the thinking strip
    only while a search is genuinely running, the agent's own events in the narrative, the authorise decision when
    research is not authorised, and the owner-only policy endpoint that resumes the work on the worker."""
    from app import command
    from app.models import Project
    from tests.test_pipeline import client
    jid, org, run_id, sid = _priced("COM09 Studio presentation", clean=True)
    _fixture(qs_engine["fixture"], [{"match": ".", "error": "this fixture must not be called"}])
    _restart(jid)
    led = _drive(jid)
    assert led["state"] == "paused"
    with session_scope() as s:
        j = s.get(Job, jid)
        p = Project(org_id=org, title="COM09 Studio presentation", company_id=j.company_id, tender_id=j.tender_id, job_id=jid, scope="complete")
        s.add(p)
        s.flush()
        pid = p.id
        v = command.view(s, org, pid)
    com = next(a for a in v["agents"] if a["key"] == "commercial")
    names = [o["name"] for o in com["subops"]]
    assert names == ["BoQ Intelligence", "Rate-book matching", "Price Index retrieval", "Market Rate Agent", "Commercial reconciliation"]
    assert com["subops"][2]["started_at"] and com["subops"][2]["seconds"] is not None        # real recorded times
    assert com["subops"][3]["detail"].startswith("not started") and not com["subops"][3]["running"]
    assert not [a for a in v["strip"]["agents"] if a["name"] == "Market Rate Agent"]          # nothing running: not shown
    assert any(e["title"].startswith("I'm checking the Price Index") for e in v["narrative"])
    auth = [d for d in v["decisions"] if d["action"]["type"] == "authorise"]
    assert auth and auth[0]["title"] == "Authorise market research"
    pl = v["facts"]["commercial"]["pipeline"]
    assert pl["cost_known"] is False and pl["spent"]["tokens"] == 0                           # unknown is never shown as zero cost
    # a genuinely running search: the Market Rate Agent is the one shown at work, with the search's own start time
    with session_scope() as s:
        ms = MarketSearch(job_id=jid, run_id=run_id, state="running", groups={}, tokens={}, meta=dict(pipeline=True, leads=3, lines=7),
                          service_id=sid, created_by="Commercial Agent")
        s.add(ms)
        s.flush()
        v = command.view(s, org, pid)
        s.delete(ms)
    com = next(a for a in v["agents"] if a["key"] == "commercial")
    mk = next(a for a in v["agents"] if a["key"] == "market")     # COM09.1: the Market Rate Agent's own card
    assert mk["state"] == "processing" and mk["market_state"] == "researching" and mk["timing"]["started_at"]
    assert com["state"] == "waiting" and "Market Rate Agent" in com["waiting_for"]   # the coordinator waits for its batch
    assert [a["name"] for a in v["strip"]["agents"]] == ["Market Rate Agent"]
    # the policy endpoint: read the ledger; authorise within limits; the worker (not the browser) resumes the step
    with session_scope() as s:
        own = s.query(Project).filter_by(org_id=org).count()
    r = client.get(f"/api/v2/projects/{pid}/commercial/agent")
    assert own
    assert r.status_code == 200 and r.json()["commercial"]["state"] == "paused"
    assert any(x["category"] == "not_authorised" for x in r.json()["lines"])
    r = client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "authorise", "max_web_searches": "3", "max_tokens": "50000"})
    assert r.status_code == 200 and r.json()["policy"]["authorised"] and r.json()["policy"]["max_web_searches"] == 3
    with session_scope() as s:
        assert s.query(Task).filter(Task.job_id == jid, Task.kind == "commercial_intel", Task.status == "pending").count() == 1
    assert client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "pause"}).json()["policy"]["paused"] is True
    assert client.post(f"/api/v2/projects/{pid}/commercial", data={"action": "nonsense"}).status_code == 422
    with session_scope() as s:   # this project wraps a job built directly by the test: leave nothing for later suites' workers
        s.delete(s.get(Project, pid))
        s.query(Task).filter(Task.status.in_(["pending", "running"]), Task.kind != "commercial_intel").filter(
            (Task.job_id == jid) | (Task.job_id.is_(None))).delete(synchronize_session=False)
