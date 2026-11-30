"""A08–A09: read-only adapter for Studio 1.11 draft.zip.

Pinned contract inspected at integration commit 38a59e7. No ORM, DB,
live API, or writes to Studio. All optional independent inputs must come
from the same authorised job snapshot; caller owns that authorisation.
"""
from io import BytesIO
from pathlib import PurePosixPath
import hashlib
import json
import zipfile
from . import audit, evidence, fields, visual, discovery

SCHEMA="studio.independent-convergence.v1"
MAX_PACKAGE_BYTES=512*1024*1024
MAX_ENTRIES=5000

def _read_json(z,name):
    return json.loads(z.read(name).decode("utf-8"))

def load_package(raw):
    """Read declared draft PDFs only; never extract a ZIP to the filesystem."""
    if len(raw)>MAX_PACKAGE_BYTES: raise ValueError("Compressed package exceeds budget")
    with zipfile.ZipFile(BytesIO(raw)) as z:
        entries=z.infolist()
        names=[x.filename for x in entries]
        if len(names)!=len(set(names)): raise ValueError("Duplicate ZIP members")
        if len(entries)>MAX_ENTRIES or sum(x.file_size for x in entries)>MAX_PACKAGE_BYTES:
            raise ValueError("Uncompressed package exceeds budget")
        if any(PurePosixPath(n).is_absolute() or ".." in PurePosixPath(n).parts or "\\" in n for n in names):
            raise ValueError("Unsafe package member name")
        m=_read_json(z,"review/manifest.json")
        if m.get("schema")!="studio.submission.v1": raise ValueError("Unsupported submission schema")
        pm=m.get("production_manifest")
        if not isinstance(pm,dict) or pm.get("schema")!="studio.production-plan.v1":
            raise ValueError("Unsupported production manifest")
        if not isinstance(m.get("draft_pages"),list) or not isinstance(pm.get("outputs"),dict) or not isinstance(pm.get("artifacts"),list):
            raise ValueError("Missing production contract")
        declared=m.get("draft_volumes") or []
        if not declared: raise ValueError("No declared draft volumes")
        volumes=[]; expected=set()
        for row in declared:
            name=row["name"]
            if PurePosixPath(name).name!=name or not name.endswith(".pdf") or "\\" in name:
                raise ValueError("Invalid volume name")
            path="draft/"+name
            if path in expected: raise ValueError("Duplicate volume declaration")
            expected.add(path)
            if not row.get("sha256") or not isinstance(row.get("pages"),int) or row["pages"]<1:
                raise ValueError("Volume hash and page count required")
            volumes.append(z.read(path))
        extras={n for n in names if n.startswith("draft/") and n.lower().endswith(".pdf")}-expected
        if extras: raise ValueError("Undeclared draft PDFs: "+", ".join(sorted(extras)))
        if "review/production-manifest.json" in names and _read_json(z,"review/production-manifest.json")!=pm:
            raise ValueError("Embedded and separate production manifests disagree")
        return m,volumes

def evidence_mappings(manifest):
    """Use the Composer's explicit ordered source.pages list, never guess
    from filenames or from output_pages (which is requirement coverage).
    """
    mapped=[]; issues=[]; seen=set()
    for row in manifest["draft_pages"]:
        src=row.get("source") or {}
        if src.get("placeholder"): continue
        if src.get("document_id") is None: continue
        pages=src.get("pages")
        if not isinstance(pages,list) or not pages:
            # Form source.document_id is the tender, not an evidence attachment.
            if row.get("key","").startswith("evidence-") or row.get("key")=="security":
                issues.append(dict(code="source_pages_unspecified",severity="review",artifact=row.get("key")))
            continue
        if not row.get("key","").startswith("evidence-"):
            continue
        first,last=row.get("page_from"),row.get("page_to")
        if not isinstance(first,int) or not isinstance(last,int) or len(pages)!=last-first+1 or any(not isinstance(p,int) or p<1 for p in pages):
            issues.append(dict(code="invalid_evidence_mapping",severity="blocking",artifact=row.get("key")))
            continue
        for i,p in enumerate(pages):
            k=(src["document_id"],p)
            if k in seen:
                issues.append(dict(code="duplicate_source_page",severity="review",artifact=row["key"],document_id=k[0],source_page=p))
            seen.add(k)
            mapped.append(dict(document_id=src["document_id"],source_sha256=src.get("sha256"),source_page=p,
                               volume=row["volume"],rendered_page=first+i,artifact_key=row["key"]))
    # Explicit expected ranges from examiner evidence register. These are
    # selected originals, not an independent statement of tender requirements.
    for e in manifest.get("evidence") or []:
        if e.get("missing") or e.get("draft_only") or e.get("document_id") is None: continue
        pp=e.get("pages")
        if isinstance(pp,list) and len(pp)==2 and all(isinstance(p,int) for p in pp):
            for p in range(pp[0],pp[1]+1):
                if (e["document_id"],p) not in seen:
                    issues.append(dict(code="selected_source_page_not_mapped",severity="blocking",document_id=e["document_id"],source_page=p,requirement_key=e.get("requirement_key")))
    return mapped,issues

def run_package(raw, *, sources=None, expectations=None, field_expectations=None, discovery_input=None,
                raster_mappings=None, visual_check=True):
    m,volumes=load_package(raw)
    report=dict(schema=SCHEMA,job_id=m["production_manifest"].get("job_id"),
                fingerprint=m.get("examiner_fingerprint"),package_sha256=hashlib.sha256(raw).hexdigest(),
                stages={},limitations=["Independent inputs must be tied to the same authorised snapshot.",
                "No result from this report constitutes submission or execution authorisation."])
    stages=report["stages"]
    def run_stage(name,fn):
        try:
            stages[name]={"state":"completed","result":fn()}
        except Exception as exc:
            stages[name]={"state":"error","error":str(exc)}
    def skip(name,why):
        stages[name]={"state":"not_run","reason":why}
    run_stage("assembly",lambda:audit.audit(volumes,m,expectations or []))
    maps,issues=evidence_mappings(m)
    stages["evidence_mapping"]={"state":"completed","result":{"mappings":maps,"findings":issues}}
    if sources is None: skip("source_text","Original source bytes not supplied")
    elif not maps: skip("source_text","No explicit source-page mappings")
    else: run_stage("source_text",lambda:evidence.verify(sources,volumes,maps))
    if field_expectations: run_stage("field_values",lambda:fields.verify(volumes,field_expectations))
    else: skip("field_values","Independent field regions and expected values not supplied")
    if discovery_input is not None: run_stage("utilisation",lambda:discovery.discover(**discovery_input))
    else: skip("utilisation","Typed Company Master/field/answer snapshot not supplied")
    if visual_check: run_stage("visual",lambda:visual.inspect(volumes))
    else: skip("visual","Disabled explicitly")
    if sources is not None and raster_mappings: run_stage("source_raster",lambda:visual.compare_regions(sources,volumes,raster_mappings))
    else: skip("source_raster","Source bytes and independent raster regions required")
    findings=[]
    for name,stage in stages.items():
        if stage["state"]=="error":
            findings.append(dict(stage=name,code="stage_error",severity="blocking",detail=stage["error"]))
        result=stage.get("result") or {}
        for f in result.get("findings",[]):
            findings.append(dict(f,stage=name))
        if name=="field_values":
            for row in result.get("results",[]):
                if row["state"]!="passed":
                    findings.append(dict(stage=name,code="field_"+row["state"],severity="review" if row["state"]=="review" else "blocking",field_id=row["id"],detail=row["detail"]))
        if name=="utilisation":
            for row in result.get("rows",[]):
                if row["status"] in ("available_not_used","conflicting_candidates","answer_value_mismatch","answer_provenance_missing_or_wrong","unsupported_answer"):
                    findings.append(dict(stage=name,code=row["status"],severity="review",field_id=row["field_id"]))
        if name=="source_raster":
            for row in result.get("rows",[]):
                if row["state"]!="raster_match":
                    findings.append(dict(stage=name,code="raster_"+row["state"],severity="review",detail=row["detail"]))
    report["findings"]=findings
    report["summary"]={"stages_completed":sum(x["state"]=="completed" for x in stages.values()),
                       "stages_not_run":[k for k,x in stages.items() if x["state"]=="not_run"],
                       "stages_failed":[k for k,x in stages.items() if x["state"]=="error"],
                       "blocking_findings":sum(x.get("severity")=="blocking" for x in findings),
                       "review_findings":sum(x.get("severity")=="review" for x in findings),
                       "submission_certified":False}
    return report

def main():
    import argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description="Read-only audit of Studio draft.zip")
    p.add_argument("package"); p.add_argument("--output",required=True)
    p.add_argument("--inputs",help="Optional authorised JSON inputs and relative source PDF paths")
    p.add_argument("--no-visual",action="store_true")
    a=p.parse_args()
    kwargs={}
    if a.inputs:
        path=Path(a.inputs)
        data=json.loads(path.read_text(encoding="utf-8"))
        for k in ("expectations","field_expectations","discovery_input","raster_mappings"):
            if k in data: kwargs[k]=data[k]
        if "sources" in data:
            # JSON list preserves integer document IDs as values.
            kwargs["sources"]={row["document_id"]:(path.parent/row["path"]).read_bytes() for row in data["sources"]}
    result=run_package(Path(a.package).read_bytes(),visual_check=not a.no_visual,**kwargs)
    Path(a.output).write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    raise SystemExit(1 if result["summary"]["blocking_findings"] else 0)

if __name__=="__main__": main()
