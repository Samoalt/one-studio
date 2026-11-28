"""ONE STUDIO build 4 — Technical Proposal Studio: the deterministic engine.

Adapted from the GPT build 4 package (scheduling contract: FS/SS/FF/SF with working-day lag, early/late dates, float,
critical path, concurrent resource load, straight-line cost phasing, BoQ coverage) and changed to ONE STUDIO's rules:

  - work packages, not one activity per BoQ line: lines are grouped by bill and element as the QS engine reads them, so
    a 1,200-line bill becomes a programme a contractor and an evaluator can read; every line is still mapped once
  - automation first: findings are 'blocking' (the programme cannot be submitted as it stands), 'attention' (Studio needs
    the contractor's help: a gap or an uncertainty) or 'authorise' (assumptions and commitments the contractor
    authorises once, in one approval) — never a confirmation click per activity
  - capacity is the evidenced quantity from the Evidence Manager (logbooks, vehicle records, hire agreements); a claimed
    quantity can be planned with but is flagged; a person is one person
  - the contract period comes from the Tender Master (max_completion_period)

Nothing here calls a model. Every number is calculated.
"""
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

DOCUMENTS = {
    "methodology": "Construction methodology", "programme": "Work programme", "mobilisation": "Mobilisation and site establishment",
    "organisation": "Project organisation and key personnel", "resources": "Resource deployment", "quality": "Quality assurance and inspection",
    "safety": "Health and safety", "environment": "Environmental and social management", "risk": "Execution risk register",
    "handover": "Testing, commissioning and handover", "materials": "Material requirements and sourcing",
}
BLOCKING = {"empty", "no_boq", "unknown_boq", "boq_coverage", "duration", "cost_mismatch", "unknown_resource", "capacity_overclaim",
            "resource_conflict", "deadline", "milestone", "unknown_requirement", "methodology", "unknown_document", "basis"}
AUTHORISE = {"assumption", "commitment", "calendar"}


def digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def basis(ctx: dict) -> dict:
    """What an approved proposal rests on: the priced bill, the resources and their availability and selection, the
    requirements' wording and the contract period. Evidence statuses elsewhere in the workspace do not touch it."""
    return dict(boq=[(b["id"], b.get("qty"), b.get("unit"), b.get("amount"), b.get("kind")) for b in ctx.get("boq") or []],
                resources=[(r["id"], r.get("capacity"), r.get("claimed"), r.get("selected")) for r in ctx.get("resources") or []],
                requirements=[(r["id"], r.get("text")) for r in ctx.get("requirements") or []],
                completion=ctx.get("completion_period"), approved_qs=ctx.get("approved_qs"))


def num(x, label, minimum=0.0) -> float:
    try:
        n = float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: a number is required") from None
    if not math.isfinite(n) or n < minimum:
        raise ValueError(f"{label}: invalid value")
    return n


def money(x) -> Decimal:
    try:
        d = Decimal(str(x))
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid amount") from None
    if not d.is_finite() or d < 0:
        raise ValueError("Invalid amount")
    return d


def period_workdays(text: str | None, weekdays: int = 5) -> int | None:
    """'52 weeks', '12 months', '365 calendar days', '18 Months' -> working days on a calendar of `weekdays` per week."""
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*\(?\w*\)?\s*(calendar\s+)?(weeks?|months?|days?|years?)", str(text), re.I)
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(3).lower()
    if unit.startswith("week"):
        return int(n * weekdays)
    if unit.startswith("month"):
        return int(round(n * 52 / 12 * weekdays))
    if unit.startswith("year"):
        return int(n * 52 * weekdays)
    return int(n if not m.group(2) and weekdays == 7 else round(n * weekdays / 7))


def packages(boq: list[dict]) -> list[dict]:
    """Work packages from the priced bill: one per bill and element (the QS engine's own reading), in bill order."""
    out, by = [], {}
    for b in boq:
        if b.get("kind") == "percent":
            continue  # a percentage line (contingency, VAT) is not work
        key = (b.get("bill") or "General", b.get("element") or "")
        if key not in by:
            title = " — ".join(x for x in (b.get("element") or "", b.get("bill") or "") if x) or "General works"
            by[key] = dict(id=f"WP{len(out) + 1:03d}", title=title[:200], bill=key[0], element=key[1], boq_ids=[], units=set(), qty=0.0)
            out.append(by[key])
        p = by[key]
        p["boq_ids"].append(str(b["id"]))
        if b.get("unit"):
            p["units"].add(str(b["unit"]).upper())
        if isinstance(b.get("qty"), (int, float)):
            p["qty"] += float(b["qty"])
    for p in out:
        p["unit"] = next(iter(p["units"])) if len(p["units"]) == 1 else None
        p.pop("units")
        if not p["unit"]:
            p["qty"] = None
    return out


def seed(ctx: dict) -> dict:
    wd = [0, 1, 2, 3, 4, 5]  # Kenyan construction sites commonly work Monday to Saturday; authorised with the programme
    return {
        "start_date": "", "deadline_workdays": period_workdays(ctx.get("completion_period"), len(wd)), "weekdays": wd, "holidays": [],
        "calendar_confirmed": False,
        "activities": [dict(id=p["id"], title=p["title"], bill=p["bill"], element=p["element"], boq_ids=p["boq_ids"], unit=p["unit"],
                            qty=p["qty"], duration_days=None, productivity=None, utilisation=1, predecessors=[], allocations=[],
                            methodology="", requirement_ids=[], basis="", source="seed", edited=False)
                       for p in packages(ctx.get("boq") or [])],
        "documents": {}, "document_requirements": {}, "proposed_resources": [], "milestones": [],
    }


def examine(model: dict, ctx: dict) -> dict:
    """Calculate the programme and examine the proposal. Raises ValueError only for structurally invalid input
    (circular logic, malformed calendar); everything else is a finding."""
    if not isinstance(model, dict):
        raise ValueError("The proposal must be an object")
    findings = []

    def flag(code, msg, ref=None):
        sev = "blocking" if code in BLOCKING else "authorise" if code in AUTHORISE else "attention"
        findings.append({"code": code, "message": msg, "severity": sev, "ref": ref})

    lines = {str(b["id"]): b for b in ctx.get("boq") or [] if b.get("kind") != "percent"}
    requirements = {str(r["id"]): r for r in ctx.get("requirements") or []}
    resources = {str(r["id"]): r for r in ctx.get("resources") or []}
    for p in model.get("proposed_resources") or []:
        rid = str(p["id"])
        if not rid.startswith("proposed:") or rid in resources:
            raise ValueError("A proposed resource id must start with 'proposed:' and be new")
        resources[rid] = {"id": rid, "name": p.get("name", rid), "capacity": None, "kind": "proposed",
                          "basis": p.get("basis", "")}
    acts = model.get("activities") or []
    if not isinstance(acts, list) or len(acts) > 2000:
        raise ValueError("Invalid activities")
    by, durations, mapped, costs, uses, addressed = {}, {}, defaultdict(int), {}, defaultdict(list), set()
    if not acts:
        flag("empty", "No work packages")
    if not lines:
        flag("no_boq", "No priced bill of quantities: price the BoQ first (Pricing tab)")
    if lines and not ctx.get("approved_qs"):
        flag("qs_approval", "The QS run is not approved: costs are indicative until it is")
    for a in acts:
        k = str(a["id"])
        if not k or k in by:
            raise ValueError("Duplicate work package id")
        by[k] = a
        refs = [str(x) for x in a.get("boq_ids") or []]
        if not refs and not str(a.get("basis", "")).strip():
            flag("basis", f"{a.get('title', k)}: no BoQ lines and no stated basis", k)
        for r in refs:
            if r not in lines:
                flag("unknown_boq", f"{k}: BoQ line {r} is not in the priced bill", k)
            else:
                mapped[r] += 1
        for r in map(str, a.get("requirement_ids") or []):
            if r in requirements:
                addressed.add(r)
            else:
                flag("unknown_requirement", f"{k}: unknown requirement {r}", k)
        if not str(a.get("methodology", "")).strip():
            flag("methodology", f"{a.get('title', k)}: method statement missing", k)
        d = a.get("duration_days")
        if d is not None and str(d) != "":
            durations[k] = math.ceil(num(d, f"{k} duration", 1))
        elif a.get("productivity") not in (None, "") and a.get("qty"):
            rate = num(a["productivity"], f"{k} daily output", 1e-6)
            util = num(a.get("utilisation", 1), f"{k} utilisation", 1e-6)
            if util > 1:
                raise ValueError("Utilisation cannot exceed 1")
            durations[k] = max(1, math.ceil(num(a["qty"], "quantity") / (rate * util)))
        else:
            flag("duration", f"{a.get('title', k)}: no duration (or daily output for its quantity)", k)
        if durations.get(k, 0) > 3650:
            raise ValueError("A work package longer than ten years")
        if a.get("source") == "ai" and not a.get("edited"):
            flag("assumption", f"{a.get('title', k)}: duration, logic and method proposed by the Technical Agent", k)
        expected = [lines[r].get("amount") for r in refs if r in lines]
        if expected and all(x is not None for x in expected):
            costs[k] = sum((money(x) for x in expected), Decimal(0))
            if a.get("planned_cost") not in (None, "") and abs(money(a["planned_cost"]) - costs[k]) > Decimal("0.01"):
                flag("cost_mismatch", f"{k}: planned cost differs from the priced BoQ lines", k)
        elif refs:
            flag("cost_unknown", f"{a.get('title', k)}: {sum(1 for x in expected if x is None)} line(s) not priced yet", k)
        for alloc in a.get("allocations") or []:
            rid = str(alloc["resource_id"])
            q = num(alloc.get("quantity", 1), f"{k} allocation", 1e-6)
            if rid not in resources:
                flag("unknown_resource", f"{k}: unknown resource {rid}", k)
                continue
            uses[rid].append((k, q))
    for r, line in lines.items():
        if mapped[r] != 1:
            flag("boq_coverage", f"BoQ line {line.get('ref') or r} is in {mapped[r]} work packages (must be exactly one)", r)
    for doc, reqs in (model.get("document_requirements") or {}).items():
        addressed.update(x for x in reqs if x in requirements)
    for r, req in requirements.items():
        if r not in addressed:
            flag("requirement_gap", f"Not yet addressed by a work package or document: {req.get('label') or r} — {str(req.get('text', ''))[:140]}", r)
    for doc in ctx.get("required_documents") or []:
        if doc not in ("programme", "resources") and not str((model.get("documents") or {}).get(doc, "")).strip():
            flag("document_gap", f"{DOCUMENTS.get(doc, doc)}: required by the tender, not written yet", doc)
    for key in (model.get("documents") or {}):
        if key not in DOCUMENTS:
            flag("unknown_document", f"Unknown document {key}", key)
    # logic
    deps, successors = {}, defaultdict(list)
    for k, a in by.items():
        ds = []
        for p in a.get("predecessors") or []:
            p = {"id": p, "type": "FS", "lag": 0} if isinstance(p, str) else p
            parent, typ, lag = str(p["id"]), p.get("type", "FS"), num(p.get("lag", 0) or 0, "lag", -3650)
            if parent not in by or parent == k or typ not in {"FS", "SS", "FF", "SF"} or not float(lag).is_integer():
                raise ValueError(f"{k}: invalid predecessor {parent}")
            ds.append((parent, typ, int(lag)))
            successors[parent].append(k)
        deps[k] = ds
    indegree = {k: len(v) for k, v in deps.items()}
    order = [k for k in by if not indegree[k]]
    for k in order:
        for child in successors[k]:
            indegree[child] -= 1
            if indegree[child] == 0:
                order.append(child)
    if len(order) != len(by):
        raise ValueError("Circular logic between work packages")
    wd = model.get("weekdays") or [0, 1, 2, 3, 4]
    if any(type(x) is not int or x not in range(7) for x in wd):
        raise ValueError("Invalid working week")
    if model.get("deadline_workdays") in (None, ""):
        flag("deadline_unknown", "The contract period is not known: the tender's completion period was not read")
    if not model.get("calendar_confirmed"):
        flag("calendar", f"Working week: {len(wd)} days, {len(model.get('holidays') or [])} holidays")
    if not model.get("start_date"):
        flag("start_date", "Commencement date not set: the programme is shown in working days from commencement")
    schedule, finish, phased = [], None, {}
    if by and len(durations) == len(by):
        def weight(p, k, t, lag):
            return {"FS": durations[p], "SS": 0, "FF": durations[p] - durations[k], "SF": -durations[k]}[t] + lag
        es = {}
        for k in order:
            es[k] = max([0] + [es[p] + weight(p, k, t, lag) for p, t, lag in deps[k]])
        finish = max(es[k] + durations[k] for k in order)
        if finish > 3650:
            raise ValueError("The programme exceeds ten years")
        ls = {k: finish - durations[k] for k in order}
        for k in reversed(order):
            for p, t, lag in deps[k]:
                ls[p] = min(ls[p], ls[k] - weight(p, k, t, lag))
        if model.get("deadline_workdays") not in (None, "") and finish > num(model["deadline_workdays"], "deadline", 1):
            flag("deadline", f"The programme takes {finish} working days; the contract period is {int(num(model['deadline_workdays'], 'deadline'))}")
        for m in model.get("milestones") or []:
            k = str(m["activity_id"])
            if k not in es:
                flag("milestone", "A milestone refers to an unknown work package")
            elif es[k] + durations[k] > num(m["due_workday"], "milestone due", 1):
                flag("milestone", f"{k}: milestone missed")
        holidays = {date.fromisoformat(x) for x in model.get("holidays") or []}
        cal = []
        if model.get("start_date"):
            dt = date.fromisoformat(model["start_date"])
            while len(cal) < finish:
                if dt.weekday() in wd and dt not in holidays:
                    cal.append(dt.isoformat())
                dt += timedelta(days=1)
        for k in order:
            end = es[k] + durations[k]
            schedule.append({"id": k, "title": by[k]["title"], "early_start": es[k], "early_finish": end, "late_start": ls[k],
                             "late_finish": ls[k] + durations[k], "duration": durations[k], "float": ls[k] - es[k],
                             "critical": ls[k] == es[k], "start": cal[es[k]] if cal else None, "finish": cal[end - 1] if cal else None})
            if k in costs:
                daily = (costs[k] / durations[k]).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
                allocated = Decimal(0)
                for d in range(es[k], end):
                    v = costs[k] - allocated if d == end - 1 else daily
                    allocated += v
                    period = cal[d][:7] if cal else f"month {d // (len(wd) * 52 // 12) + 1:02d}"
                    phased[period] = phased.get(period, Decimal(0)) + v
        for rid, entries in uses.items():
            res = resources[rid]
            cap = res.get("capacity")
            if cap is None:
                flag("capacity", f"{res.get('name', rid)}: how many are available is not established — "
                     + (f"{res.get('claimed')} claimed, no ownership or hire evidence" if res.get("claimed") else "no quantity on record"), rid)
                continue
            events = defaultdict(float)
            for k, q in entries:
                events[es[k]] += q
                events[es[k] + durations[k]] -= q
            load = 0.0
            for d, v in sorted(events.items()):
                load += v
                if load > cap + 1e-9:
                    flag("resource_conflict", f"{res.get('name', rid)}: {load:g} needed at once on working day {d + 1}, {cap:g} available", rid)
                    break
            if res.get("selected"):
                flag("commitment", f"{res.get('name', rid)} committed to this tender ({res.get('selected')})", rid)
    for w in ctx.get("source_warnings") or []:
        flag("source", w)
    level = "blocking" if any(f["severity"] == "blocking" for f in findings) else \
        "attention" if any(f["severity"] == "attention" for f in findings) else "ready"
    return {"schedule": schedule, "working_days": finish, "findings": findings, "state": level,
            "coverage": {"mapped": sum(1 for r in lines if mapped[r] == 1), "total": len(lines)},
            "requirements": {"addressed": len(addressed), "total": len(requirements)},
            "mapped_cost": str(sum(costs.values(), Decimal(0))), "phased_cost": {k: str(v) for k, v in sorted(phased.items())},
            "source_fingerprint": digest(basis(ctx))}


def approvable(result: dict) -> bool:
    """Approval authorises the assumptions and commitments and accepts the open attention items, which are recorded
    with it. Only blocking findings prevent it."""
    return result["working_days"] is not None and not any(f["severity"] == "blocking" for f in result["findings"])
