"""Real-world bill hierarchies (patterns found in the Kajiado Modern Market tender, reproduced synthetically - no tender
pages in Git): a grand summary titled on its own page with '1.00'-style numbering and a printed contingency; sections
in a different order from the grand summary; a header printed QTY | UNIT over data laid out unit | quantity."""
import pymupdf as fitz

from app.boq.extract import extract
from app.boq.service import run

COLS = [("ITEM", 42), ("DESCRIPTION", 80), ("QTY", 352), ("UNIT", 392), ("RATE", 442), ("AMOUNT", 502)]
RATES = (b"Code,Description,Unit,Rate (KES)\n"
         b"W1,Masonry walling 200mm thick in cement and sand mortar,SM,2000\n"
         b"P1,Cement and sand render 15mm thick to walls,SM,600\n"
         b"E1,Cut to spoil in soft material,CM,500\n")


def _bill(doc, title, rows, closing, swapped=False):
    p = doc.new_page(width=595, height=842)
    for name, x in COLS:
        p.insert_text((x, 60), name, fontsize=9)
    p.insert_text((80, 80), title, fontsize=9)
    y = 100
    for ref, desc, unit, qty in rows:
        p.insert_text((42, y), ref, fontsize=9)
        p.insert_text((80, y), desc, fontsize=9)
        # the tender prints QTY | UNIT in its header but lays the rows out unit | quantity
        p.insert_text((356 if swapped else 392, y), unit if swapped else unit, fontsize=9)
        p.insert_text((388 if swapped else 356, y), f"{qty:.2f}" if swapped else f"{qty:.2f}", fontsize=9)
        y += 20
    p.insert_text((80, y + 20), closing, fontsize=9)
    for x in (38, 76, 348, 388, 436, 496, 557):
        p.draw_line((x, 48), (x, y + 30), width=.5)


def _tender() -> bytes:
    doc = fitz.open()
    _bill(doc, "SERVICE BUILDING", [("A", "Masonry walling 200mm thick in cement and sand mortar", "SM", 100),
                                    ("B", "Cement and sand render 15mm thick to walls", "SM", 200)],
          "TOTAL SERVICE BUILDING CARRIED TO GRAND SUMMARY")
    _bill(doc, "POWER HOUSE", [("A", "Cut to spoil in soft material", "m3", 40)], "TOTAL FOR POWER HOUSE TO GRAND SUMMARY", swapped=True)
    doc.new_page(width=595, height=842).insert_text((250, 400), "GRAND SUMMARY", fontsize=14)
    g = doc.new_page(width=595, height=842)
    for name, x in (("ITEM", 42), ("DESCRIPTION", 80), ("FOR TENDERER USE ONLY", 400)):
        g.insert_text((x, 60), name, fontsize=9)
    for i, (n, name) in enumerate((("1.00", "POWER HOUSE"), ("2.00", "SERVICE BUILDING"))):
        g.insert_text((42, 100 + 30 * i), n, fontsize=9)
        g.insert_text((80, 100 + 30 * i), name, fontsize=9)
    g.insert_text((80, 200), "SUB-TOTAL", fontsize=9)
    g.insert_text((80, 230), "ADD CONTINGENCY (7.5%)", fontsize=9)
    g.insert_text((80, 260), "GRAND TOTAL CARRIED TO FORM OF TENDER (VAT INCLUSIVE)", fontsize=9)
    for x in (38, 76, 396, 520):
        g.draw_line((x, 48), (x, 280), width=.5)
    return doc.tobytes()


def test_a_header_printed_qty_unit_over_unit_quantity_rows_is_read_by_its_cells():
    b = extract(fitz.open(stream=_tender(), filetype="pdf"))
    cut = next(i for i in b["items"] if "spoil" in i["text"])
    assert cut["unit"] == "m3" and cut["qty"] == 40.0


def test_every_section_flows_to_its_own_grand_summary_line_once_and_the_contingency_is_added():
    _, rep = run(_tender(), RATES, "rates.csv", "tender.pdf")
    st, s = rep["structure"], rep["summary"]
    assert st["grand_summary_page"] == 4 and [b["bill"] for b in st["grand_summary_order"]] == ["1", "2"]
    by = {b["text"]: b["pages"] for b in st["summary_bills"]}
    assert by["1.00 POWER HOUSE"] == [2, 2] and by["2.00 SERVICE BUILDING"] == [1, 1]   # by name, not by page order
    codes = {f["code"] for f in s["reconciliation"]["findings"]}
    assert not codes & {"orphan_rows", "section_not_in_summary", "summary_line_without_bill", "summary_name_mismatch"}
    lines = round(sum(i["amount"] for i in rep["items"] if i.get("amount")), 2)
    assert s["subtotal"] == lines == round(sum(b["amount"] for b in s["reconciliation"]["summary_bills"]), 2)
    add = s["additions"][0]
    assert add["rate"] == 7.5 and add["amount"] == round(lines * 0.075, 2) and s["total"] == round(lines + add["amount"], 2)
    assert s["tax_treatment"] == "inclusive"
    w = {x["line"]: x["amount"] for x in rep["total_writes"] if x["page"] == 4}
    assert w["Sub-total"] == lines and w["Total carried to Form of Tender"] == s["total"]
