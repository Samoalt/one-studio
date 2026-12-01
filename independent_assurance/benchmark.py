"""A06: independent synthetic acceptance oracle.

Expected scenarios are fixed independently of the application. An observation is
an adapter-produced report of actual rendered artifacts and verified field values,
not the production plan. This runner cannot authenticate observations.
"""
import json
from pathlib import Path
from collections import Counter
from decimal import Decimal, InvalidOperation

def scenarios():
    return json.loads((Path(__file__).parent/"fixtures"/"scenarios.json").read_text(encoding="utf-8"))["cases"]

def equal(expected, actual):
    if isinstance(expected,bool):
        return isinstance(actual,bool) and actual==expected
    if isinstance(expected,(int,float)):
        if isinstance(actual,bool) or actual is None: return False
        try: return Decimal(str(actual).replace(",",""))==Decimal(str(expected))
        except InvalidOperation: return False
    return isinstance(actual,type(expected)) and actual==expected

def evaluate(case, observed):
    if observed.get("case_id")!=case["id"]:
        raise ValueError("Observation case ID mismatch")
    if observed.get("schema")!="studio.benchmark-observation.v1":
        raise ValueError("Unsupported observation schema")
    checks=[]
    def check(category,key,ok,detail):
        checks.append(dict(category=category,key=key,passed=bool(ok),detail=detail))
    # A plan or placeholder does not count as an observed rendered artifact.
    artifacts=observed.get("artifacts",[])
    by_key={}
    for a in artifacts:
        by_key.setdefault(a["key"],[]).append(a)
    def rendered(a):
        return a.get("rendered") is True and a.get("placeholder") is False and bool(a.get("physical_pages"))
    for k in case["required"]:
        found=[a for a in by_key.get(k,[]) if rendered(a)]
        check("production",k,len(found)==1,"Exactly one rendered non-placeholder artifact required")
    for k in case["forbidden"]:
        check("applicability",k,not any(rendered(a) for a in by_key.get(k,[])),"Inapplicable/superseded artifact must not render")
    fields=observed.get("fields",{})
    for k,want in case["fields"].items():
        a=fields.get(k,{})
        ok=a.get("state")=="verified" and equal(want,a.get("value")) and bool(a.get("location"))
        check("field",k,ok,"Expected value independently verified in its rendered field")
    for k in case["withheld"]:
        a=fields.get(k,{})
        check("withholding",k,a.get("state")=="withheld" and a.get("value") in (None,"") and a.get("blank_verified") is True,
              "Explicitly withheld and independently verified blank")
    deps=set(observed.get("dependencies",[]))
    for k in case["dependencies"]:
        check("dependency",k,k in deps,"Outstanding dependency must be reported")
    evidence=observed.get("evidence",{})
    for k,pages in case["source_pages"].items():
        actual=evidence.get(k,{})
        # Page presence is separate from text/visual verification.
        check("evidence_coverage",k,set(pages).issubset(set(actual.get("mapped_source_pages",[]))),"All expected original pages mapped")
    for k in case.get("unverified",[]):
        check("evidence_assurance",k,evidence.get(k,{}).get("state")=="unverified","Image-only source must remain unverified")
    check("execution","release",observed.get("execution")==case["expected_execution"],"Expected execution disposition")
    check("draft","available",observed.get("draft_available") is True,"Useful draft preserved despite unresolved conditions")
    counts={}
    for c in checks:
        row=counts.setdefault(c["category"],dict(passed=0,total=0))
        row["total"]+=1; row["passed"]+=int(c["passed"])
    return dict(case_id=case["id"],passed=all(c["passed"] for c in checks),checks=checks,counts=counts,technical_coherence=observed.get('technical_coherence', {'state':'not_run','qualified':False}))

def run(observations, cases=None):
    cases=scenarios() if cases is None else cases
    ids=[x["case_id"] for x in observations]
    if len(ids)!=len(set(ids)): raise ValueError("Duplicate observation")
    by_id={x["case_id"]:x for x in observations}
    expected={c["id"] for c in cases}
    if set(by_id)-expected: raise ValueError("Unknown observation case")
    results=[evaluate(c,by_id[c["id"]]) if c["id"] in by_id else dict(case_id=c["id"],passed=False,not_run=True,checks=[],counts={}) for c in cases]
    return dict(schema="studio.benchmark-report.v1",cases=results,total=len(results),
                passed=sum(r["passed"] for r in results),not_run=sum(r.get("not_run",False) for r in results),
                qualified=bool(results) and all(r["passed"] for r in results),
                limitation="Synthetic expectations; observations must be independently derived from actual outputs. Not production certification.")

def main():
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--observations",required=True)
    a=p.parse_args()
    data=json.loads(Path(a.observations).read_text(encoding="utf-8"))
    report=run(data)
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if report["qualified"] else 1)

if __name__=="__main__": main()
