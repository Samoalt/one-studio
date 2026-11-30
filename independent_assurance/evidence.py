"""Compare original evidence pages with the actual compiled document.
Explicit mapping is required; no guessing source identity from names.
Text retention is not authentication or visual equivalence.
"""
from collections import Counter
import hashlib
import re
import unicodedata

def tokens(text):
    return Counter(re.findall(r"\w+",unicodedata.normalize("NFKC",text).casefold()))

def verify(sources, volumes, mappings):
    """sources: document_id -> PDF bytes; volumes: ordered PDF bytes.
    mappings: [{document_id, source_sha256, source_page, volume, rendered_page}].
    Every original source page must be enumerated by the caller.
    """
    import fitz
    findings=[]; rows=[]; docs={}; rendered={}; seen=set()
    try:
        for i,raw in enumerate(volumes,1):
            rendered[i]=fitz.open(stream=raw,filetype="pdf")
        for m in mappings:
            did=m["document_id"]; sp=m["source_page"]; vn=m["volume"]; rp=m["rendered_page"]
            identity=(did,sp,vn,rp)
            if identity in seen:
                findings.append(dict(code="duplicate_evidence_mapping",severity="review",mapping=m))
                continue
            seen.add(identity)
            raw=sources.get(did)
            if raw is None:
                state="source_unavailable"
            elif not m.get("source_sha256") or hashlib.sha256(raw).hexdigest()!=m["source_sha256"]:
                state="source_hash_unverified"
            else:
                try:
                    if did not in docs: docs[did]=fitz.open(stream=raw,filetype="pdf")
                    if not 1<=sp<=len(docs[did]) or vn not in rendered or not 1<=rp<=len(rendered[vn]):
                        state="invalid_page_mapping"
                    else:
                        original=tokens(docs[did][sp-1].get_text())
                        actual=tokens(rendered[vn][rp-1].get_text())
                        missing=original-actual
                        if not original: state="image_only_unverified"
                        elif missing: state="source_text_loss"
                        else: state="source_text_retained"
                except Exception:
                    state="unreadable_source"
            row=dict(m,state=state)
            if state=="source_text_loss": row["missing_tokens"]=dict(missing.most_common(20))
            rows.append(row)
            if state!="source_text_retained":
                findings.append(dict(code=state,severity="review" if state in ("image_only_unverified","source_unavailable") else "blocking",mapping=m))
    finally:
        for d in list(docs.values())+list(rendered.values()): d.close()
    return dict(schema="studio.evidence-audit.v1",rows=rows,findings=findings,
                counts={k:sum(r["state"]==k for r in rows) for k in sorted({r["state"] for r in rows})},
                limitation="Text multiset retention only; images, stamps, authenticity and order are not certified.")
