"""ONE STUDIO build 3b — A: canonical entity identity and the relationship contract.

The Company Master is a versioned, source-linked fact store (CompanyFact). This module gives every thing those facts
describe a permanent identity (Entity) and records which entity each fact is about (FactEntity), without rewriting a
single fact. Identity uses the engine's own reconciliation rules — nothing new is guessed:

    company        extraction.canon_company  ('PAVICON (K) LIMITED' == 'Pavicon (K) Ltd' == 'PA VICON (K) LIMITED')
    person         binding.person_clusters   (names merge only with corroborating evidence)
    equipment      the full name, sizes included (a 10-ton and a 20-ton roller are two assets; matching to a tender
                   item still uses binding.same_equipment)
    certificate    one instance per certificate number (two tax compliance certificates are two entities)
    financial year the year
    project, other the normalised name

Ids are stable: a fact keeps its entity; a new fact joins an existing entity through its aliases before a new one is
created. Relationships use a fixed vocabulary (PREDICATES) and record the facts they rest on.
"""
import re
from datetime import datetime, timezone

from .db import session_scope
from .models import Company, CompanyFact, Entity, EntityAlias, FactEntity, Relationship

KINDS = ("company", "organisation", "person", "project", "equipment", "certificate", "financial_period", "bank", "contact", "other")

# The relationship contract: predicate -> (subject kind(s), object kind(s) or "value")
PREDICATES = {
    "has_director": ("company", "person"),
    "has_shareholder": ("company", "person|organisation"),
    "employs": ("company", "person"),
    "holds_qualification": ("person", "value"),
    "holds_certificate": ("company|person", "certificate"),
    "participated_in": ("person", "project"),
    "executed": ("company", "project"),
    "owns_or_accesses": ("company", "equipment"),
    "reports_period": ("company", "financial_period"),
}
QUAL_ATTRS = ("qualification", "qualifications", "academic_qualifications", "professional_qualifications", "degree",
              "professional_registration", "registration_body")
ORG_WORDS = re.compile(r"\b(ltd|limited|plc|llp|company|co\.|corporation|holdings|enterprises|investments)\b", re.I)


def norm(v: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (v or "").lower()).strip()[:300]


def _year(v: str) -> str | None:
    m = re.findall(r"(?:19|20)\d{2}", v or "")
    return m[-1] if m else None


def kind_of(f: CompanyFact) -> str:
    t = (f.entity_type or "other").lower()
    if t == "shareholder":
        return "organisation" if ORG_WORDS.search(f.entity_name or "") else "person"
    return t if t in KINDS else "other"


def _cert_type(name: str) -> str:
    from .evidence import TYPES, NAME_HINTS
    for k, (_, rx, _, _) in TYPES.items():
        if re.search(rx, name or "", re.I) or (k in NAME_HINTS and re.search(NAME_HINTS[k], name or "", re.I)):
            return k
    return "certificate"


def keys_for(facts: list, company: Company) -> dict:
    """fact id -> (kind, key, display name, method) using the engine's reconciliation rules."""
    from .binding import person_clusters
    from .extraction import canon_company
    canon_people, _ = person_clusters(facts)
    cert_numbers: dict = {}
    for f in facts:
        if (f.entity_type or "") == "certificate" and (f.attribute or "").lower() in ("certificate_number", "number", "reference",
                                                                                     "registration_number", "licence_number"):
            cert_numbers.setdefault((f.entity_name.strip(), f.document_id), norm(f.value))
    me = canon_company(company.name)
    out = {}
    for f in facts:
        k, name = kind_of(f), (f.entity_name or "").strip()
        if k in ("company", "organisation"):
            c = canon_company(name)
            bidder = not name or c == me or (k == "company" and c and (c in me or me in c))
            out[f.id] = ("company", "company", company.name, "company") if bidder else ("organisation", c or norm(name), name, "key")
        elif k == "person":
            c = canon_people.get(name, name)
            out[f.id] = ("person", norm(c), c, "cluster" if c != name else "key")
        elif k == "certificate":
            # one instance per certificate number: a renewed TCC (new number) is a new entity; the same certificate
            # read from a profile and from its own file (same number) is one entity with two sources
            # a fact without its own number borrows one only when the name has exactly one number anywhere: with
            # several (renewals) it stays with its own document's certificate instead of guessing
            known = {v for (n, _), v in cert_numbers.items() if n == name}
            num = cert_numbers.get((name, f.document_id)) or (next(iter(known)) if len(known) == 1 else None)
            out[f.id] = ("certificate", f"{_cert_type(name)}:{num or norm(name)}"[:300], name, "key")
        elif k == "financial_period":
            y = _year(name) or _year(f.value) or norm(name)
            out[f.id] = ("financial_period", y, y if y and y.isdigit() else name, "key")
        else:
            out[f.id] = (k, norm(name), name, "key")
    return out


def sync_entities(company_id: int) -> dict:
    """Give every current fact of a company an entity. Idempotent; existing assignments never move. Safe when two
    workers run it at once: the unique indexes reject the second writer, which then reads what the first wrote."""
    from sqlalchemy.exc import IntegrityError
    try:
        return _sync_entities(company_id)
    except IntegrityError:
        return _sync_entities(company_id)


def _sync_entities(company_id: int) -> dict:
    with session_scope() as s:
        company = s.get(Company, company_id)
        facts = s.query(CompanyFact).filter_by(company_id=company_id).all()  # all versions: history keeps its entity too
        have = {fe.fact_id: fe.entity_id for fe in
                s.query(FactEntity).filter(FactEntity.fact_id.in_([f.id for f in facts])).all()} if facts else {}
        every = {e.id: e for e in s.query(Entity).filter_by(company_id=company_id).all()}
        live = live_ids(s, company_id)
        ents = {(e.kind, e.key): e for e in every.values() if not e.merged_into}
        for e in every.values():  # a key that belonged to a merged entity now leads to the entity it was merged into
            if e.merged_into:
                ents.setdefault((e.kind, e.key), every.get(live.get(e.id, e.id), e))
        alias = {}
        for a, e in (s.query(EntityAlias, Entity).join(Entity, EntityAlias.entity_id == Entity.id)
                     .filter(Entity.company_id == company_id).all()):
            alias[(e.kind, a.norm)] = every.get(live.get(e.id, e.id), e)
        if ("company", "company") in ents and ents[("company", "company")].name != company.name:
            ents[("company", "company")].name = company.name[:400]  # the company is named from its documents
        if ("company", "company") not in ents:
            e = Entity(company_id=company_id, kind="company", key="company", name=company.name)
            s.add(e)
            s.flush()
            ents[("company", "company")] = e
            s.add(EntityAlias(entity_id=e.id, name=company.name, norm=norm(company.name)))
        todo = [f for f in facts if f.id not in have]
        keys = keys_for(facts, company) if todo else {}
        made = linked = 0
        for f in todo:
            kind, key, name, method = keys[f.id]
            numbered = kind == "certificate" and key.split(":", 1)[-1] != norm(f.entity_name)
            # a numbered certificate joins only the entity with its number: a renewed TCC is a new certificate
            # a certificate is an instance: it joins only by its key (number, or name when it has none), never by a
            # name alias — "Tax Compliance Certificate" is the name of every TCC the company ever held
            e = ents.get((kind, key)) or (None if numbered or kind == "certificate" else alias.get((kind, norm(f.entity_name))))
            if e is None:
                e = Entity(company_id=company_id, kind=kind, key=key, name=(name or f.entity_name or kind)[:400])
                s.add(e)
                s.flush()
                ents[(kind, key)] = e
                made += 1
            elif e.key != key and method != "company":
                method = "alias"
            n = norm(f.entity_name)
            if (kind, n) not in alias and n:
                s.add(EntityAlias(entity_id=e.id, name=(f.entity_name or "")[:400], norm=n,
                                  source="cluster" if method == "cluster" else "fact"))
                alias[(kind, n)] = e
            s.add(FactEntity(fact_id=f.id, entity_id=e.id, method=method))
            linked += 1
        return {"entities_created": made, "facts_linked": linked, "entities": len(ents)}


def live_ids(s, company_id: int) -> dict:
    """entity id -> the id it resolves to after audited merges (itself when not merged)."""
    merged = {e.id: e.merged_into for e in s.query(Entity).filter(Entity.company_id == company_id, Entity.merged_into.isnot(None)).all()}

    def follow(i):
        seen = set()
        while i in merged and i not in seen:
            seen.add(i)
            i = merged[i]
        return i
    return {i: follow(i) for i in merged}


def entity_of_facts(s, fact_ids: list[int]) -> dict:
    """fact id -> live entity id. Facts never move: a merged entity keeps its facts; readers follow the merge."""
    if not fact_ids:
        return {}
    rows = s.query(FactEntity, Entity.company_id).join(Entity, Entity.id == FactEntity.entity_id).filter(FactEntity.fact_id.in_(fact_ids)).all()
    out, maps = {}, {}
    for fe, cid in rows:
        if cid not in maps:
            maps[cid] = live_ids(s, cid)
        out[fe.fact_id] = maps[cid].get(fe.entity_id, fe.entity_id)
    return out


def merge_entities(company_id: int, keep_id: int, merge_id: int, actor: str, reason: str) -> None:
    """An audited decision that two identities are the same (the later document proves it). The merged entity points at
    the kept one; its facts, aliases and history stay where they are, so every past reference still resolves."""
    from .models import EntityMerge
    if not (actor or "").strip() or not (reason or "").strip():
        raise ValueError("A merge needs the person making it and the reason")
    with session_scope() as s:
        keep, gone = s.get(Entity, keep_id), s.get(Entity, merge_id)
        if not keep or not gone or keep.company_id != company_id or gone.company_id != company_id or keep_id == merge_id:
            raise ValueError("Both must be entities of this company")
        if keep.kind != gone.kind:
            raise ValueError(f"A {gone.kind} cannot be merged into a {keep.kind}")
        if keep.merged_into or gone.merged_into:
            raise ValueError("One of them is already merged")
        gone.merged_into = keep.id
        for a in s.query(EntityAlias).filter_by(entity_id=gone.id).all():
            if not s.query(EntityAlias).filter_by(entity_id=keep.id, norm=a.norm).first():
                s.add(EntityAlias(entity_id=keep.id, name=a.name, norm=a.norm, source="merge"))
        s.add(EntityMerge(company_id=company_id, kept_id=keep.id, merged_id=gone.id, action="merge", reason=reason.strip(), actor=actor))
    derive_relationships(company_id)


def unmerge_entity(company_id: int, merged_id: int, actor: str, reason: str) -> None:
    from .models import EntityMerge
    if not (actor or "").strip() or not (reason or "").strip():
        raise ValueError("An unmerge needs the person making it and the reason")
    with session_scope() as s:
        gone = s.get(Entity, merged_id)
        if not gone or gone.company_id != company_id or not gone.merged_into:
            raise ValueError("That entity is not merged")
        s.add(EntityMerge(company_id=company_id, kept_id=gone.merged_into, merged_id=gone.id, action="unmerge", reason=reason.strip(), actor=actor))
        s.query(EntityAlias).filter_by(entity_id=gone.merged_into, source="merge").filter(
            EntityAlias.norm.in_([a.norm for a in s.query(EntityAlias).filter_by(entity_id=gone.id).all()])).delete(synchronize_session=False)
        gone.merged_into = None
    derive_relationships(company_id)


def entities(s, company_id: int, kind: str | None = None) -> list[Entity]:
    q = s.query(Entity).filter_by(company_id=company_id, merged_into=None)
    return (q.filter_by(kind=kind) if kind else q).order_by(Entity.kind, Entity.name).all()


def facts_by_entity(s, company_id: int, facts: list | None = None) -> dict:
    """entity id -> current facts (the Company Master as it stands, or a job's snapshot when facts are given)."""
    facts = facts if facts is not None else s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
    m = entity_of_facts(s, [f.id for f in facts])
    out: dict = {}
    for f in facts:
        if f.id in m:
            out.setdefault(m[f.id], []).append(f)
    return out


def find(s, company_id: int, kind: str, name: str) -> Entity | None:
    """An entity by any of its names (exact normalised alias), e.g. the person PAVICON selected as Project Manager."""
    n = norm(name)
    hit = (s.query(Entity).join(EntityAlias, EntityAlias.entity_id == Entity.id)
           .filter(Entity.company_id == company_id, Entity.kind == kind, EntityAlias.norm == n, Entity.merged_into.is_(None)).first())
    if hit or kind != "person":
        return hit
    from .binding import _name_tokens  # a person named with fewer/more words: two shared name words, one candidate only
    want = _name_tokens(name)
    cands = [e for e in entities(s, company_id, "person") if len(_name_tokens(e.name) & want) >= 2]
    return cands[0] if len(cands) == 1 else None


# ------------------------------------------------------------------ relationships (the contract, materialised)

def derive_relationships(company_id: int) -> dict:
    """Materialise the relationship contract from current facts with the engine's binding functions. A relationship
    that no longer holds is marked superseded (never deleted); one that holds again is reactivated."""
    from .binding import directors, person_projects
    sync_entities(company_id)
    with session_scope() as s:
        facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
                 if f.review_status != "quarantined"]
        fe = entity_of_facts(s, [f.id for f in facts])
        by_e: dict = {}
        for f in facts:
            if f.id in fe:
                by_e.setdefault(fe[f.id], []).append(f)
        ents = {e.id: e for e in entities(s, company_id)}
        company = next(e for e in ents.values() if e.kind == "company")
        want: dict = {}

        def add(subj, pred, obj=None, value=None, fids=()):
            k = (subj, pred, obj, (value or "")[:500] if obj is None else None)
            want.setdefault(k, set()).update(fids)

        dir_rows, _, _ = directors(facts)
        directors_named = {r["Names of Director"] for r in dir_rows}
        for eid, fs in by_e.items():
            e = ents.get(eid)
            if not e:
                continue
            ids = [f.id for f in fs]
            if e.kind == "person":
                roles = " ".join(str(f.value) for f in fs if f.attribute in ("role", "designation", "position")).lower()
                if e.name in directors_named or "director" in roles:
                    add(company.id, "has_director", eid, fids=ids)
                if any(f.entity_type == "shareholder" or f.attribute in ("shares", "shares_held", "share_percentage") for f in fs):
                    add(company.id, "has_shareholder", eid, fids=ids)
                if roles and not re.fullmatch(r"\s*(director|shareholder|chair\w*)\s*", roles):
                    add(company.id, "employs", eid, fids=ids)
                for f in fs:
                    if f.attribute in QUAL_ATTRS and f.value:
                        add(eid, "holds_qualification", value=str(f.value), fids=[f.id])
                rows, refs = person_projects(facts, e.name)
                for r in rows:
                    p = next((x for x in ents.values() if x.kind == "project" and norm(x.name) == norm(r["Project"])), None)
                    if p:
                        add(eid, "participated_in", p.id, fids=[int(x[5:]) for x in refs if x.startswith("fact:")])
            elif e.kind == "organisation" and any(f.entity_type == "shareholder" for f in fs):
                add(company.id, "has_shareholder", eid, fids=ids)
            elif e.kind == "project":
                add(company.id, "executed", eid, fids=ids)
            elif e.kind == "equipment":
                add(company.id, "owns_or_accesses", eid, fids=ids)
            elif e.kind == "financial_period":
                add(company.id, "reports_period", eid, fids=ids)
            elif e.kind == "certificate":
                holder = next((f.value for f in fs if f.attribute in ("holder", "issued_to", "name_of_holder")), None)
                pe = find(s, company_id, "person", holder) if holder else None
                add(pe.id if pe else company.id, "holds_certificate", eid, fids=ids)
        now = datetime.now(timezone.utc)
        existing = {(r.subject_id, r.predicate, r.object_id, (r.value or "")[:500] if r.object_id is None else None): r
                    for r in s.query(Relationship).filter_by(company_id=company_id).all()}
        added = superseded = 0
        for k, fids in want.items():
            r = existing.get(k)
            if r is None:
                s.add(Relationship(company_id=company_id, subject_id=k[0], predicate=k[1], object_id=k[2], value=k[3],
                                   fact_ids=sorted(fids)))
                added += 1
            elif r.status != "active" or sorted(r.fact_ids or []) != sorted(fids):
                r.status, r.fact_ids, r.updated_at = "active", sorted(fids), now
        for k, r in existing.items():
            if k not in want and r.status == "active" and r.method == "derived":
                r.status, r.updated_at = "superseded", now
                superseded += 1
        return {"relationships": len(want), "added": added, "superseded": superseded}


def relationships(s, company_id: int, entity_id: int | None = None, active: bool = True) -> list[Relationship]:
    q = s.query(Relationship).filter_by(company_id=company_id)
    if active:
        q = q.filter_by(status="active")
    if entity_id:
        q = q.filter((Relationship.subject_id == entity_id) | (Relationship.object_id == entity_id))
    return q.order_by(Relationship.predicate, Relationship.id).all()


# ------------------------------------------------------------------ conflicts, by source authority

AUTHORITY = {"confirmed": 3, "original": 2, "secondary": 1}


def _authority(f: CompanyFact, page_kind: str | None) -> tuple[str, str]:
    if f.review_status == "verified":
        return "confirmed", "confirmed by a person"
    if page_kind:
        from .evidence import TYPES
        return "original", f"read from the {TYPES.get(page_kind, (page_kind,))[0]} itself"
    return "secondary", "read from a narrative page (a profile or a list), not from the issuing document"


def conflicts(s, company_id: int) -> list[dict]:
    """Attributes the documents disagree on, each value with its sources and their authority. The suggested value is the
    one with the highest authority (a person's confirmation, then the issuing document, then a profile's narrative),
    never simply the latest upload. Nothing is overwritten: the person decides, and every value keeps its source."""
    from .evidence import page_type
    from .extraction import SINGLE_VALUED
    from .models import Document
    facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all() if f.review_status != "quarantined"]
    fe = entity_of_facts(s, [f.id for f in facts])
    ents = {e.id: e for e in entities(s, company_id)}
    docs = {d.id: d for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id).all()}
    kinds: dict = {}

    def pk(f):
        d = docs.get(f.document_id)
        if not d or not f.page or f.page > len(d.pages or []):
            return None
        key = (d.id, f.page)
        if key not in kinds:
            kinds[key] = page_type(d.pages[f.page - 1])
        return kinds[key]
    groups: dict = {}
    for f in facts:
        if f.id in fe and ((f.entity_type, f.attribute) in SINGLE_VALUED or f.review_status == "conflicting"
                           or (f.entity_type == "certificate" and f.attribute in ("issue_date", "expiry_date", "certificate_number"))):
            groups.setdefault((fe[f.id], f.attribute), []).append(f)
    out = []
    for (eid, attr), fs in groups.items():
        values: dict = {}
        from .extraction import canon_company
        for f in fs:
            values.setdefault(canon_company(f.value) if attr == "legal_name" else norm(f.value), []).append(f)
        if len(values) < 2:
            continue
        opts = []
        for v, vf in values.items():
            best = max(vf, key=lambda f: (AUTHORITY[_authority(f, pk(f))[0]], f.version or 0))
            level, why = _authority(best, pk(best))
            opts.append(dict(value=best.value, authority=level, why=why, fact_ids=[f.id for f in vf],
                             sources=[(f.document_id, docs[f.document_id].filename if f.document_id in docs else "?", f.page) for f in vf]))
        opts.sort(key=lambda o: -AUTHORITY[o["authority"]])
        clear = AUTHORITY[opts[0]["authority"]] > AUTHORITY[opts[1]["authority"]]
        e = ents.get(eid)
        out.append(dict(entity_id=eid, entity=e.name if e else "?", kind=e.kind if e else "?", attribute=attr, options=opts,
                        suggested=opts[0]["value"] if clear else None,
                        note=f"suggested: {opts[0]['value']} ({opts[0]['why']})" if clear else "same authority on both sides — decide"))
    return out
