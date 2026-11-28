"""ONE STUDIO build 3b — B: evidence intelligence on the three masters.

    Company Master (entities, facts, pages)  ──►  evidence units: which original pages prove what, for which entity
    Tender Master (requirements, criteria)   ──►  obligations, with their real clause structure
    Tender Response Master (selections)      ──►  whose evidence counts (the person PAVICON chose as Project Manager)

Four things are never confused:
    claim        the Company Master knows it (a certificate number read from a profile) — no document page
    fact         an extracted, source-linked value (CompanyFact)
    original     pages that are the document itself (the certificate page, the CV, the audited statement)
    verified     a person confirmed the evidence and every check passes against the clause on the closing date
A certificate number is not the certificate; the certificate is not a certified copy.

No AI calls, no new extraction, no change to any fact or answer. Proposals are computed from what is already known;
only a person's confirmation is stored (append-only, with revisions).
"""
import hashlib
import json
import re
from datetime import date, datetime, timezone

from . import evidence as ev
from . import kgraph
from .db import session_scope
from .models import (Company, CompanyFact, Criterion, Document, EvidenceAssessment, EvidenceObligationRequest, EvidenceRef,
                     EvidenceRequestEvent, EvidenceUnit, Job, Tender, TenderFact)

CERT_STAMP = re.compile(r"commissioner\s+for\s+oaths|certified\s+(as\s+a\s+)?true\s+copy|certified\s+copy|notary\s+public|"
                        r"advocate\s*(&|and)\s*commissioner", re.I)
CERT_CLAUSE = re.compile(r"certified\s+(true\s+)?(cop|letter|joint|agreement|statement)|certified\s+by\s+(a\s+)?commissioner|"
                         r"commissioner\s+for\s+oaths|notari[sz]ed", re.I)
PLATE = re.compile(r"\bK[A-Z]{2}\s?\d{3}[A-Z]\b")  # Kenyan registration plates: KBT 678Q
CV_MARKERS = re.compile(r"curriculum vitae|\bc\.?v\b|personal (details|information|profile)|date of birth|nationality|"
                        r"(academic|educational) (qualifications|background)|work experience|employment (history|record)|"
                        r"professional experience|key qualifications", re.I)
RECENCY = re.compile(r"(?:within\s+the\s+last|not\s+older\s+than|less\s+than)\s+(\w+)\s*\(?(\d+)?\)?\s*(months?|years?)", re.I)
WORKFLOWS = [  # requirements met by another part of ONE STUDIO, not by a company document
    ("submission", r"tape\s*bound|permanently\s+bound|binding|serial(ly|ised|ized)|paginat|soft\s+copy", "Submission Studio (build 5): binding, pagination, soft copy"),
    ("security", r"tender\s+security|bid\s+(bond|security)|securing\s+declaration", "Tender security: AutoBonds (build 6)"),
    ("forms", r"form\s+of\s+tender|questionnaire|duly\s+(filled|completed)|signed\s+and\s+stamped|declaration\s+form", "Prepared form (Forms)"),
    ("pricing", r"bills?\s+of\s+quantities|price\s+schedule|priced\s+bo?q", "Priced BoQ (Pricing tab)"),
    ("technical", r"works\s+program|methodology|work\s+programme", "Technical proposal (Technical Agent — later build)"),
]
RANK = ["verified", "accepted", "supported", "needs_certified_copy", "certification_unknown", "dates_unknown", "category_mismatch",
        "expires_before_closing", "too_old", "expired", "issued_after_closing", "claim_only", "partial", "missing"]
GOOD = {"verified", "accepted", "supported"}
GAP = {"needs_certified_copy", "certification_unknown", "dates_unknown", "category_mismatch", "expires_before_closing", "too_old",
       "expired", "issued_after_closing", "claim_only", "partial", "missing", "decision_needed", "not_in_master"}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18, "twenty-four": 24}


def digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def _tokens(v: str) -> set:
    return {w for w in re.findall(r"[a-z]{3,}", (v or "").lower())} - {"the", "and", "for", "ltd", "limited", "company"}


GENERIC_PROJECT = {"proposed", "construction", "residential", "commercial", "building", "buildings", "works", "work", "project",
                   "projects", "apartments", "apartment", "units", "unit", "bedroom", "studio", "modern", "phase", "county",
                   "nairobi", "kenya", "road", "development", "developments", "completion", "contract", "erection", "completed",
                   "two", "one", "three", "storey", "block", "blocks", "housing", "office", "offices", "estate", "plot"}


def _distinct(v: str) -> set:
    """Words that tell one project from another: names and numbers ("Krishna Valley", "678 units"), not the words
    every building contract shares. Years are not distinctive."""
    nums = {n for n in re.findall(r"\b\d{2,}\b", v or "") if not re.fullmatch(r"(19|20)\d{2}", n)}
    return (_tokens(v) - GENERIC_PROJECT) | nums


def _page_words(text: str) -> set:
    return _tokens(text) | set(re.findall(r"\b\d{2,}\b", text or ""))


def _iso(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return ev.parse_date(str(v))


# ================================================================== evidence units (from the Company Master)

def _pages(doc: Document) -> list[str]:
    return [p or "" for p in (doc.pages or [])]


def _run(pages: list[str], start: int, kinds: set, limit: int = 30) -> int:
    """Last page of a document that starts on `start` (1-based): until the next page that carries another heading."""
    end = start
    for i in range(start, min(len(pages), start - 1 + limit)):
        k = ev.page_type(pages[i])
        if k and k not in kinds:
            break
        end = i + 1
    return end


def _certified(pages: list[str], a: int, b: int) -> bool:
    return any(CERT_STAMP.search(pages[i - 1] or "") for i in range(a, b + 1) if 0 < i <= len(pages))


def _category(*texts) -> str | None:
    for t in texts:
        m = re.search(r"\bNCA\s*[-–]?\s*(\d)\b|category\s*[-–:]?\s*(\d)\b", t or "", re.I)
        if m:
            return f"NCA {m.group(1) or m.group(2)}"
    return None


def _fact_dates(fs) -> dict:
    out = {}
    for f in fs:
        a = (f.attribute or "").lower()
        if "expir" in a or a in ("valid_until", "validity"):
            out.setdefault("expires_on", _iso(f.value))
        elif "issue" in a or a in ("date", "date_of_registration", "registration_date"):
            out.setdefault("issued_on", _iso(f.value))
        elif a in ("certificate_number", "number", "reference", "registration_number", "licence_number", "license_number"):
            out.setdefault("reference", str(f.value)[:120])
        elif a in ("category", "class", "grade", "nca_category"):
            out.setdefault("category", _category(f.value) or str(f.value)[:60])
    return {k: v for k, v in out.items() if v}


def _page_kinds(d: Document) -> list:
    """The document type of each page. A file uploaded on its own (a TCC, a CV, a logbook) is the document named by
    its file and first page even when no heading is read on every page — the same contract as a section of a profile."""
    pages = _pages(d)
    kinds = [ev.page_type(t) for t in pages]
    if len(pages) <= 12 and not any(kinds[1:]):
        t, _ = ev.classify(d.filename, pages)
        if t in ev.SECTION_TYPES and (kinds[:1] in ([None], [t]) or not pages):
            kinds = [t] * max(1, len(pages)) if t in ("cv", "audited_accounts", "equipment_ownership") else [t] + kinds[1:]
            if len(pages) <= 2:
                kinds = [t] * len(pages)
    return kinds


YEAR_ENDED = re.compile(r"(?:year|period)\s+ended[^.]{0,40}?((?:19|20)\d{2})|(?:31(?:st)?\s+)?december,?\s+((?:19|20)\d{2})\s*$", re.I | re.M)


def _audited_runs(did: int, pages: list[str], kinds: list) -> list[tuple]:
    """Each set of audited statements as (document, first page, last page, year reported). A set reports one year
    and shows the previous year as comparatives, so the year is the one it says it ended, not every year on the page."""
    runs, cur = [], None
    for i, k in enumerate(kinds):
        text = pages[i] or ""
        m = YEAR_ENDED.search(text[:1500])
        y = (m.group(1) or m.group(2)) if m else None
        if k == "audited_accounts":
            if cur and (not y or y == cur[3]) and i - cur[2] <= 1:
                cur[2] = i + 1
                continue
            if cur:
                runs.append(tuple(cur))
            cur = [did, i + 1, i + 1, y]
        elif cur and k is None and i + 1 - cur[1] < 60 and not (y and cur[3] and y != cur[3] and re.search(r"auditor", text[:800], re.I)):
            cur[2] = i + 1
            if not cur[3] and y:
                cur[3] = y
        elif cur:
            runs.append(tuple(cur))
            cur = None
    if cur:
        runs.append(tuple(cur))
    return [r for r in runs if r[3]]


def _settle(out: list[dict], docs: dict) -> list[dict]:
    """Duplicates and renewals, without losing anything.
    duplicate  the same document found twice (a TCC inside the profile and the TCC uploaded on its own): one unit is
               primary — the standalone original — and lists the others as further sources.
    renewal    two instances of the same kind of certificate for the same holder: the latest is current; the earlier
               stays, marked historical, so past tender assessments remain reproducible."""
    def merge(key):
        groups: dict = {}
        for u in out:
            if u["holding"] == "original" and not u["duplicate_of"] and key(u):
                groups.setdefault((u["entity_id"], u["doc_type"], key(u)), []).append(u)
        for g in groups.values():
            if len(g) < 2:
                continue
            g.sort(key=lambda u: (len((docs.get(u["document_id"]).pages if docs.get(u["document_id"]) else None) or []), u["document_id"] or 0))
            for u in g[1:]:
                u["duplicate_of"] = g[0]["unit_key"]
                for k in ("reference", "issued_on", "expires_on", "category"):  # what one copy reveals, the other shares
                    g[0][k] = g[0].get(k) or u.get(k)
                g[0]["sources"].append(dict(document_id=u["document_id"], page_from=u["page_from"], page_to=u["page_to"]))
                g[0]["sources"] += u["sources"]
    for u in out:
        u.setdefault("sources", [])
        u["duplicate_of"], u["historical"], u["superseded_by"] = None, False, None
    merge(lambda u: u.get("content"))                       # the same pages, wherever they sit
    merge(lambda u: kgraph.norm(u.get("reference") or ""))  # the same certificate number
    claims = [u for u in out if u["holding"] == "claim"]  # a claim the original already proves is not a separate gap
    for c in claims:
        if any(o["holding"] == "original" and o["entity_id"] == c["entity_id"] and o["doc_type"] == c["doc_type"] for o in out):
            c["duplicate_of"] = "original"
    series: dict = {}
    certs = {"tax_compliance", "nca_registration", "nca_practising", "cr12", "business_permit", "kra_pin", "agpo",
             "certificate_of_incorporation", "bank_facility", "insurance"}
    for u in out:
        if u["doc_type"] in certs and not u["duplicate_of"]:
            series.setdefault((u.get("holder_id") or u["entity_id"], u["doc_type"]), []).append(u)
    for g in series.values():
        if len(g) < 2:
            continue
        g.sort(key=lambda u: (u.get("issued_on") or u.get("expires_on") or "", u.get("expires_on") or ""), reverse=True)
        if not (g[0].get("issued_on") or g[0].get("expires_on")):
            continue  # cannot tell which is newer: both stay current for a person to decide
        for u in g[1:]:
            if (u.get("reference") or "") != (g[0].get("reference") or "") or (u.get("issued_on") != g[0].get("issued_on")):
                u["historical"], u["superseded_by"] = True, g[0]["unit_key"]
    return out


def propose_units(s, company_id: int, facts: list | None = None) -> list[dict]:
    """What the Company Master already proves, unit by unit, with exact pages — computed, never stored."""
    kgraph.sync_entities(company_id)
    docs = {d.id: d for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id).all()}
    facts = facts if facts is not None else s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
    facts = [f for f in facts if f.review_status != "quarantined"]
    by_e = kgraph.facts_by_entity(s, company_id, facts)
    ents = {e.id: e for e in kgraph.entities(s, company_id)}
    company = next(e for e in ents.values() if e.kind == "company")
    kinds = {did: _page_kinds(d) for did, d in docs.items()}
    out, covered = [], set()

    def add(entity, doc_type, did, a, b, holding, basis, fids, why, **extra):
        pages = _pages(docs[did]) if did in docs else []
        u = dict(unit_key=digest(company_id, entity.id, doc_type, did, a, b, holding), entity_id=entity.id, entity_name=entity.name,
                 entity_kind=entity.kind, doc_type=doc_type, document_id=did, page_from=a, page_to=b, holding=holding,
                 certified=(_certified(pages, a, b) if holding == "original" and a else None), basis=basis,
                 fact_ids=sorted(set(fids)), why=why, reference=None, category=None, issued_on=None, expires_on=None)
        u.update({k: v for k, v in extra.items() if v})
        u["content"] = digest(*[re.sub(r"\W+", "", (pages[i - 1] or "").lower()) for i in range(a, b + 1)]) if a and pages else None
        if holding == "original" and a and not (u.get("issued_on") and u.get("expires_on")):  # read the unit's own pages only
            d = ev.read_dates(pages[a - 1:b])
            u.setdefault("issued_on", None)
            u["issued_on"] = u["issued_on"] or d.get("issued_on")
            u["expires_on"] = u["expires_on"] or d.get("expires_on")
            u["reference"] = u["reference"] or d.get("doc_ref")
        if holding == "original" and a and not u.get("category"):
            u["category"] = _category(*pages[a - 1:b])
        if not u.get("expires_on") and u.get("issued_on"):
            de = ev.derived_expiry(doc_type, _iso(u["issued_on"]))
            if de:
                u["expires_on"], u["why"] = de, u["why"] + "; expiry from the issue date by type"
        for k in ("issued_on", "expires_on"):
            u[k] = _iso(u.get(k)).isoformat() if _iso(u.get(k)) else None
        out.append(u)
        if a:
            covered.update((did, p, doc_type) for p in range(a, b + 1))

    def where(fs):
        loc: dict = {}
        for f in fs:
            if f.document_id in docs and f.page:
                loc.setdefault(f.document_id, set()).add(f.page)
        return loc

    audited_runs = {"runs": []}
    for did, d in docs.items():
        audited_runs["runs"] += _audited_runs(did, _pages(d), kinds[did])
    # each completion certificate / letter of award page belongs to the project(s) it names best, by distinctive words
    # ("Krishna Valley", "Dennis Pritt"), never by words every building contract shares
    projects = [(e.id, _distinct(e.name)) for e in ents.values() if e.kind == "project" and e.id in by_e]
    page_project: dict = {}
    for did, d in docs.items():
        pages = _pages(d)
        for i, k in enumerate(kinds[did]):
            if k not in ("completion_certificate", "award_letter"):
                continue
            words = _page_words(pages[i][:3000])
            scored = [(len(w & words), pid) for pid, w in projects if w and len(w & words) >= min(2, len(w))]
            if scored:
                top = max(x[0] for x in scored)
                page_project[(did, i)] = {pid for n, pid in scored if n == top}
    for eid, fs in by_e.items():
        e = ents.get(eid)
        if not e:
            continue
        loc = where(fs)
        if e.kind == "certificate":
            t = e.key.split(":", 1)[0]
            t = t if t in ev.TYPES else (ev.classify(e.name, [])[0] or "certificate")
            if t not in ev.TYPES:
                continue
            fd = _fact_dates(fs)
            holder = company
            for rel in kgraph.relationships(s, company_id, eid):
                if rel.predicate == "holds_certificate" and rel.object_id == eid and rel.subject_id in ents:
                    holder = ents[rel.subject_id]
            done = False
            for did, pgs in loc.items():
                orig = sorted(p for p in pgs if 0 < p <= len(kinds[did]) and kinds[did][p - 1] in (t, *[k for k, g in ev.SPECIFIC_OVER.items() if g == t]))
                if orig:
                    a = orig[0]
                    add(holder, t, did, a, _run(_pages(docs[did]), a, {t}, 4), "original", "company_master", [f.id for f in fs],
                        f"{e.name}: the certificate's own page carries its heading", **fd)
                    done = True
            if not done:
                did, pgs = next(iter(loc.items()), (None, set()))
                add(holder, t, did, min(pgs) if pgs else None, max(pgs) if pgs else None, "claim", "company_master",
                    [f.id for f in fs], f"{e.name}: known from the Company Master, but no page of the certificate itself", **fd)
            for u in out:
                if u["fact_ids"] and set(u["fact_ids"]) <= {f.id for f in fs}:
                    u["certificate_entity_id"] = eid
        elif e.kind == "person":
            names = _tokens(e.name)
            found = False
            for did, d in docs.items():
                pages = _pages(d)
                for i, k in enumerate(kinds[did]):
                    if k in ("cv", "professional_certificate") and len(_tokens(pages[i][:1500]) & names) >= min(2, len(names)):
                        b = _run(pages, i + 1, {k}, 8 if k == "cv" else 2)
                        if k == "cv":
                            own = [p for p in loc.get(did, set()) if i + 1 <= p <= i + 12]
                            b = max([b] + own)
                        add(e, k, did, i + 1, b, "original", "company_master", [f.id for f in fs],
                            f"{'CV' if k == 'cv' else 'certificate'} page naming {e.name}")
                        found = found or k == "cv"
            if not found:
                for did, pgs in loc.items():
                    pages = _pages(docs[did])
                    cvp = sorted(p for p in pgs if 0 < p <= len(pages) and CV_MARKERS.search(pages[p - 1] or "")
                                 and len(_tokens(pages[p - 1]) & names) >= min(2, len(names)))
                    if cvp:
                        add(e, "cv", did, cvp[0], cvp[-1], "original", "company_master", [f.id for f in fs],
                            f"pages carrying {e.name}'s personal details, education and experience (a CV without its heading)")
                        found = True
                        break
            if not found and fs:
                did, pgs = next(iter(loc.items()), (None, set()))
                add(e, "cv", did, min(pgs) if pgs else None, max(pgs) if pgs else None, "claim", "company_master", [f.id for f in fs],
                    f"{e.name}: personnel facts in the Company Master, no CV page found")
        elif e.kind == "project":
            found = False
            for did, d in docs.items():
                pages = _pages(d)
                for i, k in enumerate(kinds[did]):
                    if k in ("completion_certificate", "award_letter") and eid in page_project.get((did, i), ()):
                        add(e, k, did, i + 1, _run(pages, i + 1, {k}, 3), "original", "company_master", [f.id for f in fs],
                            f"{'completion certificate' if k == 'completion_certificate' else 'letter of award'} naming {e.name}")
                        found = True
            if not found:
                for did, pgs in loc.items():
                    for pg in sorted(pgs):
                        k = kinds[did][pg - 1] if 0 < pg <= len(kinds[did]) else None
                        if k in ("completion_certificate", "award_letter") and not page_project.get((did, pg - 1)):
                            add(e, k, did, pg, _run(_pages(docs[did]), pg, {k}, 3), "original", "company_master", [f.id for f in fs],
                                f"the page this project's facts were read from is a {ev.TYPES[k][0].lower()}")
                            found = True
            if not found and fs:
                did, pgs = next(iter(loc.items()), (None, set()))
                add(e, "completion_certificate", did, min(pgs) if pgs else None, max(pgs) if pgs else None, "claim", "company_master",
                    [f.id for f in fs], f"{e.name}: project listed in the Company Master, no completion certificate page found")
        elif e.kind == "equipment":
            from .binding import equipment_words
            words = equipment_words(e.name)
            found = False
            for did, d in docs.items():
                pages = _pages(d)
                for i, k in enumerate(kinds[did]):
                    if k == "equipment_ownership" and words and words <= _tokens(pages[i][:2500]):
                        add(e, k, did, i + 1, _run(pages, i + 1, {k}, 2), "original", "company_master", [f.id for f in fs],
                            f"logbook / agreement naming {e.name}")
                        found = True
            if not found and words:
                # a motor vehicle record (NTSA search / logbook register): rows of Kenyan plates in the company's name
                main = sorted(words, key=len, reverse=True)[0]
                own = kgraph.norm(company.name).split()[0] if company.name else ""
                for did, d in docs.items():
                    pages = _pages(d)
                    for i, t in enumerate(pages):
                        if own and main in (t or "").lower() and own in kgraph.norm(t) and len(PLATE.findall(t or "")) >= 1 \
                                and re.search(main + r".{0,120}" + PLATE.pattern + "|" + PLATE.pattern + r".{0,200}" + main, t or "", re.I | re.S):
                            plates = sorted(set(PLATE.findall(t)))
                            add(e, "equipment_ownership", did, i + 1, i + 1, "original", "company_master", [f.id for f in fs],
                                f"motor vehicle record: {main} registered to {company.name} ({', '.join(plates[:4])})",
                                reference=", ".join(plates[:6])[:120])
                            found = True
            if not found and fs:
                did, pgs = next(iter(loc.items()), (None, set()))
                add(e, "equipment_ownership", did, min(pgs) if pgs else None, max(pgs) if pgs else None, "claim", "company_master",
                    [f.id for f in fs], f"{e.name}: in the equipment register of the Company Master, no logbook or agreement page found")
        elif e.kind == "financial_period" and e.key.isdigit():
            found = False
            for did, a, b, year in audited_runs.get("runs", []):
                if year == e.key:
                    add(e, "audited_accounts", did, a, b, "original", "company_master", [f.id for f in fs],
                        f"audited statements for the year ended {year} (pages {a}–{b})")
                    found = True
            if not found and fs:
                did, pgs = next(iter(loc.items()), (None, set()))
                add(e, "audited_accounts", did, min(pgs) if pgs else None, max(pgs) if pgs else None, "claim", "company_master",
                    [f.id for f in fs], f"{e.key} figures in the Company Master, no audited statements for that year found")
    # page reader: certificates in the documents that no Company Master entity accounts for
    for did, d in docs.items():
        pages = _pages(d)
        k = kinds[did]
        secs = [(k[i], i + 1, _run(pages, i + 1, {k[i]}, 2)) for i in range(len(k)) if k[i] and (i == 0 or k[i - 1] != k[i])]
        for t, a, b in secs:
            if t in ("cv", "completion_certificate", "award_letter", "equipment_ownership", "audited_accounts", "professional_certificate"):
                continue  # those belong to a person / project / asset / year: only through the Company Master
            if (did, a, t) in covered:
                continue
            add(company, t, did, a, b, "original", "page_reader", [], f"page {a} carries a {ev.TYPES[t][0]} heading")
    return _settle(out, docs)


def confirmed_units(s, company_id: int) -> dict:
    """unit_key -> latest revision (confirmed or withdrawn)."""
    latest = {}
    for u in s.query(EvidenceUnit).filter_by(company_id=company_id).order_by(EvidenceUnit.unit_key, EvidenceUnit.revision).all():
        latest[u.unit_key] = u
    return latest


def units(s, company_id: int, facts: list | None = None) -> list[dict]:
    """Proposals overlaid with people's confirmations; withdrawn units drop out (their history stays)."""
    conf = confirmed_units(s, company_id)
    out, seen = [], set()
    for p in propose_units(s, company_id, facts):
        c = conf.get(p["unit_key"])
        seen.add(p["unit_key"])
        if c and c.status == "withdrawn":
            continue
        if c:
            p = dict(p, **{k: getattr(c, k) for k in ("doc_type", "document_id", "page_from", "page_to", "reference", "category",
                                                       "issued_on", "expires_on", "holding", "certified")},
                     confirmed=True, unit_id=c.id, revision=c.revision, reviewed_by=c.reviewed_by, note=c.note)
        else:
            p["confirmed"] = False
        out.append(p)
    ents = {e.id: e for e in kgraph.entities(s, company_id)}
    for k, c in conf.items():  # confirmed units the proposals no longer produce (manual, or source changed)
        if k not in seen and c.status != "withdrawn":
            e = ents.get(c.entity_id)
            out.append(dict(unit_key=k, entity_id=c.entity_id, entity_name=e.name if e else "?", entity_kind=e.kind if e else "?",
                            doc_type=c.doc_type, document_id=c.document_id, page_from=c.page_from, page_to=c.page_to,
                            holding=c.holding, certified=c.certified, basis=c.basis, fact_ids=c.fact_ids, why=c.note or "",
                            reference=c.reference, category=c.category, issued_on=c.issued_on, expires_on=c.expires_on,
                            confirmed=True, unit_id=c.id, revision=c.revision, reviewed_by=c.reviewed_by, note=c.note))
    return out


def _file_sha(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def confirm_unit(company_id: int, org_id: int, user: str | None, unit_key: str, changes: dict | None = None,
                 withdraw: bool = False, note: str = "") -> int:
    """One click: store the proposal as reviewed (a new revision), with any corrections. Withdrawal is a revision too."""
    changes = changes or {}
    with session_scope() as s:
        if s.get(Company, company_id).org_id != org_id:
            raise ValueError("Company not in your organisation")
        current = next((u for u in units(s, company_id) if u["unit_key"] == unit_key), None)
        last = confirmed_units(s, company_id).get(unit_key)
        if current is None and not (withdraw and last):
            raise ValueError("That evidence is no longer proposed; reload the Vault")
        base = current or {k: getattr(last, k) for k in ("entity_id", "doc_type", "document_id", "page_from", "page_to", "reference",
                                                        "category", "issued_on", "expires_on", "holding", "certified", "basis", "fact_ids")}
        for k in ("issued_on", "expires_on"):
            if changes.get(k):
                if not _iso(changes[k]):
                    raise ValueError("Dates as YYYY-MM-DD")
                changes[k] = _iso(changes[k]).isoformat()
        for k in ("page_from", "page_to"):
            if changes.get(k) not in (None, ""):
                changes[k] = int(changes[k])
        rec = {**base, **{k: v for k, v in changes.items() if v not in (None, "")}}
        if rec.get("issued_on") and rec.get("expires_on") and rec["expires_on"] < rec["issued_on"]:
            raise ValueError("The expiry date is before the issue date")
        doc = s.get(Document, rec["document_id"]) if rec.get("document_id") else None
        if doc and rec.get("page_from") and not (1 <= rec["page_from"] <= (rec.get("page_to") or rec["page_from"]) <= max(1, len(doc.pages or []))):
            raise ValueError(f"Pages must be between 1 and {len(doc.pages or [])}")
        if withdraw and not note.strip():
            raise ValueError("Give the reason for withdrawing")
        u = EvidenceUnit(org_id=org_id, company_id=company_id, unit_key=unit_key, revision=(last.revision + 1) if last else 1,
                         entity_id=rec["entity_id"], doc_type=rec["doc_type"], document_id=rec.get("document_id"),
                         page_from=rec.get("page_from"), page_to=rec.get("page_to"), source_sha256=doc.sha256 if doc else None,
                         reference=(rec.get("reference") or None), category=rec.get("category"), issued_on=rec.get("issued_on"),
                         expires_on=rec.get("expires_on"), holding=rec.get("holding") or "original",
                         certified=rec.get("certified") if "certified" not in changes else changes["certified"],
                         basis=rec.get("basis") or "manual", fact_ids=rec.get("fact_ids") or [],
                         status="withdrawn" if withdraw else "confirmed", note=note.strip() or None, reviewed_by=user)
        s.add(u)
        s.flush()
        return u.id


# ================================================================== the tender's obligations (Tender Master)

def checklist_rows(pages: list[str]) -> list[dict]:
    """Labelled requirement rows printed in a tender (MR1, MR2 …), each with its full wording and page."""
    text, marks = "", []
    for i, p in enumerate(pages):
        marks.append((len(text), i + 1))
        text += re.sub(r"\s+", " ", p or "") + " "
    found = list(re.finditer(r"(?<![A-Za-z0-9])MR\s?(\d{1,2})(?![0-9])\s", text))
    rows, seen = [], set()
    for j, m in enumerate(found):
        n = int(m.group(1))
        if n in seen or n == 0:
            continue
        end = found[j + 1].start() if j + 1 < len(found) else m.end() + 1500
        body = text[m.end():end]
        body = re.split(r"\bNote that\b|\bNB\b|\bSTAGE \d\b|\bB\.\s*Detailed\b|\bTechnical Evaluation\b", body)[0]
        body = re.sub(r"Page \d+ of \d+", " ", body)
        body = re.sub(r"\s+", " ", body).strip(" -;:")
        if len(body) < 15:
            continue
        seen.add(n)
        rows.append(dict(label=f"MR{n}", text=body[:1500], page=max(pg for off, pg in marks if off <= m.start())))
    return sorted(rows, key=lambda r: int(r["label"][2:]))


PARAM_CLASS = [("subcontractor", r"sub-?\s*contractor"), ("personnel", r"personnel|staff"), ("experience", r"experience"), ("equipment", r"equipment|plant|machinery"),
               ("financial", r"financial|audited|turnover|ebitda|debt|credit"), ("technical", r"program|methodology|work\s*plan")]


def technical_register(pages: list[str]) -> dict:
    """The scored parameters and the itemised equipment printed in the tender's technical evaluation, read from its own
    text (Kajiado: 9 parameters, 100 points, minimum 70; six equipment items with quantities)."""
    text = "\n".join(pages)
    out = dict(parameters=[], equipment=[], minimum=None, page=None)
    m = re.search(r"TECHNICAL\s+EVALUATION", text, re.I)
    if not m:
        return out
    acc = 0
    for i, pg in enumerate(pages):
        acc += len(pg) + 1
        if acc > m.start():
            out["page"] = i + 1
            break
    body = text[m.end():]
    t = re.search(r"Maximum\s+Points\s*\n(.*?)\n\s*Total\s*\n", body, re.S | re.I)
    if t:
        lines = [x.strip() for x in t.group(1).splitlines() if x.strip()]
        i = 0
        while i < len(lines) - 1:
            if re.fullmatch(r"\d{1,2}", lines[i]):
                j, name = i + 1, []
                while j < len(lines) and not re.fullmatch(r"\d{1,3}(\.\d)?", lines[j]):
                    name.append(lines[j])
                    j += 1
                if j < len(lines):
                    nm = " ".join(name)
                    cls = next((k for k, rx in PARAM_CLASS if re.search(rx, nm, re.I)), None)
                    out["parameters"].append(dict(no=int(lines[i]), name=nm, points=float(lines[j]), category=cls))
                i = j + 1
            else:
                i += 1
    mm = re.search(r"minimum\s+(?:required\s+)?(?:points|score)\s+of\s+(\d+)", body, re.I)
    out["minimum"] = int(mm.group(1)) if mm else None
    for line in body.splitlines():
        q = re.match(r"\s*[-•]\s*(.+?)\s+(\d+)\s*No\b", line, re.I)
        if q and re.search(r"[A-Za-z]{3,}", q.group(1)):
            out["equipment"].append(dict(item=re.sub(r"\s+", " ", q.group(1)).strip(), quantity=int(q.group(2))))
    return out


def read_checklist(s, tender_id: int) -> list[dict]:
    """The labelled rows read from the tender documents themselves, to check the register is complete."""
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id).all():
        rows = checklist_rows(d.pages or [])
        if rows:
            return [dict(r, document_id=d.id) for r in rows]
    return []


def _months(m) -> int | None:
    n = int(m.group(2)) if m.group(2) else (int(m.group(1)) if m.group(1).isdigit() else WORDS.get(m.group(1).lower()))
    return (n * 12 if m.group(3).lower().startswith("year") else n) if n else None


def parse_clause(text: str) -> dict:
    """The structure of one requirement: the documents it asks for (AND), alternatives (OR), certification,
    NCA categories, recency, conditions, and whether another part of ONE STUDIO meets it."""
    t = text or ""
    types, _ = ev.requirement_types(t)
    types = [x for x in types if x not in ("company_profile",)]
    wf = None
    if not types or re.search(r"tender\s+security|bid\s+(bond|security)", t, re.I):
        for key, rx, _ in WORKFLOWS:
            if re.search(rx, t, re.I):
                wf = key
                break
    if wf == "security":
        types = []
    comps = []
    if types:
        alt = re.split(r"\bOR\b", t)  # an upper-case OR is the tender's own alternative
        groups = []
        if len(alt) > 1:
            for part in alt:
                pt = [x for x in ev.requirement_types(part)[0] if x in types]
                if pt:
                    groups.append(pt)
        if len(groups) > 1:
            comps.append(dict(types=sorted({x for g in groups for x in g}), alternatives=True))
        else:
            for x in types:
                comps.append(dict(types=[x], alternatives=False))
    for c in comps:  # a document asked only of some legal forms (MR9: ID cards for sole proprietorship / partnership)
        if c["types"] == ["id_document"] and re.search(r"sole\s+proprietor|partnership", t, re.I):
            c["condition"] = "sole_or_partnership"
    cats = None
    m = re.search(r"NCA\s*(?:category\s*)?(\d)\s*(?:(?:and|&|to|-|–|,)\s*(\d))?\s*(only|(?:and|or)\s+(?:above|higher|better))?", t, re.I)
    if m:
        a, b = int(m.group(1)), int(m.group(2)) if m.group(2) else None
        if m.group(3) and re.search(r"above|higher|better", m.group(3), re.I):
            cats = list(range(1, a + 1))
        else:
            cats = list(range(min(a, b or a), max(a, b or a) + 1))
    rec = RECENCY.search(t)
    # a requirement asked only of joint ventures opens with it ("For Joint Ventures, provide …"); a clause that adds a
    # JV rule to a general requirement (MR8: "In case of a joint venture all parties must …") applies to everyone
    cond = "joint_venture" if re.match(r"\W*(for|in\s+case\s+of|applicable\s+(only\s+)?(for|to)|only\s+applicable\s+for|where\s+the\s+bidder\s+is)\s+(a\s+)?joint\s+ventures?", t, re.I) else None
    return dict(components=comps, workflow=wf, certified=bool(CERT_CLAUSE.search(t)), categories=cats,
                recency_months=_months(rec) if rec else None, condition=cond, valid=bool(re.search(r"\bvalid\b|\bcurrent\b", t, re.I)))


def _page_text(s, document_id, page, tender_id) -> str:
    """The tender page a criterion was read from (and the next), for what the criterion's summary leaves out:
    'Attach Letter of Award … for EACH project', '(2022, 2023 and 2024)'."""
    if not page:
        return ""
    docs = [s.get(Document, document_id)] if document_id else \
        s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id).all()
    for d in docs:
        if d and d.pages and 0 < page <= len(d.pages):
            return " ".join(d.pages[page - 1:page + 1])
    return ""


def obligations(s, job: Job) -> tuple[list[dict], dict]:
    """The tender's evidence obligations, and a completeness check of the register against the tender text."""
    from .preparation import tender_facts
    tf = tender_facts(s, job.tender_id)
    rows = []
    checklist = read_checklist(s, job.tender_id)
    listed = ev._split(tf["mandatory_requirements"].value) if "mandatory_requirements" in tf else []
    if checklist:
        for r in checklist:
            rows.append(dict(key=digest("mr", job.tender_id, r["label"], kgraph.norm(r["text"])), label=r["label"], stage="mandatory",
                             text=r["text"], page=r["page"], document_id=r["document_id"], clause=parse_clause(r["text"]), category=None))
    else:
        for i, text in enumerate(listed):
            f = tf["mandatory_requirements"]
            rows.append(dict(key=digest("mf", job.tender_id, i, kgraph.norm(text)), label=f"M{i + 1}", stage="mandatory", text=text,
                             page=f.page, document_id=f.document_id, clause=parse_clause(text), category=None))
    crits = s.query(Criterion).filter_by(tender_id=job.tender_id).order_by(Criterion.category, Criterion.id).all()
    n = {}
    for c in crits:
        n[c.category] = n.get(c.category, 0) + 1
        rows.append(dict(key=digest("crit", c.id, kgraph.norm(c.requirement)), label=f"{c.category.title()} {n[c.category]}",
                         stage="qualification", text=f"{c.subject}: {c.requirement}", page=c.page, document_id=c.document_id,
                         clause=dict(parse_clause(c.requirement), recency_months=None), category=c.category, subject=c.subject,
                         rule=c.rule or {}, criterion_id=c.id, context=_page_text(s, c.document_id, c.page, job.tender_id)))
    # the technical evaluation as printed in the tender: anything the Tender Master's criteria do not cover joins the register
    from .binding import same_equipment
    tech = dict(parameters=[], equipment=[], minimum=None)
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=job.tender_id).order_by(Document.id).all():
        tech = technical_register(d.pages or [])
        if tech["parameters"] or tech["equipment"]:
            tech["document_id"] = d.id
            break
    generic = {"financial", "report", "evidence", "experience", "provision", "last", "years", "schedules", "contractor", "documentation", "audited", "three"}
    added = []
    for prm in tech["parameters"]:
        words = _tokens(prm["name"]) - generic
        if any((c.category == prm["category"] or c.category == "other") and words & (_tokens(c.subject) | _tokens(c.requirement))
               or (c.category == "personnel" and prm["category"] == "personnel")
               or (prm["category"] == "subcontractor" and re.search(r"sub-?\s*contractor", f"{c.subject} {c.requirement}", re.I))
               for c in crits):
            continue  # the Tender Master already has this parameter as a criterion
        if re.search(r"audited", prm["name"], re.I) and not re.search(r"ebitda|debt", prm["name"], re.I) and \
                any(c.category == "financial" for c in crits):
            continue  # the financial criteria are assessed on the audited statements of each year
        if prm["category"] == "equipment" and tech["equipment"]:
            continue  # itemised below, one row per item
        if prm["category"] == "experience" and re.search(r"specific|similar", prm["name"], re.I) and any(c.category == "experience" for c in crits):
            continue
        text = f"{prm['name']} ({prm['points']:g} points)"
        row = dict(key=digest("tech", job.tender_id, prm["no"], kgraph.norm(prm["name"])), label=f"Technical {prm['no']}",
                   stage="qualification", text=text, page=tech.get("page"), document_id=tech.get("document_id"),
                   clause=parse_clause(text), category=None, from_tender_text=True)
        if prm["category"] == "technical":
            row["clause"]["workflow"] = "technical"
        if re.search(r"ebitda|debt\s+profile", prm["name"], re.I):
            row["clause"]["components"] = []  # a calculation from the audited statements, not a separate document
            row["calculation"] = "EBITDA / interest from the audited statements of the financial years above"
        rows.append(row)
        added.append(prm["name"])
    for item in tech["equipment"]:
        def size(v):
            return set(re.findall(r"\d+", re.sub(r"\b(19|20)\d{2}\b", "", v)))
        covered = any(c.category == "equipment" and same_equipment(c.subject or "", item["item"]) and
                      (not size(item["item"]) or not size(c.subject or "") or size(item["item"]) == size(c.subject or "")) for c in crits)
        if covered:
            continue
        text = f"{item['item']}: {item['quantity']} No"
        rows.append(dict(key=digest("eq", job.tender_id, kgraph.norm(item["item"])), label=f"Equipment · {item['item']}",
                         stage="qualification", text=text, page=tech.get("page"), document_id=tech.get("document_id"),
                         clause=parse_clause(text), category="equipment", subject=item["item"], rule={"quantity": item["quantity"]},
                         from_tender_text=True))
        added.append(text)
    # completeness: every labelled row printed in the tender is in the register; every summarised item is accounted for
    labels = [r["label"] for r in checklist]
    numbers = sorted(int(x[2:]) for x in labels)
    gaps_in_numbering = [f"MR{i}" for i in range(1, (numbers[-1] if numbers else 0) + 1) if i not in numbers]
    unmatched = []
    for item in listed:
        w = _tokens(item)
        if checklist and not any(len(w & _tokens(r["text"])) >= max(2, len(w) // 2) for r in checklist):
            unmatched.append(item)
    check = dict(checklist_rows=len(checklist), labels=labels, numbering_gaps=gaps_in_numbering,
                 summary_items=len(listed), summary_items_not_in_checklist=unmatched, criteria=len(crits),
                 technical_parameters=[(p["no"], p["name"], p["points"]) for p in tech["parameters"]],
                 technical_minimum=tech.get("minimum"), equipment_items=tech["equipment"], added_from_tender_text=added,
                 source="tender text (labelled rows)" if checklist else "Tender Master summary (no labelled rows found in the tender text)")
    return rows, check


# ================================================================== assessment

def _judge(u: dict, clause: dict, close: date | None, today: date) -> tuple[str, str]:
    """One unit against one clause, on the closing date."""
    label = ev.TYPES.get(u["doc_type"], (u["doc_type"],))[0]
    if u["holding"] == "claim":
        return "claim_only", f"the Company Master knows of the {label.lower()}{' (' + u['reference'] + ')' if u.get('reference') else ''}, but has no page of the document itself"
    iss, exp = _iso(u.get("issued_on")), _iso(u.get("expires_on"))
    if iss and close and iss > close:
        return "issued_after_closing", f"issued {iss:%d %b %Y}, after the closing date"
    # validity is judged on the closing date (the date the tender is submitted against)
    if exp and close and exp < close:
        return ("expired" if exp < today else "expires_before_closing",
                f"{'expired' if exp < today else 'expires'} {exp:%d %b %Y}, before closing {close:%d %b %Y}")
    if exp and not close and exp < today:
        return "expired", f"expired {exp:%d %b %Y}"
    if clause.get("recency_months"):
        if not iss:
            return "dates_unknown", f"must be issued within {clause['recency_months']} months of submission: issue date not known"
        if close and iss < ev._add_months(close, -clause["recency_months"]):
            return "too_old", f"issued {iss:%d %b %Y}: older than {clause['recency_months']} months at closing"
    rule = ev.TYPES.get(u["doc_type"], (None, None, None, None))[3]
    if rule is not None and not exp:
        return "dates_unknown", "expiry date not known — confirm it"
    if clause.get("categories") and u["doc_type"] in ("nca_registration", "nca_practising"):
        m = re.search(r"\d", u.get("category") or "")
        if not m:
            return "dates_unknown", f"NCA category not read — the tender accepts NCA {', '.join(map(str, clause['categories']))}"
        if int(m.group(0)) not in clause["categories"]:
            return "category_mismatch", f"{u['category']}: the tender accepts NCA {', '.join(map(str, clause['categories']))} only"
    if clause.get("certified") and u.get("certified") is not True:
        return ("needs_certified_copy" if u.get("certified") is False else "certification_unknown",
                "the tender asks for a copy certified by a Commissioner for Oaths; no certification stamp on these pages")
    since = f"; valid at closing, expired since {exp:%d %b %Y} — use a current one for any new tender" if exp and exp < today else ""
    return ("verified" if u.get("confirmed") else "supported",
            (("confirmed by " + (u.get("reviewed_by") or "a reviewer")) if u.get("confirmed") else "found — confirm it in the Vault") + since)


def _best(results: list[tuple]) -> tuple:
    return min(results, key=lambda r: RANK.index(r[0]) if r[0] in RANK else 99) if results else ("missing", "", None)


def _worst(states: list[str]) -> str:
    states = [x for x in states if x not in ("not_applicable",)]
    if not states:
        return "not_applicable"
    order = RANK + ["decision_needed", "not_in_master", "review"]
    return max(states, key=lambda x: order.index(x) if x in order else len(order))


def assess(job_id: int, org_id: int, today: date | None = None) -> dict:
    from . import matching
    from .binding import equipment_words, same_equipment
    from .preparation import _role_slug, company_legal_form, latest_responses, snapshot_facts, tender_facts
    today = today or date.today()
    with session_scope() as s:
        job = s.get(Job, job_id)
        company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
        if not company or company.org_id != org_id or not tender or tender.org_id != org_id:
            raise ValueError("Workspace not in your organisation")
        tf = tender_facts(s, job.tender_id)
        close = ev.parse_date(tf["closing_date"].value) if "closing_date" in tf else None
        facts = [f for f in snapshot_facts(s, job) if f.review_status not in ("quarantined",)]
        us = units(s, company.id, facts)
        ents = {e.id: e for e in kgraph.entities(s, company.id)}
        company_entity = next(e for e in ents.values() if e.kind == "company")
        responses = latest_responses(s, job_id)
        structure = responses["bidder_structure"].value if "bidder_structure" in responses else None
        legal = company_legal_form(facts, company.name) or ""
        rows, check = obligations(s, job)
        decisions = {}
        for a in s.query(EvidenceAssessment).filter_by(job_id=job_id).order_by(EvidenceAssessment.id).all():
            decisions[a.obligation_key] = a
        forms = {}
        try:
            from .models import Answer, Field, Form
            for a, f, fm in (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                             .filter(Answer.job_id == job_id, Form.status == "active").all()):
                d = forms.setdefault(fm.title or fm.code, [0, 0])
                d[1] += 1
                d[0] += a.status in ("populated", "approved", "not_applicable", "out_of_scope")
        except Exception:  # noqa: BLE001
            pass

        live = [u for u in us if not u.get("duplicate_of") and not u.get("historical")]

        def doc_units(types, entity_ids):
            return [u for u in live if u["doc_type"] in types and u["entity_id"] in entity_ids]

        for r in rows:
            cl = r["clause"]
            r["chain"], r["components"], r["selected"], r["checks"] = [], [], [], []
            dec = decisions.get(r["key"])
            if cl["condition"] == "joint_venture":
                if structure == "joint_venture":
                    pass
                elif structure:
                    r.update(status="not_applicable", note=f"{company.name} bids as {structure.replace('_', ' ')} (your answer in Prepare) — applies to joint ventures only")
                    continue
                else:
                    r.update(status="decision_needed", note="Applies to joint ventures only: answer 'How are you participating?' in Prepare")
                    continue
            if cl["workflow"] and not cl["components"]:
                label = dict((k, l) for k, _, l in WORKFLOWS)[cl["workflow"]]
                note = label
                if cl["workflow"] == "forms":
                    hit = [(k, v) for k, v in forms.items() if _tokens(k) & _tokens(r["text"]) & {"tender", "questionnaire", "business", "confidential"}]
                    note += "; " + "; ".join(f"{k}: {v[0]} of {v[1]} fields prepared" for k, v in hit[:2]) if hit else ""
                if cl["workflow"] == "pricing":
                    from . import qs
                    ap = qs.approved_run(s, job_id)
                    note += f"; approved run {ap.id}" if ap else "; not approved yet"
                r.update(status="routed", note=note, workflow=cl["workflow"])
                if dec and dec.decision == "not_applicable":
                    r.update(status="not_applicable", note=dec.note)
                continue
            cat = r.get("category")
            if cat in ("personnel", "experience", "equipment", "financial"):
                _assess_criterion(s, r, company, company_entity, ents, us, facts, responses, close, today, tender, matching,
                                  equipment_words, same_equipment, _role_slug)
            elif cl["components"]:
                states = []
                for i, c in enumerate(cl["components"]):
                    if c.get("condition") == "sole_or_partnership" and legal and not re.search(r"sole|partnership", legal, re.I):
                        r["components"].append(dict(types=c["types"], status="not_applicable", note=f"{company.name} is a {legal}", units=[]))
                        states.append("not_applicable")
                        continue
                    judged = [(*_judge(u, cl, close, today), u) for u in doc_units(c["types"], {company_entity.id} | {
                        e.id for e in ents.values() if e.kind in ("company",)})]
                    st, note, u = _best(judged)
                    r["components"].append(dict(types=c["types"], alternatives=c["alternatives"], status=st,
                                                note=note or f"no {' or '.join(ev.TYPES[x][0] for x in c['types'])} in the Company Master or Vault",
                                                units=[j[2] for j in judged], best=u))
                    states.append(st)
                r["status"] = _worst(states)
                r["note"] = "; ".join(f"{' / '.join(ev.TYPES[x][0] for x in c['types'])}: {c['note']}" for c in r["components"])
            elif r.get("from_tender_text") and re.search(r"general\s+experience", r["text"], re.I):
                inc = next((u for u in live if u["doc_type"] == "certificate_of_incorporation" and u.get("issued_on")), None)
                if inc and close:
                    yrs = (close - _iso(inc["issued_on"])).days / 365.25
                    r["components"] = [dict(types=["certificate_of_incorporation"], status="supported" if yrs >= 10 else "partial",
                                            note=f"in business {yrs:.1f} years at closing (incorporated {inc['issued_on']}); "
                                                 "the tender scores years as a contractor", units=[inc], best=inc)]
                    r.update(status="review", note=r["components"][0]["note"] + " — record your review")
                else:
                    r.update(status="review", note="Years as a contractor: no dated incorporation certificate on file — record your review")
            elif r.get("calculation"):
                r.update(status="review", note=f"To be calculated: {r['calculation']} — record your review")
            else:
                r.update(status="review", note="This requirement does not name a document ONE STUDIO recognises: record your review")
            # a person's decision overrides, with its reason; it goes stale when the evidence it rested on changes
            fp = digest(r["key"], [(c.get("status"), (c.get("best") or {}).get("unit_key")) for c in r.get("components", [])], str(close))
            r["fingerprint"] = fp
            if dec and dec.decision == "not_applicable":
                r.update(status="not_applicable", note=f"{dec.note} — {dec.reviewed_by}")
            elif dec and dec.decision == "accepted":
                if dec.fingerprint == fp:
                    r.update(status="accepted", note=f"accepted by {dec.reviewed_by}: {dec.note}")
                else:
                    r["stale"] = f"{dec.reviewed_by}'s acceptance no longer matches the evidence — review again"
        counts: dict = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        docs_ready = all(r["status"] in ("verified", "accepted", "not_applicable", "routed") for r in rows) and bool(rows)
        people = sorted(e.name for e in ents.values() if e.kind == "person")
        return dict(job_id=job_id, company=company.name, company_id=company.id, tender=tender.title, closing=close, rows=rows, people=people,
                    counts=counts, check=check, units=us, docs_ready=docs_ready, structure=structure, legal_form=legal)


def _assess_criterion(s, r, company, company_entity, ents, us, facts, responses, close, today, tender, matching, equipment_words,
                      same_equipment, role_slug):
    cat, text = r["category"], r["text"]
    # in a criterion, "within the last 5 years" is about the projects (checked by the matching engine), not the age of
    # the completion certificate; documents are judged for holding, certification and validity only
    cl = dict(r["clause"], recency_months=None, categories=None)

    def evidence_for(entity, types, label):
        judged = [(*_judge(u, cl, close, today), u) for u in us if u["entity_id"] == entity.id and u["doc_type"] in types
                  and not u.get("duplicate_of") and not u.get("historical")]
        st, note, u = _best(judged)
        return dict(types=types, entity=entity.name, entity_id=entity.id, status=st,
                    note=note or f"no {label} for {entity.name}", units=[j[2] for j in judged], best=u)

    if cat == "personnel":
        key = f"key_personnel:{role_slug(r.get('subject') or '')}"
        chosen = responses.get(key)
        if not chosen:
            want = _tokens(r.get("subject") or "") - {"key", "staff", "proposed", "the", "firm"}
            alts = [(len(want & _tokens(k.split(":", 1)[1].replace("_", " "))), k) for k in responses if k.startswith("key_personnel:")]
            alts = [x for x in alts if x[0] >= max(1, len(want) - 1)]
            if alts:
                key = max(alts)[1]
                chosen = responses[key]
        if not chosen:
            answered = [k.split(":", 1)[1] for k in responses if k.startswith("key_personnel:")]
            r.update(status="decision_needed", choose_key=key, note=f"Choose the {r.get('subject')} ({key})" +
                     (f"; roles answered so far: {', '.join(answered)}" if answered else ""))
            return
        name = str(chosen.value)
        r["selected"] = [name]
        person = kgraph.find(s, company.id, "person", name)
        if not person:
            r.update(status="not_in_master", note=f"{name} (your choice) is not in the Company Master: upload their CV and certificates")
            return
        try:
            for row in matching.assess_people(r.get("subject") or "", text, r.get("rule") or {}, facts):
                if kgraph.norm(row.get("name", "")) == kgraph.norm(person.name) or len(_tokens(row.get("name", "")) & _tokens(person.name)) >= 2:
                    r["checks"] = row.get("checks") or []
                    break
        except Exception:  # noqa: BLE001
            pass
        comps = [evidence_for(person, ["cv"], "CV"), evidence_for(person, ["professional_certificate"], "academic / professional certificate")]
        r["components"] = comps
        r["status"] = _worst([c["status"] for c in comps])
        r["note"] = f"{person.name}: " + "; ".join(f"{ev.TYPES[c['types'][0]][0]}: {c['note']}" for c in comps)
    elif cat == "experience" and re.search(r"sub-?\s*contractor", f"{r.get('subject')} {text}", re.I):
        r.update(status="review", note="A nominated subcontractor's own NCA practising licence and projects: they are not "
                 "the bidder's evidence and are not in PAVICON's Company Master — attach the subcontractor's documents "
                 "and record your review".replace("PAVICON's", f"{company.name}'s"))
        r["components"] = [dict(types=["nca_practising"], entity=r.get("subject"), status="missing",
                                note="subcontractor's practising licence and two project completion certificates", units=[])]
    elif cat == "experience" and re.search(r"general\s+experience|practi[cs]ing\s+as\s+a\s+contractor|years\s+in\s+business", f"{r.get('subject')} {text}", re.I):
        inc = next((u for u in us if u["doc_type"] == "certificate_of_incorporation" and u.get("issued_on")
                    and not u.get("duplicate_of") and not u.get("historical")), None)
        m = re.search(r"(\d+)\s*years", text)
        need = int(m.group(1)) if m else 10
        inc_fact = next((f for f in facts if f.entity_type == "company" and f.attribute in
                         ("incorporation_date", "date_of_incorporation", "registration_date", "year_established", "year_of_incorporation")
                         and _iso(f.value) or (f.entity_type == "company" and f.attribute in ("year_established", "year_of_incorporation")
                                                and re.fullmatch(r"\s*(19|20)\d{2}\s*", str(f.value)))), None)
        if not inc and inc_fact and close:
            when = _iso(inc_fact.value) or date(int(str(inc_fact.value).strip()), 12, 31)
            yrs = (close - when).days / 365.25
            page = next((u for u in us if u["doc_type"] == "certificate_of_incorporation" and u["holding"] == "original"), None)
            st = ("supported" if page else "claim_only") if yrs >= need else "partial"
            c = dict(types=["certificate_of_incorporation"], entity=company.name, status=st, units=[page] if page else [], best=page,
                     note=f"{inc_fact.attribute.replace('_', ' ')} {inc_fact.value} (Company Master, p{inc_fact.page}): {yrs:.1f} years "
                          f"at closing vs {need} required" + ("" if page else "; the certificate itself is not on file"))
            r["components"], r["status"], r["note"] = [c], st, c["note"]
            return
        if inc and close:
            yrs = (close - _iso(inc["issued_on"])).days / 365.25
            st = "supported" if yrs >= need else "partial"
            c = dict(types=["certificate_of_incorporation"], entity=company.name, status=st, units=[inc], best=inc,
                     note=f"incorporated {inc['issued_on']}: {yrs:.1f} years at closing vs {need} required")
        else:
            inc_any = next((u for u in us if u["doc_type"] == "certificate_of_incorporation"), None)
            c = dict(types=["certificate_of_incorporation"], entity=company.name, status="dates_unknown" if inc_any else "missing",
                     units=[inc_any] if inc_any else [], best=inc_any,
                     note="the incorporation date is not read: confirm it on the certificate in the Vault" if inc_any else
                     "no certificate of incorporation on file")
        r["components"], r["status"], r["note"] = [c], c["status"], c["note"]
    elif cat == "experience":
        chosen = responses.get("experience_projects")
        names = [str(x) for x in (chosen.value if chosen and isinstance(chosen.value, list) else [])]
        if not names:
            r.update(status="decision_needed", note="Choose the projects to present in Prepare (experience_projects)")
            return
        r["selected"] = names
        need_award = bool(re.search(r"letter\s+of\s+award|award\s*/\s*contract|contract\s+agreement", text + " " + r.get("context", ""), re.I))
        m = re.search(r"(\d+)\s*No\.?\s*projects|(\d+)\s+(similar\s+)?(projects|contracts)", text, re.I)
        need = int(m.group(1) or m.group(2)) if m else int((r.get("rule") or {}).get("count") or len(names))
        comps, states = [], []
        for nm in names:
            p = kgraph.find(s, company.id, "project", nm)
            if not p:
                comps.append(dict(types=["completion_certificate"], entity=nm, status="not_in_master", note=f"{nm} is not in the Company Master", units=[]))
                states.append("not_in_master")
                continue
            for t in (["completion_certificate", "award_letter"] if need_award else ["completion_certificate"]):
                c = evidence_for(p, [t], ev.TYPES[t][0].lower())
                comps.append(c)
                states.append(c["status"])
        if len(names) < need:
            states.append("partial")
            r["shortfall"] = f"{len(names)} of {need} projects chosen"
        try:
            crit = s.get(Criterion, r["criterion_id"])
            for row in matching.assess_projects(facts, [crit], tender.title, close.year if close else None):
                if any(len(_tokens(row.get("name", "")) & _tokens(n)) >= 2 for n in names):
                    r["checks"] += [dict(c, criterion=f"{row['name']} — {c['criterion']}") for c in row.get("checks") or []]
        except Exception:  # noqa: BLE001
            pass
        r["components"] = comps
        r["status"] = _worst(states)
        r["note"] = (r.get("shortfall", "") + "; " if r.get("shortfall") else "") + "; ".join(
            f"{c['entity']} — {ev.TYPES[c['types'][0]][0]}: {c['note']}" for c in comps)
    elif cat == "equipment":
        item = r.get("subject") or ""
        rule = r.get("rule") or {}
        m = re.search(r"(\d+)\s*No\b|quantity[^0-9]{0,10}(\d+)", text, re.I)
        need = int(rule.get("quantity") or rule.get("count") or (m.group(1) or m.group(2) if m else 1) or 1)
        size = re.findall(r"\d+", re.sub(r"\b(19|20)\d{2}\b", "", item))
        assets = []
        for e in ents.values():
            if e.kind == "equipment" and same_equipment(e.name, item):
                es = re.findall(r"\d+", re.sub(r"\b(19|20)\d{2}\b", "", e.name))
                if size and es and set(size) != set(es):
                    continue  # a 10-ton roller is not a 20-ton roller
                assets.append(e)
        have = 0
        comps = []
        for a in assets:
            q = next((f.value for f in facts if f.attribute in ("quantity", "number", "units", "no") and kgraph.norm(f.entity_name) == kgraph.norm(a.name)), None)
            try:
                have += max(1, int(float(str(q).split()[0]))) if q else 1
            except ValueError:
                have += 1
            comps.append(evidence_for(a, ["equipment_ownership"], "logbook or hire agreement"))
        r["selected"] = [a.name for a in assets]
        states = [c["status"] for c in comps] or ["missing"]
        if have < need:
            states.append("partial")
            r["shortfall"] = f"{have} of {need} {item} in the Company Master"
        r["components"] = comps
        r["status"] = _worst(states)
        r["note"] = (r.get("shortfall", "") + "; " if r.get("shortfall") else "") + ("; ".join(f"{c['entity']}: {c['note']}" for c in comps) or f"no {item} in the Company Master")
    elif cat == "financial" and re.search(r"financial\s+resources|line\s+of\s+credit|lines\s+of\s+credit|overdraft|cash\s+in\s+hand|cash\s+flow", f"{r.get('subject')} {text}", re.I):
        found = [u for u in us if u["doc_type"] in ("bank_facility", "bank_statement") and not u.get("duplicate_of") and not u.get("historical")]
        judged = [(*_judge(u, cl, close, today), u) for u in found]
        st, note, u = _best(judged)
        specific = bool(re.search(r"specific\s+to\s+the\s+project", text + " " + r.get("context", ""), re.I))
        c = dict(types=["bank_facility", "bank_statement"], entity=company.name, status=st, units=[j[2] for j in judged], best=u,
                 note=(note or "no bank facility letter or bank statement on file") +
                 ("; the tender requires a line of credit / overdraft specific to this project" if specific else ""))
        r["components"], r["status"], r["note"] = [c], st, c["note"]
    elif cat == "financial" and re.search(r"ebitda|debt\s+profile|interest\s+cover", f"{r.get('subject')} {text}", re.I):
        r.update(status="review", calculation=True,
                 note="Calculated from the audited statements (EBITDA / interest for each year): see the audited-years "
                      "requirement for the pages; record your review of the calculation")
    elif cat == "financial":
        ctx = re.search(r"(20\d{2})\s*,\s*(20\d{2})\s*,?\s*(?:and|&)\s*(20\d{2})", text + " " + r.get("context", ""))
        years = sorted(set(ctx.groups())) if ctx else sorted(set(re.findall(r"\b(20[0-3]\d)\b", text)))
        if not years:
            from .preparation import financial_years_required, tender_facts
            n = financial_years_required(tender_facts(s, tender.id)) or 3
            last = (close.year - 1) if close else date.today().year - 1
            years = [str(y) for y in range(last - n + 1, last + 1)]
        comps, states = [], []
        for y in years:
            p = next((e for e in ents.values() if e.kind == "financial_period" and e.key == y), None)
            if not p:
                comps.append(dict(types=["audited_accounts"], entity=y, status="missing", note=f"no {y} figures or statements", units=[]))
                states.append("missing")
                continue
            c = evidence_for(p, ["audited_accounts"], f"audited statements for {y}")
            comps.append(c)
            states.append(c["status"])
        r["selected"] = years
        r["components"] = comps
        r["status"] = _worst(states)
        r["note"] = "; ".join(f"{c['entity']}: {c['note']}" for c in comps)


# ================================================================== decisions, requests, resolver, manifest

def decide(job_id: int, org_id: int, user: str | None, obligation_key: str, decision: str, note: str) -> None:
    if decision not in ("accepted", "not_applicable", "withdrawn"):
        raise ValueError("Unknown decision")
    if not note.strip():
        raise ValueError("Give the reason: a decision without its reason cannot be relied on")
    a = assess(job_id, org_id)
    r = next((x for x in a["rows"] if x["key"] == obligation_key), None)
    if not r:
        raise ValueError("That requirement is no longer in the register")
    with session_scope() as s:
        unit_ids = [c["best"].get("unit_id") for c in r.get("components", []) if c.get("best") and c["best"].get("unit_id")]
        refs = []
        for c in r.get("components", []):
            b = c.get("best")
            if decision == "accepted" and b and b.get("document_id"):
                d = s.get(Document, b["document_id"])
                e = EvidenceRef(org_id=org_id, kind="document", title=(d.filename if d else "")[:500], document_id=b["document_id"],
                                path=d.path if d else None, sha256=d.sha256 if d else None, as_of=b.get("issued_on"), captured_by=user,
                                excerpt=f"pages {b.get('page_from')}–{b.get('page_to')}: {ev.TYPES.get(b['doc_type'], (b['doc_type'],))[0]}")
                s.add(e)
                s.flush()
                refs.append(e.id)
        s.add(EvidenceAssessment(org_id=org_id, job_id=job_id, obligation_key=obligation_key, decision=decision, unit_ids=unit_ids,
                                 evidence_ref_ids=refs, fingerprint=r["fingerprint"], note=note.strip(), reviewed_by=user))


def _ask(c: dict, clause: dict) -> str:
    t = c["types"][0]
    label = ev.TYPES.get(t, (t,))[0]
    who = f" — {c['entity']}" if c.get("entity") else ""
    if c["status"] == "claim_only":
        return f"{'Certified copy' if clause.get('certified') else 'Copy'} of the {label}{who} (the Company Master has its details, not the document)"
    if c["status"] in ("needs_certified_copy", "certification_unknown"):
        return f"Certified copy of the {label}{who} (certified by a Commissioner for Oaths)"
    if c["status"] in ("expired", "expires_before_closing", "too_old", "issued_after_closing"):
        return f"Current {label}{who}"
    if c["status"] in ("dates_unknown", "category_mismatch"):
        return f"{label}{who}: confirm its dates / category in the Vault"
    return f"{label}{who}"


def sync_requests(job_id: int, org_id: int, assessed: dict | None = None) -> list[EvidenceObligationRequest]:
    """One request per gap in one component of one obligation; history kept. Resolved only by positive evidence
    (verified, accepted) or a recorded not-applicable decision — never by an upload alone."""
    a = assessed or assess(job_id, org_id)
    want, good = {}, set()
    for r in a["rows"]:
        comps = r.get("components") or []
        good.add(digest(job_id, r["key"], "shortfall"))  # resolved when no shortfall is asked for below
        if r["status"] in ("accepted", "not_applicable", "verified", "routed"):
            good.update(digest(job_id, r["key"], i, c.get("entity")) for i, c in enumerate(comps))
            good.add(digest(job_id, r["key"], "whole"))
            continue
        for i, c in enumerate(comps):
            k = digest(job_id, r["key"], i, c.get("entity"))
            if c["status"] in GAP:
                want[k] = (r, c, _ask(c, r["clause"]))
            elif c["status"] in GOOD or c["status"] == "not_applicable":
                good.add(k)
        if not comps and r["status"] in ("decision_needed", "not_in_master", "missing"):
            doc = r["note"]
            if r.get("category") == "equipment":
                need = (r.get("rule") or {}).get("quantity") or (re.search(r"(\d+)\s*(?:No\b)?\s*$", r["text"]) or [None, 1])[1]
                doc = f"Logbooks or hire agreements — {r.get('subject')} ({need} No)"
            want[digest(job_id, r["key"], "whole")] = (r, dict(types=["company_profile"], status=r["status"]), doc)
        if r.get("shortfall") and comps:  # some found, not enough: ask for the rest
            label = f"Logbooks or hire agreements — {r.get('subject')}" if r.get("category") == "equipment" else f"More projects — {r.get('subject')}"
            want[digest(job_id, r["key"], "shortfall")] = (r, dict(types=["company_profile"], status="partial", note=r["shortfall"]),
                                                          f"{label}: {r['shortfall']}")
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        have = {q.request_key: q for q in s.query(EvidenceObligationRequest).filter_by(job_id=job_id).all()}
        for k, (r, c, doc) in want.items():
            q = have.get(k)
            reason = f"{r['label']}: {c.get('note') or r.get('note') or ''}"[:2000]
            if q is None:
                q = EvidenceObligationRequest(org_id=org_id, job_id=job_id, request_key=k, obligation_key=r["key"], document=doc[:300],
                                              reason=reason, label=r["label"][:60])
                s.add(q)
                s.flush()
                s.add(EvidenceRequestEvent(request_id=q.id, status="open", actor="ONE STUDIO", note=reason[:500]))
            else:
                q.document, q.reason = doc[:300], reason
                if q.status in ("resolved", "review_required"):
                    q.status, q.updated_at = "open", now
                    s.add(EvidenceRequestEvent(request_id=q.id, status="open", actor="ONE STUDIO", note="the gap is back: " + reason[:400]))
        for k, q in have.items():
            if k in want:
                continue
            if k in good and q.status != "resolved":
                q.status, q.updated_at = "resolved", now
                s.add(EvidenceRequestEvent(request_id=q.id, status="resolved", actor="ONE STUDIO", note="the evidence now satisfies the requirement"))
            elif k not in good and q.status not in ("resolved", "review_required"):
                q.status, q.updated_at = "review_required", now
                s.add(EvidenceRequestEvent(request_id=q.id, status="review_required", actor="ONE STUDIO",
                                           note="no longer in the register as it stands — check before closing it"))
    with session_scope() as s:
        rows = s.query(EvidenceObligationRequest).filter_by(job_id=job_id).order_by(EvidenceObligationRequest.document,
                                                                                  EvidenceObligationRequest.id).all()
        s.expunge_all()
        return rows


def update_request(job_id: int, rid: int, status: str, note: str, user: str | None) -> None:
    if status not in ("open", "requested", "received"):
        raise ValueError("A request is resolved by the evidence, not by hand")
    with session_scope() as s:
        q = s.get(EvidenceObligationRequest, rid)
        if not q or q.job_id != job_id:
            raise ValueError("Request not found")
        q.status, q.note, q.updated_by, q.updated_at = status, note.strip() or q.note, user, datetime.now(timezone.utc)
        s.add(EvidenceRequestEvent(request_id=q.id, status=status, note=note.strip() or None, actor=user))


def resolve_ref(s, org_id: int, ref, job_id: int | None = None) -> dict:
    """What a reference points at, checked: unit:<id>, an evidence_ref id, fact:<id>, doc:<id>:p<n>. A reference is
    provenance, not approval; documents are checked against their stored hash."""
    def own_doc(d):
        owner = s.get(Company, d.owner_id) if d.owner_type in ("company", "company_section") else s.get(Tender, d.owner_id)
        if not owner or owner.org_id != org_id:
            raise ValueError("Source outside your organisation")
        if d.sha256 and len(d.sha256) == 64 and d.owner_type == "company" and _file_sha(d.path) not in (None, d.sha256):
            raise ValueError("Source file changed since it was read")
        return d
    m = re.fullmatch(r"unit:(\d+)", str(ref))
    if m:
        u = s.get(EvidenceUnit, int(m.group(1)))
        if not u or u.org_id != org_id:
            raise ValueError("Evidence not found")
        d = own_doc(s.get(Document, u.document_id)) if u.document_id else None
        return dict(kind="evidence_unit", id=u.id, revision=u.revision, status=u.status, document_id=u.document_id,
                    page_from=u.page_from, page_to=u.page_to, sha256=d.sha256 if d else None, holding=u.holding, certified=u.certified)
    if isinstance(ref, int) or str(ref).isdigit():
        e = s.get(EvidenceRef, int(ref))
        if not e or not (e.org_id == org_id or (e.org_id is None and e.kind == "web_page")):
            raise ValueError("Reference outside your organisation")
        if e.document_id:
            own_doc(s.get(Document, e.document_id))
        return dict(kind=e.kind, id=e.id, document_id=e.document_id, url=e.url, excerpt=e.excerpt, sha256=e.sha256)
    m = re.fullmatch(r"fact:(\d+)", str(ref))
    if m:
        f = s.get(CompanyFact, int(m.group(1)))
        if not f or s.get(Company, f.company_id).org_id != org_id:
            raise ValueError("Fact outside your organisation")
        return dict(kind="fact", id=f.id, entity=f.entity_name, attribute=f.attribute, value=f.value, document_id=f.document_id,
                    page=f.page, excerpt=f.excerpt, verified_quote=f.verified_quote)
    m = re.fullmatch(r"doc:(\d+):p(\d+)", str(ref))
    if m:
        d = own_doc(s.get(Document, int(m.group(1))))
        return dict(kind="page", document_id=d.id, page=int(m.group(2)), sha256=d.sha256)
    raise ValueError("Unsupported reference")


def manifest(job_id: int, org_id: int) -> dict:
    """The exact original pages the response relies on, per requirement, and what is still outstanding. Submission
    Studio assembles from this; it is a working manifest until every requirement is verified."""
    a = assess(job_id, org_id)
    with session_scope() as s:
        docs = {d.id: d for d in s.query(Document).filter(Document.id.in_({u["document_id"] for u in a["units"] if u.get("document_id")} or {0})).all()}
    items, outstanding = [], []
    for r in a["rows"]:
        used = [c["best"] for c in r.get("components", []) if c.get("best") and c["status"] in GOOD | {"needs_certified_copy"}]
        if r["status"] in ("verified", "accepted", "supported") and used:
            for u in used:
                d = docs.get(u.get("document_id"))
                items.append(dict(requirement=r["label"], text=r["text"][:200], status=r["status"], entity=u["entity_name"],
                                  document=ev.TYPES.get(u["doc_type"], (u["doc_type"],))[0], document_id=u.get("document_id"),
                                  file=d.filename if d else None, sha256=d.sha256 if d else None, pages=[u.get("page_from"), u.get("page_to")],
                                  holding=u["holding"], certified=u.get("certified"), confirmed=u.get("confirmed", False)))
        elif r["status"] not in ("not_applicable",):
            outstanding.append(dict(requirement=r["label"], status=r["status"], note=r.get("note", "")[:400]))
    return dict(job_id=job_id, closing=str(a["closing"]) if a["closing"] else None, documents_ready=a["docs_ready"],
                ready=False, items=items, outstanding=outstanding,
                note="Working manifest: 'ready' stays false until forms, pricing, tender security and submission are complete")


def choose_person(job_id: int, org_id: int, user: str | None, key: str, name: str) -> None:
    """Record the customer's choice for a role the tender evaluates but Prepare did not ask (e.g. the Kajiado Project
    Manager): a Tender Response Master answer like any other, with its own question and revision."""
    from .models import Question, Response
    from .preparation import latest_responses
    if not re.fullmatch(r"key_personnel:[a-z0-9_]{1,60}", key or ""):
        raise ValueError("Unknown role")
    with session_scope() as s:
        job = s.get(Job, job_id)
        if not job or s.get(Company, job.company_id).org_id != org_id:
            raise ValueError("Workspace not in your organisation")
        if not kgraph.find(s, job.company_id, "person", name):
            raise ValueError(f"{name} is not in the Company Master")
        q = s.query(Question).filter_by(job_id=job_id, question_key=key).first()
        if not q:
            role = key.split(":", 1)[1].replace("_", " ")
            q = Question(job_id=job_id, question_key=key, stage="B", group="Key personnel", text=f"Who is the {role}?",
                         answer_type="person", decision_authority="confirmation", status="confirmed",
                         help_text="Asked by the Evidence Manager: the tender evaluates this role.")
            s.add(q)
            s.flush()
        prev = latest_responses(s, job_id).get(key)
        s.add(Response(job_id=job_id, question_id=q.id, question_key=key, value=name, respondent=(user or "customer")[:120],
                       revision=(prev.revision + 1) if prev else 1))
