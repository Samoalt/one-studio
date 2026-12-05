"""Knowledge extraction: Company Master facts, Tender Master facts and Form Master discovery."""
import json
import re

from . import llm
from .catalogue import TENDER_FACT_KEYS, decision_catalogue_text
from .db import session_scope
from .documents import extract_text, page_batches, render_batch
from .models import Company, CompanyFact, Document, Field, Form, Tender, TenderFact

PROMPT_VERSION = "2.2.0"

# ---------------------------------------------------------------- Company Master

COMPANY_SYSTEM = """You extract verifiable facts about a construction company from its evidence documents
(company profile, CR12, certificates, CVs, financial statements, equipment lists, project lists).
Rules:
- Extract only what the text states. Never infer, guess or complete missing values.
- Each fact is one entity/attribute/value with the document id, page and a short excerpt (max 25 words) copied
  EXACTLY and contiguously from that page. Facts whose excerpt cannot be found on the cited page are discarded.
- entity_type is one of: company, person, project, equipment, certificate, financial_period, shareholder, bank, contact.
- entity_name identifies the entity: the company name, a person's full name, a project name, an equipment type, a certificate name, a financial year.
- Use snake_case attributes. Common ones:
  company: legal_name, trading_name, registration_number, incorporation_date, kra_pin, physical_address, postal_address,
           email, telephone, website, nca_category, nca_registration_number, agpo_category, number_of_employees
  person: role, qualification, years_experience, professional_registration, nationality, id_number, phone, email,
          department, reports_to (only when the document shows the line, e.g. an organisation chart), engagement
          (employee / external specialist / vacancy)
  shareholder: shares_held, share_percentage, nationality
  project: client, contract_value, currency, start_year, completion_year, location, scope, status, role
  equipment: quantity, ownership, capacity (with its unit, e.g. "5 m3", "45 kVA", "10 tonnes payload"), tare_weight,
             manufacturer, model, category, registration_number, serial_number, engine_number, chassis_number,
             purchaser, supplier, acquisition_date, invoice_number, year, evidence_type (logbook / registration certificate /
             invoice / receipt / asset register / hire agreement / lease agreement / equipment schedule / specification)
  Equipment: one entity per asset where the document identifies it (registration, serial or engine number), named with
  make, type and that number ("TATA LPK 1613 Tipper KBX 123A"); otherwise the type with its size ("Concrete mixer 0.3 m3").
  Extract EVERY item of a multi-item invoice, register or schedule. Never treat a tare or unladen weight as a capacity.
  certificate: certificate_number, issuer, issue_date, expiry_date
  financial_period: turnover, net_profit, total_assets, current_assets, current_liabilities, net_worth, currency, audited
- value_type: text, number, money, date, percentage, boolean.
- Note the source type in attribute 'source_document_type' once per document only if obvious (e.g. CR12)."""

COMPANY_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "entity_type": {"type": "string"},
                    "entity_name": {"type": "string"},
                    "attribute": {"type": "string"},
                    "value": {"type": "string"},
                    "value_type": {"type": "string"},
                    "unit": {"type": ["string", "null"]},
                    "document_id": {"type": "integer"},
                    "page": {"type": "integer"},
                    "excerpt": {"type": "string"},
                    "effective_date": {"type": ["string", "null"]},
                },
            },
        }
    },
}

SINGLE_VALUED = {
    ("company", "legal_name"), ("company", "registration_number"), ("company", "incorporation_date"),
    ("company", "kra_pin"), ("person", "years_experience"), ("person", "id_number"),
}


def _mock_company(user: str) -> dict:
    """Test double: reads 'Key: Value' lines and 'PERSON:', 'PROJECT:', 'EQUIPMENT:' rows."""
    facts = []
    doc, page, cname = 0, 1, "Company"
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            doc, page = int(m.group(1)), int(m.group(2))
            continue
        line = line.strip()
        if "(narrative)" in line:
            continue  # test double: prose the extractor misses, found later by document search
        if line.upper().startswith("PERSON:"):
            parts = [p.strip() for p in line[7:].split("|")]
            name = parts[0]
            for kv in parts[1:]:
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    facts.append(dict(entity_type="person", entity_name=name, attribute=k.strip(), value=v.strip(),
                                      value_type="text", unit=None, document_id=doc, page=page, excerpt=line[:120], effective_date=None))
        elif line.upper().startswith(("PROJECT:", "EQUIPMENT:", "FINANCIAL:", "CERTIFICATE:")):
            etype = {"PROJECT": "project", "EQUIPMENT": "equipment", "FINANCIAL": "financial_period",
                     "CERTIFICATE": "certificate"}[line.split(":")[0].upper()]
            parts = [p.strip() for p in line.split(":", 1)[1].split("|")]
            for kv in parts[1:]:
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    facts.append(dict(entity_type=etype, entity_name=parts[0], attribute=k.strip(), value=v.strip(),
                                      value_type="text", unit=None, document_id=doc, page=page, excerpt=line[:120], effective_date=None))
        elif ":" in line and len(line) < 160:
            k, v = line.split(":", 1)
            key = re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")
            if key == "legal_name":
                cname = v.strip()
            if key and v.strip():
                facts.append(dict(entity_type="company", entity_name=cname, attribute=key, value=v.strip(),
                                  value_type="text", unit=None, document_id=doc, page=page, excerpt=line[:120], effective_date=None))
    return {"facts": facts}


def _squash(t: str) -> str:
    t = (t or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(t.split()).casefold()


def verify_excerpt(page_text: dict, document_id, page, excerpt) -> bool:
    """A fact is kept only if its excerpt appears verbatim (whitespace-normalised) on the cited page.

    Excerpts the model shortened with an ellipsis pass if every segment appears on that page.
    """
    text = page_text.get((document_id, page))
    if not text or not excerpt or not str(excerpt).strip():
        return False
    hay = _squash(text)
    parts = [_squash(p) for p in re.split(r"\.\.\.|\u2026", str(excerpt)) if len(_squash(p)) >= 3]
    return bool(parts) and all(p in hay for p in parts)


def canon_company(v: str) -> str:
    """'PAVICON (K) LIMITED' == 'Pavicon (K) Ltd' == 'PA VICON (K) LIMITED' for matching purposes."""
    t = (v or "").lower()
    t = re.sub(r"\blimited\b", "ltd", t)
    t = re.sub(r"\bcompany\b", "co", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def _norm(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "").strip().lower())


# CI10: one structured call returns at most ~32k output tokens - about 250-290 facts with their excerpts. A dense
# register page set can need more: an answer near this size is treated as possibly cut short and its pages are read
# again in smaller groups; an answer that is not valid JSON (cut off mid-way) is split the same way.
FACT_SATURATION = 200
SPLIT_DEPTH = 3


def _parts(batch: list, depth: int) -> list[tuple[list, int]]:
    """A batch read again in two halves: by pages, or a single long page by its text (the page number is kept so
    excerpts are still checked against that page)."""
    if len(batch) > 1:
        h = len(batch) // 2
        return [(batch[:h], depth + 1), (batch[h:], depth + 1)]
    d, p, t = batch[0]
    if len(t) < 2000:
        return []
    cut = t.rfind("\n", 0, len(t) // 2)
    cut = cut if cut > len(t) // 4 else len(t) // 2
    return [([(d, p, t[:cut])], depth + 1), ([(d, p, t[cut:])], depth + 1)]


def ingest_company(company_id: int, task_id: int | None = None, progress=None) -> dict:
    """Read the company's new documents into the Company Master (CI10: persistent and incremental).

    - only documents not yet read; within a document only the pages not yet stored (a stopped run resumes)
    - each batch's facts are stored as soon as the batch is read: a later failure never loses them
    - new facts enrich the master: what is already known is never replaced, removed or reset; repeats are counted
      as duplicates against the document that repeated them
    - a batch that fails or comes back cut short is read again in smaller parts; a page that still fails is recorded
      against its document (never silently dropped) and the run carries on with the other pages
    - scanned pages nothing could be read from are recorded as unreadable (documents.extract_text)
    """
    with session_scope() as s:
        docs = s.query(Document).filter_by(owner_type="company", owner_id=company_id).all()
        pending = [d.id for d in docs if d.status not in ("facts_extracted", "facts_partial", "unreadable")]
    if not pending:
        return {"new_facts": 0, "message": "No new documents", "documents": {}}

    unreadable_files = []
    for i, did in enumerate(pending):
        if progress:
            progress(f"Reading document {i + 1} of {len(pending)}")
        try:
            extract_text(did)
        except Exception as e:  # noqa: BLE001 - CI10: one unreadable file never stops the others being read
            unreadable_files.append(did)
            with session_scope() as s:
                d = s.get(Document, did)
                d.status, d.error = "unreadable", f"The file could not be opened: {str(e)[:200]}"
    pending = [d for d in pending if d not in unreadable_files]
    if not pending:
        return {"new_facts": 0, "message": "No readable new documents", "documents": []}

    with session_scope() as s:
        company = s.get(Company, company_id)
        new_version = company.master_version + 1
        existing = s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
        seen = {(f.entity_type, _norm(f.entity_name), f.attribute, _norm(f.value)) for f in existing}
        pages, state = [], {}
        for did in pending:
            d = s.get(Document, did)
            st = dict(d.ingest or {})
            done = set(st.get("done_pages") or [])
            st.setdefault("new_fact_ids", [])
            st.setdefault("duplicates", 0)
            st.setdefault("rejected", 0)
            st["failed_pages"] = {}
            state[did] = st
            pages += [(d.id, n + 1, t) for n, t in enumerate(d.pages or []) if t.strip() and (n + 1) not in done]
        legal_known = [x.value for x in existing if x.entity_type == "company" and x.attribute == "legal_name"]
    page_text = {(d, p): t for d, p, t in pages}
    queue = [(b, 0) for b in page_batches(pages)]
    total, calls, added, rejected = len(queue), 0, 0, 0
    interrupted = None

    def store(batch, facts):
        """Facts of one read batch go into the Company Master at once (CI10: completed batches survive)."""
        nonlocal added
        legal = legal_known + [f["value"] for f in facts if f["entity_type"] == "company" and f["attribute"] == "legal_name"]
        with session_scope() as s:
            cname = s.get(Company, company_id).name
            if legal:
                counts: dict = {}
                for v in legal:
                    counts.setdefault(canon_company(v), []).append(v)
                group = max(counts.values(), key=len)
                # official spelling: the most frequent exact form, preferring capitals as registries print them
                cname = max(set(group), key=lambda v: (group.count(v), sum(c.isupper() for c in v)))
            new = []
            for f in facts:
                if f["entity_type"] == "company":  # every 'company' fact belongs to ONE company entity
                    f["entity_name"] = cname
                key = (f["entity_type"], _norm(f["entity_name"]), f["attribute"], _norm(f["value"]))
                if key in seen:
                    state[f["document_id"]]["duplicates"] += 1
                    continue
                seen.add(key)
                cf = CompanyFact(
                    company_id=company_id, version=new_version, entity_type=f["entity_type"][:60],
                    entity_name=f["entity_name"][:300], attribute=f["attribute"][:120], value=str(f["value"]),
                    value_type=f.get("value_type") or "text", unit=f.get("unit"), document_id=f["document_id"],
                    page=f.get("page"), excerpt=(f.get("excerpt") or "")[:500], effective_date=f.get("effective_date"),
                    verified_quote=True)
                s.add(cf)
                new.append(cf)
            s.flush()
            for cf in new:
                state[cf.document_id]["new_fact_ids"].append(cf.id)
            added += len(new)
            if new:
                s.get(Company, company_id).master_version = new_version
            for did in {d for d, _, _ in batch}:
                st = state[did]
                st["done_pages"] = sorted(set(st.get("done_pages") or []) | {p for d, p, _ in batch if d == did})
                s.get(Document, did).ingest = dict(st)
            legal_known.extend(f["value"] for f in facts if f["entity_type"] == "company" and f["attribute"] == "legal_name")

    while queue:
        batch, depth = queue.pop(0)
        calls += 1
        if progress:
            progress(f"Extracting facts: batch {calls} of {total}")
        try:
            out = llm.call(
                name="company_facts", version=PROMPT_VERSION, system=COMPANY_SYSTEM, user=render_batch(batch),
                schema=COMPANY_SCHEMA, level=2, mock=_mock_company, task_id=task_id, scope="company", scope_id=company_id,
            )
        except llm.ProviderUnavailable as e:
            # UX07: the processing service stopped (exhausted credit, rejected key): the batches already extracted are
            # kept and their pages marked read, so recovery reads only what was not finished - never a paid repeat
            interrupted = e
            break
        except llm.LLMError as e:
            # CI10: usually an answer cut off by the output limit (a dense register); read the batch again in parts
            parts = _parts(batch, depth) if depth < SPLIT_DEPTH else []
            if parts:
                queue[0:0] = parts
                total += len(parts)
                continue
            for d, p, _ in batch:
                state[d]["failed_pages"][str(p)] = str(e)[:200]
            continue
        facts = out.get("facts", [])
        if len(facts) >= FACT_SATURATION and depth < SPLIT_DEPTH:
            parts = _parts(batch, depth)
            if parts:  # the answer may have been cut short: keep what came back and read the pages again in parts
                queue[0:0] = parts
                total += len(parts)
        valid_docs = {d for d, _, _ in batch}
        good = []
        for f in facts:
            if f.get("document_id") not in valid_docs or not str(f.get("value", "")).strip():
                continue
            if not verify_excerpt(page_text, f.get("document_id"), f.get("page"), f.get("excerpt")):
                rejected += 1  # quote not found on the cited page: withheld, never stored
                state[f["document_id"]]["rejected"] += 1
                continue
            good.append(f)
        store(batch, good)

    with session_scope() as s:
        # Preserve conflicting evidence rather than overwrite: flag single-valued attributes with several values.
        live = s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
        groups: dict = {}
        for f in live:
            if (f.entity_type, f.attribute) in SINGLE_VALUED:
                groups.setdefault((f.entity_type, _norm(f.entity_name), f.attribute), []).append(f)
        for fs in groups.values():
            if len({canon_company(x.value) if x.attribute == "legal_name" else _norm(x.value) for x in fs}) > 1:
                for x in fs:
                    x.review_status = "conflicting"
        company = s.get(Company, company_id)
        legal = next((f.value for f in live if f.entity_type == "company" and f.attribute == "legal_name"), None)
        if legal and (company.name.lower().startswith("new company") or company.name == "New company"):
            company.name = legal
        for did in pending:
            d = s.get(Document, did)
            st = state[did]
            want = {n + 1 for n, t in enumerate(d.pages or []) if t.strip()}
            done = set(st.get("done_pages") or [])
            if want - done - {int(p) for p in st["failed_pages"]}:
                continue  # stopped before these pages: the next run reads only them
            d.status = "facts_partial" if st["failed_pages"] else "facts_extracted"
            d.error = (f"{len(st['failed_pages'])} page(s) could not be read: " + next(iter(st["failed_pages"].values()))) \
                if st["failed_pages"] else None
            d.ingest = dict(st)
    if interrupted is not None:
        raise interrupted
    with session_scope() as s:
        mv = s.get(Company, company_id).master_version
    return {"new_facts": added, "rejected_unverified": rejected, "master_version": mv, "documents": pending}


# ---------------------------------------------------------------- Tender Master

TENDER_SYSTEM = f"""You extract the key particulars of a public procurement tender document.
Return only values stated in the text, with document id, page and a short excerpt copied exactly from that page
(facts whose excerpt is not found on the cited page are discarded).
Allowed keys:
{chr(10).join(f'- {k}: {v}' for k, v in TENDER_FACT_KEYS.items())}
Omit keys that are not stated. Never guess."""

TENDER_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                    "document_id": {"type": "integer"},
                    "page": {"type": "integer"},
                    "excerpt": {"type": "string"},
                },
            },
        }
    },
}

TENDER_KEYWORDS = re.compile(
    r"invitation to tender|tender data sheet|bid data sheet|tender security|bid security|closing date|deadline|"
    r"site visit|pre-?bid|validity|completion period|contract period|lot\s*\d|joint venture|mandatory|key personnel|"
    r"equipment|addend", re.I)

FORM_HINTS = re.compile(
    r"\bform\b|tenderer|bidder|signature|signed|name of|declaration|schedule|seal|stamp|_{4,}|\.{6,}|…{3,}|\[insert", re.I)


def _mock_tender(user: str) -> dict:
    facts, doc, page = [], 0, 1
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            doc, page = int(m.group(1)), int(m.group(2))
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            key = re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")
            if key in TENDER_FACT_KEYS and v.strip():
                facts.append(dict(key=key, value=v.strip(), document_id=doc, page=page, excerpt=line.strip()[:120]))
    return {"facts": facts}


FORMS_SYSTEM = """You identify every form a bidder must complete or sign in a tender document.
A form is a prescribed document with blanks, tables or a signature block, e.g. Form of Tender, Tenderer Information
Form (ELI-1.1), Confidential Business Questionnaire, Declaration forms, Tender-Securing Declaration, Bid Bond form,
Personnel schedules, Equipment schedules, Experience forms, Financial capacity forms, Power of Attorney, JV forms.
Exclude instructions, specifications and the BoQ itself. For each form give a short code (use the tender's own code
if present, else a slug), the exact title, the first and last page, and applicability:
always | optional | if_joint_venture | if_sole. Use if_joint_venture for forms only needed by JVs.
Forms that are filled by the procuring entity or by a bank after award are still listed; mark them optional."""

FORMS_SCHEMA = {
    "type": "object",
    "properties": {
        "forms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "title": {"type": "string"},
                    "document_id": {"type": "integer"},
                    "page_start": {"type": "integer"},
                    "page_end": {"type": "integer"},
                    "applicability": {"type": "string", "enum": ["always", "optional", "if_joint_venture", "if_sole"]},
                    "instructions": {"type": "string"},
                },
            },
        }
    },
}


def _mock_forms(user: str) -> dict:
    forms, doc, page = [], 0, 1
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            doc, page = int(m.group(1)), int(m.group(2))
            continue
        m = re.match(r"\s*FORM\s+([A-Z0-9.\-]+)\s*[:\-]\s*(.+)", line)
        if m:
            appl = "if_joint_venture" if "joint venture" in m.group(2).lower() else "always"
            forms.append(dict(code=m.group(1), title=m.group(2).strip(), document_id=doc, page_start=page, page_end=page,
                              applicability=appl, instructions=""))
    return {"forms": forms}


FIELDS_SYSTEM = f"""You transcribe one tender form exactly and classify every place the bidder must write.
Return the form as ordered blocks:
- {{"type":"text"}}: headings, instructions, declarations and fixed wording, copied VERBATIM (do not summarise,
  shorten or paraphrase; keep numbering). Declarations must be transcribed in full.
- {{"type":"field"}}: one blank, choice or signature line. label = the form's own wording for it.
- {{"type":"table"}}: caption, columns (verbatim headings) and rows (fixed cell text, "" for each blank cell).
  repeating=true when the bidder adds as many rows as needed (e.g. list of projects, directors); then rows=[]
  and classify the table as a whole. repeating=false when rows are fixed (e.g. one row per required role);
  then list every blank cell in cells with its row and column index (zero-based) and its own classification.
Classification for every field, repeating table and blank cell:
- key: short snake_case id unique within the form
- field_type: text | date | number | money | yes_no | selection | table | signature
- source_class — where the answer must come from:
  company: a fact about the bidder independent of this tender (name, registration, directors, past projects,
           financial history, owned equipment, staff qualifications)
  tender: a particular of this tender (reference, procuring entity, closing date)
  decision: something the bidder decides, commits to or declares for THIS tender (bidder structure, proposed staff,
            committed equipment, completion period, price, discount, conflict/debarment declarations, site visit,
            addenda acknowledged, subcontracting, current workload, tender security route)
  derived: calculated from other values (totals, ratios, expiry dates)
  generated: narrative the platform drafts (methodology, work programme)
  authorisation: signature, seal/stamp, witness, date of signing, name and capacity of signatory
- attribute_hint: company attribute (e.g. company.legal_name, person.role=director, project.*, financial_period.turnover)
  or tender key ({', '.join(TENDER_FACT_KEYS)}); else null
- decision_key for decision items, one of:
{decision_catalogue_text()}
  else null
- A cell describing an attribute of a PROPOSED person or item (e.g. the experience of the proposed Project Manager)
  is a decision item with that person's decision_key (e.g. key_personnel:project_manager), not a company item.
- Declarations the bidder must affirm are decision items, never company items.
Do not supply answers. Do not invent fields that are not on the form."""

_ITEM = {
    "key": {"type": ["string", "null"]},
    "field_type": {"type": ["string", "null"]},
    "source_class": {"type": ["string", "null"], "enum": ["company", "tender", "decision", "derived", "generated", "authorisation", None]},
    "attribute_hint": {"type": ["string", "null"]},
    "decision_key": {"type": ["string", "null"]},
}

FIELDS_SCHEMA = {
    "type": "object",
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["text", "field", "table"]},
                    "text": {"type": ["string", "null"]},
                    "label": {"type": ["string", "null"]},
                    "page": {"type": ["integer", "null"]},
                    "required": {"type": ["boolean", "null"]},
                    **_ITEM,
                    "caption": {"type": ["string", "null"]},
                    "columns": {"type": "array", "items": {"type": "string"}},
                    "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                    "repeating": {"type": ["boolean", "null"]},
                    "cells": {"type": "array", "items": {"type": "object", "properties": {
                        "row": {"type": "integer"}, "col": {"type": "integer"}, **_ITEM}}},
                },
            },
        }
    },
}

_MARK = re.compile(r"\{(\w+):([\w.:=*\-]+)\}")


def _mock_item(cls, hint):
    return dict(key=re.sub(r"[^a-z0-9]+", "_", hint.lower()).strip("_")[:60], field_type="signature" if "signature" in hint else "text",
                source_class=cls, attribute_hint=hint if cls in ("company", "tender") else None,
                decision_key=hint if cls == "decision" else None)


def _mock_fields(user: str) -> dict:
    """Test double. '[cls:hint] Label' = field; 'TABLE: caption | col | col' then 'ROW: a | {cls:hint} | b' = fixed table;
    'REPEAT: caption | {cls:hint} | col | col' = repeating table; other lines on the page = verbatim text."""
    blocks, page, table = [], 1, None
    target = re.search(r"^TARGET: (.+)$", user, re.M)
    keep_pages = None
    if target:  # targeted re-transcription: keep only pages whose body mentions the target title
        words = {w for w in re.findall(r"[a-z]{4,}", target.group(1).lower())}
        keep_pages = set()
        for m in re.finditer(r"=== DOCUMENT \d+ PAGE (\d+) ===\n(.*?)(?=\n=== DOCUMENT|\Z)", user, re.S):
            body = "\n".join(l for l in m.group(2).splitlines() if not l.strip().startswith("FORM "))
            if words & set(re.findall(r"[a-z]{4,}", body.lower())):
                keep_pages.add(int(m.group(1)))
    for line in user.splitlines():
        m = re.match(r"=== DOCUMENT (\d+) PAGE (\d+) ===", line)
        if m:
            page = int(m.group(2))
            continue
        if keep_pages is not None and page not in keep_pages:
            continue
        s = line.strip()
        if not s or s.startswith("FORM ") and ":" in s and not blocks:
            continue
        if table is not None and not s.upper().startswith("ROW:"):
            blocks.append(table)
            table = None
        m = re.match(r"\[(\w+):([\w.:=\-]+)\]\s*(.+)", s)
        if m:
            blocks.append(dict(type="field", text=None, label=m.group(3).strip(" _."), page=page, required=True,
                               caption=None, columns=[], rows=[], repeating=None, cells=[], **_mock_item(m.group(1), m.group(2))))
        elif s.upper().startswith("TABLE:"):
            parts = [p.strip() for p in s[6:].split("|")]
            table = dict(type="table", text=None, label=None, page=page, required=True, caption=parts[0], columns=parts[1:],
                         rows=[], repeating=False, cells=[], key=None, field_type="table", source_class=None,
                         attribute_hint=None, decision_key=None)
        elif s.upper().startswith("ROW:") and table is not None:
            cells = [c.strip() for c in s[4:].split("|")]
            r = len(table["rows"])
            row = []
            for c_i, c in enumerate(cells):
                mk = _MARK.fullmatch(c)
                if mk:
                    row.append("")
                    table["cells"].append(dict(row=r, col=c_i, **_mock_item(mk.group(1), mk.group(2))))
                else:
                    row.append(c)
            table["rows"].append(row)
        elif s.upper().startswith("REPEAT:"):
            parts = [p.strip() for p in s[7:].split("|")]
            mk = _MARK.fullmatch(parts[1])
            item = _mock_item(mk.group(1), mk.group(2))
            item["field_type"] = "table"
            blocks.append(dict(type="table", text=None, label=None, page=page, required=True, caption=parts[0],
                               columns=parts[2:], rows=[], repeating=True, cells=[], **item))
        else:
            blocks.append(dict(type="text", text=s, label=None, page=page, required=None, caption=None, columns=[], rows=[],
                               repeating=None, cells=[], key=None, field_type=None, source_class=None, attribute_hint=None, decision_key=None))
    if table is not None:
        blocks.append(table)
    return {"blocks": blocks}


MARKER = re.compile(r"=+\s*DOCUMENT \d+ PAGE \d+\s*=+")
COMPANY_LABEL = re.compile(
    r"financial|turnover|revenue|total assets|liabilit|profit|net worth|cash ?flow|equity|working capital|"
    r"address|telephone|\btel\b|e-?mail|\bfax\b|website|\bpin\b|registration|incorporat|director|shareholder|"
    r"beneficial owner|nationality|country of|completed (works|contracts|projects)|similar (works|projects)|"
    r"contract value|name of client|bankers?\b|branch|account|employees|\bnca\b|\bagpo\b|years in business|"
    r"legal (status|name)|trading name|business name|postal|physical location|plot|building|street", re.I)
SIGNING_DATE = re.compile(r"dated? this|this .{0,20}day of|^\s*(day|month|year)\s*$|date of signing|in the year|"
                          r"^\s*\[?date\]?\s*:?\s*$", re.I)
SIGN_CELL = re.compile(r"signature|signed|stamp|seal|witness", re.I)
VALID_CLASSES = ("company", "tender", "decision", "derived", "generated", "authorisation")


def _store_transcription(s, form_id: int, code: str, blocks: list[dict], status: str = "transcribed") -> int:
    """Persist verbatim blocks on the form and create one Field per answerable slot."""
    used, order, stored = set(), 0, []

    def unique(k):
        k = re.sub(r"[^a-z0-9_]+", "_", (k or "field").lower()).strip("_")[:90] or "field"
        base, n = k, 2
        while k in used:
            k, n = f"{base}_{n}", n + 1
        used.add(k)
        return k

    def add_field(block_index, cell, label, item, page, ftype=None, columns=None, required=True):
        nonlocal order
        cls = item.get("source_class") if item.get("source_class") in VALID_CLASSES else None
        if cls is None:  # unclassified blank: signature-like cells are authorisation, others become a question
            cls = "authorisation" if SIGN_CELL.search(label or "") else "decision"
        key = unique(item.get("key") or label)
        dk = item.get("decision_key") if cls == "decision" else None
        if cls == "decision" and not dk:
            dk = "custom:" + key
        if cls == "decision" and dk.startswith("custom:"):
            if COMPANY_LABEL.search(label or ""):
                cls, dk = "company", None  # a fact about the bidder, resolved from evidence, never asked first
            elif SIGNING_DATE.search(label or ""):
                cls, dk = "authorisation", None  # date components of signing: executed with the signature
        ft = ftype or item.get("field_type") or "text"
        if cls == "authorisation" and SIGN_CELL.search(label or "") and ft == "text":
            ft = "signature"
        s.add(Field(form_id=form_id, order=order, field_key=f"{code}/{key}", label=(label or key)[:2000], page=page,
                    field_type=ft, columns=columns or [], source_class=cls, attribute_hint=item.get("attribute_hint"),
                    decision_key=dk, required=bool(required if required is not None else True),
                    block_index=block_index, cell=cell))
        order += 1
        return f"{code}/{key}"

    for i, b in enumerate(blocks):
        t = b.get("type")
        if t == "text":
            txt = MARKER.sub("", b.get("text") or "").strip()
            if txt:
                stored.append({"type": "text", "text": txt})
        elif t == "field":
            fk = add_field(len(stored), None, b.get("label"), b, b.get("page"), required=b.get("required"))
            stored.append({"type": "field", "label": b.get("label"), "field_key": fk})
        elif t == "choice":
            opts = b.get("options") or []
            fk = add_field(len(stored), None, b.get("label"), b, b.get("page"), ftype="choice",
                           columns=[o["value"] for o in opts], required=b.get("required"))
            stored.append({"type": "choice", "label": b.get("label"), "field_key": fk, "options": opts,
                           "hidden": bool(b.get("hidden"))})
        elif t == "inline":  # 2.4: answers written into the sentence of the form
            slots = {}
            for it in b.get("slots") or []:
                slots[it.get("key")] = add_field(len(stored), None, it.get("label"), it, b.get("page"), required=it.get("required"))
            stored.append({"type": "inline", "text": b.get("text") or "", "slots": slots})
        elif t == "table":
            cols = b.get("columns") or []
            if b.get("repeating") or not b.get("rows"):
                fk = add_field(len(stored), None, b.get("caption") or "Table", b, b.get("page"), ftype="table", columns=cols,
                               required=b.get("required"))
                stored.append({"type": "table", "caption": b.get("caption"), "columns": cols, "rows": [], "repeating": True,
                               "field_key": fk, "sheets": bool(b.get("sheets"))})
            else:
                rows = [list(r) + [""] * (len(cols) - len(r)) for r in b["rows"]]
                cell_keys = {}
                described = {(c["row"], c["col"]): c for c in b.get("cells") or []}
                for r_i, row in enumerate(rows):
                    for c_i in range(len(cols)):
                        if (row[c_i] or "").strip():
                            continue
                        item = described.get((r_i, c_i), {})
                        row_label = next((x for x in row if (x or "").strip()), f"row {r_i + 1}")
                        label = f"{b.get('caption') or 'Table'} — {row_label} — {cols[c_i]}"
                        cell_keys[f"{r_i}:{c_i}"] = add_field(len(stored), f"{r_i}:{c_i}", label, item or {"key": f"{row_label}_{cols[c_i]}"},
                                                              b.get("page"))
                stored.append({"type": "table", "caption": b.get("caption"), "columns": cols, "rows": rows, "repeating": False,
                               "cells": cell_keys})
    form = s.get(Form, form_id)
    form.blocks = stored
    form.discovery_status = status
    return order


def ingest_tender(tender_id: int, task_id: int | None = None, progress=None) -> dict:
    from .models import Job

    with session_scope() as s:
        if s.query(Job).filter_by(tender_id=tender_id).first():
            raise ValueError("This tender already has preparation jobs; create a new tender version to re-analyse it.")
        doc_ids = [d.id for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all()]
    for i, did in enumerate(doc_ids):
        if progress:
            progress(f"Reading document {i + 1} of {len(doc_ids)}")
        extract_text(did)
    with session_scope() as s:
        all_pages = []
        for did in doc_ids:
            d = s.get(Document, did)
            all_pages += [(d.id, n + 1, t) for n, t in enumerate(d.pages or [])]
        s.query(TenderFact).filter_by(tender_id=tender_id).delete()
        for f in s.query(Form).filter_by(tender_id=tender_id).all():
            s.query(Field).filter_by(form_id=f.id).delete()
            s.delete(f)

    from . import tender_intel

    # 0. Document structure first: every page mapped to a section (Level 2 on page snippets).
    if progress:
        progress("Mapping document structure")
    seg = tender_intel.segment(all_pages, task_id, tender_id)
    runs = tender_intel.section_runs(seg)

    # 1. Tender particulars: only from front matter, instructions, data sheet and qualification sections,
    #    so specifications and BoQ items never become tender requirements.
    if progress:
        progress("Extracting tender particulars")
    fact_sections = {"front_matter", "instructions", "data_sheet", "qualification"}
    cand = [p for p in all_pages if seg.get((p[0], p[1])) in fact_sections and (p[1] <= 6 or TENDER_KEYWORDS.search(p[2] or ""))]
    if not cand:
        cand = [p for p in all_pages if p[1] <= 6]
    facts, rejected = [], 0
    page_text_all = {(d, p): t for d, p, t in all_pages}
    for batch in page_batches(cand):
        out = llm.call(name="tender_facts", version=PROMPT_VERSION, system=TENDER_SYSTEM, user=render_batch(batch),
                       schema=TENDER_SCHEMA, level=2, mock=_mock_tender, task_id=task_id, scope="tender", scope_id=tender_id)
        for f in out.get("facts", []):
            if f.get("key") not in TENDER_FACT_KEYS or not str(f.get("value", "")).strip():
                continue
            if re.fullmatch(r"\s*(n/?a|none|nil|not applicable)\.?\s*", str(f["value"]), re.I):
                continue
            if not verify_excerpt(page_text_all, f.get("document_id"), f.get("page"), f.get("excerpt")):
                rejected += 1
                continue
            facts.append(f)
    best: dict = {}
    for f in facts:  # first statement wins; later duplicates ignored
        best.setdefault(f["key"], f)

    # 2. Form discovery restricted to form-bearing sections, classified, validated and de-duplicated.
    instances = tender_intel.discover(all_pages, seg, task_id, tender_id, progress)

    with session_scope() as s:
        for k, f in best.items():
            s.add(TenderFact(tender_id=tender_id, key=k, value=f["value"], document_id=f.get("document_id"),
                             page=f.get("page"), excerpt=f.get("excerpt"), verified_quote=True))
        t = s.get(Tender, tender_id)
        t.sections = runs
        if "tender_reference" in best:
            t.reference = best["tender_reference"]["value"][:200]
        if "tender_title" in best and t.title.lower().startswith("new tender"):
            t.title = best["tender_title"]["value"][:500]
        form_ids = []
        used_codes = set()
        rank = {"active": 0, "routed": 1, "deferred": 2, "duplicate": 3, "reference": 4, "excluded": 5}
        for f in sorted(instances, key=lambda f: (rank.get(f["status"], 9), f["document_id"], f["page_start"])):
            code = re.sub(r"\s+", "", f.get("code") or f.get("family") or "form")[:50] or "form"
            base, n = code, 2
            while code in used_codes:
                code, n = f"{base}#{n}", n + 1
            used_codes.add(code)
            fm = Form(tender_id=tender_id, code=code, title=(f.get("title") or code)[:400], document_id=f["document_id"],
                      page_start=f["page_start"], page_end=f["page_end"], applicability=tender_intel.applicability_value(f),
                      instructions=f.get("reason"), status=f["status"], status_reason=f["status_reason"],
                      routed_to=f["routed_to"], family=f.get("family"), section_type=f.get("section_type"),
                      responsible_party=f.get("responsible_party"), procurement_stage=f.get("procurement_stage"),
                      response_method=f.get("response_method"))
            s.add(fm)
            s.flush()
            if f["status"] == "active":  # only active forms are transcribed: excluded forms cost nothing further
                form_ids.append(fm.id)

    # 3. Verbatim transcription and slot classification per form (Level 3: accuracy-critical).
    page_text = {(d, p): t for d, p, t in all_pages}
    for i, fid in enumerate(form_ids):
        with session_scope() as s:
            fm = s.get(Form, fid)
            pages = [(fm.document_id, p, page_text.get((fm.document_id, p), "")) for p in range(fm.page_start, fm.page_end + 1)]
            code, title = fm.code, fm.title
        if progress:
            progress(f"Transcribing form {i + 1} of {len(form_ids)} ({code})")
        out = llm.call(name="form_transcription", version=PROMPT_VERSION, system=FIELDS_SYSTEM,
                       user=f"FORM {code}: {title}\n\n" + render_batch(pages)[: 3 * 24000],
                       schema=FIELDS_SCHEMA, level=3, mock=_mock_fields, task_id=task_id, scope="tender", scope_id=tender_id)
        with session_scope() as s:
            _store_transcription(s, fid, code, out.get("blocks", []))

    from .template_engine import apply_templates

    tpl = apply_templates(tender_id)  # Path A: validated templates replace discovery output for known forms
    from .form_register import apply as register_forms
    register_forms(tender_id)  # Draft Mission 04: only real bidder forms, once each (no evaluation tables, no forms not in the tender)
    with session_scope() as s:
        s.get(Tender, tender_id).status = "analysed"
    counts: dict = {}
    for f in instances:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    return {"facts": len(best), "rejected_unverified": rejected, "active_forms": len(form_ids), "forms_by_status": counts,
            "templates_applied": tpl["applied"], "templates_not_found": tpl["not_found"]}


def retranscribe_form(form_id: int, task_id: int | None = None) -> bool:
    """Re-transcribe a form whose transcription does not match its title, from its pages plus neighbours,
    transcribing ONLY the form with that title. Returns True if the new transcription matches."""
    from .models import Answer, QuestionDependency
    from .refine import title_mismatch

    with session_scope() as s:
        fm = s.get(Form, form_id)
        d = s.get(Document, fm.document_id)
        pages = d.pages or []
        lo, hi = max(1, fm.page_start - 1), min(len(pages), fm.page_end + 2)
        batch = [(d.id, p, pages[p - 1]) for p in range(lo, hi + 1)]
        code, title, tender_id = fm.code, fm.title, fm.tender_id
    system = FIELDS_SYSTEM + (f"\nThese pages may contain several forms. Transcribe ONLY the form titled '{title}'. "
                              "Ignore every other form, table or section on these pages.")
    out = llm.call(name="form_retranscription", version=PROMPT_VERSION, system=system,
                   user=f"FORM {code}: {title}\nTARGET: {title}\n\n" + render_batch(batch)[: 3 * 24000],
                   schema=FIELDS_SCHEMA, level=3, mock=_mock_fields, task_id=task_id, scope="tender", scope_id=tender_id)
    with session_scope() as s:
        fm = s.get(Form, form_id)
        ids = [f.id for f in fm.fields]
        if ids:
            s.query(QuestionDependency).filter(QuestionDependency.field_id.in_(ids)).delete(synchronize_session=False)
            s.query(Answer).filter(Answer.field_id.in_(ids)).delete(synchronize_session=False)
            s.query(Field).filter(Field.id.in_(ids)).delete(synchronize_session=False)
        s.flush()
        s.expire(fm)
        _store_transcription(s, form_id, code, out.get("blocks", []))
        s.flush()
        s.refresh(fm)
        ok = not title_mismatch(fm)
        fm.discovery_status = "retranscribed" if ok else "title_mismatch_unresolved"
        if not ok:
            fm.status_reason = (fm.status_reason or "") + " [check: transcription still does not match the form title]"
        return ok
