"""Tender classification engine (Forms Lab 2.1).

1. Segmentation: map every page to a document section before anything else.
2. Discovery: find forms only in sections where bidder forms live; classify each by responsible party,
   procurement stage, response method and applicability; flag checklist references.
3. Validation rules: exclude procuring-entity documents, defer post-award forms, route BoQ to QS,
   guarantee templates to the guarantee provider and certificates to evidence handling.
4. Deduplication: one active instance per form family; every other instance keeps a documented reason.
"""
import re

from . import llm
from .documents import page_batches

PROMPT_VERSION = "2.1"

SECTION_TYPES = {
    "front_matter": "cover, invitation to tender, table of contents, preface",
    "instructions": "instructions to tenderers (ITT)",
    "data_sheet": "tender data sheet / bid data sheet",
    "qualification": "evaluation and qualification criteria, mandatory requirements, checklists",
    "tender_forms": "tendering forms the bidder completes and submits (form of tender, ELI, CBQ, FIN, EXP, PER, EQU, declarations, tender security forms)",
    "boq": "bills of quantities, schedules of rates, price schedules",
    "specifications": "technical specifications, scope of works, particular specifications",
    "drawings": "drawings, drawing lists",
    "conditions": "general and special conditions of contract",
    "contract_forms": "contract forms used after award (notification of award, letter of award, contract agreement, performance/advance payment/retention securities, request for review)",
    "other": "anything else",
}

SEGMENT_SYSTEM = f"""You map the structure of a public procurement tender document. You receive a short opening snippet of each
page. Assign every page one section_type:
{chr(10).join(f'- {k}: {v}' for k, v in SECTION_TYPES.items())}
Sections run in contiguous blocks; a page usually belongs to the same section as the page before it unless a new section
heading starts. A table of contents that lists sections is front_matter, not the sections it lists. Return one entry
per page with the section heading text if the page starts a section, else null."""

SEGMENT_SCHEMA = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {"type": "object", "properties": {
        "document_id": {"type": "integer"}, "page": {"type": "integer"},
        "section_type": {"type": "string", "enum": list(SECTION_TYPES)},
        "heading": {"type": ["string", "null"]}}}}},
}

HEADING = re.compile(r"^\s*(SECTION|PART)\s+([IVXL]+|\d+)\b[\s\-–:.]*(.{0,90})$", re.I | re.M)


def _snippet(text: str) -> str:
    t = (text or "").strip()
    heads = [m.group(0).strip() for m in HEADING.finditer(t)][:3]
    head = " ".join(t[:350].split())
    return head + (" || HEADINGS: " + " / ".join(heads) if heads else "")


_MOCK_SECTION_WORDS = [
    (r"tendering forms|section iv", "tender_forms"), (r"bills? of quantities|section v\b", "boq"),
    (r"specification", "specifications"), (r"conditions of contract", "conditions"),
    (r"contract forms|section x\b", "contract_forms"), (r"qualification criteria|mandatory requirements", "qualification"),
    (r"instructions to tenderers", "instructions"), (r"invitation to tender", "front_matter"),
]


def _mock_segment(user: str) -> dict:
    out, current = [], "front_matter"
    for m in re.finditer(r"\[D(\d+) P(\d+)\] (.*)", user):
        text = m.group(3).lower()
        for pat, st in _MOCK_SECTION_WORDS:
            if re.search(pat, text):
                current = st
                break
        out.append(dict(document_id=int(m.group(1)), page=int(m.group(2)), section_type=current, heading=None))
    return {"pages": out}


def segment(pages: list[tuple[int, int, str]], task_id, tender_id) -> dict[tuple[int, int], str]:
    """Return {(document_id, page): section_type}. Level 2, page snippets only."""
    items = [(d, p, _snippet(t)) for d, p, t in pages]
    result: dict[tuple[int, int], str] = {}
    prev = "front_matter"
    for batch in page_batches(items, max_chars=20000):
        user = "\n".join(f"[D{d} P{p}] {s}" for d, p, s in batch)
        user = f"Previous page section: {prev}\n" + user
        out = llm.call(name="tender_segmentation", version=PROMPT_VERSION, system=SEGMENT_SYSTEM, user=user,
                       schema=SEGMENT_SCHEMA, level=2, mock=_mock_segment, task_id=task_id, scope="tender", scope_id=tender_id)
        for x in out.get("pages", []):
            if x.get("section_type") in SECTION_TYPES:
                result[(x["document_id"], x["page"])] = x["section_type"]
        # fill any page the model skipped with its predecessor's section
        for d, p, _ in batch:
            if (d, p) not in result:
                result[(d, p)] = prev
            prev = result[(d, p)]
    return result


def section_runs(seg: dict[tuple[int, int], str]) -> list[dict]:
    runs = []
    for (d, p) in sorted(seg):
        st = seg[(d, p)]
        if runs and runs[-1]["document_id"] == d and runs[-1]["section_type"] == st and runs[-1]["page_end"] == p - 1:
            runs[-1]["page_end"] = p
        else:
            runs.append({"document_id": d, "page_start": p, "page_end": p, "section_type": st})
    return runs


# ------------------------------------------------------------------ discovery with classification

DISCOVERY_SYSTEM = """You identify forms in a tender document and classify each one. A form is a prescribed document with
blanks, tables or signature blocks. For every form or form-like template you see, return:
- code: the tender's own identifier if any (e.g. ELI-1.1, FIN-3.2, PER-1, EQU, Form No. 5) else a short slug
- family: a canonical snake_case name for the form type that is the SAME for every copy or reference of that form
  in the document (e.g. form_of_tender, tenderer_information_eli_1_1, jv_information_eli_1_2, confidential_business_questionnaire,
  fin_3_1_financial_situation, exp_4_2a_specific_experience, per_1_key_personnel, per_2_cv, equipment_equ,
  tender_securing_declaration, tender_security_bank_guarantee, tender_security_insurance_guarantee,
  performance_security_bank, advance_payment_security, retention_money_security, notification_of_intention_to_award,
  letter_of_award, contract_agreement, request_for_review, beneficial_ownership_disclosure, power_of_attorney,
  self_declaration_debarment, self_declaration_corruption, certificate_independent_tender_determination)
- title (exact), document_id, page_start, page_end (the form's own pages only; a form is rarely more than 6 pages)
- is_reference: true if the page only MENTIONS or LISTS the form (checklists, instructions, tables of contents,
  qualification criteria) rather than containing the form itself
- responsible_party: contractor | procuring_entity | bank | insurer | other — who fills it in
- procurement_stage: pre_submission | evaluation | award | execution — when it is completed
- response_method: complete_form | attach_evidence | calculate | generate_document | price_boq
  (attach_evidence = the bidder attaches an existing certificate or document such as incorporation certificate,
   tax compliance certificate, CR12, audited accounts; price_boq = bills of quantities)
- applicability: mandatory | conditional | optional | not_applicable; condition: joint_venture | security_declaration | null
- reason: one short sentence justifying the classification
Do not report BoQ item tables, specifications or drawings as forms unless they are bidder-completed schedules."""

DISCOVERY_SCHEMA = {
    "type": "object",
    "properties": {"forms": {"type": "array", "items": {"type": "object", "properties": {
        "code": {"type": "string"}, "family": {"type": "string"}, "title": {"type": "string"},
        "document_id": {"type": "integer"}, "page_start": {"type": "integer"}, "page_end": {"type": "integer"},
        "is_reference": {"type": "boolean"},
        "responsible_party": {"type": "string", "enum": ["contractor", "procuring_entity", "bank", "insurer", "other"]},
        "procurement_stage": {"type": "string", "enum": ["pre_submission", "evaluation", "award", "execution"]},
        "response_method": {"type": "string", "enum": ["complete_form", "attach_evidence", "calculate", "generate_document", "price_boq"]},
        "applicability": {"type": "string", "enum": ["mandatory", "conditional", "optional", "not_applicable"]},
        "condition": {"type": ["string", "null"], "enum": ["joint_venture", "security_declaration", None]},
        "reason": {"type": "string"}}}}},
}


def _mock_discovery(user: str) -> dict:
    forms, doc, page = [], 0, 1
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            doc, page = int(m.group(1)), int(m.group(2))
            continue
        m = re.match(r"\s*(FORM|REF|CONTRACT FORM|ATTACH|BANK FORM)\s+([A-Z0-9.\-]+)\s*[:\-]\s*(.+)", line)
        if not m:
            continue
        kind, code, title = m.group(1), m.group(2), m.group(3).strip()
        fam = re.sub(r"[^a-z0-9]+", "_", code.lower()).strip("_")
        cond = "joint_venture" if "joint venture" in title.lower() else None
        if "COND=jv" in title:  # test double: the model wrongly makes a mandatory form conditional
            title, cond = title.replace("COND=jv", "").strip(), "joint_venture"
        forms.append(dict(
            code=code, family=fam, title=title, document_id=doc, page_start=page, page_end=page,
            is_reference=kind == "REF",
            responsible_party="bank" if kind == "BANK FORM" else "contractor",
            procurement_stage="award" if kind == "CONTRACT FORM" else "pre_submission",
            response_method="attach_evidence" if kind == "ATTACH" else "complete_form",
            applicability="conditional" if cond else "mandatory", condition=cond, reason="mock"))
    return {"forms": forms}


FORM_SECTIONS = {"tender_forms", "qualification", "contract_forms", "other", "data_sheet"}

POST_AWARD = re.compile(r"notification of (intention to )?award|letter of (award|acceptance)|contract agreement|"
                        r"performance (security|bond|guarantee)|advance payment|retention (money)?|request for review", re.I)
PE_ONLY = re.compile(r"notification of (intention to )?award|letter of (award|acceptance)|request for review", re.I)
GUARANTEE_TEMPLATE = re.compile(r"(bank|insurance|demand)\s+guarantee|bid bond|form of tender security", re.I)
EVIDENCE = re.compile(r"certified cop(y|ies)|certificate of (incorporation|registration)|tax compliance|cr ?1[23]|"
                      r"audited (accounts|financial)|bank statement|practising licen[cs]e|copy of", re.I)


def norm_family(f: dict) -> str:
    fam = (f.get("family") or "").strip().lower()
    if not fam:
        fam = (f.get("code") or f.get("title") or "")
    return re.sub(r"[^a-z0-9]+", "", fam.lower())


def classify(f: dict, section_type: str | None) -> tuple[str, str, str | None]:
    """Deterministic validation over the model's classification. Returns (status, reason, routed_to)."""
    title = f"{f.get('code', '')} {f.get('title', '')}"
    party, stage, method = f.get("responsible_party"), f.get("procurement_stage"), f.get("response_method")
    if f.get("is_reference"):
        return "reference", "Mentioned in a list or instruction; not the form itself", None
    if section_type in ("boq",) or method == "price_boq":
        return "routed", "Bills of quantities: priced by the QS service", "qs"
    if section_type in ("specifications", "drawings", "conditions"):
        return "excluded", f"Found in the {section_type} section, not a bidder form", None
    if PE_ONLY.search(title) or party == "procuring_entity":
        return "excluded", "Completed by the procuring entity", None
    if stage in ("award", "execution") or POST_AWARD.search(title) or section_type == "contract_forms":
        note = " — keep for the AutoBonds post-award workflow" if re.search(r"security|bond|guarantee|retention|advance", title, re.I) else ""
        return "deferred", "Post-award document, not needed for submission" + note, None
    if party in ("bank", "insurer") or (GUARANTEE_TEMPLATE.search(title) and not re.search(r"securing declaration", title, re.I)):
        return "routed", "Issued by the guarantor: handled through the tender security workflow (AutoBonds)", "guarantee_provider"
    if method == "attach_evidence" or (EVIDENCE.search(title) and method != "complete_form"):
        return "routed", "Supporting attachment, not a form to complete", "evidence"
    if f.get("applicability") == "not_applicable":
        return "excluded", f.get("reason") or "Not applicable to this tender", None
    if party not in (None, "contractor"):
        return "excluded", f"Completed by {party}", None
    return "active", f.get("reason") or "Bidder-completed form required for submission", None


def applicability_value(f: dict) -> str:
    if f.get("condition") == "joint_venture" or re.search(r"joint venture|\bJV\b", f.get("title", "")):
        return "if_joint_venture"
    if f.get("condition") == "security_declaration" or re.search(r"securing declaration", f.get("title", ""), re.I):
        return "if_security_declaration"
    if f.get("applicability") == "optional":
        return "optional"
    return "always"


def discover(pages, seg, task_id, tender_id, progress=None) -> list[dict]:
    """Return classified, de-duplicated form instances (all statuses, each with a reason)."""
    candidates = [p for p in pages if seg.get((p[0], p[1])) in FORM_SECTIONS]
    raw = []
    batches = list(page_batches(candidates, max_chars=24000))
    for i, batch in enumerate(batches):
        if progress:
            progress(f"Discovering forms: batch {i + 1} of {len(batches)}")
        from .documents import render_batch

        out = llm.call(name="form_discovery", version=PROMPT_VERSION, system=DISCOVERY_SYSTEM, user=render_batch(batch),
                       schema=DISCOVERY_SCHEMA, level=2, mock=_mock_discovery, task_id=task_id, scope="tender", scope_id=tender_id)
        valid = {(d, p) for d, p, _ in batch}
        for f in out.get("forms", []):
            if (f.get("document_id"), f.get("page_start")) not in valid:
                continue
            f["page_end"] = max(f.get("page_end") or f["page_start"], f["page_start"])
            if f["page_end"] - f["page_start"] > 8:  # guard against runaway ranges
                f["page_end"] = f["page_start"]
            raw.append(f)

    # merge continuations: same family, same document, adjacent or overlapping pages
    raw.sort(key=lambda f: (f["document_id"], f["page_start"]))
    merged: list[dict] = []
    for f in raw:
        key = norm_family(f)
        last = next((m for m in reversed(merged) if norm_family(m) == key and m["document_id"] == f["document_id"]), None)
        if last and f["page_start"] <= last["page_end"] + 1 and bool(last.get("is_reference")) == bool(f.get("is_reference")):
            last["page_end"] = max(last["page_end"], f["page_end"])
            continue
        merged.append(dict(f))

    # classify, then keep one active instance per family
    for f in merged:
        st = seg.get((f["document_id"], f["page_start"]))
        f["section_type"] = st
        f["status"], f["status_reason"], f["routed_to"] = classify(f, st)
        f["family_key"] = norm_family(f)
    by_family: dict[str, list[dict]] = {}
    for f in merged:
        if f["status"] == "active":
            by_family.setdefault(f["family_key"], []).append(f)
    for fam, group in by_family.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda f: (f["section_type"] != "tender_forms", -(f["page_end"] - f["page_start"]), f["page_start"]))
        keep = group[0]
        for f in group[1:]:
            f["status"] = "duplicate"
            f["status_reason"] = f"Same form as {keep['code']} (pp {keep['page_start']}–{keep['page_end']})"
    # references point to the active instance when there is one
    active = {f["family_key"]: f for f in merged if f["status"] == "active"}
    for f in merged:
        if f["status"] == "reference" and f["family_key"] in active:
            a = active[f["family_key"]]
            f["status_reason"] = f"Reference only; the form itself is {a['code']} at pp {a['page_start']}–{a['page_end']}"
    return merged
