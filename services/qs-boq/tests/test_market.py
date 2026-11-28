"""Market-price agent and the local QS workbook API: grounded web prices, unit/VAT normalisation, QS acceptance,
fast re-pricing, answers to the agent's questions, and the spreadsheet view."""
import json
import os

import pytest
from fastapi.testclient import TestClient

FX = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KNOWLEDGE_DIR", str(tmp_path / "kb"))
    monkeypatch.setenv("MARKET_VERIFY_PAGES", "0")
    import importlib
    import app.main as m
    importlib.reload(m)
    c = TestClient(m.app)
    with open(os.path.join(FX, "synthetic_finishes_bill.pdf"), "rb") as t, open(os.path.join(FX, "ladder_library.csv"), "rb") as lib:
        r = c.post("/v1/boq/price", files={"tender_pdf": ("t.pdf", t, "application/pdf"), "rate_library": ("lib.csv", lib, "text/csv")})
    job = r.json()["id"]
    line = next(i for i in c.get(f"/v1/boq/{job}").json()["items"] if i["status"] == "none")
    return c, job, line, tmp_path / "jobs"


def fake_response(line_unit="m2"):
    """What OpenAI's Responses API returns with web_search: a search call with sources, then the JSON message."""
    cands = [
        {"supplier": "Shop A", "product": "Thing exact", "url": "https://www.shop-a.co.ke/p/1", "price": 1000, "currency": "KES",
         "vat": "incl", "price_basis": "supply", "pack_qty": 1, "sold_as": "each", "as_of": None, "spec_match": "exact", "differences": ""},
        {"supplier": "Shop B", "product": "Box of 10", "url": "https://shop-b.co.ke/items/9/", "price": 8000, "currency": "KES",
         "vat": "excl", "price_basis": "supply", "pack_qty": 10, "sold_as": "box of 10", "as_of": "2020-01-01", "spec_match": "close", "differences": "brand"},
        {"supplier": "Abroad", "product": "Import", "url": "https://abroad.example.com/x", "price": 12, "currency": "USD",
         "vat": "unknown", "price_basis": "supply", "pack_qty": 1, "sold_as": "each", "as_of": None, "spec_match": "exact", "differences": ""},
        {"supplier": "Invented", "product": "Made up", "url": "https://not-in-search.co.ke/x", "price": 50, "currency": "KES",
         "vat": "incl", "price_basis": "supply", "pack_qty": 1, "sold_as": "each", "as_of": None, "spec_match": "exact", "differences": ""},
    ]
    return {"output": [
        {"type": "web_search_call", "action": {"type": "search", "query": "thing price Kenya", "sources": [
            {"type": "url", "url": "https://shop-a.co.ke/p/1", "title": "Thing | Shop A"},
            {"type": "url", "url": "https://abroad.example.com/x", "title": "Import"}]}},
        {"type": "message", "content": [{"type": "output_text", "text": json.dumps({"candidates": cands, "search_notes": "ok"}),
                                         "annotations": [{"type": "url_citation", "url": "https://shop-b.co.ke/items/9", "title": "Shop B"}]}]}],
        "usage": {"input_tokens": 1000, "output_tokens": 200}}


def test_assess_grounds_urls_and_normalises_prices():
    from app.market.agent import _sources, assess, suggest
    r = fake_response()
    kept, dropped = assess(json.loads(r["output"][1]["content"][0]["text"])["candidates"], _sources(r),
                           {"rates_include_vat": True, "market_prices": {"vat_pct": 16, "max_age_days": 90}}, today="2026-11-25")
    assert [d["supplier"] for d in dropped] == ["Invented"]                     # URL not among the search's pages
    by = {c["supplier"]: c for c in kept}
    assert by["Shop A"]["unit_price"] == 1000 and by["Shop A"]["usable"]
    assert by["Shop B"]["unit_price"] == pytest.approx(800 * 1.16)                 # pack of 10, VAT added
    assert any("older than" in w for w in by["Shop B"]["warnings"])
    assert by["Abroad"]["unit_price"] is None and not by["Abroad"]["usable"]       # no FX in policy: listed, not used
    s = suggest(kept)
    assert s["n"] == 2 and s["rate"] == pytest.approx((1000 + 928) / 2)


def test_market_run_accept_flows_to_bill(env, monkeypatch):
    c, job, line, jobs = env
    from app.agent.tools import Job, route
    from app.market.agent import MarketRunner
    route(Job(str(jobs / job)), line["id"], "sourcing", "manufactured product")
    seen = {}

    def post(url, body, headers, tries=5):
        seen["body"] = body
        return fake_response()
    r = MarketRunner(str(jobs / job))
    r.post = post
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    st = r.run()
    assert st["state"] == "finished" and st["tokens"]["input"] == 1000
    assert seen["body"]["tools"][0]["type"] == "web_search" and seen["body"]["tools"][0]["user_location"]["country"] == "KE"
    assert "web_search_call.action.sources" in seen["body"]["include"]
    m = c.get(f"/v1/boq/{job}/market").json()
    res = m["lines"][0]
    assert res["item_id"] == line["id"] and len(res["candidates"]) == 3 and res["suggested"]["n"] == 2
    sh = c.get(f"/v1/boq/{job}/sheet").json()
    row = next(x for x in sh["rows"] if x["id"] == line["id"])
    assert row["market"] == res["suggested"]["rate"] and row["flag"] == "sourcing"

    a = c.post(f"/v1/boq/{job}/market/accept", json={"item_id": line["id"], "candidate": 0, "confirm_complete_rate": True})
    assert a.status_code == 201, a.text
    new = a.json()["id"]
    it = next(i for i in c.get(f"/v1/boq/{new}").json()["items"] if i["id"] == line["id"])
    assert it["status"] == "market" and it["rate"] == 1000 and any("Shop A" in b for b in it["basis"])
    row = next(x for x in c.get(f"/v1/boq/{new}/sheet").json()["rows"] if x["id"] == line["id"])
    assert row["market"] == 1000 and row["market_detail"]["chosen"] == 0         # market state carried to the new job
    own = c.post(f"/v1/boq/{new}/market/accept", json={"item_id": line["id"], "price": 1234.5})
    it = next(i for i in c.get(f"/v1/boq/{own.json()['id']}").json()["items"] if i["id"] == line["id"])
    assert it["rate"] == 1234.5 and it["status"] == "market"


def test_market_run_needs_key_and_lines(env, monkeypatch):
    c, job, line, _ = env
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = c.post(f"/v1/boq/{job}/market/run", json={})
    assert r.status_code == 422 and "OPENAI_API_KEY" in r.text
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    r = c.post(f"/v1/boq/{job}/market/run", json={})
    assert r.status_code == 422 and "No lines" in r.text


def test_plain_json_fallback_when_schema_rejected(env, monkeypatch):
    c, job, line, jobs = env
    from app.market.agent import MarketRunner
    calls = []

    def post(url, body, headers, tries=5):
        calls.append("text" in body)
        if "text" in body:
            raise RuntimeError("400 from model API: format not supported with web_search")
        return fake_response()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    r = MarketRunner(str(jobs / job), item_ids=[line["id"]])
    r.post = post
    res = r.search(r.lines()[0])
    assert calls == [True, False] and res["candidates"]


def test_fast_reprice_matches_full_and_null_clears(env):
    c, job, line, _ = env
    full = c.get(f"/v1/boq/{job}").json()
    r = c.post(f"/v1/boq/{job}/reprice", data={"rate_overrides": json.dumps({line["id"]: 777}), "remember": "false"}).json()
    fast = c.get(f"/v1/boq/{r['id']}").json()
    it = next(i for i in fast["items"] if i["id"] == line["id"])
    assert it["status"] == "user" and it["rate"] == 777 and fast["changed"] == [line["id"]]
    assert fast["summary"]["total"] == pytest.approx(full["summary"]["total"] + 777 * it["qty"], rel=1e-3)
    ref = c.post(f"/v1/boq/{job}/reprice", data={"rate_overrides": json.dumps({line["id"]: 777}), "remember": "false",
                                                 "full": "true"}).json()
    assert c.get(f"/v1/boq/{ref['id']}").json()["summary"]["total"] == pytest.approx(fast["summary"]["total"])
    back = c.post(f"/v1/boq/{r['id']}/reprice", data={"rate_overrides": json.dumps({line["id"]: None}), "remember": "false"}).json()
    rep = c.get(f"/v1/boq/{back['id']}").json()
    assert next(i for i in rep["items"] if i["id"] == line["id"])["status"] == "none"
    assert rep["summary"]["total"] == pytest.approx(full["summary"]["total"])
    pdf = c.get(f"/v1/boq/{r['id']}/files/tender_priced.pdf")           # rendered on first download
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_answers_go_to_the_agent(env):
    c, job, line, jobs = env
    from app.agent.tools import Job, ask_qs, item_context
    j = Job(str(jobs / job))
    ask_qs(j, line["id"], "What thickness?", ["25mm", "50mm"])
    assert c.get(f"/v1/boq/{job}/sheet").json()["summary"]["questions"] == 1
    r = c.post(f"/v1/boq/{job}/agent/answer", json={"item_id": line["id"], "answer": "25mm"})
    assert r.json()["open_questions"] == 0
    assert item_context(Job(str(jobs / job)), line["id"])["qs_answer"]["answer"] == "25mm"


def test_jobs_list_sheet_and_ui(env):
    c, job, line, _ = env
    r = c.post(f"/v1/boq/{job}/reprice", data={"rate_overrides": json.dumps({line["id"]: 5}), "remember": "false"}).json()
    ids = [j["id"] for j in c.get("/v1/jobs").json()["jobs"]]
    assert r["id"] in ids and job not in ids                     # only the latest version of an edit chain
    sh = c.get(f"/v1/boq/{r['id']}/sheet").json()
    assert {"rows", "bills", "summary", "runs"} <= set(sh) and sh["rows"][0]["book"] is not None
    assert c.get("/").status_code == 200 and "QS workbook" in c.get("/").text
    assert c.get("/ui/app.js").status_code == 200
    cfg = c.get("/v1/config").json()
    assert "key_set" in cfg["qs_agent"] and "sk-" not in json.dumps(cfg)


def test_fixing_uplift_reprices_market_lines(env):
    c, job, line, _ = env
    a = c.post(f"/v1/boq/{job}/market/accept", json={"item_id": line["id"], "price": 1000})
    j2 = a.json()["id"]
    r = c.post("/v1/qs/market-policy", json={"supply_only_uplift_pct": 15, "job": j2}).json()
    assert r["market_prices"]["supply_only_uplift_pct"] == 15 and r["repriced"] == 1
    it = next(i for i in c.get(f"/v1/boq/{r['id']}").json()["items"] if i["id"] == line["id"])
    assert it["rate"] == pytest.approx(1150) and any("15% supply-only" in b for b in it["basis"])
    assert c.get("/v1/config").json()["market_agent"]["policy"]["supply_only_uplift_pct"] == 15
    assert c.post("/v1/qs/market-policy", json={"supply_only_uplift_pct": 500}).status_code == 422


def test_market_to_qs_build_up(env, monkeypatch):
    from app.agent.tools import Job, item_context, evaluate, propose
    from app.market.agent import MarketRunner
    c, job, line, jobs = env
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test')
    r = MarketRunner(str(jobs / job), item_ids=[line['id']])
    r.post = lambda *a, **kw: fake_response()
    assert r.run()['state'] == 'finished'
    j = Job(str(jobs / job))
    iid = line['id']
    codes = item_context(j, iid)['market_components']
    assert len(codes) == 2 and codes[0]['rate'] == 1000
    mk = {'code': codes[0]['code'], 'qty': 0.5, 'note': 'Half unit material, VAT included; complementary work below'}
    assert not evaluate(j, iid, [mk])['ok']
    assert not evaluate(j, iid, [{'code': 'MK-invented', 'qty': 1}])['ok']
    other = next(i for i in j.order if i != iid)
    assert not evaluate(j, other, [mk])['ok']
    components = [mk, {'code': 'PL12', 'qty': 1}]
    ev = evaluate(j, iid, components)
    assert ev['ok'] and ev['rate'] == 700
    assert ev['components'][0]['market_evidence']['source'].startswith('https://')
    assert propose(j, iid, components, 'Material and complementary rate-book work; review scope before approval.', 0.99)['stored']
    assert j.load('proposals.json', {})[iid]['confidence'] == 0.79
    applied = c.post(f'/v1/boq/{job}/agent/apply', json={'item_ids':[iid]}).json()
    it = next(i for i in c.get(f"/v1/boq/{applied['id']}").json()['items'] if i['id'] == iid)
    assert it['rate'] == 700 and it['components'][0]['market_evidence']['supplier'] == 'Shop A'
    accepted = c.post(f"/v1/boq/{applied['id']}/agent/accept", json={'item_ids':[iid]}).json()
    assert not accepted['learned']
    it = next(i for i in c.get(f"/v1/boq/{accepted['id']}").json()['items'] if i['id'] == iid)
    assert it['components'][0]['market_evidence']['supplier'] == 'Shop A'
    assert c.post(f'/v1/boq/{job}/market/accept', json={'item_id': iid, 'candidate': 0}).status_code == 422


def test_family_search_prices_each_variant_in_one_request(env, monkeypatch):
    """ONE STUDIO family search: a lead line and its sibling sizes are searched in ONE request; each candidate is
    tagged with its variant and every variant gets its own grounded, normalised prices."""
    c, job, line, jobs = env
    from app.market.agent import MarketRunner
    measured = [i["id"] for i in c.get(f"/v1/boq/{job}").json()["items"] if i["kind"] == "measured"]
    lead = line["id"]
    sib = next(i for i in measured if i != lead)
    calls = []

    def post(url, body, headers, tries=5):
        calls.append(body)
        r = fake_response()
        cands = json.loads(r["output"][1]["content"][0]["text"])["candidates"]
        cands[0]["variant"], cands[1]["variant"] = lead, sib
        cands[2]["variant"], cands[3]["variant"] = lead, sib
        r["output"][1]["content"][0]["text"] = json.dumps({"candidates": cands, "search_notes": "family"})
        return r
    r = MarketRunner(str(jobs / job), item_ids=[lead], families={lead: [sib]})
    r.post = post
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    st = r.run()
    assert st["state"] == "finished" and len(calls) == 1
    assert st["tokens"]["requests"] == 1 and st["tokens"]["web_searches"] == 1
    assert '"variants"' in calls[0]["input"][0]["content"] and sib in calls[0]["input"][0]["content"]
    lines = {x["item_id"]: x for x in c.get(f"/v1/boq/{job}/market").json()["lines"]}
    assert {c_["supplier"] for c_ in lines[lead]["candidates"]} == {"Shop A", "Abroad"}
    assert {c_["supplier"] for c_ in lines[sib]["candidates"]} == {"Shop B"}  # "Invented" was not in the search: dropped
    assert lines[sib]["family_lead"] == lead
