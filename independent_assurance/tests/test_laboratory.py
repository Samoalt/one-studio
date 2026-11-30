import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from independent_assurance.laboratory import generate

class LaboratoryTests(unittest.TestCase):
    def test_complete_corpus_and_hashes(self):
        import fitz
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); index=generate(root)
            self.assertEqual(len(index["cases"]),11)
            self.assertGreater(index["pdf_count"],30)
            for case in index["cases"]:
                u=json.loads((root/case["upload"]).read_text())
                self.assertNotIn("expected_execution",u)
                for f in u["files"]:
                    raw=(root/case["case_id"]/f["path"]).read_bytes()
                    self.assertEqual(hashlib.sha256(raw).hexdigest(),f["sha256"])
                    if not f["path"].endswith(".pdf"):  # a rate book: tabular input, marked synthetic like every page
                        self.assertEqual(f["role"],"rate_book"); self.assertIn(b"SYNTHETIC TEST FIXTURE",raw[:200]); continue
                    with fitz.open(stream=raw,filetype="pdf") as d:
                        self.assertEqual(len(d),f["pages"])
                        for p in d:
                            if f["image_only"]:
                                self.assertEqual(p.get_text().strip(),"")
                                self.assertTrue(p.get_images())
                            else:
                                self.assertIn("SYNTHETIC TEST FIXTURE",p.get_text())
    def test_source_page_contract(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); index=generate(root)
            for case in index["cases"]:
                u=json.loads((root/case["upload"]).read_text())
                e=json.loads((root/case["expected"]).read_text())
                for key,pages in e["source_pages"].items():
                    matches=[f for f in u["files"] if Path(f["path"]).stem==key]
                    self.assertEqual(len(matches),1,key)
                    self.assertLessEqual(max(pages),matches[0]["pages"])
    def test_company_isolation_upload_manifest(self):
        with tempfile.TemporaryDirectory() as t:
            generate(t,["two_companies"])
            u=json.loads((Path(t)/"two_companies/upload.json").read_text())
            for f in u["files"]:
                if "company_a_" in f["path"]: self.assertEqual(f["company"],"Company A Ltd")
                if "company_b_" in f["path"]: self.assertEqual(f["company"],"Company B Ltd")
    def test_addendum_separate_from_company_evidence(self):
        with tempfile.TemporaryDirectory() as t:
            generate(t,["addendum"])
            u=json.loads((Path(t)/"addendum/upload.json").read_text())
            self.assertEqual([f["path"] for f in u["files"] if f["role"]=="tender_addendum"],["amendments/addendum.pdf"])
    def test_unknown_case(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError): generate(t,["unknown"])
