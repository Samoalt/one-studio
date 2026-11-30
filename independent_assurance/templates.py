"""Reusable supplementary document renderer, not a prescribed-form replacement."""
from io import BytesIO

def render_schedule(title, company, tender, columns, rows, *, review=False, notes=()):
    from docx import Document
    from docx.shared import Cm, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    if not columns or len(columns)>8:
        raise ValueError("Schedule must have 1–8 columns")
    d=Document()
    for s in d.sections:
        s.top_margin=s.bottom_margin=Cm(2)
        s.left_margin=s.right_margin=Cm(2)
    style=d.styles["Normal"]; style.font.name="Arial"; style.font.size=Pt(10)
    d.add_heading(title,0)
    d.add_paragraph(f"Tenderer: {company}\nTender: {tender}")
    table=d.add_table(rows=1,cols=len(columns)); table.style="Table Grid"
    header=table.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell,col in zip(header.cells,columns):
        run=cell.paragraphs[0].add_run(str(col)); run.bold=True; run.font.color.rgb=RGBColor(255,255,255)
        sh=OxmlElement("w:shd"); sh.set(qn("w:fill"),"153D32"); cell._tc.get_or_add_tcPr().append(sh)
    for values in rows:
        if len(values)!=len(columns): raise ValueError("Row width differs from header")
        row=table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for cell,v in zip(row.cells,values):
            if isinstance(v,dict):
                value=v.get("value") if v.get("state") in ("verified","approved","populated") else None
                cell.text="" if value is None else str(value)
                if review and v.get("reason"):
                    cell.add_paragraph(str(v["reason"]))
            else:
                cell.text="" if v is None else str(v)
    if review:
        d.add_heading("Internal review notes",1)
        for note in notes: d.add_paragraph(str(note))
    b=BytesIO(); d.save(b); return b.getvalue()
