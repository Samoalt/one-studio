import hashlib
import unittest
from independent_assurance.audit import audit
from independent_assurance.utilisation import measure

class AssuranceTests(unittest.TestCase):
    def test_wrong_amount_and_missing_form(self):
        import fitz
        with fitz.open() as d:
            p=d.new_page(); p.insert_text((50,50),"Tender sum KES 110,000.00")
            raw=d.tobytes()
        m={"draft_pages":[{"key":"fot","volume":1,"page_from":1,"page_to":1}],
           "draft_volumes":[{"sha256":hashlib.sha256(raw).hexdigest(),"pages":1}],
           "production_manifest":{"outputs":{"a":{"kind":"form","state":"ready"},"b":{"kind":"form","state":"system"}},
              "artifacts":[{"key":"fot","output_ids":["a"]}]}}
        r=audit([raw],m,[{"id":"sum","artifact_key":"fot","mode":"amount","value":"10000"}])
        self.assertFalse(r["no_blocking_findings"])
        self.assertEqual(r["counts"]["studio_gap"],1)
        self.assertFalse(r["checks"][0]["passed"])
    def test_entity_isolation(self):
        f=[{"id":"degree","company_id":1,"entity_id":10}]
        facts=[{"id":"other","company_id":1,"entity_id":11,"state":"verified","source":"CV","value":"BSc"},
               {"id":"own","company_id":1,"entity_id":10,"state":"verified","source":"CV","value":"Diploma"}]
        links={"degree":[{"fact_id":"other","relevant":True},{"fact_id":"own","relevant":True}]}
        r=measure(f,facts,links,{"degree":{"value":"BSc","fact_ids":["other"],"state":"populated"}})
        self.assertEqual(r["rows"][0]["status"],"answer_needs_verification")
        self.assertEqual(r["rows"][0]["eligible_fact_ids"],["own"])
        self.assertEqual(measure(f,facts,links,{})["counts"]["available_not_used"],1)
