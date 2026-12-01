"""Real-world qualification A2: the information-utilisation register of a job - every current Company Master record and
every company document, and what Studio did with it in this tender.

A report over Studio's own provenance (answer source references, the production plan's evidence sources); it decides no
answer and calls no AI. Each record is one of:

  used               an answer of this job cites it, or the plan places its document as evidence
  located_awaiting_customer  Studio found it for a requirement, but only the customer can complete it (a certified
                     copy, a renewal) - a customer action, never a Studio gap
  available_unused   the tender asks for this kind of information, the field is still open, and Studio holds it:
                     Studio's own defect to correct - never presented to the customer as missing evidence
  not_selected       the tender's fields of this kind are answered from other records (another person, project, year
                     or a duplicate of the same value)
  not_requested      this tender asks for nothing of this kind
  excluded           superseded or quarantined: never used, by design

The independent discovery check (independent_assurance, ChatGPT's A04) measures company-level fields separately and
independently; this register is Studio's own account and covers every domain."""
import re
from collections import Counter, defaultdict

from .models import Answer, CompanyFact, Document, Job

DOMAIN_OF_ENTITY = {"company": "company", "certificate": "registration", "person": "personnel", "financial_period": "financial",
                    "project": "experience", "equipment": "equipment", "bank": "financial", "shareholder": "ownership"}
DOMAIN_LABEL = {"company": "Company details", "registration": "Registrations and certificates", "personnel": "Key personnel",
                "financial": "Financial records", "experience": "Contract experience", "equipment": "Equipment",
                "ownership": "Ownership and directors", "litigation": "Litigation history", "other": "Other"}
FORM_DOMAIN = [(r"^FIN|turnover|financial", "financial"), (r"^PER|personnel|resume", "personnel"), (r"^EQU|equipment", "equipment"),
               (r"^EXP|experience", "experience"), (r"^CON|litigation", "litigation"),
               (r"^ELI|business questionnaire|form of tender|tenderer information", "company")]
FILLED = ("populated", "approved", "proposed")
CLOSED = ("not_applicable", "out_of_scope", "reserved_for_signature")
STOP = {"of", "the", "and", "or", "a", "an", "no", "number", "name", "date", "details", "for", "in", "to", "type"}
ATTR_ALIAS = {"telephone": {"phone", "tel", "mobile"}, "email": {"mail"}, "kra_pin": {"pin", "tax"}, "registration_number": {"registration", "incorporation"},
              "legal_name": {"company", "business", "firm", "tenderer"}, "postal_address": {"postal", "box"},
              "physical_address": {"physical", "location", "street"}, "turnover": {"turnover", "revenue"}, "revenue": {"turnover", "revenue"},
              "net_worth": {"worth", "equity"}, "contract_value": {"amount", "value"}, "manufacturer": {"make"}}


def _domain_of_field(hint: str, family: str) -> str:
    h = (hint or "").split(",")[0].strip()
    if h.startswith(("fin:", "calc:avg_turnover", "records:financial")):
        return "financial"
    if h.startswith(("person.", "records:person")):
        return "personnel"
    if h.startswith("equipment."):
        return "equipment"
    if h.startswith("records:projects"):
        return "experience"
    if h.startswith(("records:directors", "records:partners", "records:shareholders")):
        return "ownership"
    if h.startswith("company."):
        return "registration" if re.search(r"nca|certificate|licen[cs]e|agpo|tax_compliance", h) else "company"
    for rx, d in FORM_DOMAIN:
        if re.search(rx, family or "", re.I):
            return d
    return "other"


def _words(s: str) -> set[str]:
    w = {x.rstrip("s") for x in re.findall(r"[a-z]+", (s or "").lower()) if x not in STOP and len(x) > 2}
    return w


GENERIC = {"registration", "company", "total", "other", "current"}
DISTINCT = {"country", "year", "cash", "flow", "percentage", "nationality", "capital", "share"}


def _matches(attr: str, label: str, hint: str) -> bool:
    """Conservative: a bound field matches only its own attribute; an unbound field only when its label carries every
    distinctive word of the attribute (or an alias) and names nothing the attribute does not."""
    tail = re.sub(r"@\d+$", "", (hint or "").split(",")[0].strip().split(".")[-1].split(":")[-1])
    if tail:
        return tail == attr or tail in ATTR_ALIAS.get(attr, set())
    lw, aw = _words(label), _words(attr.replace("_", " "))
    if (lw & DISTINCT) - aw:
        return False
    key = aw - GENERIC
    return bool(key) and (key <= lw or bool(ATTR_ALIAS.get(attr, set()) & lw))


def register(s, job_id: int, plan: dict | None = None) -> dict:
    from . import preparation as prep
    from .form_register import canonical
    job = s.get(Job, job_id)
    answers = {a.field_id: a for a in s.query(Answer).filter_by(job_id=job_id)}
    fields = []  # (field, form, domain, answer)
    for fm in prep.job_forms(s, job).all():
        fam = canonical(fm.code or "", fm.title or "", fm.template_family or fm.family) or fm.code or ""
        for fl in fm.fields:
            fields.append((fl, fm, _domain_of_field(fl.attribute_hint, fam), answers.get(fl.id)))
    used_by: dict[int, list] = defaultdict(list)
    doc_used: dict[int, list] = defaultdict(list)
    for fl, fm, dom, a in fields:
        for r in (a.source_refs if a else None) or []:
            kind, _, rid = str(r).partition(":")
            if rid.isdigit():
                where = f"{fm.instance_label or fm.title or fm.code} · {fl.label}"
                (used_by if kind == "fact" else doc_used if kind == "doc" else {}).setdefault(int(rid), []).append(where)
    placed = defaultdict(list)  # document -> [(from, to, where)] pages the plan places as evidence
    held = defaultdict(list)    # pages located for a requirement that awaits the customer
    for item in (plan or {}).get("items") or []:
        for o in item.get("outputs") or []:
            src = o.get("source") or {}
            d = src.get("document_id")
            if not d or o.get("kind") == "form":
                continue
            where = f"{item.get('label')}: {o.get('title')}"
            pg = [x for x in src.get("pages") or [] if isinstance(x, int)]
            if o.get("state") in ("ready", "proposed"):
                doc_used[int(d)].append(where)
                if pg:
                    placed[int(d)].append((min(pg), max(pg), where))
            elif pg:  # located by Studio, but the tender needs something only the customer can supply (a certified copy)
                held[int(d)].append((min(pg), max(pg), f"{where} - {o.get('why') or 'customer action'}"))
    open_fields = defaultdict(list)  # domain -> open applicable fields
    asked = Counter(dom for _, _, dom, _ in fields)  # the tender asks for this kind of information at all
    for fl, fm, dom, a in fields:
        st = a.status if a else None
        if st in CLOSED or fl.source_class in ("authorisation", "decision", "tender"):
            continue
        if st in (None, "missing_evidence") and not any(str(r).startswith("fact:") for r in (a.source_refs if a else None) or []):
            open_fields[dom].append((fl, fm))
    facts = s.query(CompanyFact).filter_by(company_id=job.company_id).order_by(CompanyFact.id).all()
    entity_used = {(f.entity_type, (f.entity_name or "").lower()) for f in facts if f.id in used_by}
    fact_by_id = {f.id: f for f in facts}
    form_entities = defaultdict(set)  # form -> the people / items / projects / years its answers already cite
    for fl, fm, dom, a in fields:
        for r in (a.source_refs if a else None) or []:
            k, _, rid = str(r).partition(":")
            if k == "fact" and rid.isdigit() and int(rid) in fact_by_id:
                ff = fact_by_id[int(rid)]
                form_entities[fm.id].add((ff.entity_type, (ff.entity_name or "").lower()))
    rows = []
    for f in facts:
        dom = DOMAIN_OF_ENTITY.get(f.entity_type, "other")
        row = dict(id=f.id, domain=dom, entity=f.entity_name, attribute=f.attribute, value=str(f.value)[:120],
                   document_id=f.document_id, page=f.page, used_in=used_by.get(f.id, [])[:6])
        if f.superseded_in is not None or f.review_status == "quarantined":
            row.update(status="excluded", reason="Superseded or quarantined in the Company Master")
        elif re.search(r"\bnot (found|stated|provided|available)\b|^\s*(n/?a|none|-)\s*$", str(f.value or ""), re.I):
            row.update(status="excluded", reason="The record holds no value (the reader noted it was not found)")
        elif f.id in used_by:
            row.update(status="used", reason=f"Used in {len(used_by[f.id])} field(s)")
        elif any(a <= (f.page or -1) <= b for a, b, _ in placed.get(f.document_id or -1, [])):
            row.update(status="used", reason="Its source page is placed in the draft as evidence",
                       used_in=[w for a, b, w in placed[f.document_id] if a <= f.page <= b][:6])
        elif any(a <= (f.page or -1) <= b for a, b, _ in held.get(f.document_id or -1, [])):
            row.update(status="located_awaiting_customer", reason="Located for a requirement that needs the customer",
                       used_in=[w for a, b, w in held[f.document_id] if a <= f.page <= b][:6])
        else:
            entity_level = f.entity_type in ("person", "project", "equipment", "financial_period")
            ent = (f.entity_type, (f.entity_name or "").lower())
            candidates = [(fl, fm) for fl, fm in open_fields.get(dom, []) if _matches(f.attribute, fl.label or "", fl.attribute_hint or "")
                          and (not entity_level or ent in form_entities.get(fm.id, set()))]
            if entity_level and (f.entity_type, (f.entity_name or "").lower()) not in entity_used and asked[dom]:
                row.update(status="not_selected", reason=f"This {f.entity_type.replace('_', ' ')} was not chosen for this tender")
            elif candidates:
                fl, fm = candidates[0]
                row.update(status="available_unused", reason=f"Open field '{fl.label}' on {fm.instance_label or fm.title or fm.code} could use it",
                           candidate_field_id=fl.id)
            elif asked[dom]:
                row.update(status="not_selected", reason="The tender's fields of this kind are answered from other records")
            else:
                row.update(status="not_requested", reason=f"This tender asks for no {DOMAIN_LABEL[dom].lower()}")
        rows.append(row)
    used_docs = {r["document_id"] for r in rows if r["status"] == "used" and r["document_id"]} | set(doc_used)
    docs = []
    for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).order_by(Document.id):
        n = sum(1 for r in rows if r["document_id"] == d.id)
        st = "used" if d.id in used_docs else ("available_unused" if any(r["document_id"] == d.id and r["status"] == "available_unused" for r in rows)
                                               else "not_used")
        docs.append(dict(id=d.id, filename=d.filename, doc_type=d.doc_type, facts=n, status=st, used_in=(doc_used.get(d.id) or [])[:6]))
    counts = Counter(r["status"] for r in rows)
    by_domain = {DOMAIN_LABEL[d]: dict(Counter(r["status"] for r in rows if r["domain"] == d)) for d in DOMAIN_LABEL
                 if any(r["domain"] == d for r in rows)}
    usable = sum(counts[k] for k in ("used", "located_awaiting_customer", "available_unused"))
    return {"schema": "studio.information-utilisation.v1", "facts": rows, "documents": docs, "counts": dict(counts),
            "by_domain": by_domain,
            "rate": round((counts["used"] + counts["located_awaiting_customer"]) / usable, 3) if usable else None,
            "note": "(Used + located) ÷ (used + located + available but unused). Records not selected or not requested by this tender are not counted "
                    "against Studio. Studio's own account; the independent discovery check is separate."}
