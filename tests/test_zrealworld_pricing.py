"""Real-world qualification B3: both qualification runs were priced with Central rates, while the Costs Handbook's own Regions
sheet places Kajiado in S. Rift and Kisii (Nyamache) in Western. Studio suggests the book's region for the site and
warns when a run used another; it prices nothing from the suggestion."""
import os
import tempfile

import openpyxl

from app import qs


def test_region_is_suggested_from_the_rate_books_own_regions_sheet():
    path = os.path.join(tempfile.mkdtemp(), "handbook.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Regional Rates"
    ws.append(["Code", "Description", "Page", "Unit", "Central", "Western", "S. Rift"])
    rg = wb.create_sheet("Regions")
    for row in [("No.", "Region", "Towns"), ("1", "Central", "Nairobi, Thika, Nyeri"), ("3", "Western", "Kisii, Kisumu, Busia"),
                ("4", "South Rift (S. Rift)", "Nakuru, Narok, Kajiado")]:
        rg.append(row)
    wb.save(path)
    regions = qs.regions_of(path)
    assert regions == ["Central", "Western", "S. Rift"]
    k = qs.suggest_region(path, regions, ["PROPOSED CONSTRUCTION OF KAJIADO MODERN MARKET, KAJIADO COUNTY", "P.O Box 30119-00100 Nairobi"])
    assert k["region"] == "S. Rift" and k["place"] == "Kajiado"     # the site, named first, not the ministry's Nairobi address
    assert qs.suggest_region(path, regions, ["Inpatient block at Nyamache Level IV Hospital", "COUNTY GOVERNMENT OF KISII"])["region"] == "Western"
    assert qs.suggest_region(path, regions, ["A tender naming no listed town"]) is None
