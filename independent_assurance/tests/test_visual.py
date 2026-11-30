import hashlib
import unittest
from independent_assurance.visual import inspect,compare_regions

def pdf(lines=(),graphic=False):
    import fitz
    with fitz.open() as d:
        p=d.new_page(width=300,height=400)
        for x,y,t,size in lines: p.insert_text((x,y),t,fontsize=size)
        if graphic: p.draw_rect(fitz.Rect(60,60,140,140),fill=(.2,.3,.4))
        return d.tobytes()

class VisualTests(unittest.TestCase):
    def test_blank_and_exemption(self):
        raw=pdf()
        self.assertEqual(inspect([raw])["counts"]["possible_blank_page"],1)
        self.assertNotIn("possible_blank_page",inspect([raw],expected_blank=[(1,1)])["counts"])
    def test_graphics_are_not_blank(self):
        self.assertNotIn("possible_blank_page",inspect([pdf(graphic=True)])["counts"])
    def test_small_font(self):
        r=inspect([pdf([(50,50,"Tiny text",5)])])
        self.assertEqual(r["counts"]["small_text"],1)
    def test_overlap(self):
        r=inspect([pdf([(50,50,"First label",12),(50,51,"Second label",12)])])
        self.assertGreater(r["counts"].get("possible_text_overlap",0),0)
    def test_normal_text(self):
        r=inspect([pdf([(50,50,"Normal text",12),(50,90,"Separate text",12)])])
        self.assertNotIn("possible_text_overlap",r["counts"])
    def test_raster_retention(self):
        raw=pdf(graphic=True)
        m=dict(document_id="a",source_sha256=hashlib.sha256(raw).hexdigest(),source_page=1,volume=1,rendered_page=1,
               source_bbox=[0,0,300,400],rendered_bbox=[0,0,300,400])
        self.assertEqual(compare_regions({"a":raw},[raw],[m])["rows"][0]["state"],"raster_match")
        self.assertEqual(compare_regions({"a":raw},[pdf()],[m])["rows"][0]["state"],"review")
    def test_source_hash(self):
        raw=pdf()
        m=dict(document_id="a",source_sha256="wrong",source_page=1,volume=1,rendered_page=1,
               source_bbox=[0,0,300,400],rendered_bbox=[0,0,300,400])
        self.assertEqual(compare_regions({"a":raw},[raw],[m])["rows"][0]["state"],"invalid")
    def test_orientation(self):
        self.assertEqual(inspect([pdf()])["pages"][0]["orientation"],"portrait")
