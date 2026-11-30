import unittest
from test_bridge import sample,pack
from independent_assurance.standards import qualify,regression

class StandardsTests(unittest.TestCase):
    def test_actual_artifact(self):
        m,p=sample()
        r=qualify(pack(m,p),[dict(artifact_key="evidence-3-1",orientation="portrait",maximum_pages=1)])
        self.assertEqual(r["counts"]["passed"],3)
    def test_missing_artifact(self):
        m,p=sample()
        r=qualify(pack(m,p),[dict(artifact_key="missing")])
        self.assertEqual(r["counts"]["failed"],1)
    def test_orientation_review(self):
        m,p=sample()
        r=qualify(pack(m,p),[dict(artifact_key="evidence-3-1",orientation="landscape")])
        self.assertEqual(r["counts"]["review"],1)
    def test_not_rechecked(self):
        m,p=sample(); raw=pack(m,p)
        a=qualify(raw,[dict(artifact_key="missing")]); b=qualify(raw,[])
        self.assertEqual(regression(a,b)[0]["state"],"not_rechecked")
