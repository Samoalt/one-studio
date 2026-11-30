"""A07: read-only PDF geometry and raster evidence checks.

Geometry heuristics are review signals, not a visual certification. Coordinates
are physical page points in PyMuPDF's unrotated coordinate system unless noted.
"""
import hashlib
from collections import Counter
from math import isfinite

def _rect(v):
    import fitz
    r=fitz.Rect(v)
    if not all(isfinite(x) for x in r) or r.is_empty:
        return None
    return r

def inspect(volumes, *, minimum_font=7, edge_tolerance=1, expected_blank=(), max_overlap_pairs=100):
    """Scan rendered PDFs. expected_blank contains (volume, physical page).
    Only text spans are tested for clipping/overlap; drawings and photos are
    counted separately. Non-horizontal text is not compared for overlap.
    """
    import fitz
    findings=[]; pages=[]
    exempt={tuple(p) for p in expected_blank}
    def add(v,p,code,detail,bbox=None,severity="review"):
        findings.append(dict(volume=v,page=p,code=code,detail=detail,
                             bbox=list(bbox) if bbox is not None else None,severity=severity))
    for v,raw in enumerate(volumes,1):
        try:
            doc=fitz.open(stream=raw,filetype="pdf")
        except Exception as exc:
            add(v,None,"unreadable_pdf",str(exc),severity="blocking")
            continue
        with doc:
            for n,page in enumerate(doc,1):
                bounds=page.rect*page.derotation_matrix
                expanded=fitz.Rect(bounds.x0-edge_tolerance,bounds.y0-edge_tolerance,
                                   bounds.x1+edge_tolerance,bounds.y1+edge_tolerance)
                # Infinite clip retrieves text that is outside the visible crop.
                data=page.get_text("dict",clip=fitz.INFINITE_RECT(),flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
                spans=[]
                for block in data.get("blocks",[]):
                    for line in block.get("lines",[]):
                        direction=line.get("dir",(1,0))
                        for span in line.get("spans",[]):
                            txt=span.get("text","").strip()
                            r=_rect(span.get("bbox",()))
                            if not txt or r is None: continue
                            size=span.get("size",0)
                            if not expanded.contains(r):
                                add(v,n,"text_outside_crop","Extracted text extends beyond the visible page",r)
                            if 0<size<minimum_font:
                                add(v,n,"small_text",f"Text size {size:.2f} pt below {minimum_font:g} pt review threshold",r)
                            if abs(direction[0]-1)<.01 and abs(direction[1])<.01:
                                spans.append((r,txt))
                # Check overlapping horizontal spans with a sweep. Adjacent
                # font fragments and modest bounding-box intersections are ignored.
                spans.sort(key=lambda item:item[0].y0)
                active=[]; reported=0
                for r,txt in spans:
                    active=[(q,t) for q,t in active if q.y1>r.y0]
                    for q,t in active:
                        inter=r&q
                        if inter.is_empty: continue
                        smaller=min(r.get_area(),q.get_area())
                        if smaller and inter.get_area()/smaller>=.45 and abs(r.x0-q.x0)<max(r.width,q.width):
                            if reported<max_overlap_pairs:
                                add(v,n,"possible_text_overlap","Substantial intersection between two text span boxes",inter)
                            reported+=1
                    active.append((r,txt))
                if reported>max_overlap_pairs:
                    add(v,n,"overlap_limit",f"{reported} candidate overlaps; only first {max_overlap_pairs} listed")
                # A low-resolution raster check sees graphics and images as well
                # as text. A white raster is only a blank-page candidate.
                pix=page.get_pixmap(matrix=fitz.Matrix(.35,.35),colorspace=fitz.csGRAY,alpha=False)
                samples=pix.samples
                ink=sum(x<245 for x in samples)/max(1,len(samples))
                if ink<.0001 and (v,n) not in exempt:
                    add(v,n,"possible_blank_page","Near-white page raster; confirm intentional blank")
                pages.append(dict(volume=v,page=n,width=page.rect.width,height=page.rect.height,
                                  rotation=page.rotation,orientation="landscape" if page.rect.width>page.rect.height else "portrait",
                                  ink_fraction=round(ink,6),horizontal_text_spans=len(spans),
                                  image_count=len(page.get_image_info()),overlap_candidates=reported))
    return dict(schema="studio.visual-audit.v1",pages=pages,findings=findings,
                counts=dict(Counter(f["code"] for f in findings)),
                limitations=["Geometry and low-resolution raster heuristics require review.",
                             "Does not prove readability, table-cell integrity or signature authenticity.",
                             "Font metrics, deliberate overlays and rotated text can affect results."])

def compare_regions(sources,volumes,mappings,*,resolution=144):
    """Compare explicitly mapped original and rendered regions by raster samples.
    Mappings include document_id, source_sha256, source_page, volume,
    rendered_page, source_bbox, rendered_bbox. Both boxes use displayed page
    coordinates. Only unrotated pages are supported in this first increment.
    Exact raster equality at fixed output dimensions is a strong retention
    signal, not authenticity. Any mismatch requires review.
    """
    import fitz
    if not 36<=resolution<=300: raise ValueError("resolution outside supported range")
    docs={}; rendered={}; rows=[]
    try:
        for v,raw in enumerate(volumes,1): rendered[v]=fitz.open(stream=raw,filetype="pdf")
        for m in mappings:
            state="review"; detail=""
            try:
                raw=sources[m["document_id"]]
                if hashlib.sha256(raw).hexdigest()!=m["source_sha256"]:
                    raise ValueError("Source hash mismatch")
                did=m["document_id"]
                if did not in docs: docs[did]=fitz.open(stream=raw,filetype="pdf")
                src=docs[did]; dst=rendered[m["volume"]]
                s,d=m["source_page"],m["rendered_page"]
                if not 1<=s<=len(src) or not 1<=d<=len(dst): raise ValueError("Invalid physical page")
                a,b=src[s-1],dst[d-1]
                if a.rotation or b.rotation: raise ValueError("Rotated page comparison requires review")
                ra,rb=_rect(m["source_bbox"]),_rect(m["rendered_bbox"])
                if ra is None or rb is None or not a.rect.contains(ra) or not b.rect.contains(rb):
                    raise ValueError("Invalid comparison region")
                if abs(ra.width/ra.height-rb.width/rb.height)>.01:
                    raise ValueError("Region aspect ratios differ")
                width=max(1,round(ra.width*resolution/72)); height=max(1,round(ra.height*resolution/72))
                if width*height>10_000_000: raise ValueError("Comparison region exceeds raster budget")
                pa=a.get_pixmap(matrix=fitz.Matrix(width/ra.width,height/ra.height),clip=ra,colorspace=fitz.csRGB,alpha=False)
                pb=b.get_pixmap(matrix=fitz.Matrix(width/rb.width,height/rb.height),clip=rb,colorspace=fitz.csRGB,alpha=False)
                if pa.width==pb.width and pa.height==pb.height and pa.samples==pb.samples:
                    state="raster_match"; detail="Exact raster samples match at requested resolution"
                else:
                    detail="Raster samples differ; inspect for scaling, antialiasing, cropping or missing graphics"
            except (KeyError,ValueError,TypeError,ZeroDivisionError) as exc:
                state="invalid"; detail=str(exc)
            rows.append(dict(m,state=state,detail=detail))
    finally:
        for doc in list(docs.values())+list(rendered.values()): doc.close()
    return dict(schema="studio.visual-evidence.v1",rows=rows,counts=dict(Counter(x["state"] for x in rows)),
                limitation="Exact raster comparison is not identity, legal authenticity or semantic verification.")
