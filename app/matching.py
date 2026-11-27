"""Requirement Matching (2.4): rank company records against the tender's qualification criteria.

Deterministic. Each candidate gets explicit checks — met / not met / unknown — so a recommendation always says
which criteria it meets and what evidence is still outstanding. Ranking is driven by the criteria, not by size:
a contract below the minimum value ranks below one that meets it however large either is.
"""
import re

from . import binding

BUILDING = {"building", "buildings", "apartment", "apartments", "residential", "housing", "units", "market", "markets",
            "school", "classroom", "hospital", "office", "offices", "block", "storey", "complex", "mall", "hostel",
            "stalls", "commercial", "estate", "flats", "maisonettes", "church", "hall", "library", "plaza"}
ROADS = {"road", "roads", "highway", "bitumen", "tarmac", "pavement", "bridge", "bridges", "culvert"}
WATER = {"water", "sewer", "sewerage", "dam", "pipeline", "borehole", "irrigation", "drainage"}
CLASSES = {"building works": BUILDING, "roads and bridges": ROADS, "water and sanitation": WATER}
STOP = {"proposed", "construction", "of", "the", "in", "and", "county", "constituency", "works", "project", "for",
        "at", "a", "to", "modern", "new", "phase", "completion", "contract", "tender", "supply"}


def words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (t or "").lower())} - STOP


def scope_class(text: str) -> str | None:
    w = words(text)
    best = max(CLASSES.items(), key=lambda kv: len(w & kv[1]))
    return best[0] if w & best[1] else None


def _year(v) -> int | None:
    m = re.findall(r"(19|20)(\d{2})", str(v or ""))
    return int(m[-1][0] + m[-1][1]) if m else None


def _rule(crits, category):
    """Merge the tender's criteria in one category into one rule (strictest value wins)."""
    r = {"min_value": None, "count": None, "period_years": None, "scope": [], "texts": [], "ids": []}
    for c in crits:
        if c.category != category:
            continue
        rule = c.rule or {}
        for k in ("min_value", "count"):
            if rule.get(k):
                r[k] = max(r[k] or 0, rule[k])
        if rule.get("period_years"):
            r["period_years"] = min(r["period_years"] or 99, rule["period_years"])
        r["scope"] += rule.get("scope") or []
        r["texts"].append(c.requirement)
        r["ids"].append(c.id)
    return r


def assess_projects(facts, crits, tender_title: str, closing_year: int | None) -> list[dict]:
    """Every project in the Company Master, assessed against the specific-experience criteria, best first."""
    rule = _rule(crits, "experience")
    tender_class = scope_class(" ".join(rule["scope"]) + " " + (tender_title or ""))
    tender_words = words(" ".join(rule["scope"]) + " " + (tender_title or ""))
    out = []
    for name, p in binding.projects(facts).items():
        value = binding.num(p.get("contract_value") or p.get("value") or p.get("amount"))
        end = _year(p.get("completion_year") or p.get("completion_date") or p.get("end_year") or p.get("end_date"))
        role = str(p.get("role") or p.get("role_of_tenderer") or "")
        text = " ".join([name, str(p.get("scope", "")), str(p.get("description", ""))])
        checks = []
        if rule["min_value"]:
            checks.append(("Contract value", "unknown" if value is None else "met" if value >= rule["min_value"] else "not_met",
                           f"KES {value:,.2f} vs minimum KES {rule['min_value']:,.0f}" if value is not None else "Value not on file"))
        elif value is not None:
            checks.append(("Contract value", "info", f"KES {value:,.2f} (the tender sets no minimum on file)"))
        if rule["period_years"] and closing_year:
            since = closing_year - rule["period_years"]
            checks.append(("Completion period", "unknown" if end is None else "met" if end >= since else "not_met",
                           f"Completed {end}; must be within the last {rule['period_years']} years (since {since})" if end else "Completion year not on file"))
        elif end:
            checks.append(("Completion period", "info", f"Completed {end}"))
        cls = scope_class(text)
        overlap = words(text) & tender_words
        if tender_class:
            checks.append(("Relevant scope", "met" if cls == tender_class else "unknown" if cls is None else "not_met",
                           f"{cls or 'scope not classified'} vs tender: {tender_class}" + (f" (shared terms: {', '.join(sorted(overlap)[:4])})" if overlap else "")))
        checks.append(("Contractor's role", "met" if re.search(r"prime|main|sole", role, re.I) else "unknown" if not role else "partial",
                       role or "Role not on file"))
        has_cert = any(re.search(r"certificate|completion", k) for k in p if not k.startswith("_"))
        checks.append(("Supporting evidence", "met" if has_cert else "unknown",
                       "Completion certificate on file" if has_cert else "Upload the completion certificate or contract"))
        met = sum(1 for c in checks if c[1] == "met")
        bad = sum(1 for c in checks if c[1] == "not_met")
        score = 10 * met - 25 * bad + 3 * len(overlap) + (value or 0) / 1e11
        out.append({"name": name, "value": value, "completion_year": end, "role": role, "scope_class": cls,
                    "checks": [{"criterion": c[0], "result": c[1], "detail": c[2]} for c in checks],
                    "met": met, "not_met": bad, "score": score, "criteria_ids": rule["ids"]})
    out.sort(key=lambda a: -a["score"])
    return out


def project_count(crits) -> int:
    return int(_rule(crits, "experience")["count"] or 3)


def similarity(a: dict) -> str:
    """'Description of the similarity' from the assessment — record facts only, no invented scope."""
    parts = []
    if a.get("scope_class"):
        parts.append(a["scope_class"].capitalize())
    for c in a["checks"]:
        if c["criterion"] in ("Contract value", "Completion period") and c["result"] in ("met", "info"):
            parts.append(c["detail"] + (" — met" if c["result"] == "met" else ""))
    if a.get("role"):
        parts.append(a["role"])
    return "; ".join(parts)


def _people(facts) -> dict:
    out: dict = {}
    for f in facts:
        if f.entity_type == "person":
            p = out.setdefault(f.entity_name.strip(), {"_ids": []})
            p.setdefault(f.attribute, f.value)
            p["_ids"].append(f.id)
    return out


def assess_people(role: str, requirement: str, rule: dict, facts) -> list[dict]:
    """Everyone in the Company Master, assessed for one role, best first."""
    role_w = words(role) - {"key", "staff", "proposed", "personnel"}
    quals = [q for q in (rule or {}).get("qualifications") or [] if q]
    min_years = (rule or {}).get("min_years")
    out = []
    for name, p in _people(facts).items():
        own_role = " ".join(str(p.get(k, "")) for k in ("role", "designation", "position"))
        qual_text = " ".join(str(p.get(k, "")) for k in ("qualification", "qualifications", "academic_qualifications",
                                                         "professional_qualifications", "professional_registration", "education"))
        yrs = binding.num(p.get("years_experience"))
        checks = []
        rm = role_w & words(own_role)
        checks.append(("Role", "met" if rm else "unknown", own_role.strip() or "Role not on file"))
        for q in quals:
            qw = words(q) - {"degree"} or words(q)
            hit = qw and (qw <= words(qual_text) or ("degree" in q.lower() and re.search(r"\b(bsc|b\.sc|degree|bachelor|beng|b\.eng|msc|master)", qual_text, re.I)
                                                    and (words(q) - {"degree", "relevant"}) <= words(qual_text)))
            checks.append((f"Qualification: {q}", "met" if hit else "unknown" if not qual_text.strip() else "not_met",
                           qual_text.strip() or "Qualifications not on file — upload the CV and certificates"))
        if min_years:
            checks.append(("Experience", "unknown" if yrs is None else "met" if yrs >= min_years else "not_met",
                           f"{yrs:g} years vs minimum {min_years:g}" if yrs is not None else "Years of experience not on file"))
        met = sum(1 for c in checks if c[1] == "met")
        bad = sum(1 for c in checks if c[1] == "not_met")
        score = 10 * met - 25 * bad + 6 * len(rm) + (yrs or 0) / 10
        out.append({"name": name, "score": score, "met": met, "not_met": bad, "role": own_role.strip(),
                    "checks": [{"criterion": c[0], "result": c[1], "detail": c[2]} for c in checks]})
    out.sort(key=lambda a: -a["score"])
    return out


def summary(a: dict) -> str:
    met = [c["criterion"] for c in a["checks"] if c["result"] == "met"]
    open_ = [c["criterion"] for c in a["checks"] if c["result"] in ("unknown", "not_met")]
    return (f"Meets: {', '.join(met)}" if met else "No criteria confirmed from records") + \
        (f". To confirm: {', '.join(open_)}" if open_ else "")


def equipment_rows(facts, crits, columns: list[str]) -> tuple[list[dict], list[str]]:
    """Equipment schedule rows: each required item matched to owned equipment in the Company Master."""
    inv: dict = {}
    for f in facts:
        if f.entity_type == "equipment":
            e = inv.setdefault(f.entity_name.strip(), {"_ids": []})
            e.setdefault(f.attribute, f.value)
            e["_ids"].append(f.id)
    rows, refs = [], []
    for c in [c for c in crits if c.category == "equipment"]:
        hit = max(inv.items(), key=lambda kv: len(words(kv[0]) & words(c.subject)), default=None)
        name, e = hit if hit and words(hit[0]) & words(c.subject) else (None, {})
        row = {}
        for col in columns:
            lc = col.lower()
            if "item" in lc:
                row[col] = c.subject + (f" (required: {c.rule.get('quantity')})" if (c.rule or {}).get("quantity") else "")
            elif "manufacturer" in lc:
                row[col] = str(e.get("manufacturer") or e.get("make") or "")
            elif "model" in lc:
                row[col] = str(e.get("model") or "")
            elif "capacity" in lc:
                row[col] = str(e.get("capacity") or "")
            elif "year" in lc:
                row[col] = str(e.get("year_of_manufacture") or e.get("year") or "")
            elif "location" in lc:
                row[col] = str(e.get("location") or "")
            elif "source" in lc:
                row[col] = "Owned" if name and re.search(r"own", str(e.get("ownership", "owned")), re.I) else ("" if not name else str(e.get("ownership")))
            else:
                row[col] = ""
        rows.append(row)
        refs += [f"fact:{i}" for i in e.get("_ids", [])]
    return rows, refs
