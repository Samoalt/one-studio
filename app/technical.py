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
            "resource_conflict", "contract_period", "planning_target", "milestone", "unknown_requirement", "methodology",
            "unknown_document", "basis"}
AUTHORISE = {"assumption", "commitment", "calendar", "fast_track", "sequence_split", "duration_compression", "equipment_allocated",
             "package_reclassified"}
# curing_unstated, resource_inconsistent, duplicate_listing, document_duration: attention (Studio needs the contractor)


def digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def basis(ctx: dict) -> dict:
    """What an approved proposal rests on: the priced bill, the resources and their availability and selection, the
    requirements' wording and the contract period. Evidence statuses elsewhere in the workspace do not touch it."""
    b = dict(boq=[(b["id"], b.get("qty"), b.get("unit"), b.get("amount"), b.get("kind"), b.get("description")) for b in ctx.get("boq") or []],
             equipment=[(r.get("label"), json.dumps(r.get("quantities"), sort_keys=True)) for r in ctx.get("equipment_rows") or []],
             resources=[(r["id"], r.get("capacity"), r.get("claimed"), r.get("evidenced"), r.get("owned"), r.get("hired"),
                         r.get("selected"), r.get("role"), r.get("evidence")) for r in ctx.get("resources") or []],
             requirements=[(r["id"], r.get("text")) for r in ctx.get("requirements") or []],
             completion=ctx.get("completion_period"), approved_qs=ctx.get("approved_qs"))
    if ctx.get("commitments"):  # UX09: only when the customer recorded structured commitments (older fingerprints unchanged)
        b["commitments"] = json.dumps(ctx["commitments"], sort_keys=True, default=str)
    return b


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


PRELIM = re.compile(r"prelim|general\s+items|particulars|project\s+expenses|performance\s+bond|insurance|levy|value\s+added\s+tax|"
                    r"\bv\.?a\.?t\b|claims|payments|damages|definitions|abbreviations|measurements|superintendence|"
                    r"attendance|site\s+office|clearing\s+away|transport\s+to\s+and\s+from|prevention\s+of|protection\s+of\s+existing|"
                    r"labour\s+camps|temporary\s+disposal|samples|setting\s+out|site\s+levels|supervision", re.I)


def is_prelim(b: dict) -> bool:
    """Preliminaries and general items are time-related: they run for the whole contract, they are not a step in it."""
    return b.get("kind") == "prelim" or bool(PRELIM.search(f"{b.get('element') or ''} {b.get('bill') or ''}"))


# How each preliminaries item is executed (the classification a planner makes before drawing a programme)
NATURES = [
    ("commercial", r"value\s+added\s+tax|\bv\.?a\.?t\b|levy|insurance|definitions|abbreviations|measurements|claims|payments|"
                   r"damages|contingenc|dayworks|particular\s+preliminaries|contract\s+particulars|general\s+conditions|fluctuations"),
    ("milestone", r"performance\s+bond|performance\s+security|possession|commencement|contract\s+agreement|advance\s+payment"),
    ("mobilisation", r"setting\s+out|site\s+levels|samples|labour\s+camps|site\s+preparation|mobili[sz]ation"),
    ("continuous", r"."),
]
NATURE_TITLE = {"testing": "Testing, commissioning and handover",
                "commercial": "Contract and commercial provisions (cost, not a programme activity)",
                "milestone": "Contract milestones (performance security, possession, commencement)",
                "mobilisation": "Mobilisation and setting out",
                "continuous": "Preliminaries: continuous obligations (throughout the contract)"}


# 2.0: a works bill mixes lines of other natures (a 'General' element of builder's work in connection with services, provisional
# sums, testing and commissioning). Each line is classified on its own words, so a continuous obligation or a commercial
# provision never becomes a long activity on the critical path.
LINE_COMMERCIAL = re.compile(r"provisional\s+sum|prime\s+cost\s+sum|\bp\.?\s?c\.?\s+sum|contingenc|dayworks?\b", re.I)
LINE_CONTINUOUS = re.compile(r"builder'?s\s+work\s+in\s+connection|allow\s+for\s+all\s+builder|attendance\s+(?:up)?on|"
                             r"throughout\s+the\s+(?:contract|works|construction)(?:\s+period)?|for\s+the\s+(?:whole\s+)?(?:duration|period)\s+of\s+the\s+"
                             r"(?:contract|works)|maintain\w*\b[^.]{0,60}\buntil\s+(?:completion|handover)", re.I)
LINE_TESTING = re.compile(r"test(?:ing)?\s+and\s+commission|commissioning|as[- ]built\s+drawings|operation\s+and\s+maintenance\s+manuals?|"
                          r"\bhand(?:ing)?[- ]?over\b", re.I)


def nature_of(b: dict) -> str:
    if not is_prelim(b):
        text = str(b.get("description") or "")
        if LINE_COMMERCIAL.search(text):
            return "commercial"
        if LINE_CONTINUOUS.search(text) and str(b.get("unit") or "").lower() in ("sum", "item", "month", "lot", ""):
            return "continuous"
        if LINE_TESTING.search(text):
            return "testing"
        return "works"
    text = f"{b.get('element') or ''} {b.get('description') or ''}"
    return next(n for n, rx in NATURES if re.search(rx, text, re.I))


def contract_workdays(period: str | None, start: str | None, weekdays: list, holidays: list) -> tuple[int | None, str]:
    """The contractual time for completion in working days on the programme's calendar. With a commencement date it is
    counted exactly (18 months from 11 Jan 2027 ends 11 Jul 2028, and the working days between are counted); without
    one it is converted at the average month. Returns (working days, how it was worked out)."""
    if not period:
        return None, "not read from the tender"
    m = re.search(r"(\d+(?:\.\d+)?)\s*\(?\w*\)?\s*(calendar\s+)?(weeks?|months?|days?|years?)", str(period), re.I)
    if not m:
        return None, f"'{period}' not understood"
    n, unit = float(m.group(1)), m.group(3).lower()
    if start:
        d0 = date.fromisoformat(start)
        if unit.startswith("month") or unit.startswith("year"):
            months = int(n * (12 if unit.startswith("year") else 1))
            y, mo = divmod(d0.month - 1 + months, 12)
            import calendar
            end = date(d0.year + y, mo + 1, min(d0.day, calendar.monthrange(d0.year + y, mo + 1)[1]))
        else:
            end = d0 + timedelta(days=int(n * 7) if unit.startswith("week") else int(n))
        hol = {date.fromisoformat(h) for h in holidays or []}
        count, d = 0, d0
        while d < end:
            if d.weekday() in weekdays and d not in hol:
                count += 1
            d += timedelta(days=1)
        return count, f"{period} from {start} to {end.isoformat()}: {count} working days on this calendar"
    w = period_workdays(period, len(weekdays))
    return w, f"{period} ≈ {w} working days at {len(weekdays)} days a week (exact once the commencement date is set)"


def packages(boq: list[dict]) -> list[dict]:
    """Work packages from the priced bill: one per bill and element (the QS engine's own reading), in bill order.
    Preliminaries and general items become one time-related package that spans the works."""
    out, by = [], {}
    for b in boq:
        if b.get("kind") == "percent":
            continue  # a percentage line (contingency, VAT) is not work
        nat = nature_of(b)
        attendance = nat == "continuous" and not is_prelim(b)  # a works bill's own attendance / builder's work in connection
        key = ("__attendance__", b.get("bill") or "") if attendance else (f"__{nat}__", "") if nat != "works" else \
            (b.get("bill") or "General", b.get("element") or "")
        if key not in by:
            title = (f"Attendance and builder's work in connection (alongside the trades) — {b.get('bill') or 'General'}" if attendance else
                     NATURE_TITLE[nat] if nat != "works" else (" — ".join(x for x in (b.get("element") or "", b.get("bill") or "") if x) or "General works"))
            by[key] = dict(id=f"WP{len(out) + 1:03d}", title=title[:200], bill="Preliminaries" if nat not in ("works", "testing") and not attendance
                           else (b.get("bill") or "General"),
                           element=key[1], boq_ids=[], units=set(), qty=0.0, nature=nat,
                           spans=nat in ("continuous", "commercial", "milestone"), attendance=attendance)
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


def _activity(p: dict) -> dict:
    a = dict(id=p["id"], title=p["title"], bill=p["bill"], element=p["element"], boq_ids=p["boq_ids"], unit=p["unit"], qty=p["qty"],
             duration_days=None, productivity=None, utilisation=1, predecessors=[], allocations=[], methodology="", requirement_ids=[],
             basis="", source="seed", edited=False, spans=p.get("spans", False), nature=p.get("nature", "works"))
    text = {"continuous": ("Maintained from mobilisation to handover: supervision and superintendence, site office, protection of "
                           "existing property and the works, transport, clearing away and attendance (see Mobilisation and site "
                           "establishment).", "time-related: spans the works"),
            "commercial": ("Priced contract provisions — taxes, statutory levies, insurances and contract conditions. They are "
                           "costs of the contract, not construction activities, and carry no duration.", "commercial: cost only"),
            "milestone": ("Contract milestones before work starts on site: the performance security, the contract agreement, "
                          "possession of the site and commencement.", "milestone at commencement")}
    if p.get("attendance"):
        a.update(methodology="Builder's work in connection with the services and attendance on the specialist trades: carried out "
                             "alongside the installations it serves (chasing, holes, making good, attendance), not as a separate "
                             "step in the programme.", basis="time-related: alongside the services installations", source="calculated")
    elif a["nature"] in text:
        a.update(methodology=text[a["nature"]][0], basis=text[a["nature"]][1], source="calculated")
    return a


def reconcile(model: dict, ctx: dict) -> tuple[dict, dict]:
    """The bill changed (re-priced, lines added or removed): keep every work package and every edit; drop lines that no
    longer exist; put new lines in the package of their bill and element (or a new package). Returns (model, changes)."""
    m = json.loads(json.dumps(model))
    lines = {str(b["id"]): b for b in ctx.get("boq") or [] if b.get("kind") != "percent"}
    have = {x for a in m["activities"] for x in a.get("boq_ids") or []}
    removed = have - set(lines)
    added = [b for i, b in lines.items() if i not in have]
    for a in m["activities"]:
        if removed & set(a.get("boq_ids") or []):
            a["boq_ids"] = [x for x in a["boq_ids"] if x not in removed]
            a["bill_changed"] = True
    for p in packages(added):
        home = next((a for a in m["activities"] if a.get("nature", "works") == p.get("nature", "works") and
                     (p.get("nature", "works") != "works" or (a.get("bill") == p["bill"] and a.get("element") == p["element"]))), None)
        if home:
            home["boq_ids"] += p["boq_ids"]
            home["bill_changed"] = True
        else:
            n = max([int(re.sub(r"\D", "", a["id"]) or 0) for a in m["activities"]] + [0]) + 1
            m["activities"].append(_activity(dict(p, id=f"WP{n:03d}")))
    return m, {"added": len(added), "removed": len(removed)}


def seed(ctx: dict) -> dict:
    wd = [0, 1, 2, 3, 4, 5]  # Kenyan construction sites commonly work Monday to Saturday; authorised with the programme
    return {
        "start_date": "", "deadline_workdays": None, "weekdays": wd, "holidays": [],
        "calendar_confirmed": False,
        "activities": [_activity(p) for p in packages(ctx.get("boq") or [])],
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
    commercial_lines = [b for b in ctx.get("boq") or [] if b.get("kind") == "percent" and b.get("amount") is not None]
    commercial_only = sum((money(b["amount"]) for b in commercial_lines), Decimal(0))
    requirements = {str(r["id"]): r for r in ctx.get("requirements") or []}
    resources = {str(r["id"]): r for r in ctx.get("resources") or []}
    for p in model.get("proposed_resources") or []:
        rid = str(p["id"])
        if not rid.startswith("proposed:") or rid in resources:
            raise ValueError("A proposed resource id must start with 'proposed:' and be new")
        resources[rid] = {"id": rid, "name": p.get("name", rid), "capacity": p.get("quantity"), "kind": "proposed",
                          "basis": p.get("basis", ""), "selected": f"to hire: {p.get('basis', '')}"}
    # additional units hired to supplement an existing resource raise its capacity (a commitment to authorise)
    extra = defaultdict(float)
    for p in model.get("proposed_resources") or []:
        if p.get("supplements") and str(p["supplements"]) in resources:
            extra[str(p["supplements"])] += float(p.get("quantity") or 0)
    acts = model.get("activities") or []
    if not isinstance(acts, list) or len(acts) > 2000:
        raise ValueError("Invalid activities")
    by, durations, mapped, costs, uses, addressed = {}, {}, defaultdict(int), {}, defaultdict(list), set()
    overloads = {}
    if not acts:
        flag("empty", "No work packages")
    if not lines:
        flag("no_boq", "No bill of quantities read from the tender: the work packages come from it")
    if lines and (ctx.get("qs") or {}).get("source") == "structural":
        flag("qs_unpriced", "Prepared from the tender's bill before pricing: costs and the cash flow follow once the BoQ is priced")
    elif lines and not ctx.get("approved_qs"):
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
        if a.get("spans"):
            pass  # time-related: its duration is the works' duration, set after the calculation
        elif d is not None and str(d) != "":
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
        for n in a.get("logic_notes") or []:
            flag("fast_track", n, k)
        if a.get("source") == "ai" and not a.get("edited") and not a.get("spans"):
            flag("assumption", f"{a.get('title', k)}: duration, logic and method proposed by the Technical Agent", k)
        expected = [lines[r].get("amount") for r in refs if r in lines]
        priced = [x for x in expected if x is not None]
        if priced:
            # 1.7.4: a package's priced lines always count; its unpriced lines are reported, not allowed to drop the package
            costs[k] = sum((money(x) for x in priced), Decimal(0))
            if len(priced) == len(expected) and a.get("planned_cost") not in (None, "") and abs(money(a["planned_cost"]) - costs[k]) > Decimal("0.01"):
                flag("cost_mismatch", f"{k}: planned cost differs from the priced BoQ lines", k)
        if refs and len(priced) < len(expected):
            flag("cost_unknown", f"{a.get('title', k)}: {len(expected) - len(priced)} line(s) not priced yet", k)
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
    wd = model.get("weekdays") or [0, 1, 2, 3, 4]
    if any(type(x) is not int or x not in range(7) for x in wd):
        raise ValueError("Invalid working week")
    work = {k: a for k, a in by.items() if not a.get("spans")}
    deps, successors = {}, defaultdict(list)
    for k, a in work.items():
        ds = []
        for p in a.get("predecessors") or []:
            p = {"id": p, "type": "FS", "lag": 0} if isinstance(p, str) else p
            parent, typ, lag = str(p["id"]), p.get("type", "FS"), num(p.get("lag", 0) or 0, "lag", -3650)
            if parent not in work or parent == k or typ not in {"FS", "SS", "FF", "SF"} or not float(lag).is_integer():
                raise ValueError(f"{k}: invalid predecessor {parent}")
            ds.append((parent, typ, int(lag)))
            successors[parent].append(k)
        deps[k] = ds
    indegree = {k: len(v) for k, v in deps.items()}
    order = [k for k in work if not indegree[k]]
    for k in order:
        for child in successors[k]:
            indegree[child] -= 1
            if indegree[child] == 0:
                order.append(child)
    if len(order) != len(work):
        raise ValueError("Circular logic between work packages")
    contract, how = contract_workdays(ctx.get("completion_period"), model.get("start_date") or None, wd, model.get("holidays") or [])
    if contract is None:
        flag("deadline_unknown", f"The contractual time for completion is {how}: enter it from the tender's contract data")
    if not model.get("calendar_confirmed"):
        flag("calendar", f"Working week: {len(wd)} days, {len(model.get('holidays') or [])} holidays")
    if not model.get("start_date"):
        flag("start_date", "Commencement date not set: the programme is shown in working days from commencement")
    schedule, finish, phased = [], None, {}
    # a package without a duration yet (e.g. new bill lines a re-pricing added) is reported (blocking 'duration') but never
    # takes the whole programme and cash flow with it: it is drawn at zero length, marked unscheduled, and its cost is
    # held in the cash flow as 'unscheduled' until it has a duration
    unscheduled = [k for k in work if k not in durations]
    for k in unscheduled:
        durations[k] = 0
    if work and len(durations) == len(work):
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
        # the contract binds; the planning target is the contractor's own (it may be shorter, never longer)
        if contract is not None and finish > contract:
            flag("contract_period", f"The programme takes {finish} working days; the time for completion is {contract} ({how})")
        if model.get("deadline_workdays") not in (None, ""):
            target = int(num(model["deadline_workdays"], "planning target", 1))
            if contract is not None and target > contract:
                flag("planning_target", f"Your planning target ({target} working days) is longer than the time for completion ({contract})")
            elif finish > target:
                flag("deadline", f"The programme takes {finish} working days; your planning target is {target}")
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
        for k in by:  # time-related packages span the works; milestones fall at commencement
            if by[k].get("spans"):
                es[k], ls[k], durations[k] = 0, 0, (0 if by[k].get("nature") == "milestone" else finish)
        for k in [x for x in by if by[x].get("spans")] + order:
            end = es[k] + durations[k]
            a = by[k]
            q = a.get("qty")
            dbasis = ({"milestone": "milestone at commencement", "commercial": "cost only, spread over the works"}.get(a.get("nature"), "spans the works")
                      if a.get("spans") else
                     "calculated: quantity ÷ daily output" if a.get("duration_days") in (None, "") else
                     "set by you" if a.get("source") == "person" else "Technical Agent assumption")
            schedule.append({"id": k, "title": a["title"], "early_start": es[k], "early_finish": end, "late_start": ls[k],
                             "late_finish": ls[k] + durations[k], "duration": durations[k],
                             "float": 0 if a.get("spans") else ls[k] - es[k], "critical": (ls[k] == es[k]) and not a.get("spans"),
                             "spans": bool(a.get("spans")), "nature": a.get("nature", "works"), "qty": q, "unit": a.get("unit"), "productivity": a.get("productivity"),
                             "implied_output": round(q / durations[k], 2) if q and durations[k] and not a.get("spans") else None,
                             "duration_basis": dbasis, "start": cal[es[k]] if cal and es[k] < len(cal) else None,
                             "finish": cal[end - 1] if cal and end > 0 else None})
            if k in unscheduled:
                schedule[-1].update(unscheduled=True, duration_basis="no duration yet: not on the programme until one is set")
                if k in costs:
                    phased["unscheduled"] = phased.get("unscheduled", Decimal(0)) + costs[k]
            elif k in costs and durations[k] == 0:
                period = cal[0][:7] if cal else "month 01"
                phased[period] = phased.get(period, Decimal(0)) + costs[k]
            elif k in costs:
                daily = (costs[k] / durations[k]).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
                allocated = Decimal(0)
                for d in range(es[k], end):
                    v = costs[k] - allocated if d == end - 1 else daily
                    allocated += v
                    period = cal[d][:7] if cal else f"month {d // (len(wd) * 52 // 12) + 1:02d}"
                    phased[period] = phased.get(period, Decimal(0)) + v
        # 2.0: commercial-only lines (percentage adjustments: contingency, VAT where billed as a line) are not activities, but
        # their value stays in the cost schedule - phased with the works they apply to, in proportion
        works_total = sum((v for p_, v in phased.items() if p_ != "unscheduled"), Decimal(0))
        if commercial_only and works_total > 0:
            spread, allocated = sorted((p_, v) for p_, v in phased.items() if p_ != "unscheduled"), Decimal(0)
            for i, (period, v) in enumerate(spread):
                share = commercial_only - allocated if i == len(spread) - 1 else (commercial_only * v / works_total).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
                allocated += share
                phased[period] = v + share
        elif commercial_only:
            phased["commercial"] = phased.get("commercial", Decimal(0)) + commercial_only
        for rid, entries in uses.items():
            res = resources[rid]
            cap = res.get("capacity")
            if cap is not None or extra.get(rid):
                cap = (cap or 0) + extra.get(rid, 0)
            if cap is None:
                flag("capacity", f"{res.get('name', rid)}: how many are available is not established — "
                     + (f"{res.get('claimed')} claimed, no ownership or hire evidence" if res.get("claimed") else "no quantity on record"), rid)
                continue
            events = defaultdict(float)
            for k, q in entries:
                events[es[k]] += q
                events[es[k] + durations[k]] -= q
            load, peak, first = 0.0, 0.0, None
            for d, v in sorted(events.items()):
                load += v
                if load > peak:
                    peak = load
                if load > cap + 1e-9 and first is None:
                    first = d
            if first is not None:
                overloads[rid] = dict(peak=peak, capacity=cap, day=first + 1)
                flag("resource_conflict", f"{res.get('name', rid)}: up to {peak:g} needed at once (from working day {first + 1}), {cap:g} available", rid)
            if res.get("selected"):
                flag("commitment", f"{res.get('name', rid)} committed to this tender ({res.get('selected')})", rid)
    for p in model.get("proposed_resources") or []:
        if not uses.get(str(p["id"])) and not uses.get(str(p.get("supplements"))):
            flag("commitment", f"{p.get('name')}: {p.get('basis', 'proposed')}", str(p["id"]))
    for n in model.get("coherence") or []:  # what the coherence pass changed or could not settle
        flag(n["code"], n["message"], n.get("ref"))
    for code, msg, ref in document_findings(model, schedule, resources, lines):
        flag(code, msg, ref)
    # stale-document safeguard: a narrative written against another programme than the canonical one says so
    now = programme_digest(model)
    written = model.get("documents_basis") or {}
    for kind, text in (model.get("documents") or {}).items():
        if str(text or "").strip() and written.get(kind) != now:
            flag("document_stale", f"{DOCUMENTS.get(kind, kind)}: written for " + ("an earlier programme" if written.get(kind) else
                 "a programme before the consistency check") + " - regenerate it (or edit it) so its durations and sequence match", kind)
    # equipment the tender requires must be planned somewhere in the works, or the proposal must say why not
    allocated = {str(x["resource_id"]) for a in acts for x in a.get("allocations") or []}
    for row in ctx.get("equipment_rows") or []:
        name = str(row.get("subject") or "")
        res = [r for r in resources.values() if r.get("kind") in ("equipment", "proposed") and name and
               set(re.findall(r"[a-z]{4,}", name.lower())) & set(re.findall(r"[a-z]{4,}", str(r.get("name") or "").lower()))]
        if name and not any(str(r["id"]) in allocated for r in res):
            flag("equipment_unallocated", f"{name}: required by the tender, but no work package allocates it - allocate it, or state in "
                 "the methodology why the works do not use it", name)
    for w in ctx.get("source_warnings") or []:
        flag("source", w)
    _adj = _adjustments(ctx, sum(phased.values(), Decimal(0))) if phased else {}
    if _adj.get("reconciles") is False:
        flag("cost_reconciliation", "The cash flow does not reconcile with the QS tender total: " + _adj["statement"])
    level = "blocking" if any(f["severity"] == "blocking" for f in findings) else \
        "attention" if any(f["severity"] == "attention" for f in findings) else "ready"
    return {"schedule": schedule, "working_days": finish, "findings": findings, "state": level,
            "coverage": {"mapped": sum(1 for r in lines if mapped[r] == 1), "total": len(lines)},
            "requirements": {"addressed": len(addressed), "total": len(requirements)},
            "overloads": overloads,
            "contract": {"workdays": contract, "basis": how, "period": ctx.get("completion_period")},
            "mapped_cost": str(sum(costs.values(), Decimal(0))), "phased_cost": {k: str(v) for k, v in sorted(phased.items())},
            "cost_reconciliation": dict(_adjustments(ctx, sum(phased.values(), Decimal(0))), **{
                "boq_priced_total": str(sum((money(x["amount"]) for x in lines.values() if x.get("amount") is not None), Decimal(0)) + commercial_only),
                "in_packages": str(sum(costs.values(), Decimal(0))),
                "commercial_only": str(commercial_only), "commercial_only_lines": len(commercial_lines),
                "phased_total": str(sum(phased.values(), Decimal(0))),
                "priced_not_in_a_package": str(sum((money(lines[r]["amount"]) for r in lines if mapped.get(r) != 1 and lines[r].get("amount") is not None), Decimal(0))),
                "unscheduled": str(phased.get("unscheduled", Decimal(0))),
                "lines_unpriced": sum(1 for x in lines.values() if x.get("amount") is None)}),
            "source_fingerprint": digest(basis(ctx))}


def _adjustments(ctx: dict, phased_total) -> dict:
    """Finding 4 (Kajiado): the grand summary's own commercial adjustments - a printed contingency of 7.5% of the sub-total,
    tax added on top - are not physical work. They are held as explicit reserves beside the phased cash flow, never spread
    into activities, and the reconciliation shows: phased works + reserves (+ tax) = the QS tender total."""
    q = ctx.get("qs") or {}
    cents = Decimal("0.01")
    money = lambda x: globals()["money"](x).quantize(cents)  # noqa: E731
    adds = [dict(name=a.get("name") or a.get("text") or "Adjustment", text=a.get("text"), rate=a.get("rate"), amount=str(money(a["amount"])),
                 treatment="reserve: held separately, not phased into activities") for a in q.get("additions") or [] if a.get("amount") is not None]
    reserves = sum((money(a["amount"]) for a in adds), Decimal("0.00"))
    tax = money(q["tax"]) if q.get("tax") not in (None, "") else Decimal("0.00")
    total = money(q["total"]) if q.get("total") not in (None, "") else None
    out = {"commercial_adjustments": adds, "reserves_total": str(reserves), "tax": str(tax),
           "qs_subtotal": str(money(q["subtotal"])) if q.get("subtotal") not in (None, "") else None,
           "qs_total": str(total) if total is not None else None}
    if total is not None:
        diff = total - (phased_total + reserves + tax)
        out.update(reconciles=abs(diff) <= Decimal("1.00"), difference=str(diff),
                   statement=f"phased works {phased_total:,.2f} + reserves {reserves:,.2f}" + (f" + tax {tax:,.2f}" if tax else "")
                             + f" = {phased_total + reserves + tax:,.2f} against the QS total {total:,.2f}")
    return out


HARD_LINK = re.compile(r"curing|commission|testing|\btest(s|ed)?\b|inspection|handover|hand-over|statutory|approval|certif|"
                       r"structural\s+frame|post[- ]?tension|backfill(ing)?\s+after|waterproofing\s+test", re.I)
SERVICES = re.compile(r"plumb|electric|mechanical|lighting|power|fire|drain|sanitary|ventilat|cabl|conduit|pipe|hvac|data|cctv", re.I)


# ------------------------------------------------------------------ 2.0: coherence of the Technical Agent's proposal

UNITS = r"m2|m²|sm|sqm|m3|m³|cm|cu\.?m|lm|m|kg|t|tonnes?|nr|no\.?|items?"
BASIS_LINE = re.compile(r"(?P<label>[A-Za-z][A-Za-z /&()-]{1,60}?)\s*:\s*(?P<qty>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>" + UNITS + r")\b\s+at\s+"
                        r"(?P<rate>\d[\d,]*(?:\.\d+)?)\s*(?:" + UNITS + r")?\s*/\s*day(?P<rest>[^;.]*)", re.I)
OVERLAP_MODEL = re.compile(r"\b(\d+|two|three|four)\s+gangs?\b.{0,40}\b(parallel|concurrent|simultaneous)|\bSS\b|start[- ]to[- ]start", re.I)
CURING = re.compile(r"cur(?:e|ing)[^.;]{0,60}?(\d{1,2})\s*(?:working\s+|calendar\s+)?days?|(\d{1,2})\s*(?:working\s+)?days?\s+(?:of\s+)?curing", re.I)
_UNIT = {"m2": "m2", "m²": "m2", "sm": "m2", "sqm": "m2", "m3": "m3", "m³": "m3", "cm": "m3", "cu.m": "m3", "cum": "m3", "kg": "kg",
         "t": "t", "tonne": "t", "tonnes": "t", "nr": "nr", "no": "nr", "no.": "nr", "m": "m", "lm": "m", "item": "item", "items": "item"}


def _n(x):
    return float(str(x).replace(",", ""))


def line_plan(a: dict, lines: dict) -> list[dict]:
    """The per-line outputs the package's own basis states ('Trenches: 100 m3 at 15 m3/day (1 gang)'), each bound to the
    package's BoQ line with the same quantity and unit, with its calculated duration (quantity / daily output / gangs)."""
    own = [lines[str(r)] for r in a.get("boq_ids") or [] if str(r) in lines]
    out = []
    for m in BASIS_LINE.finditer(str(a.get("basis") or "")):
        qty, rate, unit = _n(m.group("qty")), _n(m.group("rate")), _UNIT.get(m.group("unit").lower().rstrip("."), m.group("unit").lower())
        g = re.search(r"(\d+)\s+gangs?", m.group("rest") or "")
        gangs = int(g.group(1)) if g else 1
        line = next((b for b in own if b.get("qty") and abs(float(b["qty"]) - qty) < 1e-6 and (b.get("unit") or unit) == unit), None)
        if rate > 0:
            out.append(dict(label=m.group("label").strip(), qty=qty, unit=unit, rate=rate, gangs=gangs,
                            days=max(1, math.ceil(qty / (rate * gangs))), boq_id=str(line["id"]) if line else None,
                            description=(line or {}).get("description")))
    return out


def _stem(w: str) -> str:
    return re.sub(r"(ing|ed|s)$", "", w.lower())[:6]


def _descendants(model: dict, k: str) -> set:
    kids = defaultdict(set)
    for a in model.get("activities") or []:
        for p in a.get("predecessors") or []:
            kids[str(p["id"] if isinstance(p, dict) else p)].add(str(a["id"]))
    seen, todo = set(), [k]
    while todo:
        for c in kids[todo.pop()]:
            if c not in seen:
                seen.add(c)
                todo.append(c)
    return seen


def cohere(model: dict, ctx: dict) -> list[dict]:
    """Make the Technical Agent's packages agree with their own stated basis and method (deterministic; edited packages
    are never changed, only reported):
      - a package cannot be shorter than its lines in sequence unless an overlap is modelled (gangs in parallel, SS links):
        'activities overlap where possible' is not a model, so the duration becomes the sequential sum;
      - a line the method sequences after another package ('backfilling after concrete works') is its own package after
        that package, with the curing period the methods state as its lag (or, when none is stated, a finding);
    Returns the notes, also kept on the model (model['coherence']) for the examination."""
    lines = {str(b["id"]): b for b in ctx.get("boq") or []}
    acts = model.get("activities") or []
    by = {str(a["id"]): a for a in acts}
    notes = []
    methods = " ".join(str(a.get("methodology") or "") for a in acts)
    cure = CURING.search(methods)
    curing_days = int(next(g for g in cure.groups() if g)) if cure else None
    for a in list(acts):
        if a.get("spans") or a.get("edited") or a.get("source") != "ai":
            continue
        plan = line_plan(a, lines)
        if not plan:
            continue
        text = f"{a.get('methodology') or ''} {a.get('basis') or ''}"
        for sent in re.split(r"(?<=[.;])\s+|,\s*then\s+|\bthen\b", str(a.get("methodology") or "")):
            m = re.search(r"([A-Za-z][A-Za-z ,-]{2,40}?)\s+after\s+(?:the\s+)?([A-Za-z][A-Za-z -]{2,40}?)(?:\s+(?:works?|is|are|has)\b|[.;,]|$)", sent)
            if not m:
                continue
            words = {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", m.group(1))}
            item = next((x for x in plan if x["boq_id"] and words & {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", x["label"])}), None)
            tw = {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", m.group(2))} - {_stem("works")}
            target = next((o for o in acts if o is not a and not o.get("spans") and tw and
                           tw <= {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", f"{o.get('element') or ''} {o.get('title') or ''}")}), None)
            if not item or not target or str(target["id"]) not in _descendants(model, str(a["id"])) or len(a.get("boq_ids") or []) < 2:
                continue
            nid = f"{a['id']}-{len([x for x in acts if str(x['id']).startswith(str(a['id']) + '-')]) + 1}"
            a["boq_ids"] = [x for x in a["boq_ids"] if str(x) != item["boq_id"]]
            new = dict(id=nid, title=f"{item['label']} — {str(item['description'] or '')[:70]}", bill=a.get("bill"), element=a.get("element"),
                       boq_ids=[item["boq_id"]], unit=None, qty=None, duration_days=item["days"], productivity=None, utilisation=1,
                       predecessors=[dict(id=str(target["id"]), type="FS", lag=curing_days or 0)], allocations=list(a.get("allocations") or []),
                       methodology=f"{sent.strip()} (from {a['id']}'s method statement).", requirement_ids=list(a.get("requirement_ids") or []),
                       basis=f"{item['label']}: {item['qty']:g} {item['unit']} at {item['rate']:g} {item['unit']}/day ({item['gangs']} gang)",
                       source="ai", edited=False, spans=False, nature=a.get("nature", "works"), coherence=True)
            acts.append(new)
            by[nid] = new
            plan = [x for x in plan if x is not item]
            notes.append(dict(code="sequence_split", ref=nid, message=f"{item['label']} follows {target['id']} as its own method statement says "
                              f"('{sent.strip()[:90]}'): scheduled after it" + (f" with {curing_days} days' curing" if curing_days else "")))
            if not curing_days:
                notes.append(dict(code="curing_unstated", ref=nid, message=f"{item['label']} follows concrete work, but no curing period is "
                                  "stated in the methods: none is allowed in the programme - state it"))
        seq = sum(x["days"] for x in plan if x["boq_id"])
        stated = a.get("duration_days")
        if seq and stated and stated < seq and not OVERLAP_MODEL.search(text):
            notes.append(dict(code="duration_compression", ref=str(a["id"]),
                              message=f"{a['id']}: {stated} days stated, but its lines take {seq} in sequence ("
                                      + ", ".join(f"{x['label']} {x['days']}" for x in plan if x["boq_id"])
                                      + ") and no overlap is modelled: the sequential duration is used"))
            a["duration_days"] = seq
    for a in acts:  # edited packages: reported, not changed
        if a.get("edited") and not a.get("spans"):
            plan = line_plan(a, lines)
            seq = sum(x["days"] for x in plan if x["boq_id"])
            if seq and a.get("duration_days") and a["duration_days"] < seq and not OVERLAP_MODEL.search(f"{a.get('methodology')} {a.get('basis')}"):
                notes.append(dict(code="duration_compression", ref=str(a["id"]), message=f"{a['id']}: {a['duration_days']} days set, its lines "
                                  f"take {seq} in sequence and no overlap is modelled"))
    notes += reclassify_packages(model, ctx)
    notes += allocate_required(model, ctx)
    notes += align_documents(model)
    model["coherence"] = [n for n in (model.get("coherence") or []) if n.get("code") not in
                          ("sequence_split", "curing_unstated", "duration_compression", "document_duration_aligned", "equipment_allocated", "package_reclassified")] + notes \
        if notes else model.get("coherence") or []
    return notes


def reclassify_packages(model: dict, ctx: dict) -> list[dict]:
    """C1 on revisions made before line classification: a package the agent made a timed activity although every one of
    its lines is a commercial provision (provisional and prime-cost sums) or a continuous obligation (builder's work in
    connection, attendance) is not work on the critical path - it spans the contract instead (seen in qualification: a
    'General' element of provisional sums held hundreds of days after the finishes and pushed the programme past the
    time for completion). A person's edited package is never changed."""
    notes = []
    lines = {str(b["id"]): b for b in ctx.get("boq") or []}
    acts = model.get("activities") or []
    for a in acts:
        own = [lines[str(x)] for x in a.get("boq_ids") or [] if str(x) in lines]
        if a.get("spans") or a.get("edited") or not own:
            continue
        natures = {nature_of(b) for b in own}
        if not natures or not natures <= {"commercial", "continuous"}:
            continue
        nat = "continuous" if "continuous" in natures else "commercial"
        was = a.get("duration_days")
        a.update(spans=True, nature=nat, duration_days=None, predecessors=[])
        for o in acts:  # nothing waits for a provision that spans the contract
            o["predecessors"] = [p for p in o.get("predecessors") or [] if str(p["id"] if isinstance(p, dict) else p) != str(a["id"])]
        notes.append(dict(code="package_reclassified", ref=str(a["id"]), message=f"{a['id']} ({a.get('title') or ''}): every line is a "
                          f"{'continuous obligation or commercial provision' if nat == 'continuous' else 'commercial provision (provisional or prime-cost sum)'}"
                          f" - it spans the contract instead of {was} days on the critical path"))
    return notes


EQUIP_WORK = [(r"excavat|backhoe|digger|jcb", r"excavat|trench|earthwork|reduce\s*level|cut\s*to"),
              (r"roller|compactor|plate", r"compact|hardcore|sub-?base|base\s*course|murram|gravel|pavement|road|cabro|paving"),
              (r"hoist|crane|lift", r"suspended|upper|first\s*floor|second\s*floor|roof|column|beam|lintel|superstructure|walling"),
              (r"mixer", r"concrete|screed|mortar"), (r"vibrator|poker", r"concrete"),
              (r"tipper|truck|lorry", r"cart\s*away|disposal|hardcore|excavat|imported\s*fill|murram"),
              (r"grader|dozer", r"level|grade|earthwork|clear"), (r"bar\s*bend|bar\s*cut|rebar", r"reinforcement|\bbars?\b|mesh"),
              (r"scaffold", r"plaster|render|walling|column|beam|soffit|ceiling|paint"), (r"concrete\s*pump", r"concrete"),
              (r"bowser|water\s*tank", r"curing|concrete|compact")]


def allocate_required(model: dict, ctx: dict) -> list[dict]:
    """C2: equipment the tender requires is planned where the works use it. When no package allocates a required item,
    the packages whose own BoQ lines are that item's work (excavators to excavation, rollers to compaction, hoists to
    upper-floor and roof work...) are given one unit - the contractor's own when evidenced, else the proposed hire. A
    person's edited packages are never changed; each allocation is a commitment to authorise."""
    notes = []
    lines = {str(b["id"]): b for b in ctx.get("boq") or []}
    acts = [a for a in model.get("activities") or [] if not a.get("spans")]
    allocated = {str(x["resource_id"]) for a in acts for x in a.get("allocations") or []}
    pool = [dict(r, own=True) for r in ctx.get("resources") or [] if r.get("kind") == "equipment"] + \
           [dict(id=p["id"], name=p.get("name") or "", own=False) for p in model.get("proposed_resources") or []]
    for row in ctx.get("equipment_rows") or []:
        name = str(row.get("subject") or "")
        words = set(re.findall(r"[a-z]{4,}", name.lower()))
        cands = [r for r in pool if words & set(re.findall(r"[a-z]{4,}", str(r["name"]).lower()))]
        if not name or not cands or any(str(r["id"]) in allocated for r in cands):
            continue
        work = next((w for e, w in EQUIP_WORK if re.search(e, name, re.I)), None)
        if not work:
            continue
        scored = []
        for a in acts:
            if a.get("edited"):
                continue
            n = sum(1 for b in a.get("boq_ids") or [] if re.search(work, str((lines.get(str(b)) or {}).get("description") or ""), re.I))
            if n:
                scored.append((n, a))
        if not scored:
            continue
        res = sorted(cands, key=lambda r: not r["own"])[0]
        for _, a in sorted(scored, key=lambda x: -x[0])[:3]:
            a.setdefault("allocations", []).append(dict(resource_id=str(res["id"]), quantity=1))
            notes.append(dict(code="equipment_allocated", ref=str(a["id"]), message=f"{name}: 1 {res['name']} allocated to {a['id']} "
                              f"({a.get('title') or ''})"[:200] + " - its lines are this equipment's work; review the allocation"))
        allocated.add(str(res["id"]))
    return notes


DOC_DURATION = re.compile(r"((?:duration|total)\s*:?\s*)(\d{1,3})(\s*(?:working\s+)?days?)", re.I)


def align_documents(model: dict) -> list[dict]:
    """C4: the canonical revision is the programme. A narrative line that states a package's duration ('Mobilisation ...
    Duration: 10 working days') differently from the programme is corrected to the programme's
    figure, the same lines document_findings reads; each correction is recorded. Edited documents are reported only."""
    notes = []
    dur = {str(a["id"]): int(a["duration_days"]) for a in model.get("activities") or []
           if not a.get("spans") and isinstance(a.get("duration_days"), (int, float))}
    keyw = {str(a["id"]): [w.lower() for w in re.findall(r"[A-Za-z]{5,}", str(a.get("element") or a.get("title") or ""))[:3]]
            for a in model.get("activities") or [] if str(a["id"]) in dur}
    edited = set(model.get("documents_edited") or [])
    for doc, text in list((model.get("documents") or {}).items()):
        if not isinstance(text, str) or not text.strip():
            continue
        out, current, changed = [], None, False
        for line in text.splitlines(keepends=True):
            low = line.lower()
            hit = next((k for k in keyw if k.lower() in low or (keyw[k] and sum(w in low for w in keyw[k]) >= min(2, len(keyw[k])))), None)
            if hit and not re.search(r"\d+\s*(?:working\s+)?days?", line):
                current = hit
                out.append(line)
                continue
            k = hit or current
            m = DOC_DURATION.search(line)
            if m and k and int(m.group(2)) != dur[k] and len(DOC_DURATION.findall(line)) == 1:
                if doc in edited:
                    notes.append(dict(code="document_duration", ref=k, message=f"{doc}: states {m.group(2)} working days for {k} (edited by a "
                                      f"person, not changed); the programme has {dur[k]}"))
                else:
                    line = line[:m.start(2)] + str(dur[k]) + line[m.end(2):]
                    changed = True
                    notes.append(dict(code="document_duration_aligned", ref=k, message=f"{doc}: {k} duration corrected from {m.group(2)} "
                                      f"to {dur[k]} working days, the programme's figure"))
            out.append(line)
        if changed:
            model["documents"][doc] = "".join(out)
    return notes


def programme_settled(model: dict, ctx: dict) -> bool:
    """A programme that only its documents need rewriting for: the same bill (no line added or removed), every line in
    exactly one package, and every work package with a method statement and a duration."""
    _, changes = reconcile(model, ctx)
    if changes["added"] or changes["removed"]:
        return False
    lines = {str(b["id"]) for b in ctx.get("boq") or [] if b.get("kind") != "percent"}
    seen = [str(x) for a in model.get("activities") or [] for x in a.get("boq_ids") or []]
    if sorted(seen) != sorted(lines):
        return False
    return all(str(a.get("methodology") or "").strip() and (a.get("duration_days") not in (None, "") or a.get("productivity"))
               for a in model.get("activities") or [] if not a.get("spans"))


def programme_digest(model: dict) -> str:
    """What a narrative document is written against: every work package's lines, duration and logic."""
    return digest(sorted((str(a["id"]), a.get("duration_days"), sorted(map(str, a.get("boq_ids") or [])),
                          sorted((str(p["id"]) if isinstance(p, dict) else str(p), (p.get("type") if isinstance(p, dict) else "FS"),
                                  (p.get("lag") if isinstance(p, dict) else 0)) for p in a.get("predecessors") or []))
                         for a in model.get("activities") or [] if not a.get("spans")))


NOT_USED = re.compile(r"(not\s+(?:required|assigned|needed|used|deployed)|no\s+(?:mechanical\s+)?(?:equipment|plant)\s+(?:is\s+)?(?:assigned|required))", re.I)


def document_findings(model: dict, schedule: list[dict], resources: dict, lines: dict | None = None) -> list[tuple[str, str, str]]:
    """What the narrative documents say against the canonical revision: a resource said to be unused in one place and used
    in another; a person listed twice in one list; a package duration stated differently from the programme."""
    out = []
    docs = {k: str(v or "") for k, v in (model.get("documents") or {}).items()}
    docs["work packages"] = " ".join(str(a.get("methodology") or "") for a in model.get("activities") or [])
    for r in resources.values():
        name = str(r.get("name") or "")
        if len(name) < 4:
            continue
        rx = re.compile(re.escape(name), re.I)
        unused = [k for k, t in docs.items() for sent in re.split(r"(?<=[.;])\s+|\n", t) if rx.search(sent) and NOT_USED.search(sent)]
        used = [k for k, t in docs.items() for sent in re.split(r"(?<=[.;])\s+|\n", t) if rx.search(sent) and not NOT_USED.search(sent)
                and re.search(r"\b(use[ds]?|lift|hoist|handl|deploy|allocat|operat|place)", sent, re.I)]
        if unused and used:
            out.append(("resource_inconsistent", f"{name}: '{unused[0]}' says it is not used; '{used[0]}' plans with it - one allocation "
                        "must hold across the proposal", str(r.get("id"))))
        for k, t in docs.items():
            for line in t.splitlines():
                if r.get("kind") == "person" and len(rx.findall(line)) > 1:
                    out.append(("duplicate_listing", f"{name} is listed more than once in one line of {k}", str(r.get("id"))))
                    break
    dur = {x["id"]: x["duration"] for x in schedule if not x.get("spans")}
    acts = [a for a in model.get("activities") or [] if str(a["id"]) in dur]
    keyw = {str(a["id"]): [w.lower() for w in re.findall(r"[A-Za-z]{5,}", str(a.get("element") or a.get("title") or ""))[:3]] for a in acts}
    seen = set()
    for doc, t in docs.items():
        if doc == "work packages":
            continue
        current = None
        for line in t.splitlines():
            low = line.lower()
            hit = next((k for k in keyw if k.lower() in low or (keyw[k] and sum(w in low for w in keyw[k]) >= min(2, len(keyw[k])))), None)
            if hit and not re.search(r"\d+\s*(?:working\s+)?days?", line):
                current = hit
                continue
            m = re.search(r"(?:duration|total)\s*:?\s*(\d{1,3})\s*(?:working\s+)?days?", line, re.I)
            k = hit or current
            if m and k and int(m.group(1)) != dur[k] and (doc, k) not in seen:
                seen.add((doc, k))
                out.append(("document_duration", f"{DOCUMENTS.get(doc, doc)}: states {m.group(1)} working days for {k}; the programme has {dur[k]}", k))
    for a in acts:  # a line's duration stated in a document against the package's own basis
        for x in line_plan(a, lines or {}):
            st = _stem(re.findall(r"[A-Za-z]{4,}", x["label"])[0]) if re.findall(r"[A-Za-z]{4,}", x["label"]) else None
            if not st:
                continue
            for doc, t in docs.items():
                if doc == "work packages":
                    continue
                for sent in re.split(r"(?<=[.;])\s+|\n|\(", t):
                    m = re.search(r"\b([A-Za-z]{4,})\s+(?:excavation\s+|works?\s+)?(?:will\s+|would\s+)?(?:take|takes|requires?|lasts?)\s+(\d{1,3})\s*(?:working\s+)?days?", sent, re.I)
                    if m and _stem(m.group(1)) == st and int(m.group(2)) != x["days"] and (doc, x["label"]) not in seen:
                        seen.add((doc, x["label"]))
                        out.append(("document_duration", f"{DOCUMENTS.get(doc, doc)}: {x['label'].lower()} takes {m.group(2)} working days; the "
                                    f"package's basis gives {x['days']} ({x['qty']:g} {x['unit']} at {x['rate']:g}/day)", str(a["id"])))
    return out


def link_class(pred: dict, succ: dict, link: dict) -> str:
    """Hard, soft or conditional (GPT build 5 review). A class the agent or a person set on the link wins; otherwise:
    hard where either side is curing, inspection, testing, commissioning, handover or a statutory step; conditional where
    the overlap needs separate work fronts — separate buildings/bills, or building services against the building trades;
    soft where trades follow each other within the same building."""
    if link.get("class") in ("hard", "soft", "conditional"):
        return link["class"]
    t = f"{pred.get('title', '')} || {succ.get('title', '')}"
    if HARD_LINK.search(t):
        return "hard"
    if (pred.get("bill") or "") != (succ.get("bill") or "") or bool(SERVICES.search(pred.get("title", ""))) != bool(SERVICES.search(succ.get("title", ""))):
        return "conditional"
    return "soft"


def fast_track(model: dict, ctx: dict, limit: int, rounds: int = 40) -> list[str]:
    """Deterministic compression to the time for completion, the planner's standard technique: on the critical path, the
    finish-to-start link with the longest predecessor is overlapped — the successor starts when the predecessor is half
    complete (SS) and finishes no earlier than a quarter of its own duration after it (FF). Repeated until the programme
    fits or no critical finish-to-start link is left. Links a person edited are never touched; every overlap is recorded
    on the package and listed to authorise. Returns the notes."""
    import math
    by = {a["id"]: a for a in model.get("activities") or []}
    notes = []
    for _ in range(rounds):
        r = examine(model, ctx)
        if r["working_days"] is None or r["working_days"] <= limit:
            break
        sched = {x["id"]: x for x in r["schedule"]}
        crit = {k for k, x in sched.items() if x.get("critical")}
        best = None
        for k in crit:
            a = by.get(k)
            if not a or a.get("edited") or a.get("spans"):
                continue
            for link in a.get("predecessors") or []:
                p = by.get(link["id"])
                if (link.get("type", "FS") == "FS" and p is not None and link["id"] in crit and not p.get("spans")
                        and (p.get("duration_days") or 0) >= 4 and (a.get("duration_days") or 0) >= 1
                        and link_class(p, a, link) != "hard"):
                    if best is None or p["duration_days"] > best[2]["duration_days"]:
                        best = (a, link, p)
        if best is None:
            break
        a, link, p = best
        cls = link_class(p, a, link)
        ss, ff = math.ceil(p["duration_days"] / 2), math.ceil(a["duration_days"] / 4)
        a["predecessors"] = [x for x in a["predecessors"] if x is not link] + [
            dict(id=p["id"], type="SS", lag=ss + int(link.get("lag") or 0), **{"class": cls}), dict(id=p["id"], type="FF", lag=ff, **{"class": cls})]
        why = ("separate work fronts are needed: the trades work in different areas or buildings at the same time"
               if cls == "conditional" else "the following trade starts behind the first, area by area")
        note = (f"{a.get('title', a['id'])} overlaps {p.get('title', p['id'])} ({cls} dependency — {why}): starts {ss} working days "
                f"after it starts, finishes at least {ff} days after it finishes (fast-tracked to meet the time for completion)")
        a.setdefault("logic_notes", []).append(note)
        notes.append(note)
    return notes


def approvable(result: dict) -> bool:
    """Approval authorises the assumptions and commitments and accepts the open attention items, which are recorded
    with it. Only blocking findings prevent it."""
    return result["working_days"] is not None and not any(f["severity"] == "blocking" for f in result["findings"])
