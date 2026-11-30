import json
import unittest
from pathlib import Path
from independent_assurance.utilisation import measure
class Benchmark(unittest.TestCase):
    def test_qualification_fixture(self):
        p=Path(__file__).resolve().parents[1]/"fixtures"/"qualification.json"
        r=measure(**json.loads(p.read_text()))
        self.assertEqual(r["counts"],{"answer_needs_verification":1,"available_not_used":1,"candidate_not_eligible":1,"not_applicable":1,"used_supported":1})
        self.assertEqual(r["eligible_fields"],3)
        self.assertAlmostEqual(r["utilisation"],1/3)
