"""B05: read-only adapter for Studio's exported priced workbook.
Recalculate declared workbook lines; never infer source payable scope.
"""
import json,re,zipfile
from io import BytesIO
from collections import Counter
from decimal import Decimal
from xml.etree import ElementTree as ET
from .examiner import number,money
from .bridge import load_package,MAX_PACKAGE_BYTES

NS={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
def read_rows(raw):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        if sum(x.file_size for x in z.infolist())>MAX_PACKAGE_BYTES: raise ValueError("Workbook expansion budget exceeded")
        book=ET.fromstring(z.read("xl/workbook.xml"))
        sheets=book.findall("s:sheets/s:sheet",NS)
        # Only support the inspected export layout, not arbitrary workbooks.
        if not sheets or sheets[0].get("name")!="Priced BoQ": raise ValueError("Unsupported workbook layout")
        rel=ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rid=sheets[0].get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        target=next((x.get("Target") for x in rel if x.get("Id")==rid),None)
        if target not in ("/xl/worksheets/sheet1.xml","worksheets/sheet1.xml"): raise ValueError("Unsupported sheet mapping")
        root=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        for row in root.findall("s:sheetData/s:row",NS):
            cells={}
            for c in row:
                col=re.sub(r"[0-9]+$","",c.get("r",""))
                t=c.get("t")
                f=c.find("s:f",NS)
                if t=="s": raise ValueError("Shared string layout unsupported")
                v="".join(x.text or "" for x in c.findall(".//s:t",NS)) if t=="inlineStr" else c.findtext("s:v",default="",namespaces=NS)
                cells[col]=(v,f.text if f is not None else None)
            yield int(row.get("r")),cells

def examine(raw):
    m,_=load_package(raw)
    with zipfile.ZipFile(BytesIO(raw)) as z:
        if "editable/priced-boq.xlsx" not in z.namelist(): return dict(state="not_run",reason="No priced workbook")
        rows=list(read_rows(z.read("editable/priced-boq.xlsx")))
        declared=json.loads(z.read("review/commercial-reconciliation.json")) if "review/commercial-reconciliation.json" in z.namelist() else {}
    header=dict(next((r for n,r in rows if n==4),{}))
    expected=["Page","Bill / building","Ref","Description","Unit","Qty","Rate (KES)","Amount (KES)","How priced","Rate-book item","Working / basis","Line ID"]
    if [header.get(chr(65+i),("",None))[0] for i in range(12)]!=expected: raise ValueError("Unsupported priced BoQ header")
    counts=Counter(); findings=[]; lines=[]; seen=set(); total=Decimal(0); missing=zero=0
    for n,r in rows:
        if n<=4: continue
        def v(k): return r.get(k,("",None))[0]
        def flag(code,detail): findings.append(dict(code=code,detail=detail,row=n,line_id=v("L"),source_page=v("A"),severity="review"))
        if not v("L"):
            if v("A") and v("D"): flag("unidentified_line","Possible line without ID")
            continue
        if v("L") in seen: flag("duplicate_line","Duplicate line ID")
        seen.add(v("L")); counts[v("I")]+=1
        q,rate=number(v("F")),number(v("G"))
        if r.get("F",("",None))[1] or r.get("G",("",None))[1]:
            flag("formula_input","Quantity or rate formula not evaluated"); q=None
        if r.get("H",("",None))[1]!=f'IF(OR(F{n}="",G{n}=""),"",F{n}*G{n})':
            flag("unexpected_amount_formula","Amount formula differs from inspected export contract")
        amount=None
        if q is None or rate is None: missing+=1; flag("missing_input","Quantity or rate missing")
        else:
            amount=q*rate;total+=amount;zero+=int(q==0)
            cached=number(v("H"))
            if cached is not None and money(cached)!=money(amount): flag("cached_amount_mismatch","Cached amount differs from independent calculation")
        lines.append(dict(row=n,id=v("L"),source_page=v("A"),description=v("D"),status=v("I"),amount=str(amount) if amount is not None else None))
    g=declared.get("grand_summary") or {}; reported=number(g.get("total"))
    return dict(schema="studio.workbook-examination.v1",state="completed",line_count=len(lines),missing_inputs=missing,zero_quantity_priced=zero,
        status_counts=dict(counts),recalculated_partial_total=str(money(total)),reported_total=str(reported) if reported is not None else None,
        total_matches=reported is not None and money(reported)==money(total),reported_reconciled=g.get("reconciled"),reported_approved=declared.get("approved"),
        findings=findings,lines=lines,commercial_certified=False,
        limitations=["Workbook scope and status labels are not independently authenticated against the tender.","Formula results recomputed for line products only; tax, collections, bill hierarchy and rate suitability remain separate."])
