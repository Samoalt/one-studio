"""Deterministic refinement of an analysed tender (2.1.1). Idempotent; runs before every preparation pass.

Corrects what the first Kajiado run showed the model gets wrong, without re-analysing the tender:
- conditional applicability the model attached to mandatory forms (CBQ, self-declarations)
- active "forms" with nothing for the bidder to fill (qualification checklists)
- the same form discovered twice under different family names
- field routing: signing dates, company data labelled as tender or decision, subcontractors, page numbering,
  foreign-currency prices, lot prices in a single-lot tender, sole-proprietor/partnership sections
"""
import re

from .db import session_scope
from .models import Field, Form, TenderFact

ZW = re.compile(r"[​‌‍﻿]")

JV_TITLE = re.compile(r"joint venture|\bJV\b|consortium|association", re.I)
SECURING_TITLE = re.compile(r"securing declaration", re.I)
TITLE_STOP = {"form", "forms", "tenderer", "tenderers", "tender", "the", "of", "and", "for", "eligibility", "section",
              "no", "number", "a", "to", "in", "on", "by", "standard", "format"}

COMPANY_LABEL = re.compile(
    r"financial|turnover|revenue|total assets|liabilit|profit|net worth|cash ?flow|equity|working capital|"
    r"address|telephone|\btel\b|e-?mail|\bfax\b|website|\bpin\b|registration|incorporat|director|shareholder|"
    r"beneficial owner|nationality|country of|completed (works|contracts|projects)|similar (works|projects)|"
    r"contract value|name of client|bankers?\b|branch|account|employees|\bnca\b|\bagpo\b|years in business|"
    r"legal (status|name|address)|trading name|business name|postal|physical location|plot|building|street|"
    r"contact \(|personnel officer|trade licen[cs]e|issued capital|nominal capital|stock exchange", re.I)
SIGNING_DATE = re.compile(r"date of (submission|this tender|tender submission)|submission date|dated? this|this .{0,20}day of|^\s*(day|month|year)\s*:?\s*$|date of signing|in the year|"
                          r"^\s*\[?date\]?\s*[:.]?\s*$|^\s*date\s*\(day month year\)", re.I)
WORKS_TITLE = re.compile(r"(brief )?description of (the )?works|name of (the )?(contract|works|project)\b(?! .*(client|employer))|"
                         r"tender (title|name)\b", re.I)
PAGE_NO = re.compile(r"^\s*(page|of pages|page \d+ of|pages?)\s*[:.]?\s*$", re.I)
FOREIGN = re.compile(r"foreign currenc", re.I)
SUBCON = re.compile(r"sub-?contractor", re.I)
LOT_PRICE = re.compile(r"\blots?\b", re.I)
CONTEXTS = [
    (re.compile(r"sole proprietor", re.I), "sole_proprietor"),
    (re.compile(r"partnership|names of partners", re.I), "partnership"),
    (re.compile(r"registered company|limited company|private or public company", re.I), "registered_company"),
]


def _title_key(t: str) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z]+", (t or "").lower()) if w not in TITLE_STOP and len(w) > 2)


def _code_digits(c: str) -> str:
    return "".join(re.findall(r"\d+", c or ""))


def same_form(a: Form, b: Form) -> bool:
    ka, kb = _title_key(a.title), _title_key(b.title)
    if not ka or not kb:
        return False
    if _code_digits(a.code) and _code_digits(b.code) and _code_digits(a.code) != _code_digits(b.code):
        return False  # FIN-3.1 vs FIN-3.2: genuinely different forms
    jac = len(ka & kb) / len(ka | kb)
    return jac >= 0.75 or (min(len(ka), len(kb)) >= 3 and (ka <= kb or kb <= ka))


def title_mismatch(fm: Form) -> bool:
    """The transcription never mentions what the form's title says it is (e.g. an 'Equipment' form that holds the
    foreign-tenderer local-content table): the discovery page range was wrong."""
    key = _title_key(fm.title)
    if not key:
        return False
    body = " ".join([b.get("text", "") for b in fm.blocks if b.get("type") == "text"] +
                    [b.get("label", "") or b.get("caption", "") or " ".join(b.get("columns") or []) for b in fm.blocks if b.get("type") != "text"])
    words = set(re.findall(r"[a-z]+", body.lower()))
    if key & words:
        return False
    # Only a mismatch when the transcription is headed by ANOTHER form or section (e.g. 'FOREIGN TENDERERS 40% RULE')
    for b in fm.blocks:
        t = (b.get("text") or "").strip() if b.get("type") == "text" else ""
        if t and len(t) <= 90 and (t.isupper() or re.match(r"^(section|form|part|annex|appendix)\b", t, re.I)) \
                and len(re.findall(r"[A-Za-z]{3,}", t)) >= 2 and not (_title_key(t) & key):
            return True
    return False


def _single_lot(tf: dict) -> bool:
    v = tf.get("lots")
    return v is None or len([x for x in re.split(r"[;,\n]", v) if x.strip()]) <= 1


def refine_tender(tender_id: int) -> dict:
    changes = {"applicability": 0, "empty": 0, "duplicates": 0, "fields": 0}
    with session_scope() as s:
        tf = {f.key: f.value for f in s.query(TenderFact).filter_by(tender_id=tender_id).all()}
        currency = tf.get("currency", "Kenya Shillings")
        forms = s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id, status="active").order_by(Form.page_start).all()

        for fm in forms:
            if fm.discovery_status == "transcribed" and fm.blocks and title_mismatch(fm):
                fm.discovery_status = "title_mismatch"  # re-transcribed from neighbouring pages before preparation
                changes.setdefault("mismatch", 0)
                changes["mismatch"] += 1
            if fm.applicability == "if_joint_venture" and not JV_TITLE.search(fm.title or ""):
                fm.applicability, fm.status_reason = "always", (fm.status_reason or "") + " [applicability corrected: mandatory for every bidder]"
                changes["applicability"] += 1
            if fm.applicability == "if_security_declaration" and not SECURING_TITLE.search(fm.title or ""):
                fm.applicability, fm.status_reason = "always", (fm.status_reason or "") + " [applicability corrected: mandatory for every bidder]"
                changes["applicability"] += 1
            if fm.discovery_status == "transcribed" and not fm.fields:
                fm.status, fm.status_reason = "excluded", "Nothing for the bidder to fill in (checklist or instructions)"
                changes["empty"] += 1

        active = [f for f in forms if f.status == "active"]
        for i, a in enumerate(active):
            if a.status != "active":
                continue
            for b in active[i + 1:]:
                if b.status == "active" and same_form(a, b):
                    keep, drop = (a, b) if len(a.fields) >= len(b.fields) else (b, a)
                    drop.status = "duplicate"
                    drop.status_reason = f"Same form as {keep.code} (pp {keep.page_start}–{keep.page_end})"
                    changes["duplicates"] += 1
                    if drop is a:
                        break

        for fm in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id, status="active").all():
            context = None
            ctx_by_block = {}
            for i, b in enumerate(fm.blocks or []):
                if b.get("type") == "text":
                    for rx, name in CONTEXTS:
                        if rx.search(b.get("text", "")):
                            context = name
                ctx_by_block[i] = context
            if fm.template_family:  # validated template: only section context, never re-routing
                for f in fm.fields:
                    f.context = ctx_by_block.get(f.block_index) if f.block_index is not None else None
                    f.na_reason = None
                    if PAGE_NO.search(f.label or "") or (re.search(r"\balternative\b", f.label or "", re.I) and f.source_class == "tender"):
                        f.na_reason = "Not applicable: no alternative offer" if "lternative" in f.label else "Added when printed"
                continue
            for f in fm.fields:
                before = (f.source_class, f.decision_key, f.na_reason, f.label, f.context)
                f.label = ZW.sub("", f.label or "").strip()
                lab = f.label
                catalogue = f.decision_key and not f.decision_key.startswith("custom:")
                f.context = ctx_by_block.get(f.block_index) if f.block_index is not None else None
                f.na_reason = None
                if PAGE_NO.search(lab):
                    f.na_reason = "Page numbering is added when the document is printed"
                elif FOREIGN.search(lab) and re.search(r"kenya|kes|ksh", currency, re.I):
                    f.na_reason = "Only used when pricing in a foreign currency"
                elif f.decision_key == "lots" or (LOT_PRICE.search(lab) and re.search(r"each lot|all lots|lot no", lab, re.I)):
                    if _single_lot(tf):
                        f.na_reason = "The tender is not divided into lots"
                elif re.search(r"\balternative\b", lab, re.I) and f.source_class in ("tender", "decision"):
                    f.na_reason = "No alternative offer is being submitted"
                if f.na_reason is None and not catalogue and WORKS_TITLE.search(lab):
                    f.source_class, f.decision_key, f.attribute_hint = "tender", None, "tender_title"
                elif f.na_reason is None and not catalogue:
                    if SIGNING_DATE.search(lab):
                        f.source_class, f.decision_key = "authorisation", None
                    elif SUBCON.search(lab):
                        f.source_class, f.decision_key = "decision", "subcontracting"
                    elif f.source_class in ("decision", "tender") and COMPANY_LABEL.search(lab) and not re.search(
                            r"procuring entity|itt|tender (no|number|ref)", lab, re.I):
                        f.source_class, f.decision_key = "company", None
                # CV forms (PER-2) say "Procuring Entity" where they mean the candidate's present employer: the bidder.
                if re.search(r"resume|curriculum|\bcv\b|per\s*-?\s*2", f"{fm.code} {fm.title}", re.I) and \
                        re.search(r"procuring entity|employer", lab, re.I) and not catalogue:
                    if re.search(r"years with", lab, re.I):
                        f.source_class, f.decision_key = "decision", "key_personnel"
                    else:
                        f.source_class, f.decision_key = "company", None
                        f.attribute_hint = ("company.telephone" if re.search(r"tel|phone", lab, re.I) else "company.fax" if re.search(r"fax", lab, re.I)
                                            else "company.contact_person" if re.search(r"contact", lab, re.I) else "company.postal_address")
                if f.source_class == "tender" and re.search(r"\bitt\b.*\b(no|number)\b.*title|tender no.*(title|name)", lab, re.I):
                    f.attribute_hint = "tender_reference, tender_title"
                if (f.source_class, f.decision_key, f.na_reason, f.label, f.context) != before:
                    changes["fields"] += 1
    return changes
