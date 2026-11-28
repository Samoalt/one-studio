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
