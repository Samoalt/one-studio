"""Technical scope intelligence (specialist C04): extends the technical engine (technical.py / technical_studio.py),
does not replace it. Deterministic, from the tender's structural bill, its requirements and the company's resources.

    applicability(ctx)                -> which technical documents a tender of this kind needs (construction or not)
    disciplines(ctx)                  -> the specialist trades the bill contains, with their lines and the inspection,
                                         testing and commissioning points a method statement must cover
    procurement(ctx, result=None)     -> long-lead items from the bill, with the programme activity that installs them
    resource_register(ctx, model)     -> company resources verified / claimed / selected, and additions to be acquired
    gantt_pdf(result, title)          -> the programme as a bar chart (PDF bytes), critical activities marked
    package(ctx, model, result)       -> all of the above as one structured record (studio.technical-scope.v1)

Standards named below are those commonly applied to each trade in East African practice; each is labelled
"confirm against the specification" - the tender's own specification governs.
"""
import io
import re

import pymupdf as fitz

SCHEMA = "studio.technical-scope.v1"

DISCIPLINES = [
    ("medical_gases", "Medical gas pipeline systems", r"medical\s*gas|oxygen|nitrous|vacuum\s*(?:plant|pump|point|outlet)|\bmgps\b|manifold|"
     r"gas\s*outlet|zone\s*valve|area\s*alarm|medical\s*air",
     ["Pipework cleanliness, brazing under nitrogen purge and pressure tests before concealment",
      "Cross-connection, flow and purity tests at every terminal unit before handover",
      "Alarm and zone-valve function tests; certified by a competent authorised person",
      "Commonly applied: ISO 7396-1 / HTM 02-01 (confirm against the specification)"]),
    ("hvac", "Heating, ventilation and air conditioning", r"\bhvac\b|air\s*handling|\bahu\b|chiller|fan\s*coil|ductwork|diffuser|"
     r"air\s*condition|ventilation|split\s*unit|\bvrf\b|\bvrv\b|hepa",
     ["Duct leakage tests and cleanliness before ceilings close",
      "Air balancing: air-change rates and pressure cascades in theatres, ICU and isolation rooms",
      "HEPA filter integrity tests where clean rooms are specified; commissioning records",
      "Commonly applied: HTM 03-01 for health-care ventilation (confirm against the specification)"]),
    ("theatre", "Operating theatres and critical care", r"theatre|operating\s*(?:room|table|light)|\bicu\b|\bhdu\b|scrub|recovery\s*room|"
     r"pendant|isolation\s*room",
     ["Sequence with medical gases, HVAC and electrical: pendants and lights after first-fix services",
      "Infection-control measures during works near occupied clinical areas",
      "Room validation (air, lighting, medical gas) before handover"]),
    ("fire", "Fire protection", r"fire\s*(?:protection|fighting|alarm|hydrant|hose)|hose\s*reel|sprinkler|extinguisher|smoke\s*detect|"
     r"fire\s*detect|hydrant",
     ["Hydrostatic pressure test of fire mains and hose reels; flow test at the most remote point",
      "Detection and alarm cause-and-effect tests", "Commonly applied: BS EN 671 hose reels, BS 5839 detection (confirm against the specification)"]),
    ("electrical", "Electrical installations", r"lighting|power\s*install|distribution\s*board|cable|switchgear|socket|\blv\b|"
     r"transformer|generator|ups\b|earthing|lightning",
     ["Insulation resistance, continuity, polarity and earth-fault-loop tests; RCD tests",
      "Earth electrode resistance; lightning protection continuity",
      "Commonly applied: BS 7671 wiring regulations, BS EN 62305 lightning protection (confirm against the specification)"]),
    ("plumbing", "Plumbing, drainage and water storage", r"plumbing|drainage|sanitary|water\s*(?:tank|storage|supply)|booster|"
     r"manhole|soil\s*pipe|waste\s*pipe|gully|septic|soak\s*pit",
     ["Pressure tests of water services; disinfection before use", "Air or water tests of drainage before backfilling",
      "Pump commissioning and tank level controls"]),
    ("ict", "Structured cabling and low-current systems", r"structured\s*cabling|data\s*point|\bcat\s*6|fibre|pava|public\s*address|cctv|"
     r"nurse\s*call|access\s*control", ["Cable certification tests per link", "System commissioning (PA/VA, nurse call, CCTV) with records"]),
    ("lifts", "Lifts", r"\blift\b|elevator|dumb\s*waiter", ["Factory acceptance; installation by the manufacturer's agent; statutory inspection"]),
    ("structure", "Structural concrete and steel", r"reinforced\s*concrete|concrete\s*(?:grade|class|c\d\d)|formwork|reinforcement|"
     r"high\s*yield|steel\s*(?:beam|column|frame)",
     ["Cube tests per pour; slump at placement; reinforcement inspection before every pour",
      "Formwork striking times; curing", "Commonly applied: BS 8110 / EN 1992 (confirm against the specification)"]),
]
LONG_LEAD = [
    ("generator", r"generat(?:or|ing\s*set)|genset"), ("transformer", r"transformer"), ("switchgear", r"switchgear|\bmcc\b|main\s*(?:switch|distribution)\s*board"),
    ("lift", r"(?<!excavation for )\b(?:passenger|bed|goods|hospital)?\s*lift\b(?!\s*(?:shaft|pit|base|motor\s*room))|elevator"), ("air handling", r"air\s*handling|\bahu\b|chiller"), ("medical gas plant", r"manifold|vacuum\s*plant|"
     r"medical\s*air\s*(?:plant|compressor)|oxygen\s*(?:plant|concentrator)"), ("pumps", r"booster\s*(?:pump|set)|fire\s*pump|pump\s*set"),
    ("theatre equipment", r"operating\s*(?:table|light)|pendant"), ("water storage", r"(?:pressed\s*steel|sectional)\s*(?:water\s*)?tank"),
    ("aluminium glazing", r"aluminium\s*(?:window|door|curtain|glazing|partition)"), ("solar", r"solar\s*(?:panel|pv|water\s*heater)"),
    ("UPS", r"\bups\b"), ("fire detection panel", r"fire\s*(?:alarm|detection)\s*(?:control\s*)?panel"),
]
CONSTRUCTION = re.compile(r"construct|erection|building|works|renovat|rehabilit|road|bridge|civil|install", re.I)
NON_WORKS = re.compile(r"\bsupply\s+(?:and\s+delivery\s+)?of\b|\bconsultancy\b|\bservices?\s+for\b|\bprovision\s+of\s+(?!.*works)|"
                       r"\bhire\s+of\b|\bcleaning\s+services\b|\bsecurity\s+services\b|\bcatering\b", re.I)


def _lines(ctx):
    return [b for b in ctx.get("boq") or [] if b.get("row_class") not in ("descriptive", "instruction")]


def applicability(ctx: dict) -> dict:
    """A construction tender gets the full technical proposal; a supply, services or consultancy tender gets the
    documents its own requirements ask for (never a construction programme it does not need)."""
    title = ctx.get("tender") or ""
    measured = [b for b in _lines(ctx) if b.get("kind") == "measured"]
    reqs = " ".join(r.get("text") or "" for r in ctx.get("requirements") or [])
    works = bool(measured) and (CONSTRUCTION.search(title) or len(measured) >= 10)
    asked = set(ctx.get("required_documents") or [])
    if works:
        kind, docs = "works", sorted(asked | {"methodology", "programme", "mobilisation", "organisation", "resources", "quality", "safety",
                                              "environment", "risk", "handover", "procurement"})
        why = f"{len(measured)} measured bill items: a works contract"
    elif NON_WORKS.search(title) or not measured:
        kind = "supply" if re.search(r"\bsupply|deliver", title, re.I) else "services"
        docs = sorted(asked | ({"delivery schedule", "quality"} if kind == "supply" else {"methodology", "work plan", "staffing"}))
        docs = [d for d in docs if d not in ("mobilisation", "handover") or d in asked]
        why = f"No measured works{' and the title reads as ' + kind if NON_WORKS.search(title) else ''}: construction documents only where the tender asks"
    else:
        kind, docs, why = "works", sorted(asked | {"methodology", "programme"}), "Few measured items: the documents the tender asks for"
    return dict(kind=kind, documents=docs, reason=why, asked=sorted(asked), not_applicable=sorted(
        {"programme", "mobilisation", "handover", "procurement"} - set(docs)) if kind != "works" else [], requirements_read=bool(reqs))


def disciplines(ctx: dict) -> list[dict]:
    """The specialist trades in this bill (by its own descriptions and bill names) with their lines."""
    out = []
    lines = _lines(ctx)
    for key, name, rx, points in DISCIPLINES:
        hit = [b for b in lines if re.search(rx, f"{b.get('bill') or ''} {b.get('element') or ''} {b.get('description') or ''}", re.I)]
        if hit:
            bills = sorted({b.get("bill") or "General" for b in hit})
            out.append(dict(key=key, name=name, lines=len(hit), boq_ids=[b["id"] for b in hit][:400], bills=bills[:12],
                            value=round(sum(b.get("amount") or 0 for b in hit), 2) if any(b.get("amount") for b in hit) else None,
                            method_points=points))
    return sorted(out, key=lambda d: -d["lines"])


def procurement(ctx: dict, result: dict | None = None, model: dict | None = None) -> list[dict]:
    """Long-lead items the bill names, with the work package that installs them and the day it starts, so the order
    is placed in time. Lead times are the supplier's to confirm: none is invented here."""
    acts = {}
    for a in (model or {}).get("activities") or []:
        for i in a.get("boq_ids") or []:
            acts.setdefault(str(i), a)
    sched = {str(x["id"]): x for x in (result or {}).get("schedule") or []}
    out = []
    for key, rx in LONG_LEAD:
        hit = [b for b in _lines(ctx) if re.search(rx, b.get("description") or "", re.I)]
        if not hit:
            continue
        pk = [acts.get(str(b["id"])) for b in hit if acts.get(str(b["id"]))]
        first = min((sched[str(a["id"])] for a in pk if str(a["id"]) in sched), key=lambda x: x["early_start"], default=None)
        out.append(dict(item=key, lines=[dict(id=b["id"], ref=b.get("ref"), description=(b.get("description") or "")[:120], qty=b.get("qty"),
                                              unit=b.get("unit"), bill=b.get("bill")) for b in hit][:20],
                        installed_by=first["title"] if first else None, install_start_day=first["early_start"] + 1 if first else None,
                        install_start=first.get("start") if first else None, critical=bool(first and first.get("critical")),
                        lead_time="to be confirmed by the supplier",
                        action=("Order so that delivery precedes " + (f"'{first['title']}' (day {first['early_start'] + 1})" if first
                                                                    else "the installing work package") + "; confirm the lead time")))
    return out


def resource_register(ctx: dict, model: dict | None = None) -> dict:
    """What the company has and can prove, what it claims, who is selected, and what must be acquired."""
    people, plant = [], []
    for r in ctx.get("resources") or []:
        if r.get("kind") == "person":
            people.append(dict(name=r["name"], role=r.get("role"), selected=r.get("selected"),
                               state="selected" if r.get("selected") else "available"))
        elif r.get("kind") == "equipment":
            ev, cl = r.get("evidenced") or 0, r.get("claimed") or 0
            plant.append(dict(name=r["name"], claimed=cl, evidenced=ev, owned=r.get("owned"), hired=r.get("hired"),
                              state="verified" if ev and ev >= cl else "partly verified" if ev else "claimed, no evidence"))
    acquire = [dict(name=p.get("name"), quantity=p.get("quantity"), basis=p.get("basis"), state="to be acquired (hire)")
               for p in (model or {}).get("proposed_resources") or []]
    return dict(people=people, equipment=plant, to_acquire=acquire,
                counts=dict(verified=sum(1 for p in plant if p["state"] == "verified"),
                            unproven=sum(1 for p in plant if p["state"] != "verified"), to_acquire=len(acquire)))


def deployment(ctx: dict, model: dict | None, result: dict | None) -> list[dict]:
    """Equipment deployment from the programme: for each item, the work packages it serves with their days, the first
    and last working day on site, the most units needed at once, what the company can prove, and the shortfall that
    the proposed hire covers. Deterministic, from the engine's own allocations and schedule."""
    sched = {str(x["id"]): x for x in (result or {}).get("schedule") or []}
    res = {str(r["id"]): r for r in (ctx or {}).get("resources") or [] if r.get("kind") == "equipment"}
    res.update({str(p["id"]): dict(p, kind="equipment", evidenced=0, proposed=True) for p in (model or {}).get("proposed_resources") or []})
    uses = {}
    for a in (model or {}).get("activities") or []:
        x = sched.get(str(a["id"]))
        if not x:
            continue
        for al in a.get("allocations") or []:
            rid = str(al.get("resource_id"))
            if rid in res:
                uses.setdefault(rid, []).append(dict(package=x["id"], title=x["title"], start_day=x["early_start"] + 1, finish_day=x["early_finish"],
                                                     start=x.get("start"), finish=x.get("finish"), units=float(al.get("quantity") or 1),
                                                     critical=bool(x.get("critical"))))
    out = []
    for rid, us in uses.items():
        ev = []
        for u in us:
            ev += [(u["start_day"] - 1, u["units"]), (u["finish_day"], -u["units"])]
        load = peak = 0.0
        for _, d in sorted(ev):
            load += d
            peak = max(peak, load)
        r = res[rid]
        have = r.get("evidenced") or 0
        out.append(dict(item=r.get("name"), resource_id=rid, proposed_hire=bool(r.get("proposed")), evidenced=have, claimed=r.get("claimed"),
                        peak_units=peak, first_day=min(u["start_day"] for u in us), last_day=max(u["finish_day"] for u in us),
                        shortfall=max(0.0, peak - have) if not r.get("proposed") else None, packages=sorted(us, key=lambda u: u["start_day"])))
    return sorted(out, key=lambda x: x["first_day"])


def gantt_pdf(result: dict, title: str = "Work programme") -> bytes | None:
    """The programme as a bar chart on A4 landscape pages: one bar per work package from its start day for its
    duration, critical activities in a darker colour, working days on the scale. None when there is no programme."""
    sched = [x for x in (result or {}).get("schedule") or [] if not x.get("spans")]
    if not sched:
        return None
    total = max(x["early_finish"] for x in sched) or 1
    doc = fitz.open()
    W, H, left, right, top, row = 842, 595, 230, 30, 70, 15
    per = int((H - top - 50) / row)
    green, crit, grey = (0.33, 0.62, 0.47), (0.08, 0.24, 0.20), (0.85, 0.87, 0.86)
    for start in range(0, len(sched), per):
        pg = doc.new_page(width=W, height=H)
        pg.insert_text((30, 34), title, fontsize=13, fontname="hebo")
        pg.insert_text((30, 50), f"{total} working days · critical path in dark green · day 1 = commencement", fontsize=8, color=(0.35, 0.4, 0.38))
        scale = (W - left - right) / total
        step = max(1, round(total / 12 / 5) * 5) or 1
        for d in range(0, total + 1, step):
            x = left + d * scale
            pg.draw_line((x, top - 6), (x, H - 40), color=grey, width=0.4)
            pg.insert_text((x - 6, top - 9), str(d), fontsize=6.5, color=(0.35, 0.4, 0.38))
        for i, x in enumerate(sched[start:start + per]):
            y = top + i * row
            label = f"{x['id']} {x['title']}"[:48]
            pg.insert_text((30, y + 10), label, fontsize=7.5, fontname="hebo" if x.get("critical") else "helv")
            x0 = left + x["early_start"] * scale
            x1 = max(x0 + 1.5, left + x["early_finish"] * scale)
            pg.draw_rect(fitz.Rect(x0, y + 2, x1, y + 12), color=None, fill=crit if x.get("critical") else green)
            if x.get("float"):
                pg.draw_rect(fitz.Rect(x1, y + 6, x1 + x["float"] * scale, y + 8), color=None, fill=grey)
            pg.insert_text((x1 + 3, y + 10), f"{x['duration']}d", fontsize=6.5, color=(0.35, 0.4, 0.38))
    buf = io.BytesIO(doc.tobytes(garbage=3, deflate=True))
    return buf.getvalue()


def package(ctx: dict, model: dict | None, result: dict | None) -> dict:
    """The technical scope record for the Draft Factory (structured; rendering is separate)."""
    return dict(schema=SCHEMA, applicability=applicability(ctx), disciplines=disciplines(ctx), procurement=procurement(ctx, result, model),
                resources=resource_register(ctx, model), deployment=deployment(ctx, model, result), programme=dict(working_days=(result or {}).get("working_days"),
                                                                         activities=len((result or {}).get("schedule") or []),
                                                                         critical=[x["id"] for x in (result or {}).get("schedule") or [] if x.get("critical")]),
                gantt_available=bool((result or {}).get("schedule")))
