"""Specialist C03: the canonical financial matrix. Benchmark: the figures printed in the baseline Nyamache draft's
FIN-3.1 (page 26), loaded as Company Master facts for 2022-2024 - every anomaly the independent review saw must be
found before any form is filled, and why the existing examiner let them through is reproduced."""
import pytest

import tests.test_pipeline  # noqa: F401
from app import financials as fin
from app import quality
from app.db import session_scope
from app.models import Answer, Company, CompanyFact, Document, Field, Form, Job, Tender
from tests.test_vault_evidence import _onboard

BASE = {2022: dict(total_assets=330067569, total_liabilities=101766705, current_assets=337309077, current_liabilities=101766705,
                   revenue=748014777, profit_before_tax=306645451),
        2023: dict(total_assets=556676289, total_liabilities=53248924, net_worth=510717301, current_assets=402096748,
                   current_liabilities=53248924, revenue=1151532854, profit_before_tax=306645451, operating_cash_flow=53248924),
        2024: dict(total_assets=619453511, net_worth=715881971, current_assets=619453511, current_liabilities=81621037,
                   revenue=1271200683, profit_before_tax=291221420)}


def _company(name, figures, extra=()):
    cid = _onboard([("profile.txt", f"legal_name: {name}")])
    with session_scope() as s:
        c = s.get(Company, cid)
        d = Document(owner_type="company", owner_id=cid, filename="audited accounts.pdf", path="/dev/null", sha256="a" * 64, status="extracted")
        s.add(d)
        s.flush()
        for y, row in figures.items():
            for k, v in row.items():
                s.add(CompanyFact(company_id=cid, version=c.master_version, entity_type="financial_period", entity_name=f"FY{y}",
                                  attribute=k, value=f"{v:,}", value_type="number", document_id=d.id, page=3, excerpt=f"{k} {v:,}"))
        for f in extra:
            s.add(CompanyFact(company_id=cid, version=c.master_version, entity_type="financial_period", **f))
        t = Tender(org_id=c.org_id, title=f"{name} tender")
        s.add(t)
        s.flush()
        j = Job(company_id=cid, tender_id=t.id, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(j)
        s.flush()
        return cid, j.id, t.id, d.id


def test_c03_baseline_figures_every_anomaly_before_any_form():
    cid, jid, _, _ = _company("Baseline Figures Ltd", BASE)
    with session_scope() as s:
        mx = fin.matrix(s, cid)
        a = fin.assess(s, s.get(Job, jid))
    assert [p["year"] for p in mx["periods"]] == [2024, 2023, 2022]
    codes = {(f["code"], f["year"]) for f in mx["findings"]}
    assert ("ca_exceeds_ta", 2022) in codes                                  # current assets above total assets
    assert ("balance_sheet_does_not_balance", 2023) in codes                 # assets − liabilities ≠ equity
    assert ("equity_exceeds_assets", 2024) in codes                          # equity above assets, no liabilities on file
    assert ("same_figure_two_measures", 2023) in codes                       # operating cash flow = total liabilities
    assert ("same_figure_two_years", 2023) in codes                          # profit before tax identical in 2022 and 2023
    assert ("ta_equals_ca", 2024) in codes and ("incomplete_year", 2022) in codes
    # revenue is never construction turnover: unconfirmed, no average
    assert all(x["basis"] == "revenue only" and x["value"] is None for x in a["turnover"]) and a["average_turnover"] is None
    # FIN-3.1 contract: actual years as column labels, latest first; conflicting figures withheld with the reason
    f31 = fin.schedule(a, "FIN-3.1")
    assert [c["year"] for c in f31["columns"]] == [2024, 2023, 2022]
    ta = f31["rows"]["total_assets"]
    assert ta[2]["value"] is None and "exceed total assets" in ta[2]["withheld_reason"]
    assert f31["rows"]["net_worth"][0]["state"] == "withheld" and f31["rows"]["net_worth"][2]["state"] == "missing"
    assert f31["rows"]["revenue"][0]["value"] == 1271200683 and f31["rows"]["revenue"][0]["sources"][0]["page"] == 3
    f32 = fin.schedule(a, "FIN-3.2")
    assert f32["average"] is None and "not established" in f32["withheld_reason"]


def test_c03_why_the_existing_examiner_let_them_through():
    """Its rules fire on these figures as form answers (so they are sound), but an answer a person edited is left
    alone with no other signal - the matrix check does not depend on who edited a form."""
    cid, jid, tid, _ = _company("Examiner Repro Ltd", {})
    with session_scope() as s:
        f = Form(tender_id=tid, code="FIN-3.1", title="Financial Situation", page_start=1, page_end=2)
        s.add(f)
        s.flush()
        ids = {}
        for n, y in ((1, 2022), (2, 2023), (3, 2024)):
            for m, v in BASE[y].items():
                fl = Field(form_id=f.id, field_key=f"FIN-3.1/{m}_{n}", label=m, source_class="derived", attribute_hint=f"fin:{m}@{n}")
                s.add(fl)
                s.flush()
                a = Answer(job_id=jid, field_id=fl.id, status="populated", value=f"{v:,}", customer_edited=(n == 1))
                s.add(a)
                s.flush()
                ids[(m, n)] = a.id
    found = quality.financial_examiner(jid)
    with session_scope() as s:
        st = lambda m, n: s.get(Answer, ids[(m, n)]).status  # noqa: E731
        assert any("2023" in x or "year 2" in x for x in found)
        assert st("total_assets", 2) == "conflicting_evidence"                 # unedited: flagged, the clean form prints a blank
        assert st("total_assets", 1) == "populated" and st("current_assets", 1) == "populated"   # edited: printed as is
    d = fin.diagnose(jid)
    assert d["summary"]["customer_edited"] == len(BASE[2022]) and d["summary"]["examiner_flagged"] >= 3


def test_c03_conflicting_statements_scales_and_qualification():
    good = {y: dict(total_assets=900_000_000 + y, total_liabilities=300_000_000, net_worth=600_000_000 + y, current_assets=400_000_000,
                    current_liabilities=150_000_000, revenue=1_000_000_000 + y, construction_turnover=700_000_000 + y * 10,
                    profit_before_tax=90_000_000 + y) for y in (2022, 2023, 2024)}
    extra = [dict(entity_name="FY2024", attribute="total_assets", value="980,000,000", document_id=None, page=7,
                  excerpt="Total assets 980,000,000 (management accounts)"),
             dict(entity_name="FY2023", attribute="operating_cash_flow", value="45,000", unit="KES '000", document_id=None, page=9,
                  excerpt="Net cash from operating activities KES '000 45,000"),
             dict(entity_name="FY2023", attribute="operating_cash_flow", value="45,000,000", document_id=None, page=4, excerpt="45,000,000")]
    cid, jid, tid, _ = _company("Two Statements Ltd", good, extra)
    with session_scope() as s:
        s.add(Document(owner_type="tender", owner_id=tid, filename="t.pdf", path="/dev/null", sha256="t" * 64, status="extracted",
                       pages=["Minimum average annual construction turnover of Kenya Shillings 650,000,000 equivalent calculated as total "
                              "certified payments received for contracts in progress and/or completed within the last 3 years, divided by 3 years. "
                              "Audited financial reports for the last three years."]))
    with session_scope() as s:
        a = fin.assess(s, s.get(Job, jid))
    mx = a["matrix"]
    p24 = mx["periods"][0]["metrics"]
    assert p24["total_assets"]["state"] == "conflicting" and p24["total_assets"]["value"] is None and len(p24["total_assets"]["sources"]) == 2
    assert mx["periods"][1]["metrics"]["operating_cash_flow"]["state"] in ("scale_unclear", "conflicting")
    assert a["requirements"]["min_average_turnover"] == 650_000_000 and a["requirements"]["years"] == 3
    assert a["average_turnover"] == round(sum(700_000_000 + y * 10 for y in (2022, 2023, 2024)) / 3, 2)
    assert {c["key"]: c["result"] for c in a["checks"]}["average_turnover"] == "pass"
    assert {c["key"]: c["result"] for c in a["checks"]}["years"] == "undetermined"      # the 2024 assets conflict is open
    assert fin.schedule(a, "FIN-3.1")["rows"]["total_assets"][0]["state"] == "withheld"
    assert fin.schedule(a, "FIN-3.3")["family"] == "FIN-3.3"
    with pytest.raises(ValueError):
        fin.schedule(a, "FIN-9.9")


def test_c07_foreign_currency_and_two_companies_on_one_tender():
    """A year in USD is never averaged as shillings; two companies preparing the same tender keep separate matrices."""
    usd = {2023: dict(construction_turnover=5_000_000, total_assets=9_000_000, total_liabilities=3_000_000, net_worth=6_000_000),
           2024: dict(construction_turnover=6_000_000, total_assets=9_500_000, total_liabilities=3_000_000, net_worth=6_500_000)}
    extra = [dict(entity_name=f"FY{y}", attribute="currency", value="USD") for y in (2023, 2024)]
    cid, jid, tid, _ = _company("Dollar Builders Ltd", usd, extra)
    with session_scope() as s:
        a = fin.assess(s, s.get(Job, jid))
        assert {p["currency"] for p in a["matrix"]["periods"]} == {"USD"}
        assert any(f["code"] == "foreign_currency" for f in a["matrix"]["findings"])
        assert a["average_turnover"] is None and all("exchange rate" in (x.get("note") or "") for x in a["turnover"] if x.get("value"))
        # a second company of the same office bids the same tender with its own figures
        c1 = s.get(Company, cid)
        cid2 = _onboard([("profile.txt", "legal_name: Shilling Builders Ltd")])
        c2 = s.get(Company, cid2)
        c2.org_id = c1.org_id
        for y in (2023, 2024):
            s.add(CompanyFact(company_id=cid2, version=c2.master_version, entity_type="financial_period", entity_name=f"FY{y}",
                              attribute="construction_turnover", value=f"{400_000_000 + y:,}"))
        j2 = Job(company_id=cid2, tender_id=tid, company_master_version=c2.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(j2)
        s.flush()
        a2 = fin.assess(s, j2)
    assert {p["currency"] for p in a2["matrix"]["periods"]} == {None}
    assert [x["value"] for x in a2["turnover"] if x["value"]] == [400_002_024, 400_002_023]
    assert all(x["value"] is None or x["value"] < 10_000_000 for x in a["turnover"])          # no leakage between companies


SOFP = """PAVICON SAMPLE LIMITED
STATEMENT OF FINANCIAL POSITION AS AT 31 DECEMBER 2022
Notes 2022 2021
KShs KShs
Property, plant and equipment 5 22,758,492 18,000,000
Total current assets 337,309,077 290,000,000
Total assets 360,067,569 308,000,000
Total liabilities 101,766,705 80,000,000
Total equity 258,300,864 228,000,000"""


def _with_statement(cid, text):
    with session_scope() as s:
        s.add(Document(owner_type="company", owner_id=cid, filename="audited statements 2022.pdf", path="/dev/null", sha256="b" * 64,
                       status="extracted", pages=["Directors' report", text], page_count=2))


def test_c03_recovers_a_misread_figure_from_the_audited_statement():
    misread = {2022: dict(total_assets=330067569, total_liabilities=101766705, current_assets=337309077, revenue=748014777),
               2023: dict(total_assets=556676289, total_liabilities=53248924, net_worth=503427365, current_assets=402096748, revenue=1151532854)}
    cid, jid, tid, _ = _company("Recovery Ltd", misread)
    _with_statement(cid, SOFP)
    with session_scope() as s:
        mx = fin.matrix(s, cid)
        a = fin.assess(s, s.get(Job, jid))
    p22 = next(p for p in mx["periods"] if p["year"] == 2022)
    ta = p22["metrics"]["total_assets"]
    assert ta["value"] == 360067569 and ta["state"] == "recovered"
    assert any(x["method"] == "statement_recovery" and x["page"] == 2 and "Total assets 360,067,569" in x["quote"] for x in ta["sources"])
    assert not [f for f in mx["findings"] if f["year"] == 2022 and f["severity"] == "blocking"]
    assert mx["recovered"] == [dict(year=2022, metric="total_assets", previous=330067569.0, value=360067569.0,
                                    filename="audited statements 2022.pdf", page=2, quote="Total assets 360,067,569 308,000,000")]
    f31 = fin.schedule(a, "FIN-3.1")
    assert f31["rows"]["total_assets"][1]["value"] == 360067569 and f31["recovered"]


def test_c03_a_statement_that_does_not_settle_it_changes_nothing():
    bad = {2022: dict(total_assets=330067569, current_assets=400000000, revenue=1)}
    cid, jid, _, _ = _company("No Recovery Ltd", bad)
    _with_statement(cid, SOFP)      # its current assets (337,309,077) would still exceed the recorded... no: total assets 360M
    with session_scope() as s:
        mx = fin.matrix(s, cid)
    p = mx["periods"][0]["metrics"]
    # the statement gives total assets 360,067,569 and current assets 337,309,077: both differ from file, and together
    # they settle the year - recovered as a pair, never one alone
    assert p["total_assets"]["value"] == 360067569 and p["current_assets"]["value"] == 337309077
    cid2, jid2, _, _ = _company("Still Withheld Ltd", {2022: dict(total_assets=330067569, current_assets=337309077)})
    _with_statement(cid2, SOFP.replace("Total assets 360,067,569", "Total assets 300,067,569"))
    with session_scope() as s:
        mx2 = fin.matrix(s, cid2)
    assert mx2["periods"][0]["metrics"]["total_assets"]["value"] == 330067569 and not mx2["recovered"]
    assert any(f["code"] == "ca_exceeds_ta" for f in mx2["findings"])


def test_c03_periods_turnover_and_repeated_figures():
    figs = {y: dict(construction_turnover=500_000_000 + y, total_assets=900_000_000, total_liabilities=300_000_000, net_worth=600_000_000,
                    profit_before_tax=50_000_000) for y in (2021, 2022, 2023, 2024)}
    extra = [dict(entity_name="FY2024", attribute="construction_turnover", value="610,000,000", document_id=None, page=7, excerpt="610,000,000")]
    cid, jid, tid, _ = _company("Periods Ltd", figs, extra)
    with session_scope() as s:
        s.add(Document(owner_type="tender", owner_id=tid, filename="t.pdf", path="/dev/null", sha256="p" * 64, status="extracted",
                       pages=["Audited financial reports for the last two years."]))
    with session_scope() as s:
        a = fin.assess(s, s.get(Job, jid))
    f31 = fin.schedule(a, "FIN-3.1")
    assert a["requirements"]["years"] == 2 and [c["year"] for c in f31["columns"]] == [2024, 2023]      # the tender's periods
    t24 = next(x for x in a["turnover"] if x["year"] == 2024)
    assert t24["value"] is None and t24["state"] == "withheld" and "Not established" in t24["note"]     # conflicting sources
    assert a["average_turnover"] is None
    rep = [f for f in a["matrix"]["findings"] if f["code"] == "same_figure_two_years"]
    assert rep and all(f["severity"] == "review" for f in rep)                                         # suspicious, not withheld
    assert f31["rows"]["profit_before_tax"][1]["value"] == 50_000_000 and "verify" in f31["rows"]["profit_before_tax"][1]
