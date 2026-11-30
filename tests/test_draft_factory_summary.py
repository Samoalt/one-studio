import fitz
from app import document_design as dd

def test_summary_retains_all_bills_and_vat():
    rows=[dict(text=f"Bill {i} - work package",amount=100.0) for i in range(1,41)]
    data={"pricing":{"total":"4640.00","approved":True,"summary":{"subtotal":4000.0,"tax":640.0,"tax_rate":16,
          "reconciliation":{"complete":True,"summary_bills":rows}}}}
    raw=dd.boq_summary_pdf(data,{},{"dark":(.1,.2,.2)},[])
    with fitz.open(stream=raw,filetype="pdf") as doc:
        text=" ".join(page.get_text() for page in doc)
        assert len(doc)>1 and "Bill 40" in text and "4,640.00" in text and "640.00" in text
        assert "The total equals" not in text

def test_legacy_summary_is_provisional():
    raw=dd.boq_summary_pdf({"pricing":{"total":"100.00","approved":True}}, {}, {"dark":(.1,.2,.2)}, [("Bill 1",100,0)])
    with fitz.open(stream=raw,filetype="pdf") as doc:
        assert "PROVISIONAL" in doc[0].get_text()
