import unittest
from independent_assurance.operations import measure,compare_runs

def event(**kw):
    return dict(dict(id="e1",run_id="r1",stage="prepare",start="2026-01-01T12:00:00+03:00",end="2026-01-01T12:01:00+03:00",mode="live_ai",status="completed",cost="0.12",currency="USD"),**kw)

class OperationsTests(unittest.TestCase):
    def test_observed_cost(self):
        r=measure([event()])["runs"][0]
        self.assertEqual(r["observed_cost"],{"USD":"0.12"})
        self.assertEqual(r["wall_seconds"],60)
    def test_missing_cost(self):
        r=measure([event(cost=None)])
        self.assertEqual(r["runs"][0]["missing_cost_events"],1)
        self.assertEqual(r["runs"][0]["observed_cost"],{})
    def test_duplicate(self):
        with self.assertRaises(ValueError): measure([event(),event()])
    def test_mocked_cost_rejected(self):
        with self.assertRaises(ValueError): measure([event(mode="mocked_ai")])
    def test_overlap_not_wall_time(self):
        r=measure([event(),event(id="e2")])["runs"][0]
        self.assertEqual(r["wall_seconds"],60)
        self.assertEqual(r["stage_seconds"]["prepare"],120)
    def test_currency_not_combined(self):
        r=measure([event(),event(id="e2",cost="20",currency="KES")])["runs"][0]
        self.assertEqual(r["observed_cost"],{"USD":"0.12","KES":"20"})
    def test_comparison_missing_cost(self):
        a=dict(benchmark_id="x",input_sha256="abc",mode="live_ai",metrics=measure([event()])["runs"][0])
        b=dict(a,metrics=measure([event(cost=None)])["runs"][0])
        self.assertIsNone(compare_runs(a,b)["cost_delta"])
    def test_comparison_scope(self):
        with self.assertRaises(ValueError): compare_runs({}, {})
