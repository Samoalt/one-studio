import io
import json
import unittest
import zipfile
from unittest.mock import patch

from independent_assurance.real_world import commercial_adjustments, phased_cost
from decimal import Decimal


class ReconciliationContract(unittest.TestCase):
    def package(self, rows, adjustments=None, findings=None, total="1075", tax=None, treatment="inclusive"):
        addition = {"name": "contingency", "rate": "7.5", "amount": "75"}
        summary = {"subtotal": "1000", "total": total, "additions": [addition],
                   "tax": tax, "tax_treatment": treatment}
        snapshot = {"revision": 3, "context": {"job_id": 1, "qs": {"run_id": 2, "total": total}},
                    "phased_cost": rows, "commercial_adjustments": [addition] if adjustments is None else adjustments}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, obj in {
                "provenance": {"pricing": {"run": 2}, "technical": {"revision": 3}},
                "commercial-reconciliation": {"run_id": 2, "grand_summary": summary},
                "technical-cost-snapshot": snapshot,
                "examiner": {"technical": {"findings": findings or []}},
            }.items():
                z.writestr("review/" + name + ".json", json.dumps(obj))
        with patch("independent_assurance.bridge.load_package",
                   return_value=({"production_manifest": {"job_id": 1}}, [])):
            return phased_cost(buf.getvalue(), None)

    def codes(self, result):
        return {f["code"] for f in result["findings"]}

    def test_explicit_reserve_reconciles(self):
        r = self.package([{"period": "month 01", "amount": "1000"}])
        self.assertEqual(r["difference"], "0.00")
        self.assertEqual(r["reserves_total"], "75.00")
        self.assertEqual(r["findings"], [])
        self.assertFalse(r["certified"])

    def test_unscheduled_is_not_double_counted_but_blocks(self):
        r = self.package([{"period": "month 01", "amount": "900"},
                          {"period": "unscheduled", "amount": "100"}])
        self.assertEqual(r["difference"], "0.00")
        self.assertEqual(r["scheduled_total"], "900.00")
        self.assertEqual(r["unscheduled_total"], "100.00")
        self.assertIn("programme_incomplete", self.codes(r))

    def test_zero_value_unscheduled_still_blocks(self):
        r = self.package([{"period": "month 01", "amount": "1000"},
                          {"period": "unscheduled", "amount": "0"}])
        self.assertIn("programme_incomplete", self.codes(r))

    def test_duration_finding_without_unscheduled_cost_blocks(self):
        r = self.package([{"period": "month 01", "amount": "1000"}],
                         findings=[{"code": "duration", "severity": "blocking"}])
        self.assertIn("programme_incomplete", self.codes(r))

    def test_missing_reserve_blocks(self):
        r = self.package([{"period": "month 01", "amount": "1000"}], adjustments=[])
        self.assertIn("technical_adjustment_mismatch", self.codes(r))

    def test_duplicate_and_empty_periods_block(self):
        self.assertIn("empty_phased_cost", self.codes(self.package([])))
        r = self.package([{"period": "month 01", "amount": "500"}] * 2)
        self.assertIn("invalid_phased_periods", self.codes(r))

    def test_reserve_double_counted_in_schedule_blocks(self):
        r = self.package([{"period": "month 01", "amount": "1075"}])
        self.assertIn("phased_subtotal_mismatch", self.codes(r))
        self.assertIn("phased_cost_mismatch", self.codes(r))

    def test_percentage_and_inclusive_tax(self):
        codes = []
        _, reserve, tax = commercial_adjustments(
            {"subtotal": "1000", "additions": [{"name": "reserve", "rate": 5, "amount": 75}],
             "tax": 10, "tax_treatment": "inclusive"},
            lambda code, detail, **kw: codes.append(code))
        self.assertEqual(reserve, Decimal(75))
        self.assertEqual(tax, Decimal(10))
        self.assertEqual(set(codes), {"adjustment_rate_mismatch", "inclusive_tax_added"})

    def test_added_tax(self):
        r = self.package([{"period": "month 01", "amount": "1000"}],
                         total="1235", tax="160", treatment="added")
        self.assertEqual(r["findings"], [])
        self.assertEqual(r["tax_total"], "160.00")
