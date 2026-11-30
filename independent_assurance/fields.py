"""Independent, coordinate-scoped PDF field assertions.
Regions are in rendered physical page coordinates, PDF points, not source page coordinates.
A field expectation cannot pass by finding the expected amount elsewhere in a document.
"""
from decimal import Decimal, InvalidOperation
import re
from .audit import normal,_amounts

def verify(volumes, expectations):
    import fitz
    docs={}; results=[]
    try:
        for i,raw in enumerate(volumes,1): docs[i]=fitz.open(stream=raw,filetype="pdf")
        for e in expectations:
            state="failed"; detail=""; actual=None
            try:
                doc=docs[e["volume"]]; n=e["page"]
                if not isinstance(n,int) or not 1<=n<=len(doc): raise ValueError("Invalid physical page")
                page=doc[n-1]; rect=fitz.Rect(e["bbox"])
                if rect.is_empty or not page.rect.contains(rect): raise ValueError("Invalid field region")
                actual=page.get_text(clip=rect).strip()
                mode=e["mode"]
                if mode=="amount":
                    amounts=list(_amounts(actual))
                    # A region containing multiple amounts is ambiguous, not a match.
                    ok=len(amounts)==1 and amounts[0]==Decimal(str(e["value"]))
                elif mode=="exact_text":
                    ok=bool(normal(actual)) and normal(actual)==normal(e["value"])
                elif mode=="blank":
                    ok=not re.sub(r"[\s_.\-–—]+","",actual)
                    # Empty extraction alone cannot prove a scanned or graphical region blank.
                    if ok and not actual:
                        state="review"; detail="Empty text extraction; visual blankness not established"
                        results.append(dict(id=e["id"],state=state,detail=detail,actual=actual))
                        continue
                else: raise ValueError("Unknown field mode")
                state="passed" if ok else "failed"
                detail="Scoped assertion matched" if ok else "Scoped assertion did not match"
            except (KeyError,ValueError,TypeError,InvalidOperation) as exc:
                state="invalid"; detail=str(exc)
            results.append(dict(id=e["id"],state=state,detail=detail,actual=actual,
                                volume=e.get("volume"),page=e.get("page"),bbox=e.get("bbox")))
    finally:
        for d in docs.values(): d.close()
    return dict(schema="studio.field-audit.v1",results=results,
                counts={k:sum(r["state"]==k for r in results) for k in sorted({r["state"] for r in results})},
                limitation="Coordinate-scoped extracted text; field placement and visual correctness need independent verification.")
