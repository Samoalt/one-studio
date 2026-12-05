"""CI10 - the company's equipment as assets, kept apart from the documents that support them.

The Company Master holds equipment facts as the documents state them: a profile's list ('Concrete mixer 0.3 m3, 2No'),
an invoice line, a logbook, a hire agreement, an asset register, a manufacturer's specification. This module reads
those facts (no model call) into one register of assets:

  identity      a registration plate, serial, engine or chassis number identifies one asset whatever the document
                calls it; records without an identifier are aggregate quantities of a type and size
  no multiplying repeated copies of one invoice (the same invoice number, or the same line twice) are one purchase;
                a type's inventory is the larger of its identified assets and its best single statement of quantity,
                never the sum of every document that mentions it
  conflicts     one plate with two engine numbers (or one serial on two plates) is flagged, never resolved silently
  evidence      what each source establishes, kept distinct: mentioned, purchase evidence, registered ownership,
                hire or lease, asset register, specification. A purchase in the past does not establish that the
                asset is available now; availability and the tender commitment come from the customer's decisions
  capacity      read with its unit (m3, litres, tonnes, kVA, kW, hp); model numbers and years are never sizes, and a
                tare (unladen) weight is never a payload

`match` compares one tender requirement with the register and returns the separate numbers the assessment shows:
required, inventory (everything of that type), specification-compatible, evidenced, unknown specification,
incompatible (with the reason) - so a size that does not qualify never makes the rest of the inventory disappear.
"""
import re

from .binding import equipment_words, same_equipment

# the type of an item: the first pattern that matches (specific before general: a concrete pump is not a pump)
CATEGORIES = [
    ("tipper", "Tipper truck", r"tipper|dump\s*truck|tipping\s+(lorry|truck)"),
    ("water_bowser", "Water bowser", r"bowser|water\s+(tanker|truck)"),
    ("concrete_pump", "Concrete pump", r"concrete\s+pump"),
    ("concrete_mixer", "Concrete mixer", r"(concrete|cement)\s+mixer|\bmixer\b"),
    ("roller", "Roller", r"\broller\b"),
    ("compactor", "Compaction equipment", r"compactor|compaction|rammer|whacker"),
    ("vibrator", "Poker vibrator", r"vibrator"),
    ("hoist", "Hoist", r"\bhoist"),
    ("generator", "Generator", r"generator|gen\s*-?\s*set"),
    ("compressor", "Compressor", r"compressor"),
    ("pump", "Pump", r"\bpump"),
    ("total_station", "Total station", r"total\s+station"),
    ("survey", "Survey equipment", r"theodolite|dumpy\s+level|auto\s*level|survey(ing)?\s+(equipment|instrument|kit)|\bgps\b|\bgnss\b|\blevel(ling)?\s+instrument"),
    ("excavator", "Excavator", r"excavator"),
    ("backhoe", "Backhoe loader", r"backhoe|jcb"),
    ("grader", "Grader", r"grader"),
    ("dozer", "Bulldozer", r"dozer"),
    ("loader", "Loader", r"\bloader"),
    ("crane", "Crane", r"\bcrane"),
    ("welding", "Welding machine", r"weld"),
    ("scaffold", "Scaffolding", r"scaffold"),
    ("formwork", "Formwork", r"formwork|shutter"),
    ("pickup", "Pick-up", r"pick\s*-?\s*up"),
    ("lorry", "Lorry / truck", r"\blorry|\btruck"),
]
_CAT = [(k, lab, re.compile(p, re.I)) for k, lab, p in CATEGORIES]


def category(name: str) -> str | None:
    for k, _, p in _CAT:
        if p.search(name or ""):
            return k
    return None


def category_label(key: str | None) -> str:
    return next((lab for k, lab, _ in CATEGORIES if k == key), key or "Equipment")


# ------------------------------------------------------------------ capacity with its unit
UNITS = [  # (pattern, dimension, factor to the base unit)
    (r"m3|m³|m\^3|cu\.?\s*m|cubic\s*met(er|re)s?|cbm", "volume", 1.0),
    (r"litres?|liters?|ltrs?|\bl\b", "volume", 0.001),
    (r"kva", "power_kva", 1.0),
    (r"kw", "power_kw", 1.0),
    (r"hp|horse\s*power", "power_kw", 0.7457),
    (r"tonnes?|tons?|\bt\b", "mass", 1.0),
    (r"kg", "mass", 0.001),
    (r"cfm", "airflow", 1.0),
]
_NUM = r"(\d+(?:[.,]\d+)?)"
_CAP = re.compile(_NUM + r"\s*(?:-|–)?\s*(" + "|".join(p for p, _, _ in UNITS) + r")(?![a-z])", re.I)
BASE = {"volume": "m³", "power_kva": "kVA", "power_kw": "kW", "mass": "t", "airflow": "cfm"}
TARE = re.compile(r"\b(tare|unladen|kerb|curb|empty)\b", re.I)
TARE_ATTRS = {"tare_weight", "unladen_weight", "kerb_weight", "curb_weight", "tare", "empty_weight", "weight"}
CAP_ATTRS = ("capacity", "payload", "rated_capacity", "rated_power", "power", "output", "size", "drum_capacity",
             "tank_capacity", "load_capacity")


def capacities(text: str) -> list[tuple[str, float, str]]:
    """[(dimension, value in the base unit, as written)] - only numbers carrying a unit (a model number such as
    'LPK 1613' or a year is never a size); a tare / unladen weight is skipped."""
    out = []
    t = str(text or "")
    for m in _CAP.finditer(t):
        before = t[max(0, m.start() - 24):m.start()]
        if TARE.search(before):
            continue
        unit = m.group(2).lower()
        for p, dim, k in UNITS:
            if re.fullmatch(p, unit, re.I):
                out.append((dim, float(m.group(1).replace(",", ".")) * k, m.group(0).strip()))
                break
    return out


def fmt(dim: str, v: float) -> str:
    return f"{v:g} {BASE.get(dim, '')}".strip()


# ------------------------------------------------------------------ what a source establishes
EVIDENCE = [  # (class, label, pattern on the document's name and the cited page)
    ("registered_ownership", "Registered ownership", r"log\s?book|certificate of registration|registration certificate|motor vehicle (registration|record)|\bntsa\b|registered owner"),
    ("hire", "Hire or lease agreement", r"hire agreement|lease agreement|rental agreement|\bhire\b.*\bagreement|lessor|hirer"),
    ("purchase", "Purchase evidence", r"\binvoice\b|\breceipt\b|delivery note|\blpo\b|purchase order|sales agreement|bill of sale|cash sale"),
    ("asset_register", "Asset register", r"asset register|fixed assets? (register|schedule)"),
    ("specification", "Manufacturer specification", r"specification|data\s*sheet|brochure|technical data"),
    ("schedule", "Equipment schedule", r"schedule of (plant|equipment)|equipment (list|schedule)|list of (plant|equipment)|plant and equipment"),
]
EV_LABEL = {k: lab for k, lab, _ in EVIDENCE} | {"mentioned": "Mentioned"}
PROOF = {"registered_ownership", "hire"}  # sources that evidence a unit is the company's to deploy (a list or brochure does not)
# a purchase invoice shows the company bought the item - not that it still owns it or that it is available now
CERTIFIED = re.compile(r"certified\s+(true\s+)?copy|true\s+copy\s+of\s+the\s+original|commissioner\s+for\s+oaths", re.I)
PLATE = re.compile(r"\bK[A-Z]{2}\s?\d{3}[A-Z]\b|\bZ[A-Z]\s?\d{4}\b")
ID_ATTRS = {"registration": ("registration_number", "registration", "reg_no", "plate", "number_plate", "registration_no"),
            "serial": ("serial_number", "serial", "serial_no"),
            "engine": ("engine_number", "engine_no"),
            "chassis": ("chassis_number", "chassis_no", "vin")}
EV_ATTRS = ("evidence_type", "source_document_type", "document_type")


def _plate(v: str) -> str | None:
    m = PLATE.search((v or "").upper())
    return m.group(0).replace(" ", "") if m else None


def _num(v) -> int | None:
    m = re.search(r"\d+(?:[.,]\d+)?", str(v or "").replace(",", ""))
    try:
        return max(0, int(float(m.group()))) if m else None
    except ValueError:
        return None


def classify(doc_name: str, page_text: str, stated: str | None = None) -> str:
    hay = f"{stated or ''}\n{doc_name or ''}\n{(page_text or '')[:4000]}"
    for k, _, p in EVIDENCE:
        if re.search(p, hay, re.I):
            return k
    return "mentioned"


# ------------------------------------------------------------------ the register
def register(s, company_id: int, facts: list | None = None) -> dict:
    """Assets, aggregates and conflicts of one company, from its current equipment facts (no model call)."""
    from . import kgraph
    from .models import CompanyFact, Document
    if facts is None:
        facts = s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
    facts = [f for f in facts if f.entity_type == "equipment" and f.review_status != "quarantined"]
    docs = {d.id: d for d in s.query(Document).filter(Document.id.in_({f.document_id for f in facts if f.document_id})).all()} if facts else {}
    emap = kgraph.entity_of_facts(s, [f.id for f in facts]) if facts else {}
    groups: dict = {}
    for f in facts:  # one record per item per document: what one source says about one named item
        groups.setdefault((emap.get(f.id) or ("name", kgraph.norm(f.entity_name)), f.document_id), []).append(f)

    records = []
    for (key, doc_id), fs in groups.items():
        attrs: dict = {}
        for f in sorted(fs, key=lambda x: x.id):
            attrs.setdefault(f.attribute.lower(), []).append(f)
        name = fs[0].entity_name
        ids = {}
        for k, names in ID_ATTRS.items():
            v = next((str(x.value).strip() for a in names for x in attrs.get(a, [])), None)
            if k == "registration":
                v = _plate(v or "") or (v if v else None) or _plate(name)
            ids[k] = re.sub(r"\s+", "", v.upper()) if v else None
        cap_src = " ".join(str(x.value) for a in CAP_ATTRS for x in attrs.get(a, [])) or name
        caps = capacities(cap_src) or capacities(name)
        tare = [str(x.value) for a in TARE_ATTRS for x in attrs.get(a, [])]
        sources, classes = [], set()
        for f in fs:
            d = docs.get(f.document_id)
            page = ((d.pages or [])[f.page - 1] if d and f.page and f.page <= len(d.pages or []) else "") if d else ""
            stated = next((str(x.value) for a in EV_ATTRS for x in attrs.get(a, [])), None)
            c = classify(d.filename if d else "", page, stated) if d else ("mentioned" if f.method != "manual" else "mentioned")
            classes.add(c)
            if not any(x["document_id"] == f.document_id and x["page"] == f.page for x in sources):
                sources.append(dict(document_id=f.document_id, filename=d.filename if d else "entered in Studio", page=f.page,
                                    evidence=c, certified=bool(CERTIFIED.search(page or "")), fact_id=f.id))
        qty = next((_num(x.value) for a in ("quantity", "number", "units", "no", "qty") for x in attrs.get(a, [])), None)
        inv = next((re.sub(r"\s+", "", str(x.value).upper()) for a in ("invoice_number", "invoice_no", "receipt_number", "lpo_number")
                    for x in attrs.get(a, [])), None)
        val = lambda *a: next((str(x.value) for k in a for x in attrs.get(k, [])), None)  # noqa: E731
        records.append(dict(
            entity_id=key if isinstance(key, int) else None, document_id=doc_id, name=name, category=category(name) or category(val("category", "type") or ""),
            words=sorted(equipment_words(name)), capacity=caps, tare=tare, ids=ids, quantity=qty, quantity_stated=qty is not None,
            invoice=inv, evidence=sorted(classes), sources=sources,
            manufacturer=val("manufacturer", "make", "brand"), model=val("model"), ownership=val("ownership", "owned"),
            purchaser=val("purchaser", "buyer", "owner", "registered_owner"), supplier=val("supplier", "seller", "vendor", "lessor"),
            acquired=val("acquisition_date", "purchase_date", "date_of_purchase", "invoice_date", "year"),
            fact_ids=sorted(f.id for f in fs)))

    # identity: records sharing a plate, serial or chassis number are one asset
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    index: dict = {}
    for i, r in enumerate(records):
        for k in ("registration", "serial", "chassis"):
            v = r["ids"].get(k)
            if v and len(v) >= 4:
                if (k, v) in index:
                    parent[find(i)] = find(index[(k, v)])
                else:
                    index[(k, v)] = i
    clusters: dict = {}
    for i, r in enumerate(records):
        clusters.setdefault(find(i), []).append(r)

    assets, aggregates, conflicts = [], [], []
    for rs in clusters.values():
        identified = any(any(r["ids"].get(k) for k in ("registration", "serial", "chassis")) for r in rs)
        if not identified:
            aggregates += rs
            continue
        a = _merge(rs)
        for k in ("registration", "serial", "engine", "chassis"):
            vals = sorted({r["ids"][k] for r in rs if r["ids"].get(k)})
            if len(vals) > 1:
                conflicts.append(dict(asset=a["name"], kind=k, values=vals,
                                      sources=[(x["filename"], x["page"]) for r in rs for x in r["sources"]],
                                      note=f"{a['name']}: {len(vals)} different {k} numbers ({', '.join(vals)}) in the documents - confirm which is correct"))
                a["conflict"] = True
        assets.append(a)
    return dict(assets=assets, aggregates=aggregates, conflicts=conflicts, records=records)


def _merge(rs: list[dict]) -> dict:
    a = dict(rs[0])
    a["names"] = sorted({r["name"] for r in rs})
    a["entity_ids"] = sorted({r["entity_id"] for r in rs if r["entity_id"]})
    a["ids"] = {k: next((r["ids"][k] for r in rs if r["ids"].get(k)), None) for k in ID_ATTRS}
    a["capacity"] = next((r["capacity"] for r in rs if r["capacity"]), [])
    a["category"] = next((r["category"] for r in rs if r["category"]), None)
    a["evidence"] = sorted({c for r in rs for c in r["evidence"]})
    a["sources"] = [x for r in rs for x in r["sources"]]
    a["tare"] = [t for r in rs for t in r["tare"]]
    for k in ("manufacturer", "model", "ownership", "purchaser", "supplier", "acquired"):
        a[k] = next((r[k] for r in rs if r[k]), None)
    a["quantity"] = 1
    a["fact_ids"] = sorted({i for r in rs for i in r["fact_ids"]})
    a["identified"] = True
    a["label"] = " ".join(x for x in [a["name"], a["ids"].get("registration") if a["ids"].get("registration") and a["ids"]["registration"] not in a["name"].upper().replace(" ", "") else None] if x)
    return a


# ------------------------------------------------------------------ one tender requirement against the register
MAXIMUM = re.compile(r"\b(max(imum)?|not\s+more\s+than|up\s+to|at\s+most)\b", re.I)


def requirement(item: str, text: str = "") -> dict:
    """The type and the size a requirement asks for ('Concrete mixer 5 m3', 'Generator min 100 kVA')."""
    caps = capacities(item) or capacities(text if len(text) < 300 else "")
    return dict(item=item, category=category(item), capacity=caps[0] if caps else None,
                maximum=bool(caps and MAXIMUM.search(item + " " + text)))


def _same_type(req: dict, rec: dict) -> bool:
    if req["category"] and rec.get("category"):
        return req["category"] == rec["category"]
    return same_equipment(req["item"], rec["name"])


def spec_check(req: dict, rec: dict) -> tuple[str, str]:
    """('compatible' | 'unknown' | 'incompatible', why) for one asset or aggregate record against a requirement."""
    need = req.get("capacity")
    if not need:
        return "compatible", ""
    dim, value, written = need
    have = [c for c in rec.get("capacity") or [] if c[0] == dim]
    if not have:
        other = rec.get("capacity") or []
        if rec.get("tare") and dim == "mass":
            return "unknown", f"only a tare (unladen) weight is stated ({rec['tare'][0]}); the payload is not - tare weight is not payload"
        if other:
            return "unknown", f"its stated size ({other[0][2]}) is not comparable with {written}"
        return "unknown", f"size not stated: the tender asks for {written}"
    best = max(c[1] for c in have)
    ok = best <= value if req.get("maximum") else best >= value - 1e-9
    if ok:
        return "compatible", f"{fmt(dim, best)} meets {written}"
    return "incompatible", f"{fmt(dim, best)} does not meet {written}"


def match(req_item: str, req_text: str, required: int, reg: dict) -> dict:
    """The numbers one requirement is judged on, kept separate (CI10): inventory of that type, specification-
    compatible, evidenced (purchase, registration, hire), unknown specification and incompatible, each with its
    records - the assessment, the decision controls and the Technical Agent all read this one result."""
    req = requirement(req_item, req_text)
    rows = {"compatible": [], "unknown": [], "incompatible": []}
    inventory = 0
    for a in reg["assets"]:
        if not _same_type(req, a):
            continue
        st, why = spec_check(req, a)
        inventory += 1
        rows[st].append(dict(a, units=1, why=why, proven=bool(set(a["evidence"]) & PROOF), purchased=int("purchase" in a["evidence"])))
    # aggregates of the same type and size: a repeated invoice is one purchase; the type's quantity is the larger of
    # (distinct purchases) and (the best single statement), never the sum of every mention
    agg: dict = {}
    for r in reg["aggregates"]:
        if not _same_type(req, r):
            continue
        st, why = spec_check(req, r)
        size = tuple(sorted((c[0], round(c[1], 4)) for c in r["capacity"]))
        agg.setdefault((st, size, why if st != "compatible" else ""), []).append((r, why))
    identified_by_state = {k: len(v) for k, v in rows.items()}
    for (st, size, _why), rs in agg.items():
        purchases: dict = {}
        per_doc: dict = {}
        for r, _ in rs:
            q = r["quantity"] if r["quantity_stated"] else 1
            if r["invoice"]:
                purchases[r["invoice"]] = max(purchases.get(r["invoice"], 0), q)
            else:  # a list itemises distinct lines: add them within one document, never across documents
                d = per_doc.setdefault(r["document_id"], {})
                k = " ".join(r["words"]) or r["name"].lower()
                d[k] = max(d.get(k, 0), q)
        listing = max([sum(d.values()) for d in per_doc.values()] or [0])
        units = max(sum(purchases.values()), listing)
        # identified assets of the same state may be the same units the lists count
        units = max(0, units - identified_by_state.get(st, 0))
        if not units:
            continue
        hired = sum((r["quantity"] or 1) for r, _ in rs if ({"hire", "registered_ownership"} & set(r["evidence"])) and not r["invoice"])
        proven_units = min(units, hired)
        purchased = min(units, sum(purchases.values()))
        r0, why = rs[0]
        inventory += units
        mentioned = sum((r["quantity"] if r["quantity_stated"] else 1) for r, _ in rs)
        rows[st].append(dict(r0, units=units, why=why, aggregate=True, repeated=len(rs), duplicates_ignored=max(0, mentioned - units),
                             proven_units=proven_units, proven=proven_units > 0, purchased=purchased,
                             names=sorted({r["name"] for r, _ in rs}), sources=[x for r, _ in rs for x in r["sources"]],
                             evidence=sorted({c for r, _ in rs for c in r["evidence"]})))
    compatible = sum(x["units"] for x in rows["compatible"])
    evidenced = sum(1 for x in rows["compatible"] if not x.get("aggregate") and x["proven"]) + \
        sum(x.get("proven_units", 0) for x in rows["compatible"] if x.get("aggregate"))
    purchased = sum(x.get("purchased", 0) for x in rows["compatible"])
    conflicts = [c for c in reg["conflicts"] if any(c["asset"] == x["name"] for x in rows["compatible"] + rows["unknown"])]
    return dict(requirement=req, required=required, inventory=inventory, compatible=compatible,
                evidenced=min(compatible, evidenced), purchased=min(compatible, purchased), unknown=sum(x["units"] for x in rows["unknown"]),
                incompatible=sum(x["units"] for x in rows["incompatible"]), rows=rows, conflicts=conflicts,
                shortfall=max(0, required - compatible))


def summary_line(m: dict) -> str:
    """One sentence with every number distinct: '4 generators on record; 0 meet 100 kVA (4 × 45 kVA do not)…'."""
    req = m["requirement"]
    item = req["item"]
    parts = [f"{m['inventory']} of this type on record"]
    if req.get("capacity"):
        parts.append(f"{m['compatible']} meet {req['capacity'][2]}")
        if m["incompatible"]:
            parts.append(f"{m['incompatible']} do not ({'; '.join(sorted({x['why'] for x in m['rows']['incompatible']}))})")
        if m["unknown"]:
            parts.append(f"{m['unknown']} of unstated size")
    parts.append(f"{m['evidenced']} evidenced by registration (logbook) or hire documents")
    if m.get("purchased"):
        parts.append(f"{m['purchased']} with purchase evidence (a past purchase, not proof of current availability)")
    if m["shortfall"]:
        parts.append(f"short by {m['shortfall']} of the {m['required']} required")
    return f"{item}: " + "; ".join(parts)
