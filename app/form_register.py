"""Draft engineering — Mission 04: the form register. Recognising a form *name* is not recognising a *form*.

Every tender-level form Studio holds (discovered by AI or located from the template library) is classified against the
tender's own pages, deterministically:

    bidder_form          a form the bidder completes — kept (one per canonical form)
    duplicate            another copy of a canonical form already kept
    evaluation_table     the procuring entity's qualification/evaluation table (Section III) — becomes requirements
    reference            a page that only refers to a form (instructions, checklists)
    not_in_tender        the form's title and code are not on the tender pages it claims to come from (rejected)
    post_award           contract forms after award (performance security, contract agreement …) — not in the draft
    alternative          an alternative the tender's requirements did not select (e.g. a securing declaration where a
                         bank guarantee is required)
    instrument           a security issued by a bank or insurer, not completed by the bidder (placeholder in the draft)

`apply(tender_id)` writes the outcome to the forms' status (excluded / duplicate / reference) with a reason starting
"Form register:", and is reversible: a form it set aside comes back if the rule no longer applies. Forms a person set
aside or restored by hand (status_reason without that prefix) are never touched. Idempotent; no AI.
"""
import re

from .db import session_scope
from .models import Document, Form
from .requirements import W

PREFIX = "Form register: "
SECTIONS = [  # (key, heading pattern) — first heading that is not a contents line wins
    ("instructions", r"SECTION\s*I\s*[-–:.]?\s*INSTRUCTIONS\s*TO\s*TENDERERS"),
    ("data_sheet", r"SECTION\s*II\s*[-–:.]?\s*TENDER\s*DATA\s*SHEET"),
    ("evaluation", r"SECTION\s*III\s*[-–:.]?\s*EVALUATION\s*AND\s*QUALIFICATION"),
    ("forms", r"SECTION\s*IV\s*[-–:.]?\s*TENDER(?:ING)?\s*FORMS"),
    ("boq", r"SECTION\s*V\s*[-–:.]?\s*BILLS?\s*OF\s*QUANTIT"),
    ("specifications", r"SECTION\s*VI\s*[-–:.]?\s*SPECIFICATIONS"),
    ("conditions", r"SECTION\s*VIII?\s*[-–:.]?\s*(?:GENERAL|SPECIAL)\s*CONDITIONS"),
    ("contract_forms", r"SECTION\s*X\s*[-–:.]?\s*CONTRACT\s*FORMS"),
]
POST_AWARD = re.compile(r"performance\s*(?:security|guarantee|bond)|advance\s*payment\s*(?:security|guarantee)|contract\s*agreement|"
                        r"notification\s*of\s*intention|letter\s*of\s*(?:acceptance|award)|beneficial\s*ownership|retention\s*money", re.I)
SECURITY_DECL = re.compile(r"securing\s*declaration", re.I)
SECURITY_FORM = re.compile(r"tender\s*security|bid\s*(?:security|bond)", re.I)
INSURANCE = re.compile(r"insurance\s*guarantee", re.I)
CRITERIA_TABLE = re.compile(r"qualification\s*subject|documentation\s*required|documents?\s*(?:to\s*be\s*)?completed\s*by\s*tenderer|"
                            r"single\s*entity|all\s*members\s*combined|each\s*member|raw\s*points|max(?:imum)?\s*(?:score|points)", re.I)


def squash(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def sections(pages: list[str]) -> dict:
    """{section key: (first page, last page)} from the headings printed in the tender. A heading opens its page (within
    its first lines) and sections run in order; contents pages and lists of sections inside the instructions are skipped."""
    starts, after = [], 0
    for key, rx in SECTIONS:
        for i, p in enumerate(pages):
            if i + 1 <= after or len(re.findall(r"\.{6,}", p or "")) > 4:
                continue
            top = [ln for ln in (p or "").splitlines() if ln.strip()][:6]
            if any(len(ln.strip()) <= 110 and re.match(r"\s*(?:\d+\s*)?" + rx, ln, re.I) for ln in top):
                starts.append((i + 1, key))
                after = i + 1
                break
    out = {}
    for n, (pg, key) in enumerate(starts):
        out[key] = (pg, (starts[n + 1][0] - 1) if n + 1 < len(starts) else len(pages))
    return out


def section_of(secs: dict, page: int) -> str | None:
    return next((k for k, (a, b) in secs.items() if a <= page <= b), None)


def canonical(code: str, title: str, family: str | None) -> str:
    """One key per canonical form: 'FORMFIN–3.2', 'FormFIN-3.2' and 'FIN-3.2' are the same form."""
    # the family first, then the code: a bare family ('FIN', 'EXP') must not hide the number the code carries
    # ('FORMFIN-3.1' is FIN-3.1) - otherwise the plan cannot route the tender's own forms to their requirements
    for c in (family, code):
        c = (c or "").split("#")[0]
        m = re.search(r"(ELI|PER|EXP|FIN|CON|EQU|SD|MAN|CBQ)\s*[-–]?\s*(\d+(?:\.\d+)?)?\s*(\([a-z]\))?", c.replace("FORM", " "), re.I)
        if m and (m.group(2) or m.group(1).upper() in ("EQU", "CBQ")):
            return (m.group(1).upper() + "-" + (m.group(2) or "") + (m.group(3) or "").lower()).strip("-")
    t = squash(title)
    for k, rx in (("FORM OF TENDER", r"formoftender(?!securing)"), ("SECURING DECLARATION", r"securingdeclaration"),
                  ("CITD", r"independenttenderdetermination"), ("CBQ", r"confidentialbusinessquestionnaire"),
                  ("CODE OF ETHICS", r"codeofethics"), ("SD1", r"notdebarred"), ("SD2", r"corruptorfraudulent")):
        if re.search(rx, t):
            return k
    return squash(code or title)[:40]


def grounded(form: Form, pages: list[str]) -> bool:
    """Is the form on the tender pages it claims to come from? Its code, or most words of its title, must be there."""
    a, b = max(1, form.page_start or 1), min(len(pages), (form.page_end or form.page_start or 1))
    text = squash(" ".join(pages[a - 1: b] if b >= a else []))
    if not text:
        return True  # an image-only page: cannot be judged from text (transcription decides)
    code = squash(re.sub(r"#.*", "", form.code or ""))
    if len(code) >= 3 and code in text:
        return True
    words = [squash(w) for w in re.findall(r"[A-Za-z]{4,}", form.title or "") if w.lower() not in {"form", "with", "that", "from", "this", "tender", "tenderer"}]
    if not words:
        return True
    return sum(1 for w in words if w in text) >= max(1, round(0.6 * len(words)))


def security_route(reg: dict) -> str | None:
    """'guarantee' | 'declaration' | None — what the tender's own requirements ask for."""
    text = " ".join(r["text"] for r in reg.get("mandatory") or [] if re.search(r"security|bond|guarantee|securing", r["text"], re.I))
    if not text:
        return None
    if re.search(W("securing declaration"), text, re.I) and not re.search(r"bank|guarantee|bond", text, re.I):
        return "declaration"
    if re.search(r"bank|guarantee|bond", text, re.I):
        return "guarantee"
    return None


def classify(forms: list[Form], pages_by_doc: dict, reg: dict) -> dict:
    """{form id: (class, reason, canonical key)} for tender-level forms."""
    secs = {d: sections(p) for d, p in pages_by_doc.items()}
    route = security_route(reg)
    out = {}
    for f in forms:
        pages = pages_by_doc.get(f.document_id) or []
        sec = section_of(secs.get(f.document_id) or {}, f.page_start or 0)
        title = f"{f.code or ''} {f.title or ''}"
        key = canonical(f.code or "", f.title or "", getattr(f, "template_family", None) or f.family)
        page_text = " ".join(pages[(f.page_start or 1) - 1:(f.page_end or f.page_start or 1)]) if pages else ""
        if pages and not grounded(f, pages):
            out[f.id] = ("not_in_tender", f"not found on tender page{'s' if (f.page_end or 0) > (f.page_start or 0) else ''} "
                                          f"{f.page_start}{'–' + str(f.page_end) if (f.page_end or 0) > (f.page_start or 0) else ''}: its title and code "
                                          "do not appear there", key)
        elif sec == "contract_forms" or POST_AWARD.search(title):
            out[f.id] = ("post_award", "a contract form for after award (Section X / performance, advance payment, agreement)", key)
        elif sec == "evaluation" and CRITERIA_TABLE.search(page_text):
            out[f.id] = ("evaluation_table", "the procuring entity's evaluation and qualification table (Section III): read as requirements, not completed as a form", key)
        elif sec == "evaluation":
            out[f.id] = ("reference", "a reference to the form inside the evaluation criteria; the form itself is in the tender forms", key)
        elif SECURITY_DECL.search(title) and route == "guarantee":
            out[f.id] = ("alternative", "the tender's mandatory requirements ask for a bank guarantee, so the securing declaration is not used", key)
        elif SECURITY_FORM.search(title) and not SECURITY_DECL.search(title) and route == "declaration":
            out[f.id] = ("alternative", "the tender's mandatory requirements ask for a securing declaration, not a security", key)
        elif SECURITY_FORM.search(title) and INSURANCE.search(title) and route == "guarantee" and \
                re.search(r"\bbank\b", " ".join(r["text"] for r in reg.get("mandatory") or []), re.I):
            out[f.id] = ("alternative", "the tender asks for a bank guarantee, so the insurance-guarantee format is not used", key)
        elif SECURITY_FORM.search(title) and not SECURITY_DECL.search(title):
            out[f.id] = ("instrument", "issued by the bank or insurer in this format; the draft carries a placeholder until the issued guarantee is added", key)
        else:
            out[f.id] = ("bidder_form", "a form the bidder completes", key)
    # one form per canonical key: the copy in the tender forms section, then the one with most fields, then the first
    groups: dict = {}
    for f in forms:
        # 2.0: a copy another authority has already set aside (superseded by a validated template, revised) can never be
        # the one kept - otherwise the template is kept out in its favour and neither is used
        if out[f.id][0] == "bidder_form" and (f.status == "active" or (f.status_reason or "").startswith(PREFIX)):
            groups.setdefault(out[f.id][2], []).append(f)
    for key, fs in groups.items():
        if len(fs) < 2:
            continue
        def rank(f):
            sec = section_of(secs.get(f.document_id) or {}, f.page_start or 0)
            return (sec != "forms", not getattr(f, "template_family", None), -len(f.fields or []), f.page_start or 0, f.id)
        keep = sorted(fs, key=rank)[0]
        for f in fs:
            if f.id != keep.id:
                out[f.id] = ("duplicate", f"another copy of {key} (kept: {keep.code}, page {keep.page_start})", key)
    return out


STATUS = {"not_in_tender": "excluded", "post_award": "excluded", "alternative": "excluded", "duplicate": "duplicate",
          "evaluation_table": "reference", "reference": "reference",
          "instrument": "routed"}  # 2.0: issued by the bank or insurer in this format - an external document, never a bidder form


def apply(tender_id: int) -> dict:
    """Classify the tender's forms and record the outcome on them. Returns {class: [form codes]}."""
    from . import requirements as treq
    report: dict = {}
    with session_scope() as s:
        forms = (s.query(Form).filter(Form.tender_id == tender_id, Form.job_id.is_(None))
                 .order_by(Form.document_id, Form.page_start, Form.id).all())  # deterministic on every database
        if not forms:
            return report
        docs = {d.id: d for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all()}
        pages = {d.id: d.pages or [] for d in docs.values()}
        reg = treq.read_tender(s, tender_id)
        res = classify(forms, pages, reg)
        for f in forms:
            cls, why, key = res[f.id]
            report.setdefault(cls, []).append(f.code)
            mine = (f.status_reason or "").startswith(PREFIX)
            target = STATUS.get(cls)
            if target and (f.status == "active" or mine):
                if f.status != target or f.status_reason != PREFIX + why:
                    f.status, f.status_reason = target, PREFIX + why
                    for inst in s.query(Form).filter_by(instance_of=f.id).all():  # its job instances follow it
                        if inst.status == "active":
                            inst.status, inst.status_reason = "excluded", PREFIX + f"the form it repeats ({f.code}) is set aside: {why}"
            elif not target and mine:  # the rule no longer applies: restore
                f.status, f.status_reason = "active", PREFIX + "restored: " + why
    return report


def register(s, tender_id: int) -> list[dict]:
    """The form register for display: every tender-level form with its class, reason and canonical key."""
    from . import requirements as treq
    forms = s.query(Form).filter(Form.tender_id == tender_id, Form.job_id.is_(None)).order_by(Form.document_id, Form.page_start, Form.id).all()
    docs = {d.id: d.pages or [] for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all()}
    res = classify(forms, docs, treq.read_tender(s, tender_id))
    return [dict(form=f, cls=res[f.id][0], why=res[f.id][1], key=res[f.id][2]) for f in forms]
