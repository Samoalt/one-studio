"""Knowledge Inspector (2.4): why a field holds the answer it holds — or why it is still empty.

For any field: the field contract (source class, binding, decision), every resolution attempt in order (including the
ones that failed), the evidence behind the final answer, candidate facts, financial candidates per year, and a
diagnosis of where the pipeline stopped:

    never extracted · extracted under another name · extracted but not retrieved · evidence conflict ·
    rejected by the Form Reasoner · rejected by the Examiner · waiting for a decision · proposed · resolved
"""
import re

from . import binding
from .db import session_scope
from .models import Answer, CompanyFact, Field, Form, Job, Response, TenderFact
from .preparation import _fin_candidates, _person_facts, latest_responses, snapshot_facts

STEP_LABEL = {
    "field_contract": "Field contract", "mandate": "Mandate", "applicability": "Applicability",
    "company_master": "Company Master binding", "document_search": "Original document search", "proposal": "Studio proposal",
    "tender_response_master": "Tender Response Master (decisions and proposals)", "tender_master": "Tender Master",
    "calculation": "Deterministic calculation", "authorisation": "Authorisation", "routing": "Routing",
    "statement_search": "Financial statement search", "form_reasoner": "Form Reasoner (whole-form review)",
    "examiner": "Examiner", "regression_guard": "Regression guard",
    "knowledge_feedback": "Knowledge feedback (recalculated after new facts)",
    "integrity": "Knowledge Integrity check", "validation": "Validation outcome", "financial_examiner": "Financial Examiner",
}


def provenance(a: Answer) -> str | None:
    """Where a prepared answer came from (2.4.1)."""
    if a.status not in ("populated", "approved", "proposed"):
        return None
    if a.customer_edited:
        return "Customer edit"
    refs = [str(r) for r in a.source_refs or []]
    d = a.derivation or ""
    if any(r.startswith("proposal:") for r in refs):
        return "Studio proposal (awaiting confirmation)"
    if "Form Reasoner" in d or "reasoner" in refs:
        return "AI reasoning"
    if re.search(r"calculated|Average of|Years required|Currency of|Accounting period|no conversion", d):
        return "Deterministic calculation"
    if any(r.startswith("doc:") for r in refs) or "original" in d.lower() or "recovered" in d.lower():
        return "Targeted evidence retrieval"
    if any(r.startswith("response:") for r in refs):
        return "Customer decision"
    if any(r.startswith("tender_fact:") for r in refs):
        return "Tender Master"
    if any(r.startswith("fact:") for r in refs):
        return "Canonical knowledge (Company Master)"
    return "Unattributed"

ORIGINS = {
    "resolved": "Resolved", "customer_edit": "Customer edit", "proposed": "Proposed — awaiting confirmation",
    "not_applicable": "Not applicable", "out_of_scope": "Not in scope", "signature": "Signature block",
    "awaiting_decision": "Waiting for a customer decision", "examiner": "Rejected by the Examiner",
    "reasoner": "Rejected by the Form Reasoner", "conflict": "Evidence conflict",
    "not_retrieved": "Extracted but not retrieved", "other_name": "Possibly extracted under another name",
    "never_extracted": "Never extracted (not in the Company Master)", "person_record": "Not in the selected person's record",
    "no_evidence": "No evidence found",
}

_W = re.compile(r"[a-z]{3,}")
_STOP = {"the", "and", "for", "name", "date", "number", "details", "insert", "with", "this", "that", "tenderer", "year"}


def _words(t):
    return set(_W.findall((t or "").lower().replace("_", " "))) - _STOP


def related_facts(f: Field, facts, limit=6) -> list:
    """Facts that share words with the field — to spot information extracted under another attribute name."""
    hint = _words((f.attribute_hint or "").split(".")[-1])
    label = _words(f.label)
    scored = []
    for x in facts:
        aw = _words(x.attribute)
        sc = 2 * len(hint & aw) + len(label & aw)
        if sc >= 2:  # one shared generic word is not a match
            scored.append((sc, x))
    scored.sort(key=lambda t: -t[0])
    return [x for _, x in scored[:limit]]


def diagnose(a: Answer, f: Field, facts) -> dict:
    tr = a.trace or []
    st = a.status
    code = None
    if a.customer_edited:
        code = "customer_edit"
    elif st in ("populated", "approved"):
        code = "resolved"
    elif st == "proposed":
        code = "proposed"
    elif st == "not_applicable":
        code = "not_applicable"
    elif st == "out_of_scope":
        code = "out_of_scope"
    elif st == "reserved_for_signature":
        code = "signature"
    elif st == "awaiting_decision":
        code = "awaiting_decision"
    elif st == "failed_validation":
        code = "examiner"
    elif st == "conflicting_evidence":
        code = "conflict"
    elif any(t.get("step") == "form_reasoner" for t in tr) or "Form Reasoner rejected" in (a.reason or ""):
        code = "reasoner"
    elif f.source_class == "company" and (f.attribute_hint or "").startswith("company."):
        attr = f.attribute_hint.split(".", 1)[1]
        aliases = set(binding.COMPANY_ALIASES.get(attr, [attr]))
        if any(x.entity_type == "company" and x.attribute in aliases for x in facts):
            code = "not_retrieved"
        elif related_facts(f, [x for x in facts if x.entity_type == "company"]):
            code = "other_name"
        else:
            code = "never_extracted"
    elif f.source_class == "decision" and (f.decision_key or "").startswith("key_personnel"):
        code = "person_record"
    elif f.source_class == "derived" and (f.attribute_hint or "").startswith(("fin:", "calc:")):
        code = "never_extracted"
    else:
        code = "no_evidence"
    return {"code": code, "label": ORIGINS[code], "provenance": provenance(a)}


def history_line(a: Answer) -> str:
    parts = []
    for t in a.trace or []:
        if t.get("step") == "field_contract":
            continue
        lab = STEP_LABEL.get(t.get("step"), t.get("step"))
        st = t.get("status") or t.get("note") or ""
        parts.append(f"{lab}: {st.replace('_', ' ') if st else ''}".strip())
    return " → ".join(parts)


def _fact_view(x: CompanyFact) -> dict:
    return {"id": x.id, "entity": f"{x.entity_type} · {x.entity_name}", "attribute": x.attribute, "value": x.value,
            "page": x.page, "document_id": x.document_id, "excerpt": x.excerpt, "verified": bool(x.verified_quote),
            "status": x.review_status}


def inspect(job_id: int, answer_id: int) -> dict:
    with session_scope() as s:
        a = s.get(Answer, answer_id)
        if a is None or a.job_id != job_id:
            raise KeyError("answer")
        f = s.get(Field, a.field_id)
        fm = s.get(Form, f.form_id)
        job = s.get(Job, job_id)
        facts = snapshot_facts(s, job)
        by_id = {x.id: x for x in facts}
        used: dict = {}
        for a2, f2 in s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all():
            for r in a2.source_refs or []:
                if str(r).startswith("fact:"):
                    used.setdefault(str(r)[5:], []).append(f2.field_key)
        evidence = []
        for r in a.source_refs or []:
            kind, _, ref = str(r).partition(":")
            if kind == "fact" and ref.isdigit() and int(ref) in by_id:
                x = by_id[int(ref)]
                evidence.append({"kind": "Company Master candidate (recovered by the Form Agent)" if x.review_status == "candidate"
                                 else "Company Master fact", **_fact_view(x), "used_by": used.get(ref, [])})
            elif kind == "tender_fact" and ref.isdigit() and (t := s.get(TenderFact, int(ref))):
                evidence.append({"kind": "Tender Master", "entity": t.key, "attribute": t.key, "value": t.value, "page": t.page,
                                 "excerpt": t.excerpt, "verified": bool(t.verified_quote)})
            elif kind == "response" and ref.isdigit() and (rs := s.get(Response, int(ref))):
                evidence.append({"kind": "Customer decision", "entity": rs.question_key, "attribute": f"revision {rs.revision}",
                                 "value": rs.value if isinstance(rs.value, str) else ", ".join(map(str, rs.value or [])), "verified": True})
            elif kind == "proposal":
                evidence.append({"kind": "Studio proposal (not yet confirmed)", "entity": ref, "attribute": "", "value": "", "verified": False})
            else:
                evidence.append({"kind": kind, "entity": ref, "attribute": "", "value": "", "verified": False})
        rel = []
        if f.source_class == "company":
            rel = [_fact_view(x) for x in related_facts(f, [x for x in facts if x.entity_type == "company"])]
        elif f.source_class == "decision" and (f.decision_key or "").startswith("key_personnel"):
            responses = latest_responses(s, job_id)
            names = [str(r.value) for k, r in responses.items() if k.startswith("key_personnel")]
            rel = [_fact_view(x) for n in names for x in _person_facts(facts, n)][:20]
        return {
            "answer": a, "field": f, "form": fm, "diagnosis": diagnose(a, f, facts),
            "steps": [dict(t, label=STEP_LABEL.get(t.get("step"), t.get("step"))) for t in (a.trace or [])],
            "evidence": evidence, "related": rel, "fin": _fin_candidates(f, facts),
            "conflicts": binding.conflicts(binding.periods(facts)) if (f.attribute_hint or "").startswith(("fin:", "calc:")) else [],
        }


def summary(job_id: int) -> dict:
    """Job-level Inspector: where every field stands, by origin, with the unresolved ones listed."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        facts = snapshot_facts(s, job)
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id).order_by(Form.page_start, Field.order).all())
        counts: dict = {}
        items = []
        for a, f, fm in rows:
            d = diagnose(a, f, facts)
            counts[d["code"]] = counts.get(d["code"], 0) + 1
            if d["code"] not in ("resolved", "not_applicable", "out_of_scope", "signature", "customer_edit"):
                items.append({"id": a.id, "form": fm.code, "label": f.label[:90], "status": a.status, "origin": d["label"],
                              "code": d["code"], "reason": (a.reason or a.derivation or "")[:160]})
        order = list(ORIGINS)
        return {"counts": sorted(((ORIGINS[k], v, k) for k, v in counts.items()), key=lambda t: order.index(t[2])),
                "items": items, "conflicts": binding.conflicts(binding.periods(facts))}
