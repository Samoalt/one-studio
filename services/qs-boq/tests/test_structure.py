"""Structural BoQ: row classes, payable rows only, the tender's own summary structure, reconciliation.
The Nyamache extract (6 pages of a public county tender) is a regression fixture; the rules are generic."""
import io
import os

import openpyxl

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
    assert s["never_priced"] >= 7 and s["payable"] + s["row_classes"].get("prelim_included", 0) >= 9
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


# ---------------------------------------------------------------- specialist build 02 (cross-audit B01, B03, B06)
HI = open(os.path.join(FX, "nyamache_boq_hierarchy.pdf"), "rb").read()


def test_b03_sections_carry_to_the_tenders_five_bills():
    """Nyamache's internal sections -> parent bills (closed by 'carried to grand summary') -> the grand summary's five
    lines, in the tender's own order; every row carries to exactly one bill."""
    doc = fitz.open(stream=HI, filetype="pdf")
    b = extract(doc)
    s = st.structure(b, doc)
    assert [(x["bill"], x["text"]) for x in s["summary_bills"]] == [
        ("1", "1 PRELIMINARIES"), ("2", "2 BUILDER'S WORK"), ("3", "3 PRIME COST & PROVISIONAL SUMS"),
        ("4", "4 ELECTRICAL WORKS"), ("5", "5 MECHANICAL WORKS")]
    assert not s["hierarchy_findings"]
    assert all(it.get("summary_bill") for it in b["items"])
    pc = next(x for x in s["summary_bills"] if x["bill"] == "3")
    assert {b["items"][int(i[1:]) - 1]["row_class"] for sec in pc["sections"] for i in sec["items"]} == {"provisional_sum"}
    elec = next(x for x in s["summary_bills"] if x["bill"] == "4")
    assert "Carried to Grand Summary".upper() in elec["closed_by"].upper()
    rec = st.reconcile(b["items"], s)
    assert [x["bill"] for x in rec["summary_bills"]] == ["1", "2", "3", "4", "5"]
    assert not [f for f in rec["findings"] if f["code"] in ("orphan_rows", "hierarchy_mismatch")]
    assert rec["summary_bills"][2]["amount"] == 0                      # employer's sums are not priced by extraction
    # the shorter extract: one parent bill closed, four grand-summary lines with no pages -> reported, never guessed
    doc2 = fitz.open(stream=NY, filetype="pdf")
    s2 = st.structure(extract(doc2), doc2)
    assert [x["bill"] for x in s2["summary_bills"]] == ["1"]
    assert sum(1 for f in s2["hierarchy_findings"] if f["code"] == "summary_line_without_bill" and f["severity"] == "blocking") == 4


def test_b01_one_commercial_total():
    """The reconciled total is the pricing summary's total, the workbook's grand summary and what the app records."""
    outs, rep = run(HI, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    assert rep["summary"]["total"] == rep["reconciliation"]["total"]
    assert rep["summary"]["line_sum"] == round(sum(i["amount"] or 0 for i in rep["items"]), 2)
    assert [b["bill"] for b in rep["summary"]["reconciliation"]["summary_bills"]] == ["1", "2", "3", "4", "5"]
    wb = openpyxl.load_workbook(io.BytesIO(outs["priced_boq.xlsx"]))
    gs = wb["Grand summary"]
    assert [gs.cell(r, 1).value for r in range(2, 7)] == ["1", "2", "3", "4", "5"]
    assert all("SUMIFS" in gs.cell(r, 3).value for r in range(2, 7))
    last = max(r for r in range(1, gs.max_row + 1) if (gs.cell(r, 2).value or "").startswith("TOTAL CARRIED TO FORM OF TENDER"))
    assert "VAT inclusive" in gs.cell(last, 2).value
    # tax added by the tender: the one total includes it
    rec = st.reconcile([dict(id="I1", row_class="measured", amount=1000.0, group="B")],
                       st.structure({"items": [dict(id="I1", page=1, kind="measured", row_class="measured", group="B")], "totals": []}),
                       tax_rate=16)
    summ = st.authority({"total": 1000.0}, rec)
    assert summ["total"] == 1160.0 and summ["subtotal"] == 1000.0 and summ["line_sum"] == 1000.0 and summ["tax"] == 160.0


def test_b06_payable_included_or_for_the_qs():
    """An obligation is not automatically a payable item. Separately payable, included in the rates, or (when the
    cost is named only in passing) left for the QS - never auto-priced."""
    def cls(text):
        it = {"text": text, "kind": "prelim"}
        return st.row_class(it)
    cases = {
        "Architect County Architect, Department of Public Works, P.O. Box 1": "descriptive",                  # identification
        "Site Office The Contractor shall provide and maintain a site office for the Engineer": "prelim_obligation",  # temporary facilities
        "Working Hours The Contractor shall comply with the working hours of good employers in the trade": "prelim_included",  # in the rates
        "Insurance of the Works Allow for insuring the works against all risks": "prelim_obligation",          # separately priced
        "The Contractor shall comply with all regulations including those on safety of workpeople": "prelim_uncertain",  # ambiguous
    }
    for text, want in cases.items():
        assert cls(text) == want, (text, cls(text))
    # the printed provisional sum is the employer's, kept as printed
    assert st.row_class({"kind": "fixed", "text": "Allow a provisional sum of KSh 500,000 for testing", "leadin": ""}) == "provisional_sum"
    # an uncertain clause is never priced by policy: left for the QS, and it blocks reconciliation until decided
    outs, rep = run(NY, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    unc = [i for i in rep["items"] if i.get("row_class") == "prelim_uncertain"]
    assert all(i["status"] == "none" and i["amount"] is None and "QS review" in i["basis"][0] for i in unc)
    inc = [i for i in rep["items"] if i.get("row_class") == "prelim_included"]
    assert all(i["status"] == "included" for i in inc)


# ---------------------------------------------------------------- C01: the original pages carry the reconciled totals
def test_c01_original_pages_carry_the_reconciled_hierarchy():
    outs, rep = run(HI, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    rec, writes = rep["reconciliation"], rep["total_writes"]
    money = lambda x: f"{x:,.2f}"  # noqa: E731
    doc = fitz.open(stream=outs["tender_priced.pdf"], filetype="pdf")
    # the parent closing lines carry the parent bill; the grand summary page carries every bill and the one total
    for b in rec["summary_bills"]:
        close = [w for w in writes if w["basis"] == f"grand-summary bill {b['bill']}"]
        assert {w["amount"] for w in close} == {b["amount"]}
    last = doc[len(doc) - 1].get_text()
    assert money(rec["total"]) in last and money(rec["summary_bills"][2]["amount"]) in last   # PC & provisional sums
    assert rep["summary"]["total"] == rec["total"]
    # the collection page: brought-forward lines from the bill's own pages, in order (page 1 of the extract holds only
    # descriptive party rows: 0.00); pages this extract does not hold are left blank and reported
    bf = [w for w in writes if w["line"].startswith("Brought forward from Page")]
    assert bf[0]["amount"] == 0.0 and bf[0]["basis"] == "page 1" and all(w["amount"] is None for w in bf[1:])
    assert any(f["code"] == "total_lines_unestablished" for f in rec["findings"]) and rec["total_lines"]["blank"] >= 15
    # the priced BoQ extract includes the grand summary page, not only item pages
    assert len(fitz.open(stream=outs["boq_pages.pdf"], filetype="pdf")) > len({i["page"] for i in rep["items"]})
    # workbook, PDF and reconciliation: the same one total
    wb = openpyxl.load_workbook(io.BytesIO(outs["priced_boq.xlsx"]))
    assert "Reconciled total (studio): " + money(rec["total"]) in [c.value for c in wb["Grand summary"]["B"] if c.value]


def test_c01_a_qs_price_on_a_descriptive_row_is_an_explicit_reclassification():
    from app.boq.service import reprice_fast
    outs, rep = run(NY, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    party = next(i for i in rep["items"] if i["page"] == 1 and i["ref"] == "C")          # the Quantity Surveyor row
    assert party["row_class"] == "descriptive"
    _, rep2 = reprice_fast(rep, LIB, None, None, {party["id"]: {"rate": 5000, "note": "QS: payable attendance"}}, {party["id"]})
    it = next(i for i in rep2["items"] if i["id"] == party["id"])
    assert it["status"] == "user" and it["row_class"] == "prelim_obligation" and it["reclassified"]["was"] == "descriptive"
    rec = rep2["reconciliation"]
    assert any(f["code"] == "qs_reclassified" and party["id"] in f["items"] for f in rec["findings"])
    assert not any(f["code"] == "priced_non_payable" for f in rec["findings"])
    assert rec["subtotal"] == round(sum(i["amount"] or 0 for i in rep2["items"]), 2)     # counted like the workbook
    # an amount on a never-priced row without that recorded reclassification is never counted and never approved
    bad = [dict(id="X", row_class="descriptive", amount=10.0, group="G")]
    assert st.reconcile(bad, st.structure({"items": [dict(bad[0], page=1, kind="prelim")], "totals": []}))["findings"][0]["code"] == "priced_non_payable"


# ---------------------------------------------------------------- C05 diagnostics, C07 repeatability and incomplete libraries
def test_c05_every_unpriced_row_says_what_it_needs():
    outs, rep = run(HI, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    rec = rep["reconciliation"]
    p, rows = rec["pricing"], rec["unpriced"]
    assert p["payable"] == p["priced"] + len(rows) and sum(p["by_reason"].values()) == len(rows)
    assert all(r["action"] and r["reason"] in ("rate_book_gap", "too_far", "market_candidate", "qs_decision", "allowance_no_base",
                                               "percent_no_base") for r in rows)
    assert all(r["bill"] for r in rows)                                      # every unpriced row sits in a grand-summary bill
    assert rep["summary"]["reconciliation"]["pricing"]["coverage_pct"] == p["coverage_pct"]


def test_c07_incomplete_library_never_invents_and_runs_repeat():
    import csv
    small = io.StringIO()
    w = csv.writer(small)
    w.writerow(["Code", "Description", "Unit", "Rate"])
    w.writerow(["X1", "Excavate oversite to remove vegetable soil average 150mm deep", "SM", "120"])
    lib = small.getvalue().encode()
    outs1, rep1 = run(HI, lib, "tiny.csv", "nyamache.pdf")
    outs2, rep2 = run(HI, lib, "tiny.csv", "nyamache.pdf")
    # nothing invented: every payable measured row either matched the one rate or is unpriced with its reason
    for it in rep1["items"]:
        if it["row_class"] == "measured" and it["amount"] is not None:
            assert it["status"] in ("matched", "converted", "closest", "scaled", "derived", "built_up", "learned"), it["status"]
    assert rep1["reconciliation"]["pricing"]["coverage_pct"] < 50 and not rep1["reconciliation"]["complete"]
    # employer's sums kept exactly
    assert all(i["amount"] == i["given_amount"] for i in rep1["items"] if i["row_class"] == "provisional_sum")
    # identical inputs, identical outputs: rows, classes, hierarchy, totals and total lines
    strip = lambda r: [(i["id"], i["row_class"], i["status"], i["amount"], i.get("summary_bill")) for i in r["items"]]  # noqa: E731
    assert strip(rep1) == strip(rep2)
    assert rep1["reconciliation"]["total"] == rep2["reconciliation"]["total"]
    assert [(w["page"], w["amount"]) for w in rep1["total_writes"]] == [(w["page"], w["amount"]) for w in rep2["total_writes"]]
    assert [b["bill"] for b in rep1["structure"]["summary_bills"]] == ["1", "2", "3", "4", "5"]


BW = open(os.path.join(FX, "nyamache_builders_work.pdf"), "rb").read()


def test_c01_element_summary_and_closing_lines_reconcile():
    """Nyamache Builder's Work (pages 236-260 + the grand summary): each element closes with 'TOTAL CARRIED TO SUMMARY
    OF BILL'; the element summary carries those closings in order and adds up to the bill; headings carry nothing."""
    outs, rep = run(BW, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    w = rep["total_writes"]
    closes = [x for x in w if x["line"].startswith("TOTAL CARRIED TO SUMMARY OF BILL")]
    els = [x for x in w if (x.get("basis") or "").startswith("element ")]
    assert len(closes) == 8 and len(els) == 8
    assert [e["amount"] for e in els] == [c["amount"] for c in closes]
    bill = next(x for x in w if x["line"].startswith("TOTAL FOR BUILDER"))
    assert round(sum(e["amount"] for e in els), 2) == bill["amount"]
    assert not [x for x in w if x["line"].strip() in ("SUMMARY", "BILL NO. 1 - SUMMARY", "GRAND SUMMARY")]   # headings
    assert all(x["amount"] is not None for x in closes + els)



def test_c05_rate_book_gaps_sheet():
    outs, rep = run(HI, LIB, "SAMPLE_rate_library.xlsx", "nyamache.pdf")
    gaps = st.rate_book_gaps(rep["reconciliation"]["unpriced"])
    assert gaps and sum(g["rows"] for g in gaps) == sum(1 for r in rep["reconciliation"]["unpriced"]
                                                         if r["reason"] in ("rate_book_gap", "too_far", "market_candidate"))
    wb = openpyxl.load_workbook(io.BytesIO(outs["priced_boq.xlsx"]))
    gx = wb["Rate book gaps"]
    assert gx.cell(1, 1).value == "Trade / section" and gx.max_row == len(gaps) + 1



def test_bill_priced_far_below_its_scope_is_flagged_for_review():
    items = [dict(id=f"A{i}", row_class="measured", amount=1000.0, group="G", page=1) for i in range(10)] + \
            [dict(id=f"B{i}", row_class="measured", amount=(5.0 if i < 2 else None), group="M", page=2) for i in range(6)]
    struct = {"bills": [], "summary_bills": [dict(bill="1", text="1 BUILDING", pages=[1, 1], sections=[dict(name="G", items=[f"A{i}" for i in range(10)])]),
                                              dict(bill="2", text="2 MECHANICAL", pages=[2, 2], sections=[dict(name="M", items=[f"B{i}" for i in range(6)])])]}
    rec = st.reconcile(items, struct)
    f = [x for x in rec["findings"] if x["code"] == "bill_underpriced"]
    assert len(f) == 1 and "MECHANICAL" in f[0]["detail"] and "4 row(s) unpriced" in f[0]["detail"] and f[0]["severity"] == "review"
