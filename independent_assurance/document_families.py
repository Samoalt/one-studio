"""A05 supplementary document families. Typed, scoped inputs; no approval side effects.
Never replaces a prescribed tender form or applies a signature/stamp.
"""
from io import BytesIO
from datetime import date
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

GREEN=RGBColor(21,61,50)
GREY=RGBColor(90,101,97)
FAMILIES={
    "cv": ("Curriculum vitae", "person", [
        ("Personal and professional information", [("Name","name"),("Proposed role","proposed_role"),("Professional registration","professional_registration"),("Current employment","employment_title")]),
        ("Academic qualifications", ["Qualification","Institution","Year"]),
        ("Employment history", ["Employer","Position","From","To"]),
        ("Relevant project experience", ["Project","Role","Period","Relevant responsibilities"])]),
    "project": ("Project experience sheet", "project", [
        ("Contract particulars",[("Project","title"),("Client","client"),("Contract reference","reference"),("Contract amount","contract_amount"),("Currency","currency"),("Role","role"),("Award date","award_date"),("Completion date","completion_date")]),
        ("Scope and relevant experience",["Description","Evidence reference"])]),
    "equipment": ("Equipment and ownership record","equipment",[
        ("Equipment particulars",[("Equipment","name"),("Manufacturer","make"),("Model","model"),("Registration","registration_number"),("Year","year"),("Quantity","quantity"),("Unit","unit"),("Ownership status","ownership"),("Location","location")]),
        ("Supporting records",["Document","Reference","Validity"])]),
    "corporate": ("Corporate information schedule","company",[
        ("Legal particulars",[("Registered name","legal_name"),("Registration number","registration_number"),("Tax PIN","tax_pin"),("Country","country"),("Registered address","physical_address"),("Postal address","postal_address"),("Email","email"),("Telephone","telephone")]),
        ("Licences and certificates",["Document","Issuer","Reference","Expiry"])]),
}
TABLE_KEYS={"cv":["qualifications","employment","projects"],"project":["scope"],"equipment":["evidence"],"corporate":["certificates"]}

def _text(value):
    if isinstance(value,(str,int,float)) and not isinstance(value,bool): return str(value)
    return ""

def _value(cell, company, domain, entity, review):
    if not isinstance(cell,dict): return "", "Untyped value withheld", None
    src=cell.get("source")
    valid=(cell.get("state") in ("verified","approved") and cell.get("company_id")==company
           and cell.get("domain")==domain and cell.get("entity_id")==entity and isinstance(src,dict)
           and src.get("document_id") is not None and isinstance(src.get("page"),int) and src["page"]>0
           and bool(str(src.get("quote") or "").strip()))
    value=_text(cell.get("value")) if valid else ""
    reason=None if valid and value else "Unverified, missing or incorrectly scoped information"
    return value,reason,src if valid else None

def _base(title, context):
    if context.get("company_id") is None or not context.get("company") or not context.get("tender"):
        raise ValueError("Company identity and tender title required")
    d=Document()
    for s in d.sections:
        s.page_width=Cm(21); s.page_height=Cm(29.7)
        s.top_margin=s.bottom_margin=Cm(2); s.left_margin=s.right_margin=Cm(2)
        footer=s.footer.paragraphs[0]
        footer.add_run("Page ").font.size=Pt(8)
        f=OxmlElement("w:fldSimple"); f.set(qn("w:instr"),"PAGE"); footer._p.append(f)
    st=d.styles["Normal"]; st.font.name="Arial"; st.font.size=Pt(10)
    st.paragraph_format.space_after=Pt(5)
    for name,size in [("Title",21),("Heading 1",13),("Heading 2",11)]:
        s=d.styles[name]; s.font.name="Arial"; s.font.size=Pt(size); s.font.bold=True; s.font.color.rgb=GREEN
    d.add_heading(title,0)
    p=d.add_paragraph()
    r=p.add_run("Tenderer: "+str(context["company"])+"\nTender: "+str(context["tender"])); r.font.color.rgb=GREY
    if context.get("reference"): p.add_run("\nReference: "+str(context["reference"]))
    return d

def _table(d,columns,rows):
    t=d.add_table(rows=1,cols=len(columns)); t.style="Table Grid"
    header=t.rows[0]; header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell,label in zip(header.cells,columns):
        r=cell.paragraphs[0].add_run(label); r.bold=True; r.font.color.rgb=RGBColor(255,255,255)
        sh=OxmlElement("w:shd"); sh.set(qn("w:fill"),"153D32"); cell._tc.get_or_add_tcPr().append(sh)
    for vals in rows:
        row=t.add_row()
        # Long records may span pages rather than disappear off the page.
        for c,v in zip(row.cells,vals): c.text=v
    return t

def render(family, context, record, *, review=False):
    if family not in FAMILIES: raise ValueError("Unknown document family")
    title,domain,sections=FAMILIES[family]
    entity=record.get("entity_id")
    if domain!="company" and entity is None: raise ValueError("Selected entity required")
    if domain=="company" and entity is not None: raise ValueError("Corporate record must be company scoped")
    d=_base(title,context)
    diagnostics=[]; sources=[]
    def cell(v,path):
        text,reason,src=_value(v,context["company_id"],domain,entity,review)
        if reason: diagnostics.append(dict(field=path,reason=reason))
        if src: sources.append(dict(field=path,document_id=src["document_id"],page=src["page"],quote=src["quote"]))
        return text
    heading,fields=sections[0]
    d.add_heading(heading,1)
    _table(d,["Particular","Details"],[(label,cell(record.get("fields",{}).get(key),key)) for label,key in fields])
    for (heading,cols),key in zip(sections[1:],TABLE_KEYS[family]):
        d.add_heading(heading,1)
        rows=[]
        for i,row in enumerate(record.get("tables",{}).get(key,[])):
            if not isinstance(row,list) or len(row)!=len(cols): raise ValueError("Invalid row width: "+key)
            rows.append([cell(v,f"{key}/{i}/{j}") for j,v in enumerate(row)])
        _table(d,cols,rows or [[""]*len(cols)])
        if not rows: diagnostics.append(dict(field=key,reason="No records provided"))
    if review:
        d.add_heading("Internal review — not a submission attachment",1)
        for x in diagnostics: d.add_paragraph(x["field"]+": "+x["reason"])
        for x in sources: d.add_paragraph(f"{x['field']}: document {x['document_id']}, page {x['page']} — {x['quote']}")
    b=BytesIO(); d.save(b)
    return dict(docx=b.getvalue(),diagnostics=diagnostics,sources=sources,
                schema="studio.supplementary-document.v1",family=family,mode="review" if review else "clean")

def covering_letter(context, *, review=False):
    """Unsigned factual letter; no implied acceptance, offer or signature."""
    d=_base("Covering letter",context)
    d.add_paragraph("To: "+str(context.get("procuring_entity") or "________________"))
    d.add_paragraph("Re: "+str(context["tender"]))
    d.add_paragraph("Please find enclosed the tender response documents for the above procurement.")
    d.add_paragraph("Yours faithfully,")
    d.add_paragraph("Authorised representative: __________________")
    d.add_paragraph("Signature: __________________\nDate: __________________")
    if review: d.add_paragraph("Internal review: confirm recipient, authorised representative, date and final attachments before execution.")
    b=BytesIO(); d.save(b); return b.getvalue()
