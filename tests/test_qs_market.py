"""ONE STUDIO build 2b: Price Library, Market Agent results, batching, uplift, approval feedback, Price Index.

Proves the acceptance criterion: researching an item once improves the pricing of later matching lines and of future
tenders — while a contractor's private rates never reach another organisation or the shared index.
The Market Agent itself (OpenAI web search) is not called in tests: its finished output is placed in the engine's
job folder exactly as the agent writes it, and ONE STUDIO collects it from there.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import auth, pricelib, qs
from app.db import session_scope
from app.main import app
from app.models import EvidenceRef, MarketSearch, Organisation, PriceObservation, QsRun, RateBook
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_qs import _job


def _csv(rows):
    return ("Description,Unit,Price,VAT\n" + "\n".join(",".join(map(str, r)) for r in rows)).encode()


def _org_b():
    if not auth.authenticate("b2@market.example", "market-long-password"):
        auth.create_owner("b2@market.example", "market-long-password", "B", "Org Market B")
    c = TestClient(app)
    c.post("/login", data={"email": "b2@market.example", "password": "market-long-password"})
    uid, oid = auth.authenticate("b2@market.example", "market-long-password")
    return c, oid


def test_price_library_end_to_end(qs_engine):
    jid, tid = _job()
    with session_scope() as s:
        org_a = s.query(Organisation).filter_by(name="Test Organisation").one().id
        rb_id = s.query(RateBook).order_by(RateBook.id).first().id
        doc_id = qs.latest_run(s, jid, completed=True).document_id

    # 1. the organisation's supply-only uplift, then a fresh pricing run that carries it
    assert client.post("/price-library/settings", data={"supply_only_uplift_pct": 10}, follow_redirects=False).status_code == 303
    client.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": rb_id, "region": "", "document_id": doc_id})
    run_pending()
    with session_scope() as s:
        run = qs.latest_run(s, jid, completed=True)
        sid, run_id = run.service_id, run.id
    lines, basis = pricelib.open_lines(sid)
    assert lines and basis.get("currency") == "KES"
    l1, l2, l3 = lines[0], lines[1], lines[2]

    # 2. a supplier's published catalogue (shared, named) and our own price list (private)
    r = client.post("/price-library/import", data={"kind": "supplier_catalogue", "supplier": "Muthokinju", "basis": "supply"},
                    files={"file": ("catalogue.csv", _csv([[l1["search_hint"].replace(",", " "), l1["unit"], 5000, "incl"]]))},
                    follow_redirects=False)
    assert "1+prices" in r.headers["location"] or "1%20prices" in r.headers["location"], r.headers["location"]
    client.post("/price-library/import", data={"kind": "contractor_rate", "basis": "rate"},
                files={"file": ("our-rates.csv", _csv([[l2["search_hint"].replace(",", " "), l2["unit"], 862, "excl"]]))})
    with session_scope() as s:
        own = s.query(PriceObservation).filter_by(source="contractor_rate").one()
        assert own.scope == "private" and own.org_id == org_a and own.price == pytest.approx(862 * 1.16, abs=0.01)
        cat = s.query(PriceObservation).filter_by(source="supplier_catalogue").one()
        assert cat.scope == "private" and cat.org_id == org_a and cat.supplier == "Muthokinju"  # private until published
        found = pricelib.find_for_lines(s, org_a, [l1, l2, l3], None)
        cat_ev = cat.evidence_id
    assert found[l1["item_id"]][0][1].supplier == "Muthokinju"
    assert found[l2["item_id"]][0][1].source == "contractor_rate"
    b, org_b = _org_b()
    with session_scope() as s:
        assert l1["item_id"] not in pricelib.find_for_lines(s, org_b, [l1], None)  # not yet shared
    # publication needs its authority on record; a price list or a quote can never be published
    r = client.post("/price-library/publish", data={"evidence_id": cat_ev, "basis": "published_by_supplier", "note": ""}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    with session_scope() as s:
        own_ev = s.query(PriceObservation).filter_by(source="contractor_rate").one().evidence_id
    r = client.post("/price-library/publish", data={"evidence_id": own_ev, "basis": "published_by_supplier", "note": "https://example.com"},
                    follow_redirects=False)
    assert "stay+private" in r.headers["location"] or "stay%20private" in r.headers["location"]
    r = client.post("/price-library/publish", data={"evidence_id": cat_ev, "basis": "published_by_supplier",
                                                    "note": "Price list on https://muthokinju.example/prices"}, follow_redirects=False)
    assert "preview=" in r.headers["location"] and "n=1" in r.headers["location"]  # step 1: what would become shared
    with session_scope() as s:
        assert s.query(PriceObservation).filter_by(source="supplier_catalogue").one().scope == "private"
    client.post("/price-library/publish", data={"evidence_id": cat_ev, "basis": "published_by_supplier", "confirm_prices": "1",
                                                "note": "Price list on https://muthokinju.example/prices"})
    with session_scope() as s:
        cat = s.query(PriceObservation).filter_by(source="supplier_catalogue").one()
        assert cat.scope == "supplier" and cat.org_id is None
        assert s.query(EvidenceRef).filter_by(kind="publication_authority").count() == 1
        from app.models import CataloguePublication
        pub = s.query(CataloguePublication).one()
        assert pub.prices == 1 and pub.basis == "published_by_supplier" and pub.evidence_id == cat_ev
        pub_id = pub.id

    # another organisation sees the verified catalogue, never our private list
    with session_scope() as s:
        found_b = pricelib.find_for_lines(s, org_b, [l1, l2], None)
    assert l1["item_id"] in found_b and l2["item_id"] not in found_b
    assert "Muthokinju" in b.get("/price-index?q=" + l1["search_hint"].split()[0]).text
    # withdrawal: back to our organisation only; the record stays
    client.post("/price-library/withdraw", data={"publication_id": pub_id, "reason": "supplier asked us to"})
    with session_scope() as s:
        assert l1["item_id"] not in pricelib.find_for_lines(s, org_b, [l1], None)
        assert l1["item_id"] in pricelib.find_for_lines(s, org_a, [l1], None)
    client.post("/price-library/publish", data={"evidence_id": cat_ev, "basis": "published_by_supplier", "confirm_prices": "1",
                                                "note": "Price list on https://muthokinju.example/prices"})

    # 3. batching: identical wording + unit + spec is searched once
    dup = dict(l3, item_id="IDUP")
    groups = pricelib.batch([l3, dup, l1])
    assert groups[l3["item_id"]] == [l3["item_id"], "IDUP"] and len(groups) == 2

    # 4. a finished Market Agent search: its usable prices join the shared library with their evidence
    jdir = os.path.join(qs_engine["jobs_dir"], sid, "agent")  # where the Market Agent writes its results
    os.makedirs(jdir, exist_ok=True)
    json.dump({"state": "finished", "tokens": {"input": 12000, "output": 800}}, open(os.path.join(jdir, "market_run.json"), "w"))
    json.dump({l3["item_id"]: {"item_id": l3["item_id"], "candidates": [
        {"supplier": "Shop One", "product": "Product A", "url": "https://shop-one.example/p/1", "url_title": "Product A",
         "price": 1200, "currency": "KES", "unit_price": 1200.0, "usable": True, "as_of": None, "price_basis": "supply", "sold_as": "each"},
        {"supplier": "Shop Two", "product": "Product A2", "url": "https://shop-two.example/p/9", "price": 1400, "currency": "KES",
         "unit_price": 1400.0, "usable": True, "as_of": None, "price_basis": "supply", "sold_as": "each"},
        {"supplier": "Wrong", "product": "Other thing", "url": "https://x.example", "price": 9, "currency": "KES",
         "unit_price": 9.0, "usable": False, "as_of": None, "price_basis": "supply"}]}},
              open(os.path.join(jdir, "market.json"), "w"))
    with session_scope() as s:
        ms = MarketSearch(job_id=jid, run_id=run_id, service_id=sid, groups={l3["item_id"]: [l3["item_id"]]}, created_by="t")
        s.add(ms)
        s.flush()
        ms_id = ms.id
    assert pricelib.poll(ms_id, org_a) == {"state": "done", "ingested": 2}  # the unusable candidate is not kept
    with session_scope() as s:
        web = s.query(PriceObservation).filter_by(source="web").all()
        assert len(web) == 2 and all(o.scope == "shared" and o.evidence_id for o in web)
        ms = s.get(MarketSearch, ms_id)
        assert ms.state == "done" and ms.tokens["input"] == 12000

    # the Market prices tab shows what the library knows, best first
    page = client.get(f"/jobs/{jid}/qs/market").text
    assert "Muthokinju" in page and "Shop One" in page and "median KES 1,300.00 (2 prices)" in page

    # 5. the QS puts prices on the bill: catalogue (supply → +10% uplift), own rate (complete rate), web median
    p = pricelib.proposals(jid, org_a)
    sug3 = next(x for x in p["lines"] if x["line"]["item_id"] == l3["item_id"])["suggested"]
    form = {f"choice_{l1['item_id']}": f"obs:{cat.id}", f"choice_{l2['item_id']}": f"obs:{own.id}",
            f"choice_{l3['item_id']}": "median:" + ",".join(map(str, sug3["ids"]))}
    r = client.post(f"/jobs/{jid}/qs/market/accept", data=form, follow_redirects=False)
    assert "3+market" in r.headers["location"] or "3%20market" in r.headers["location"], r.headers["location"]
    with session_scope() as s:
        new = qs.latest_run(s, jid, completed=True)
        assert new.action == "market" and new.previous_id == run_id
        new_sid = new.service_id
    rates = {i["id"]: i for i in qs.items(new_sid, "market")}
    assert rates[l1["item_id"]]["rate"] == pytest.approx(5500.0)           # 5,000 supply + 10% uplift
    assert rates[l2["item_id"]]["rate"] == pytest.approx(862 * 1.16, abs=0.01)  # a complete rate: no uplift
    assert rates[l3["item_id"]]["rate"] == pytest.approx(1300 * 1.10)       # median of two web prices + uplift

    # 6. approve: give the remaining unpriced lines a rate, approve, and the QS decisions become private knowledge
    none_ids = [i["id"] for i in qs.items(new_sid, "none")]
    if none_ids:
        client.post(f"/jobs/{jid}/qs/reprice", data={f"rate_{i}": "750" for i in none_ids})
    with session_scope() as s:
        final = qs.latest_run(s, jid, completed=True)
    r = client.post(f"/jobs/{jid}/qs/approve", data={"run_id": final.id}, follow_redirects=False)
    assert "Approved" in r.headers["location"] and "saved+to+your+Price+Library" in r.headers["location"].replace("%20", "+")
    run_pending()  # the follow-up that writes the approved price into the Form of Tender
    with session_scope() as s:
        appr = s.query(PriceObservation).filter_by(source="approved_tender_rate", org_id=org_a).all()
        assert len(appr) >= 3 and all(o.scope == "private" and o.approval == "qs_approved" for o in appr)
        # a future tender: the same line is answered from the approved rate, first
        future = dict(l1, item_id="FUTURE")
        best = pricelib.find_for_lines(s, org_a, [future], None)["FUTURE"][0][1]
        assert best.source == "approved_tender_rate" and best.price == pytest.approx(5500.0)
        # …but never for another organisation
        assert all(o.source != "approved_tender_rate" for _, o in pricelib.find_for_lines(s, org_b, [future], None).get("FUTURE", []))
    assert "reconciled" in client.get(f"/jobs/{jid}/qs").text

    # 7. the index: shared prices for everyone, our own marked and only for us
    mine = client.get("/price-index").text
    theirs = b.get("/price-index").text
    marker = '<span class="pill">yours</span></td>'.replace("</td>", "")  # the row badge (the intro text has one too)
    assert mine.count(marker) > 1 and theirs.count(marker) == 1
    assert "Shop One" in theirs or "Shop Two" in theirs


def test_products_are_searched_workmanship_is_not():
    from app.pricelib import line_kind
    product = ["LIGHT FITTINGS 1200mm 2x18W bare batten fitting as Osram or approved equal",
               "ii) 32A SP MCB", "6 ways 100A SPN Consumer Unit as Schneider Electric Acti 9",
               "Type ML-20m Highmast c/w 200W floodlight", "Surveillance Cameras", "100mm Sweep Tee"]
    work = ["Floor Finishes Cement sand 1:3 screeds backings beds etc 25 x 335 mm wide treads",
            "Modular steel frame with steel plates covering formwork to sides of columns",
            "15mm thick waterproofed cement and sand (1:3) backings", "130mm thick roof slab",
            "Approved hessian based damp proof course to 200mm thick walling in cement/sand mortar"]
    assert all(line_kind({"description": t, "unit": "nr"}) == "product" for t in product)
    assert all(line_kind({"description": t, "unit": "m2"}) == "work" for t in work)
    from app.pricelib import suggestion
    a, b = PriceObservation(id=1, price=180.0, price_basis="supply"), PriceObservation(id=2, price=3000.0, price_basis="supply")
    s = suggestion([(1.0, a), (1.0, b)])
    assert s["spread"] == 16.7 and not s["agree"]


def test_freshness_and_spec_rules():
    from datetime import date, timedelta
    old = (date.today() - timedelta(days=45)).isoformat()
    steel = PriceObservation(source="web", description="Y12 high yield steel bar", observed_on=old, unit="kg", key="y12 bar")
    fitting = PriceObservation(source="web", description="32A SP MCB", observed_on=old, unit="nr", key="32a sp mcb")
    assert not pricelib.is_fresh(steel) and pricelib.is_fresh(fitting)  # steel expires after 30 days, fittings after 90
    line = {"item_id": "I1", "unit": "nr", "spec": {"amp": ["32"]}, "search_hint": "32A SP MCB"}
    assert pricelib.score(line, PriceObservation(unit="nr", spec={"amp": ["32"]}, key="32a sp mcb", price=1, source="web"), None) >= 1
    assert pricelib.score(line, PriceObservation(unit="nr", spec={"amp": ["63"]}, key="63a sp mcb", price=1, source="web"), None) is None
    assert pricelib.score(line, PriceObservation(unit="m", spec={"amp": ["32"]}, key="32a sp mcb", price=1, source="web"), None) is None


def test_families_share_one_search_and_cost_is_never_guessed():
    from app.config import settings
    from app.pricelib import batch, families, search_cost
    mk = lambda i, h, spec, unit="nr": {"item_id": i, "search_hint": h, "spec": spec, "unit": unit}  # noqa: E731
    lines = [mk("A", "10A SP MCB", {"amp": ["10"]}), mk("B", "20A SP MCB", {"amp": ["20"]}), mk("C", "32A SP MCB", {"amp": ["32"]}),
             mk("D", "32A SP MCB", {"amp": ["32"]}),                       # identical to C: same group
             mk("E", "2 core 6mm2 PVC/SWA cable", {"core": ["2"], "csa": ["6"]}, "m"),
             mk("F", "4 core 16mm2 PVC/SWA cable", {"core": ["4"], "csa": ["16"]}, "m"),
             mk("G", "Surveillance cameras", {})]
    g = batch(lines)
    assert g["C"] == ["C", "D"] and len(g) == 6
    f = families(lines, g)
    assert f == {"A": ["B", "C"], "E": ["F"], "G": []}  # 7 lines -> 3 web searches
    assert search_cost({"input": 1_000_000, "output": 100_000, "web_searches": 10})["usd"] is None  # no prices set: no guess
    old = (settings.market_price_in, settings.market_price_out, settings.market_price_search, settings.usd_to_kes)
    try:
        for k, v in (("market_price_in", 2.0), ("market_price_out", 8.0), ("market_price_search", 0.01), ("usd_to_kes", 130.0)):
            object.__setattr__(settings, k, v)
        c = search_cost({"input": 1_000_000, "output": 100_000, "web_searches": 10})
        assert c["usd"] == pytest.approx(2.0 + 0.8 + 0.1) and c["kes"] == pytest.approx(2.9 * 130)
    finally:
        for k, v in zip(("market_price_in", "market_price_out", "market_price_search", "usd_to_kes"), old):
            object.__setattr__(settings, k, v)
