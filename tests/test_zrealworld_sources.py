"""Real-world qualification A4: original evidence is reproduced as the customer holds it. Company documents can carry
their certification stamps, signatures and labels as PDF annotations; a placed page does not carry annotations, so a draft
lost a Commissioner-for-Oaths stamp, a company stamp and a divider page's only text. Studio also claimed 'no
certification stamp' on scanned pages where the stamp is printed in the image. Synthetic pages only."""
import os
import tempfile

import pymupdf as fitz

from app import document_design as dd
from app import evidence_intel as ei


def _annotated(path, scan=False):
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    if scan:  # a full-page image, as a scanned certificate is
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 80), False)
        pix.clear_with(230)
        pg.insert_image(pg.rect, pixmap=pix)
    else:
        pg.insert_text((72, 100), "CERTIFICATE OF INCORPORATION", fontsize=14)
    a = pg.add_freetext_annot(fitz.Rect(90, 250, 400, 300), "1. BUILDING WORK METHODOLOGY", fontsize=12)
    a.update()
    st = pg.add_stamp_annot(fitz.Rect(400, 680, 560, 830), stamp=0)
    st.set_info(subject="Advocate", title="Commissioner")
    st.update()
    doc.save(path)


def test_annotations_are_kept_when_an_original_page_is_placed():
    path = os.path.join(tempfile.mkdtemp(), "profile.pdf")
    _annotated(path)
    with fitz.open(path) as src, fitz.open() as out:
        dd.place(out, src, 0, "MR6: Certificate of incorporation", trim=False)
        text = out[0].get_text()
        drawn = len(out[0].get_drawings()) + len(out[0].get_images())
    assert "BUILDING WORK METHODOLOGY" in text          # FreeText annotation now page content
    assert drawn > 0                                     # the stamp's appearance is drawn on the placed page


class _Doc:
    def __init__(self, path):
        self.path, self.page_from, self.parent_id = path, None, None


def test_certification_is_read_from_stamp_annotations_and_never_claimed_absent_on_a_scan():
    tmp = tempfile.mkdtemp()
    stamped, scan = os.path.join(tmp, "stamped.pdf"), os.path.join(tmp, "scan.pdf")
    _annotated(stamped)
    doc = fitz.open()
    pg = doc.new_page()
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 80), False)
    pix.clear_with(230)
    pg.insert_image(pg.rect, pixmap=pix)
    doc.save(scan)
    assert ei._certified(["CERTIFICATE OF INCORPORATION"], 1, 1, _Doc(stamped)) is True   # 'Advocate' stamp annotation
    assert ei._certified(["CERTIFICATE OF INCORPORATION"], 1, 1, _Doc(scan)) is None       # a scan: unknown, not 'absent'
    assert ei._certified(["I CERTIFY THIS AS A TRUE COPY OF THE ORIGINAL"], 1, 1) is True
    assert ei._certified(["A typed letter with no stamp"], 1, 1) is False


def test_a_section_divider_ends_the_document_before_it():
    pages = ["COMPLETION CERTIFICATE Ref No: XYZ/CC/2021/001 Date: 30th July 2021 Example Builders Ltd",
             "TO WHOM IT MAY CONCERN Ref No: XYZ/REC/2021/002 recommendation for the works completed in 2021",
             "WORK METHODOLOGIES\n 1. BUILDING WORK METHODOLOGY\n2. ROAD WORKS METHODOLOGY"]
    assert ei._run(pages, 1, {"completion_certificate"}, 3) == 2
