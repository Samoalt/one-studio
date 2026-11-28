"""Rate books with numbers where text is expected (ONE STUDIO: a real Costs Handbook crashed the engine with
TypeError int + str in match.Library). Trade, sub-trade and description must be read as text."""
import os

import openpyxl

from app.boq.service import run

FX = os.path.join(os.path.dirname(__file__), "fixtures")


def _handbook(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Regional Rates"
    ws.append(["Code", "Trade", "Sub", "Description", "Unit", "Central", "S. Rift", "Handbook page"])
    ws.append(["A01", 12, 3, "Excavate oversite to remove top soil average 150mm deep", "m2", 120, 130, 10])
    ws.append(["A02", "CONCRETE", None, "Vibrated reinforced concrete class 25 in columns", "m3", 18000, 18500, 11])
    ws.append(["A03", 7, None, 450, "nr", 50, None, 12])  # numeric description; no S. Rift rate
    cpu = wb.create_sheet("CPU Rates")
    cpu.append(["Code", "Trade", "Sub", "Description", "Unit", "Rate", "Page", "x", "Notes"])
    cpu.append(["C01", 4, 2, "Formwork to sides of columns", "m2", 900, 20, None, None])
    wb.save(path)


def test_numeric_trade_and_description(tmp_path):
    p = tmp_path / "Costs_Handbook.xlsx"
    _handbook(p)
    pdf = open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read()
    outs, rep = run(pdf, p.read_bytes(), "Costs_Handbook.xlsx", "tender.pdf", {}, "S. Rift")
    assert rep["summary"]["items"] > 0 and rep["summary"]["total"] > 0


def _consolidated(path):
    """The 2025/26 consolidated handbook layout: no codes; page, source page, section, subsection, table first."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Regional Rates"
    ws.append(["Handbook page", "Source PDF", "Section", "Subsection", "Table ID", "Description", "Unit", "Central", "Coast", "S. Rift"])
    ws.append([20, 19, "Earthworks and Concrete", "Cement Sand Mortar", 18, "1:3 mortar", "CM", 17000, 17200, 17500])
    ws.append([20, 19, "Earthworks and Concrete", "Concrete", 17, "Class 25: 1:1.5:3", "CM", 18000, 18100, 18400])
    ws.append([36, 35, "Insitu Finishes", "CEMENT SAND PLASTER", 70, "15mm thick", "SM", 700, 720, None])
    cpu = wb.create_sheet("CPU Rates")
    cpu.append(["Handbook page", "Source PDF", "Section", "Subsection", "Table ID", "Description", "Unit", "CPU rate"])
    cpu.append([75, 74, "Landscape Works", "FERTILIZER", 210, "Organic fertilizer", "KG", 85])
    wb.save(path)


def test_consolidated_layout_reads_by_heading(tmp_path):
    from app.boq.handbook import load_handbook
    p = tmp_path / "Costs_Handbook_2025-2026_Consolidated.xlsx"
    _consolidated(p)
    rates = {r["description"]: r for r in load_handbook(str(p), "S. Rift")}
    mortar = rates["Cement Sand Mortar - 1:3 mortar"]
    assert mortar["unit"] == "m3" and mortar["rate"] == 17500 and mortar["trade"] == "Earthworks and Concrete"
    assert mortar["code"] == "HB20-18-001"  # page-table-order, not the page number
    plaster = rates["CEMENT SAND PLASTER - 15mm thick"]
    assert plaster["unit"] == "m2" and plaster["rate"] == 700 and "Central rate used" in plaster["notes"]
    assert rates["Organic fertilizer"]["unit"] == "kg"  # subsection already in the wording: not repeated
    # the engine accepts it and never applies a per-m3 mortar rate to m2 plaster
    pdf = open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read()
    outs, rep = run(pdf, p.read_bytes(), p.name, "tender.pdf", {}, "S. Rift")
    for it in rep["items"]:
        if it.get("unit") == "m2" and it.get("rate"):
            assert it["rate"] != 17500, it["resolved"]
