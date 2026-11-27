"""Form Agent (2.2): Reasoner, entity binding and Examiner.

Form Analyst  = transcription + refinement (extraction.py, refine.py)
Form Reasoner = entity binding (deterministic) + one form-level review per form (this module)
Form Examiner = deterministic validation that can reject any answer before it reaches a document (this module)
Form Renderer = exports.py

An AI-generated answer is a proposal; an examined answer is a form response.
"""
import re
from datetime import datetime

from . import llm

PROMPT_VERSION = "2.2"

# ------------------------------------------------------------------ entity binding

# label pattern -> person attributes to read (first available wins)
PERSON_BINDINGS = [
    (re.compile(r"e-?mail", re.I), ["email", "e_mail", "email_address"]),
    (re.compile(r"telephone|phone|mobile|\btel\b|cell", re.I), ["telephone", "phone", "mobile", "phone_number"]),
    (re.compile(r"\bfax\b", re.I), ["fax"]),
    (re.compile(r"date of birth|\bd\.?o\.?b\b|born", re.I), ["date_of_birth", "dob", "birth_date"]),
    (re.compile(r"nationality|citizenship", re.I), ["nationality", "citizenship"]),
    (re.compile(r"\bid\b|identity|passport", re.I), ["id_number", "passport_number", "national_id"]),
    (re.compile(r"address", re.I), ["address", "postal_address", "physical_address"]),
    (re.compile(r"professional (qualification|registration)|registration", re.I), ["professional_registration", "registration"]),
    (re.compile(r"academic|education|qualification", re.I), ["qualification", "academic_qualification", "education"]),
    (re.compile(r"years? of experience|experience \(years\)|total experience", re.I), ["years_experience"]),
    (re.compile(r"language", re.I), ["languages", "language_proficiency"]),
    (re.compile(r"job title|current position|designation", re.I), ["role", "job_title", "designation"]),
]


def bind_person_attribute(label: str, person_facts: list) -> tuple[str, list[int]] | None:
    """Resolve one attribute of a selected person record, deterministically, with the fact id."""
    for rx, attrs in PERSON_BINDINGS:
        if rx.search(label or ""):
            for a in attrs:
                hit = next((f for f in person_facts if f.attribute == a and (f.value or "").strip()), None)
                if hit:
                    return hit.value, [hit.id]
            return None
    return None


# ------------------------------------------------------------------ examiner

EMAIL = re.compile(r"^[\w.+'-]+@[\w-]+(\.[\w-]+)+$")
PHONE_OK = re.compile(r"^[+()\d\s./,;|\-ext]+$|^[+()\d\s./,;|\-]+(\s+or\s+[+()\d\s./,;|\-]+)+$", re.I)
MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"


def _looks_like_date(v: str) -> bool:
    if re.fullmatch(r"\s*(19|20)\d{2}\s*", v) or re.search(r"ongoing|on-going|in progress|to date|present|current", v, re.I):
        return True
    return bool(re.search(r"\d{1,4}[/\-.]\d{1,2}[/\-.]\d{1,4}|\d{4}-\d{2}-\d{2}", v) or
                (re.search(MONTHS, v, re.I) and re.search(r"\d", v)))


def _num(v: str):
    m = re.search(r"-?\d[\d,]*(\.\d+)?", v or "")
    return float(m.group().replace(",", "")) if m else None


NOT_AN_ANSWER = re.compile(r"\bnot (found|provided|stated|available|specified|given|mentioned)\b|\bno (information|evidence|record)s?\b|"
                           r"\bunable to\b|\bcannot be (determined|established)\b|\bwhile not\b", re.I)


def examine_value(label: str, value: str, *, person_names: set[str] = frozenset(), multi_tender_key=False) -> str | None:
    if len(value or "") > 25 and NOT_AN_ANSWER.search(value or ""):
        return "The answer is a note that the information was not found, not an answer"
    """Return a rejection reason, or None if the value passes. Purely deterministic."""
    v = (value or "").strip()
    lab = label or ""
    if not v:
        return None
    if v in ("None", "N/A", "Not applicable", "NIL", "Nil"):
        return None
    low = v.lower()
    if person_names and low in {n.lower() for n in person_names}:
        asks_other = re.search(r"address|tel|phone|mail|fax|birth|\bdate\b|nationality|citizenship|qualification|"
                               r"position|title|designation|language|experience|registration|\bid\b|education", lab, re.I)
        asks_person = re.search(r"\bnames?\b|candidate|proposed|nominee|representative|signatory|person|director|partner|shareholder|owner|^\s*I\s*,", lab, re.I)
        if asks_other or not asks_person:
            return "A person's name was placed in a field that asks for something else"
    if re.search(r"e-?mail", lab, re.I) and not re.search(r"address|telephone|phone|\bnames?\b", lab, re.I):
        # composite 'Name and email' fields: a supported name is kept even when the e-mail is not on file (2.5)
        emails = re.findall(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+", v)
        if not emails:
            return "Not a valid e-mail address"
    if re.search(r"telephone|phone|mobile|\btel\b|\bfax\b", lab, re.I) and not re.search(r"e-?mail|address", lab, re.I):
        if len(re.sub(r"\D", "", v)) < 7 or not PHONE_OK.match(v.replace("/", " ")):
            return "Not a valid telephone number"
    if re.search(r"date of birth|\bdate\b", lab, re.I) and not re.search(r"name|place|address|validity|period|duration", lab, re.I):
        if not _looks_like_date(v):
            return "Not a valid date"
    if re.search(r"%|percent", lab, re.I):
        n = _num(v)
        if n is None or not 0 <= n <= 100:
            return "Percentage must be between 0 and 100"
    if re.search(r"\b(year of (incorporation|registration|establishment|completion))\b", lab, re.I):
        n = _num(v)
        if n is None or not 1900 <= n <= datetime.now().year + 1:
            return "Not a valid year"
    if re.search(r"amount|turnover|revenue|capital|contract value|\bvalue\b|price|\bsum\b|\bkes\b|ksh", lab, re.I) and \
            not re.search(r"words|currency|type|description|name|source", lab, re.I):
        if _num(v) is None and not re.match(r"\s*(not applicable|n/?a\b|none\b|nil\b)", v, re.I):
            return "An amount must contain a number"
    if multi_tender_key and " — " not in v:
        return "Both the tender number and the title are required"
    return None


def examine_cells(columns: list[str], rows: list[dict], person_names) -> list[str]:
    """Validate each cell independently; an invalid cell is blanked in place, the rest of the table stands."""
    problems = []
    for i, r in enumerate(rows or []):
        for c in columns or []:
            why = examine_value(c, str(r.get(c, "") or ""), person_names=person_names)
            if why:
                problems.append(f"Row {i + 1}, '{c}': {why} (proposed: {str(r.get(c))[:40]})")
                r[c] = ""
    return problems


def _statement_key(label: str) -> frozenset:
    t = re.sub(r"^\s*(\(?[a-z]\)|\d+[.)])\s*", "", (label or "").lower())
    t = re.sub(r"\b(no|not|none|nil|there (is|are))\b", " ", t)
    return frozenset(w for w in re.findall(r"[a-z]{3,}", t))


def exclusive_conflicts(items: list[tuple[int, str, str]]) -> set[int]:
    """Pairs of opposite statements ('No pending litigation' / 'Pending litigation') answered identically."""
    bad = set()
    for i, (fa, la, va) in enumerate(items):
        for fb, lb, vb in items[i + 1:]:
            neg_a = bool(re.search(r"^\s*(\(?[a-z]\)\s*)?(no|not|none|nil)\b", la, re.I))
            neg_b = bool(re.search(r"^\s*(\(?[a-z]\)\s*)?(no|not|none|nil)\b", lb, re.I))
            if neg_a == neg_b:
                continue
            ka, kb = _statement_key(la), _statement_key(lb)
            if ka and kb and len(ka & kb) / len(ka | kb) >= 0.6 and va.strip().lower() == vb.strip().lower():
                bad |= {fa, fb}
    return bad


# ------------------------------------------------------------------ form-level reasoning

REASON_SYSTEM = """You are the Form Reasoner. You review ONE tender form as a whole after its fields have been
pre-filled, and correct the answers so the completed form is coherent and truthful.
You receive: the form's verbatim text, every field with its current proposed answer and status, the bidder's
confirmed decisions, and the full records (facts with ids) of the company and any selected people.
For each field you may:
- keep: the answer is right
- set: give a better value, citing fact ids (F12) or decision keys; only from the supplied records and decisions
- clear: the answer is wrong (e.g. a name in an address field) and the records do not hold the right value
- not_applicable: the field does not apply to this bidder given the form's own logic (e.g. JV-only lines for a
  sole bidder, sole-proprietor parts for a limited company, lines for more years than the tender requires)
- select: for alternative statements where the bidder must choose ONE (e.g. "(a) independent determination" vs
  "(b) has communicated with competitors"; "No pending litigation" vs "Pending litigation"), set value "Selected"
  on the statement that matches the decisions and not_applicable on the others. Never mark two alternatives the same.
  Only select when a DECISION explicitly covers that declaration; list that decision key in sources.
Rules: never invent facts, never sign, never answer a declaration the bidder has not confirmed, never fill a field
that asks for something different from the value's meaning. Each field must ask for exactly what its value is."""

REASON_SCHEMA = {
    "type": "object",
    "properties": {"fields": {"type": "array", "items": {"type": "object", "properties": {
        "key": {"type": "string"},
        "action": {"type": "string", "enum": ["keep", "set", "clear", "not_applicable", "select"]},
        "value": {"type": ["string", "null"]},
        "sources": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"}}}}},
}


def _mock_reason(user: str) -> dict:
    """Test double: clears names in non-name fields and resolves 'No X' / 'X' alternative pairs."""
    out = []
    names = set(re.findall(r"SELECTED PERSON: (.+)", user))
    fields = re.findall(r"- key=(\S+) \| label=(.+?) \| status=(\w+) \| value=(.*)", user)
    decisions = dict(re.findall(r"DECISION (\S+) = (.+)", user))
    for key, label, status, value in fields:
        value = value.strip()
        if value in names and not re.search(r"\bname\b|proposed", label, re.I):
            out.append(dict(key=key, action="clear", value=None, sources=[], reason="name in a non-name field"))
        elif re.search(r"litigation", label, re.I) and "litigation" in decisions:
            no_lit = decisions["litigation"].strip().lower() in ("no", "none")
            neg = bool(re.match(r"\s*no\b", label, re.I))
            if neg == no_lit:
                out.append(dict(key=key, action="select", value="Selected", sources=["litigation"], reason="matches declaration"))
            else:
                out.append(dict(key=key, action="not_applicable", value=None, sources=[], reason="alternative not chosen"))
        else:
            out.append(dict(key=key, action="keep", value=None, sources=[], reason=""))
    return {"fields": out}


PERSON_KEYS = {"authorised_representative", "key_personnel"}


def reason_form(job, form, fields, current: dict, records_text: str, decisions_text: str, person_names: set[str],
                task_id, person_fact_ids: set[str] | None = None) -> dict[int, dict]:
    """One Level 3 review per form. Returns updates for the fields it changes."""
    text = "\n".join(b.get("text", "") for b in (form.blocks or []) if b.get("type") == "text")[:6000]
    listing = []
    for f in fields:
        a = current.get(f.id, {})
        v = a.get("value")
        if isinstance(v, list):
            v = f"[table with {len(v)} rows]"
        listing.append(f"- key={f.field_key.split('/')[-1]} | label={f.label[:160]} | status={a.get('status')} | value={v or ''}")
    user = (f"FORM {form.code}: {form.title}\n\nFORM TEXT:\n{text}\n\nFIELDS:\n" + "\n".join(listing)
            + f"\n\n{decisions_text}\n" + "".join(f"SELECTED PERSON: {n}\n" for n in sorted(person_names))
            + f"\nRECORDS:\n{records_text}")
    out = llm.call(name="form_reasoner", version=PROMPT_VERSION, system=REASON_SYSTEM, user=user, schema=REASON_SCHEMA,
                   level=3, mock=_mock_reason, job_id=job.id, task_id=task_id)
    by_key = {f.field_key.split("/")[-1]: f for f in fields}
    known_facts = set(re.findall(r"\[F(\d+)\]", records_text))
    decision_keys = set(re.findall(r"DECISION (\S+) =", decisions_text))
    selected_any = any(r.get("action") == "select" and any(x in decision_keys for x in r.get("sources", []))
                       for r in out.get("fields", []))
    changes = {}
    for r in out.get("fields", []):
        f = by_key.get(r.get("key"))
        if not f or r.get("action") == "keep" or f.field_type == "signature":
            continue
        act = r["action"]
        status = (current.get(f.id) or {}).get("status")
        if f.source_class == "authorisation" or status == "reserved_for_signature":
            continue  # signatures and signing dates belong to the signatory, never to the reasoner
        if status == "awaiting_decision" and act in ("set", "clear"):
            continue  # only the customer answers a pending decision
        if status in ("missing_evidence", "not_applicable", "out_of_scope") and act == "clear":
            continue  # nothing to clear; keep the original reason
        if f.field_type == "choice":
            continue  # declarations are decided by the customer's explicit answer only
        # 2.5 separation of responsibilities: applicability is decided by tender rules and customer decisions, financial
        # answers by records, verified statement extraction and calculations, records by the record binders.
        if act == "not_applicable" and not (selected_any and getattr(f, "decision_key", None) and f.decision_key in decision_keys):
            continue  # only the alternative a confirmed customer decision rules out; never an AI applicability call
        if act == "set" and (f.field_type == "table" or getattr(f, "source_class", None) == "derived" or
                             (getattr(f, "attribute_hint", None) or "").startswith(("fin:", "calc:", "records:", "equipment."))):
            continue
        if act == "set" and (NOT_AN_ANSWER.search(str(r.get("value") or "")) or
                             re.match(r"\s*(not[ _]applicable|n/?a\b|none\b|nil\b)", str(r.get("value") or ""), re.I)):
            continue  # a note or an applicability judgement is never an answer
        if getattr(form, "template_family", None) and (act != "set" or status not in ("missing_evidence",)):
            continue  # template forms: structure and deterministic answers are fixed; the reasoner may only fill gaps
        if "quote verified" in str((current.get(f.id) or {}).get("derivation") or "") and act in ("clear", "set"):
            continue  # a verified quote from the evidence outranks the reasoner
        own = (getattr(f, "decision_key", None) or "").split(":")[0]
        if getattr(f, "source_class", None) == "decision" and act in ("set", "select") and \
                not any(str(x).split(":")[0] == own for x in r.get("sources", []) if x in decision_keys):
            continue  # 2.6.1 declaration authority: only the field's own decision can answer it, never an unrelated one
        if act == "set":
            cited = [s for s in r.get("sources", []) if s.startswith("F") and s[1:] in known_facts]
            if f.decision_key and f.decision_key.split(":")[0] in PERSON_KEYS and person_fact_ids is not None:
                if not cited or any(c[1:] not in person_fact_ids for c in cited):
                    continue  # a selected person's attribute may only come from that person's own record
            if not r.get("value") or not (cited or any(not s.startswith("F") for s in r.get("sources", []))):
                continue  # unsupported change: ignored, the earlier answer stands for the Examiner
            changes[f.id] = dict(status="populated", value=r["value"], refs=[f"fact:{s[1:]}" for s in cited] or ["reasoner"],
                                 derivation=f"Form Reasoner: {r.get('reason', '')[:200]}", reason=None)
        elif act == "select" and not any(s in decision_keys for s in r.get("sources", [])):
            continue  # a declaration is only selected on an explicit customer response covering it
        elif act == "select":
            changes[f.id] = dict(status="populated", value="Selected", refs=["reasoner"],
                                 derivation=f"Alternative chosen: {r.get('reason', '')[:200]}", reason=None)
        elif act == "not_applicable":
            changes[f.id] = dict(status="not_applicable", value=None, refs=[], derivation=None, reason=r.get("reason") or "Not applicable")
        elif act == "clear":
            changes[f.id] = dict(status="missing_evidence", value=None, refs=[], derivation=None,
                                 reason=f"Form Reasoner rejected the proposed answer: {r.get('reason', '')[:200]}")
    return changes
