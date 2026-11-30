"""The A10 laboratory's construction tender (fictional): its bill is read and priced by the engine itself.
No expected totals are written here: every amount is checked against its own quantity and the rate book's rate."""
import csv
import io
import os

import pymupdf as fitz

from app.boq.extract import extract
from app.boq.service import run

FX = os.path.join(os.path.dirname(__file__), "fixtures")
PDF = open(os.path.join(FX, "lab_construction_tender.pdf"), "rb").read()
RATES = open(os.path.join(FX, "lab_construction_rates.csv"), "rb").read()


def _page_lines():
    """The bill as printed: ITEM, DESCRIPTION (start), UNIT, QTY - read from the page text, not from the engine."""
    doc = fitz.open(stream=PDF, filetype="pdf")
    page = next(p for p in doc if "BILL NO." in p.get_text())
    rows = {}
    for x0, y0, x1, y1, w, *_ in page.get_text("words"):
        rows.setdefault(round(y1), []).append((x0, w))
    out = []
    for y in sorted(rows):
        ws = sorted(rows[y])
        if ws[0][1] in "ABCDEFGH" and len(ws[0][1]) == 1 and ws[0][0] < 60:
            out.append(ws[0][1])
    return out


def test_every_printed_item_is_read_as_a_payable_measured_line():
    b = extract(fitz.open(stream=PDF, filetype="pdf"))
    refs = [i["ref"] for i in b["items"] if i["row_class"] == "measured"]
    assert refs == _page_lines() and refs                      # nothing lost, nothing invented
    assert all(i["qty"] and i["unit"] for i in b["items"])


def test_the_rate_book_prices_every_line_and_the_arithmetic_holds():
    rates = {(r["Description"].strip()): float(r["Rate (KES)"]) for r in csv.DictReader(io.StringIO(RATES.decode().split("\n", 1)[1]))
             if r.get("Rate (KES)")}
    _, rep = run(PDF, RATES, "rates.csv", "tender.pdf")
    items = [i for i in rep["items"] if i["row_class"] == "measured"]
    assert items and all(i["rate"] is not None for i in items)
    for i in items:
        assert abs(i["amount"] - i["qty"] * i["rate"]) < 0.01
        assert i["rate"] in rates.values()                        # a rate from the contractor's own book, never invented
    assert abs(rep["summary"]["total"] - sum(i["amount"] for i in items)) < 0.01
