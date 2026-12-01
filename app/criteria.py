"""Structured tender qualification criteria (2.4).

The Tender Master holds machine-testable rules, not just descriptions, so Studio can recommend the projects,
people and equipment that best meet the evaluation — and say which criteria each one meets.

    personnel   subject = role         rule: qualifications[], registration, min_years, similar_projects
    experience  subject = contract type rule: min_value, count, period_years, scope[]
    financial   subject = metric       rule: min_value, period_years
    equipment   subject = item         rule: quantity, capacity

Criteria come from the tender's qualification and data-sheet pages (quote-verified, Level 2). Tender Master facts
already on file (key personnel and equipment requirements, financial years) fill any category the pages did not
yield, so existing analysed tenders gain criteria without a re-analysis.
"""
import re

from . import llm
from .db import session_scope
from .models import Criterion, Document, Tender, TenderFact

PROMPT_VERSION = "2.4"
CATEGORIES = ["personnel", "experience", "financial", "equipment", "other"]

CRITERIA_SYSTEM = """You extract the evaluation and qualification criteria of a public works tender as testable rules.
For each criterion give: category (personnel | experience | financial | equipment | other), subject (the role, the type
of contract, the financial metric or the equipment item), the requirement exactly as worded, and the numbers it sets:
min_value (Kenya Shillings, a plain number), count (number of contracts or units), period_years (look-back period),
min_years (years of experience), quantity (equipment units). List qualification words (e.g. degree, civil engineering,
registered with EBK) and scope words (e.g. building, roads, market). Use null when the tender does not set a value.
Copy a short excerpt verbatim from the page; criteria whose excerpt is not on the cited page are discarded.
Only criteria the bidder must meet; never procedures, scoring weights or forms to sign."""

CRITERIA_SCHEMA = {
    "type": "object",
    "properties": {"criteria": {"type": "array", "items": {"type": "object", "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "subject": {"type": "string"},
        "requirement": {"type": "string"},
        "min_value": {"type": ["number", "null"]},
        "count": {"type": ["integer", "null"]},
        "period_years": {"type": ["integer", "null"]},
        "min_years": {"type": ["number", "null"]},
        "quantity": {"type": ["integer", "null"]},
        "qualifications": {"type": "array", "items": {"type": "string"}},
        "scope": {"type": "array", "items": {"type": "string"}},
        "document_id": {"type": "integer"},
        "page": {"type": "integer"},
        "excerpt": {"type": "string"},
    }}}},
}

_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(million|m|billion|bn)?", re.I)


def money(text: str) -> float | None:
    m = re.search(r"(?:kes|ksh|kshs\.?|shillings?)\s*(\d[\d,]*(?:\.\d+)?)\s*(million|m\b|billion|bn)?", text or "", re.I) or \
        re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(million|billion|bn)\b", text or "", re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").lower()
    return n * (1e9 if unit in ("billion", "bn") else 1e6 if unit in ("million", "m") else 1)


def _mock_criteria(user: str) -> dict:
    """Test double: reads 'CRITERION category | subject | key=value | ...' lines."""
    out, doc, page = [], 0, 1
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            doc, page = int(m.group(1)), int(m.group(2))
            continue
        for seg in re.findall(r"CRITERION ([^\n]+?)(?=CRITERION |$)", line):
            parts = [p.strip() for p in seg.split("|")]
            if len(parts) < 3:
                continue
            c = dict(category=parts[0], subject=parts[1], requirement=parts[2], min_value=None, count=None, period_years=None,
                     min_years=None, quantity=None, qualifications=[], scope=[], document_id=doc, page=page,
                     excerpt=("CRITERION " + seg).strip()[:100])
            for kv in parts[3:]:
                k, _, v = kv.partition("=")
                if k in ("qualifications", "scope"):
                    c[k] = [x.strip() for x in v.split(",") if x.strip()]
                elif k in c:
                    c[k] = float(v) if k in ("min_value", "min_years") else int(v)
            out.append(c)
    return {"criteria": out}


INSTRUCTION = re.compile(r"\b(submit|provide|attach|enclose|complete|separate|form|per-?\s*\d|supporting|schedule|cv|curriculum)\b", re.I)


def _from_tender_master(tf: dict) -> list[dict]:
    """Criteria implied by Tender Master facts (used for any category the tender pages did not yield)."""
    out = []
    v = tf["key_personnel_requirements"].value if "key_personnel_requirements" in tf else ""
    for item in [x.strip() for x in re.split(r";|\n", v) if x.strip()]:
        role, _, req = item.partition(":")
        if not req or len(role) > 60:
            continue
        yrs = re.search(r"(\d+)\s*(\+\s*)?years?", req, re.I)
        quals = [q.strip() for q in re.split(r",| and |;", re.sub(r"\d+\s*(\+\s*)?years?.*", "", req, flags=re.I)) if q.strip()
                 and not INSTRUCTION.search(q)]  # 'submit PER-1 and a separate PER-2' is how to respond, not a qualification
        out.append(dict(category="personnel", subject=role.strip(), requirement=req.strip(),
                        rule={"min_years": float(yrs.group(1)) if yrs else None, "qualifications": quals},
                        source="tender_master", fact="key_personnel_requirements"))
    v = tf["equipment_requirements"].value if "equipment_requirements" in tf else ""
    for item in [x.strip() for x in re.split(r";|\n", v) if x.strip()]:
        name, _, qty = item.partition(":")
        q = re.search(r"\d+", qty or "")
        out.append(dict(category="equipment", subject=name.strip(), requirement=item,
                        rule={"quantity": int(q.group()) if q else None}, source="tender_master", fact="equipment_requirements"))
    if "financial_years_required" in tf:
        m = re.search(r"\d+", tf["financial_years_required"].value)
        v = tf["financial_years_required"].value
        out.append(dict(category="financial", subject="audited financial statements",
                        requirement=f"Audited financial statements for {v.strip()} years" if re.fullmatch(r"\s*\d+\s*", v or "") else v,
                        rule={"period_years": int(m.group()) if m else None}, source="tender_master", fact="financial_years_required"))
    return out


def extract_criteria(tender_id: int, task_id: int | None = None) -> int:
    """(Re)build the tender's criteria. Idempotent: replaces previous criteria for the tender."""
    from .extraction import page_batches, render_batch, verify_excerpt

    with session_scope() as s:
        tender = s.get(Tender, tender_id)
        docs = s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all()
        pages = [(d.id, n + 1, t) for d in docs for n, t in enumerate(d.pages or [])]
        runs = tender.sections or []
        tf = {f.key: f for f in s.query(TenderFact).filter_by(tender_id=tender_id).all()}
        tfd = {k: type("TF", (), {"value": f.value, "id": f.id})() for k, f in tf.items()}

    def section(d, p):
        return next((r["section_type"] for r in runs if r["document_id"] == d and r["page_start"] <= p <= r["page_end"]), None)

    rx = re.compile(r"qualification|criteri|minimum|similar|experience|turnover|key personnel|equipment", re.I)
    cand = [p for p in pages if section(p[0], p[1]) in ("qualification", "data_sheet") and rx.search(p[2] or "")]
    if not runs:
        cand = [p for p in pages if rx.search(p[2] or "")]
    cand = cand[:30]
    found = []
    page_text = {(d, p): t for d, p, t in pages}
    for batch in page_batches(cand) if cand else []:
        out = llm.call(name="tender_criteria", version=PROMPT_VERSION, system=CRITERIA_SYSTEM, user=render_batch(batch),
                       schema=CRITERIA_SCHEMA, level=2, mock=_mock_criteria, task_id=task_id, scope="tender", scope_id=tender_id)
        for c in out.get("criteria", []):
            if c.get("category") not in CATEGORIES or not (c.get("subject") or "").strip():
                continue
            ok = verify_excerpt(page_text, c.get("document_id"), c.get("page"), c.get("excerpt"))
            if not ok:
                continue
            rule = {k: c.get(k) for k in ("min_value", "count", "period_years", "min_years", "quantity")}
            if rule["min_value"] is None:
                rule["min_value"] = money(c.get("requirement", ""))
            rule["qualifications"] = c.get("qualifications") or []
            rule["scope"] = c.get("scope") or []
            found.append(dict(category=c["category"], subject=c["subject"].strip()[:300], requirement=c.get("requirement") or "",
                              rule=rule, source="tender_document", document_id=c.get("document_id"), page=c.get("page"),
                              excerpt=c.get("excerpt"), verified_quote=True))
    have = {c["category"] for c in found}
    for c in _from_tender_master(tfd):
        if c["category"] not in have or (c["category"] == "personnel" and not any(
                x["category"] == "personnel" and _same_role(x["subject"], c["subject"]) for x in found)):
            found.append(dict(category=c["category"], subject=c["subject"], requirement=c["requirement"], rule=c["rule"],
                              source="tender_master", page=tf[c["fact"]].page if c["fact"] in tf else None,
                              document_id=tf[c["fact"]].document_id if c["fact"] in tf else None,
                              excerpt=tf[c["fact"]].excerpt if c["fact"] in tf else None, verified_quote=True))
    with session_scope() as s:
        s.query(Criterion).filter_by(tender_id=tender_id).delete()
        for c in found:
            s.add(Criterion(tender_id=tender_id, **c))
        s.get(Tender, tender_id).criteria_status = "extracted" if found else "none_found"
    return len(found)


def _same_role(a: str, b: str) -> bool:
    ta = set(re.findall(r"[a-z]{3,}", a.lower())) - {"the", "and", "key", "staff"}
    tb = set(re.findall(r"[a-z]{3,}", b.lower())) - {"the", "and", "key", "staff"}
    return bool(ta and tb and (ta <= tb or tb <= ta or len(ta & tb) >= 2))


def _from_tender_text(s, tender_id: int) -> list[dict]:
    """Criteria the tender states in its own requirement sentences (requirements.stated_requirements): read from the
    pages, not from a model's extraction, so a fresh analysis that returns fewer facts still yields the same register."""
    from . import requirements as treq
    out = []
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id).all():
        st = treq.stated_requirements(d.pages or [])
        for p in st["personnel"]:
            out.append(dict(category="personnel", subject=p["role"], requirement=p["text"], rule={"min_years": None, "qualifications": []},
                            document_id=d.id, page=p["page"], excerpt=p["text"]))
        for e in st["equipment"]:
            out.append(dict(category="equipment", subject=e["item"], requirement=f"{e['item']}: {e['quantity'] or ''}".strip(" :"),
                            rule={"quantity": e["quantity"]}, document_id=d.id, page=e["page"], excerpt=e["text"]))
        for f in st["financial"][:1]:
            out.append(dict(category="financial", subject="audited financial statements",
                            requirement=f"Audited financial statements for {f['years']} years", rule={"period_years": f["years"]},
                            document_id=d.id, page=f["page"], excerpt=f["text"]))
        if out:
            break
    return out


def merge_master_criteria(tender_id: int) -> int:
    """Add Tender Master requirements the tender pages did not yield as criteria (2.5): every listed equipment item
    and every listed personnel role, even when the document pass found only some of them. Idempotent, no AI."""
    added = 0
    with session_scope() as s:
        tf = {f.key: f for f in s.query(TenderFact).filter_by(tender_id=tender_id).all()}
        tfd = {k: type("TF", (), {"value": f.value, "id": f.id})() for k, f in tf.items()}
        have = s.query(Criterion).filter_by(tender_id=tender_id).all()
        for c in _from_tender_master(tfd):
            same = [x for x in have if x.category == c["category"]]
            mine = next((x for x in same if x.source == "tender_master" and x.subject.strip().lower() == c["subject"].strip().lower()), None)
            if mine is not None:  # read again with the current rules (idempotent)
                if mine.rule != c["rule"] or mine.requirement != c["requirement"]:
                    mine.rule, mine.requirement = c["rule"], c["requirement"]
                continue
            if c["category"] == "financial" and same:
                continue
            if c["category"] == "personnel" and any(_same_role(x.subject, c["subject"]) for x in same):
                continue
            if c["category"] == "equipment" and any(_same_role(x.subject, c["subject"]) or
                                                    set(re.findall(r"[a-z]{4,}", x.subject.lower())) & set(re.findall(r"[a-z]{4,}", c["subject"].lower()))
                                                    for x in same):
                continue
            f = tf.get(c["fact"])
            s.add(Criterion(tender_id=tender_id, category=c["category"], subject=c["subject"], requirement=c["requirement"],
                            rule=c["rule"], source="tender_master", page=f.page if f else None,
                            document_id=f.document_id if f else None, excerpt=f.excerpt if f else None, verified_quote=True))
            added += 1
        s.flush()
        have = s.query(Criterion).filter_by(tender_id=tender_id).all()
        for c in _from_tender_text(s, tender_id):  # 2.0: the tender's own sentences, whatever the extraction returned
            same = [x for x in have if x.category == c["category"]]
            if c["category"] == "financial" and same:
                continue
            if c["category"] == "personnel" and any(_same_role(x.subject, c["subject"]) for x in same):
                continue
            if c["category"] == "equipment" and any(set(re.findall(r"[a-z]{4,}", x.subject.lower())) & set(re.findall(r"[a-z]{4,}", c["subject"].lower()))
                                                    for x in same):
                continue
            row = Criterion(tender_id=tender_id, source="tender_document", verified_quote=True, **c)
            s.add(row)
            have.append(row)
            added += 1
    return added


def ensure_criteria(tender_id: int, task_id: int | None = None) -> int:
    """Extract once per tender (existing analysed tenders gain criteria on their next re-run); Tender Master
    requirements are merged in on every run."""
    with session_scope() as s:
        done = bool(s.get(Tender, tender_id).criteria_status)
    n = 0 if done else extract_criteria(tender_id, task_id)
    return n + merge_master_criteria(tender_id)


def criteria_for(s, tender_id: int) -> list[Criterion]:
    return s.query(Criterion).filter_by(tender_id=tender_id).order_by(Criterion.category, Criterion.id).all()
