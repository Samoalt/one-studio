"""B04: independently specified rendered document standards.

Explicit expectations are bound to artifact keys and physical page ranges.
Original evidence is not subjected to generated-document design rules.
"""
from .bridge import load_package
from .visual import inspect

def qualify(raw, expectations):
    m,volumes=load_package(raw)
    mappings={}
    for row in m["draft_pages"]:
        mappings.setdefault(row.get("key"),[]).append(row)
    visual=inspect(volumes)
    page_index={(p["volume"],p["page"]):p for p in visual["pages"]}
    checks=[]; seen=set()
    def check(k,rule,state,detail,**extra):
        checks.append(dict(artifact=k,rule=rule,state=state,detail=detail,**extra))
    for e in expectations:
        k=e["artifact_key"]
        if k in seen: raise ValueError("Duplicate artifact expectation")
        seen.add(k)
        matches=mappings.get(k,[])
        if len(matches)!=1:
            check(k,"unique_placement","failed","Expected exactly one mapped artifact"); continue
        row=matches[0]
        if (row.get("source") or {}).get("placeholder"):
            check(k,"non_placeholder","failed","Placeholder is not completed artifact"); continue
        v,a,b=row["volume"],row["page_from"],row["page_to"]
        pages=[page_index.get((v,p)) for p in range(a,b+1)]
        if not pages or any(p is None for p in pages):
            check(k,"physical_pages","failed","Missing rendered pages"); continue
        check(k,"physical_pages","passed","Mapped pages present")
        if "orientation" in e:
            for p in pages:
                check(k,"orientation","passed" if p["orientation"]==e["orientation"] else "review",
                      "Expected "+e["orientation"],volume=v,page=p["page"])
        if "maximum_pages" in e:
            check(k,"page_budget","passed" if len(pages)<=e["maximum_pages"] else "review","Page budget is a design review threshold")
        if e.get("generated",False):
            for f in visual["findings"]:
                if f["volume"]==v and f["page"] is not None and a<=f["page"]<=b:
                    check(k,f["code"],"review",f["detail"],volume=v,page=f["page"],bbox=f.get("bbox"))
    return dict(schema="studio.document-standards.v1",checks=checks,
                counts={s:sum(c["state"]==s for c in checks) for s in ("passed","failed","review")},
                limitation="Explicit artifact expectations and visual heuristics only; not proof of layout fidelity or compliance.")

def regression(previous,current):
    """Compare stable artifact/rule identities, not physical page numbers.
    A missing check is not a resolved issue."""
    if any(r.get("schema")!="studio.document-standards.v1" for r in (previous,current)): raise ValueError("Wrong schema")
    def group(r):
        out={}
        for c in r["checks"]:
            k=(c["artifact"],c["rule"])
            out.setdefault(k,[]).append(c["state"])
        return out
    a,b=group(previous),group(current); rows=[]
    for k in sorted(set(a)|set(b)):
        x,y=a.get(k),b.get(k)
        if x is None: state="new_check"
        elif y is None: state="not_rechecked"
        elif any(s!="passed" for s in x) and all(s=="passed" for s in y): state="candidate_resolved"
        elif all(s=="passed" for s in x) and any(s!="passed" for s in y): state="regression"
        else: state="requires_comparison"
        rows.append(dict(artifact=k[0],rule=k[1],previous=x,current=y,state=state))
    return rows
