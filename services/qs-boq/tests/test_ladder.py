"""Each step of the QS resolution ladder, on a bill laid out differently from Kajiado
(QTY before UNIT, no DESCRIPTION wording on the rows) and a small rate library."""
import json
import os

import pytest

FX = os.path.join(os.path.dirname(__file__), "fixtures")
PDF = open(os.path.join(FX, "synthetic_finishes_bill.pdf"), "rb").read()
LIB = open(os.path.join(FX, "ladder_library.csv"), "rb").read()


@pytest.fixture()
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_DIR", str(tmp_path))
    return tmp_path


def priced(kdir, overrides=None, remember=False, company=None):
    from app.boq.service import run
    outs, rep = run(PDF, LIB, "ladder_library.csv", "synthetic.pdf", overrides, None,
                    company, "company.csv" if company else None, remember=remember, knowledge_dir=str(kdir))
    return {i["ref"]: i for i in rep["items"]}, rep, outs


def test_thesaurus_and_size_scaling(kdir):
    it, _, _ = priced(kdir)
    a = it["A"]                                       # "15mm render" vs "plaster 12mm / 24mm"
    assert a["status"] in ("scaled", "built_up") and a["rate"] == pytest.approx(252.5)
    assert "Interpolated" in a["basis"][0] or "Interpolated" in a["components"][0]["description"]
    assert it["B"]["rate"] == pytest.approx(340.0)   # "Ditto 20mm" resolved and interpolated


def test_recipe_paint_coats(kdir):
    c, _, _ = priced(kdir)
    assert c["C"]["status"] == "built_up" and c["C"]["rate"] == pytest.approx(510.0)   # 170 x 3 coats
    assert c["C"]["components"][-1]["qty"] == 3


def test_recipe_window_by_area(kdir):
    it, _, _ = priced(kdir)
    d = it["D"]
    assert d["status"] == "built_up" and d["rate"] == pytest.approx(6870 * 1.2 * 1.5)
    assert d["components"][0]["qty"] == pytest.approx(1.8)


def test_steel_section_mass(kdir):
    it, _, _ = priced(kdir)
    e = it["E"]                                       # 50 x 3 CHS = 3.477 kg/m x 310
    assert e["status"] == "built_up" and e["rate"] == pytest.approx(310 * 3.477, rel=1e-3)


def test_class_scaling_with_unit_conversion(kdir):
    it, _, _ = priced(kdir)
    f = it["F"]                                       # class 20 slab, 100mm, in m2
    assert f["status"] == "scaled" and f["rate"] == pytest.approx(14100 * 0.1)
    assert any("converted" in b for b in f["basis"])


def test_unknown_item_left_blank_then_learned(kdir):
    it, rep, _ = priced(kdir)
    h = it["H"]
    assert h["status"] == "none" and h["amount"] is None
    # QS prices it once and asks to remember
    it2, rep2, _ = priced(kdir, overrides={h["id"]: {"rate": 25000, "note": "supplier quote Q-118"}}, remember=True)
    assert it2["H"]["status"] == "user"
    # next run, no overrides: priced from memory
    it3, _, _ = priced(kdir)
    assert it3["H"]["status"] == "learned" and it3["H"]["rate"] == 25000
    assert "supplier quote" in it3["H"]["basis"][0]
    saved = json.load(open(os.path.join(kdir, "mappings", rep["library_key"] + ".json")))
    assert len(saved) == 1


def test_company_price_list_wins(kdir):
    company = b"Code,Description,Unit,Rate\nCO-SENS,Smart parking sensor supply and install,NO,31000\n"
    it, rep, _ = priced(kdir, company=company)
    assert it["H"]["rate"] == 31000 and it["H"]["match"]["code"] == "CO-SENS"
    assert rep["company_rates"] == 1


def test_policy_from_company_layer(kdir):
    (kdir / "policy.json").write_text(json.dumps({"closest_floor": 99}))
    it, rep, _ = priced(kdir)
    assert rep["policy"]["closest_floor"] == 99
    assert all(i["status"] != "closest" for i in it.values())


def test_workbook_shows_build_ups(kdir):
    import io
    import openpyxl
    _, _, outs = priced(kdir)
    wb = openpyxl.load_workbook(io.BytesIO(outs["priced_boq.xlsx"]))
    bu = wb["Build-ups"]
    text = " ".join(str(c.value) for row in bu.iter_rows() for c in row if c.value)
    assert "WN1" in text and "PT1" in text and "ST1" in text


def test_mapping_api(kdir):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    r = c.post("/v1/qs/mappings/my-book", data={"description": "Sensors > Supply and install smart parking sensor",
                                                 "unit": "No", "rate": 27000})
    assert r.status_code == 200
    m = c.get("/v1/qs/mappings/my-book").json()
    assert m["count"] == 1
    assert c.get("/v1/qs/knowledge/policy").json()["closest_floor"] == 50
