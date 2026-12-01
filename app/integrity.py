"""Knowledge Integrity Layer (2.6).

One deterministic pass after every preparation run, over every answer, whichever route wrote it: record binding,
document search, AI review, customer decision, calculation, recovered history. It enforces that an answer belongs in
that exact field, for that exact entity, under those exact conditions:

    entity ownership    a person's particulars on a PER-2 come from that person's own record or documents;
                        an equipment form's details from that item's record (a roller never takes a truck's details)
    period context      a financial figure in a year's column comes from that year
    applicability       conditional rules are re-evaluated after all evidence has arrived (owned equipment: no owner or
                        rental agreement; an unassigned role's CV waits for the person)
    temporal validity   certificates and registrations that expire before the tender closes are flagged
    validation outcome  structure · entity · evidence · applicability · accounting, recorded per answer

Violations are withdrawn with the reason (never silently): the Inspector shows what was removed and why.
"""
import re
from datetime import date

from . import binding
from .db import session_scope
from .models import Answer, CompanyFact, Document, Field, Form, Job, Response

PREPARED = ("populated", "approved", "proposed")
PERSONAL = re.compile(r"birth|address|e-?mail|telephone|phone|qualif|language|employ|years|experience|nationality|"
                      r"citizenship|registration|education|academic|certif|signature of|declarant|\bname of contractor", re.I)


def _name_words(n: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (n or "").lower())}


def _withdraw(a: Answer, why: str, status="missing_evidence"):
    tr = list(a.trace or [])
    tr.append({"step": "integrity", "status": status, "reason": why, "previous": {"status": a.status, "value": str(a.value)[:160]}})
    a.trace, a.status, a.reason, a.value = tr, status, why, None


def _page_text(s, ref: str, cache: dict) -> str:
    m = re.match(r"doc:(\d+):p(\d+)", ref)
    if not m:
        return ""
    d, p = int(m.group(1)), int(m.group(2))
    if d not in cache:
        doc = s.get(Document, d)
        cache[d] = doc.pages if doc else []
    pages = cache[d] or []
    return pages[p - 1] if 0 < p <= len(pages) else ""


def _year_of(name: str) -> int | None:
    yrs = re.findall(r"(?:19|20)\d{2}", name or "")
    return int(yrs[-1]) if yrs else None


def integrity_pass(job_id: int) -> dict:
    report = {"withdrawn": [], "not_applicable": [], "expired": [], "outcomes": 0}
    with session_scope() as s:
        job = s.get(Job, job_id)
        from .preparation import job_forms, snapshot_facts, tender_facts, _parse_date

        facts = snapshot_facts(s, job)
        by_id = {f.id: f for f in facts}
        canon, _ = binding.person_clusters(facts)
        tf = tender_facts(s, job.tender_id)
        closing = _parse_date(tf["closing_date"].value) if "closing_date" in tf else None
        forms = {fm.id: fm for fm in job_forms(s, job).all()}
        rows = (s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                .filter(Answer.job_id == job_id, Field.form_id.in_(list(forms))).all())
        by_form: dict = {}
        for a, f in rows:
            by_form.setdefault(f.form_id, []).append((a, f))
        pages: dict = {}

        def same_person(entity: str, person: str) -> bool:
            ce, cp = canon.get(entity.strip(), entity.strip()), canon.get(person.strip(), person.strip())
            return ce.lower() == cp.lower() or entity.strip().lower() == person.strip().lower()

        for fid, items in by_form.items():
            fm = forms[fid]
            key_of = {f.field_key.split("/", 1)[1]: (a, f) for a, f in items}
            # ---------------- PER-2: one person per form instance
            if fm.template_family == "PER-2":
                na = key_of.get("name")
                person = na[0].value if na and na[0].status in PREPARED and isinstance(na[0].value, str) else None
                for a, f in items:
                    if a.customer_edited or f.field_key.endswith(("/name", "/position", "/tenderer_name")):
                        continue
                    if person is None:
                        if f.source_class in ("decision", "company") and f.field_type != "signature" and \
                                a.status not in ("awaiting_decision", "not_applicable", "reserved_for_signature"):
                            role = f"the {fm.instance_label}" if fm.instance_label else "the person for this CV"
                            _withdraw(a, f"Prepared once {role} is named (no person assigned to this CV yet)", "awaiting_decision")
                            report["withdrawn"].append(f.field_key)
                        continue
                    if a.status not in PREPARED or f.source_class not in ("decision", "company"):
                        continue
                    if f.source_class == "company" and not PERSONAL.search(f.label or ""):
                        continue  # the employer's details are the company's
                    for r in map(str, a.source_refs or []):
                        if r.startswith("fact:") and r[5:].isdigit() and int(r[5:]) in by_id:
                            fx = by_id[int(r[5:])]
                            if fx.entity_type in ("person", "shareholder") and not same_person(fx.entity_name, person):
                                _withdraw(a, f"Integrity check: the evidence (fact {fx.id}) belongs to {fx.entity_name}, "
                                             f"not {person} — withdrawn")
                                report["withdrawn"].append(f.field_key)
                                break
                        if r.startswith("doc:"):
                            txt = _page_text(s, r, pages).lower()
                            if txt and len(_name_words(person) & _name_words(txt)) < min(2, len(_name_words(person))):
                                _withdraw(a, f"Integrity check: the quoted page ({r}) does not mention {person} — withdrawn")
                                report["withdrawn"].append(f.field_key)
                                break
            # ---------------- Equipment: one item per form instance
            if fm.template_family == "EQU" and fm.instance_label:
                item = re.sub(r"\s*\(required:.*\)$", "", fm.instance_label)
                for a, f in items:
                    if a.customer_edited or a.status not in PREPARED or not (f.attribute_hint or "").startswith("equipment."):
                        continue
                    for r in map(str, a.source_refs or []):
                        if r.startswith("fact:") and r[5:].isdigit() and int(r[5:]) in by_id:
                            fx = by_id[int(r[5:])]
                            if fx.entity_type == "equipment" and not binding.same_equipment(item, fx.entity_name):
                                _withdraw(a, f"Integrity check: the record (fact {fx.id}) is for '{fx.entity_name}', not '{item}' — withdrawn")
                                report["withdrawn"].append(f.field_key)
                                break
                        if r.startswith("doc:"):
                            txt = _page_text(s, r, pages).lower()
                            want = binding.equipment_words(item)
                            if txt and len(want & _name_words(txt)) < (len(want) + 1) // 2:  # 2.6.2: half the distinctive words
                                _withdraw(a, f"Integrity check: the quoted page ({r}) does not mention '{item}' — withdrawn")
                                report["withdrawn"].append(f.field_key)
                                break
                # applicability, re-evaluated after all evidence: owned equipment has no owner or rental agreement
                src = key_of.get("source")
                owned = src and src[0].status in PREPARED and re.search(r"\bown", str(src[0].value or ""), re.I)
                for k in ("owner", "agreements"):
                    x = key_of.get(k)
                    if x and owned and not x[0].customer_edited and x[0].status != "not_applicable":
                        tr = list(x[0].trace or [])
                        tr.append({"step": "integrity", "status": "not_applicable",
                                   "reason": "Owned by the tenderer: the form says to omit this for owned equipment",
                                   "previous": {"status": x[0].status, "value": str(x[0].value)[:160]}})
                        x[0].trace, x[0].status, x[0].value = tr, "not_applicable", None
                        x[0].reason = "Owned by the tenderer (the form says to omit this for owned equipment)"
                        report["not_applicable"].append(x[1].field_key)
            # ---------------- Financial period context
            for a, f in items:
                m = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint or "")
                if not m or a.customer_edited or a.status not in PREPARED or m.group(1) in ("year", "currency", "fx"):
                    continue
                yr_a = key_of.get(f"year_{m.group(2)}")
                year = int(yr_a[0].value) if yr_a and str(yr_a[0].value or "").isdigit() else None
                if not year:
                    continue
                for r in map(str, a.source_refs or []):
                    if r.startswith("fact:") and r[5:].isdigit() and int(r[5:]) in by_id:
                        fx = by_id[int(r[5:])]
                        fy = _year_of(fx.entity_name) if fx.entity_type == "financial_period" else None
                        if fy and fy != year:
                            _withdraw(a, f"Integrity check: the figure (fact {fx.id}) is for {fy}, not {year} — withdrawn")
                            report["withdrawn"].append(f.field_key)
                            break
                    if r.startswith("doc:"):
                        txt = _page_text(s, r, pages)
                        if txt and str(year) not in txt:
                            _withdraw(a, f"Integrity check: the quoted page ({r}) does not show {year} — withdrawn")
                            report["withdrawn"].append(f.field_key)
                            break
        # ---------------- temporal validity and validation outcomes, every answer
        for a, f in rows:
            if a.status in PREPARED and isinstance(a.value, str) and closing and \
                    re.search(r"valid|expir|until|renew", (a.value or "") + " " + (f.label or ""), re.I):
                ys = [int(y) for y in re.findall(r"\b(20\d{2})\b", a.value)]
                if ys and max(ys) < closing.year and a.status == "populated" and not a.customer_edited:
                    a.status = "proposed"
                    a.derivation = (a.derivation or "") + f" — validity ends {max(ys)}, before the tender closes ({closing:%d %B %Y}): confirm a current certificate"
                    report["expired"].append(f.field_key)
            if a.status in PREPARED:
                outcome = _outcome(a, f)
                tr = [t for t in (a.trace or []) if t.get("step") != "validation"]
                tr.append({"step": "validation", "note": outcome})
                a.trace = tr
                report["outcomes"] += 1
    return report


def _outcome(a: Answer, f: Field) -> str:
    refs = [str(r) for r in a.source_refs or []]
    trace = a.trace or []
    entity = "✗" if any(t.get("step") == "integrity" for t in trace) else "✓"
    evidence = "✓" if refs or re.search(r"calculated|Required by the tender|Years required|Currency|Accounting period|no conversion",
                                         a.derivation or "") else "?"
    accounting = "✗" if any(t.get("step") == "financial_examiner" for t in trace) else ("✓" if (f.attribute_hint or "").startswith(("fin:", "calc:")) else "–")
    structure = "✓"
    if f.field_type == "table" and isinstance(a.value, list):
        cols = f.columns or []
        empty = sum(1 for r in a.value if isinstance(r, dict) for c in cols if not str(r.get(c, "") or "").strip())
        structure = "✓" if not empty else f"{empty} empty cell(s)"
    return f"structure {structure} · entity {entity} · evidence {evidence} · applicability ✓ · accounting {accounting}"


def validation_line(a: Answer) -> str:
    return next((t.get("note") for t in reversed(a.trace or []) if t.get("step") == "validation"), "")
