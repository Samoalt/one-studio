"""Evidence-supported indicative score ranges, not predictions of award."""
from decimal import Decimal
from .examiner import number

def assess(criteria, observations, threshold):
    """Criteria: id,weight,source. Observations: criterion ID -> status,
    lower,upper,evidence (explicit independently adjudicated scoring bounds).
    Unknown criteria contribute 0..weight, never automatically full points."""
    rows=[]; seen=set(); lower=upper=weight=Decimal(0)
    for c in criteria:
        k=c["id"]; w=number(c["weight"])
        if k in seen or w is None or w<=0 or not c.get("source"):
            raise ValueError("Invalid or duplicate published criterion")
        seen.add(k); weight+=w
        o=observations.get(k,{})
        state=o.get("status","unknown")
        if state=="adjudicated":
            lo,hi=number(o.get("lower")),number(o.get("upper"))
            if lo is None or hi is None or not 0<=lo<=hi<=w or not o.get("evidence"):
                raise ValueError("Invalid evidence-supported scoring bounds: "+k)
        else:
            lo,hi=Decimal(0),w
            state="unknown"
        lower+=lo; upper+=hi
        rows.append(dict(id=k,weight=str(w),lower=str(lo),upper=str(hi),status=state,source=c["source"],evidence=o.get("evidence",[]) if state=="adjudicated" else []))
    t=number(threshold)
    if not rows or t is None or not 0<=t<=weight or set(observations)-seen: raise ValueError("Invalid evaluation scope")
    return dict(schema="studio.indicative-evaluation.v1",rows=rows,total_weight=str(weight),lower=str(lower),upper=str(upper),
                threshold=str(t),threshold_assessment="supported_lower_bound_meets" if lower>=t else "upper_bound_below" if upper<t else "undetermined",
                limitation="Independent human-adjudicated bounds only; mandatory compliance and award are separate.")
