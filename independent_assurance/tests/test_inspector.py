import unittest
import hashlib
from test_bridge import sample,pack
from independent_assurance.inspector import inspect_package,compare
class InspectorTests(unittest.TestCase):
    def raw(self):
        m,p=sample(); return pack(m,p)
    def test_actual_package(self):
        r=inspect_package(self.raw())
        self.assertEqual(r["volumes"][0]["pages"],1)
        self.assertEqual(r["stages"]["commercial"]["state"],"not_run")
        self.assertFalse(r["summary"]["submission_certified"])
    def test_wrong_input_hash(self):
        with self.assertRaises(ValueError): inspect_package(self.raw(),{"package_sha256":"wrong"})
    def test_typed_financial(self):
        raw=self.raw(); r=inspect_package(raw,{"package_sha256":hashlib.sha256(raw).hexdigest(),"financial":[dict(company_id=1,year=2024,currency="KES",scale=1,statement_basis="standalone",assets=100,liabilities=10,equity=99)]})
        self.assertIn("balance_mismatch",[f["code"] for f in r["findings"]])
    def test_compare_identical(self):
        r=inspect_package(self.raw()); c=compare(r,r)
        self.assertTrue(c["identical_package"])
        self.assertIn("commercial",c["incomparable_stages"])
        self.assertTrue(all(x["delta"]==0 for x in c["coverage"]))
    def test_different_job(self):
        r=inspect_package(self.raw())
        with self.assertRaises(ValueError): compare(r,dict(r,job_id=999))
    def test_failed_stage_not_comparable(self):
        raw=self.raw(); r=inspect_package(raw)
        q=inspect_package(raw,{"package_sha256":hashlib.sha256(raw).hexdigest(),"commercial":{}})
        self.assertIn("commercial",q["summary"]["stages_failed"])
        self.assertIn("commercial",compare(r,q)["incomparable_stages"])
