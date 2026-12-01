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

    def test_refresh_after_production_finding(self):
        from independent_assurance.real_world import refresh_presentation
        report={"stages":{"source_raster":{"state":"not_run","reason":"No source regions"}},"findings":[]}
        refresh_presentation(report,{})
        report["findings"].append({"stage":"production","code":"required_workbook_missing","severity":"blocking"})
        refresh_presentation(report,{})
        self.assertEqual(report["presentation"]["raw_count"],1)
        self.assertEqual(report["presentation"]["groups"][0]["finding_indices"],[0])
        self.assertEqual(report["summary"]["blocking_findings"],1)
        self.assertEqual(report["presentation"]["unexamined"][0]["stage"],"source_raster")

    def test_cost_snapshot_and_stale_revision(self):
        import io,json,zipfile
        from unittest.mock import patch
        from independent_assurance.real_world import phased_cost
        manifest={"production_manifest":{"job_id":2}}
        def package(rev):
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z:
                for name,obj in {
                    "review/provenance.json":{"pricing":{"run":6},"technical":{"revision":7}},
                    "review/commercial-reconciliation.json":{"run_id":6,"grand_summary":{"total":"100.00"}},
                    "review/technical-cost-snapshot.json":{"context":{"job_id":2,"qs":{"run_id":6,"total":"100.00"}},
                       "revision":rev,"phased_cost":[{"period":"month 01","amount":"90.00"}]}
                }.items(): z.writestr(name,json.dumps(obj))
            return buf.getvalue()
        with patch("independent_assurance.bridge.load_package",return_value=(manifest,[])):
            r=phased_cost(package(7),None)
            self.assertEqual(r["difference"],"10.00")
            self.assertEqual(r["findings"][0]["code"],"phased_cost_mismatch")
            with self.assertRaises(ValueError): phased_cost(package(6),None)

    def test_summary_arithmetic_independent_of_report_flag(self):
        import io,json,zipfile
        from unittest.mock import patch
        from independent_assurance.real_world import commercial_structure
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr("editable/priced-boq.xlsx",b"fixture")
            z.writestr("review/commercial-reconciliation.json",json.dumps({"grand_summary":{"bills":[{"bill":"A","amount":20}],
                 "subtotal":50,"total":50,"tax_treatment":"inclusive","reconciled":True}}))
        def row(**kwargs): return {k:(str(v),None) for k,v in kwargs.items()}
        rows=[(4,row(F="Qty",G="Rate (KES)",H="Amount (KES)",L="Line ID",M="Grand summary bill")),
              (5,row(F=2,G=10,L="one",M="A")),(6,row(F=3,G=10,L="two",M=""))]
        with patch("independent_assurance.bridge.load_package",return_value=({},[])), \
             patch("independent_assurance.workbook_adapter.read_rows",return_value=rows):
            r=commercial_structure(buf.getvalue())
        self.assertEqual(r["summary_difference"],"30.00")
        self.assertEqual(r["unmapped_priced_total"],"30.00")
        self.assertEqual({x["code"] for x in r["findings"]},{"unmapped_priced_value","summary_subtotal_mismatch"})
