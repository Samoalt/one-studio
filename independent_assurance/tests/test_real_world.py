import unittest
from independent_assurance.real_world import grouped_findings, utilisation_summary, artifact_kind, dec

class RealWorldAssurance(unittest.TestCase):
    def test_visual_groups_keep_indices_and_blockers(self):
        m={"draft_pages":[{"key":"evidence-1","volume":1,"page_from":1,"page_to":2},
                          {"key":"form-1","volume":1,"page_from":3,"page_to":3}]}
        findings=[dict(stage="visual",code="small_text",severity="review",volume=1,page=p) for p in (1,2,3)]
        findings += [dict(stage="visual",code="small_text",severity="blocking",volume=1,page=1)]*2
        groups=grouped_findings(m,findings)
        self.assertEqual(len(groups),4)
        self.assertEqual(sorted(i for g in groups for i in g["finding_indices"]),list(range(5)))
        self.assertEqual(groups[0]["artifact_kind"],"original_evidence")
        self.assertEqual(groups[0]["count"],2)
        self.assertEqual(groups[1]["artifact_kind"],"populated_form")
    def test_no_source_claim(self):
        r={"stages":{"utilisation":{"state":"completed","result":{"rows":[{"field_id":1,"status":"used_supported"},{"field_id":2,"status":"no_candidate"},{"field_id":3,"status":"conflicting_candidates"}]}}}}
        out=utilisation_summary(r)
        self.assertFalse(out["rendered_semantics_verified"])
        self.assertEqual(out["counts"],{"supported_in_snapshot":1,"no_eligible_candidate":1,"conflicting_candidates":1})
        self.assertEqual(utilisation_summary({})["state"],"not_run")
    def test_reject_nonfinite(self):
        for n in ("NaN","Infinity",None,True):
            with self.assertRaises(ValueError): dec(n)
    def test_source_ref_not_original_form(self):
        self.assertEqual(artifact_kind({"key":"form-1","source":{"document_id":4}}),"populated_form")
