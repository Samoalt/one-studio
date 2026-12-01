"""Real-world qualification A3: financial integrity against the statements themselves (synthetic statements, invented
figures, in a layout real audited accounts use: 'capital employed / represented by', no 'Total assets' line, borrowings outside
current liabilities, profit before tax printed as 'Net operating profit' above the tax charge, a cash-flow header
misprinted '2023 2023'). Figures read from a previously completed tender form, from a tax note, or misread from the
statement (capital employed as total assets, current liabilities as total liabilities) are replaced by the statement's
own figures, with a finding for each replacement."""
import os
import tempfile

import pymupdf as fitz

import tests.test_pipeline  # noqa: F401
from app import auth
from app.db import session_scope
from app.models import Company, CompanyFact, Document, Membership, User

BALANCE = [("For the year ended 31st December, 2024", None, None), ("STATEMENT OF FINANCIAL POSITION", None, None),
           ("Notes", "2024", "2023"), ("CAPITAL EMPLOYED", None, None), ("Share capital", "100,000", "100,000"),
           ("Retained earnings", "600,000,000", "400,000,000"), ("Shareholders fund", "5,000,000", "5,000,000"),
           ("Shareholders' funds", "605,100,000", "405,100,000"), ("Borrowings", None, None),
           ("Long term borrowings", "70,000,000", "40,000,000"), ("", "70,000,000", "40,000,000"),
           ("Total Capital employed", "675,100,000", "445,100,000"), ("REPRESENTED BY", None, None), ("Non-current assets", None, None),
           ("Property, plant and equipment", "200,000,000", "150,000,000"), ("", "200,000,000", "150,000,000"),
           ("Current assets", None, None), ("Inventory", "250,000,000", "120,000,000"), ("Receivables", "300,000,000", "220,000,000"),
           ("", "550,000,000", "340,000,000"), ("Current liabilities", None, None), ("Trade and other payables", "40,000,000", "20,000,000"),
           ("Tax payable", "34,900,000", "24,900,000"), ("", "74,900,000", "44,900,000"),
           ("Net current assets", "475,100,000", "295,100,000"), ("Net assets", "675,100,000", "445,100,000")]
INCOME = [("For the year ended 31st December, 2024", None, None), ("STATEMENT OF COMPREHENSIVE INCOME", None, None),
          ("Notes", "2024", "2023"), ("Revenue", "1,000,000,000", "900,000,000"), ("Operating profit", "260,000,000", "240,000,000"),
          ("Finance costs", "(30,000,000)", "(15,000,000)"), ("Net operating profit", "230,000,000", "225,000,000"),
          ("Tax charge", "(69,000,000)", "(67,500,000)"), ("Profit for the year", "161,000,000", "157,500,000")]
CASH = [("For the year ended 31st December, 2024", None, None), ("CASH FLOW STATEMENT", None, None), ("Notes", "2023", "2023"),
        ("Profit before tax", "230,000,000", "225,000,000"), ("Net cash (used in) operating activities", "60,000,000", "110,000,000")]
NOTE = [("NOTES (CONTINUED)", None, None), ("8 Income tax expense", "2023", "2022"), ("Profit before tax", "240,000,000", "180,000,000")]
OLD_FORM = [("Form FIN - 3.1 Historical Financial Performance", None, None), ("Net Worth (NW)", "606,500,000.00", None)]


def _pdf(path):
    doc = fitz.open()
    for rows in (OLD_FORM, BALANCE, INCOME, CASH, NOTE):
        pg = doc.new_page()
        for i, (label, a, b) in enumerate(rows):
            y = 60 + 20 * i
            pg.insert_text((50, y), label, fontsize=9)
            for x, v in ((400, a), (470, b)):
                if v:
                    pg.insert_text((x, y), v, fontsize=9)
    texts = [p.get_text() for p in doc]
    doc.save(path)
    return texts


def test_the_audited_statement_is_the_authority_for_its_own_figures():
    from app import financials
    email = "financials@realworld.example"
    if not auth.authenticate(email, "financials-pw"):
        auth.create_owner(email, "financials-pw", "Financials", "Financials Office")
    path = os.path.join(tempfile.mkdtemp(), "accounts.pdf")
    texts = _pdf(path)
    with session_scope() as s:
        org = s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == email).one().org_id
        co = Company(org_id=org, name="Statement Builders Ltd")
        s.add(co)
        s.flush()
        d = Document(owner_type="company", owner_id=co.id, filename="accounts.pdf", path=path, sha256="a" * 64, pages=texts,
                     page_count=len(texts), status="extracted")
        s.add(d)
        s.flush()
        F = lambda y, a, v, pg: CompanyFact(company_id=co.id, version=1, entity_type="financial_period", entity_name=y, attribute=a,  # noqa: E731
                                            value=v, document_id=d.id, page=pg, excerpt=v, verified_quote=True)
        s.add_all([F("2024", "net_worth", "606,500,000.00", 1),          # the customer's previously completed FIN form
                   F("2024", "current_assets", "550,000,000", 2), F("2024", "revenue", "1,000,000,000", 3),
                   F("2023", "total_assets", "445,100,000", 2),            # 'Total capital employed' read as total assets
                   F("2023", "total_liabilities", "44,900,000", 2),        # current liabilities read as total liabilities
                   F("2023", "net_worth", "405,100,000", 2), F("2023", "profit_before_tax", "240,000,000", 5)])  # the tax note
        s.flush()
        m = financials.matrix(s, co.id)
    v = {(p["year"], k): x["value"] for p in m["periods"] for k, x in p["metrics"].items()}
    assert v[(2024, "total_assets")] == 750_000_000 and v[(2024, "total_liabilities")] == 144_900_000
    assert v[(2024, "net_worth")] == 605_100_000
    assert v[(2023, "total_assets")] == 490_000_000 and v[(2023, "total_liabilities")] == 84_900_000
    assert v[(2023, "profit_before_tax")] == 225_000_000 and v[(2024, "profit_before_tax")] == 230_000_000
    assert v[(2024, "operating_cash_flow")] == 60_000_000 and v[(2023, "operating_cash_flow")] == 110_000_000
    replaced = {(f["year"], f["metrics"][0]) for f in m["findings"] if f["code"] == "superseded_by_statement"}
    assert replaced == {(2024, "net_worth"), (2023, "total_assets"), (2023, "total_liabilities"), (2023, "profit_before_tax")}
    assert not [f for f in m["findings"] if f["severity"] == "blocking"]
