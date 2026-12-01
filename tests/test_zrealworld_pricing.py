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


def test_region_resolution_uses_the_project_location_first_and_asks_when_unresolved():
    """UX04: AutoCompile took the first region column (Central) for both qualification tenders. The project / delivery
    location decides; the procuring entity is the fallback; an ambiguous or unknown location is asked, never guessed."""
    path = os.path.join(tempfile.mkdtemp(), "handbook.xlsx")
    wb = openpyxl.Workbook()
    wb.active.title = "Regional Rates"
    wb.active.append(["Code", "Description", "Page", "Unit", "Central", "Western", "S. Rift"])
    rg = wb.create_sheet("Regions")
    for row in [("No.", "Region", "Towns"), ("1", "Central", "Nairobi, Thika, Nyeri"), ("3", "Western", "Kisii, Kisumu, Busia"),
                ("4", "South Rift (S. Rift)", "Nakuru, Narok, Kajiado")]:
        rg.append(row)
    wb.save(path)
    regions = qs.regions_of(path)
    kaj = qs.resolve_region(path, regions, [("The project location", ""), ("The tender's title", "KAJIADO MODERN MARKET, KAJIADO COUNTY"),
                                            ("The procuring entity", "Ministry of Lands, P.O Box 30119-00100 Nairobi")])
    assert kaj["confident"] and kaj["region"] == "S. Rift" and kaj["source"] == "The tender's title"   # not the ministry's Nairobi
    nya = qs.resolve_region(path, regions, [("The project location", ""), ("The tender's title", "Inpatient block at Nyamache Level IV Hospital"),
                                            ("The procuring entity", "COUNTY GOVERNMENT OF KISII 4550-40200 KISII")])
    assert nya["confident"] and nya["region"] == "Western" and nya["source"] == "The procuring entity"
    both = qs.resolve_region(path, regions, [("The project location", "Roads in Nakuru and Kisumu")])
    assert not both["confident"] and both["candidates"] == ["S. Rift", "Western"]
    none = qs.resolve_region(path, regions, [("The project location", "Lodwar"), ("The procuring entity", "Somewhere")])
    assert not none["confident"] and none["region"] is None


def test_autocompile_never_prices_with_the_first_region_column():
    import inspect
    from app import autocompile
    src = inspect.getsource(autocompile)
    assert "(rb.regions or [None])[0]" not in src and "region_for_job" in src
