"""B03: local read-only product inspector. Trusted local operator only."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from .bridge import run_package, load_package
from . import examiner, evaluation

def inspect_package(raw, inputs=None):
    inputs=inputs or {}
    m,volumes=load_package(raw)
    digest=hashlib.sha256(raw).hexdigest()
    if inputs and inputs.get("package_sha256")!=digest:
        raise ValueError("Independent input package hash mismatch")
    kwargs={k:inputs[k] for k in ("expectations","field_expectations","discovery_input") if k in inputs}
    report=run_package(raw,**kwargs)
    report["schema"]="studio.product-inspector.v1"
    report["identity"]={k:m.get(k) for k in ("job_id","company_id","tender_id","examiner_fingerprint")}
    report["identity"]["job_id"]=report["job_id"]
    report["volumes"]=[dict(name=x["name"],pages=x["pages"],sha256=x["sha256"]) for x in m["draft_volumes"]]
    for name,fn in (("commercial",lambda x:examiner.commercial(**x)),
                    ("financial",lambda x:examiner.financial(x)),
                    ("evaluation",lambda x:evaluation.assess(**x))):
        if name not in inputs:
            report["stages"][name]={"state":"not_run","reason":"Independent typed inputs not provided"}
            continue
        try:
            result=fn(inputs[name])
            report["stages"][name]={"state":"completed","result":result}
            report["findings"].extend(dict(f,stage=name) for f in result.get("findings",[]))
        except Exception as exc:
            report["stages"][name]={"state":"error","error":str(exc)}
            report["findings"].append(dict(stage=name,code="stage_error",severity="blocking",detail=str(exc)))
    report["summary"]={"stages_completed":sum(s["state"]=="completed" for s in report["stages"].values()),
        "stages_not_run":[k for k,s in report["stages"].items() if s["state"]=="not_run"],
        "stages_failed":[k for k,s in report["stages"].items() if s["state"]=="error"],
        "blocking_findings":sum(f.get("severity")=="blocking" for f in report["findings"]),
        "review_findings":sum(f.get("severity")=="review" for f in report["findings"]),
        "submission_certified":False}
    return report

def compare(previous,current):
    if previous.get("schema")!="studio.product-inspector.v1" or current.get("schema")!="studio.product-inspector.v1":
        raise ValueError("Inspector report schema mismatch")
    # Job identifiers are local to a deployment. Caller must also confirm
    # that both reports originate from the same workspace and installation.
    a,b=previous.get("job_id"),current.get("job_id")
    if a is None or a!=b: raise ValueError("Reports must refer to the same known job")
    for k in ("company_id","tender_id"):
        x,y=previous.get("identity",{}).get(k),current.get("identity",{}).get(k)
        if x!=y: raise ValueError("Report identity mismatch: "+k)
    def coverage(r):
        s=r["stages"].get("assembly",{})
        if s.get("state")!="completed": return None
        return s["result"].get("counts",{})
    x,y=coverage(previous),coverage(current)
    deltas=[] if x is None or y is None else [dict(status=k,previous=x.get(k,0),current=y.get(k,0),delta=y.get(k,0)-x.get(k,0)) for k in sorted(set(x)|set(y))]
    def counts(r,stage):
        return Counter((f.get("code"),f.get("severity")) for f in r["findings"] if f.get("stage")==stage)
    findings=[]; incomparable=[]
    for k in sorted(set(previous["stages"])|set(current["stages"])):
        if any(r["stages"].get(k,{}).get("state")!="completed" for r in (previous,current)):
            incomparable.append(k); continue
        p,q=counts(previous,k),counts(current,k)
        for code,severity in sorted(set(p)|set(q),key=str):
            findings.append(dict(stage=k,code=code,severity=severity,previous=p[code,severity],current=q[code,severity],delta=q[code,severity]-p[code,severity]))
    return dict(schema="studio.inspector-comparison.v1",job_id=a,identical_package=previous["package_sha256"]==current["package_sha256"],
                coverage=deltas,findings=findings,incomparable_stages=incomparable,
                limitation="Aggregate counts only; a reduction is not proof of resolution. Scope and input changes require review. Confirm same installation.")

def main():
    p=argparse.ArgumentParser(); p.add_argument("package",nargs="?"); p.add_argument("--inputs"); p.add_argument("--previous"); p.add_argument("--output"); p.add_argument("--serve",action="store_true"); p.add_argument("--port",type=int,default=8097)
    a=p.parse_args()
    if a.serve:
        from .inspector_web import serve
        serve(a.port); return
    if not a.package or not a.output: p.error("package and --output required")
    r=inspect_package(Path(a.package).read_bytes(),json.loads(Path(a.inputs).read_text()) if a.inputs else None)
    if a.previous: r["comparison"]=compare(json.loads(Path(a.previous).read_text()),r)
    Path(a.output).write_text(json.dumps(r,indent=2,ensure_ascii=False),encoding="utf-8")
if __name__=="__main__": main()
