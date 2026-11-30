"""Independent audit of compiled PDF bytes against the production manifest and explicit expectations.

Verification of text presence is not verification of truth or signature authenticity.
All page numbers are physical, one-based, within each volume.
"""
import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation

def normal(text):
    return " ".join(unicodedata.normalize("NFKC", str(text)).casefold().split())

def _amounts(text):
    # Whole numeric tokens, not substrings of larger numbers.
    for m in re.finditer(r"(?<![\w.,])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w.,])", text):
        try:
            yield Decimal(m.group().replace(",", ""))
        except InvalidOperation:
            continue

def audit(volumes, manifest, expectations=()):
    import fitz
    production=manifest.get("production_manifest",manifest)
    outputs=production.get("outputs",{})
    artifacts=production.get("artifacts",[])
    mapping=manifest.get("draft_pages",[])
    documents={}
    findings=[]
    def finding(code,severity,detail,**extra):
        findings.append(dict(code=code,severity=severity,detail=detail,**extra))
    for i, raw in enumerate(volumes,1):
        try:
            with fitz.open(stream=raw,filetype="pdf") as doc:
                documents[i]=[p.get_text() for p in doc]
        except Exception as exc:
            finding("unreadable_pdf","blocking",str(exc),volume=i)
    for i, row in enumerate(manifest.get("draft_volumes",[]),1):
        if i>len(volumes):
            finding("missing_volume","blocking","Declared volume absent",volume=i)
        elif row.get("sha256") and hashlib.sha256(volumes[i-1]).hexdigest()!=row["sha256"]:
            finding("volume_hash","blocking","Actual volume differs from manifest",volume=i)
        if i in documents and row.get("pages") is not None and len(documents[i])!=row["pages"]:
            finding("volume_pages","blocking","Actual page count differs",volume=i)
    ranges={}; occupied=set()
    for row in mapping:
        key=row.get("key"); vol=row.get("volume"); first=row.get("page_from"); last=row.get("page_to")
        if key in ranges:
            finding("duplicate_artifact","blocking","Artifact mapped more than once",artifact=key)
            continue
        if vol not in documents or not isinstance(first,int) or not isinstance(last,int) or not 1<=first<=last<=len(documents[vol]):
            finding("invalid_range","blocking","Invalid artifact page range",artifact=key)
            continue
        coords={(vol,p) for p in range(first,last+1)}
        if coords & occupied:
            finding("overlapping_pages","blocking","Artifact overlaps another mapping",artifact=key)
        occupied.update(coords)
        ranges[key]=(vol,first,last)
    coverage=[]
    by_output={}
    for a in artifacts:
        for oid in a.get("output_ids",[]):
            by_output.setdefault(oid,[]).append(a)
    for oid, out in outputs.items():
        linked=by_output.get(oid,[])
        placed=[a for a in linked if a.get("key") in ranges and not a.get("placeholder")]
        state=out.get("state")
        if out.get("placement") in ("editable","internal"):
            status="outside_volume"
        elif out.get("kind") in ("rule","unresolved","commitment") or (out.get("producer") and not out.get("artifact_key") and out.get("kind")=="generated"):
            status="non_document_record"
        elif placed:
            if any(not documents[v][p-1].strip() for a in placed for v,f,l in [ranges[a["key"]]] for p in range(f,l+1)):
                status="image_only_or_blank"
            elif out.get("kind")=="original" and len((out.get("source") or {}).get("pages",[]))==2:
                lo,hi=out["source"]["pages"]
                pages={p for a in placed for p in a.get("output_pages",{}).get(oid,[])}
                status="placed_text_unverified" if set(range(lo,hi+1))<=pages else "partial_source_coverage"
            else:
                status="placed_text_unverified"
        elif state in ("customer","external"): status="customer_or_external_dependency"
        elif state in ("blocked","conflicting"): status="blocked"
        elif state in ("not_applicable","out_of_scope"): status="not_applicable"
        elif linked and all(a.get("placeholder") for a in linked): status="placeholder_only"
        else: status="studio_gap"
        coverage.append(dict(output_id=oid,title=out.get("title"),status=status,artifact_keys=[a["key"] for a in placed]))
        if status in ("studio_gap","partial_source_coverage"):
            finding(status,"blocking","Planned output not fully placed",output_id=oid)
        elif status not in ("placed_text_unverified","non_document_record","not_applicable","outside_volume"):
            finding(status,"review","Output requires resolution",output_id=oid)
    checks=[]
    for exp in expectations:
        key=exp["artifact_key"]; eid=exp["id"]; mode=exp.get("mode","text")
        if key not in ranges:
            passed=False; reason="artifact not mapped"
        else:
            v,f,l=ranges[key]; pages=documents[v][f-1:l]
            text="\n".join(pages)
            if mode=="text": passed=normal(exp["value"]) in normal(text)
            elif mode=="amount": passed=Decimal(str(exp["value"])) in set(_amounts(text))
            elif mode=="absent_text": passed=normal(exp["value"]) not in normal(text)
            else: raise ValueError("Unsupported expectation: "+mode)
            if not text.strip(): passed=False
            reason="matched in mapped artifact" if passed else "expectation not established in mapped artifact"
        checks.append(dict(id=eid,artifact_key=key,passed=passed,reason=reason))
        if not passed:
            finding("expectation_failed","blocking",reason,expectation_id=eid,artifact=key)
    return dict(schema="studio.independent-audit.v1",findings=findings,coverage=coverage,checks=checks,
                counts={s:sum(x["status"]==s for x in coverage) for s in sorted({x["status"] for x in coverage})},
                no_blocking_findings=not any(f["severity"]=="blocking" for f in findings),
                limitations=["Text presence is not semantic correctness.","Mapped evidence is not authenticated.","No visual or signature certification."])
