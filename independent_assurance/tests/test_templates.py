import unittest
from io import BytesIO
from independent_assurance.templates import render_schedule
class TemplateTests(unittest.TestCase):
    def test_withheld_clean_and_review(self):
        from docx import Document
        args=("Equipment schedule","Example Ltd","Tender X",["Plant","Units"],[["Crane",{"state":"withheld","value":999,"reason":"No proof"}]])
        clean=Document(BytesIO(render_schedule(*args)))
        review=Document(BytesIO(render_schedule(*args,review=True)))
        self.assertEqual(clean.tables[0].cell(1,1).text,"")
        self.assertIn("No proof",review.tables[0].cell(1,1).text)
        self.assertNotIn("999",review.tables[0].cell(1,1).text)
