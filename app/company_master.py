"""ONE STUDIO build 3b — C: the Company Master as a product (the contractor's digital identity).

One view over what ONE STUDIO knows about a company, whatever documents it came from: who the company is, who owns and
runs it, its people, projects, assets, financial years, certificates and licences, the original pages behind each, what
the documents disagree on, and what is missing. It is the structure a company profile could be generated from.
Nothing here reads documents or calls a model: it arranges the facts, entities, relationships and evidence units.
"""
from . import evidence as ev
from . import evidence_intel as ei
from . import kgraph
from .models import CompanyFact, Document

SECTIONS = [("company", "Identity"), ("certificate", "Certificates and licences"), ("person", "People"),
            ("project", "Projects"), ("equipment", "Equipment and assets"), ("financial_period", "Financial history"),
            ("organisation", "Other organisations"), ("bank", "Banks"), ("contact", "Contacts"), ("other", "Other")]
# what a contractor's master normally holds, whatever documents it came from
CORE = ["certificate_of_incorporation", "kra_pin", "tax_compliance", "cr12", "nca_registration", "nca_practising"]
PRED_LABEL = {"has_director": "Director", "has_shareholder": "Shareholder", "employs": "Personnel", "holds_qualification": "Qualification",
              "holds_certificate": "Holds", "participated_in": "Worked on", "executed": "Executed", "owns_or_accesses": "Owns / has access to",
              "reports_period": "Reports"}


def _edit1(a: str, b: str) -> bool:
    """Two name words one keystroke apart (Kangi / Kanyi)."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    a, b = (a, b) if len(a) < len(b) else (b, a)
    return any(a == b[:i] + b[i + 1:] for i in range(len(b)))


def view(s, company_id: int) -> dict:
    """Call kgraph.derive_relationships(company_id) first (outside this session)."""
    facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all() if f.review_status != "quarantined"]
    by_e = kgraph.facts_by_entity(s, company_id, facts)
    ents = {e.id: e for e in kgraph.entities(s, company_id)}
    us = ei.units(s, company_id, facts)
    units_by: dict = {}
    for u in us:
        units_by.setdefault(u["entity_id"], []).append(u)
        if u.get("certificate_entity_id"):
            units_by.setdefault(u["certificate_entity_id"], []).append(u)
    rels = kgraph.relationships(s, company_id)
    rel_by: dict = {}
    for r in rels:
        rel_by.setdefault(r.subject_id, []).append(r)
        if r.object_id:
            rel_by.setdefault(r.object_id, []).append(r)
    docs = {d.id: d for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id).all()}
    company = next(e for e in ents.values() if e.kind == "company")
    sections = []
    for kind, title in SECTIONS:
        items = []
        for e in sorted((e for e in ents.values() if e.kind == kind), key=lambda e: e.name):
            fs = sorted(by_e.get(e.id, []), key=lambda f: (f.attribute, f.id))
            links = []
            for r in rel_by.get(e.id, []):
                if r.subject_id == e.id and r.object_id is None:
                    links.append((PRED_LABEL.get(r.predicate, r.predicate), r.value, None))
                elif r.subject_id == e.id and r.object_id in ents:
                    links.append((PRED_LABEL.get(r.predicate, r.predicate), ents[r.object_id].name, r.object_id))
                elif r.object_id == e.id and r.subject_id in ents and r.subject_id != company.id:
                    links.append(({"participated_in": "Team", "has_director": "Director of", "holds_certificate": "Held by"}
                                  .get(r.predicate, PRED_LABEL.get(r.predicate, r.predicate)), ents[r.subject_id].name, r.subject_id))
                elif r.object_id == e.id and r.subject_id == company.id and kind != "company":
                    links.append((PRED_LABEL.get(r.predicate, r.predicate), company.name, company.id))
            mine = [u for u in units_by.get(e.id, []) if not u.get("duplicate_of")]
            if kind == "company":
                mine = []  # the company's documents are listed under certificates and licences
            items.append(dict(entity=e, facts=fs, links=links, units=mine,
                              originals=sum(1 for u in mine if u["holding"] == "original"),
                              verified=sum(1 for f in fs if f.review_status == "verified")))
        if kind == "certificate":
            # documents the company holds that no certificate entity accounts for (read from the page)
            loose = [u for u in units_by.get(company.id, []) if not u.get("duplicate_of") and not u.get("certificate_entity_id")]
            for u in loose:
                items.append(dict(entity=None, label=ev.TYPES.get(u["doc_type"], (u["doc_type"],))[0], facts=[], links=[], units=[u],
                                  originals=int(u["holding"] == "original"), verified=0))
        if items:
            sections.append(dict(kind=kind, title=title, rows=items))
    held = {u["doc_type"] for u in units_by.get(company.id, []) if u["holding"] == "original" and not u.get("historical")}
    gaps = []
    for t in CORE:
        if t not in held:
            claim = any(u["doc_type"] == t for u in units_by.get(company.id, []))
            gaps.append(f"{ev.TYPES[t][0]}: {'known from the Company Master, the document itself is not on file' if claim else 'not on file'}")
    for e in ents.values():
        if e.kind in ("person", "project", "equipment", "financial_period"):
            mine = units_by.get(e.id, [])
            if mine and not any(u["holding"] == "original" for u in mine):
                gaps.append(f"{e.name}: {mine[0]['why'].split(': ', 1)[-1]}")
    for u in us:
        if u["holding"] == "original" and not u.get("historical") and not u.get("duplicate_of"):
            rule = ev.TYPES.get(u["doc_type"], (None, None, None, None))[3]
            if rule is not None and not u.get("expires_on"):
                gaps.append(f"{ev.TYPES[u['doc_type']][0]} ({u['entity_name']}): dates not read — confirm them in the evidence library")
    renewals = [u for u in us if u.get("historical")]
    from .binding import _name_tokens
    people = [e for e in ents.values() if e.kind == "person"]
    maybe = []
    for i, a in enumerate(people):
        for b in people[i + 1:]:
            ta, tb = _name_tokens(a.name), _name_tokens(b.name)
            shared = ta & tb
            rest = (ta | tb) - shared
            close = len(rest) == 2 and _edit1(*sorted(rest))
            if (ta and ta == tb) or (len(shared) >= 2 and (not rest or close)):
                maybe.append(dict(a=a, b=b, why="same names in a different order" if ta == tb else
                                  "one name differs by a letter" if close else "two names shared"))
    dupes = [u for u in us if u.get("duplicate_of") and u["duplicate_of"] != "original"]
    return dict(sections=sections, conflicts=kgraph.conflicts(s, company_id), gaps=gaps, docs=docs, nfacts=len(facts),
                nentities=len(ents), nrels=len(rels), nunits=len(us), originals=sum(1 for u in us if u["holding"] == "original"),
                renewals=renewals, duplicates=dupes, company_entity=company, maybe_same=maybe)
