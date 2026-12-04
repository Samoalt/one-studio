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


def project_attribution(facts, cv_docs: set | None = None) -> dict:
    """project name -> {attribution: company | individual, person, share_pct, verified, added_by_customer}. Experience a
    person gained (read from their CV, or recorded against a person) is theirs, not the company's; a JV contract counts
    only at the company's participation share; a project the customer typed is unverified until its evidence is read."""
    cv_docs = cv_docs or set()
    out: dict = {}
    for f in facts:
        if f.entity_type != "project":
            continue
        a = out.setdefault(f.entity_name.strip(), dict(attribution="company", person=None, share_pct=None, verified=False,
                                                       added_by_customer=False, docs=set()))
        if getattr(f, "document_id", None):
            a["docs"].add(f.document_id)
        if getattr(f, "method", "") == "customer_added":
            a["added_by_customer"] = True
        elif getattr(f, "document_id", None) or getattr(f, "review_status", "") in ("verified",):
            a["verified"] = True
        if f.attribute in ("attribution", "held_by", "individual", "person") and str(f.value).strip():
            if f.attribute == "attribution" and str(f.value).strip().lower() == "company":
                continue
            a["attribution"], a["person"] = "individual", (str(f.value) if f.attribute != "attribution" else a["person"])
        if f.attribute in ("participation", "share", "jv_share", "share_pct", "participation_pct"):
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", str(f.value))
            if m:
                a["share_pct"] = float(m.group(1))
    for a in out.values():
        if a["docs"] and a["docs"] <= cv_docs:
            a["attribution"] = "individual"
        a["docs"] = sorted(a["docs"])
    return out


def experience_position(assessed: list[dict], crits, selected: list[str], attribution: dict) -> dict:
    """Required versus selected, the selected contract value, the evidence-backed qualifying value and what is still
    outstanding. Unverified experience, individual experience and the part of a JV contract that is not the company's
    never count towards the confirmed qualification."""
    rule = _rule(crits, "experience")
    by = {a["name"]: a for a in assessed}
    rows, total, qualifying, q_count = [], 0.0, 0.0, 0
    for n in selected:
        a, at = by.get(n), attribution.get(n) or {}
        value = (a or {}).get("value")
        share = at.get("share_pct")
        attributable = value * share / 100 if value is not None and share else value
        company = at.get("attribution", "company") == "company"
        evidence = any(c["criterion"] == "Supporting evidence" and c["result"] == "met" for c in (a or {}).get("checks") or [])
        criteria_ok = bool(a) and a["not_met"] == 0 and not any(c["result"] == "unknown" and c["criterion"] in ("Contract value", "Completion period")
                                                               for c in a["checks"])
        counts = bool(company and at.get("verified", True) and not at.get("added_by_customer") and evidence and criteria_ok)
        total += attributable or 0
        if counts:
            qualifying += attributable or 0
            q_count += 1
        why = [] if counts else [x for x in [
            None if a else "not in the Company Master",
            None if company else "individual experience (not the company's)",
            "added by you: evidence outstanding" if at.get("added_by_customer") else None,
            None if evidence else "completion evidence outstanding",
            None if criteria_ok else "does not meet, or does not yet show, the tender's value or period criteria"] if x]
        rows.append(dict(name=n, value=value, share_pct=share, attributable=attributable, counts=counts, why=why,
                         attribution=at.get("attribution", "company"), person=at.get("person")))
    need_n = int(rule["count"]) if rule.get("count") else None
    need_total = None  # a cumulative value, when the tender states one as a total
    for t in rule["texts"]:
        m = re.search(r"(?:cumulative|combined|aggregate|total)[^.]{0,60}?(?:KES|Kshs?\.?|Ksh)\s*([\d,]+(?:\.\d+)?)\s*(million|m\b|billion|bn)?", t or "", re.I)
        if m:
            v = float(m.group(1).replace(",", ""))
            need_total = v * {"million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9}.get((m.group(2) or "").lower(), 1)
    outstanding_n = max(0, need_n - q_count) if need_n else None
    if need_total is not None:
        outstanding_v = max(0.0, need_total - qualifying)
    elif need_n and rule.get("min_value"):
        outstanding_v = outstanding_n * rule["min_value"]
    else:
        outstanding_v = None
    return dict(required_count=need_n, selected_count=len(selected), qualifying_count=q_count, min_value_each=rule.get("min_value"),
                required_total=need_total, selected_value=total, qualifying_value=qualifying, outstanding_count=outstanding_n,
                outstanding_value=outstanding_v, rows=rows, criteria=rule["texts"])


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
            p = out.setdefault(f.entity_name.strip(), {"_ids": [], "_stated": set(), "_docs": set()})
            p.setdefault(f.attribute, f.value)
            p["_ids"].append(f.id)
            if (getattr(f, "method", "") or "") == "customer_nomination":
                p["_stated"].add(f.attribute)  # typed by the customer when nominating: a claim, not evidence
            elif getattr(f, "document_id", None):
                p["_docs"].add(f.document_id)
    return out


# ------------------------------------------------------------------ UX09 personnel intelligence
# Who a record is: technical personnel, a company officer (a director qualifies only with relevant technical
# credentials), or an external party named in the company's documents (a witness, the auditor, the company secretary
# service, an advocate...) - never offered as technical personnel.
EXTERNAL = re.compile(r"\b(witness(ed)?|auditors?|audit\s+(firm|partner)|commissioner\s+for\s+oaths|advocates?|notary|notaries|referees?|"
                      r"guarantor|surety|bankers?|bank\s+manager|insurers?|valuers?|registrar|procuring\s+entity|employer'?s?\s+representative|"
                      r"client'?s?\s+representative|evaluation\s+committee|deponent|landlord|tax\s+agent)\b", re.I)
OFFICER = re.compile(r"\b(director|shareholder|chair(man|person)?|ceo|chief\s+executive|managing|proprietor|owner|company\s+secretary|secretary)\b", re.I)
# disciplines: (key, how a role names it, how a qualification evidences it). Order matters (quantity surveying first).
DISCIPLINES = [
    ("quantity surveying", r"quantity\s+survey|\bq\.?s\.?\b|cost\s+(engineer|consultant)", r"quantity\s+survey|\bboraqs\b|\biqsk\b|construction\s+economics"),
    ("land surveying", r"survey(or|ing)?|geomatic|geospatial|topograph", r"(?<!quantity\s)survey(ing|or)|geomatic|geospatial|\bisk\b|photogrammetr|geodes"),
    ("electrical engineering", r"electric", r"electric"),
    ("mechanical engineering", r"mechanic|plumb|hvac", r"mechanic|plumb|hvac"),
    ("architecture", r"architect", r"architect|\bboak\b"),
    ("occupational safety", r"safety|\bosh\b|\bshe\b|health\s+and\s+safety|environment", r"safety|occupational|environment|\bnema\b|\bdoshs\b"),
    ("civil engineering", r"civil|structural|highway|roads?\s+engineer|water\s+engineer|site\s+engineer|resident\s+engineer|materials\s+engineer",
     r"civil|structural|\bebk\b|highway|water\s+engineering|construction\s+engineering"),
    ("construction", r"building|construction|site\s+agent|site\s+manager|foreman|contracts?\s+manager|project\s+manager|supervisor|clerk\s+of\s+works|"
                     r"contractor'?s?\s+representative", r"building|construction|civil|architect|quantity\s+survey|project\s+manag|engineer|masonry|carpentry"),
]
LEVELS = [(4, r"\b(m\.?\s?sc|master'?s?|mba|m\.?eng|ph\.?d)\b"), (3, r"\b(b\.?\s?sc|b\.?eng|b\.?tech|b\.?a|degree|bachelor|honours)\b"),
          (2, r"\b(higher\s+)?diploma\b|\bhnd\b"), (1, r"\bcertificate\b|\bcraft\b|\btrade\s+test\b|\bartisan\b")]
BODIES = r"\b(EBK|NCA|BORAQS|IQSK|ISK|BOAK|NEMA|DOSHS|IEK|AAK|ERC)\b"
QUAL_KEYS = ("qualification", "qualifications", "academic_qualifications", "professional_qualifications", "professional_registration",
             "education", "degree", "certificate", "registration", "professional_membership")
CATEGORY = {"evidenced_suitable": "Evidenced suitable candidate", "potentially_suitable": "Potentially suitable — evidence outstanding",
            "qualification_mismatch": "Qualification mismatch", "insufficient_information": "Insufficient information",
            "availability_conflict": "Availability or commitment conflict", "external_party": "Not personnel (external party)"}
RANK = {"evidenced_suitable": 0, "potentially_suitable": 1, "availability_conflict": 2, "insufficient_information": 3,
        "qualification_mismatch": 4, "external_party": 5}


def person_class(p: dict) -> str:
    """technical | officer | external | unknown, from the person's own records (never from their name)."""
    role = " ".join(str(p.get(k, "")) for k in ("role", "designation", "position", "capacity", "relationship"))
    if EXTERNAL.search(role) or any(re.search(r"witness|auditor|commissioner", k) for k in p if not k.startswith("_")):
        return "external"
    quals = " ".join(str(p.get(k, "")) for k in QUAL_KEYS)
    if OFFICER.search(role) and not any(re.search(d[2], quals, re.I) for d in DISCIPLINES):
        return "officer"
    if role.strip() or quals.strip():
        return "technical" if not OFFICER.search(role) else "officer"
    return "unknown"


def role_criteria(role: str, requirement: str, rule: dict | None) -> dict:
    """The qualification criteria a role is assessed against, read from the tender's own wording (deterministic)."""
    rule = rule or {}
    text = f"{role} {requirement}"
    disc = next((d for d in DISCIPLINES if re.search(d[1], role or "", re.I)), None) or \
        next((d for d in DISCIPLINES if re.search(d[1], requirement or "", re.I) and d[0] != "construction"), None)
    lv = {"degree": 3, "diploma": 2, "certificate": 1, "masters": 4}.get(str(rule.get("level") or "").lower())
    if lv is None:
        lv = next((n for n, rx in LEVELS if re.search(rx, requirement or "", re.I)), None)
    m = re.search(r"(\d{1,2})\s*(?:\+\s*)?(?:years?|yrs)", requirement or "", re.I)
    years = rule.get("min_years") or (float(m.group(1)) if m else None)
    bodies = sorted({b.upper() for b in re.findall(BODIES, requirement or "", re.I)})
    return dict(role=role, requirement=requirement, discipline=disc[0] if disc else None, discipline_rx=disc[2] if disc else None,
                level=lv, min_years=years, bodies=bodies, registered=bool(re.search(r"\bregistered\b|registration", requirement or "", re.I)),
                qualifications=[q for q in rule.get("qualifications") or [] if q], text=text.strip())


def assess_people(role: str, requirement: str, rule: dict, facts, taken: dict | None = None) -> list[dict]:
    """Everyone in the Company Master, assessed for one role against the role's actual criteria, best first.

    Each candidate: the checks (met / not met / unknown, with the evidence), a category (evidenced suitable, potentially
    suitable with evidence outstanding, mismatch, insufficient information, availability conflict, external party) and
    whether Studio may recommend them. A qualification the customer typed when nominating is a claim: 'unknown, stated'
    until a CV or certificate is read. taken: {name: role} of people already committed to other roles."""
    crit = role_criteria(role, requirement, rule)
    role_w = words(role) - {"key", "staff", "proposed", "personnel"}
    min_years = crit["min_years"]
    taken = taken or {}
    from .binding import person_clusters
    _canon, possible = person_clusters(facts)
    similar: dict = {}
    for a, b, why in possible:
        similar.setdefault(a, []).append(b)
        similar.setdefault(b, []).append(a)
    out = []
    for name, p in _people(facts).items():
        cls = person_class(p)
        own_role = " ".join(str(p.get(k, "")) for k in ("role", "designation", "position")).strip()
        qual_text = " ".join(str(p.get(k, "")) for k in QUAL_KEYS if k not in ("professional_registration", "registration",
                                                                               "professional_membership")).strip()
        stated = p.get("_stated") or set()
        qual_stated = bool(stated & set(QUAL_KEYS)) and not any(k for k in QUAL_KEYS if k in p and k not in stated)
        yrs = binding.num(p.get("years_experience"))
        checks = []

        def chk(criterion, result, detail, claimed=False):
            if claimed and result == "met":
                result, detail = "unknown", f"{detail} (stated by you — evidence outstanding: upload the CV and certificates)"
            checks.append(dict(criterion=criterion, result=result, detail=detail, stated=claimed or None))
        own_disc = next((d[0] for d in DISCIPLINES if re.search(d[1], own_role, re.I)), None) if own_role else None
        rm = role_w & words(own_role) if (not crit["discipline"] or own_disc == crit["discipline"]) else set()
        checks.append(dict(criterion="Role", result="met" if rm else "unknown", detail=own_role or "Role not on file", stated=None))
        if crit["discipline"]:
            if not qual_text:
                chk(f"Discipline: {crit['discipline']}", "unknown", "Qualifications not on file — upload the CV and certificates")
            elif re.search(crit["discipline_rx"], qual_text, re.I):
                chk(f"Discipline: {crit['discipline']}", "met", qual_text[:200], qual_stated)
            else:
                chk(f"Discipline: {crit['discipline']}", "not_met", f"{qual_text[:160]} — not a {crit['discipline']} qualification", qual_stated)
        if crit["level"]:
            have = next((n for n, rx in LEVELS if re.search(rx, qual_text, re.I)), None)
            want = {4: "master's degree", 3: "degree", 2: "diploma", 1: "certificate"}[crit["level"]]
            if have is None:
                chk(f"Level: {want}", "unknown", "Level of qualification not on file" if not qual_text else f"{qual_text[:120]} — level not stated")
            else:
                chk(f"Level: {want}", "met" if have >= crit["level"] else "not_met",
                    f"{qual_text[:120]} ({ {4: 'master', 3: 'degree', 2: 'diploma', 1: 'certificate'}[have]})", qual_stated)
        for q in crit["qualifications"]:
            qw = words(q) - {"degree"} or words(q)
            hit = qw and (qw <= words(qual_text) or ("degree" in q.lower() and re.search(r"\b(bsc|b\.sc|degree|bachelor|beng|b\.eng|msc|master)", qual_text, re.I)
                                                    and (words(q) - {"degree", "relevant"}) <= words(qual_text)))
            chk(f"Qualification: {q}", "met" if hit else "unknown" if not qual_text else "not_met",
                qual_text or "Qualifications not on file — upload the CV and certificates", qual_stated)
        for body in crit["bodies"]:
            reg = " ".join(str(p.get(k, "")) for k in ("professional_registration", "registration", "professional_membership", "certificate", "qualification"))
            src = [k for k in ("professional_registration", "registration", "professional_membership", "certificate", "qualification")
                   if re.search(rf"\b{body}\b", str(p.get(k, "")), re.I)]
            chk(f"Registration: {body}", "met" if src else "unknown", reg.strip()[:120] or f"{body} registration not on file",
                bool(src) and all(k in stated for k in src))
        if min_years:
            chk("Experience", "unknown" if yrs is None else "met" if yrs >= min_years else "not_met",
                f"{yrs:g} years vs minimum {min_years:g}" if yrs is not None else "Years of experience not on file", "years_experience" in stated)
        met = sum(1 for c in checks if c["result"] == "met")
        bad = sum(1 for c in checks if c["result"] == "not_met")
        drx = next((d[1] for d in DISCIPLINES if d[0] == crit["discipline"]), None)
        disc_ok = not crit["discipline"] or any(c["criterion"].startswith("Discipline") and (
            c["result"] == "met" or (c["result"] == "unknown" and (c.get("stated") or (drx and re.search(drx, own_role, re.I)
                                                                                      and not OFFICER.search(own_role)))))
            for c in checks)
        other = taken.get(name)
        if cls == "external":
            cat = "external_party"
        elif bad:
            cat = "qualification_mismatch"
        elif other and not same_role_words(other, role):
            cat = "availability_conflict"
        elif not qual_text and not rm:
            cat = "insufficient_information"
        elif cls == "officer" and not disc_ok:
            cat = "insufficient_information" if not qual_text else "qualification_mismatch"
        elif disc_ok and rm and all(c["result"] == "met" for c in checks if c["criterion"] != "Role") and met > 1:
            cat = "evidenced_suitable"
        elif disc_ok and (met or rm or stated):
            cat = "potentially_suitable"
        else:
            cat = "insufficient_information"
        score = -100 * RANK[cat] + 10 * met - 25 * bad + 20 * bool(rm) + 6 * len(rm) + (yrs or 0) / 10
        out.append({"name": name, "score": score, "met": met, "not_met": bad, "role": own_role, "class": cls, "category": cat,
                    "category_label": CATEGORY[cat], "recommendable": cat in ("evidenced_suitable", "potentially_suitable"),
                    "committed_to": other, "similar_names": sorted(similar.get(name, [])), "stated": sorted(stated),
                    "fact_ids": list(p.get("_ids") or []), "checks": checks})
    out.sort(key=lambda a: -a["score"])
    return out


def same_role_words(a: str, b: str) -> bool:
    wa, wb = words(a) - {"key", "staff"}, words(b) - {"key", "staff"}
    return bool(wa) and wa == wb


def summary(a: dict) -> str:
    met = [c["criterion"] for c in a["checks"] if c["result"] == "met"]
    open_ = [c["criterion"] for c in a["checks"] if c["result"] in ("unknown", "not_met")]
    return (f"Meets: {', '.join(met)}" if met else "No criteria confirmed from records") + \
        (f". To confirm: {', '.join(open_)}" if open_ else "")


def equipment_rows(facts, crits, columns: list[str], committed: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """Equipment schedule rows: each required item matched to owned equipment in the Company Master. UX09: with the
    customer's equipment commitment, each row states the committed quantity and how it is sourced (owned, hired,
    leased - or 'to be confirmed', never shown as owned), and the items the customer added are listed too."""
    if committed:
        return _committed_rows(facts, crits, columns, committed)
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


def _committed_rows(facts, crits, columns, committed):
    from .catalogue import SOURCING
    lab = dict(SOURCING)
    lab["unconfirmed"] = "To be confirmed"
    inv: dict = {}
    for f in facts:
        if f.entity_type == "equipment":
            e = inv.setdefault(f.entity_name.strip(), {"_ids": []})
            e.setdefault(f.attribute, f.value)
            e["_ids"].append(f.id)
    rows, refs = [], []
    for x in committed:
        hit = max(inv.items(), key=lambda kv: len(words(kv[0]) & words(x["item"])), default=None)
        name, e = hit if hit and words(hit[0]) & words(x["item"]) and x.get("sourcing") == "owned" else (None, {})
        row = {}
        for col in columns:
            lc = col.lower()
            if "item" in lc or "type" in lc and "equipment" in lc:
                row[col] = x["item"]
            elif "number" in lc or "quantity" in lc or re.search(r"\bno\b", lc):
                row[col] = str(x.get("quantity") or "")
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
            elif "source" in lc or "owned" in lc or "hire" in lc or "status" in lc:
                row[col] = lab.get(x.get("sourcing"), "To be confirmed")
            else:
                row[col] = ""
        rows.append(row)
        refs += [f"fact:{i}" for i in e.get("_ids", [])]
    return rows, refs
