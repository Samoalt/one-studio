import unittest
import json
import zipfile
import hashlib
from io import BytesIO
from independent_assurance.bridge import run_package,load_package,evidence_mappings

def sample():
    import fitz
    with fitz.open() as d:
        p=d.new_page(); p.insert_text((50,50),"Certificate Example")
        raw=d.tobytes()
    sha=hashlib.sha256(raw).hexdigest()
    pm=dict(schema="studio.production-plan.v1",job_id=8,outputs={"a":{"kind":"original","state":"ready","source":{"document_id":3,"pages":[1,1]}},"b":{"kind":"generated","placement":"internal","state":"ready"}},artifacts=[dict(key="evidence-3-1",output_ids=["a"],output_pages={"a":[1]},placeholder=False)])
    m=dict(schema="studio.submission.v1",examiner_fingerprint="fixture",production_manifest=pm,
           draft_volumes=[dict(name="volume-01.pdf",sha256=sha,pages=1)],
           draft_pages=[dict(key="evidence-3-1",volume=1,page_from=1,page_to=1,source=dict(document_id=3,sha256=sha,pages=[1]))],
           evidence=[dict(document_id=3,pages=[1,1],requirement_key="r")])
    return m,raw

def pack(m,raw,extra=None):
    b=BytesIO()
    with zipfile.ZipFile(b,"w") as z:
        z.writestr("review/manifest.json",json.dumps(m))
        z.writestr("draft/volume-01.pdf",raw)
        for k,v in (extra or {}).items(): z.writestr(k,v)
    return b.getvalue()

class BridgeTests(unittest.TestCase):
    def test_actual_package_and_unrun_stages(self):
        m,raw=sample()
        r=run_package(pack(m,raw),sources={3:raw},visual_check=False)
        self.assertEqual(r["stages"]["source_text"]["result"]["rows"][0]["state"],"source_text_retained")
        self.assertEqual(r["stages"]["assembly"]["result"]["counts"]["outside_volume"],1)
        self.assertIn("field_values",r["summary"]["stages_not_run"])
        self.assertFalse(r["summary"]["submission_certified"])
    def test_missing_selected_page(self):
        m,raw=sample(); m["evidence"][0]["pages"]=[1,2]
        self.assertEqual(evidence_mappings(m)[1][0]["code"],"selected_source_page_not_mapped")
    def test_bad_hash_detected(self):
        m,raw=sample(); m["draft_volumes"][0]["sha256"]="wrong"
        r=run_package(pack(m,raw),visual_check=False)
        self.assertIn("volume_hash",[x["code"] for x in r["findings"]])
    def test_undeclared_pdf_rejected(self):
        m,raw=sample()
        with self.assertRaises(ValueError): load_package(pack(m,raw,{"draft/other.pdf":raw}))
    def test_manifest_disagreement(self):
        m,raw=sample()
        with self.assertRaises(ValueError): load_package(pack(m,raw,{"review/production-manifest.json":"{}"}))
    def test_unsafe_name(self):
        m,raw=sample()
        with self.assertRaises(ValueError): load_package(pack(m,raw,{"../bad":b"x"}))
    def test_form_source_not_evidence(self):
        m,raw=sample(); m["draft_pages"].append(dict(key="form-2",source=dict(document_id=1,pages=[2,3])))
        self.assertEqual(len(evidence_mappings(m)[0]),1)
