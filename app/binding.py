"""Deterministic record binding and calculations (2.3). No AI: records in, typed answers out.

- company attributes by alias
- financial periods as an ordered matrix (latest first), with working capital, net worth, KES equivalents
  and average annual turnover calculated
- records: proposed team, selected projects, directors with ownership percentages, partners
- explicit choices (alternative declarations) from customer decisions
"""
import re

COMPANY_ALIASES = {
    "legal_name": ["legal_name", "registered_name", "company_name", "name_of_company", "registered_company_name"],
    "country_of_registration": ["country_of_registration", "country_of_incorporation", "country"],
    # Typed addresses (2.4.1): a generic 'address' is postal only if it is a P.O. Box, physical otherwise.
    "physical_address": ["physical_address", "registered_office", "registered_address", "location", "office_address", "address"],
    "postal_address": ["postal_address", "po_box", "address"],
    "telephone": ["telephone", "phone", "tel", "mobile"],
    "email": ["email", "e_mail"],
    "fax": ["fax"],
    "city": ["city", "town"],
    "building": ["building"],
    "floor": ["floor"],
    "contact_person": ["contact_person"],
    "trade_licence": ["trade_licence", "trade_license", "business_permit", "single_business_permit", "licence_number", "license_number"],
    "registering_body": ["registering_body", "registration_authority"],
    "nature_of_business": ["nature_of_business", "principal_activity", "business_activity"],
    "max_business_value": ["max_business_value", "maximum_business_value"],
    "stock_exchange_listing": ["stock_exchange_listing", "listed"],
    "company_type": ["company_type", "legal_status", "type_of_company"],
    "nominal_capital": ["nominal_capital", "authorised_capital", "authorized_capital", "share_capital"],
    "issued_capital": ["issued_capital", "issued_share_capital", "paid_up_capital"],
    "registration_number": ["registration_number", "company_number", "incorporation_number"],
}

FIN_ALIASES = {
    "total_assets": ["total_assets"], "total_liabilities": ["total_liabilities"],
    "net_worth": ["net_worth", "total_equity", "equity", "shareholders_funds"],
    "current_assets": ["current_assets"], "current_liabilities": ["current_liabilities"],
    "working_capital": ["working_capital"],
    # 2.4: reported revenue and construction turnover are different measures. Revenue may be *proposed* as a proxy
    # for construction turnover, never presented as verified construction turnover.
    "revenue": ["revenue", "total_revenue", "turnover", "sales", "total_income", "annual_turnover"],
    "construction_turnover": ["construction_turnover", "construction_revenue", "contract_revenue",
                              "annual_construction_turnover", "revenue_from_construction"],
    "profit_before_tax": ["profit_before_tax", "pbt", "profit_before_taxation"],
    "operating_cash_flow": ["operating_cash_flow", "cash_flow_from_operating_activities", "cash_from_operations",
                            "net_cash_from_operating_activities"],
}
# 2.0: the evidence names the measure. A figure extracted under a generic name ("turnover") whose verbatim line labels it
# construction or contract turnover is construction turnover - and is then NOT total revenue (a part, not the whole).
CONSTRUCTION_LABEL = re.compile(r"construction\s*(?:works?\s*)?(?:turn\s*-?\s*over|revenue|income)|turn\s*-?\s*over\s*\(?\s*(?:from\s*)?construction|"
                                r"contracts?\s*(?:revenue|turn\s*-?\s*over)|revenue\s*from\s*construction", re.I)


def fin_metric(f) -> str | None:
    """The financial measure a fact states: its attribute, corrected by the label printed in its own evidence."""
    metric = next((m for m, aliases in FIN_ALIASES.items() if f.attribute in aliases), None)
    if metric == "revenue":
        label = re.split(r"[:=]|\d", getattr(f, "excerpt", None) or "", maxsplit=1)[0]
        if CONSTRUCTION_LABEL.search(label):
            return "construction_turnover"
    return metric


CONFLICT_TOLERANCE = 0.005  # figures for the same year and metric that differ by more than 0.5% are a conflict


def num(v) -> float | None:
    if v is None:
        return None
    m = re.search(r"\(?-?\d[\d,]*(\.\d+)?\)?", str(v))
    if not m:
        return None
    t = m.group()
    neg = t.startswith("(") or t.startswith("-")
    n = float(re.sub(r"[^\d.]", "", t))
    return -n if neg else n


def fmt(n: float) -> str:
    return f"{n:,.2f}"


def company_attr(facts, attr: str):
    """Resolve company.<attr> deterministically. Returns (value, [fact ids]) or None."""
    comp = [f for f in facts if f.entity_type == "company"]
    if attr == "year_of_incorporation":
        for f in comp:
            if f.attribute in ("year_of_incorporation", "incorporation_year", "incorporation_date", "date_of_incorporation"):
                m = re.search(r"(19|20)\d{2}", f.value or "")
                if m:
                    return m.group(), [f.id]
        return None
    for a in COMPANY_ALIASES.get(attr, [attr]):
        for f in comp:
            if f.attribute != a or not (f.value or "").strip() or f.review_status in ("conflicting", "quarantined"):
                continue
            if a == "address":  # untyped: decide by content
                is_box = bool(re.search(r"\bp\.?\s*o\.?\s*box\b|\bbox\s+\d", f.value, re.I))
                if (attr == "postal_address") != is_box:
                    continue
            return f.value, [f.id]
    return None


def building_consistent(facts, attr: str):
    """Building/floor belong to the location only if they are part of the same address record (2.4.1).

    Returns (value, ids, ok, why). ok=False means the component comes from a different record than the location."""
    hit = company_attr(facts, attr)
    if not hit:
        return None
    loc = company_attr(facts, "physical_address")
    if not loc:
        return hit[0], hit[1], True, None
    by_id = {f.id: f for f in facts}
    b, l_ = by_id.get(hit[1][0]), by_id.get(loc[1][0])
    words = set(re.findall(r"[a-z]{4,}", hit[0].lower()))
    same = (words and words <= set(re.findall(r"[a-z]{4,}", loc[0].lower()))) or \
        (b is not None and l_ is not None and b.document_id == l_.document_id and b.page == l_.page)
    return hit[0], hit[1], bool(same), None if same else (
        f"'{hit[0]}' comes from a different address record (document {getattr(b, 'document_id', '?')} p{getattr(b, 'page', '?')}) "
        f"than the location '{loc[0][:60]}' — confirm both describe the same office")


# ------------------------------------------------------------------ financial periods

def periods(facts) -> list[dict]:
    """Financial periods, latest first.

    [{year, label, values{metric: (num, fact_id)}, candidates{metric: [(num, fact_id, entity_name)]},
      conflicts{metric: [(num, fact_id, entity_name)]}, currency}]

    Every document's description of a year is merged into one period for that year. All candidate figures are kept;
    when two sources disagree the metric is a conflict and has no value: the first figure never silently wins.
    """
    by: dict = {}
    for f in facts:
        if f.entity_type != "financial_period" or getattr(f, "review_status", None) == "quarantined":
            continue
        p = by.setdefault(f.entity_name, {"label": f.entity_name, "cands": {}, "currency": None, "year": None})
        yrs = re.findall(r"(?:19|20)\d{2}", f.entity_name or "")
        if yrs:
            p["year"] = int(yrs[-1])  # "FY2023/2024" or "year ended ... 2023": the period's closing year
        if f.attribute in ("year", "period_end", "financial_year"):
            m = re.search(r"(19|20)\d{2}", f.value or "")
            if m:
                p["year"] = int(m.group())
        if f.attribute == "currency":
            p["currency"] = f.value
        metric = fin_metric(f)
        if metric and num(f.value) is not None:
            p["cands"].setdefault(metric, []).append((num(f.value), f.id, f.entity_name))
        if metric:
            if not p["currency"] and re.search(r"kes|ksh|shilling", f.value or "", re.I):
                p["currency"] = "KES"
    merged: dict = {}
    for p in [p for p in by.values() if p["year"]]:
        m = merged.setdefault(p["year"], {"label": str(p["year"]), "values": {}, "candidates": {}, "conflicts": {},
                                          "currency": None, "year": p["year"]})
        for k, cs in p["cands"].items():
            m["candidates"].setdefault(k, []).extend(cs)
        m["currency"] = m["currency"] or p["currency"]
    for m in merged.values():
        for k, cs in m["candidates"].items():
            distinct = []
            for c in cs:
                if not any(abs(c[0] - d[0]) <= CONFLICT_TOLERANCE * max(abs(d[0]), 1) for d in distinct):
                    distinct.append(c)
            if len(distinct) == 1:
                m["values"][k] = (cs[0][0], cs[0][1])
            else:
                m["conflicts"][k] = distinct
    return sorted(merged.values(), key=lambda p: -p["year"])


def conflicts(ps) -> list[dict]:
    """Every financial conflict on file: [{year, metric, candidates}]."""
    return [{"year": p["year"], "metric": k, "candidates": v} for p in ps for k, v in p["conflicts"].items()]


def period_for(ps: list[dict], n: int):
    """Year n (1 = latest year on file). Years are counted back from the latest year, so a missing year never
    shifts the following years into the wrong column."""
    if not ps:
        return None, None
    target = ps[0]["year"] - (n - 1)
    return target, next((p for p in ps if p["year"] == target), None)


def _r(value, refs, derivation, status="populated", reason=None):
    return {"value": value, "refs": refs, "derivation": derivation, "status": status, "reason": reason}


def _conflict(p, metric):
    cs = p["conflicts"][metric]
    listing = "; ".join(f"{fmt(c[0])} ({c[2]}, fact {c[1]})" for c in cs)
    return _r(None, [f"fact:{c[1]}" for c in cs], None, "conflicting_evidence",
              f"{p['year']} {metric.replace('_', ' ')}: the documents disagree — {listing}. "
              "Confirm the audited figure; Studio never picks one silently.")


def turnover(p) -> dict | None:
    """Construction turnover for one period: verified if the statements state it, otherwise reported revenue is
    *proposed* as the proxy (FIN-3.2 asks for construction-only turnover)."""
    v = p["values"]
    if "construction_turnover" in p["conflicts"]:
        return _conflict(p, "construction_turnover")
    if "construction_turnover" in v:
        return _r(v["construction_turnover"][0], [f"fact:{v['construction_turnover'][1]}"], f"{p['label']} construction turnover")
    if "revenue" in p["conflicts"]:
        return _conflict(p, "revenue")
    if "revenue" in v:
        return _r(v["revenue"][0], [f"fact:{v['revenue'][1]}"],
                  f"Reported total revenue for {p['label']}, proposed as construction turnover: the statements on file "
                  "do not separate construction income — confirm", "proposed")
    return None


def fin_value(ps: list[dict], metric: str, n: int, years_required: int | None) -> dict | None:
    """Year n (1 = latest). Returns {value, refs, derivation, status, reason} or None if nothing is on file."""
    if years_required and n > years_required:
        return None
    year, p = period_for(ps, n)
    if year is None:
        return None
    if metric == "year":
        return _r(str(year), [], f"Accounting period {p['label'] if p else year}")
    if p is None:
        return None
    v = p["values"]
    cur = p["currency"] or "KES"
    if metric == "currency":  # one spelling across the years: 'KSHS', 'Kshs', 'Kenya Shillings' are all KES
        return _r("KES" if re.search(r"kes|ksh|kenya\s*shilling", cur, re.I) else cur, [], "Currency of the financial statements")
    if metric == "fx":
        return _r("1.00", [], "Kenya Shillings: no conversion") if re.search(r"kes|ksh", cur, re.I) else None
    if metric in ("turnover", "turnover_kes"):
        t = turnover(p)
        if t and t["value"] is not None:
            if metric == "turnover_kes" and not re.search(r"kes|ksh", cur, re.I):
                return None
            t["value"] = fmt(t["value"])
        return t
    if metric in p["conflicts"]:
        return _conflict(p, metric)
    if metric in v:
        return _r(fmt(v[metric][0]), [f"fact:{v[metric][1]}"], f"{p['label']} financial statements")
    if metric == "working_capital" and "current_assets" in v and "current_liabilities" in v:
        return _r(fmt(v["current_assets"][0] - v["current_liabilities"][0]),
                  [f"fact:{v['current_assets'][1]}", f"fact:{v['current_liabilities'][1]}"], "Current assets − current liabilities (calculated)")
    if metric == "net_worth" and "total_assets" in v and "total_liabilities" in v:
        return _r(fmt(v["total_assets"][0] - v["total_liabilities"][0]),
                  [f"fact:{v['total_assets'][1]}", f"fact:{v['total_liabilities'][1]}"], "Total assets − total liabilities (calculated)")
    # Standard accounting relationships within one period (same year, same statements): recorded formula + sources.
    if metric == "total_liabilities" and "total_assets" in v and "net_worth" in v:
        return _r(fmt(v["total_assets"][0] - v["net_worth"][0]),
                  [f"fact:{v['total_assets'][1]}", f"fact:{v['net_worth'][1]}"],
                  f"Total assets − total equity for {p['label']} (calculated: {fmt(v['total_assets'][0])} − {fmt(v['net_worth'][0])})")
    if metric == "total_assets" and "total_liabilities" in v and "net_worth" in v:
        return _r(fmt(v["total_liabilities"][0] + v["net_worth"][0]),
                  [f"fact:{v['total_liabilities'][1]}", f"fact:{v['net_worth'][1]}"],
                  f"Total liabilities + total equity for {p['label']} (calculated)")
    if metric == "current_liabilities" and "current_assets" in v and "working_capital" in v:
        return _r(fmt(v["current_assets"][0] - v["working_capital"][0]),
                  [f"fact:{v['current_assets'][1]}", f"fact:{v['working_capital'][1]}"],
                  f"Current assets − working capital for {p['label']} (calculated)")
    for dep in {"working_capital": ("current_assets", "current_liabilities"),
                "net_worth": ("total_assets", "total_liabilities"),
                "total_liabilities": ("total_assets", "net_worth")}.get(metric, ()):
        if dep in p["conflicts"]:
            return _conflict(p, dep)
    return None


def average_turnover(ps, years_required: int | None) -> dict:
    """Average annual construction turnover over the required years. Proposed if any year is a revenue proxy,
    a conflict if any year is in conflict, missing if any year is absent."""
    n = years_required or 3
    vals, missing = [], []
    for i in range(1, n + 1):
        year, p = period_for(ps, i)
        t = turnover(p) if p else None
        if t is None:
            missing.append(str(year))
        elif t["status"] == "conflicting_evidence":
            return _r(None, t["refs"], None, "conflicting_evidence", "Cannot average: " + t["reason"])
        else:
            vals.append((year, t))
    if missing:
        return _r(None, [], None, "missing_evidence",
                  f"Turnover available for {len(vals)} of the {n} years required (missing: {', '.join(missing)})")
    avg = sum(t["value"] for _, t in vals) / n
    proxy = any(t["status"] == "proposed" for _, t in vals)
    years = ", ".join(str(y) for y, _ in vals)
    return _r(fmt(avg), [r for _, t in vals for r in t["refs"]],
              f"Average of {n} years ({years}), calculated" + (" — uses reported revenue as the turnover proxy; confirm" if proxy else ""),
              "proposed" if proxy else "populated")


# ------------------------------------------------------------------ records

def _person_records(facts):
    people: dict = {}
    for f in facts:
        if f.entity_type in ("person", "shareholder"):
            p = people.setdefault(f.entity_name.strip(), {"_ids": []})
            p.setdefault(f.attribute, f.value)
            p["_ids"].append(f.id)
            if f.entity_type == "shareholder":
                p.setdefault("_shareholder", True)
    return people


def directors(facts) -> tuple[list[dict], list[str], str | None]:
    """Directors with nationality, citizenship and ownership; percentages calculated from share counts."""
    people = _person_records(facts)
    rows, refs = [], []
    shares = {}
    for name, p in people.items():
        role = str(p.get("role", "")) + " " + str(p.get("designation", ""))
        if not re.search(r"director|shareholder|owner|chair", role, re.I) and not p.get("_shareholder"):
            continue
        pct = p.get("share_percentage") or p.get("shareholding_percentage") or p.get("percentage")
        n = num(p.get("shares") or p.get("shares_held") or p.get("number_of_shares"))
        if n is not None:
            shares[name] = n
        rows.append({"Names of Director": name, "Nationality": p.get("nationality", ""),
                     "Citizenship": p.get("citizenship", p.get("nationality", "")),
                     "% Shares owned": (f"{num(pct):g}" if pct and num(pct) is not None and num(pct) <= 100 else "")})
        refs += [f"fact:{i}" for i in p["_ids"]]
    total = None
    issued = next((num(f.value) for f in facts if f.entity_type == "company" and f.attribute in ("issued_shares", "total_shares", "number_of_issued_shares")), None)
    holders = [r["Names of Director"] for r in rows]
    complete = shares and all(n in shares for n in holders)
    if shares and (issued or complete):  # never infer 100% from a partial share register
        total = issued or sum(shares.values())
        for r in rows:
            if not r["% Shares owned"] and r["Names of Director"] in shares and total:
                r["% Shares owned"] = f"{100 * shares[r['Names of Director']] / total:.1f}"
    note = ("Ownership calculated from shares held ÷ " + ("issued shares" if issued else "total shares held")) if shares and (issued or complete) else \
        ("Shareholding incomplete in the profile: percentages left for confirmation" if shares else None)
    return rows, refs, note


def projects(facts) -> dict[str, dict]:
    out: dict = {}
    for f in facts:
        if f.entity_type == "project":
            p = out.setdefault(f.entity_name.strip(), {"_ids": []})
            p.setdefault(f.attribute, f.value)
            p["_ids"].append(f.id)
    return out


PROJECT_COLUMNS = [
    (r"starting|start(ing)? year", ["start_year", "start_date", "award_date"]),
    (r"ending|end(ing)? year", ["end_year", "completion_year", "completion_date", "end_date"]),
    (r"identification|contract name|project|name of contract", ["contract_name", "name", "_name"]),
    (r"award", ["award_date", "start_date", "start_year"]),
    (r"completion", ["completion_date", "completion_year", "end_year", "end_date"]),
    (r"role", ["role", "role_of_tenderer"]),
    (r"participation", ["participation", "share"]),
    (r"amount|value", ["contract_value", "value", "amount"]),
    (r"procuring entity|client|employer", ["client", "procuring_entity", "employer"]),
    (r"address", ["client_address", "address"]),
    (r"telephone|fax", ["client_telephone", "telephone"]),
    (r"e-?mail", ["client_email", "email"]),
    (r"description|similar|works", ["scope", "description"]),
]


def project_rows(facts, names: list[str], columns: list[str]):
    ps = projects(facts)
    rows, refs = [], []
    for n in names:
        p = ps.get(n)
        if not p:
            continue
        row = {}
        prime = re.search(r"prime|main|sole", str(p.get("role") or p.get("role_of_tenderer") or ""), re.I)
        for c in columns:
            if re.search(r"participation", c, re.I) and prime and not p.get("participation"):
                row[c] = "Not applicable (prime contractor)"
                continue
            for rx, attrs in PROJECT_COLUMNS:
                if re.search(rx, c, re.I):
                    for a in attrs:
                        v = n if a == "_name" else p.get(a)
                        if v:
                            row[c] = fmt(num(v)) if re.search(r"amount|value", c, re.I) and num(v) else str(v)
                            break
                    break
            row.setdefault(c, "")
        rows.append(row)
        refs += [f"fact:{i}" for i in p["_ids"]]
    return rows, refs


def rank_projects(facts) -> list[tuple[str, float]]:
    ps = projects(facts)
    return sorted(((n, num(p.get("contract_value")) or 0) for n, p in ps.items()), key=lambda x: -x[1])


# ------------------------------------------------------------------ choices

def choice_value(hint: str | None, response_value, options: list[str]):
    """Map a customer decision onto one explicit option. Returns the option value or None (cannot be affirmed)."""
    v = response_value[0] if isinstance(response_value, list) and response_value else response_value
    v = str(v or "").strip().lower()
    mapping = {}
    if hint and hint.startswith("map:"):
        for pair in hint[4:].split(","):
            k, _, val = pair.partition("=")
            mapping[k.strip().lower()] = val.strip()
    v = mapping.get(v, v)
    return v if v in options else None


# ------------------------------------------------------------------ 2.5 canonical entities

_ID_ATTRS = {"id_number", "national_id", "passport", "passport_number", "email", "e_mail", "phone", "telephone", "mobile",
             "registration_number", "ebk_number", "nca_number", "kra_pin"}


def _name_tokens(n: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (n or "").lower())}


def _norm_id(v: str) -> str:
    return re.sub(r"[^a-z0-9@.]", "", (v or "").lower())


def person_clusters(facts) -> tuple[dict, list]:
    """Reconcile people across documents (2.5). Names are merged only with corroborating evidence — a shared ID,
    e-mail, telephone or registration number, or the same role and qualification — never on name similarity alone.

    Returns ({name: canonical name}, [possible matches not merged: (a, b, why)])."""
    people: dict = {}
    for f in facts:
        if f.entity_type in ("person", "shareholder"):
            p = people.setdefault(f.entity_name.strip(), {"ids": set(), "role": "", "qual": ""})
            if f.attribute in _ID_ATTRS and _norm_id(f.value):
                p["ids"].add(_norm_id(f.value))
            if f.attribute in ("role", "designation", "position"):
                p["role"] = (p["role"] + " " + (f.value or "")).strip().lower()
            if f.attribute in ("qualification", "qualifications", "academic_qualifications", "professional_qualifications"):
                p["qual"] = (p["qual"] + " " + (f.value or "")).strip().lower()
    names = sorted(people, key=lambda n: (-len(people[n]["ids"]), n))
    canon = {n: n for n in names}
    possible = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if canon[b] != b or a.lower() == b.lower():
                if a.lower() == b.lower():
                    canon[b] = canon[a]
                continue
            shared = _name_tokens(a) & _name_tokens(b)
            if len(shared) < 2:
                continue
            pa, pb = people[a], people[b]
            why = None
            if pa["ids"] & pb["ids"]:
                why = "same identifier (" + ", ".join(sorted(pa["ids"] & pb["ids"]))[:60] + ")"
            elif pa["role"] and pa["role"] == pb["role"] and pa["qual"] and pa["qual"] == pb["qual"]:
                why = "same role and qualification"
            if why:
                canon[b] = canon[a]
            else:
                possible.append((a, b, "similar names (" + ", ".join(sorted(shared)) + ") without corroborating evidence"))
    return canon, possible


def same_person_facts(facts, name: str) -> list:
    """All facts about one person, across the name variants reconciled with corroborating evidence."""
    canon, _ = person_clusters(facts)
    key = canon.get(str(name).strip()) or next((c for n, c in canon.items() if n.lower() == str(name).strip().lower()), None)
    if key is None:
        return [f for f in facts if f.entity_type in ("person", "shareholder") and f.entity_name.strip().lower() == str(name).strip().lower()]
    names = {n for n, c in canon.items() if c == key}
    return [f for f in facts if f.entity_type in ("person", "shareholder") and f.entity_name.strip() in names]


def person_projects(facts, name: str) -> tuple[list[dict], list[str]]:
    """Personnel-to-project relationships: projects whose records name this person (2.5).

    Rows for PER-2 'Project experience': Project, Role, Duration of involvement, Relevant experience."""
    want = _name_tokens(name)
    rows, refs = [], []
    if len(want) < 2:
        return rows, refs
    for pname, p in projects(facts).items():
        role = None
        for k, v in p.items():
            if k.startswith("_") or not isinstance(v, str):
                continue
            if len(_name_tokens(v) & want) >= 2:
                role = k.replace("_", " ").title() if k not in ("personnel", "staff", "team", "key_staff") else None
                role = role or "Key staff"
                break
        if role is None:
            continue
        start = p.get("start_year") or p.get("start_date") or p.get("award_date") or ""
        end = p.get("completion_year") or p.get("completion_date") or p.get("end_year") or ""
        dur = f"{start}–{end}".strip("–") if (start or end) else ""
        value = num(p.get("contract_value"))
        rel = "; ".join(x for x in [str(p.get("scope") or p.get("description") or "")[:160],
                                    f"KES {fmt(value)}" if value else "", str(p.get("client") or "")] if x)
        rows.append({"Project": pname, "Role": role, "Duration of involvement": dur, "Relevant experience": rel})
        refs += [f"fact:{i}" for i in p["_ids"]]
    return rows, refs


EQUIPMENT_ATTRS = {
    "manufacturer": ["manufacturer", "make", "brand"], "model": ["model", "power_rating", "model_and_power_rating"],
    "capacity": ["capacity"], "year_of_manufacture": ["year_of_manufacture", "year", "year_manufactured"],
    "location": ["location", "current_location"], "commitments": ["commitments", "current_commitments", "current_assignment"],
    "ownership": ["ownership", "source", "owned"], "owner": ["owner", "lessor", "hire_company"],
    "agreements": ["agreements", "hire_agreement", "lease_agreement"],
}


EQUIPMENT_NOISE = {"required", "the", "and", "with", "for", "each", "unit", "units", "ton", "tons", "tonne", "tonnes", "kg",
                   "cubic", "litre", "litres", "metre", "meter", "metres", "capacity", "min", "minimum", "max", "hp", "kw",
                   "type", "heavy", "duty", "new", "used", "machine", "equipment", "plant"}


def equipment_words(name: str) -> set[str]:
    """The distinctive words of an equipment item ('10-ton Roller' -> {roller}); units and sizes never identify it."""
    return {w for w in re.findall(r"[a-z]{3,}", (name or "").lower())} - EQUIPMENT_NOISE


def same_equipment(a: str, b: str) -> bool:
    wa, wb = equipment_words(a), equipment_words(b)
    return bool(wa and wb and (wa <= wb or wb <= wa))


def equipment_record(facts, item: str):
    """The equipment register entry for a required item: (name, {attr: (value, fact_id)}) or None (2.6: the item's
    distinctive words must match — a roller never takes a truck's record because both say 'ton')."""
    inv: dict = {}
    for f in facts:
        if f.entity_type == "equipment" and f.review_status != "quarantined":
            inv.setdefault(f.entity_name.strip(), {}).setdefault(f.attribute, (f.value, f.id))
    hits = [(n, a) for n, a in inv.items() if same_equipment(item, n)]
    if not hits:
        return None
    return max(hits, key=lambda kv: len(equipment_words(item) & equipment_words(kv[0])))
