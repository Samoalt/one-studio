"""B04: observed operational metrics. Never infer missing telemetry as zero."""
from decimal import Decimal
from datetime import datetime
from collections import defaultdict
from .examiner import number

def measure(events):
    """Events: unique id, run_id, stage, start/end ISO timestamps with offsets,
    mode (deterministic/mocked_ai/live_ai), status, optional AI cost and currency.
    Cost represents actual attributable spend, not a model price estimate."""
    seen=set(); runs=defaultdict(list); findings=[]
    for e in events:
        k=e["id"]
        if k in seen: raise ValueError("Duplicate event ID")
        seen.add(k)
        start=datetime.fromisoformat(e["start"]); end=datetime.fromisoformat(e["end"])
        if start.tzinfo is None or end.tzinfo is None or end<start: raise ValueError("Invalid event timestamps")
        if e["mode"] not in ("deterministic","mocked_ai","live_ai") or e["status"] not in ("completed","failed","cancelled"):
            raise ValueError("Invalid event mode/status")
        cost=number(e.get("cost"))
        if cost is not None and (cost<0 or not e.get("currency")): raise ValueError("Invalid cost")
        if e["mode"]!="live_ai" and cost not in (None,0): raise ValueError("Non-live event has AI cost")
        if e["mode"]=="live_ai" and cost is None: findings.append(dict(run_id=e["run_id"],event_id=k,code="cost_unobserved"))
        runs[e["run_id"]].append((e,start,end,cost))
    out=[]
    for rid,items in runs.items():
        totals=defaultdict(lambda:Decimal(0)); stages=defaultdict(float)
        unknown=0
        for e,s,t,c in items:
            stages[e["stage"]]+=(t-s).total_seconds()
            if e["mode"]=="live_ai":
                if c is None: unknown+=1
                else: totals[e["currency"]]+=c
        out.append(dict(run_id=rid,wall_seconds=(max(t for e,s,t,c in items)-min(s for e,s,t,c in items)).total_seconds(),
            stage_seconds=dict(stages),observed_cost={k:str(v) for k,v in totals.items()},missing_cost_events=unknown,
            failed_events=sum(e["status"]=="failed" for e,s,t,c in items),cancelled_events=sum(e["status"]=="cancelled" for e,s,t,c in items),
            live_ai_events=sum(e["mode"]=="live_ai" for e,s,t,c in items),mocked_ai_events=sum(e["mode"]=="mocked_ai" for e,s,t,c in items)))
    return dict(schema="studio.operational-metrics.v1",runs=out,findings=findings,
                limitation="Only supplied events measured; stage durations may overlap; wall span is not active processing time. Unknown spend is not zero.")

def compare_runs(previous,current):
    """Comparison assumes same benchmark inputs and declared processing mode."""
    def identity(r): return tuple(r.get(k) for k in ("benchmark_id","input_sha256","mode"))
    if any(x is None or x=="" for x in identity(previous)) or identity(previous)!=identity(current):
        raise ValueError("Comparable benchmark identity and mode required")
    a,b=previous["metrics"],current["metrics"]
    comparable_cost=not a["missing_cost_events"] and not b["missing_cost_events"] and set(a["observed_cost"])==set(b["observed_cost"])
    return dict(wall_seconds_delta=b["wall_seconds"]-a["wall_seconds"],
                cost_delta={k:str(Decimal(b["observed_cost"][k])-Decimal(a["observed_cost"][k])) for k in a["observed_cost"]} if comparable_cost else None,
                cost_comparable=comparable_cost,limitation="Observed telemetry only; same input identity does not establish equivalent output quality.")
