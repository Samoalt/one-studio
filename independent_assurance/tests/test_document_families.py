import unittest
from io import BytesIO
from docx import Document
from independent_assurance.document_families import render,covering_letter

CTX=dict(company_id=1,company="Example Ltd",tender="Hospital works")
def v(value,domain="person",entity_id=7,company_id=1,state="verified"):
    return dict(value=value,domain=domain,entity_id=entity_id,company_id=company_id,state=state,
                source=dict(document_id=3,page=1,quote=str(value)))
def all_text(raw):
    d=Document(BytesIO(raw))
    return "\n".join([p.text for p in d.paragraphs]+[c.text for t in d.tables for r in t.rows for c in r.cells])
class Families(unittest.TestCase):
    def test_cv_isolation(self):
        r=dict(entity_id=7,fields={"name":v("Person A")},tables={"qualifications":[[v("Degree",entity_id=8),v("University"),v("2020")]]})
        out=render("cv",CTX,r)
        self.assertIn("Person A",all_text(out["docx"]))
        self.assertNotIn("Degree",all_text(out["docx"]))
        self.assertTrue(any(x["field"]=="qualifications/0/0" for x in out["diagnostics"]))
    def test_review_only_sources(self):
        r=dict(entity_id=7,fields={"name":v("Person A")})
        self.assertNotIn("document 3",all_text(render("cv",CTX,r)["docx"]))
        self.assertIn("document 3",all_text(render("cv",CTX,r,review=True)["docx"]))
    def test_equipment_withheld(self):
        r=dict(entity_id=9,fields={"quantity":v(99,"equipment",9,state="proposed"),"name":v("Excavator","equipment",9)})
        self.assertNotIn("99",all_text(render("equipment",CTX,r)["docx"]))
    def test_corporate_cross_company(self):
        r=dict(fields={"tax_pin":v("OTHERPIN","company",None,company_id=2)})
        self.assertNotIn("OTHERPIN",all_text(render("corporate",CTX,r)["docx"]))
    def test_project_amount_and_currency(self):
        r=dict(entity_id=5,fields={"contract_amount":v(12345,"project",5),"currency":v("KES","project",5)})
        text=all_text(render("project",CTX,r)["docx"])
        self.assertIn("12345",text); self.assertIn("KES",text)
    def test_unsigned_letter(self):
        self.assertIn("Signature: __________________",all_text(covering_letter(CTX)))
    def test_no_selected_entity(self):
        with self.assertRaises(ValueError): render("cv",CTX,{})
    def test_bad_row_width(self):
        with self.assertRaises(ValueError): render("cv",CTX,dict(entity_id=7,tables={"qualifications":[[v("Degree")]]}))
