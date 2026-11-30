import unittest
from independent_assurance.examiner import commercial,financial
from independent_assurance.evaluation import assess

def row(**kw):
    return dict(dict(id="r",bill="b",kind="payable",quantity=2,rate=50,amount=100,currency="KES"),**kw)
def run(rows,**kw):
    return commercial(rows,[{"id":"b","amount":100}],**dict(dict(currency="KES",tax_rate=".16",tax_basis="exclusive",discount=0,declared_total=116),**kw))
class Examiner(unittest.TestCase):
    def test_reconciled(self): self.assertTrue(run([row()])["reconciled"])
    def test_wrong_line(self): self.assertFalse(run([row(amount=99)])["reconciled"])
    def test_missing_rate(self): self.assertIn("unpriced_payable",[x["code"] for x in run([row(rate=None)])["findings"]])
    def test_narrative(self): self.assertIn("nonpayable_priced",[x["code"] for x in run([row(kind="narrative")])["findings"]])
    def test_tax_unknown(self): self.assertFalse(run([row()],tax_basis=None)["reconciled"])
    def test_wrong_total(self): self.assertFalse(run([row()],declared_total=115)["reconciled"])
    def test_duplicate(self): self.assertFalse(run([row(),row()])["reconciled"])
    def test_financial(self):
        r=financial([dict(company_id=1,year=2024,currency="KES",scale=1,statement_basis="standalone",assets=100,liabilities=20,equity=90,current_assets=110,current_liabilities=10)])
        self.assertEqual({x["code"] for x in r["findings"]},{"balance_mismatch","current_assets_exceed_assets"})
    def test_unknown_score(self):
        r=assess([dict(id="a",weight=100,source="p35")],{},70)
        self.assertEqual(r["threshold_assessment"],"undetermined")
    def test_unsupported_score(self):
        with self.assertRaises(ValueError): assess([dict(id="a",weight=100,source="p35")],{"a":dict(status="adjudicated",lower=80,upper=90)},70)
    def test_supported_range(self):
        r=assess([dict(id="a",weight=100,source="p35")],{"a":dict(status="adjudicated",lower=75,upper=80,evidence=["p10"])},70)
        self.assertEqual(r["threshold_assessment"],"supported_lower_bound_meets")
