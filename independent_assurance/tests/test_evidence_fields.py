import hashlib
import unittest
from independent_assurance.evidence import verify as evidence
from independent_assurance.fields import verify as fields

def pdf(lines):
    import fitz
    with fitz.open() as d:
        p=d.new_page()
        for x,y,t in lines: p.insert_text((x,y),t)
        return d.tobytes()

class EvidenceAndFields(unittest.TestCase):
    def test_source_text_loss(self):
        raw=pdf([(50,50,"Certificate 123"),(50,75,"Valid until December")])
        changed=pdf([(50,50,"Certificate 123")])
        m=[dict(document_id="cert",source_sha256=hashlib.sha256(raw).hexdigest(),source_page=1,volume=1,rendered_page=1)]
        self.assertEqual(evidence({"cert":raw},[changed],m)["rows"][0]["state"],"source_text_loss")
        self.assertEqual(evidence({"cert":raw},[raw],m)["rows"][0]["state"],"source_text_retained")
    def test_wrong_source_hash(self):
        raw=pdf([(50,50,"Certificate")])
        m=[dict(document_id="cert",source_sha256="wrong",source_page=1,volume=1,rendered_page=1)]
        self.assertEqual(evidence({"cert":raw},[raw],m)["rows"][0]["state"],"source_hash_unverified")
    def test_amount_elsewhere_does_not_pass(self):
        raw=pdf([(50,50,"100.00"),(50,100,"200.00")])
        e=[dict(id="tender_sum",volume=1,page=1,bbox=[40,30,150,60],mode="amount",value="200.00")]
        self.assertEqual(fields([raw],e)["results"][0]["state"],"failed")
        e[0]["value"]="100.00"
        self.assertEqual(fields([raw],e)["results"][0]["state"],"passed")
    def test_ambiguous_amounts(self):
        raw=pdf([(50,50,"100.00 200.00")])
        e=[dict(id="sum",volume=1,page=1,bbox=[40,30,180,60],mode="amount",value="200.00")]
        self.assertEqual(fields([raw],e)["results"][0]["state"],"failed")
    def test_empty_text_not_visual_blank(self):
        raw=pdf([(50,50,"Other content")])
        e=[dict(id="signature",volume=1,page=1,bbox=[40,90,180,120],mode="blank")]
        self.assertEqual(fields([raw],e)["results"][0]["state"],"review")
