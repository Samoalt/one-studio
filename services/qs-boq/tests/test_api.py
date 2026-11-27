"""HTTP contract: price -> queue -> QS reprice (learned) -> sourcing -> market prices."""
import json
import os

import pytest
from fastapi.testclient import TestClient

FX = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KNOWLEDGE_DIR", str(tmp_path / "kb"))
    import importlib
    import app.main as m
    importlib.reload(m)
    return TestClient(m.app)


def _price(c, lib="ladder_library.csv", pdf="synthetic_finishes_bill.pdf"):
    with open(os.path.join(FX, pdf), "rb") as t, open(os.path.join(FX, lib), "rb") as l:
        r = c.post("/v1/boq/price", files={"tender_pdf": (pdf, t, "application/pdf"), "rate_library": (lib, l, "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def test_health(c):
    assert c.get("/health").json()["service"] == "qs-boq"


def test_roundtrip_and_files(c):
    j = _price(c, "SAMPLE_rate_library.xlsx", "kajiado_boq_sample.pdf")
    for url in j["files"].values():
        assert c.get(url).status_code == 200
    todo = c.get(f"/v1/boq/{j['id']}/items", params={"status": "none"}).json()
    assert todo["count"] > 0
    a, b = todo["items"][0]["id"], todo["items"][1]["id"]
    r1 = c.post(f"/v1/boq/{j['id']}/reprice", data={"rate_overrides": json.dumps({a: 999})}).json()
    r2 = c.post(f"/v1/boq/{r1['id']}/reprice", data={"rate_overrides": json.dumps({b: 555})}).json()
    items = {i["id"]: i for i in c.get(f"/v1/boq/{r2['id']}").json()["items"]}
    assert items[a]["rate"] == 999 and items[b]["rate"] == 555      # earlier QS overrides are kept
    assert items[a]["status"] == "user"


def test_sourcing_and_market_prices(c):
    j = _price(c)
    src = c.get(f"/v1/boq/{j['id']}/sourcing").json()
    assert src["count"] >= 1 and src["rate_basis"]["vat_inclusive"] is True
    line = src["items"][0]
    assert line["search_hint"] and "supply" not in line["search_hint"].lower()
    body = {"prices": [
        {"item_id": line["item_id"], "price": 1000, "unit": line["unit"], "vat": "excl", "price_basis": "supply",
         "confidence": 0.7, "sources": [{"supplier": "Example Ltd", "url": "https://example.co.ke/x", "price": 1000, "as_of": "2026-11-20"}]},
        {"item_id": line["item_id"], "price": 5, "unit": "kg"},
        {"item_id": "NOPE", "price": 1}]}
    r = c.post(f"/v1/boq/{j['id']}/market-prices", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert len(out["rejected"]) == 2
    it = next(i for i in c.get(f"/v1/boq/{out['id']}").json()["items"] if i["id"] == line["item_id"])
    assert it["status"] == "market" and it["rate"] == pytest.approx(1160.0)     # +16% VAT to match the rate book
    assert any("example.co.ke" in b for b in it["basis"])
    assert c.get(f"/v1/qs/mappings/{j['library_key']}").json()["count"] == 0      # market prices are not learned


def test_market_uplift_from_policy(c, tmp_path):
    os.makedirs(tmp_path / "kb", exist_ok=True)
    r = c.put("/v1/qs/knowledge/policy", data={"body": json.dumps({"market_prices": {"vat_pct": 16, "supply_only_uplift_pct": 25}})})
    assert r.status_code == 200
    j = _price(c)
    line = c.get(f"/v1/boq/{j['id']}/sourcing").json()["items"][0]
    out = c.post(f"/v1/boq/{j['id']}/market-prices", json={"prices": [
        {"item_id": line["item_id"], "price": 1000, "unit": line["unit"], "vat": "incl", "price_basis": "supply"}]}).json()
    it = next(i for i in c.get(f"/v1/boq/{out['id']}").json()["items"] if i["id"] == line["item_id"])
    assert it["rate"] == pytest.approx(1250.0)


def test_firm_lines_need_force(c):
    j = _price(c)
    firm = next(i for i in c.get(f"/v1/boq/{j['id']}").json()["items"] if i["status"] in ("matched", "built_up", "scaled"))
    r = c.post(f"/v1/boq/{j['id']}/market-prices", json={"prices": [{"item_id": firm["id"], "price": 1, "unit": firm["unit"]}]})
    assert r.status_code == 422
