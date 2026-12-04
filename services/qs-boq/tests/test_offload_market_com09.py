"""COM09: long pricing outside the web worker (the large-BoQ worker deaths), and the Market Agent's research limits,
provider-funding stop and deterministic fixture provider."""
import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

FX = os.path.join(os.path.dirname(__file__), "fixtures")


def _hold_gil(n):
    return sum(range(n))  # one C-level loop: holds the GIL for its whole duration, like long PyMuPDF / rapidfuzz calls


def _pong_delay(run_work):
    """The longest wait of a uvicorn-style health-check thread (answers every 50 ms) while run_work() runs."""
    delays, stop = [], threading.Event()

    def pong():
        while not stop.is_set():
            t = time.perf_counter()
            time.sleep(0.05)
            delays.append(time.perf_counter() - t - 0.05)
    th = threading.Thread(target=pong, daemon=True)
    th.start()
    time.sleep(0.2)
    run_work()
    stop.set()
    th.join()
    return max(delays)


def test_cpu_bound_pricing_in_the_web_process_starves_the_health_check_and_the_pricing_process_does_not(monkeypatch):
    """The root cause, reproduced: work holding the GIL in the web worker delays its health-check thread for as long as
    it runs (uvicorn kills a worker that misses 5 s); in the pricing process the worker answers at once."""
    from app import offload
    n = 120_000_000
    t0 = time.perf_counter()
    _hold_gil(n)
    work = time.perf_counter() - t0
    assert work > 0.8, "machine too fast for a meaningful measurement"
    inline = _pong_delay(lambda: _hold_gil(n))
    monkeypatch.setenv("QS_PRICING_PROCESSES", "1")
    import asyncio
    asyncio.run(offload.run(_hold_gil, 10))  # start the pricing process first (spawning is not the measurement)
    isolated = _pong_delay(lambda: asyncio.run(offload.run(_hold_gil, n)))
    assert inline > work * 0.6, (inline, work)
    assert isolated < 0.25, (isolated, work)


def test_a_dead_pricing_process_is_a_retryable_503_not_a_cut_connection(monkeypatch):
    from app import offload
    import asyncio
    monkeypatch.setenv("QS_PRICING_PROCESSES", "1")
    with pytest.raises(offload.PricingProcessStopped):
        asyncio.run(offload.run(os._exit, 3))     # the process dies mid-call (as an out-of-memory kill would)
    assert asyncio.run(offload.run(_hold_gil, 10)) == 45  # the next bill gets a fresh pricing process


@pytest.fixture()
def priced(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KNOWLEDGE_DIR", str(tmp_path / "kb"))
    import importlib
    import app.main as m
    importlib.reload(m)
    c = TestClient(m.app)
    with open(os.path.join(FX, "synthetic_finishes_bill.pdf"), "rb") as t, open(os.path.join(FX, "ladder_library.csv"), "rb") as lib:
        r = c.post("/v1/boq/price", files={"tender_pdf": ("t.pdf", t, "application/pdf"), "rate_library": ("lib.csv", lib, "text/csv")})
    assert r.status_code == 201, r.text                       # priced in the pricing process, saved by the web worker
    job = r.json()["id"]
    items = [i for i in c.get(f"/v1/boq/{job}").json()["items"] if i["kind"] == "measured"]
    lines = sorted(items, key=lambda i: i["status"] != "none")[:3]   # the open line first, then any measured lines
    return c, job, lines, tmp_path


def _fixture(path, rules):
    json.dump({"rules": rules}, open(path, "w"))


def test_fixture_research_limits_and_funding_stop(priced, monkeypatch):
    c, job, lines, tmp = priced
    assert len(lines) >= 2
    fx = tmp / "fixture.json"
    cand = lambda url, price, check=True: {"supplier": "S", "product": "P", "url": url, "price": price, "currency": "KES", "vat": "incl",  # noqa: E731
                                          "price_basis": "supply", "pack_qty": 1, "sold_as": "each", "as_of": None, "spec_match": "exact",
                                          "differences": "", "_page_check": check}
    _fixture(fx, [{"match": ".", "candidates": [cand("https://a.example/1", 100), cand("https://b.example/2", 120, False)],
                   "tokens": {"input": 1000, "output": 100, "web_searches": 2}}])
    monkeypatch.setenv("MARKET_PROVIDER", "fixture")
    monkeypatch.setenv("MARKET_FIXTURE", str(fx))
    ids = [ln["id"] for ln in lines]
    from app.market.agent import MarketRunner
    r = MarketRunner(os.path.join(tmp / "jobs", job), item_ids=ids, max_lines=len(ids), max_web_searches=2)
    st = r.run()
    assert st["state"] == "stopped" and st["reason"] == "budget" and st["done"] == 1      # the policy's search limit holds
    res = {x["item_id"]: x for x in c.get(f"/v1/boq/{job}/market").json()["lines"]}
    assert len(res) == 1                                                                 # one search, then the limit
    done_id = next(iter(res))
    first = res[done_id]["candidates"]
    assert [x["page_check"] for x in first] == [True, False] and st["location"]["city"] == "Nairobi" and st["provider"] == "fixture"
    # the provider refuses for lack of credit: research stops at once, completed lines are kept
    _fixture(fx, [{"match": ".", "error": "429 Too Many Requests: insufficient_quota - You exceeded your current quota"}])
    r = MarketRunner(os.path.join(tmp / "jobs", job), item_ids=[i for i in ids if i != done_id], max_lines=len(ids))
    st = r.run()
    assert st["state"] == "stopped" and st["reason"] == "provider_unavailable" and st["done"] == 0
    assert done_id in {x["item_id"] for x in c.get(f"/v1/boq/{job}/market").json()["lines"]}
