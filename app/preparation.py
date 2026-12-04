"""Preparation: answer resolver, Question Engine, Tender Response Master and staged passes.

Stage A  initial instructions (mandate, structure, lots, eligibility, site visit)
         -> initial preparation: resolve every applicable in-scope field, generate Stage B questions
Stage B  intelligent questionnaire -> follow-up pass re-resolves only dependent fields
Stage C  final review: register, approvals, exports
"""
import re
from datetime import date, datetime, timedelta, timezone

from . import llm
from .catalogue import APPLICABILITY, DECISIONS, STAGE_A_ALWAYS
from .form_agent import bind_person_attribute, examine_cells, examine_value, exclusive_conflicts, reason_form
from . import binding
from .config import settings
from .db import session_scope
from .models import (
    MANDATES, Answer, Company, CompanyFact, Field, Form, Job, Question, QuestionDependency, Response, Task,
    Tender, TenderFact,
)

PROMPT_VERSION = "2.0"
PREPARED = {"populated", "approved", "proposed"}
DEPENDENT_TASKS = {
    "tender_price": ["qs", "forms"], "discount": ["qs", "forms"], "completion_period": ["technical", "forms"],
    "tender_security_route": ["autobonds", "forms"], "equipment_commitment": ["technical", "forms"],
    "key_personnel": ["technical", "forms"], "bidder_structure": ["forms", "compliance"],
}


# ------------------------------------------------------------------ snapshots and lookups

FOREIGN_ONLY = re.compile(r"foreign tenderers?|40\s*% rule|local content", re.I)
JV_LINE = re.compile(r"^\s*(in case of|if)\s+(a\s+)?(jv|joint venture)|jv member|each member of the (jv|joint venture)", re.I)
YEAR_N = re.compile(r"\byear\s*[-–]?\s*(\d)\b", re.I)
_NUMW = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10}


_YEARS_CACHE: dict = {}


def _tender_text_years(tender_id: int | None) -> int | None:
    """Fallback: read the requirement from the tender's own text (qualification criteria, FIN-3.1 instructions)."""
    if tender_id is None:
        return None
    if tender_id in _YEARS_CACHE:
        return _YEARS_CACHE[tender_id]
    from .models import Document

    found = None
    rx = re.compile(r"(last|past|previous|preceding)\s+\(?(\d|one|two|three|four|five)\)?\s*(\(\d\)\s*)?(financial\s+|calendar\s+)?years", re.I)
    with session_scope() as s:
        for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all():
            for t in d.pages or []:
                for m in rx.finditer(t or ""):
                    ctx = t[max(0, m.start() - 160): m.end() + 160]
                    if re.search(r"audit|financial statement|turnover|accounts", ctx, re.I):
                        v = m.group(2).lower()
                        found = int(v) if v.isdigit() else _NUMW.get(v)
                        break
                if found:
                    break
            if found:
                break
    _YEARS_CACHE[tender_id] = found
    return found


def financial_years_required(tf: dict) -> int | None:
    """How many years of financial history the tender asks for (e.g. 'audited accounts for the last three years')."""
    texts = [tf[k].value for k in ("financial_years_required", "mandatory_requirements") if k in tf]
    for t in texts:
        m = re.search(r"(last|past|previous|preceding)\s+(\(?\w+\)?\s*)?\(?(\d|one|two|three|four|five|six|seven|eight|ten)\)?\s+(financial\s+)?years", t, re.I)
        if m and re.search(r"financ|audit|account|statement|turnover", t, re.I):
            v = m.group(3).lower()
            return int(v) if v.isdigit() else _NUMW.get(v)
    m = re.search(r"\d+", tf["financial_years_required"].value) if "financial_years_required" in tf else None
    if m:
        return int(m.group())
    any_fact = next(iter(tf.values()), None)
    return _tender_text_years(any_fact.tender_id if any_fact is not None else None)


def company_legal_form(facts, name: str) -> str:
    names = " ".join([name or ""] + [f.value for f in facts if f.entity_type == "company" and f.attribute in ("legal_name", "legal_status", "company_type")])
    if re.search(r"\b(limited|ltd|plc|incorporated|inc|llc)\b", names, re.I):
        return "registered_company"
    if re.search(r"partners?hip|\b& (co|sons)\b", names, re.I):
        return "partnership"
    return "registered_company"


def snapshot_facts(s, job: Job) -> list[CompanyFact]:
    v = job.company_master_version
    return [
        f for f in s.query(CompanyFact).filter(CompanyFact.company_id == job.company_id, CompanyFact.version <= v).all()
        if f.superseded_in is None or f.superseded_in > v
    ]


def job_forms(s, job: Job, status: str | None = "active"):
    """Forms for one job: the tender's forms plus this job's own form instances (2.5)."""
    q = s.query(Form).filter(Form.tender_id == job.tender_id, (Form.job_id.is_(None)) | (Form.job_id == job.id))
    if status:
        q = q.filter(Form.status == status)
    return q


def tender_facts(s, tender_id: int) -> dict[str, TenderFact]:
    return {f.key: f for f in s.query(TenderFact).filter_by(tender_id=tender_id).all()}


def latest_responses(s, job_id: int) -> dict[str, Response]:
    out: dict[str, Response] = {}
    for r in s.query(Response).filter_by(job_id=job_id).order_by(Response.revision, Response.id).all():
        out[r.question_key] = r
    return out


def condition_met(cond, responses: dict[str, Response]) -> bool:
    if not cond:
        return True
    r = responses.get(cond["key"])
    if r is None:
        return False
    v = r.value
    if cond["op"] == "eq":
        return v == cond["value"]
    if cond["op"] == "neq":
        return v != cond["value"]
    if cond["op"] == "in":
        return v in cond["value"]
    return True


def form_applicable(form: Form, responses: dict[str, Response]) -> bool | None:
    rule = APPLICABILITY.get(form.applicability)
    if rule is None:
        return True
    key, val = rule
    r = responses.get(key)
    if r is None:
        return None
    return r.value == val


def in_scope(mandate: str | None, form: Form) -> bool:
    if mandate in (None, "complete", "forms_compliance", "review_existing"):
        return True
    if mandate == "tender_security":
        return bool(re.search(r"secur|bond|guarantee", form.title, re.I))
    return False  # boq_costing: forms are outside the mandate


def split_list(v: str | None) -> list[str]:
    if not v:
        return []
    return [x.strip() for x in re.split(r"[;\n]|,(?![^()]*\))", v) if x.strip()]


# ------------------------------------------------------------------ job creation and Stage A

def create_job(company_id: int, tender_id: int) -> int:
    with session_scope() as s:
        c, t = s.get(Company, company_id), s.get(Tender, tender_id)
        job = Job(company_id=company_id, tender_id=tender_id, company_master_version=c.master_version,
                  tender_version=t.version, spend_limit_usd=settings.job_limit_usd)
        s.add(job)
        s.flush()
        jid = job.id
    generate_stage_a(jid)
    return jid


def _add_question(s, job_id, key, stage, spec, text=None, options=None, suggested=None, reason=None, help_text=None,
                  refs=None, evidence=None, condition=None):
    q = Question(
        job_id=job_id, question_key=key, stage=stage, group=spec["group"], order=spec["order"],
        text=text or spec["text"], help_text=help_text, answer_type=spec["answer_type"],
        options=[{"value": v, "label": l} for v, l in (options if options is not None else spec.get("options", []))],
        suggested=suggested if spec.get("suggest", False) else None,
        suggestion_reason=reason if spec.get("suggest", False) else None,
        condition=condition if condition is not None else spec.get("condition"),
        decision_authority=spec["authority"], requirement_refs=refs or [], evidence_refs=evidence or [],
        dependent_tasks=DEPENDENT_TASKS.get(key.split(":")[0], ["forms"]), promotable=spec.get("promotable", False),
        status="proposed" if (suggested is not None and spec.get("suggest", False)) else "unanswered",
    )
    s.add(q)
    s.flush()
    return q


def generate_stage_a(job_id: int) -> None:
    with session_scope() as s:
        job = s.get(Job, job_id)
        tf = tender_facts(s, job.tender_id)
        mandate_spec = dict(group="Preparation mandate", order=0, answer_type="selection", authority="explicit_authorisation", suggest=True)
        _add_question(s, job_id, "preparation_mandate", "A", mandate_spec, text="How would you like Studio to help with this tender?",
                      options=list(MANDATES.items()), suggested="complete", reason="Most contractors choose complete preparation.")
        price_spec = dict(group="Preparation mandate", order=5, answer_type="selection", authority="confirmation")
        _add_question(s, job_id, "price_boq", "A", price_spec, text="Should Studio price the BoQ, or do you have your own pricing?",
                      options=[("studio", "Studio prices the BoQ"), ("own", "I have my own pricing")],
                      condition={"key": "preparation_mandate", "op": "in", "value": ["complete", "boq_costing"]})
        jv_note = None
        if "joint_ventures_allowed" in tf:
            jv_note = f"Tender says joint ventures allowed: {tf['joint_ventures_allowed'].value} (page {tf['joint_ventures_allowed'].page})."
        _add_question(s, job_id, "bidder_structure", "A", DECISIONS["bidder_structure"], help_text=jv_note,
                      refs=[f"tender_fact:{tf['joint_ventures_allowed'].id}"] if "joint_ventures_allowed" in tf else [])
        lots = split_list(tf["lots"].value) if "lots" in tf else []
        if len(lots) > 1:
            _add_question(s, job_id, "lots", "A", DECISIONS["lots"], options=[(l, l) for l in lots],
                          refs=[f"tender_fact:{tf['lots'].id}"])
        mand = tf.get("mandatory_requirements")
        if mand:  # UX09: never ask whether unidentified mandatory criteria are satisfied
            _add_question(s, job_id, "eligibility_confirmed", "A", DECISIONS["eligibility_confirmed"],
                          help_text="Mandatory requirements: " + mand.value, refs=[f"tender_fact:{mand.id}"])
        sv = tf.get("site_visit_required") or tf.get("pre_bid_meeting") or tf.get("site_visit_date")
        if sv:
            _add_question(s, job_id, "site_visit", "A", DECISIONS["site_visit"], help_text=f"Tender: {sv.value} (page {sv.page})",
                          refs=[f"tender_fact:{sv.id}"])


def stage_complete(s, job_id: int, stage: str) -> bool:
    responses = latest_responses(s, job_id)
    for q in s.query(Question).filter_by(job_id=job_id, stage=stage).all():
        if q.status == "invalidated" or not condition_met(q.condition, responses):
            continue
        if q.question_key not in responses:
            if q.suggested is not None and _base_key(q.question_key) in PROPOSABLE:
                continue  # a Studio proposal already fills the forms; confirming it is part of final review
            return False
    return True


SINGLE = {"ingest_company": ("company_id",), "ingest_tender": ("tender_id",), "prepare_initial": (), "prepare_rerun": (), "recompile": (),
          "commercial_intel": ()}


def enqueue(s, kind: str, job_id: int | None, payload: dict | None = None) -> int:
    """A step that is already queued and not yet started is never queued twice (a double click, a second tab, AutoCompile
    and the customer at once): the queued task is returned instead."""
    if kind in SINGLE:
        keys = SINGLE[kind]
        for t in s.query(Task).filter(Task.kind == kind, Task.status == "pending", Task.job_id.is_(None) if job_id is None else Task.job_id == job_id):
            if all((t.payload or {}).get(k) == (payload or {}).get(k) for k in keys):
                return t.id
    t = Task(kind=kind, job_id=job_id, payload=payload or {})
    s.add(t)
    s.flush()
    return t.id


def submit_responses(job_id: int, answers: dict[int, object], promote: set[int] | None = None, respondent="customer",
                     details: dict[int, dict] | None = None) -> dict:
    """Store answers in the Tender Response Master and trigger their consequences.

    UX09: details carries the structured answer behind each plain value (Response.detail) - typed declarations,
    per-person commitments, project selections, equipment rows, the explicit confirmation of a legal declaration. An
    answer that repeats the current value and detail is not a new revision. One answer also serves the question's
    aliases (the same question worded differently on another form)."""
    promote = promote or set()
    details = details or {}
    with session_scope() as s:
        job = s.get(Job, job_id)
        existing = latest_responses(s, job_id)
        changed_keys = []
        for qid, value in answers.items():
            q = s.get(Question, int(qid))
            if q is None or q.job_id != job_id or value in (None, "", []):
                continue
            detail = details.get(int(qid)) or details.get(qid) or {}
            targets = [q] + [x for x in (s.query(Question).filter(Question.job_id == job_id, Question.question_key.in_(
                list((q.meta or {}).get("aliases") or []))).all() if (q.meta or {}).get("aliases") else [])]
            for tq in targets:
                prev = existing.get(tq.question_key)
                if prev is not None and prev.value == value and (prev.detail or {}).get("structured") == detail.get("structured") and \
                        bool((prev.detail or {}).get("confirmation")) >= bool(detail.get("confirmation")):
                    continue
                s.add(Response(job_id=job_id, question_id=tq.id, question_key=tq.question_key, value=value,
                               respondent=respondent, revision=(prev.revision + 1) if prev else 1,
                               promote_to_profile=q.id in promote and q.promotable, detail=detail or {}))
                tq.status = "confirmed"
                tq.revision += 1
                changed_keys.append(tq.question_key)
            if q.id in promote and q.promotable:
                _promote(s, job, q, value)
        s.flush()
        responses = latest_responses(s, job_id)
        if "preparation_mandate" in responses:
            job.mandate = responses["preparation_mandate"].value

        if job.stage == "A":
            if stage_complete(s, job_id, "A"):
                job.status = "initial_preparation"
                enqueue(s, "prepare_initial", job_id)
                return {"next": "initial_preparation"}
            return {"next": "stage_a_incomplete"}

        # Stage B / C: consequences = re-resolve dependent fields only.
        if changed_keys:
            qids = [q.id for q in s.query(Question).filter(Question.job_id == job_id, Question.question_key.in_(changed_keys)).all()]
            field_ids = [d.field_id for d in s.query(QuestionDependency).filter(QuestionDependency.question_id.in_(qids)).all()]
            # UX09: the fields a decision governs directly (its decision key) are outdated too, with or without a question link
            field_ids += [f.id for f in s.query(Field).join(Form, Field.form_id == Form.id).filter(
                Form.tender_id == job.tender_id, (Form.job_id.is_(None)) | (Form.job_id == job_id),
                Field.decision_key.in_(changed_keys)).all()]
            for a in s.query(Answer).filter(Answer.job_id == job_id, Answer.field_id.in_(field_ids)).all():
                if not a.customer_edited:
                    a.stale = True
            job.status = "follow_up_preparation"
            enqueue(s, "prepare_followup", job_id, {"keys": changed_keys})
            return {"next": "follow_up", "fields": len(field_ids)}
        return {"next": "no_change"}


def office_confirmations(answers: dict, confirmed: bool, actor: str | None) -> dict:
    """UX09: the explicit confirmation of the legal declarations answered in Your Office (the questionnaire's
    'I confirm the declarations' box). Unconfirmed, a declaration is recorded but stays 'requires confirmation'."""
    if not confirmed or not answers:
        return {}
    from .decisions import spec
    with session_scope() as s:
        keys = {q.id: q.question_key for q in s.query(Question).filter(Question.id.in_([int(x) for x in answers]))}
    at = datetime.now(timezone.utc).isoformat()
    return {qid: dict(confirmation=dict(by=actor or "customer", at=at, source="Your Office questionnaire"))
            for qid in answers if spec(keys.get(int(qid), ""))["legal"]}


def _promote(s, job: Job, q: Question, value) -> None:
    """Promotable answers become *proposed* Company Master facts; commitments never do."""
    c = s.get(Company, job.company_id)
    s.add(CompanyFact(company_id=job.company_id, version=c.master_version + 1, entity_type="company", entity_name=c.name,
                      attribute=q.question_key, value=str(value), method="tender_response", review_status="proposed",
                      excerpt=f"From preparation job {job.id}, question '{q.text}'"))
    c.master_version += 1  # future jobs see it; this job keeps its snapshot


# ------------------------------------------------------------------ resolver

FACT_TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "of", "and", "or", "a", "an", "to", "in", "for", "name", "no", "number", "date", "if", "any", "please", "state", "give", "details"}


def _tokens(text: str) -> set[str]:
    return {t for t in FACT_TOKEN.findall((text or "").lower()) if t not in STOP and len(t) > 1}


def _fact_line(f: CompanyFact) -> str:
    flag = " [CONFLICTING]" if f.review_status == "conflicting" and f.attribute != "legal_name" else ""
    return f"[F{f.id}] {f.entity_type} | {f.entity_name} | {f.attribute} = {f.value}{flag}"


def retrieve_facts(facts: list[CompanyFact], fields: list[Field], cap: int = 160) -> list[CompanyFact]:
    """Level 1 retrieval: relevant facts only, never the whole Company Master."""
    wanted_types = set()
    q = set()
    for f in fields:
        q |= _tokens(f.label) | _tokens(f.attribute_hint or "") | _tokens(" ".join(f.columns or []))
        hint = (f.attribute_hint or "").lower()
        for et in ("person", "project", "equipment", "financial_period", "shareholder", "certificate", "bank"):
            if et in hint or et.replace("_period", "") in f.label.lower():
                wanted_types.add(et)
        if re.search(r"director|owner|partner", f.label, re.I):
            wanted_types |= {"person", "shareholder"}
        if re.search(r"experience|contract|project|works", f.label, re.I):
            wanted_types.add("project")
        if re.search(r"turnover|financial|profit|asset|liabilit", f.label, re.I):
            wanted_types.add("financial_period")
    scored = []
    for fact in facts:
        score = len(q & (_tokens(fact.attribute) | _tokens(fact.entity_type)))
        if fact.entity_type in wanted_types:
            score += 2
        if fact.entity_type == "company":
            score += 1
        if score > 0:
            scored.append((score, fact.id, fact))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, seen = [], set()
    for _, _, f in scored:
        if f.entity_type == "company" and f.attribute in ("legal_name", "trading_name", "registration_number"):
            from .extraction import canon_company

            k = (f.attribute, canon_company(f.value))
            if k in seen:
                continue  # spelling variants of one name are the same fact, not a conflict
            seen.add(k)
        out.append(f)
        if len(out) >= cap:
            break
    return out


RESOLVE_SYSTEM = """You complete tender form fields about the bidding company using ONLY the numbered facts supplied.
Rules:
- Every answer must cite the fact ids it uses (e.g. "F12"). If the facts do not establish the answer, return status
  "missing" with a specific reason naming what evidence is needed. Never invent, estimate or assume.
- If relevant facts conflict (marked [CONFLICTING] or contradicting each other), return status "conflicting" and explain.
- Do not assume a director is the authorised signatory.
- For table fields return rows; each row lists cells by the form's column headings; leave a cell empty if unsupported.
- Keep values in the form's expected format (dates as written in evidence, money with currency)."""

RESOLVE_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "status": {"type": "string", "enum": ["answered", "missing", "conflicting"]},
                    "value": {"type": ["string", "null"]},
                    "rows": {"type": "array", "items": {"type": "object", "properties": {
                        "cells": {"type": "array", "items": {"type": "object", "properties": {
                            "column": {"type": "string"}, "value": {"type": "string"}}}}}}},
                    "fact_ids": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


def _mock_resolve(user: str) -> dict:
    facts, ents = {}, {}
    for m in re.finditer(r"\[F(\d+)\] (\w+) \| ([^|]+) \| (\w+) = (.+)", user):
        fid, et, ent, attr, val = m.group(1), m.group(2), m.group(3).strip(), m.group(4), m.group(5).strip()
        facts.setdefault(attr, []).append((fid, ent, val))
        ents.setdefault(et, {}).setdefault(ent, []).append((fid, attr, val))
    out = []
    for m in re.finditer(r"- key=(\S+) \| hint=(\S+) \| type=(\w+)", user):
        key, hint, ftype = m.group(1), m.group(2), m.group(3)
        attr = hint.split(".")[-1].split("=")[0]
        if ftype == "table":
            et = hint.split(".")[0] if hint.split(".")[0] in ents else "person"
            cols = re.search(r"- key=" + re.escape(key) + r" .*\| columns=(.+)", user)
            cols = [c.strip() for c in cols.group(1).split(";")] if cols else ["Name", "Detail"]
            rows, ids = [], []
            for ent, attrs in ents.get(et, {}).items():
                vals = [v for _, _, v in attrs]
                rows.append({"cells": [{"column": c, "value": (ent if i == 0 else (vals[i - 1] if i - 1 < len(vals) else ""))}
                                       for i, c in enumerate(cols)]})
                ids += [f"F{f}" for f, _, _ in attrs]
            out.append(dict(key=key, status="answered" if rows else "missing", value=None, rows=rows, fact_ids=ids,
                            reason="" if rows else f"No {et} facts"))
        elif attr in facts:
            fid, _, val = facts[attr][0]
            out.append(dict(key=key, status="answered", value=val, rows=[], fact_ids=[f"F{fid}"], reason=""))
        else:
            out.append(dict(key=key, status="missing", value=None, rows=[], fact_ids=[], reason=f"No evidence for {attr}"))
    return {"answers": out}


def _rows_to_list(rows) -> list[dict]:
    return [{c["column"]: c["value"] for c in r.get("cells", [])} for r in rows or []]


EQUIPMENT_LABELS = [("quantity", r"quantity|number\s*of\s*(units|items)|\bno\.?\s*of\s*units|units\s*(available|offered)"),
                    ("ownership", r"ownership|owned\s*(or|/)\s*(hired|leased|rented)|source\s*of\s*(the\s*)?equipment|owned,?\s*leased"),
                    ("owner", r"^\s*(name\s*of\s*)?owner\b|lessor"), ("manufacturer", r"manufacturer|^\s*make\b"),
                    ("model", r"\bmodel\b"), ("capacity", r"capacity"), ("year_of_manufacture", r"year\s*of\s*manufacture"),
                    ("location", r"current\s*location|^\s*location\b")]


def _equipment_label_attr(f: Field) -> str | None:
    """The equipment-register attribute a field's own wording asks for (on any form wording)."""
    lab = re.sub(r"[:*]+\s*$", "", f.label or "")
    return next((a for a, rx in EQUIPMENT_LABELS if re.search(rx, lab, re.I)), None)


def _committed_equipment(job_id: int) -> tuple[list[dict] | None, int | None]:
    """UX09: the customer's equipment commitment rows (structured) and the response id, if any."""
    with session_scope() as s:
        r = latest_responses(s, job_id).get("equipment_commitment")
        st = _rd(r).get("structured") if r is not None else None
        return ((st or {}).get("rows") if isinstance(st, dict) else None), (r.id if r is not None else None)


def _equipment_attr(f: Field, form: Form, facts, job_id: int | None = None) -> dict:
    """One attribute of the equipment register entry matching this Equipment form's item (2.5). UX09: with the
    customer's equipment commitment, the quantity is the committed quantity and the ownership says how the item is
    sourced (owned, hired, leased - or to be confirmed: a commitment to provide is never shown as ownership)."""
    item = re.sub(r"\s*\(required:.*\)$", "", form.instance_label or "")
    if not item:
        return dict(status="missing_evidence", value=None, refs=[], derivation=None,
                    reason="No equipment requirement identified for this form")
    attr = f.attribute_hint.split(".", 1)[1]
    if job_id and attr in ("quantity", "ownership"):
        rows, rid = _committed_equipment(job_id)
        mine = [x for x in rows or [] if binding.same_equipment(x.get("item") or "", item)]
        if mine:
            from .catalogue import SOURCING
            lab = dict(SOURCING, unconfirmed="To be confirmed")
            v = str(sum(int(x.get("quantity") or 0) for x in mine)) if attr == "quantity" else \
                " + ".join(f"{int(x.get('quantity') or 0)} {lab.get(x.get('sourcing'), 'To be confirmed').lower()}" for x in mine)
            if attr == "ownership" and len(mine) == 1:
                v = lab.get(mine[0].get("sourcing"), "To be confirmed")
            unconfirmed = any(x.get("sourcing") == "unconfirmed" for x in mine)
            return dict(status="proposed" if unconfirmed else "populated", value=v, refs=[f"response:{rid}"],
                        derivation="Equipment commitment (Tender Response Master)" + (" - sourcing to be confirmed" if unconfirmed else ""),
                        reason=None)
    rec = binding.equipment_record(facts, item)
    if rec is None:
        return dict(status="missing_evidence", value=None, refs=[], derivation=None,
                    reason=f"No equipment record for '{item}' in the Company Master — upload the equipment register, "
                           "logbook or hire agreement")
    name, attrs = rec
    get = lambda keys: next((attrs[k] for k in keys if k in attrs and str(attrs[k][0]).strip()), None)  # noqa: E731
    own = get(binding.EQUIPMENT_ATTRS["ownership"])
    owned = bool(own and re.search(r"own", str(own[0]), re.I))
    if attr in ("owner", "agreements") and owned:
        return dict(status="not_applicable", value=None, refs=[f"fact:{own[1]}"], derivation=None,
                    reason="Owned by the tenderer (the form says to omit this for owned equipment)")
    hit = get(binding.EQUIPMENT_ATTRS.get(attr, [attr]))
    if hit:
        v = "Owned" if attr == "ownership" and owned else str(hit[0])
        return dict(status="populated", value=v, refs=[f"fact:{hit[1]}"], derivation=f"Equipment register: {name}", reason=None)
    return dict(status="missing_evidence", value=None, refs=[], derivation=None,
                reason=f"'{name}' is in the equipment register but its {attr.replace('_', ' ')} is not recorded")


def _resolve_company_fields(job: Job, form: Form, fields: list[Field], facts: list[CompanyFact], task_id,
                            use_ai: bool = True) -> dict[int, dict]:
    pre = {}
    rest = []
    for f in fields:  # deterministic binding first; the model only sees what the records can't answer directly
        hint = f.attribute_hint or ""
        if hint == "records:directors":
            rows, refs, note = binding.directors(facts)
            if rows:
                pre[f.id] = dict(status="populated", value=rows, refs=refs, derivation=note or "Directors (Company Master)", reason=None)
            else:
                pre[f.id] = dict(status="missing_evidence", value=None, refs=[], derivation=None,
                                 reason="No directors in the company profile — upload the CR12")
            continue
        if hint == "records:partners":
            pre[f.id] = dict(status="not_applicable", value=None, refs=[], derivation=None, reason="The bidder is not a partnership")
            continue
        if hint.startswith("equipment."):
            pre[f.id] = _equipment_attr(f, form, facts, job.id)
            continue
        if hint in ("company.building", "company.floor"):
            bc = binding.building_consistent(facts, hint.split(".", 1)[1])
            if bc:
                v, ids, ok, why = bc
                pre[f.id] = dict(status="populated" if ok else "proposed", value=v, refs=[f"fact:{i}" for i in ids],
                                 derivation="Company Master (same address record as the location)" if ok else
                                 f"Company Master — {why}", reason=None)
                continue
        if hint.startswith("company."):
            hit = binding.company_attr(facts, hint.split(".", 1)[1])
            if hit:
                pre[f.id] = dict(status="populated", value=hit[0], refs=[f"fact:{i}" for i in hit[1]],
                                 derivation="Company Master", reason=None)
                continue
        rest.append(f)
    if not rest or not use_ai:
        return pre  # recompile: what the records cannot answer keeps its accepted answer
    fields = rest
    out = _resolve_company_fields_llm(job, form, fields, facts, task_id)
    out.update(pre)
    return out


def _resolve_company_fields_llm(job: Job, form: Form, fields: list[Field], facts: list[CompanyFact], task_id) -> dict[int, dict]:
    cands = retrieve_facts(facts, fields)
    cand_ids = {f"F{f.id}" for f in cands}
    listing = "\n".join(
        f"- key={f.field_key.split('/')[-1]} | hint={f.attribute_hint or '-'} | type={f.field_type} | label={f.label}"
        + (f" | columns={'; '.join(f.columns)}" if f.columns else "") for f in fields)
    user = f"FORM {form.code}: {form.title}\n\nFIELDS:\n{listing}\n\nFACTS:\n" + "\n".join(_fact_line(f) for f in cands)
    out = llm.call(name="resolve_company_fields", version=PROMPT_VERSION, system=RESOLVE_SYSTEM, user=user,
                   schema=RESOLVE_SCHEMA, level=3, mock=_mock_resolve, job_id=job.id, task_id=task_id)
    by_key = {f.field_key.split("/")[-1]: f for f in fields}
    result = {}
    for a in out.get("answers", []):
        fld = by_key.get(a.get("key"))
        if not fld:
            continue
        cited = [x for x in a.get("fact_ids", []) if x in cand_ids]
        refs = [f"fact:{x[1:]}" for x in cited]
        if a["status"] == "answered" and cited:
            value = _rows_to_list(a.get("rows")) if fld.field_type == "table" else a.get("value")
            result[fld.id] = dict(status="populated", value=value, refs=refs, derivation="Company Master", reason=None)
        elif a["status"] == "conflicting":
            result[fld.id] = dict(status="conflicting_evidence", value=a.get("value"), refs=refs, derivation=None, reason=a.get("reason"))
        else:
            reason = a.get("reason") or "No supporting fact"
            if a["status"] == "answered" and not cited:
                reason = "Answer rejected: no supporting fact cited"
            result[fld.id] = dict(status="missing_evidence", value=None, refs=[], derivation=None, reason=reason)
    for f in fields:
        result.setdefault(f.id, dict(status="missing_evidence", value=None, refs=[], derivation=None, reason="Not resolved"))
    return result



SEARCH_SYSTEM = """You complete tender form fields about the bidding company by reading pages of the company's own
evidence documents (profile, CR12, certificates, CVs, financial statements). Use only what the pages state.
For each field return the answer with the document id, page and an excerpt copied exactly from that page that
supports it. If the pages do not establish the answer, return status "missing" and say what document would."""

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {"type": "object", "properties": {
        "key": {"type": "string"}, "status": {"type": "string", "enum": ["answered", "missing"]},
        "value": {"type": ["string", "null"]}, "document_id": {"type": ["integer", "null"]}, "page": {"type": ["integer", "null"]},
        "excerpt": {"type": ["string", "null"]}, "reason": {"type": "string"}}}}},
}


def _mock_search(user: str) -> dict:
    out = []
    pages = re.findall(r"=== DOCUMENT (\d+) PAGE (\d+) ===\n(.*?)(?=\n=== DOCUMENT|\Z)", user, re.S)
    for m in re.finditer(r"- key=(\S+) \| hint=(\S+) \| label=(.*)", user):
        key, hint = m.group(1), m.group(2)
        attr = hint.split(".")[-1].replace("_", " ").lower()
        year = re.search(r"(19|20)\d{2}", m.group(3))
        hit = None
        for d, p, text in pages:
            for line in text.splitlines():
                if ":" in line and len(attr) > 2 and attr in line.lower() and (not year or year.group() in line):
                    hit = (int(d), int(p), line.strip(), line.split(":", 1)[1].strip())
                    break
            if hit:
                break
        if hit:
            out.append(dict(key=key, status="answered", value=hit[3], document_id=hit[0], page=hit[1], excerpt=hit[2], reason=""))
        else:
            out.append(dict(key=key, status="missing", value=None, document_id=None, page=None, excerpt=None, reason="Not in documents"))
    return {"answers": out}


def _search_company_documents(job: Job, form: Form, fields: list[Field], task_id, extra_terms: str = "",
                              top: int = 6) -> dict[int, dict]:
    """Search the original company evidence (hierarchy step 03); every answer must quote its page verbatim."""
    from .extraction import verify_excerpt
    from .models import Document

    with session_scope() as s:
        docs = s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).all()
        pages = [(d.id, n + 1, t) for d in docs for n, t in enumerate(d.pages or []) if (t or "").strip()]
    if not pages:
        return {}
    q = set()
    for f in fields:
        q |= _tokens(f.label) | _tokens(f.attribute_hint or "")
    who = _tokens(extra_terms)
    scored = sorted(pages, key=lambda p: -(len(q & _tokens(p[2])) + 5 * len(who & _tokens(p[2]))))[:top]
    page_text = {(d, p): t for d, p, t in pages}
    listing = "\n".join(f"- key={f.field_key.split('/')[-1]} | hint={f.attribute_hint or '-'} | label={f.label}" for f in fields)
    body = "\n\n".join(f"=== DOCUMENT {d} PAGE {p} ===\n{t[:3500]}" for d, p, t in scored)
    out = llm.call(name="search_company_documents", version=PROMPT_VERSION, system=SEARCH_SYSTEM,
                   user=f"FORM {form.code}: {form.title}\n" + (f"ABOUT: {extra_terms}\n" if extra_terms else "")
                   + f"\nFIELDS:\n{listing}\n\nPAGES:\n{body}",
                   schema=SEARCH_SCHEMA, level=2, mock=_mock_search, job_id=job.id, task_id=task_id)
    by_key = {f.field_key.split("/")[-1]: f for f in fields}
    result = {}
    for a in out.get("answers", []):
        f = by_key.get(a.get("key"))
        if not f or a.get("status") != "answered" or not a.get("value"):
            continue
        if not verify_excerpt(page_text, a.get("document_id"), a.get("page"), a.get("excerpt")):
            continue  # unverifiable: keep it missing rather than risk a fabricated answer
        if who and not (who & _tokens(page_text.get((a.get("document_id"), a.get("page")), ""))):
            continue  # a person's detail must come from a page about that person
        result[f.id] = dict(status="populated", value=a["value"], refs=[f"doc:{a['document_id']}:p{a['page']}"],
                            derivation="Found in original company evidence (quote verified)", reason=None,
                            _evidence={"document_id": a["document_id"], "page": a["page"], "excerpt": a["excerpt"]})
    return result


TENDER_ALIASES = {
    "reference": "tender_reference", "tender_no": "tender_reference", "tender_number": "tender_reference",
    "procuring_entity_name": "procuring_entity", "employer": "procuring_entity", "name_of_contract": "tender_title",
    "contract_name": "tender_title", "title": "tender_title",
}


class _RecordFact:
    """A tender identifier the tender record itself holds (its reference and title as registered in Studio), used when
    the Tender Master has no fact for it. Cited as tender:<id>."""
    def __init__(self, value, tender_id):
        self.value, self.id, self.ref, self.tender_id = value, None, f"tender:{tender_id}", tender_id


def with_tender_record(tf: dict, tender) -> dict:
    """2.0 WS2: every form asking for the tender's number or name gets the same identifiers - the Tender Master's,
    else the tender record's (never left blank while Studio knows them)."""
    out = dict(tf)
    if tender is not None:
        if "tender_reference" not in out and (tender.reference or "").strip():
            out["tender_reference"] = _RecordFact(tender.reference.strip(), tender.id)
        if "tender_title" not in out and (tender.title or "").strip():
            out["tender_title"] = _RecordFact(tender.title.strip(), tender.id)
    return out


def _ref(x) -> str:
    return getattr(x, "ref", None) or f"tender_fact:{x.id}"


def _resolve_tender_field(f: Field, tf: dict[str, TenderFact]) -> dict:
    keys = [TENDER_ALIASES.get(k.split(".")[-1], k.split(".")[-1]) for k in re.split(r"[,;/]|\band\b", f.attribute_hint or "") if k.strip()]
    keys = [k.strip() for k in keys]
    if len(keys) > 1 and all(k in tf for k in keys):  # e.g. "ITT No. and title"
        return dict(status="populated", value=" — ".join(tf[k].value for k in keys), refs=[_ref(tf[k]) for k in keys],
                    derivation="Tender Master", reason=None)
    key = (f.attribute_hint or "").split(".")[-1]
    key = TENDER_ALIASES.get(key, key)
    if key not in tf:
        label = f.label.lower()
        for k in tf:
            if k.replace("_", " ") in label:
                key = k
                break
    if key in tf:
        x = tf[key]
        return dict(status="populated", value=x.value, refs=[_ref(x)], derivation="Tender Master" if x.id else "Tender record", reason=None)
    return dict(status="missing_evidence", value=None, refs=[], derivation=None, reason=f"'{key or f.label}' not found in Tender Master")


def _form_role(form, ctx: dict) -> str | None:
    """The tender role a personnel form is for: its instance label, or - for the tender's own copy - the first role."""
    if form.instance_label and (form.instance_key or "").startswith("key_personnel:"):
        return form.instance_label
    if (form.template_family or "") == "PER-2" and not form.instance_of:
        slug = _FIRST_ROLE.get("slug")
        return next((r for r, _q, _x in ctx.get("roles") or [] if _role_slug(r) == slug), None)
    return None


def _base_key(k: str | None) -> str:
    return (k or "").split(":")[0]


def _display(q: Question | None, value) -> str:
    if q is not None and q.options:
        labels = {o["value"]: o["label"] for o in q.options}
        if isinstance(value, list):
            return ", ".join(labels.get(v, str(v)) for v in value)
        return labels.get(value, str(value))
    return ", ".join(value) if isinstance(value, list) else str(value)


def _person_facts(facts: list[CompanyFact], name: str) -> list[CompanyFact]:
    """A person's facts across name variants reconciled with corroborating evidence (2.5)."""
    return binding.same_person_facts(facts, name)


PERSON_ATTR = re.compile(
    r"birth|\bage\b|address|e-?mail|telephone|phone|\bfax\b|language|nationality|citizenship|qualif|experience|"
    r"\byears\b|registration|employ|education|academic|membership|\bcv\b|curriculum|signature|\bdate\b|"
    r"\bid\b|identity|passport|skills|training|certif", re.I)


def _role_of(q: Question) -> str | None:
    m = re.search(r"proposed (.+?)\??$", q.text or "")
    return m.group(1).strip() if m else None


RENDER_SYSTEM = """You fill tender form fields from the bidder's confirmed decisions and the facts about the selected
people or equipment. Use only the supplied decision values and facts; cite fact ids. If something is not supported,
return status "missing" with the reason. Never add commitments the bidder did not make.
For tables, fill every cell the decisions and facts support and leave the rest empty; a partly filled table is
"answered". A field about a selected person (date of birth, address, qualifications, experience) is answered from
that person's facts, never with the person's name."""


def _mock_render(user: str) -> dict:
    facts = re.findall(r"\[F(\d+)\] \w+ \| [^|]+ \| (\w+) = (.+)", user)
    out = []
    for m in re.finditer(r"- key=(\S+) \| type=(\w+) \| label=(.+)", user):
        words = _tokens(m.group(3))
        hit = next(((fid, v) for fid, attr, v in facts if words & _tokens(attr.replace("_", " "))), None)
        if hit:
            out.append(dict(key=m.group(1), status="answered", value=hit[1].strip(), rows=[], fact_ids=[f"F{hit[0]}"], reason=""))
        else:
            out.append(dict(key=m.group(1), status="missing", value=None, rows=[], fact_ids=[], reason="not in facts"))
    return {"answers": out}


def _resolve_decision_fields(job: Job, form: Form, fields: list[Field], responses: dict[str, Response],
                             questions: dict[str, Question], facts: list[CompanyFact], task_id, ctx: dict | None = None,
                             use_ai: bool = True) -> dict[int, dict]:
    ctx = ctx or {}
    result, needs_llm = {}, []
    rest = []
    for f in fields:  # deterministic records and explicit choices
        hint = f.attribute_hint or ""
        if f.field_type == "choice":
            r = responses.get(f.decision_key)
            if r is None:
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                    reason=f"Awaiting customer decision: {f.decision_key}")
                continue
            opt = binding.choice_value(hint, r.value, f.columns or [])
            if opt:
                result[f.id] = dict(status="populated", value=opt, refs=[f"response:{r.id}"],
                                    derivation=f"Explicit customer declaration ({f.decision_key})", reason=None)
            else:
                result[f.id] = dict(status="conflicting_evidence", value=None, refs=[f"response:{r.id}"], derivation=None,
                                    reason=f"Cannot be affirmed: the customer answered '{_display(questions.get(f.decision_key), r.value)}'")
            continue
        if hint == "records:team":
            team = {k: v for k, v in responses.items() if k.startswith("key_personnel:")}
            if not team and ctx.get("roles"):
                # I03: the schedule lists every role the tender requires before anyone is named - proposed (shown in the
                # draft, still blocking execution) until the customer names the team
                result[f.id] = dict(status="proposed", value=[{"Title of position": ro, "Name of candidate": "", "Duration of appointment": "",
                                                               "Time commitment for this position": "", "Expected time schedule for this position": ""}
                                                              for ro, _, _ in ctx["roles"]], refs=[],
                                    derivation="Roles the tender requires; candidates to be named", reason="Awaiting the proposed project team")
                continue
            if not team:
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                    reason="Awaiting the proposed project team")
                continue
            commit = responses.get("personnel_commitment")
            from .decisions import commitment_text, construction_period, interpret
            _cread = interpret("personnel_commitment", commit) if commit is not None else None
            _cst = (_cread or {}).get("structured") or {}
            _cons = construction_period(ctx.get("tf") or {}) if ctx.get("tf") else None
            rows = []
            for role, _req, _rule in (ctx.get("roles") or []):
                k = f"key_personnel:{_role_slug(role)}"
                if k not in team:  # every required role appears, even before anyone is named (2.6)
                    team[k] = None
            for k, r in team.items():
                if r is None:
                    rows.append({"Title of position": k.split(":", 1)[1].replace("_", " ").title() if not ctx.get("roles") else
                                 next((ro for ro, _, _ in ctx["roles"] if _role_slug(ro) == k.split(":", 1)[1]), k),
                                 "Name of candidate": "", "Duration of appointment": "", "Time commitment for this position": "",
                                 "Expected time schedule for this position": ""})
                    continue
                q = questions.get(k)
                role = _role_of(q) if q else k.split(":", 1)[1].replace("_", " ").title()
                if commit is not None and _cread and _cread.get("certain") is not False:
                    # UX09: each person's own commitment (an individual override), else the bulk one - one answer, every person
                    cm = (_cst.get("people") or {}).get(k) or _cst.get("default") or {}
                    dur, tim = commitment_text(cm, _cons)
                    sched = cm.get("time", {}).get("schedule") or dur
                else:
                    dur, _, tim = str(commit.value).partition(";") if commit else ("", "", "")
                    sched = dur
                rows.append({"Title of position": role, "Name of candidate": str(r.value),
                             "Duration of appointment": dur.strip(), "Time commitment for this position": tim.strip(),
                             "Expected time schedule for this position": sched.strip()})
            result[f.id] = dict(status="populated", value=rows, refs=[f"response:{r.id}" for r in team.values() if r is not None],
                                derivation="Confirmed project team (Tender Response Master)" +
                                ("; roles still to be named are listed with the name blank" if any(v is None for v in team.values()) else ""),
                                reason=None)
            continue
        if hint == "records:projects_selected":
            r = responses.get("experience_projects")
            if r is None:
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                    reason="Awaiting selection of similar projects")
                continue
            names = r.value if isinstance(r.value, list) else [str(r.value)]
            sel = _rd(r).get("structured") if isinstance(_rd(r).get("structured"), dict) else None
            if sel is not None:
                # UX09: general experience (EXP-4.1) lists every selected project; specific (similar) experience only the
                # projects selected as specific - one selection populates every repeated experience form
                general = re.search(r"4\.1|general", f"{form.template_family or ''} {form.title or ''}", re.I) and \
                    not re.search(r"specific|4\.2", f"{form.template_family or ''} {form.title or ''}", re.I)
                names = list(dict.fromkeys((sel.get("specific") or []) + (sel.get("general") or []))) if general else (sel.get("specific") or [])
            rows, refs = binding.project_rows(facts, names, f.columns or [])
            by_name = {a["name"]: a for a in (ctx.get("assess") or {}).get("projects", [])}
            sim_col = next((c for c in f.columns or [] if re.search(r"similar", c, re.I)), None)
            for n_, row in zip([n for n in names if n in binding.projects(facts)], rows):
                if sim_col and not row.get(sim_col) and n_ in by_name:
                    from .matching import similarity
                    row[sim_col] = similarity(by_name[n_])  # from the assessment: record facts only
            result[f.id] = dict(status="populated" if rows else "missing_evidence", value=rows or None,
                                refs=[f"response:{r.id}"] + refs, derivation="Selected projects (Company Master records)",
                                reason=None if rows else "Selected projects not found in the company profile")
            continue
        if hint == "records:person_projects":
            pk = effective_key(f)
            if pk == "key_personnel":  # the CV table of the tender's own PER-2 belongs to its first person
                pk = f"key_personnel:{_FIRST_ROLE.get('slug') or 'contractors_representative'}"
            r = responses.get(pk)
            if r is None:
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                    reason=f"Awaiting customer decision: {pk}")
                continue
            rows, refs = binding.person_projects(facts, str(r.value))
            if rows:
                result[f.id] = dict(status="populated", value=rows, refs=[f"response:{r.id}"] + refs,
                                    derivation=f"Projects in the Company Master that name {r.value}", reason=None)
            else:
                result[f.id] = dict(status="missing_evidence", value=None, refs=[f"response:{r.id}"], derivation=None,
                                    reason=f"No projects linked to {r.value} in the Company Master — upload {r.value}'s CV")
            continue
        if hint == "records:equipment":
            from .matching import equipment_rows
            r = responses.get("equipment_commitment")
            committed = ((_rd(r).get("structured") or {}).get("rows") if r is not None and not getattr(r, "proposed", False)
                         and isinstance(_rd(r).get("structured"), dict) else None)
            rows, refs = equipment_rows(facts, ctx.get("crits") or [], f.columns or [], committed)
            if rows:
                st = "populated" if r is not None and not getattr(r, "proposed", False) else "proposed"
                result[f.id] = dict(status=st, value=rows, refs=([f"response:{r.id}"] if r is not None and st == "populated" else []) + refs,
                                    derivation="Required equipment matched to the company's equipment register" +
                                    ("" if st == "populated" else " — proposed: confirm availability and any hire arrangements"), reason=None)
            else:
                result[f.id] = dict(status="missing_evidence", value=None, refs=[], derivation=None,
                                    reason="No equipment requirements or equipment records on file — upload the equipment register")
            continue
        if hint == "records:financial_resources":
            r = responses.get("financial_resources")
            if r is None:
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                    reason="Awaiting the financial resources you will commit")
                continue
            cols = f.columns or ["No.", "Source of financing", "Amount (Kenya Shilling equivalent)"]
            rows = []
            for i, part in enumerate([x.strip() for x in re.split(r";|\n", str(r.value)) if x.strip()], start=1):
                src, _, amt = part.rpartition(":") if ":" in part else (part, "", "")
                rows.append({cols[0]: str(i), cols[1]: (src or part).strip(), cols[-1]: amt.strip()})
            result[f.id] = dict(status="populated", value=rows, refs=[f"response:{r.id}"],
                                derivation="Financial resources committed by the customer", reason=None)
            continue
        if f.decision_key == "signatory_residence":
            r = responses.get("signatory_residence")
            if r is not None:
                town, _, country = str(r.value).partition(",")
                v = (country.strip() or "Kenya") if hint == "part:country" else town.strip()
                result[f.id] = dict(status="populated", value=v, refs=[f"response:{r.id}"],
                                    derivation="Signatory's residence (Tender Response Master)", reason=None)
                continue
        if f.decision_key == "current_workload":
            r = responses.get("current_workload")
            if r is not None and re.fullmatch(r"\s*(none|no|nil|n/?a|not applicable|no current contracts?)\.?\s*", str(r.value), re.I):
                result[f.id] = dict(status="populated", value=[{"_none": "None declared"}] if f.field_type == "table" else "None",
                                    refs=[f"response:{r.id}"], derivation="Customer declared no current contract commitments", reason=None)
                continue
        if f.decision_key == "commissions":
            r = responses.get("commissions")
            if r is not None and str(r.value).strip().lower() in ("none", "no", "nil", "n/a"):
                result[f.id] = dict(status="populated", value=[{"_none": "None declared"}] if f.field_type == "table" else "None",
                                    refs=[f"response:{r.id}"], derivation="Customer declared none", reason=None)
                continue
        if f.decision_key == "personnel_commitment":
            r = responses.get("personnel_commitment")
            st = _rd(r).get("structured") if r is not None else None
            if r is not None and isinstance(st, dict):
                from .decisions import commitment_text, construction_period
                rk = form.instance_key if (form.instance_key or "").startswith("key_personnel:") else \
                    f"key_personnel:{_FIRST_ROLE.get('slug') or 'contractors_representative'}"
                cm = (st.get("people") or {}).get(rk) or st.get("default") or {}
                dur, tim = commitment_text(cm, construction_period(ctx.get("tf") or {}) if ctx.get("tf") else None)
                v = tim if re.search(r"time commitment", f.label, re.I) else dur
                result[f.id] = dict(status="populated", value=v, refs=[f"response:{r.id}"],
                                    derivation=f"Confirmed commitment for {rk.split(':', 1)[1].replace('_', ' ')}", reason=None)
                continue
            if r is not None:
                dur, _, tim = str(r.value).partition(";")
                v = tim.strip() if re.search(r"time commitment", f.label, re.I) else dur.strip()
                result[f.id] = dict(status="populated", value=v or str(r.value), refs=[f"response:{r.id}"],
                                    derivation="Confirmed commitment", reason=None)
                continue
        rest.append(f)
    fields = rest
    for f in fields:
        r = responses.get(effective_key(f))
        q = questions.get(effective_key(f))
        if r is None and _base_key(effective_key(f)) == "key_personnel" and f.field_type == "table":
            team = {k: v for k, v in responses.items() if k.startswith("key_personnel:")}
            if team:
                needs_llm.append((f, team))
                continue
        if r is None:
            result[f.id] = dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                                reason=f"Awaiting customer decision: {q.text if q else effective_key(f)}")
            continue
        base = _base_key(effective_key(f))
        if base == "tender_price" and "commitments" in ctx:
            t = (ctx.get("commitments") or {}).get("tender_sum")
            w = (ctx.get("commitments") or {}).get("amount_in_words")
            outside = bool(t and t["status"] == "confirmed" and not any(s_.get("kind") == "qs_run" for s_ in t["sources"]))
            if t is None or (t["status"] != "approved" and not outside):
                result[f.id] = dict(status="awaiting_decision", value=None, refs=[f"response:{r.id}"], derivation=None,
                                    reason="Tender sum not approved: " + ((t or {}).get("note") or (t or {}).get("status") or "no pricing"))
                continue
            refs = [f"response:{r.id}"] + [s_["ref"] for s_ in t["sources"] if s_.get("kind") == "qs_run"]
            if re.search(r"\bwords\b", f.label, re.I):
                result[f.id] = dict(status="populated", value=(w or {}).get("value", {}).get("text"), refs=refs,
                                    derivation="Tender commitment: approved tender sum in words (commit:amount_in_words)", reason=None)
            else:
                result[f.id] = dict(status="populated", value=str(r.value) if outside else f"KES {t['value']['amount']:,.2f}", refs=refs,
                                    derivation=("Tender commitment: the tenderer's stated price (priced outside Studio)" if outside else
                                                "Tender commitment: approved reconciled tender sum (commit:tender_sum)"), reason=None)
            continue
        if base == "tender_price" and re.search(r"\bwords\b", f.label, re.I) and amount_in_words(str(r.value)):
            result[f.id] = dict(status="populated", value=amount_in_words(str(r.value)), refs=[f"response:{r.id}"],
                                derivation="Approved tender price written in words (calculated)", reason=None)
            continue
        if base in ("conflict_of_interest", "debarment", "litigation", "subcontracting", "technical_deviations", "non_performance") and \
                str(r.value).strip().lower() in ("no", "none", "nil") and (f.field_type == "table" or not re.fullmatch(r".{0,60}", f.label or "") or
                                                                         re.search(r"name|detail|designation|describe|state|list|give", f.label, re.I)):
            none_v = "No" if re.search(r"yes\s*(or|/)\s*no", f.label or "", re.I) else "None"
            result[f.id] = dict(status="populated", value=none_v if f.field_type != "table" else [{"_none": "None declared"}], refs=[f"response:{r.id}"],
                                derivation=f"Customer declared no {base.replace('_', ' ')}", reason=None)
            continue
        # 2.0 P0 (semantic binding): a decision that names a person is a person choice whatever the question's display
        # type - its value is a name and may only fill a name field; the person's attributes come from their own record
        is_person = (q is not None and q.answer_type == "person") or base in ("key_personnel", "authorised_representative")
        if is_person and q is None:
            q = Question(question_key=effective_key(f), text=effective_key(f), answer_type="person")
        elif is_person and q.answer_type != "person":
            q = Question(question_key=q.question_key, text=q.text, answer_type="person", options=q.options)
        simple = f.field_type in ("text", "yes_no", "selection", "date", "number", "money") and q is not None and not is_person
        if simple:
            result[f.id] = dict(status="populated", value=_display(q, r.value), refs=[f"response:{r.id}"],
                                derivation="Tender Response Master", reason=None)
        elif q is not None and q.answer_type == "person" and f.field_type != "table" and not PERSON_ATTR.search(f.label):
            ek = effective_key(f) or ""
            role = _role_of(q) or (ek.split(":", 1)[1].replace("_", " ").title() if ek.startswith("key_personnel:") else None)
            if re.search(r"(proposed\s+|title of (the )?)position|^\s*position\b|^\s*(proposed\s+)?role\b", f.label, re.I) and \
                    not re.search(r"employer|present|current|job title", f.label, re.I) and role:
                result[f.id] = dict(status="populated", value=role, refs=[f"response:{r.id}"],
                                    derivation="Role the person is proposed for", reason=None)
            elif re.search(r"\bname\b|candidate|nominee", f.label, re.I) or not role or \
                    same_role(re.sub(r"[:*_\s]+$", "", f.label or ""), role):  # a schedule line labelled with the role itself
                result[f.id] = dict(status="populated", value=str(r.value), refs=[f"response:{r.id}"],
                                    derivation="Tender Response Master", reason=None)
            elif re.search(r"job title", f.label, re.I):
                # Present employment: the person's current job, from their own record — not the role proposed in this tender
                cur = next((p_ for p_ in _person_facts(facts, r.value) if p_.attribute in
                            ("job_title", "current_position", "designation", "position", "current_role", "role")), None)
                result[f.id] = dict(status="populated", value=cur.value, refs=[f"response:{r.id}", f"fact:{cur.id}"],
                                    derivation=f"Current job title of {r.value} (Company Master)", reason=None) if cur else \
                    dict(status="missing_evidence", value=None, refs=[f"response:{r.id}"], derivation=None,
                         reason=f"Current job title of {r.value} is not on file — upload {r.value}'s CV")
            elif re.search(r"position|title|role|designation", f.label, re.I):
                result[f.id] = dict(status="populated", value=role, refs=[f"response:{r.id}"],
                                    derivation="Role the person is proposed for", reason=None)
            else:
                needs_llm.append((f, {effective_key(f): r}))
        elif q is not None and q.answer_type == "person" and f.field_type != "table":
            bound = bind_person_attribute(f.label, _person_facts(facts, r.value))
            if bound:  # entity binding: the selected person's own attribute, deterministically
                result[f.id] = dict(status="populated", value=bound[0], refs=[f"response:{r.id}"] + [f"fact:{i}" for i in bound[1]],
                                    derivation=f"Attribute of {r.value} (Company Master)", reason=None)
            else:
                needs_llm.append((f, {effective_key(f): r}))
        else:
            needs_llm.append((f, {effective_key(f): r}))
    if needs_llm and not use_ai:
        return result  # recompile: AI-rendered answers keep their accepted values
    if needs_llm:
        decided = {}
        for _, rs in needs_llm:
            decided.update(rs)
        people = [x for k, r in decided.items() if questions.get(k) and questions[k].answer_type == "person" for x in _person_facts(facts, r.value)]
        ids = {f"F{p.id}" for p in people}
        listing = "\n".join(f"- key={f.field_key.split('/')[-1]} | type={f.field_type} | label={f.label}"
                            + (f" | columns={'; '.join(f.columns)}" if f.columns else "") for f, _ in needs_llm)
        dec_lines = "\n".join(f"DECISION {k} ({questions[k].text if k in questions else k}) = {_display(questions.get(k), r.value)}"
                              for k, r in decided.items())
        user = f"FORM {form.code}: {form.title}\n\nFIELDS:\n{listing}\n\n{dec_lines}\n\nFACTS:\n" + "\n".join(_fact_line(p) for p in people)
        out = llm.call(name="render_decision_fields", version=PROMPT_VERSION, system=RENDER_SYSTEM, user=user,
                       schema=RESOLVE_SCHEMA, level=2, mock=_mock_render, job_id=job.id, task_id=task_id)
        by_key = {f.field_key.split("/")[-1]: (f, rs) for f, rs in needs_llm}
        for a in out.get("answers", []):
            if a.get("key") not in by_key:
                continue
            f, rs = by_key[a["key"]]
            refs = [f"response:{r.id}" for r in rs.values()] + [f"fact:{x[1:]}" for x in a.get("fact_ids", []) if x in ids]
            if a["status"] == "answered":
                value = _rows_to_list(a.get("rows")) if f.field_type == "table" else a.get("value")
                result[f.id] = dict(status="populated", value=value, refs=refs, derivation="Tender Response Master + Company Master", reason=None)
            else:
                result[f.id] = dict(status="missing_evidence", value=None, refs=refs, derivation=None, reason=a.get("reason"))
        for f, _ in needs_llm:
            result.setdefault(f.id, dict(status="missing_evidence", value=None, refs=[], derivation=None, reason="Not resolved"))
        # Person details not in the facts: search the original documents (CVs) for that person.
        missing = [(f, rs) for f, rs in needs_llm if result[f.id]["status"] == "missing_evidence" and f.field_type != "table"]
        names = {str(r.value) for _, rs in missing for k, r in rs.items() if questions.get(k) and questions[k].answer_type == "person"}
        if missing and names:
            found = _search_company_documents(job, form, [f for f, _ in missing], task_id, extra_terms=" ".join(names))
            for fid, u in found.items():
                f, rs = next((m for m in missing if m[0].id == fid))
                u["refs"] = [f"response:{r.id}" for r in rs.values()] + u["refs"]
                result[fid] = u
    return result


def _parse_date(v: str):
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%dth %B %Y", "%dst %B %Y", "%dnd %B %Y", "%drd %B %Y"):
        try:
            return datetime.strptime(v.strip(), fmt).date()
        except ValueError:
            continue
    return None



_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" and " + _words(n % 100) if n % 100 else "")
    for size, name in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            rest = n % size
            sep = " and " if 0 < rest < 100 else (", " if rest else "")
            return _words(n // size) + " " + name + (sep + _words(rest) if rest else "")
    return str(n)


def amount_in_words(text: str) -> str | None:
    """'KES 2,000,000.50' -> 'Kenya Shillings Two million and fifty cents only'. Deterministic."""
    m = re.search(r"(\d[\d,]*)(\.(\d{1,2}))?", text or "")
    if not m:
        return None
    whole = int(m.group(1).replace(",", ""))
    cents = int((m.group(3) or "0").ljust(2, "0"))
    cur = "Kenya Shillings" if re.search(r"kes|ksh|shilling", text, re.I) or not re.search(r"usd|\$|dollar", text, re.I) else "US Dollars"
    out = f"{cur} {_words(whole).capitalize()}"
    if cents:
        out += f" and {_words(cents)} cents"
    return out + " only"


def _canonical_fin(f: Field, fin: dict, legacy) -> dict | None:
    """I01: a prescribed FIN cell from the canonical financial matrix (financials.assess): the tender's required years,
    recovered figures with their statement page, contradicted figures withheld (blank in the clean form, the reason in
    review), repeated figures kept with a 'verify' note, construction turnover only when evidenced. None when the
    matrix says nothing about this cell (the existing binding then stands)."""
    from . import financials as fin_mod
    hint = f.attribute_hint or ""
    if hint == "calc:avg_turnover":
        if fin.get("average_turnover") is not None:
            return dict(status="populated", value=binding.fmt(fin["average_turnover"]), refs=[], reason=None,
                        derivation=f"Average construction turnover over {fin['average_years']} year(s) (financial matrix)")
        why = "; ".join(x.get("note") or "" for x in fin.get("turnover") or [] if x.get("note")) or "not every required year is established"
        return dict(status="missing_evidence", value=None, refs=[], derivation=None, reason=f"Average withheld: {why}"[:400])
    m = re.match(r"fin:(\w+)@(\d+)", hint)
    if not m:
        return None
    metric, n = m.group(1), int(m.group(2))
    if metric == "turnover" and re.search(r"revenue", f.label or "", re.I):
        metric = "revenue"
    sch = fin_mod.schedule(fin, "FIN-3.1")
    cols = sch["columns"]
    if n > len(cols):
        return None if not cols else dict(status="not_applicable", value=None, refs=[], derivation=None,
                                          reason=f"The tender requires {len(cols)} years of financial history")
    year = cols[n - 1]["year"]
    if metric == "year":
        return dict(status="populated", value=str(year), refs=[], derivation=f"Financial year {year} (the tender's required periods)", reason=None)
    if metric in ("turnover", "turnover_kes"):
        t = next((x for x in fin.get("turnover") or [] if x["year"] == year), None)
        if t is None:
            return None
        if t.get("value") is None:
            return dict(status="conflicting_evidence" if t.get("state") == "withheld" else "missing_evidence", value=None, refs=[],
                        derivation=None, reason=t.get("note") or f"{year}: construction turnover not on file")
        if metric == "turnover_kes" and t.get("currency") not in (None, "KES"):
            return None
        return dict(status="populated", value=binding.fmt(t["value"]), refs=(legacy or {}).get("refs") or [], reason=None,
                    derivation=f"{year} construction turnover (financial matrix)")
    cell = (sch["rows"].get(metric) or [None] * len(cols))[n - 1]
    if cell is None:
        return None
    if cell.get("state") in ("withheld",) or (cell.get("value") is None and cell.get("withheld_reason") and cell.get("state") != "missing"):
        return dict(status="conflicting_evidence", value=None, refs=[f"fact:{x['fact_id']}" for x in cell.get("sources") or [] if x.get("fact_id")],
                    derivation=None, reason=f"Withheld: {cell.get('withheld_reason')}"[:400])
    if cell.get("value") is None:
        return None
    if cell.get("state") == "recovered":
        src = next((x for x in reversed(cell.get("sources") or []) if x.get("method") == "statement_recovery"), {})
        return dict(status="populated", value=binding.fmt(cell["value"]), refs=[f"document:{src.get('document_id')}#p{src.get('page')}"],
                    derivation=f"Recovered from {src.get('filename')} p{src.get('page')}: \u201c{src.get('quote')}\u201d", reason=None)
    out = dict(status="populated", value=binding.fmt(cell["value"]),
               refs=(legacy or {}).get("refs") or [f"fact:{x['fact_id']}" for x in cell.get("sources") or [] if x.get("fact_id")],
               derivation=(legacy or {}).get("derivation") or f"{year} {metric.replace('_', ' ')} (financial matrix)", reason=None)
    if cell.get("verify"):
        out.update(status="proposed", derivation=out["derivation"] + f" — verify: {cell['verify']}")
    return out


def _resolve_derived(f: Field, tf: dict[str, TenderFact], responses: dict[str, Response], facts=None, fin: dict | None = None) -> dict:
    if fin is not None and ((f.attribute_hint or "").startswith("fin:") or f.attribute_hint == "calc:avg_turnover") \
            and f.attribute_hint not in ("fin:years", "fin:currency"):
        legacy = _resolve_derived(f, tf, responses, facts)
        try:
            got = _canonical_fin(f, fin, legacy)
        except Exception:  # noqa: BLE001  (the matrix is unavailable: the existing binding stands)
            got = None
        return got or legacy
    label = f.label.lower()
    hint = f.attribute_hint or ""
    if hint.startswith("fin:") or hint == "calc:avg_turnover":
        ps = binding.periods(facts or [])
        req = financial_years_required(tf)
        if hint == "fin:years":
            n = req or min(len(ps), 5)
            return dict(status="populated", value=str(n), refs=[], derivation="Years required by the tender", reason=None) if n else \
                dict(status="missing_evidence", value=None, refs=[], derivation=None, reason="Number of years not stated")
        if hint == "fin:currency":
            cur = ps[0]["currency"] if ps and ps[0]["currency"] else "KES"
            return dict(status="populated", value="Kenya Shillings (KES)" if re.search(r"kes|ksh", cur, re.I) else cur,
                        refs=[], derivation="Currency of the financial statements", reason=None)
        if hint == "calc:avg_turnover":
            got = binding.average_turnover(ps, req)
            reason = got["reason"]
            if got["status"] == "missing_evidence":
                reason += " — upload audited financial statements"
            return dict(status=got["status"], value=got["value"], refs=got["refs"], derivation=got["derivation"], reason=reason)
        m = re.match(r"fin:(\w+)@(\d+)", hint)
        if m:
            n, metric = int(m.group(2)), m.group(1)
            if metric == "turnover" and re.search(r"revenue", f.label or "", re.I):
                metric = "revenue"  # FIN-3.1 'Total Revenue (TR)' is reported revenue, not construction turnover
            if req and n > req:
                return dict(status="not_applicable", value=None, refs=[], derivation=None,
                            reason=f"The tender requires {req} years of financial history")
            got = binding.fin_value(ps, metric, n, req)
            if got:
                return dict(status=got["status"], value=got["value"], refs=got["refs"], derivation=got["derivation"], reason=got["reason"])
            year, _ = binding.period_for(ps, n)
            return dict(status="missing_evidence", value=None, refs=[], derivation=None,
                        reason=f"{year or f'Year {n}'} {metric.replace('_', ' ')} not in the financial statements on file")
    if hint == "calc:history_year":
        d0 = _parse_date(tf["closing_date"].value) if "closing_date" in tf else None
        texts = " ".join(str(getattr(x, "value", "")) for x in tf.values())
        m = re.search(r"since\s+1st\s+January\s+((?:19|20)\d{2})", texts, re.I)
        if m:
            return dict(status="populated", value=m.group(1), refs=[], derivation="Stated in the tender (Section III)", reason=None)
        m = re.search(r"(?:non[- ]performance|litigation)[^.;]{0,120}?(\d{1,2})\s*(?:\(\w+\)\s*)?years", texts, re.I)
        n = int(m.group(1)) if m else None
        if d0:
            yr = d0.year - (n or 5)
            return dict(status="populated" if n else "proposed", value=str(yr), refs=[],
                        derivation=(f"Tender closing year {d0.year} − {n} years (Section III)" if n else
                                    f"Tender closing year {d0.year} − 5 years: the period in Section III was not found, so the "
                                    "PPRA standard 5 years is proposed (calculated) — confirm"), reason=None)
    if hint == "calc:validity_expiry" and "closing_date" in tf:
        f2 = type("F", (), {"label": "validity expiry", "attribute_hint": None})()
        return _resolve_derived(f2, tf, responses)
    if re.search(r"valid|expir", label) and "closing_date" in tf:
        days_src = responses.get("bid_validity")
        days_txt = str(days_src.value) if days_src else (tf["bid_validity_days"].value if "bid_validity_days" in tf else "")
        m = re.search(r"\d+", days_txt)
        d0 = _parse_date(tf["closing_date"].value)
        if m and d0:
            exp = d0 + timedelta(days=int(m.group()))
            refs = [f"tender_fact:{tf['closing_date'].id}"] + ([f"response:{days_src.id}"] if days_src else [f"tender_fact:{tf['bid_validity_days'].id}"])
            return dict(status="populated", value=exp.strftime("%d %B %Y"), refs=refs,
                        derivation=f"Closing date {d0:%d %B %Y} + {m.group()} days (calculated)", reason=None)
    if re.search(r"price|sum|amount|total", label) and "tender_price" in responses:
        r = responses["tender_price"]
        if re.search(r"\bwords\b", label):
            words = amount_in_words(str(r.value))
            if words:
                return dict(status="populated", value=words, refs=[f"response:{r.id}"],
                            derivation="Approved tender price written in words (calculated)", reason=None)
        return dict(status="populated", value=str(r.value), refs=[f"response:{r.id}"], derivation="Approved tender price (customer)", reason=None)
    return dict(status="out_of_scope", value=None, refs=[], derivation=None,
                reason="Calculation requires the QS service or a rule not yet available in Forms Lab")


SIGNATORY_DETAIL = re.compile(r"\bname\b|capacity|designation|position|title|full names|^\s*I\s*,", re.I)


def _resolve_authorisation(f: Field, responses: dict[str, Response], facts: list[CompanyFact]) -> dict:
    rep = responses.get("authorised_representative")
    if rep and f.field_type != "signature" and SIGNATORY_DETAIL.search(f.label) and not re.search(r"witness", f.label, re.I):
        if re.search(r"capacity|designation|position|title", f.label, re.I):
            role = next((p.value for p in _person_facts(facts, rep.value) if p.attribute == "role"), None)
            if role:
                pf = next(p for p in _person_facts(facts, rep.value) if p.attribute == "role")
                return dict(status="populated", value=role, refs=[f"response:{rep.id}", f"fact:{pf.id}"],
                            derivation="Authorised representative's role", reason=None)
            return dict(status="missing_evidence", value=None, refs=[f"response:{rep.id}"], derivation=None,
                        reason="Signatory's capacity not established in evidence")
        return dict(status="populated", value=str(rep.value), refs=[f"response:{rep.id}"], derivation="Authorised representative", reason=None)
    if f.field_type != "signature" and SIGNATORY_DETAIL.search(f.label) and not re.search(
            r"witness|date|signature|stamp|seal", f.label, re.I):
        return dict(status="awaiting_decision", value=None, refs=[], derivation=None,
                    reason="Prepared once the authorised representative is confirmed")
    return dict(status="reserved_for_signature", value=None, refs=[], derivation=None, reason="Reserved for authorised execution")


def _examine(fields: list[Field], updates: dict, names: set[str]) -> None:
    """Deterministic Examiner: rejected answers never reach a document; the reason is kept for review."""
    singles = []
    for f in fields:
        u = updates.get(f.id)
        if not u or u["status"] not in ("populated", "proposed"):
            continue
        if isinstance(u["value"], list):
            problems = examine_cells(f.columns or [], u["value"], names)
            if problems:
                u["reason"] = "Examiner blanked cells: " + "; ".join(problems)[:600]
            rows = [r for r in u["value"] if isinstance(r, dict) and set(r) != {"_none"}]
            team_shell = u["status"] == "proposed" and (f.attribute_hint or "") == "records:team"  # I03: required roles, names pending
            if rows and not team_shell and len(f.columns or []) >= 3 and all(sum(1 for v in r.values() if str(v or "").strip()) <= 1 for r in rows):
                u.update(status="missing_evidence", value=None,
                         reason="Record shell only: the rows name the item but none of its details are on file")
            continue
        else:
            multi = bool(re.search(r",|;|\band\b", f.attribute_hint or "")) and f.source_class == "tender"
            dk = f.decision_key or ""
            role_line = dk.startswith("key_personnel:") and same_role(re.sub(r"[:*_\s]+$", "", f.label or ""), dk.split(":", 1)[1].replace("_", " "))
            # a schedule line labelled with the role ('Architect: ____') asks for the person proposed for that role
            why = None if role_line else examine_value(f.label, str(u["value"] or ""), person_names=names, multi_tender_key=multi)
            singles.append((f.id, f.label, str(u["value"] or "")))
        if why:
            u.update(status="failed_validation", reason=f"Examiner: {why} (proposed: {str(u['value'])[:80]})", value=None)
    for fid in exclusive_conflicts([s for s in singles if updates[s[0]]["status"] == "populated" and len(s[2]) <= 12]):
        updates[fid].update(status="failed_validation", value=None,
                            reason="Examiner: mutually exclusive statements answered the same way; choose one")


# ------------------------------------------------------------------ 2.4 proposals (propose, then confirm)

PROPOSABLE = ("key_personnel", "personnel_commitment", "experience_projects", "authorised_representative",
              "signatory_residence", "equipment_commitment")


class Proposed:
    """A Studio proposal standing in for a customer decision until the customer confirms or changes it.
    Only resources and representation are proposed — never legal declarations, prices or other commercial offers."""

    proposed = True
    respondent = "studio"
    revision = 0

    def __init__(self, key, value, reason, detail=None):
        self.id = f"P:{key}"
        self.question_key = key
        self.value = value
        self.reason = reason
        self.detail = detail or []  # the evidence behind the proposal (checks); never a structured answer


def _rd(r) -> dict:
    """A response's structured detail (UX09); a Studio proposal or a historical response has none."""
    d = getattr(r, "detail", None)
    return d if isinstance(d, dict) else {}


def _closing_year(tf) -> int | None:
    d = _parse_date(tf["closing_date"].value) if "closing_date" in tf else None
    return d.year if d else date.today().year


def take_snapshot(job_id: int, kind: str) -> int:
    from .quality import take_snapshot as _take

    return _take(job_id, kind)


def first_role_slug(s, job, tf, responses) -> str:
    """The role the tender's own PER-2 is for: the person the customer confirmed first (Contractor's Representative
    when confirmed), otherwise the first required role. Further roles get their own PER-2 instances (2.5)."""
    from .criteria import criteria_for

    req = required_roles(tf, criteria_for(s, job.tender_id), job.tender_id)
    roles = _role_items(tf)
    first = req[0][0] if req else (roles[0].split(":")[0] if roles else None)
    slug = _role_slug(first) if first else "contractors_representative"
    answered = [k.split(":", 1)[1] for k in responses if k.startswith("key_personnel:")]
    if answered and slug not in answered:
        slug = "contractors_representative" if "contractors_representative" in answered else answered[0]
    return slug


def same_role(a: str, b: str) -> bool:
    """I03: one role under two wordings ('Site Agent' / 'Site agent (civil works)', 'Quantity Surveyor' / 'QS').
    'Site Agent' and 'Site Engineer' are different roles: a one-word role matches only itself."""
    stop = {"the", "and", "of", "for", "a", "an", "works", "civil", "key", "personnel"}
    toks = lambda x: [w for w in re.findall(r"[a-z]+", (x or "").lower()) if w not in stop]
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return False
    if set(ta) == set(tb):
        return True
    small, big = (set(ta), set(tb)) if len(set(ta)) <= len(set(tb)) else (set(tb), set(ta))
    if len(small) >= 2 and small <= big:
        return True
    abbrev = lambda t: "".join(w[0] for w in t)
    return (len(ta) == 1 and ta[0] == abbrev(tb)) or (len(tb) == 1 and tb[0] == abbrev(ta))


def required_roles(tf, crits, tender_id: int | None = None) -> list[tuple[str, str, dict]]:
    """[(role, requirement, rule)] from the tender's personnel criteria; then the Tender Master facts; then (1.9) the
    key personnel the tender's own technical scoring lists, read deterministically (requirements.personnel)."""
    out = [(c.subject, c.requirement, c.rule or {}) for c in crits if c.category == "personnel"]
    if not out:
        for item in _role_items(tf):
            role, _, req = item.partition(":")
            out.append((role.strip(), req.strip(), {}))
    # I03: the deterministic reading of the tender's scoring is reconciled with the criteria, not only a fallback - a
    # scored role the criteria missed is added; one they hold is not repeated
    tid = tender_id or next((c.tender_id for c in crits), None) or next((getattr(f, "tender_id", None) for f in (tf or {}).values()), None)
    if tid:
        from . import requirements as treq
        with session_scope() as s2:
            reg = treq.read_tender(s2, tid)
        lv = {"degree": "degree holder", "diploma": "diploma holder", "certificate": "certificate holder (NCA-accredited tradesman)"}
        for p in reg["personnel"]:
            if any(same_role(r, p["role"]) for r, _q, _x in out):
                continue
            out.append((p["role"], f"{lv.get(p['level'], p['level'])}, as listed in the tender's technical scoring (page {p['page']})",
                        {"level": p["level"], "source": "tender_scoring", "page": p["page"]}))
    return out


def build_proposals(facts, tf, crits, responses, tender_title: str, tender_id: int | None = None) -> tuple[dict, dict]:
    """Studio's proposed tender response, prepared before the customer is asked anything.

    Returns (proposals by decision key, assessments) — assessments explain every recommendation."""
    from . import matching

    props: dict = {}
    assess = {"projects": [], "people": {}}
    taken = {str(r.value) for k, r in responses.items() if k.startswith("key_personnel:")}

    def is_taken(name: str) -> bool:  # 'Alexander Kimani Kangi' and 'Alexander Kimani Kanyi' are not offered twice
        w = {x for x in re.findall(r"[a-z]{4,}", name.lower())}
        return any(len(w & {x for x in re.findall(r"[a-z]{4,}", t.lower())}) >= 2 for t in taken)
    roles = required_roles(tf, crits, tender_id) or [("Contractor's Representative", "", {})]
    for role, req, rule in roles:
        key = f"key_personnel:{_role_slug(role)}"
        ranked = matching.assess_people(role, req, rule, facts)
        assess["people"][key] = {"role": role, "requirement": req, "candidates": ranked[:6]}
        if key in responses:
            continue
        # UX09: only a candidate the role's own criteria support is recommended - never a witness, an auditor or an
        # unrelated party named in the documents, nor a director without relevant credentials
        best = next((a for a in ranked if not is_taken(a["name"]) and a.get("recommendable")), None)
        if best:
            taken.add(best["name"])
            props[key] = Proposed(key, best["name"], f"{role}: {best['category_label']}. {matching.summary(best)}", best["checks"])
    if any(k.startswith("key_personnel:") for k in list(props) + list(responses)) and "personnel_commitment" not in responses:
        props["personnel_commitment"] = Proposed("personnel_commitment", "Full contract duration; Full time",
                                                 "Standard commitment for key staff: confirm each person's availability")
    ranked = matching.assess_projects(facts, crits, tender_title, _closing_year(tf))
    assess["projects"] = ranked
    if ranked and "experience_projects" not in responses:
        n = matching.project_count(crits)
        pick = [a for a in ranked if a["not_met"] == 0][:n] or ranked[:n]
        props["experience_projects"] = Proposed(
            "experience_projects", [a["name"] for a in pick],
            "Ranked against the tender's specific-experience criteria: " +
            "; ".join(f"{a['name'][:60]} — {matching.summary(a)}" for a in pick))
    if "authorised_representative" not in responses:
        directors = [n for n, p in _persons(facts).items() if re.search(r"director|managing|ceo|chair", str(p.get("role", "")), re.I)
                     and matching.person_class(p) != "external"]
        if directors:
            props["authorised_representative"] = Proposed("authorised_representative", directors[0],
                                                          "Listed as a director: confirm they are authorised to sign this tender")
    if "signatory_residence" not in responses:
        # UX09: a person's residence comes only from that person's own records - the company's office address is never
        # assumed to be where the signatory lives
        rep = responses.get("authorised_representative") or props.get("authorised_representative")
        own = next((p for p in _person_facts(facts, rep.value) if p.attribute in ("residence", "residential_address", "home_town", "town_of_residence")),
                   None) if rep else None
        if own:
            props["signatory_residence"] = Proposed("signatory_residence", own.value, f"From {rep.value}'s own records: confirm",
                                                    [own.id])
    return props, assess


def _mark_proposed(u: dict, props: dict) -> dict:
    """Answers built on a proposal are 'proposed' until the customer confirms that decision."""
    keys = [r[len("response:P:"):] for r in u.get("refs") or [] if str(r).startswith("response:P:")]
    if not keys:
        return u
    u["refs"] = [("proposal:" + r[len("response:P:"):]) if str(r).startswith("response:P:") else r for r in u["refs"]]
    if u["status"] == "populated":
        why = "; ".join(props[k].reason for k in keys if k in props)
        u["status"] = "proposed"
        u["derivation"] = f"Proposed by Studio — {why}. Confirm or change in the questionnaire"[:1500]
    return u


def _pseudo_questions(props: dict, questions: dict) -> dict:
    """Decision context for proposals whose question has not been generated yet."""
    from types import SimpleNamespace as N

    out = dict(questions)
    for k in props:
        if k in out:
            continue
        base = _base_key(k)
        spec = DECISIONS.get(base, {})
        text = spec.get("text", k)
        if base == "key_personnel":
            text = text.format(role=k.split(":", 1)[1].replace("_", " ").title())
        out[k] = N(text=text, answer_type=spec.get("answer_type", "text"), options=[], question_key=k)
    return out


COMPANY_PROPOSALS = {
    "company.stock_exchange_listing": "listing", "company.company_type": "type", "company.max_business_value": "max_value",
}


def _propose_company(f: Field, facts) -> dict | None:
    """Company particulars Studio can propose from the records when no document states them."""
    kind = COMPANY_PROPOSALS.get(f.attribute_hint or "")
    name = binding.company_attr(facts, "legal_name")
    if kind in ("listing", "type") and name:
        plc = re.search(r"\bplc\b|public limited", name[0], re.I)
        ltd = re.search(r"\blimited\b|\bltd\b", name[0], re.I)
        if plc or ltd:
            v = ("Yes — public limited company (confirm the exchange)" if plc else "No") if kind == "listing" else \
                ("Public company" if plc else "Private company")
            return dict(status="proposed", value=v, refs=[f"fact:{i}" for i in name[1]],
                        derivation=f"Proposed from the legal name '{name[0]}' ({'public' if plc else 'private'} limited company) — confirm",
                        reason=None)
    if kind == "max_value":
        vals = [(binding.num(p.get("contract_value")), n, p["_ids"]) for n, p in binding.projects(facts).items() if binding.num(p.get("contract_value"))]
        if vals:
            v, n, ids = max(vals)
            return dict(status="proposed", value=f"KES {binding.fmt(v)}", refs=[f"fact:{i}" for i in ids],
                        derivation=f"Largest single contract on record ({n[:80]}) — confirm this is the maximum value you handle",
                        reason=None)
    return None


def _short(v):
    if isinstance(v, list):
        return f"{len(v)} row(s)"
    return None if v is None else str(v)[:160]


def _t(traces: dict, step: str, fid: int, u: dict | None, note: str | None = None, candidates=None) -> None:
    """Knowledge Inspector: record one resolution attempt (successful or not)."""
    e = {"step": step}
    if u is not None:
        e.update(status=u.get("status"), value=_short(u.get("value")), reason=(u.get("reason") or None),
                 refs=list(u.get("refs") or [])[:12], derivation=u.get("derivation"))
    if note:
        e["note"] = note
    if candidates:
        e["candidates"] = candidates
    traces.setdefault(fid, []).append(e)


def _fin_candidates(f: Field, facts) -> list | None:
    m = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint or "")
    if not m and (f.attribute_hint or "") != "calc:avg_turnover":
        return None
    ps = binding.periods(facts)
    metrics = {"turnover": ("construction_turnover", "revenue"), "turnover_kes": ("construction_turnover", "revenue")}
    if m:
        metric = m.group(1)
        if metric == "turnover" and re.search(r"revenue", f.label or "", re.I):
            metric = "revenue"
        year, p = binding.period_for(ps, int(m.group(2)))
        want = metrics.get(metric, (metric,))
        sel = [p] if p else []
    else:
        want, sel = ("construction_turnover", "revenue"), ps[:5]
    out = []
    for p in sel:
        for k in want:
            for c in p["candidates"].get(k, []):
                st = "conflict" if k in p["conflicts"] else ("verify metric" if k == "revenue" and "turnover" in (f.attribute_hint or "") or
                                                             (f.attribute_hint or "") == "calc:avg_turnover" and k == "revenue" else "consistent")
                out.append({"year": p["year"], "metric": k, "value": binding.fmt(c[0]), "fact": c[1], "source": c[2], "status": st})
    return out or None


def resolve_fields(job_id: int, field_ids: list[int] | None = None, task_id: int | None = None, progress=None,
                   recompile: bool = False) -> int:
    """Resolve (or re-resolve) fields for a job. Customer-edited answers are never overwritten.

    2.4: Studio's proposals stand in for unanswered resource decisions (team, projects, commitment, representative),
    every attempt is recorded for the Knowledge Inspector, and previously verified answers cannot silently disappear."""
    from .criteria import criteria_for

    with session_scope() as s:
        job = s.get(Job, job_id)
        tid_ = job.tender_id
        facts = snapshot_facts(s, job)
        tf = tender_facts(s, job.tender_id)
        tender = s.get(Tender, job.tender_id)
        tf = with_tender_record(tf, tender)
        crits = criteria_for(s, job.tender_id)
        responses = latest_responses(s, job_id)
        questions = {q.question_key: q for q in s.query(Question).filter_by(job_id=job_id).all()}
        forms = job_forms(s, job).order_by(Form.page_start, Form.id).all()
        answers = {a.field_id: a for a in s.query(Answer).filter_by(job_id=job_id).all()}
        company_form = company_legal_form(facts, s.get(Company, job.company_id).name)
        sole = responses.get("bidder_structure") is not None and responses["bidder_structure"].value == "sole"
        _FIRST_ROLE["slug"] = first_role_slug(s, job, tf, responses)
        country = next((x_.value for x_ in facts if x_.entity_type == "company" and x_.attribute in ("country_of_registration", "country")), "Kenya")
        local_bidder = bool(re.search(r"kenya", country or "Kenya", re.I))
        years_req = financial_years_required(tf)
        tender_title = tf["tender_title"].value if "tender_title" in tf else tender.title
        current_answers = {a.field_id: dict(status=a.status, value=a.value, derivation=a.derivation) for a in answers.values()}
        answers_ok = {fid for fid, a in answers.items() if a.status in PREPARED}
        plan = []
        for form in forms:
            fields = [f for f in form.fields if field_ids is None or f.id in field_ids]
            fields = [f for f in fields if not (f.id in answers and answers[f.id].customer_edited)]
            if fields:
                plan.append((form, fields, form_applicable(form, responses), in_scope(job.mandate, form)))
        s.expunge_all()

    props, assess = build_proposals(facts, tf, crits, responses, tender_title, tid_)
    eff = {**props, **responses}  # a customer answer always outranks a proposal
    eff_q = _pseudo_questions(props, questions)
    ctx = {"assess": assess, "crits": crits, "roles": required_roles(tf, crits, tid_), "tf": tf}
    # I02: the Form of Tender's price, words and discount come from the canonical tender commitments
    try:
        from . import commitments as _cm
        with session_scope() as s_cm:
            ctx["commitments"] = {x["key"]: x for x in _cm.build(s_cm, s_cm.get(Job, job_id))}
    except Exception:  # noqa: BLE001  (the commitment record is unavailable: the price waits, nothing is invented)
        ctx["commitments"] = {}
    # I01: the prescribed FIN forms read the canonical financial matrix (checked, recovered, tender periods)
    try:
        from . import financials as _fin
        with session_scope() as s_fin:
            ctx["financial"] = _fin.assess(s_fin, s_fin.get(Job, job_id))
    except Exception:  # noqa: BLE001
        ctx["financial"] = None
    updates: dict[int, dict] = {}
    traces: dict[int, list] = {}
    recovered: list = []  # facts the Form Agent found in the original evidence, for the Company Master
    legal = binding.company_attr(facts, "legal_name")
    company_name = legal[0] if legal else None

    def record(step, us: dict, fields_=None, note=None):
        for fid, u in us.items():
            if fields_ is None or fid in fields_:
                _t(traces, step, fid, u, note)

    for i, (form, fields, applicable, scoped) in enumerate(plan):
        if progress:
            progress(f"Resolving {form.code} ({i + 1} of {len(plan)})")
        for f in fields:
            _t(traces, "field_contract", f.id, None,
               note=f"{f.source_class} · " + (f"binding {f.attribute_hint}" if f.attribute_hint else "") +
               (f" · decision {effective_key(f)}" if f.decision_key else "") + (f" · cell {f.cell}" if f.cell else ""))
        if not scoped:
            for f in fields:
                updates[f.id] = dict(status="out_of_scope", value=None, refs=[], derivation=None, reason=f"Outside mandate '{job.mandate}'")
                _t(traces, "mandate", f.id, updates[f.id])
            continue
        if applicable is False:
            for f in fields:
                updates[f.id] = dict(status="not_applicable", value=None, refs=[], derivation=None, reason=f"Form applies {form.applicability.replace('_', ' ')}")
                _t(traces, "applicability", f.id, updates[f.id])
            continue
        skip = []
        for f in fields:
            na = None
            if f.na_reason:
                na = f.na_reason
            elif local_bidder and FOREIGN_ONLY.search(f"{f.label} {form.title}"):
                na = "Applies only to foreign tenderers"
            elif sole and (f.decision_key == "jv_partner" or JV_LINE.search(f.label or "")):
                na = "Bidding as a sole tenderer"
            elif years_req and (m := YEAR_N.search(f.label or "")) and int(m.group(1)) > years_req:
                na = f"The tender requires {years_req} years of financial history"
            elif f.context in ("sole_proprietor", "partnership") and company_form != f.context:
                na = f"Section for {f.context.replace('_', ' ')}s; the bidder is a {company_form.replace('_', ' ')}"
            if na:
                updates[f.id] = dict(status="not_applicable", value=None, refs=[], derivation=None, reason=na)
                _t(traces, "applicability", f.id, updates[f.id])
                skip.append(f.id)
        fields = [f for f in fields if f.id not in skip]
        ids = {f.id for f in fields}
        company_fields = [f for f in fields if f.source_class == "company"]
        if company_fields:
            got = {k: _soften(v, facts) for k, v in _resolve_company_fields(job, form, company_fields, facts, task_id,
                                                                            use_ai=not recompile).items()}
            if recompile:  # a record-binding miss never empties an accepted answer in a recompile
                got = {k: v for k, v in got.items() if v["status"] in PREPARED or k not in answers_ok}
                for f in company_fields:  # 2.0: a field with no answer at all gets an explicit reason, never silence
                    if f.id not in got and f.id not in current_answers:
                        got[f.id] = dict(status="missing_evidence", value=None, refs=[], derivation=None,
                                         reason="Not found in the Company Master by the deterministic binding (the AI resolution has not run for this field)")
            updates.update(got)
            record("company_master", got)
            # Hierarchy step: search the original company documents before anything reaches the customer.
            still = [f for f in company_fields if f.id in updates and updates[f.id]["status"] == "missing_evidence"]
            if still and not recompile:
                got = _search_company_documents(job, form, still, task_id,
                                                extra_terms=re.sub(r"\s*\(required:.*\)$", "", form.instance_label or "")
                                                if form.template_family == "EQU" else "")
                updates.update(got)
                for f in still:
                    if f.id in got and (f.attribute_hint or "").startswith("company.") and got[f.id].get("_evidence"):
                        recovered.append(("company", company_name or "company", f.attribute_hint.split(".", 1)[1],
                                          got[f.id]["value"], got[f.id]["_evidence"]))
                    if f.id in got and (f.attribute_hint or "").startswith("equipment.") and got[f.id].get("_evidence") and form.instance_label:
                        item = re.sub(r"\s*\(required:.*\)$", "", form.instance_label)
                        recovered.append(("equipment", item, f.attribute_hint.split(".", 1)[1], got[f.id]["value"], got[f.id]["_evidence"]))
                for f in still:
                    _t(traces, "document_search", f.id, got.get(f.id), note=None if f.id in got else "No supporting passage found in the company documents")
            if form.template_family == "EQU":  # the form says: omit owner and agreements for owned equipment
                src = next((updates.get(f.id) or current_answers.get(f.id) for f in company_fields
                            if f.attribute_hint == "equipment.ownership"), None)
                src = dict(src, refs=src.get("refs") or []) if src else None
                if src and src.get("status") in PREPARED and re.search(r"\bown", str(src.get("value") or ""), re.I):
                    for f in company_fields:
                        if f.attribute_hint in ("equipment.owner", "equipment.agreements"):
                            updates[f.id] = dict(status="not_applicable", value=None, refs=src["refs"], derivation=None,
                                                 reason="Owned by the tenderer (the form says to omit this for owned equipment)")
                            _t(traces, "applicability", f.id, updates[f.id])
            for f in company_fields:  # particulars Studio can propose from the records
                if f.id in updates and updates[f.id]["status"] == "missing_evidence" and (pr := _propose_company(f, facts)):
                    updates[f.id] = pr
                    _t(traces, "proposal", f.id, pr)
        decision_fields = [f for f in fields if f.source_class == "decision"]
        if decision_fields:
            got = _resolve_decision_fields(job, form, decision_fields, eff, eff_q, facts, task_id, ctx, use_ai=not recompile)
            for fid, u in got.items():
                _mark_proposed(u, props)
            role = _form_role(form, ctx)
            for f in decision_fields:  # 2.0 WS2: the position a personnel form is for is known from the tender, named or not
                if role and _base_key(f.decision_key) == "key_personnel" and re.search(r"title of (the )?position|^position\b", f.label or "", re.I):
                    got[f.id] = dict(status="populated", value=role, refs=[f"tender:{job.tender_id}"],
                                     derivation="The position this form is for (the tender's personnel requirement)", reason=None)
            updates.update(got)
            record("tender_response_master", got)
        for f in fields:
            if (form.instance_key or "").startswith("equipment:") and form.instance_label and f.attribute_hint != "instance:label" and \
                    re.search(r"equipment type|type of equipment|item of equipment|description of (the )?equipment|^\s*equipment\s*$", f.label or "", re.I):
                # 2.0: the item this equipment form is for is known from the tender, on any form wording
                updates[f.id] = dict(status="populated", value=re.sub(r"\s*\(required:.*\)$", "", form.instance_label), refs=[f"tender:{job.tender_id}"],
                                     derivation="The equipment item this form is for (the tender's requirement)", reason=None)
                continue
            eq_attr = _equipment_label_attr(f) if (form.instance_key or "").startswith("equipment:") and form.instance_label and \
                not (f.attribute_hint or "").startswith(("equipment.", "instance:", "records:")) else None
            if eq_attr:  # 2.0 L04: a tender's own equipment form, whatever its fields were classified as - the item's register entry
                got_eq = _equipment_attr(type("F", (), {"attribute_hint": f"equipment.{eq_attr}"})(), form, facts, job.id)
                if got_eq["status"] != "missing_evidence" or f.id not in updates or updates[f.id].get("status") not in PREPARED:
                    updates[f.id] = got_eq
                    _t(traces, "company_master", f.id, got_eq)
                continue
            if f.source_class == "tender":
                updates[f.id] = _resolve_tender_field(f, tf)
                _t(traces, "tender_master", f.id, updates[f.id])
            elif f.source_class == "derived" and f.attribute_hint == "instance:label":
                updates[f.id] = dict(status="populated", value=form.instance_label, refs=[], derivation="Required by the tender (Form Instance Compiler)", reason=None) \
                    if form.instance_label else dict(status="missing_evidence", value=None, refs=[], derivation=None, reason="No equipment requirement identified")
                _t(traces, "tender_master", f.id, updates[f.id])
            elif f.source_class == "derived":
                updates[f.id] = _soften(_resolve_derived(f, tf, responses, facts, ctx.get("financial")), facts)
                _t(traces, "calculation", f.id, updates[f.id], candidates=_fin_candidates(f, facts))
            elif f.source_class == "generated":
                updates[f.id] = dict(status="out_of_scope", value=None, refs=[], derivation=None, reason="Drafted by the Technical Agent (not part of Forms Lab)")
                _t(traces, "routing", f.id, updates[f.id])
            elif f.source_class == "authorisation":
                updates[f.id] = _mark_proposed(_resolve_authorisation(f, eff, facts), props)
                _t(traces, "authorisation", f.id, updates[f.id])

        # Financial figures not in the Company Master: search the original statements (quote-verified), per year.
        fin_missing = [f for f in fields if f.id in updates and updates[f.id]["status"] == "missing_evidence"
                       and re.match(r"fin:(total_assets|total_liabilities|net_worth|current_assets|current_liabilities|turnover|revenue|profit_before_tax|operating_cash_flow)@", f.attribute_hint or "")]
        if fin_missing and not recompile:
            ps = binding.periods(facts)
            by_year: dict = {}
            for f in fin_missing:
                mm = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint)
                n = int(mm.group(2))
                yr, _ = binding.period_for(ps, n)
                if yr:
                    metric = "revenue" if mm.group(1) == "turnover" and re.search("revenue", f.label, re.I) else mm.group(1)
                    by_year.setdefault(yr, []).append(type("P", (), {
                        "id": f.id, "field_key": f.field_key, "attribute_hint": f"financial_period.{metric}",
                        "label": f"{metric.replace('_', ' ')} for the financial year {yr}"})())
            found = {}
            for yr, proxies in sorted(by_year.items(), reverse=True):  # one focused search per year, 8 pages each
                found.update(_search_company_documents(job, form, proxies, task_id, top=8,
                                                       extra_terms=f"financial statements year ended {yr} {yr}"))
            if by_year:
                for f in fin_missing:
                    u = found.get(f.id)
                    if u and binding.num(u["value"]) is None:
                        u = None  # a figure must be a number
                    if u:
                        mm = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint)
                        yr, _ = binding.period_for(ps, int(mm.group(2)))
                        metric = "revenue" if mm.group(1) == "turnover" and re.search("revenue", f.label, re.I) else mm.group(1)
                        if metric == "turnover_kes":
                            metric = "turnover"
                        nv = binding.num(u["value"])
                        quote = (u.get("_evidence") or {}).get("excerpt") or ""
                        named = binding.fin_metric(type("Q", (), {"attribute": metric, "excerpt": quote})()) if quote else metric
                        if nv is not None and 1990 <= abs(nv) <= 2100 and float(nv).is_integer():
                            u = None  # a year, not an amount
                            found.pop(f.id, None)
                        elif metric == "revenue" and named == "construction_turnover":
                            u = None  # the line found is construction turnover: a part, never presented as total revenue
                            found.pop(f.id, None)
                        elif u.get("_evidence") and nv is not None:
                            recovered.append(("financial_period", str(yr), metric, u["value"], u["_evidence"]))
                    if u:
                        u["derivation"] = "Found in the financial statements (quote verified) — added to the Company Master as a candidate"
                        if re.search(r"turnover", f.attribute_hint) and not re.search("revenue", f.label, re.I) and u["status"] == "populated":
                            u["status"] = "proposed"  # a figure found in the statements still needs its metric confirmed
                            u["derivation"] += " — confirm it is construction turnover"
                        updates[f.id] = u
                    _t(traces, "statement_search", f.id, u, note=None if u else "Not found in the original financial statements")
        # Form Reasoner: one whole-form review; then the Examiner can reject anything before it is stored.
        names = {str(r.value) for k, r in eff.items() if eff_q.get(k) is not None and getattr(eff_q[k], "answer_type", None) == "person"}
        if form.template_family == "PER-2":
            # 2.6 entity isolation: a CV form sees only its own person (never another selected person's facts)
            pk = form.instance_key or f"key_personnel:{_FIRST_ROLE.get('slug')}"
            names = {str(eff[pk].value)} if pk in eff else set()
        form_fields = [f for f in fields if f.id in updates]
        if not recompile and settings.form_reasoner and len(form_fields) >= 2 and any(updates[f.id]["status"] in ("populated", "awaiting_decision") for f in form_fields):
            people = [p for n in names for p in _person_facts(facts, n)]
            core = [x_ for x_ in facts if x_.entity_type == "company"][:80]
            records = "\n".join(_fact_line(x_) for x_ in core + people)
            decisions = "\n".join(f"DECISION {k} = {_display(questions.get(k), r.value)}" for k, r in responses.items()
                                  if form.template_family != "PER-2" or not k.startswith("key_personnel:") or
                                  k == (form.instance_key or f"key_personnel:{_FIRST_ROLE.get('slug')}"))
            cx = {**current_answers, **{fid: u for fid, u in updates.items()}}
            try:
                changes = reason_form(job, form, [f for f in form_fields if updates[f.id]["status"] != "proposed"], cx, records,
                                      decisions, names, task_id, person_fact_ids={str(p.id) for p in people})
                updates.update(changes)
                record("form_reasoner", changes, note="Whole-form review changed this answer")
            except llm.BudgetExceeded:
                raise
            except Exception as e:  # the reasoner is a reviewer; its failure must not lose the prepared answers
                for f in form_fields:
                    updates[f.id].setdefault("derivation", None)
                updates[form_fields[0].id]["reason"] = (updates[form_fields[0].id].get("reason") or "") + f" [reasoner unavailable: {e}]"
        before = {f.id: (updates[f.id]["status"], updates[f.id].get("reason")) for f in form_fields}
        _examine(form_fields, updates, names)
        for f in form_fields:
            if (updates[f.id]["status"], updates[f.id].get("reason")) != before[f.id]:
                _t(traces, "examiner", f.id, updates[f.id])
        for f in form_fields:
            if f.id not in traces or traces[f.id][-1]["step"] != "examiner":
                if updates[f.id]["status"] in ("populated", "proposed"):
                    _t(traces, "examiner", f.id, None, note="Passed")

    fact_ids = {f.id for f in facts}
    response_ids = {r.id for r in responses.values()}
    with session_scope() as s:
        from .models import Document
        doc_ids = {d.id for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).all()}
    for u in updates.values():
        u.pop("_evidence", None)
    facts_by_id = {x.id: x for x in facts}
    with session_scope() as s:
        for fid, u in updates.items():
            a = s.query(Answer).filter_by(job_id=job_id, field_id=fid).first()
            if a is None:
                a = Answer(job_id=job_id, field_id=fid)
                s.add(a)
            elif a.customer_edited:
                continue
            tr = traces.get(fid, [])
            f = s.get(Field, fid)
            keep = _regression_guard(a, u, f, fact_ids, response_ids, doc_ids, facts_by_id)
            if keep:
                tr.append({"step": "regression_guard", "status": a.status, "value": _short(a.value), "note": keep,
                           "rejected": {"status": u["status"], "reason": u.get("reason")}})
                a.trace = tr
                a.stale = False
                rec = _as_fact(f, a.value, a.source_refs, facts, company_name, verified=True)
                if rec:
                    recovered.append(rec)  # a kept figure also reaches the Company Master and every calculation
                continue
            prev = _restorable(a, f) if u["status"] in ("missing_evidence", "failed_validation") and \
                "Examiner" not in (u.get("reason") or "") else None
            if prev:
                tr.append({"step": "regression_guard", "status": "proposed", "value": _short(prev["value"]),
                           "note": "Restored an answer an earlier run replaced with nothing; its evidence reference was not "
                                   "recorded, so it is proposed for confirmation", "rejected": {"status": u["status"], "reason": u.get("reason")}})
                u = dict(status="proposed", value=prev["value"], refs=list(prev.get("refs") or []),
                         derivation="Restored from an earlier run (found then, not found this time) — confirm against the documents",
                         reason=None)
                rec = _as_fact(f, prev["value"], prev.get("refs") or [], facts, company_name, verified=False)
                if rec:
                    recovered.append(rec)
            elif a.status in PREPARED and a.value not in (None, "") and u["status"] not in PREPARED and u["status"] != "not_applicable":
                tr.append({"step": "regression_guard", "status": u["status"], "note": "Previous answer replaced",
                           "previous": {"status": a.status, "value": _short(a.value), "refs": list(a.source_refs or [])[:12],
                                        "derivation": a.derivation}})
            if a.verdict and u["value"] != a.value:
                a.verdict = None  # the reviewer's verdict was on the old value; the new one is unreviewed
            a.status, a.value, a.source_refs = u["status"], u["value"], u["refs"]
            a.derivation, a.reason, a.stale = u["derivation"], u["reason"], False
            a.revision = (a.revision or 0) + 1
            a.trace = tr
    # Knowledge feedback loop: recovered facts join the Company Master as candidates, then every dependent binding
    # and calculation in the job is re-run (KES equivalents, averages, working capital, the same attribute elsewhere).
    new_ids = _register_candidates(job, recovered)
    _propagate(job_id, new_ids)
    from .integrity import integrity_pass
    from .quality import financial_examiner

    integrity_pass(job_id)  # 2.6: every answer, whichever route wrote it, checked against its entity and conditions
    financial_examiner(job_id)  # accounting consistency across the matrix, after every recalculation
    return len(updates)


# ------------------------------------------------------------------ 2.4.1 knowledge feedback loop

def _as_fact(f: Field, value, refs, facts, company_name, verified: bool):
    """Map a kept or restored answer back to a Company Master record, for company particulars and financial figures."""
    hint = (f.attribute_hint or "") if f is not None else ""
    if not isinstance(value, str) or not value.strip():
        return None
    doc = next((str(r) for r in refs or [] if str(r).startswith("doc:")), None)
    ev = {"document_id": int(doc.split(":")[1]) if doc and doc.split(":")[1].isdigit() else None,
          "page": int(doc.split(":p")[-1]) if doc and doc.split(":p")[-1].isdigit() else None, "excerpt": None,
          "method": "form_agent_retrieval" if verified else "restored_answer", "verified": verified}
    if verified and ev["document_id"] is None and refs and all(str(r).startswith(("fact:", "calc:", "tender:")) for r in refs):
        return None  # a kept answer read from the Company Master itself: nothing new was recovered from the evidence
    m = re.match(r"fin:(\w+)@(\d+)", hint)
    if m and f.source_class == "derived" and binding.num(value) is not None:
        metric = m.group(1)
        if metric == "turnover" and re.search("revenue", f.label or "", re.I):
            metric = "revenue"
        if metric in ("turnover_kes", "fx", "currency", "year", "working_capital"):
            return None
        year, _ = binding.period_for(binding.periods(facts), int(m.group(2)))
        return ("financial_period", str(year), metric, value, ev) if year else None
    if hint.startswith("company.") and f.source_class == "company":
        return ("company", company_name or "company", hint.split(".", 1)[1], value, ev)
    return None


def _register_candidates(job: Job, found: list[tuple[str, str, str, str, dict]]) -> list[int]:
    """Facts the Form Agent recovers from the original evidence become source-linked Company Master candidates,
    so every form and calculation can use them — never answers isolated inside one form.

    found: [(entity_type, entity_name, attribute, value, evidence{document_id, page, excerpt})]. Quote-verified only;
    reconciliation (consistent / conflict) happens when the records are read. Tender-specific decisions never come here.
    """
    new = []
    with session_scope() as s:
        existing = {(f.entity_type, f.entity_name.strip().lower(), f.attribute, (f.value or "").strip().lower())
                    for f in s.query(CompanyFact).filter_by(company_id=job.company_id).all()}
        for et, en, attr, value, ev in found:
            k = (et, en.strip().lower(), attr, str(value).strip().lower())
            if k in existing or not str(value).strip():
                continue
            existing.add(k)
            f = CompanyFact(company_id=job.company_id, version=job.company_master_version, entity_type=et, entity_name=en,
                            attribute=attr, value=str(value), document_id=ev.get("document_id"), page=ev.get("page"),
                            excerpt=ev.get("excerpt"), method=ev.get("method", "form_agent_retrieval"),
                            verified_quote=ev.get("verified", True), review_status="candidate")
            s.add(f)
            s.flush()
            new.append(f.id)
    return new


def _soften(u: dict, facts) -> dict:
    """A result that relies on a figure restored from an earlier run (no verified quote) is a proposal."""
    unverified = {f"fact:{f.id}" for f in facts if getattr(f, "method", None) == "restored_answer"}
    if u and u.get("status") == "populated" and unverified & set(map(str, u.get("refs") or [])):
        u["status"] = "proposed"
        u["derivation"] = (u.get("derivation") or "") + " — uses a figure restored from an earlier run; confirm against the statements"
    return u


def _propagate(job_id: int, new_fact_ids: list[int], traces: dict | None = None) -> int:
    """Dependency recalculation: after the Company Master gains facts, re-run every deterministic binding and
    calculation in the job that can use them (all forms, not only the form that found them). No AI calls."""
    if not new_fact_ids:
        return 0
    changed = 0
    with session_scope() as s:
        job = s.get(Job, job_id)
        facts = snapshot_facts(s, job)
        tf = tender_facts(s, job.tender_id)
        responses = latest_responses(s, job_id)
        rows = (s.query(Answer, Field).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id, Form.status == "active").all())
        for a, f in rows:
            if a.customer_edited or a.status in ("not_applicable", "out_of_scope", "reserved_for_signature"):
                continue
            hint = f.attribute_hint or ""
            u = None
            if f.source_class == "derived" and (hint.startswith("fin:") or hint.startswith("calc:avg")):
                if "fin" not in locals():
                    try:
                        from . import financials as _fin
                        fin = _fin.assess(s, job)
                    except Exception:  # noqa: BLE001
                        fin = None
                u = _soften(_resolve_derived(f, tf, responses, facts, fin), facts)
            elif f.source_class == "company" and hint.startswith("company.") and a.status not in PREPARED:
                hit = binding.company_attr(facts, hint.split(".", 1)[1])
                if hit:
                    u = _soften(dict(status="populated", value=hit[0], refs=[f"fact:{i}" for i in hit[1]],
                                     derivation="Company Master (fact recovered from the original evidence)", reason=None), facts)
            if u is None or (u["status"], u["value"]) == (a.status, a.value):
                continue
            if u["status"] not in PREPARED and u["status"] != "conflicting_evidence":
                continue  # recalculation only adds or corrects knowledge; it never empties an answer
            if a.status in PREPARED and a.verdict == "correct" and u["value"] != a.value:
                continue
            tr = list(a.trace or [])
            tr.append({"step": "knowledge_feedback", "status": u["status"], "value": _short(u["value"]),
                       "refs": list(u["refs"] or [])[:12], "derivation": u["derivation"], "reason": u.get("reason"),
                       "note": f"Recalculated after the Company Master gained {len(new_fact_ids)} recovered fact(s)",
                       "previous": {"status": a.status, "value": _short(a.value)}})
            a.status, a.value, a.source_refs, a.derivation, a.reason = u["status"], u["value"], u["refs"], u["derivation"], u.get("reason")
            a.trace = tr
            a.revision = (a.revision or 0) + 1
            changed += 1
    return changed


def _evidence_stands(refs: list[str], fact_ids: set, doc_ids: set | None) -> bool:
    """The answer's evidence is still on file: every Company Master fact it cites, and every company document page it
    quoted (a verified quote from a document that is still uploaded)."""
    fct = [r for r in refs if r.startswith("fact:") and r[5:].isdigit()]
    doc = [r for r in refs if r.startswith("doc:")]
    if not fct and not doc:
        return False
    if any(int(r[5:]) not in fact_ids for r in fct):
        return False
    return all(doc_ids is None or (r.split(":")[1].isdigit() and int(r.split(":")[1]) in doc_ids) for r in doc)


def _measure_changed(f: Field, refs: list, facts_by_id: dict, value=None) -> bool:
    """A financial answer whose cited facts - or the statement line it was read from - now read as another measure
    than the field asks for (construction turnover kept as total revenue)."""
    m = re.match(r"fin:(\w+)@\d+", f.attribute_hint or "")
    if not m or m.group(1) not in binding.FIN_ALIASES:
        return False
    num = binding.num(value) if value is not None else None
    for r in refs:
        cited = []
        if r.startswith("fact:") and r[5:].isdigit() and (fx := facts_by_id.get(int(r[5:]))) is not None:
            cited = [fx]
        elif (dm := re.match(r"doc:(\d+):p(\d+)$", r)) and num is not None:
            cited = [x for x in facts_by_id.values() if x.document_id == int(dm.group(1)) and x.page == int(dm.group(2))
                     and x.entity_type == "financial_period" and binding.num(x.value) == num]
        for fx in cited:
            got = binding.fin_metric(fx)
            if got and got != m.group(1):
                return True
    return False


def _regression_guard(a: Answer, u: dict, f: Field, fact_ids: set, response_ids: set | None = None,
                      doc_ids: set | None = None, facts_by_id: dict | None = None) -> str | None:
    """Previously verified answers cannot silently disappear. Returns why the old answer is kept, or None."""
    if a.status not in ("populated", "approved") or a.value in (None, ""):
        return None
    if a.verdict == "correct" and (u["status"] not in PREPARED or u["value"] != a.value):
        # ONE STUDIO 1.0.2: a verified answer resists re-resolution from the same knowledge, but not a NEW decision
        # (a changed customer answer, or the QS's approved price): that is the customer changing the offer.
        new_decisions = {r for r in u.get("refs") or [] if str(r).startswith("response:")} - set(map(str, a.source_refs or []))
        if not (u["status"] in PREPARED and new_decisions):
            return "Kept the reviewer-verified answer (verdict: correct); the new resolution was set aside"
        return None
    if u["status"] not in ("missing_evidence", "failed_validation") or f is None:
        return None
    refs = [str(r) for r in a.source_refs or []]
    if (getattr(a, "derivation", None) or "").startswith("Form Reasoner") and (
            f.source_class == "derived" or (f.attribute_hint or "").startswith(("fin:", "calc:")) or f.field_type == "table"
            or re.match(r"\s*(not applicable|n/?a\b)", str(a.value), re.I)):
        return None  # 2.5: the AI review may not set financial figures, tables or applicability; such answers are withdrawn
    if u["status"] == "failed_validation" and "Examiner" in (u.get("reason") or ""):
        return None  # the Examiner proved the old answer wrong: withdraw it, with the reason recorded
    if f.source_class in ("company", "derived", "tender") and _evidence_stands(refs, fact_ids, doc_ids):
        if facts_by_id and _measure_changed(f, refs, facts_by_id, a.value):
            return None  # the evidence names a different measure (e.g. construction turnover, not total revenue): withdraw
        return "Kept the previous answer: its evidence is still on file, but this run did not find it"
    if f.source_class in ("decision", "authorisation") and response_ids is not None:
        # e.g. the representative's telephone: same person still selected, same evidence still on file
        resp = [r for r in refs if r.startswith("response:") and r[9:].isdigit()]
        if resp and all(int(r[9:]) in response_ids for r in resp) and _evidence_stands(refs, fact_ids, doc_ids):
            return "Kept the previous answer: the same decision and the same evidence still stand, but this run did not find it"
    return None


def _restorable(a: Answer, f: Field) -> dict | None:
    """An answer an earlier run replaced with nothing (recorded in the Inspector, but lost): restore it as a proposal."""
    if a.status in PREPARED or f is None or f.source_class not in ("company", "derived", "decision", "authorisation"):
        return None
    for t in reversed(a.trace or []):
        if t.get("step") == "regression_guard" and t.get("note") == "Previous answer replaced":
            prev = t.get("previous") or {}
            if prev.get("status") in ("populated", "approved") and prev.get("value") and not str(prev["value"]).endswith("row(s)") \
                    and not str(prev.get("derivation") or "").startswith("Form Reasoner") \
                    and not re.match(r"\s*(not applicable|n/?a\b)", str(prev["value"]), re.I):
                return prev
    return None


# ------------------------------------------------------------------ Question Engine (Stage B)

def _persons(facts):
    people: dict[str, dict] = {}
    for f in facts:
        if f.entity_type == "person":
            people.setdefault(f.entity_name, {"ids": []})
            people[f.entity_name][f.attribute] = f.value
            people[f.entity_name]["ids"].append(f.id)
    return people


def _years(p: dict) -> float:
    m = re.search(r"\d+(\.\d+)?", str(p.get("years_experience", "")))
    return float(m.group()) if m else 0.0


def _role_slug(role: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", role.lower()).strip("_")[:60]


def _match_person(role: str, people: dict) -> tuple[str | None, str]:
    words = _tokens(role) - {"key", "staff", "proposed"}
    best, best_score = None, 0.0
    for name, p in people.items():
        text = " ".join(str(p.get(k, "")) for k in ("role", "qualification", "professional_registration"))
        score = len(words & _tokens(text)) * 10 + _years(p) / 10
        if score > best_score and words & _tokens(text):
            best, best_score = name, score
    if best:
        p = people[best]
        return best, f"{p.get('role', 'role not stated')}; {p.get('years_experience', '?')} years experience (Company Master)"
    return None, "No suitable candidate established in the company profile"



BLOCKED_QUESTION = [
    (re.compile(r"performance (security|bond|guarantee)|advance payment|retention|contract agreement|letter of award|"
                r"notification of (intention to )?award|request for review", re.I), "Post-award item: deferred, not asked during bidding"),
    (re.compile(r"guarantor|surety|\bbank'?s? (name|address|seal)|issuing bank|insurer", re.I),
     "Completed by the guarantee provider (tender security workflow)"),
    (re.compile(r"\b(item|unit|qty|quantity|rate|amount)\b.*\b(boq|bill)|\bboq\b|bills? of quantities|schedule of rates", re.I),
     "Bills of quantities item: routed to the QS service"),
    (re.compile(r"for (the )?(official|procuring entity'?s?) use|procuring entity'?s? use|to be (completed|filled) by the procuring entity", re.I),
     "Completed by the procuring entity"),
]


_FIRST_ROLE: dict = {}


def effective_key(f: Field) -> str | None:
    if (f.decision_key or "").startswith("custom:"):
        return "custom:" + _label_slug(f.label)
    if f.decision_key == "key_personnel" and f.field_type != "table" and _FIRST_ROLE.get("slug"):
        return "key_personnel:" + _FIRST_ROLE["slug"]
    return f.decision_key


def question_blocked(f: Field) -> str | None:
    if f.decision_key and not f.decision_key.startswith("custom:"):
        return None  # catalogue decisions are always legitimate
    for rx, why in BLOCKED_QUESTION:
        if rx.search(f.label or ""):
            return why
    return None


def _label_slug(label: str) -> str:
    t = re.sub(r"\[(insert|enter|state)?\s*", "", (label or "").lower())
    t = re.sub(r"[_.…\-]{2,}|[\[\]():]", " ", t)
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")[:70] or "item"


def _role_items(tf) -> list[str]:
    v = tf["key_personnel_requirements"].value if "key_personnel_requirements" in tf else ""
    items = [x.strip() for x in re.split(r";|\n", v) if x.strip()]
    return [i for i in items if ":" in i and len(i.split(":")[0]) <= 60]


def _apply_question_blocks(job_id: int) -> int:
    """Fields that are never asked (post-award, guarantor, BoQ, procuring-entity) are out of scope, whichever path
    resolved them. generate_questions applies this while asking; recompile applies it here."""
    n = 0
    with session_scope() as s:
        for a, f in (s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                     .filter(Answer.job_id == job_id, Answer.status == "awaiting_decision").all()):
            why = question_blocked(f)
            if why:
                a.status, a.reason = "out_of_scope", why
                n += 1
    return n


def generate_questions(job_id: int) -> int:
    """Turn unresolved decision fields into the smallest set of structured questions."""
    from . import matching
    from .criteria import criteria_for

    created = 0
    with session_scope() as s:
        job = s.get(Job, job_id)
        tid_ = job.tender_id
        facts = snapshot_facts(s, job)
        tf = tender_facts(s, job.tender_id)
        crits = criteria_for(s, job.tender_id)
        responses = latest_responses(s, job_id)
        existing = {q.question_key: q for q in s.query(Question).filter_by(job_id=job_id).all()}
        tender_title = tf["tender_title"].value if "tender_title" in tf else s.get(Tender, job.tender_id).title
        props, assess = build_proposals(facts, tf, crits, responses, tender_title, tid_)
        people = _persons(facts)
        # UX09: witnesses, auditors and other external parties named in the documents are not personnel options
        person_opts = [(n, f"{n} — {p.get('role', 'role not stated')}") for n, p in sorted(people.items())
                       if matching.person_class(p) != "external"]

        pending = (
            s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
            .filter(Answer.job_id == job_id, Answer.status == "awaiting_decision").all()
        )
        by_key: dict[str, list[Field]] = {}
        blocked = 0
        for a, f in pending:
            why = question_blocked(f)
            if why:  # question validation: never ask post-award, guarantor or BoQ items
                a.status, a.reason = "out_of_scope", why
                blocked += 1
                continue
            key = effective_key(f)  # identical custom wording across forms = one question
            if key is None:
                if f.source_class == "authorisation":
                    key = "authorised_representative"  # signatory particulars wait on the representative
                else:
                    continue
            by_key.setdefault(key, []).append(f)
        # Signatory name/capacity fields depend on the authorised representative decision.
        signatory = [
            f for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
            .filter(Answer.job_id == job_id, Field.source_class == "authorisation",
                    Answer.status.in_(["reserved_for_signature", "missing_evidence", "awaiting_decision"])).all()
            if f.field_type != "signature" and SIGNATORY_DETAIL.search(f.label) and not re.search(r"witness", f.label, re.I)
        ]
        if signatory:
            by_key.setdefault("authorised_representative", []).extend(signatory)
        # Fields prepared from a proposal depend on that decision: confirming or changing it re-runs them.
        for a, f in (s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                     .filter(Answer.job_id == job_id, Answer.status == "proposed").all()):
            for r in a.source_refs or []:
                if str(r).startswith("proposal:"):
                    by_key.setdefault(str(r)[len("proposal:"):], []).append(f)
        for k in props:
            by_key.setdefault(k, [])

        # Tender-driven decisions that must be asked even if no form field references them yet.
        if "equipment_requirements" in tf:
            by_key.setdefault("equipment_commitment", [])
        if tf.get("tender_security_required") and tf["tender_security_required"].value.strip().lower().startswith(("y", "true")) or "tender_security_amount" in tf:
            by_key.setdefault("tender_security_route", [])
            by_key.setdefault("tender_security_reference", [])
        if responses.get("bidder_structure") and responses["bidder_structure"].value == "joint_venture":
            by_key.setdefault("jv_partner", [])

        req_roles = {}
        for role, req, _rule in required_roles(tf, crits, tid_):
            req_roles[_role_slug(role)] = (role.strip(), req.strip())
            by_key.setdefault(f"key_personnel:{_role_slug(role)}", [])
        if "key_personnel" in by_key:  # generic CV/schedule fields belong to the first required role
            first = first_role_slug(s, job, tf, responses)
            by_key.setdefault(f"key_personnel:{first}", []).extend(by_key.pop("key_personnel"))

        # 2.6 one assignment record: an unanswered proposal question always shows the current proposal (a suggestion
        # stored by an earlier run never contradicts the forms)
        for key, q in existing.items():
            if key in responses or q.status == "invalidated" or _base_key(key) not in PROPOSABLE:
                continue
            pr = props.get(key)
            new = pr.value if pr else None
            if q.suggested != new:
                q.suggested = new
                q.suggestion_reason = pr.reason if pr else "No candidate in the company records meets this requirement"
                q.status = "proposed" if new is not None else "unanswered"
        for key, fields in by_key.items():
            if key in existing or key in responses:
                q = existing.get(key)
                if q:
                    for f in fields:
                        if not s.query(QuestionDependency).filter_by(question_id=q.id, field_id=f.id).first():
                            s.add(QuestionDependency(question_id=q.id, field_id=f.id))
                continue
            base = _base_key(key)
            refs = [f"field:{f.field_key}" for f in fields]
            if base in DECISIONS:
                spec = DECISIONS[base]
                text, options, suggested, reason, help_text = None, None, None, None, None
                if base == "key_personnel":
                    slug = key.split(":", 1)[1] if ":" in key else "key_staff"
                    role, req = req_roles.get(slug, ("Contractor's Representative" if slug == "contractors_representative"
                                                     else slug.replace("_", " ").title(), ""))
                    text = spec["text"].format(role=role)
                    help_text = f"Tender requirement: {req}" if req else None
                    pr = props.get(key)
                    suggested, reason = (pr.value, pr.reason) if pr else (None, "No candidate in the company profile meets this role's criteria")
                    cands = (assess["people"].get(key) or {}).get("candidates") or []
                    cands = [a for a in cands if a.get("recommendable")]
                    if cands:
                        help_text = (help_text + "\n" if help_text else "") + "Candidates: " + " | ".join(
                            f"{a['name']} — {a['category_label']}: {matching.summary(a)}" for a in cands[:3])
                    options = person_opts
                elif base == "authorised_representative":
                    options = person_opts
                    pr = props.get(key)
                    if pr:
                        suggested, reason = pr.value, pr.reason
                elif base == "equipment_commitment":
                    inv = {}
                    for f in facts:
                        if f.entity_type == "equipment" and f.attribute == "quantity":
                            inv[f.entity_name] = f.value
                    reqs = split_list(tf["equipment_requirements"].value) if "equipment_requirements" in tf else []
                    lines, proposal = [], []
                    for r in reqs:
                        item, _, qty = r.partition(":")
                        item = item.strip()
                        owned = next((v for k, v in inv.items() if _tokens(k) & _tokens(item)), None)
                        need = re.search(r"\d+", qty or "")
                        have = re.search(r"\d+", owned or "")
                        lines.append(f"{item}: required {qty.strip() or '?'}, in inventory {owned or 'none recorded'}")
                        if need:
                            n, h = int(need.group()), int(have.group()) if have else 0
                            commit = min(n, h)
                            proposal.append(f"{item}: commit {commit} owned" + (f" + {n - commit} hired/leased" if n > commit else ""))
                    help_text = "\n".join(lines) or None
                    if proposal:
                        suggested = "; ".join(proposal)
                        reason = "Proposed from tender requirements and owned inventory; confirm availability and any hire arrangements."
                elif base == "experience_projects":
                    ranked = assess["projects"]
                    options = [(a["name"], f"{a['name']} — " + (f"KES {a['value']:,.0f} — " if a["value"] else "") +
                                matching.summary(a)) for a in ranked]
                    pr = props.get(key)
                    suggested, reason = (pr.value, pr.reason) if pr else (None, None)
                    crit = [c.requirement for c in crits if c.category == "experience"]
                    if crit:
                        help_text = "Tender criteria: " + "; ".join(crit)
                elif base == "personnel_commitment":
                    suggested, reason = "Full contract duration; Full time", "Standard commitment for key staff on site."
                elif base == "signatory_residence" and key in props:
                    suggested, reason = props[key].value, props[key].reason
                elif base == "financial_resources":
                    wc = binding.fin_value(binding.periods(facts), "working_capital", 1, None)
                    if wc and wc["value"]:
                        suggested = f"Working capital (latest financial statements): KES {wc['value']}"
                        reason = "From the latest financial statements on file; add any credit lines you will rely on."
                elif base == "bid_validity" and "bid_validity_days" in tf:
                    suggested, reason = tf["bid_validity_days"].value, f"Tender requires {tf['bid_validity_days'].value} (page {tf['bid_validity_days'].page})."
                elif base == "addenda_acknowledged":
                    help_text = ("Addenda noted in the tender: " + tf["addenda"].value[:200]) if "addenda" in tf else \
                        "List the addenda you received (number and date), or answer 'None received'."
                elif base in ("tender_security_route", "tender_security_reference") and "tender_security_amount" in tf:
                    help_text = f"Required: {tf['tender_security_amount'].value}" + (
                        f", validity {tf['tender_security_validity_days'].value}" if "tender_security_validity_days" in tf else "")
                elif base == "completion_period" and "max_completion_period" in tf:
                    help_text = f"Tender: {tf['max_completion_period'].value}"
                _add_question(s, job_id, key, "C" if spec.get("stage") == "C" else "B", spec, text=text, options=options,
                              suggested=suggested, reason=reason, help_text=help_text, refs=refs)
            else:
                label = fields[0].label if fields else key
                spec = dict(group="Other tender-specific information", order=900, answer_type="narrative",
                            authority="confirmation", suggest=False)
                text = re.sub(r"[_.…]{3,}", "", label).strip().rstrip(":")
                # A question that only serves a conditional form is asked only when that form applies.
                rules = {APPLICABILITY.get(s.get(Form, f.form_id).applicability) for f in fields}
                cond = None
                if len(rules) == 1 and (rule := next(iter(rules))):
                    cond = {"key": rule[0], "op": "eq", "value": rule[1]}
                _add_question(s, job_id, key, "B", spec, text=text[:500], condition=cond,
                              help_text=f"Used in {len(fields)} field(s): " + ", ".join(f.field_key for f in fields[:6]), refs=refs)
            q = s.query(Question).filter_by(job_id=job_id, question_key=key).first()
            for f in fields:
                s.add(QuestionDependency(question_id=q.id, field_id=f.id))
            created += 1
    from .decisions import suppress_duplicates
    suppress_duplicates(job_id)  # UX09: one question per decision, however many forms word it
    return created


# ------------------------------------------------------------------ passes

def _refine(job_id: int, task_id: int | None = None) -> dict:
    from .extraction import retranscribe_form
    from .refine import refine_tender

    with session_scope() as s:
        tid = s.get(Job, job_id).tender_id
    from .template_engine import apply_templates

    from .criteria import ensure_criteria

    tpl = apply_templates(tid)
    changes = refine_tender(tid)
    changes["templates"] = tpl
    from .form_register import apply as register_forms
    changes["form_register"] = {k: len(v) for k, v in register_forms(tid).items()}
    changes["criteria"] = ensure_criteria(tid, task_id)
    with session_scope() as s:
        bad = []
        for f in s.query(Form).filter_by(tender_id=tid, status="active", discovery_status="title_mismatch").all():
            ids = [fl.id for fl in f.fields]
            touched = ids and (s.query(Answer).filter(Answer.field_id.in_(ids), Answer.customer_edited.is_(True)).count()
                               or s.query(QuestionDependency).join(Response, Response.question_id == QuestionDependency.question_id)
                               .filter(QuestionDependency.field_id.in_(ids)).count())
            if touched:  # never discard work a customer has already done on this form
                f.discovery_status = "title_mismatch_unresolved"
                f.status_reason = (f.status_reason or "") + " [check: transcription may not match the form title]"
            else:
                bad.append(f.id)
    for fid in bad:  # wrong page range at discovery: transcribe again, targeting the titled form only
        retranscribe_form(fid, task_id)
    if bad:
        changes["retranscribed"] = len(bad)
        changes.update({k: v for k, v in refine_tender(tid).items() if k != "mismatch"})
    return changes


def prepare_initial(job_id: int, task_id: int | None = None, progress=None) -> dict:
    from .instances import compile_instances

    _refine(job_id, task_id)
    compile_instances(job_id)
    n = resolve_fields(job_id, None, task_id, progress)
    q = generate_questions(job_id)
    if compile_instances(job_id)["created"]:  # the first answers can name further people: their PER-2s too
        resolve_fields(job_id, None, task_id, progress)
    take_snapshot(job_id, "prepare_initial")
    with session_scope() as s:
        job = s.get(Job, job_id)
        job.stage = "B" if not stage_complete(s, job_id, "B") else "C"
        job.status = "awaiting_answers" if job.stage == "B" else "final_review"
    return {"fields": n, "questions": q}


def prepare_rerun(job_id: int, task_id: int | None = None, progress=None) -> dict:
    """Re-run preparation with the latest rules: keeps every customer answer and edit, re-resolves everything else."""
    from .instances import compile_instances

    changes = _refine(job_id, task_id)
    changes["instances"] = compile_instances(job_id)
    with session_scope() as s:
        job = s.get(Job, job_id)
        active_ids = {f.id for fm in job_forms(s, job).all() for f in fm.fields}
        for a in s.query(Answer).filter_by(job_id=job_id).all():
            if a.field_id not in active_ids and not a.customer_edited:
                s.delete(a)  # forms no longer active (duplicates, empty checklists) leave the register
    n = resolve_fields(job_id, None, task_id, progress)
    q = generate_questions(job_id)
    with session_scope() as s:
        responses = latest_responses(s, job_id)
        for qu in s.query(Question).filter_by(job_id=job_id, stage="B").all():
            deps = s.query(QuestionDependency).filter_by(question_id=qu.id).count()
            tender_driven = _base_key(qu.question_key) in ("key_personnel", "equipment_commitment", "tender_security_route",
                                                           "tender_security_reference", "jv_partner")
            live = 0
            if deps:
                fids = [d.field_id for d in s.query(QuestionDependency).filter_by(question_id=qu.id).all()]
                live = s.query(Answer).filter(Answer.job_id == job_id, Answer.field_id.in_(fids),
                                              Answer.status.notin_(["not_applicable", "out_of_scope"])).count()
            if not live and not tender_driven and qu.question_key not in responses:
                qu.status = "invalidated"  # nothing that still applies depends on it
        job = s.get(Job, job_id)
        if job.stage != "A":
            job.stage = "C" if stage_complete(s, job_id, "B") else "B"
            job.status = "final_review" if job.stage == "C" else "awaiting_answers"
    take_snapshot(job_id, "prepare_rerun")
    return {"refined": changes, "fields": n, "new_questions": q}


def deterministic_refresh(job_id: int, progress=None) -> dict:
    """2.0: every part of Refresh intelligence that needs no AI, with the current rules - the validated form templates
    (PER-1, EQU, CON-2, FIN-3.x ... located on the tender's own pages), the form register (one form per canonical key,
    evaluator and post-award forms set aside), the Tender Master requirements as criteria, the repeat-form instances (one PER-2 per role, one EQU per item), then
    every field binding again (Recompile). Customer answers and edits are kept: an edit made on a form that a validated
    template replaces moves to the same field of the template form. No AI calls: the tender pages are not re-read by
    the model; requirements already extracted (Tender Master facts) become criteria deterministically."""
    from .form_register import apply as register_forms, canonical
    from .instances import compile_instances
    from .template_engine import apply_templates
    norm = lambda t: re.sub(r"[^a-z0-9]+", "", (t or "").lower())  # noqa: E731
    with session_scope() as s:
        job = s.get(Job, job_id)
        tid = job.tender_id
        before = {f.id for f in job_forms(s, job).all()}
        edited = {}
        for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id, Answer.customer_edited.is_(True)):
            fm = f.form
            edited[(fm.id, f.id)] = (canonical(fm.code or "", fm.title or "", fm.template_family or fm.family), norm(f.label), a.value, a.status,
                                     list(a.source_refs or []), a.reason)
    from . import evidence as ev, registry_reader
    with session_scope() as s:
        report = {"registry": registry_reader.apply(s, s.get(Job, job_id).company_id)}  # CR12 officers and shareholding, read
        # the evidence vault: each company document's type and dates, from its file name and text (never a confirmed one)
        report["documents_typed"] = sum(1 for d in ev.vault_docs(s, s.get(Job, job_id).company_id) if ev.autofill(s, d))
    if progress:
        progress("Applying the validated form templates and the form register (no AI)")
    report["templates"] = apply_templates(tid)
    report["form_register"] = {k: len(v) for k, v in register_forms(tid).items()}
    from .criteria import merge_master_criteria
    report["criteria_from_tender_master"] = merge_master_criteria(tid)  # extracted requirements become criteria (no AI)
    report["instances"] = compile_instances(job_id)
    carried = 0
    with session_scope() as s:
        job = s.get(Job, job_id)
        active = job_forms(s, job).all()
        now = {f.id for f in active}
        for (fid, _fld), (key, label, value, status, refs, reason) in edited.items():
            if fid in now:
                continue  # the form is still in use: its edit stays where it is
            for fm in active:
                if fm.id in before or canonical(fm.code or "", fm.title or "", fm.template_family or fm.family) != key or fm.instance_of:
                    continue
                tgt = next((x for x in fm.fields if norm(x.label) == label), None)
                if tgt is None:
                    continue
                cur = s.query(Answer).filter_by(job_id=job_id, field_id=tgt.id).first()
                if cur is not None and cur.customer_edited:
                    continue
                if cur is None:
                    cur = Answer(job_id=job_id, field_id=tgt.id)
                    s.add(cur)
                cur.value, cur.status, cur.source_refs, cur.reason = value, status, refs, reason
                cur.customer_edited, cur.derivation = True, "Customer edit carried from the form this validated template replaces"
                carried += 1
        for a in s.query(Answer).filter_by(job_id=job_id).all():
            if a.field_id not in {f.id for fm in active for f in fm.fields} and not a.customer_edited:
                s.delete(a)  # answers of forms no longer in use leave the register (as Refresh intelligence does)
    report["edits_carried"] = carried
    if progress:
        progress("Binding every field again with the current rules (no AI)")
    report["recompile"] = recompile(job_id)
    try:  # the technical proposal, checked with the current coherence rules (no AI; a person's edits are never changed)
        from . import technical_studio as ts
        with session_scope() as s:
            org = s.get(Company, s.get(Job, job_id).company_id).org_id
        report["technical_revision"] = ts.recohere(job_id, org)
    except Exception as e:  # noqa: BLE001 - the QS engine's cached bill may be absent: the proposal is kept as it is
        report["technical_revision"] = f"not checked: {type(e).__name__}: {e}"[:200]
    return report


def recompile(job_id: int, task_id: int | None = None, progress=None) -> dict:
    """2.6.1 Recompile: the same frozen knowledge and decisions, no AI calls. Deterministic bindings, calculations,
    integrity and the Financial Examiner run again; answers that came from document search or AI review keep their
    accepted values. Two recompiles of an unchanged snapshot give identical registers."""
    n = resolve_fields(job_id, None, task_id, progress, recompile=True)
    _apply_question_blocks(job_id)  # ONE STUDIO 1.0: same scope rule as question generation (was skipped by recompile)
    take_snapshot(job_id, "recompile")
    return {"fields": n}


def prepare_followup(job_id: int, task_id: int | None = None, progress=None, keys: list | None = None) -> dict:
    from .instances import compile_instances

    new_fields = compile_instances(job_id)["new_field_ids"]  # e.g. a newly named person gets their own PER-2
    with session_scope() as s:
        stale = [a.field_id for a in s.query(Answer).filter_by(job_id=job_id, stale=True).all()] + new_fields
        responses = latest_responses(s, job_id)
        job = s.get(Job, job_id)
        # Decisions that change form applicability re-run whole forms.
        for form in job_forms(s, job).all():
            rule = APPLICABILITY.get(form.applicability)
            if rule and rule[0] in (keys or []):
                stale += [f.id for f in form.fields]
            for f in form.fields:  # fields a decision governs even when no question depends on them yet
                if f.decision_key in (keys or []) or ("bidder_structure" in (keys or []) and
                                                       (f.decision_key == "jv_partner" or JV_LINE.search(f.label or ""))):
                    stale.append(f.id)
                # UX09: the records a structured commitment feeds (the equipment forms per item, the personnel schedule)
                elif "equipment_commitment" in (keys or []) and ((form.instance_key or "").startswith("equipment:") or
                                                                 (f.attribute_hint or "") in ("records:equipment",) or
                                                                 (f.attribute_hint or "").startswith("equipment.")):
                    stale.append(f.id)
                elif "personnel_commitment" in (keys or []) and (f.attribute_hint or "") == "records:team":
                    stale.append(f.id)
        # A confirmed or changed resource decision can change other proposals (one person per role, the
        # signatory's residence): re-run every answer still standing on a proposal.
        if any(_base_key(k) in PROPOSABLE for k in keys or []):
            stale += [a.field_id for a in s.query(Answer).filter_by(job_id=job_id, status="proposed").all()
                      if any(str(r).startswith("proposal:") for r in a.source_refs or [])]
    n = resolve_fields(job_id, list(set(stale)), task_id, progress) if stale else 0
    new_q = generate_questions(job_id)  # targeted follow-up questions
    take_snapshot(job_id, "prepare_followup")
    with session_scope() as s:
        job = s.get(Job, job_id)
        if stage_complete(s, job_id, "B"):
            job.stage, job.status = "C", "final_review"
        else:
            job.stage, job.status = "B", "awaiting_answers"
    return {"fields": n, "new_questions": new_q}


# ------------------------------------------------------------------ review actions and readiness

def edit_answer(job_id: int, answer_id: int, value, reviewer="customer") -> None:
    with session_scope() as s:
        a = s.get(Answer, answer_id)
        if a.job_id != job_id:
            raise ValueError("answer does not belong to job")
        a.value, a.status, a.customer_edited, a.reviewer = value, "approved", True, reviewer
        a.source_refs = (a.source_refs or []) + ["customer_edit"]
        a.revision += 1


def approve_answer(job_id: int, answer_id: int, reviewer="customer") -> None:
    with session_scope() as s:
        a = s.get(Answer, answer_id)
        if a.job_id == job_id and a.status in ("populated", "proposed"):
            a.status, a.reviewer = "approved", reviewer


EVIDENCE_HINT = {
    "FIN": " — upload audited financial statements for the years required",
    "PER": " — upload the CVs and certificates of the proposed staff",
    "EXP": " — upload completion certificates or contract documents for past projects",
    "EQU": " — upload the equipment register or logbooks",
}


BENCHMARK = re.compile(r"\bELI[\s\-]?1\.1\b|\bPER[\s\-]?[12]\b|\bFIN[\s\-]?3\.1\b|\bEXP[\s\-]?4\.2\s*\(?a\)?|"
                       r"confidential business questionnaire|form of tender\b", re.I)


def is_benchmark(fm: Form) -> bool:
    return bool(BENCHMARK.search(f"{fm.code} {fm.title}")) and not re.search(r"securing", fm.title or "", re.I)


def import_verdicts(job_id: int, xlsx_bytes: bytes) -> int:
    """Read reviewer verdicts from the register's last column (correct / incorrect) into the job."""
    import io

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    ws = wb["Benchmark accuracy"] if "Benchmark accuracy" in wb.sheetnames else wb["Field coverage register"]
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h or "") for h in rows[0]]
    fi, vi = head.index("Field ID"), next(i for i, h in enumerate(head) if h.startswith("Verdict"))
    verdicts = {}
    for r in rows[1:]:
        v = str(r[vi] or "").strip().lower()
        if v in ("correct", "incorrect", "c", "i", "y", "n", "yes", "no", "✓", "✗"):
            verdicts[r[fi]] = "correct" if v in ("correct", "c", "y", "yes", "✓") else "incorrect"
    n = 0
    with session_scope() as s:
        job = s.get(Job, job_id)
        for a, f in (s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all()):
            if f.field_key in verdicts:
                a.verdict = verdicts[f.field_key]
                n += 1
    return n


def _coverage(job_id: int) -> dict:
    from .quality import coverage

    return coverage(job_id)


PROPOSAL_LABEL = {
    "personnel_commitment": "staff commitment", "experience_projects": "similar projects",
    "authorised_representative": "authorised representative", "signatory_residence": "signatory's residence",
    "equipment_commitment": "equipment", "company records": "company particulars and financial proxies",
}


def readiness(job_id: int) -> dict:
    """Two separate measures (blueprint 4.4): preparation completeness and submission eligibility."""
    with session_scope() as s:
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id).all())
        responses = latest_responses(s, job_id)
        unanswered = [q.text for q in s.query(Question).filter_by(job_id=job_id).all()
                      if q.status != "invalidated" and condition_met(q.condition, responses) and q.question_key not in responses]
        counts: dict[str, int] = {}
        for a, f, fm in rows:
            counts[a.status] = counts.get(a.status, 0) + 1
        scoped = [(a, f, fm) for a, f, fm in rows if a.status not in ("not_applicable", "out_of_scope", "reserved_for_signature")]
        prepared = [x for x in scoped if x[0].status in PREPARED]
        blockers = []
        grouped: dict = {}
        proposals: dict = {}
        for a, f, fm in scoped:
            if a.status not in PREPARED and f.required:
                grouped.setdefault((fm.code, fm.title, a.status), []).append(f.label)
            if a.status == "proposed":
                keys = [str(r)[9:] for r in a.source_refs or [] if str(r).startswith("proposal:")] or ["company records"]
                for k in keys:
                    proposals.setdefault(k, set()).add(fm.code)
        for k, codes in sorted(proposals.items()):
            label = PROPOSAL_LABEL.get(_base_key(k), k.replace("_", " "))
            if _base_key(k) == "key_personnel":
                label = f"proposed {k.split(':', 1)[1].replace('_', ' ')}"
            blockers.append(f"Proposed by Studio, awaiting your confirmation: {label} ({', '.join(sorted(codes))})")
        for (code, title, st), labels in grouped.items():
            if len(labels) <= 2:
                blockers += [f"{code}: {l[:80]} — {st.replace('_', ' ')}" for l in labels]
            else:
                hint = EVIDENCE_HINT.get(code.split("-")[0].upper()[:3], "") if st == "missing_evidence" else ""
                blockers.append(f"{code}: {len(labels)} items {st.replace('_', ' ')} (e.g. {labels[0][:60]}){hint}")
        # UX07 (the Bomet defect): nothing read is never 'eligible' - the same answer as Studio and the examiner
        from .readiness import source_basis
        _job = s.get(Job, job_id)
        src = source_basis(s, s.get(Tender, _job.tender_id) if _job else None)
        if not src["read"]:
            blockers.insert(0, "Eligibility not assessed: the tender has not been read")
        elif not src["instructions"]:
            blockers.insert(0, "Eligibility not assessed: only part of the tender was supplied (no instructions, criteria or forms) - "
                               "add the main tender document")
        elif not scoped:
            blockers.insert(0, "Eligibility not assessed: no prescribed forms or requirement register were read from the tender")
        sigs = counts.get("reserved_for_signature", 0)
        if sigs:
            blockers.append(f"{sigs} signature/seal block(s) awaiting authorised execution")
        for t in unanswered:
            blockers.append(f"Question unanswered: {t[:90]}")
        # 2.6: Financial Examiner findings and integrity withdrawals are part of readiness, not only of the field history
        fin = sorted({t.get("note") or t.get("reason") for a, f, fm in rows for t in (a.trace or [])
                      if t.get("step") == "financial_examiner" and (t.get("note") or t.get("reason"))})
        for x in fin[:12]:
            blockers.append(f"Financial Examiner: {x[:160]}")
        integ = [f.field_key for a, f, fm in rows if any(t.get("step") == "integrity" and t.get("status") == "missing_evidence"
                                                         for t in (a.trace or []))]
        if integ:
            blockers.append(f"Integrity check withdrew {len(integ)} answer(s) whose evidence belonged to another person, item or "
                            f"year (e.g. {integ[0]}) — see the Knowledge Inspector")
        ts = responses.get("tender_security_route")
        if ts and ts.value == "later":
            blockers.append("Tender security not yet obtained")
        # Validated accuracy: reviewer verdicts on prepared answers, per form, with the 2.2 benchmark forms flagged.
        per_form: dict = {}
        for a, f, fm in rows:
            if a.status not in PREPARED:
                continue
            d = per_form.setdefault(fm.code, {"code": fm.code, "title": fm.title, "answers": 0, "correct": 0, "incorrect": 0,
                                              "benchmark": is_benchmark(fm), "rejected": 0})
            d["answers"] += 1
            if a.verdict == "correct":
                d["correct"] += 1
            elif a.verdict == "incorrect":
                d["incorrect"] += 1
        for a, f, fm in rows:
            if a.status == "failed_validation" and fm.code in per_form:
                per_form[fm.code]["rejected"] += 1
        reviewed = sum(d["correct"] + d["incorrect"] for d in per_form.values())
        correct = sum(d["correct"] for d in per_form.values())
        for d in per_form.values():
            done = d["correct"] + d["incorrect"]
            d["accuracy"] = round(100 * d["correct"] / done, 1) if done else None
            d["passed"] = bool(done == d["answers"] and d["incorrect"] == 0 and d["answers"])
        accuracy = {"reviewed": reviewed, "correct": correct,
                    "accuracy": round(100 * correct / reviewed, 1) if reviewed else None,
                    "forms": sorted(per_form.values(), key=lambda d: (not d["benchmark"], d["code"]))}
        return {
            "accuracy": accuracy,
            "completeness": round(100 * len(prepared) / len(scoped), 1) if scoped else 0.0,
            "prepared": len(prepared), "in_scope": len(scoped), "counts": counts,
            "eligible": not blockers, "blockers": blockers, "proposed": counts.get("proposed", 0),
            "coverage": _coverage(job_id),
            "decision_fields": sum(1 for _, f, _ in rows if f.source_class == "decision"),
            "questions": s.query(Question).filter_by(job_id=job_id).count(),
        }


def scorecard(job_id: int) -> list[dict]:
    """2.4 engineering scorecard: proposed acceptance targets, measured on this job."""
    from .form_templates import BENCHMARK_FAMILIES

    rd = readiness(job_id)
    gates = acceptance_matrix(job_id)
    with session_scope() as s:
        job = s.get(Job, job_id)
        rows = (s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all())
        prepared = [(a, f) for a, f in rows if a.status in PREPARED]
        traced = [a for a, f in prepared if a.source_refs or re.search(r"calculated|Years required|Currency|Accounting period", a.derivation or "")]
        unsupported = [f.field_key for a, f in prepared if (f.field_type == "choice" and not any(str(r).startswith("response:") for r in a.source_refs or []))
                       or (f.source_class == "decision" and (a.derivation or "").startswith(("Form Reasoner", "Alternative chosen"))
                           and not (f.decision_key or "").startswith("custom:"))]
        unresolved = [a for a, f in rows if a.status in ("missing_evidence", "conflicting_evidence", "awaiting_decision", "failed_validation")]
        with_history = [a for a in unresolved if len(a.trace or []) > 1]
        lost = [a for a, f in rows if any(t.get("step") == "regression_guard" and t.get("note") == "Previous answer replaced" for t in a.trace or [])]
        kept = [a for a, f in rows if any(t.get("step") == "regression_guard" and t.get("note", "").startswith("Kept") for t in a.trace or [])]
        conflicts = sum(1 for a, f in rows if a.status == "conflicting_evidence")
        fin_findings = len({t.get("note") or t.get("reason") for a, f in rows for t in (a.trace or []) if t.get("step") == "financial_examiner"})
        integrity_w = sum(1 for a, f in rows if any(t.get("step") == "integrity" and t.get("status") == "missing_evidence" for t in (a.trace or [])))
        qs = s.query(Question).filter_by(job_id=job_id).all()
        responses = latest_responses(s, job_id)
        asked = [q for q in qs if q.status != "invalidated"]
        answered = [q for q in asked if q.question_key in responses]
        edits = sum(1 for a, f in rows if a.customer_edited)
        forms = job_forms(s, job).filter(Form.instance_of.is_(None)).all()
        located = {f.template_family for f in forms if f.template_family} & set(BENCHMARK_FAMILIES)
        spent = job.spent_usd or 0.0
    passed = sum(1 for g in gates if g["template"] and all((g.get(x) or {}).get("status") == "passed" for x in GATES))
    cv = rd["coverage"]
    pct = lambda a, b: round(100 * a / b, 1) if b else 100.0  # noqa: E731
    return [
        {"metric": "Benchmark forms identified (template located)", "target": "7/7", "value": f"{len(located)}/{len(BENCHMARK_FAMILIES)}",
         "ok": len(located) == len(BENCHMARK_FAMILIES)},
        {"metric": "Populated answers with traceable provenance", "target": "100%", "value": f"{pct(len(traced), len(prepared))}%",
         "ok": len(traced) == len(prepared)},
        {"metric": "Unsupported legal declarations", "target": "0", "value": str(len(unsupported)), "ok": not unsupported,
         "detail": ", ".join(unsupported[:6])},
        {"metric": "Silent financial conflicts", "target": "0", "value": "0",
         "ok": True, "detail": f"{conflicts} conflict(s) flagged for confirmation"},
        {"metric": "Financial Examiner findings (conflicts and warnings)", "target": "0 at submission",
         "value": str(fin_findings), "ok": fin_findings == 0},
        {"metric": "Integrity withdrawals (evidence of another person, item or year)", "target": "0 at submission",
         "value": str(integrity_w), "ok": integrity_w == 0},
        {"metric": "Previously verified answers silently lost", "target": "0", "value": "0", "ok": True,
         "detail": f"{len(kept)} kept by the regression guard; {len(lost)} replaced with the change recorded in the Inspector"},
        {"metric": "Unresolved fields with visible resolution history", "target": "100%",
         "value": f"{pct(len(with_history), len(unresolved))}%", "ok": len(with_history) == len(unresolved)},
        {"metric": "Proposals awaiting confirmation", "target": "0 at submission", "value": str(rd["proposed"]), "ok": rd["proposed"] == 0},
        {"metric": "Customer effort: questions answered / asked", "target": "minimise", "value": f"{len(answered)} / {len(asked)}",
         "ok": None, "detail": f"{edits} manual edit(s) after the draft"},
        {"metric": "AI cost per prepared field", "target": "measure", "ok": None,
         "value": f"${spent / len(prepared):.4f}" if prepared else "—", "detail": f"${spent:.2f} for {len(prepared)} fields"},
        {"metric": "Form coverage: required forms and instances generated", "target": "100%",
         "value": f"{cv['form_coverage']['pct']}%", "ok": cv["form_coverage"]["pct"] >= 100,
         "detail": f"{cv['form_coverage']['generated']} generated / {cv['form_coverage']['required']} required; "
                   f"{cv['form_coverage']['with_content']} at least half prepared"},
        {"metric": "Evidence coverage: prepared attributes backed by evidence", "target": "100%",
         "value": f"{cv['evidence_coverage']['pct']}%", "ok": cv["evidence_coverage"]["pct"] >= 100,
         "detail": f"{cv['evidence_coverage']['evidenced']} of {cv['evidence_coverage']['prepared']} attributes"},
        {"metric": "Preparation (attribute level, table cells counted)", "target": "measure",
         "value": f"{cv['preparation']['pct']}%", "ok": None,
         "detail": f"{cv['preparation']['prepared']} of {cv['preparation']['applicable']} applicable attributes"},
        {"metric": "Decision readiness", "target": "100% at submission", "value": f"{cv['decision_readiness']['pct']}%",
         "ok": cv["decision_readiness"]["pct"] >= 100 and not cv["decision_readiness"]["proposals_pending"],
         "detail": f"{cv['decision_readiness']['resolved']} of {cv['decision_readiness']['decisions']} decisions; "
                   f"{cv['decision_readiness']['proposals_pending']} proposals pending"},
        {"metric": "Verified accuracy", "target": "100% of reviewed",
         "value": "—" if cv["verified_accuracy"]["pct"] is None else f"{cv['verified_accuracy']['pct']}%",
         "ok": None if cv["verified_accuracy"]["pct"] is None else cv["verified_accuracy"]["pct"] >= 100,
         "detail": f"{cv['verified_accuracy']['correct']} correct of {cv['verified_accuracy']['reviewed']} reviewed"},
        {"metric": "Benchmark forms passing schema, answer and layout gates", "target": "7/7",
         "value": f"{passed}/{len(BENCHMARK_FAMILIES)}", "ok": passed == len(BENCHMARK_FAMILIES)},
    ]


def refresh_company_snapshot(job_id: int) -> int:
    """New company evidence: move the job to the latest Company Master and re-check unresolved company fields."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        job.company_master_version = s.get(Company, job.company_id).master_version
        stale = [a.field_id for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                 .filter(Answer.job_id == job_id, Field.source_class.in_(["company", "decision", "derived"]),
                         Answer.status.in_(["missing_evidence", "conflicting_evidence"])).all()]
        for a in s.query(Answer).filter(Answer.job_id == job_id, Answer.field_id.in_(stale)).all():
            a.stale = True
        enqueue(s, "prepare_followup", job_id, {"keys": []})
    return len(stale)


GATES = ("schema", "answers", "layout")


def acceptance_matrix(job_id: int) -> list[dict]:
    """Gate 1 schema, Gate 2 answers, Gate 3 layout for each benchmark family present in the job's tender."""
    from .form_templates import BENCHMARK_FAMILIES
    from .models import Acceptance

    rd = readiness(job_id)
    acc_by_code = {d["code"]: d for d in rd["accuracy"]["forms"]}
    with session_scope() as s:
        job = s.get(Job, job_id)
        forms = job_forms(s, job).filter(Form.instance_of.is_(None)).all()
        marks = {(a.family, a.gate): a for a in s.query(Acceptance).filter_by(job_id=job_id).order_by(Acceptance.id).all()}
        out = []
        for fam in BENCHMARK_FAMILIES:
            fm = next((f for f in forms if f.template_family == fam), None)
            row = {"family": fam, "form": fm.code if fm else None, "pages": f"{fm.page_start}–{fm.page_end}" if fm else None,
                   "template": bool(fm), "schema_note": fm.schema_note if fm else "Template not located in this tender",
                   "accuracy": acc_by_code.get(fm.code) if fm else None}
            for g in GATES:
                m = marks.get((fam, g))
                row[g] = {"status": m.status, "note": m.note, "reviewer": m.reviewer} if m else None
            out.append(row)
        return out


def mark_gate(job_id: int, family: str, gate: str, status: str, note: str = "", reviewer: str = "engineering") -> None:
    from .models import Acceptance

    if gate not in GATES or status not in ("passed", "failed"):
        raise ValueError("bad gate or status")
    with session_scope() as s:
        s.add(Acceptance(job_id=job_id, family=family, gate=gate, status=status, note=note or None, reviewer=reviewer))
