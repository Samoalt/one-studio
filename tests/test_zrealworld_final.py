"""Final real-world qualification findings (both inspected packages), reproduced synthetically:
1/2 a re-priced bill added lines a technical revision had no package duration for: the whole programme document and
    the cash flow vanished (technical-cost-snapshot.json held an empty phased_cost). Now the programme stands, the new
    package is marked unscheduled and its cost is held as 'unscheduled';
3   a completion certificate was marked ready on an incorporation date;
4   the grand summary's 7.5% contingency was missing from the rendered grand summary and the cash flow reconciled to
    the sub-total only. Now the contingency is printed on its own line and held as a reserve, not spread into works."""
from decimal import Decimal

import pymupdf as fitz

from app import document_design as dd, draft_plan, technical as eng


def _ctx(additions=None):
    lines = [dict(id="I1", qty=100, unit="m3", description="Excavate trenches", amount=600_000.0),
             dict(id="I2", qty=50, unit="m3", description="Concrete in foundations", amount=400_000.0),
             dict(id="I3", qty=10, unit="m3", description="New line added by a re-pricing", amount=50_000.0)]
    sub = 1_050_000.0
    adds = additions or []
    total = sub + sum(a["amount"] for a in adds)
    return dict(boq=lines, resources=[], requirements=[], equipment_rows=[],
                qs=dict(run_id=9, source="priced", subtotal=sub, additions=adds, total=total, tax=None))


def _model():
    return dict(weekdays=[0, 1, 2, 3, 4, 5], activities=[
        dict(id="WP1", title="Excavation", boq_ids=["I1"], duration_days=10, predecessors=[], methodology="Dig.", source="person"),
        dict(id="WP2", title="Concrete", boq_ids=["I2"], duration_days=8, predecessors=[dict(id="WP1", type="FS", lag=0)], methodology="Pour.", source="person"),
        dict(id="WP3", title="Added lines", boq_ids=["I3"], duration_days=None, predecessors=[], methodology="New.", source="person")])


def test_a_package_without_a_duration_never_removes_the_programme_or_the_cash_flow():
    res = eng.examine(_model(), _ctx())
    assert res["working_days"] == 18 and res["schedule"]                                   # the programme document has its table
    assert "unscheduled" in res["phased_cost"] and Decimal(res["phased_cost"]["unscheduled"]) == Decimal("50000.00")
    assert any(x.get("unscheduled") for x in res["schedule"] if x["id"] == "WP3")
    assert any(f["code"] == "duration" and f["severity"] == "blocking" for f in res["findings"])   # still blocks approval
    assert res["cost_reconciliation"]["reconciles"] is True


def test_contingency_is_a_reserve_beside_the_cash_flow_and_reconciles_to_the_tender_total():
    m = _model()
    m["activities"][2]["duration_days"] = 2
    res = eng.examine(m, _ctx([dict(text="ADD CONTINGENCY (7.5%", name="CONTINGENCY", rate=7.5, amount=78_750.0)]))
    rc = res["cost_reconciliation"]
    assert sum(Decimal(v) for v in res["phased_cost"].values()) == Decimal("1050000.00")      # never spread into works
    assert rc["reserves_total"] == "78750.00" and rc["commercial_adjustments"][0]["rate"] == 7.5
    assert rc["reconciles"] is True and rc["qs_total"] == "1128750.00"
    bad = eng.examine(m, dict(_ctx(), qs=dict(_ctx()["qs"], total=1_200_000.0)))
    assert any(f["code"] == "cost_reconciliation" for f in bad["findings"])


def test_the_rendered_grand_summary_prints_the_contingency_line():
    data = {"pricing": {"total": 1128750.0, "approved": True, "summary": {
        "subtotal": 1050000.0, "additions": [dict(text="ADD CONTINGENCY (7.5%", name="CONTINGENCY", rate=7.5, amount=78750.0)],
        "tax_treatment": "inclusive", "reconciliation": {"complete": True, "summary_bills": [
            dict(bill="1", text="1.00 SUBSTRUCTURE", amount=600000.0), dict(bill="2", text="2.00 SUPERSTRUCTURE", amount=450000.0)]}}}}
    br = {"dark": (0.1, 0.2, 0.2)}
    pdf = dd.boq_summary_pdf(data, {}, br, [])
    text = "".join(p.get_text() for p in fitz.open(stream=pdf, filetype="pdf"))
    assert "ADD CONTINGENCY (7.5%)" in text and "78,750.00" in text and "1,128,750.00" in text
    assert "require reconciliation" not in text                                              # sub-total + contingency = total


def test_company_age_is_never_a_completion_certificate():
    out = lambda kind, title, state, why, link=None, source=None: dict(kind=kind, title=title, state=state)   # noqa: E731
    form_out = lambda key, f, title=None: dict(kind="form", title=title or key, state="proposed")              # noqa: E731
    age = dict(status="established", note="incorporated 2011-07-27: 14.9 years", components=[dict(types=["certificate_of_incorporation"])])
    got = draft_plan.experience_outputs(age, {"EXP-4.1": object()}, out, form_out, 2)
    assert [o["title"] for o in got] == ["EXP-4.1 — general construction experience (years in business)"]
    specific = dict(status="established", note="", components=[dict(types=["completion_certificate"])])
    got = draft_plan.experience_outputs(specific, {}, out, form_out, 2)
    assert not any("Completion certificates or recommendation" in o["title"] for o in got)   # planned per project, with pages
    none_yet = dict(status="established", note="", components=[dict(types=["nca_practising"])])
    got = draft_plan.experience_outputs(none_yet, {}, out, form_out, 2)
    assert [o["state"] for o in got if "Completion certificates" in o["title"]] == ["customer"]
