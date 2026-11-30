"""Structural BoQ: row classes, payable rows only, the tender's own summary structure, reconciliation.
The Nyamache extract (6 pages of a public county tender) is a regression fixture; the rules are generic."""
import os

import pymupdf as fitz

from app.boq import structure as st
from app.boq.extract import extract
from app.boq.service import run

FX = os.path.join(os.path.dirname(__file__), "fixtures")
NY = open(os.path.join(FX, "nyamache_boq_extract.pdf"), "rb").read()
LIB = open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read()


def test_generic_preliminary_clauses():
    c = lambda text: st.prelim_class({"text": text})  # noqa: E731
    assert c("The Employer: Ministry of Roads P.O. Box 1, Nairobi") == "descriptive"
    assert c("Resident Engineer The Resident Engineer for the works shall be appointed by the Employer") == "descriptive"
    assert c("Definitions Terms used in these bills shall have the meanings in the conditions") == "descriptive"
    assert c("Tenderers are advised to visit the site before tendering") == "instruction"
    assert c("Insurance of the Works Allow for insuring the works against all risks") == "prelim_obligation"
    assert c("Site Office The Contractor shall provide and maintain an office for the Engineer") == "prelim_obligation"
    assert c("Training Levy The Contractor's attention is drawn to the training levy payable") == "prelim_obligation"
    # party names never carry a preliminaries weight ("Quantity Surveyor" is not "survey")
    title, body = st.cost_text({"text": "Samples The contractor shall submit samples to the Quantity Surveyor for approval"})
    assert "surveyor" not in body.lower()


def test_nyamache_parties_are_never_priced():
    b = extract(fitz.open(stream=NY, filetype="pdf"))
    parties = [i for i in b["items"] if i["page"] == 1]
    assert len(parties) == 7 and {i["row_class"] for i in parties} == {"descriptive"}
    outs, rep = run(NY, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    items = {(i["page"], i["ref"]): i for i in rep["items"]}
    for ref in "ABCDEFG":
        it = items[(1, ref)]
        assert it["status"] == "descriptive" and it["amount"] is None, it
    # Lighting and Power, Insurance: payable preliminaries (no measured works in this extract, so the % allowance is nil)
    for key in ((2, "F"), (4, "D")):
        assert items[key]["row_class"] == "prelim_obligation" and items[key]["status"] in ("policy", "included")
    rec = rep["reconciliation"]
    assert not [f for f in rec["findings"] if f["code"] == "priced_non_payable"]
    assert rec["subtotal"] == round(sum(i["amount"] or 0 for i in rep["items"]), 2)
    # nothing written onto the descriptive rows of the priced tender page
    page1 = fitz.open(stream=outs["tender_priced.pdf"], filetype="pdf")[0].get_text()
    assert "109,456" not in page1


def test_nyamache_grand_summary_structure_and_vat():
    doc = fitz.open(stream=NY, filetype="pdf")
    s = st.structure(extract(doc), doc)
    assert [x["bill"] for x in s["grand_summary_order"]] == ["1", "2", "3", "4", "5"]
    assert "PRELIMINARIES" in s["grand_summary_order"][0]["text"] and "MECHANICAL" in s["grand_summary_order"][-1]["text"]
    assert s["tax"]["treatment"] == "inclusive" and s["grand_summary_page"] == 6
    assert s["never_priced"] >= 7 and s["payable"] >= 9
    rec = st.reconcile([], s, rates_include_vat=False)
    assert any(f["code"] == "rates_exclude_vat" for f in rec["findings"])


def _bill(rows, summary):
    d = fitz.open()
    p = d.new_page()
    p.insert_text((40, 60), "ITEM   DESCRIPTION                         UNIT   QTY   RATE   AMOUNT", fontsize=8)
    y = 80
    for r in rows:
        p.insert_text((40, y), r, fontsize=8)
        y += 14
    q = d.new_page()
    y = 60
    for r in summary:
        q.insert_text((40, y), r, fontsize=9)
        y += 16
    return d


def test_reconciliation_rules():
    items = [dict(id="I1", row_class="measured", amount=100.0, group="Bill 1"),
             dict(id="I2", row_class="descriptive", amount=50.0, status="policy", group="Bill 1"),
             dict(id="I3", row_class="provisional_sum", given_amount=1000.0, amount=900.0, group="Bill 1"),
             dict(id="I4", row_class="measured", amount=None, group="Bill 2")]
    s = st.structure({"items": [dict(it, page=1, kind="measured") for it in items], "totals": []})
    for b in s["bills"]:
        b["employer_sums"] = b["employer_sums"]
    rec = st.reconcile(items, s, tax_rate=16)
    codes = {f["code"] for f in rec["findings"]}
    assert {"priced_non_payable", "employer_sum_changed", "unpriced_payable", "bill_zero"} <= codes
    assert rec["subtotal"] == 1000.0           # the descriptive amount is never counted
    assert rec["tax"] == 160.0 and rec["total"] == 1160.0 and not rec["complete"]
    d = _bill([], ["GRAND SUMMARY", "1  PRELIMINARIES", "2  SUBSTRUCTURE", "Add VAT at 16%", "TOTAL CARRIED TO FORM OF TENDER"])
    summ = st.summary_pages(d, {"items": [dict(page=1)], "totals": []})
    g = [x for x in summ if x["kind"] == "grand_summary"][0]
    assert g["tax"] == dict(treatment="added", rate=16.0, text=g["tax"]["text"]) and [x["bill"] for x in g["bills"]] == ["1", "2"]
    assert any(f["code"] == "vat_twice" for f in st.reconcile([], {"bills": [], "tax": g["tax"]}, rates_include_vat=True)["findings"])
