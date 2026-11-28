"""Build 4: deterministic execution model. No AI arithmetic or master mutations."""
from datetime import date, timedelta
from math import ceil, isfinite
from collections import defaultdict
import hashlib
import json

def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

def number(value, label, minimum=0):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: number required")
    if not isfinite(n) or n < minimum:
        raise ValueError(f"{label}: invalid number")
    return n

def plan(model, context):
    findings = []
    def issue(code, message, severity="blocking"):
        findings.append(dict(code=code, message=message, severity=severity))
    activities = model.get("activities", [])
    if not isinstance(activities, list) or len(activities)>2000:
        raise ValueError("Invalid activity list")
    by_id = {}
    durations = {}
    lines = {str(x["id"]): x for x in context.get("boq", [])}
    resources = {str(x["id"]): x for x in context.get("resources", [])}
    coverage = defaultdict(int)
    for a in activities:
        key = str(a["id"])
        if not key or key in by_id:
            raise ValueError("Duplicate or empty activity ID")
        by_id[key] = a
        refs = [str(x) for x in a.get("boq_ids", [])]
        for ref in refs:
            if ref not in lines:
                issue("unknown_boq", f"{key}: unknown BoQ item {ref}")
            else:
                coverage[ref] += 1
        if not refs and not a.get("basis"):
            issue("basis", f"{key}: no BoQ or scope basis")
        if not a.get("methodology", "").strip():
            issue("methodology", f"{key}: methodology missing")
        if not a.get("assumption_confirmed"):
            issue("assumption", f"{key}: confirm duration and resource assumptions", "confirmation")
        if a.get("duration_days") is not None:
            d = number(a["duration_days"], "Duration", 1)
            durations[key] = ceil(d)
        else:
            if len(refs)!=1 or refs[0] not in lines:
                raise ValueError(f"{key}: productivity duration requires one valid BoQ item")
            qty = number(lines[refs[0]].get("qty"), "BoQ quantity")
            rate = number(a.get("productivity"), "Daily output", 0.000001)
            util = number(a.get("utilisation", 1), "Utilisation", 0.000001)
            if util>1:
                raise ValueError("Utilisation must be <= 1")
            durations[key] = max(1, ceil(qty/(rate*util)))
        if durations[key]>3650:
            raise ValueError("Activity exceeds 3650 working days")
    for ref in lines:
        if coverage[ref]==0:
            issue("uncovered_boq", f"BoQ item {ref} not mapped")
        elif coverage[ref]>1:
            issue("duplicate_boq", f"BoQ item {ref} mapped more than once")
    if not lines:
        issue("missing_boq", "No priced BoQ available")
    if not context.get("approved_qs"):
        issue("qs_unapproved", "Current QS run is not approved", "confirmation")
    if not activities:
        issue("empty", "No activities planned")
    if not context.get("requirements"):
        issue("requirements", "Technical requirements not identified", "confirmation")
    dependencies = {}
    successors = defaultdict(list)
    for key,a in by_id.items():
        deps = list(dict.fromkeys(str(x) for x in a.get("predecessors", [])))
        if any(x not in by_id or x==key for x in deps):
            raise ValueError(f"{key}: invalid predecessor")
        dependencies[key]=deps
        for p in deps:
            successors[p].append(key)
    indegree = {k:len(v) for k,v in dependencies.items()}
    queue = [k for k in by_id if not indegree[k]]
    order=[]
    es, ef = {}, {}
    for k in queue:
        order.append(k)
        es[k]=max((ef[p] for p in dependencies[k]), default=0)
        ef[k]=es[k]+durations[k]
        for child in successors[k]:
            indegree[child]-=1
            if not indegree[child]:
                queue.append(child)
    if len(order)!=len(by_id):
        raise ValueError("Circular activity dependencies")
    finish=max(ef.values(), default=0)
    if finish>3650:
        raise ValueError("Programme exceeds 3650 working days")
    ls,lf={},{}
    for k in reversed(order):
        lf[k]=min((ls[c] for c in successors[k]),default=finish)
        ls[k]=lf[k]-durations[k]
    deadline=model.get("deadline_workdays")
    if deadline is None:
        issue("deadline", "Confirm contractual deadline", "confirmation")
    elif finish>number(deadline,"Deadline",1):
        issue("deadline", f"Programme exceeds deadline by {finish-float(deadline):g} working days")
    start=date.fromisoformat(model.get("start_date") or date.today().isoformat())
    weekdays=model.get("weekdays",[0,1,2,3,4])
    if not weekdays or any(x not in range(7) for x in weekdays):
        raise ValueError("Invalid working calendar")
    if not model.get("start_date"):
        issue("start_date","Confirm project commencement date","confirmation")
    holidays={date.fromisoformat(x) for x in model.get("holidays",[])}
    calendar=[]
    day=start
    while len(calendar)<finish:
        if day.weekday() in weekdays and day not in holidays:
            calendar.append(day.isoformat())
        day+=timedelta(days=1)
    usage=defaultdict(list)
    schedule=[]
    for k in order:
        a=by_id[k]
        for allocation in a.get("allocations",[]):
            rid=str(allocation["resource_id"])
            qty=number(allocation.get("quantity"),"Resource quantity",0.000001)
            if rid not in resources:
                issue("resource_unverified",f"{k}: proposed or unknown resource {rid}","confirmation")
            usage[rid].append((es[k],ef[k],qty,k))
        if not a.get("allocations"):
            issue("resource_missing",f"{k}: no resources allocated","confirmation")
        schedule.append(dict(id=k,title=a.get("title",k),start=calendar[es[k]],finish=calendar[ef[k]-1],
            early_start=es[k],early_finish=ef[k],duration=durations[k],float=ls[k]-es[k],critical=ls[k]==es[k]))
    for rid,allocs in usage.items():
        resource=resources.get(rid,{})
        cap=resource.get("capacity")
        if cap is None:
            issue("capacity",f"{rid}: available capacity not verified","confirmation")
            continue
        events=defaultdict(float)
        for a,b,q,k in allocs:
            events[a]+=q
            events[b]-=q
        load=0
        for t,delta in sorted(events.items()):
            load+=delta
            if load>number(cap,"Resource capacity"):
                issue("resource_conflict",f"{rid}: demand {load:g} exceeds capacity {cap} at working day {t+1}")
                break
    covered_requirements={str(r) for a in activities for r in a.get("requirement_ids",[])}
    for req in context.get("requirements",[]):
        if str(req["id"]) not in covered_requirements:
            issue("requirement_gap",f"Requirement {req['id']} not mapped","confirmation")
    return dict(schedule=schedule,working_days=finish,findings=findings,
        coverage=dict(mapped=sum(1 for k in lines if coverage[k]),total=len(lines)),
        status="review_required" if findings else "calculated",source_fingerprint=fingerprint(context))

def seed(context):
    return {"activities":[{"id":f"WP-{i+1:04d}","title":x.get("description") or str(x["id"]),
        "boq_ids":[str(x["id"])],"predecessors":[],"duration_days":1,"assumption_confirmed":False,
        "methodology":"","allocations":[],"requirement_ids":[]} for i,x in enumerate(context.get("boq",[]))],
        "weekdays":[0,1,2,3,4],"deadline_workdays":None}
