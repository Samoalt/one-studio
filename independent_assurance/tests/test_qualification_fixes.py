import unittest
from independent_assurance.qualification_fixes import own_content,security_conflict,summarise
class QualificationFixes(unittest.TestCase):
    def test_form_body(self):
        self.assertTrue(own_content("Form of Tender",[(8,("Form of Tender\nTender price\nSignature\nPage 8",0))]))
    def test_per1(self):
        self.assertTrue(own_content("PER-1 personnel schedule",[(10,("PER-1 personnel schedule\nArchitect A. Example\nStructural Engineer B. Example",0))]))
    def test_certificate(self):
        self.assertTrue(own_content("Certificate of incorporation",[(7,("Certificate of incorporation\nThis company is incorporated under the laws of Kenya",0))]))
    def test_title_only(self):
        self.assertFalse(own_content("Form of Tender",[(1,("Form of Tender\nWorking draft\nPage 1",0))]))
    def test_conflict(self):
        self.assertTrue(security_conflict([], [{"title":"Tender security amounts conflict"}]))
        self.assertFalse(security_conflict([{"message":"Security required"}],[]))
    def test_summary(self):
        r=dict(stages={"assembly":{"state":"completed"},"commercial":{"state":"not_run"},"financial":{"state":"completed","result":{"findings":[{"code":"balance_missing","severity":"review"}]}},"operations":{"state":"error","error":"test"}},findings=[])
        summarise(r);summarise(r)
        self.assertEqual(r["summary"]["stages_completed"],2)
        self.assertEqual(r["summary"]["stages_not_run"],["commercial"])
        self.assertEqual(r["summary"]["blocking_findings"],1)
        self.assertEqual(r["summary"]["review_findings"],1)
