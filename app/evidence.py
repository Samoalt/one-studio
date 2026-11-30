"""ONE STUDIO build 3: the Evidence Manager.

Company Vault — every company document with its type, reference number, issue and expiry dates, and what it proves
(the Company Master facts that cite it). Types and dates are read deterministically (no AI) from the file name, the
document text and the facts already extracted; a person confirms or corrects them.

Per tender — every mandatory requirement and qualification criterion, matched to the document that satisfies it, or
shown as a gap: missing, expired, expiring before the closing date, too old ("not older than 6 months"), or dates
unknown. Form attachments the Forms engine could not resolve become tracked evidence requests.

Links are evidence references (evidence_refs, the contract the Price Library already uses), so the Submission
Studio can assemble exactly the documents relied on.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from .db import session_scope
from .models import (Company, CompanyFact, Criterion, Document, EvidenceLink, EvidenceRef, EvidenceRequest, Job, Tender,
                     TenderFact)

# key: (label, how the document reads, how a requirement asks for it, validity)
# validity: months from issue | "calendar_year" | None (does not expire)
TYPES = {
    "company_profile": ("Company profile", r"company profile|corporate profile|about us|our (mission|vision|core values)",
                        r"company profile|corporate profile", None),
    "certificate_of_incorporation": ("Certificate of incorporation / registration",
                                     r"certificate of incorporation|incorporated under the companies act|certificate of registration|business names act",
                                     r"certificate of (incorporation|registration)|incorporation certificate|registration certificate", None),
    "cr12": ("CR12 (company officials and shareholding)", r"\bcr\s?-?12\b|company officials and shareholding|particulars of directors|"
             r"directors and shareholders of the above company|records relating to the (?:below|above) company held by the companies registry",
             r"\bcr\s?-?12\b|company officials|directors and shareholders|shareholding", None),
    "kra_pin": ("KRA PIN certificate", r"pin certificate|personal identification number",
                r"\bpin\b(\s+certificate)?|kra pin|personal identification number", None),
    "tax_compliance": ("Tax Compliance Certificate", r"tax compliance certificate|\btcc\b",
                       r"tax compliance|\btcc\b", 12),
    "nca_registration": ("NCA registration certificate", r"national construction authority|\bnca\s?\d\b|contractor registration certificate|certificate of registration as a contractor",
                         r"\bnca\b.{0,60}registration|registration certificate.{0,60}(national construction|\bnca\b)|registered with the national construction|\bnca\s*(category\s*)?\d", 12),
    "nca_practising": ("NCA practising licence", r"practi[cs]ing licen[cs]e|annual practi[cs]ing|"
                                                 r"this licen[cs]e is the property of the national construction authority",
                       r"practi[cs]ing licen[cs]e", 12),
    "business_permit": ("Single business permit / trade licence", r"single business permit|unified business permit|trade licen[cs]e|business permit",
                        r"business permit|trade licen[cs]e|single business", "calendar_year"),
    "agpo": ("AGPO certificate", r"\bagpo\b|access to government procurement opportunities",
             r"\bagpo\b|access to government procurement", 24),
    "audited_accounts": ("Audited financial statements", r"audited\s+(?:financial\s+)?(?:statements|accounts)|independent auditor'?s report|report of the independent auditor",
                         r"audited (financial|accounts|statements)|financial statements", None),
    "bank_statement": ("Bank statements", r"bank statement|statement of account", r"bank statements?", None),
    "power_of_attorney": ("Power of attorney", r"power of attorney", r"power of attorney", None),
    "cv": ("CV / curriculum vitae", r"curriculum vitae|\bcv\b|résumé|resume", r"\bcvs?\b|curriculum vitae", None),
    "professional_certificate": ("Academic / professional certificate",
                                 r"bachelor of|diploma in|degree of|engineers board|\bebk\b|boraqs|\biqsk\b|institution of engineers|registered (engineer|quantity surveyor|architect)",
                                 r"academic|professional (certificates?|registration)|registered with (ebk|boraqs|iqsk)", None),
    "completion_certificate": ("Completion certificate / client reference", r"completion certificate|certificate of completion|practical completion|letter of (reference|recommendation)|reference letter",
                               r"completion certificates?|reference letters?|recommendation letters?|similar (works|projects|contracts)", None),
    "equipment_ownership": ("Equipment logbook / hire agreement", r"log ?book|motor vehicle (registration|record)|hire agreement|lease agreement|equipment register",
                            r"log ?books?|equipment|machinery|plant|hire agreement|lease", None),
    "site_visit_certificate": ("Site visit certificate", r"site visit|pre-?bid (meeting|visit)", r"site visit", None),
    "award_letter": ("Letter of award / contract", r"letter of award|notification of award|award of (the )?contract|contract agreement",
                     r"letter of award|award(/| or )contract|contract agreement", None),
    "bank_facility": ("Bank facility / line of credit letter", r"line of credit|overdraft facility|credit facility|letter of credit|bank guarantee facility",
                      r"line of credit|lines of credit|overdraft|credit facilit|financial resources", None),
    "jv_agreement": ("Joint venture agreement / letter of intent", r"joint venture agreement|letter of intent.{0,40}joint venture",
                     r"joint venture agreement|letter of intent", None),
    "id_document": ("National identity card / passport", r"republic of kenya.{0,40}identity card|national identity card|\bpassport\b",
                    r"national identity card|identity card|\bid\b card", None),
}
NAME_HINTS = {  # how people name the files (checked on the file name only)
    "company_profile": r"\bprofile\b", "tax_compliance": r"\btcc\b|tax.?compliance", "cv": r"\bcv\b|resume|curriculum",
    "kra_pin": r"\bpin\b", "business_permit": r"\bpermit\b|\bsbp\b", "audited_accounts": r"audited|financials?|\bafs\b|\baccounts\b",
    "completion_certificate": r"completion|reference", "equipment_ownership": r"log ?book|hire", "cr12": r"\bcr\s?12\b",
    "nca_registration": r"\bnca\b(?!.*practi)", "nca_practising": r"practi[cs]ing", "agpo": r"\bagpo\b",
    "award_letter": r"award|\bloa\b", "bank_facility": r"overdraft|line.?of.?credit|facility", "jv_agreement": r"\bjv\b|joint.?venture", "power_of_attorney": r"\bpoa\b|power.?of.?attorney",
    "certificate_of_incorporation": r"incorporation|\bcoi\b",
}
OTHER_WORKFLOW = [  # requirements met elsewhere in ONE STUDIO, not by a company document
    ("tender_security", r"tender security|bid (bond|security)|securing declaration", "Tender security (AutoBonds, build 6)"),
    ("priced_boq", r"bills? of quantities|priced (bq|boq)|price schedule", "Priced BoQ (Pricing tab)"),
    ("forms", r"\bform\b|duly (filled|completed|signed)|declaration|undertaking|questionnaire", "A prepared form (Forms)"),
]
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
DATE = (r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+(?:" + MONTHS + r")[a-z]*\.?,?\s+\d{4}"
        r"|(?:" + MONTHS + r")[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
EXPIRY = re.compile(r"(?:expir(?:y|es|ing)(?:\s+date)?|date\s+of\s+expiry|valid\s+(?:for\s+[^.;]{0,60}?\s+)?(?:until|till|up\s+to|through|to)|validity\s+(?:period\s+)?(?:to|until))"
                    r"\s*(?:on|date)?\s*[:\-]?\s*" + DATE, re.I)
ISSUE = re.compile(r"(?:date\s+of\s+issue|issued?\s+(?:on|date)|issue\s+date|date\s+issued|dated|this\s+\d{1,2}(?:st|nd|rd|th)?\s+day\s+of|"
                   r"held\s+by\s+the\s+companies\s+registry\s+as\s+at)"  # 2.0: a registry search (CR12) is dated 'as at'"
                   r"\s*[:\-]?\s*" + DATE, re.I)
REFNO = re.compile(r"(?:certificate|registration|reg\.?|serial|licen[cs]e|permit|pin)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{3,30})", re.I)
OLDER = re.compile(r"not\s+older\s+than\s+(\w+)\s*\(?(\d+)?\)?\s*(months?|years?)", re.I)
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18, "twenty-four": 24}


def parse_date(v: str) -> date | None:
    v = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", (v or "").strip().rstrip(".,"))
    v = re.sub(r"\s+", " ", v.replace(",", ""))
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y",
                "%b %d %Y", "%d %b. %Y"):
        try:
            d = datetime.strptime(v, fmt).date()
            return d if 1990 <= d.year <= 2100 else None
        except ValueError:
            continue
    try:  # "Sept"
        return datetime.strptime(v.replace("Sept", "Sep"), "%d %b %Y").date()
    except ValueError:
        return None


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    day = min(d.day, [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return date(y, m, day)


def derived_expiry(doc_type: str | None, issued: date | None) -> date | None:
    if not doc_type or not issued or doc_type not in TYPES:
        return None
    v = TYPES[doc_type][3]
    if v == "calendar_year":
        return date(issued.year, 12, 31)
    if isinstance(v, int):
        return _add_months(issued, v) - timedelta(days=1)
    return None


VAULT_KINDS = ("company", "company_section")
SECTION_TYPES = [k for k in TYPES if k not in ("company_profile", "site_visit_certificate")]


def vault_docs(s, company_id: int) -> list[Document]:
    return (s.query(Document).filter(Document.owner_type.in_(VAULT_KINDS), Document.owner_id == company_id)
            .order_by(Document.parent_id.is_not(None), Document.parent_id, Document.page_from, Document.id).all())


# ------------------------------------------------------------------ bundled PDFs (a profile carrying its certificates)

def page_type(text: str) -> str | None:
    """A certificate page carries its title in its first lines; narrative pages only mention it. Profile narrative
    ("about us", "our mission") and contents pages (many certificate names together) are not certificates."""
    flat = re.sub(r"\s+", " ", text or "")
    if re.search(TYPES["company_profile"][1], flat[:600], re.I):
        return None
    top = flat[:250]
    hits = _specific([k for k in SECTION_TYPES if re.search(TYPES[k][1], top, re.I)])
    if not hits:  # 2.0: a registry letter is titled in its body, not its first lines (the CR12 opens with an address block)
        hits = [k for k, rx in BODY_MARKERS.items() if re.search(rx, flat, re.I)]
    if len(hits) == 2:
        return _prefer(hits, top)
    return hits[0] if len(hits) == 1 else None


BODY_MARKERS = {  # wording only the document itself carries, wherever it sits on the page
    "cr12": r"directors and shareholders of the above company|records relating to the (?:below|above) company held by the companies registry|"
            r"nominal share capital.{0,300}number and type of shares",
}


def _prefer(hits: list[str], top: str) -> str | None:
    """Two candidates on one page: the one whose wording comes first is the title (a CR12 that mentions the
    certificate of incorporation is a CR12)."""
    pos = {k: re.search(TYPES[k][1], top, re.I).start() for k in hits}
    return min(pos, key=pos.get)


def find_sections(pages: list[str]) -> list[tuple[str, int, int]]:
    """[(type, first page, last page)] — consecutive pages of the same certificate are one section."""
    out = []
    for i, t in enumerate(pages or []):
        k = page_type(t)
        if k and out and out[-1][0] == k and out[-1][2] == i:  # continues the previous page
            out[-1] = (k, out[-1][1], i + 1)
        elif k:
            out.append((k, i + 1, i + 1))
    return out


def add_section(s, parent: Document, doc_type: str | None, first: int, last: int, method: str = "auto") -> Document:
    pages = (parent.pages or [])[first - 1:last]
    label = TYPES[doc_type][0] if doc_type in TYPES else "Section"
    sec = Document(owner_type="company_section", owner_id=parent.owner_id, parent_id=parent.id, page_from=first, page_to=last,
                   filename=(f"{label} — {parent.filename} p{first}" + (f"–{last}" if last != first else ""))[:400],
                   path=parent.path, page_count=len(pages), pages=pages,
                   sha256=hashlib.sha256(f"{parent.sha256}:p{first}-{last}".encode()).hexdigest(),  # fits the 64-character column
                   status="section", doc_type=doc_type, type_method=method if doc_type else None,
                   vault_note=f"found inside {parent.filename}, pages {first}–{last}")
    s.add(sec)
    s.flush()
    autofill(s, sec)
    return sec


def split_bundle(s, doc: Document) -> int:
    """Once per uploaded company document of 3+ pages: list each certificate inside it as its own vault entry."""
    if doc.owner_type != "company" or doc.sections_scanned or len(doc.pages or []) < 3:
        return 0
    n = 0
    for k, a, b in find_sections(doc.pages):
        add_section(s, doc, k, a, b)
        n += 1
    doc.sections_scanned = True
    return n


# ------------------------------------------------------------------ reading a document

# When both read on the same page, the more specific document wins (a practising licence also says "National
# Construction Authority"; a CR12 also mentions the certificate of incorporation).
SPECIFIC_OVER = {"nca_practising": "nca_registration", "cr12": "certificate_of_incorporation", "award_letter": "completion_certificate"}


def _specific(hits: list[str]) -> list[str]:
    return [h for h in hits if not any(SPECIFIC_OVER.get(o) == h for o in hits)]


def classify(filename: str, pages: list[str]) -> tuple[str | None, str]:
    """(type, why) from the file name and the first pages; None when nothing is clear."""
    head = " ".join((pages or [])[:3])[:20000]
    best, why, score = None, "", 0
    for key, (label, rx, _, _) in TYPES.items():
        sc = 0
        nm = (filename or "").replace("_", " ").replace("-", " ")
        m_name = re.search(rx, nm, re.I) or (re.search(NAME_HINTS[key], nm, re.I) if key in NAME_HINTS else None)
        m_text = re.search(rx, head, re.I)
        sc += 10 if m_name else 0  # the file name is deliberate; a mention in the text may be a passing reference
        sc += len(re.findall(rx, head, re.I)[:5]) if m_text else 0
        if key == "company_profile" and m_text and re.search(r"company profile|corporate profile", head, re.I):
            sc += 3  # a profile mentions every certificate the company holds; it is still a profile
        if sc > score or (sc and sc == score and SPECIFIC_OVER.get(key) == best):
            best, score = key, sc
            why = f"{'file name' if m_name else 'text'} reads “{(m_name or m_text).group(0)}”"
    return (best, why) if score else (None, "")


def read_dates(pages: list[str]) -> dict:
    out = {}
    for i, raw in enumerate((pages or [])[:6]):
        t = re.sub(r"\s+", " ", raw or "")
        if "expires_on" not in out:
            m = EXPIRY.search(t)
            if m and parse_date(m.group(1)):
                out["expires_on"], out["expiry_where"] = parse_date(m.group(1)), f"p{i + 1}: “{m.group(0)[:80]}”"
        if "issued_on" not in out:
            m = ISSUE.search(t)
            if m and parse_date(m.group(1)):
                out["issued_on"], out["issue_where"] = parse_date(m.group(1)), f"p{i + 1}: “{m.group(0)[:80]}”"
        if "doc_ref" not in out:
            m = REFNO.search(t)
            if m:
                out["doc_ref"] = m.group(1)[:120]
    return out


def autofill(s, doc: Document) -> bool:
    """Fill a company document's type and dates once, from its text and the facts that cite it. Confirmed values are
    never overwritten."""
    if doc.owner_type not in VAULT_KINDS or doc.type_method == "confirmed":
        return False
    changed = False
    notes = []
    if not doc.doc_type:
        t, why = classify(doc.filename, doc.pages or [])
        if t:
            doc.doc_type, changed = t, True
            notes.append(f"type: {why}")
    # a bundle (a company profile carrying certificates inside it) has no expiry of its own: the dates on its pages
    # belong to the certificates, which are recorded as sections and expire on their own (1.8.1)
    if doc.owner_type == "company" and (doc.doc_type == "company_profile" or
                                        s.query(Document).filter_by(owner_type="company_section", parent_id=doc.id).first()):
        if doc.expires_on and doc.type_method == "auto":
            doc.expires_on, changed = None, True
            doc.vault_note = "; ".join(filter(None, [doc.vault_note, "expiry cleared: the dates belong to the certificates inside"]))[:2000]
        return changed
    d = read_dates(doc.pages or [])
    for f in s.query(CompanyFact).filter_by(document_id=doc.id, superseded_in=None).all():  # facts already extracted
        a = (f.attribute or "").lower()
        if "expir" in a and "expires_on" not in d and parse_date(f.value):
            d["expires_on"], d["expiry_where"] = parse_date(f.value), f"Company Master fact (p{f.page})"
        if re.search(r"issue|date_of_registration|registration_date", a) and "issued_on" not in d and parse_date(f.value):
            d["issued_on"], d["issue_where"] = parse_date(f.value), f"Company Master fact (p{f.page})"
    if not doc.issued_on and d.get("issued_on"):
        doc.issued_on, changed = d["issued_on"].isoformat(), True
        notes.append(f"issued {d['issue_where']}")
    if not doc.expires_on and d.get("expires_on"):
        doc.expires_on, changed = d["expires_on"].isoformat(), True
        notes.append(f"expiry {d['expiry_where']}")
    if not doc.expires_on and doc.issued_on:
        de = derived_expiry(doc.doc_type, date.fromisoformat(doc.issued_on))
        if de:
            doc.expires_on, changed = de.isoformat(), True
            notes.append(f"expiry derived: {TYPES[doc.doc_type][3]}{' months' if isinstance(TYPES[doc.doc_type][3], int) else ''} from issue")
    if not doc.doc_ref and d.get("doc_ref"):
        doc.doc_ref, changed = d["doc_ref"], True
    if changed:
        doc.type_method = "auto"
        doc.vault_note = "; ".join(filter(None, [doc.vault_note, *notes]))[:2000]
    return changed


def validity(doc: Document, on: date | None, today: date | None = None) -> tuple[str, str]:
    """(state, note) of a document on the closing date: valid | expiring | expired | check | permanent."""
    today = today or date.today()
    if not doc.doc_type:
        return "check", "type not confirmed"
    rule = TYPES.get(doc.doc_type, (None, None, None, None))[3]
    if doc.expires_on:
        exp = date.fromisoformat(doc.expires_on)
        if exp < today:
            return "expired", f"expired {exp:%d %b %Y}"
        if on and exp < on:
            return "expiring", f"expires {exp:%d %b %Y}, before the closing date {on:%d %b %Y}"
        return "valid", f"valid to {exp:%d %b %Y}"
    if rule is None:
        return "permanent", "does not expire"
    return "check", "expiry date not known — confirm it"


# ------------------------------------------------------------------ the tender's requirements

def _split(v: str) -> list[str]:
    return [x.strip(" .-•") for x in re.split(r";|\n|(?:^|\s)\(?[ivx]+\)\s|(?:^|\s)\d+\.\s", v or "") if x and len(x.strip()) > 6]


def requirement_types(text: str) -> tuple[list[str], str | None]:
    """Document types a requirement asks for, or (others, workflow) when it is met elsewhere in ONE STUDIO."""
    t = text or ""
    docs = [k for k, (_, _, rq, _) in TYPES.items() if re.search(rq, t, re.I)]
    # "NCA registration certificate" names NCA: the generic "registration certificate" must not let the certificate
    # of incorporation satisfy it. Incorporation counts only when the requirement says incorporation itself.
    if "certificate_of_incorporation" in docs and len(docs) > 1 and not re.search(r"incorporat|business names?", t, re.I):
        docs.remove("certificate_of_incorporation")
    if docs:
        return docs, None
    for key, rx, _ in OTHER_WORKFLOW:
        if re.search(rx, t, re.I):
            return [], key
    return [], None


def max_age_months(text: str) -> int | None:
    m = OLDER.search(text or "")
    if not m:
        return None
    n = int(m.group(2)) if m.group(2) else (int(m.group(1)) if m.group(1).isdigit() else WORDNUM.get(m.group(1).lower()))
    if not n:
        return None
    return n * 12 if m.group(3).lower().startswith("year") else n


def requirements(s, job: Job) -> list[dict]:
    from .preparation import tender_facts
    tf = tender_facts(s, job.tender_id)
    out, seen = [], set()
    if "mandatory_requirements" in tf:
        f = tf["mandatory_requirements"]
        for i, text in enumerate(_split(f.value)):
            types, wf = requirement_types(text)
            key = f"mr:{i}:{re.sub(r'[^a-z0-9]+', '-', text.lower())[:60]}"
            out.append(dict(key=key, text=text, source=f"Mandatory requirements (p{f.page})" if f.page else "Mandatory requirements",
                            types=types, workflow=wf, count=1, max_age=max_age_months(text)))
            seen.update(types)
    # qualification criteria: CVs, completion certificates, logbooks, audited accounts
    by_cat: dict = {}
    for c in s.query(Criterion).filter_by(tender_id=job.tender_id).all():
        by_cat.setdefault(c.category, []).append(c)
    years = None
    if "financial_years_required" in tf:
        m = re.search(r"\d+", tf["financial_years_required"].value or "")
        years = int(m.group(0)) if m else None
    plan = [("personnel", "cv", "CVs of the key personnel", lambda cs: len(cs)),
            ("experience", "completion_certificate", "Completion certificates / client references for similar works",
             lambda cs: max([int((c.rule or {}).get("count") or 1) for c in cs] or [1])),
            ("equipment", "equipment_ownership", "Logbooks or hire agreements for the required equipment", lambda cs: len(cs)),
            ("financial", "audited_accounts", "Audited financial statements", lambda cs: years or 1)]
    for cat, typ, label, n in plan:
        cs = by_cat.get(cat) or []
        if typ in seen or (not cs and not (cat == "financial" and years)):
            continue
        out.append(dict(key=f"crit:{cat}", text=f"{label} ({', '.join(sorted({c.subject for c in cs}))[:160]})" if cs else label,
                        source="Qualification criteria", types=[typ], workflow=None, count=n(cs), max_age=None))
    return out


def closing(s, job: Job) -> date | None:
    from .preparation import tender_facts
    tf = tender_facts(s, job.tender_id)
    return parse_date(tf["closing_date"].value) if "closing_date" in tf else None


def assess(job_id: int, today: date | None = None) -> dict:
    """Every requirement with its status and the documents behind it."""
    today = today or date.today()
    with session_scope() as s:
        job = s.get(Job, job_id)
        for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).all():
            split_bundle(s, d)
        docs = vault_docs(s, job.company_id)
        for d in docs:
            autofill(s, d)
        s.flush()
        close = closing(s, job)
        links = {}
        for l in s.query(EvidenceLink).filter_by(job_id=job_id).order_by(EvidenceLink.id).all():
            links.setdefault(l.req_key, []).append(l)
        rows = []
        for r in requirements(s, job):
            decided = links.get(r["key"]) or []
            if any(l.decision == "not_applicable" for l in decided[-1:]):
                rows.append(dict(r, status="not_applicable", docs=[], note=decided[-1].note or "Marked not applicable"))
                continue
            if r["workflow"]:
                rows.append(dict(r, status="elsewhere", docs=[], note=dict((k, lab) for k, _, lab in OTHER_WORKFLOW)[r["workflow"]]))
                continue
            chosen = [s.get(Document, l.document_id) for l in decided if l.decision == "linked" and l.document_id]
            cands = [d for d in chosen if d] or [d for d in docs if d.doc_type in r["types"]]
            if not r["types"] and not chosen:
                rows.append(dict(r, status="unmatched", docs=[], note="Link the document that satisfies this requirement"))
                continue
            judged = []
            for d in cands:
                st, note = validity(d, close, today)
                if r["max_age"] and not d.issued_on and st in ("valid", "permanent"):
                    st, note = "check", f"must be not older than {r['max_age']} months: issue date not known — confirm it"
                elif r["max_age"] and d.issued_on and close:
                    if date.fromisoformat(d.issued_on) < _add_months(close, -r["max_age"]):
                        st, note = "expired", f"issued {date.fromisoformat(d.issued_on):%d %b %Y}: older than {r['max_age']} months at closing"
                judged.append(dict(id=d.id, filename=d.filename, type=d.doc_type, state=st, note=note, issued=d.issued_on,
                                   expires=d.expires_on, method=d.type_method, linked=d in chosen))
            good = [j for j in judged if j["state"] in ("valid", "permanent")]
            if len(good) >= r["count"]:
                status = "satisfied"
            elif good:
                status = "partial"
            elif any(j["state"] == "check" for j in judged):
                status = "check"
            elif any(j["state"] == "expiring" for j in judged):
                status = "expiring"
            elif judged:
                status = "expired"
            else:
                status = "missing"
            note = (f"{len(good)} of {r['count']}" if r["count"] > 1 else "") or (judged[0]["note"] if judged else "No document of this type in the vault")
            rows.append(dict(r, status=status, docs=judged, note=note))
        counts = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        doc_rows = [dict(id=d.id, filename=d.filename, type=d.doc_type) for d in docs]
        return dict(closing=close, rows=rows, counts=counts, docs=doc_rows,
                    ready=all(r["status"] in ("satisfied", "not_applicable", "elsewhere") for r in rows))


# ------------------------------------------------------------------ decisions, evidence references, requests

def ref_for_document(s, doc: Document, org_id: int, user: str | None) -> int:
    ev = s.query(EvidenceRef).filter_by(document_id=doc.id, kind="document").first()
    if not ev:
        ev = EvidenceRef(org_id=org_id, kind="document", title=doc.filename[:500], document_id=doc.id, path=doc.path, sha256=doc.sha256,
                         as_of=doc.issued_on, captured_by=user, excerpt=(TYPES.get(doc.doc_type or "", ("",))[0] or None))
        s.add(ev)
        s.flush()
    return ev.id


def link(job_id: int, req_key: str, document_id: int | None, org_id: int, user: str | None, note: str = "") -> None:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if document_id:
            doc = s.get(Document, document_id)
            if not doc or doc.owner_type not in VAULT_KINDS or doc.owner_id != job.company_id:
                raise ValueError("That document is not in this company's vault")
            s.add(EvidenceLink(job_id=job_id, req_key=req_key, document_id=doc.id, evidence_ref_id=ref_for_document(s, doc, org_id, user),
                               decision="linked", note=note or None, decided_by=user))
        else:
            s.add(EvidenceLink(job_id=job_id, req_key=req_key, decision="not_applicable", note=note or None, decided_by=user))


def unlink(job_id: int, req_key: str) -> None:
    with session_scope() as s:
        s.query(EvidenceLink).filter_by(job_id=job_id, req_key=req_key).delete()


def sync_requests(job_id: int, assessed: dict | None = None) -> list[EvidenceRequest]:
    """Open requests = documents the forms still need + requirements with a gap. Ones no longer needed are resolved;
    the status a person set (requested, waived) is kept."""
    from .quality import evidence_requests
    assessed = assessed or assess(job_id)
    want = {}

    def canonical(title: str) -> str:  # one name per document, whichever part of ONE STUDIO asks for it
        types, _ = requirement_types(title)
        return TYPES[types[0]][0] if len(types) == 1 else title
    try:
        for r in evidence_requests(job_id):
            want[canonical(r["document"])] = dict(covers=r["covers"] + " — " + "; ".join(r["resolves"][:6]), count=r["count"], source="forms")
    except Exception:  # forms not prepared yet
        pass
    for r in assessed["rows"]:
        if r["status"] in ("missing", "expired", "expiring", "partial") or (r["status"] == "check" and r.get("max_age")):
            label = TYPES[r["types"][0]][0] if r["types"] else r["text"][:120]
            why = {"missing": "not in the vault", "expired": "the one on file has expired or is too old",
                   "expiring": "the one on file expires before the closing date", "partial": r["note"],
                   "check": f"must be not older than {r.get('max_age')} months — provide a current one or confirm its date"}[r["status"]]
            if label in want:
                want[label]["covers"] = f"{r['text'][:200]} — {why}; " + want[label]["covers"]
            else:
                want[label] = dict(covers=f"{r['text'][:200]} — {why}", count=1, source="requirement")
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        have = {q.title: q for q in s.query(EvidenceRequest).filter_by(job_id=job_id).all()}
        for title, w in want.items():
            q = have.get(title)
            if q is None:
                s.add(EvidenceRequest(job_id=job_id, title=title[:400], covers=w["covers"][:4000], count=w["count"], source=w["source"]))
            else:
                q.covers, q.count = w["covers"][:4000], w["count"]
                if q.status == "resolved":
                    q.status, q.updated_at = "open", now
        for title, q in have.items():
            if title not in want and q.status in ("open", "requested", "received"):
                q.status, q.updated_at = "resolved", now
    with session_scope() as s:
        rows = s.query(EvidenceRequest).filter_by(job_id=job_id).order_by(EvidenceRequest.status, EvidenceRequest.id).all()
        s.expunge_all()
        return rows
