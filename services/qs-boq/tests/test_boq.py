"""BoQ reading and pricing. Fixture: six real Kajiado bill pages (project expenses, substructure,
walling, mechanical fittings with qty-before-unit columns, electrical, PC & provisional sums) and a
SAMPLE rate library with placeholder rates."""
import io
import json
import os

import openpyxl
import pymupdf as fitz
import pytest

from app.boq.extract import extract
from app.boq.library import load
from app.boq.price import price_boq
from app.boq.service import run

FX = os.path.join(os.path.dirname(__file__), "fixtures")
PDF = open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read()
LIB = open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read()


@pytest.fixture(scope="module")
def boq():
    return extract(fitz.open(stream=PDF, filetype="pdf"))


@pytest.fixture(scope="module")
def priced():
    rates = load(LIB, "SAMPLE_rate_library.xlsx")
    return price_boq(PDF, rates)[1]["items"]


def item(items, page, ref, text=None):
    for it in items:
        if it["page"] == page and it["ref"] == ref and (text is None or text.lower() in (it.get("resolved") or it["text"]).lower()):
            return it
    raise AssertionError(f"no item p{page} {ref} {text}")


# ---------------------------------------------------------------- reading the bill like a QS
def test_measured_items_with_units_and_quantities(boq):
    a = item(boq["items"], 2, "A")
    assert a["unit"] == "m2" and a["qty"] == 38 and "50 mm thick under strip foundation" in a["text"]
    assert "Class 15" in a["leadin"]                                    # lead-in paragraph carried as context
    e = item(boq["items"], 2, "E")
    assert e["unit"] == "kg" and e["qty"] == 127 and "Ribbed reinforcement" in e["leadin"]


def test_quantity_before_unit_columns_and_ditto(boq):
    n = item(boq["items"], 4, "N", "50mm")
    assert n["unit"] == "nr" and n["qty"] == 2
    assert "gate valve" in n["resolved"]                                 # "50mm ditto" resolved
    q = item(boq["items"], 4, "Q")
    assert q["sub"] == "Unions" and "Unions" in q["resolved"]            # sub-heading context
    zero = item(boq["items"], 4, "E")
    assert zero["qty"] == 0                                               # zero quantities kept


def test_sub_items_and_centred_layout(boq):
    i1 = item(boq["items"], 5, "i)")
    assert i1["qty"] == 10 and "Miniature circuit breakers" in i1["leadin"]
    j = item(boq["items"], 5, "J")
    assert j["qty"] == 1 and "distribution board" in j["text"]


def test_sums_and_percentages(boq):
    fixed = [i for i in boq["items"] if i["kind"] == "fixed"]
    amounts = sorted(i["given_amount"] for i in fixed)
    assert 30_000_000 in amounts and 6_000_000 in amounts and 2_500_000 in amounts   # words-only sum parsed too
    assert sum(1 for i in boq["items"] if i["kind"] == "percent") >= 3


def test_running_totals_are_not_items(boq):
    assert not any("carried" in (i["text"] or "").lower() for i in boq["items"])
    assert any("carried" in t["text"].lower() for t in boq["totals"])


# ---------------------------------------------------------------- pricing from the rate library
def test_exact_spec_matches(priced):
    assert item(priced, 2, "C")["match"]["code"] == "C03" and item(priced, 2, "C")["status"] == "matched"
    vent = item(priced, 3, "C")
    assert vent["match"]["code"] == "W05" and vent["status"] == "matched"          # size + noun, not "150mm walling"
    assert item(priced, 5, "i)")["match"]["code"] == "L01"                         # SP = single pole


def test_size_conflict_is_scaled_not_matched(priced):
    v = item(priced, 4, "M")                     # 65mm valve, library has 25/50mm only
    assert v["status"] in ("scaled", "closest") and v["status"] != "matched"
    assert any("polated" in w or "differs" in w for w in v["why"])   # working is shown
    assert v["amount"] == 0                       # qty 0


def test_unequal_is_not_equal(priced):
    h = item(priced, 4, "H")                     # 32 x 25 unequal tee
    assert h["match"]["code"] != "M04"


def test_no_rate_left_blank(priced):
    sock = item(priced, 4, "w")                  # pipe sockets: nothing like it in the library
    assert sock["status"] == "none" and sock["amount"] is None


def test_fixed_sums_untouched_and_percent_on_sums_above(priced):
    c = next(i for i in priced if i["kind"] == "fixed" and i["given_amount"] == 30_000_000)
    assert c["amount"] == 30_000_000 and c["status"] == "fixed"
    pct = [i for i in priced if i["kind"] == "percent" and i.get("pct_base")]
    elec = next(p for p in pct if abs(p["pct_base"] - 20_630_000) < 1)
    assert elec["amount"] == pytest.approx(2_063_000)


def test_qs_override_wins():
    rates = load(LIB, "x.xlsx")
    base = price_boq(PDF, rates)[1]["items"]
    target = item(base, 4, "w")
    again = price_boq(PDF, rates, overrides={target["id"]: 520})[1]["items"]
    t2 = next(i for i in again if i["id"] == target["id"])
    assert t2["status"] == "user" and t2["amount"] == 520 * t2["qty"]


# ---------------------------------------------------------------- outputs
def test_workbook_has_live_formulas_and_pdf_has_rates():
    outs, rep = run(PDF, LIB, "SAMPLE_rate_library.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(outs["priced_boq.xlsx"]))
    ws = wb["Priced BoQ"]
    assert [ws.cell(4, c).value for c in (6, 7, 8)] == ["Qty", "Rate (KES)", "Amount (KES)"]
    assert ws["H5"].value.startswith("=IF(") and "F5*G5" in ws["H5"].value
    total_row = next(r for r in range(5, ws.max_row + 1) if (ws.cell(r, 4).value or "").startswith("TOTAL PRICE"))
    assert ws.cell(total_row, 8).value.startswith("=SUM(H5:")
    assert "SUMIFS" in wb["By bill"]["B4"].value
    assert {"Priced BoQ", "Grand summary", "Build-ups", "By bill", "QS review"} <= set(wb.sheetnames) <= \
        {"Priced BoQ", "Grand summary", "Build-ups", "By bill", "QS review", "Rate book gaps"}
    page = fitz.open(stream=outs["boq_pages.pdf"], filetype="pdf")[1]
    assert "18,500.00" in page.get_text()                                # C02 rate written on the page
    assert rep["summary"]["by_status"].get("matched", 0) >= 20
