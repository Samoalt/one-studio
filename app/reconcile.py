"""Build 1.8.1 — reconciling records that may describe the same legal company, the same tender or the same bid.

Rules (never relaxed):
  * Names alone never make two companies one. The registration number decides: the same number on both records, or
    a person who compares the registration documents and types the number shown on them. A record without a number
    is only a *candidate* until then.
  * Consolidation moves; it never deletes. The second record is archived with merged_into set, every move is in the
    audit log, facts that repeat a kept fact are superseded (still on record), knowledge-graph identities are merged
    with the existing audited entity merge, and earlier submissions keep the exact sources they used.
  * Tenders and bids are linked or marked superseded — never merged.
"""
import logging
import re
from datetime import datetime, timezone

from . import office
from .models import (Company, CompanyFact, Declaration, Document, Entity, EntityMerge, EvidenceUnit, ExecutionAsset, Job, Project,
                     Relationship, Signatory, Tender)

REG_ATTRS = re.compile(r"^(registration_number|company_number|company_registration_number|incorporation_number|"
                       r"certificate_of_incorporation_number|reg_no|registration_no|business_registration_number)$", re.I)


def norm_reg(v: str | None) -> str | None:
    if not v:
        return None
    r = re.sub(r"[^A-Z0-9]", "", v.upper())
    return r if len(r) >= 4 and re.search(r"\d", r) else None


def registration_of(s, c: Company) -> tuple[str | None, str]:
    """(normalised registration number, where it came from) — from the Company Master or the certificate itself.
    Dates (incorporation_date) are not registration numbers."""
    for f in s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).order_by(CompanyFact.id.desc()).all():
        if f.entity_type == "company" and REG_ATTRS.match(f.attribute or "") and norm_reg(f.value):
            return norm_reg(f.value), f"Company Master · {f.attribute.replace('_', ' ')}"
        if f.entity_type == "certificate" and re.search(r"incorporat", f.entity_name or "", re.I) and f.attribute == "certificate_number" and norm_reg(f.value):
            return norm_reg(f.value), "Certificate of incorporation (read)"
    d = (s.query(Document).filter(Document.owner_type.in_(["company", "company_section"]), Document.owner_id == c.id,
                                  Document.doc_type == "certificate_of_incorporation", Document.doc_ref.isnot(None)).first())
    if d and norm_reg(d.doc_ref):
        return norm_reg(d.doc_ref), f"Certificate of incorporation · {d.filename}"
    return None, ""


def candidates(s, org: int) -> list[dict]:
    out = []
    # tenders: same reference, or the same tender document uploaded to two records
    by_ref, by_sha = {}, {}
    tenders = s.query(Tender).filter_by(org_id=org).all()
    for t in tenders:
        if (t.office or {}).get("superseded_by"):
            continue
        ref = re.sub(r"[^a-z0-9]", "", (t.reference or "").lower())
        if ref:
            by_ref.setdefault(ref, []).append(t)
        for d in s.query(Document).filter_by(owner_type="tender", owner_id=t.id).all():
            by_sha.setdefault(d.sha256, set()).add(t.id)
    seen = set()
    for ref, ts in by_ref.items():
        if len(ts) > 1:
            seen.add(frozenset(t.id for t in ts))
            out.append(dict(kind="tender", ids=[t.id for t in ts], title=f"{len(ts)} tender records share the reference {ts[0].reference}",
                            records=[dict(id=t.id, url=f"/tenders/{t.id}", name=t.title, detail=f"version {t.version} · {s.query(Document).filter_by(owner_type='tender', owner_id=t.id).count()} documents · added {t.created_at:%d %b %Y}" if t.created_at else "") for t in ts],
                            basis="Same tender reference. They may be addenda or versions of one tender, or separate lots."))
    for sha, ids in by_sha.items():
        if len(ids) > 1 and frozenset(ids) not in seen:
            seen.add(frozenset(ids))
            ts = [t for t in tenders if t.id in ids]
            out.append(dict(kind="tender", ids=sorted(ids), title=f"{len(ts)} tender records contain the same document",
                            records=[dict(id=t.id, url=f"/tenders/{t.id}", name=t.title, detail=t.reference or "") for t in ts],
                            basis="An identical file (same fingerprint) was uploaded to each record."))
    # companies: registration number first; similar names only as 'needs evidence'
    cs = [c for c in s.query(Company).filter_by(org_id=org).all() if not c.merged_into]
    regs = {c.id: registration_of(s, c) for c in cs}
    by_reg, by_name = {}, {}
    for c in cs:
        r = regs[c.id][0]
        if r:
            by_reg.setdefault(r, []).append(c)
        by_name.setdefault(office.norm_name(c.name), []).append(c)
    pairs = set()
    for r, group in by_reg.items():
        if len(group) > 1:
            pairs.add(frozenset(c.id for c in group))
            out.append(dict(kind="company", ids=[c.id for c in group], same_reg=True, reg=r,
                            title=f"{len(group)} company records carry registration number {r}",
                            records=[_company_rec(s, c, regs[c.id]) for c in group],
                            basis="The same registration number: the same legal company. You can consolidate them into one record."))
    for key, group in by_name.items():
        if len(group) < 2 or not key or frozenset(c.id for c in group) in pairs:
            continue
        rs = {regs[c.id][0] for c in group if regs[c.id][0]}
        if len(rs) > 1:
            continue  # different registration numbers: different companies that happen to have similar names
        out.append(dict(kind="company", ids=[c.id for c in group], same_reg=False, reg=next(iter(rs), None),
                        title=f"{len(group)} company records have similar names",
                        records=[_company_rec(s, c, regs[c.id]) for c in group],
                        basis="Similar names are not evidence of the same legal company. Compare the certificates of incorporation; "
                              "consolidate only if the registration numbers match."))
    # bids: the same company bidding for the same tender more than once
    by_bid = {}
    for j in s.query(Job).filter(Job.company_id.in_([c.id for c in cs] or [0])).all():
        if (j.office or {}).get("superseded_by"):
            continue
        by_bid.setdefault((j.company_id, j.tender_id), []).append(j)
    for (cid, tid), js in by_bid.items():
        if len(js) > 1:
            t = s.get(Tender, tid)
            c = s.get(Company, cid)
            out.append(dict(kind="bid", ids=[j.id for j in js], title=f"{len(js)} bids by {c.name} for {t.title}",
                            records=[_bid_rec(s, j) for j in js],
                            basis="One company should have one bid per tender (per lot). Keep the bid you are working on; the others are archived as superseded."))
    return out


def _company_rec(s, c: Company, reg) -> dict:
    return dict(id=c.id, url=f"/companies/{c.id}", name=c.name,
                detail=" · ".join(filter(None, [f"Reg. {reg[0]} ({reg[1]})" if reg[0] else "No registration number on record",
                                                f"{s.query(Document).filter(Document.owner_type == 'company', Document.owner_id == c.id).count()} documents",
                                                f"{s.query(Job).filter_by(company_id=c.id).count()} bids",
                                                f"{s.query(CompanyFact).filter_by(company_id=c.id, superseded_in=None).count()} recorded details"])))


def _bid_rec(s, j: Job) -> dict:
    b = office.bid(s, j)
    return dict(id=j.id, url=f"/jobs/{j.id}", name=f"Bid {j.id} · {b['label']}",
                detail=f"Stage {b['stage_name']} · {b['revisions']} working draft(s) · created {j.created_at:%d %b %Y}" if j.created_at else b["label"])


# ------------------------------------------------------------------ actions

def _same(a: str, b: str) -> bool:
    return re.sub(r"\W+", " ", (a or "").lower()).strip() == re.sub(r"\W+", " ", (b or "").lower()).strip()


def consolidate_companies(s, org: int, keep_id: int, merge_id: int, actor: str, typed_reg: str = "", attested: bool = False) -> dict:
    """Move everything of `merge_id` into `keep_id`. Allowed when both records carry the same registration number, or
    when a person compared the registration documents, attests it, and types the number — which must match the number
    on record wherever one exists."""
    if keep_id == merge_id:
        raise ValueError("Choose two different company records")
    keep, gone = s.get(Company, keep_id), s.get(Company, merge_id)
    if not keep or not gone or keep.org_id != org or gone.org_id != org:
        raise ValueError("Both records must belong to your office")
    if keep.merged_into or gone.merged_into:
        raise ValueError("One of these records has already been consolidated")
    rk, rg = registration_of(s, keep)[0], registration_of(s, gone)[0]
    typed = norm_reg(typed_reg)
    if rk and rg:
        if rk != rg:
            raise ValueError(f"The registration numbers differ ({rk} and {rg}): these are different legal companies")
    else:
        if not attested or not typed:
            raise ValueError("A registration number is missing on one record. Compare the certificates of incorporation, "
                             "tick the confirmation and type the registration number shown on them")
        if (rk and rk != typed) or (rg and rg != typed):
            raise ValueError("The number you typed does not match the registration number on record")
    v = (keep.master_version or 0) + 1
    keep.master_version = v
    moved = dict(documents=0, facts=0, duplicates_superseded=0, bids=0, entities=0, evidence=0, signatories=0, assets=0, declarations=0, projects=0)
    for d in s.query(Document).filter(Document.owner_type.in_(["company", "company_section"]), Document.owner_id == gone.id).all():
        d.owner_id = keep.id
        moved["documents"] += 1
    live = {}
    for f in s.query(CompanyFact).filter_by(company_id=keep.id, superseded_in=None).all():
        live[(f.entity_type, office.norm_name(f.entity_name), f.attribute, re.sub(r"\W+", " ", (f.value or "").lower()).strip())] = f
    for f in s.query(CompanyFact).filter_by(company_id=gone.id).all():
        k = (f.entity_type, office.norm_name(f.entity_name), f.attribute, re.sub(r"\W+", " ", (f.value or "").lower()).strip())
        f.company_id = keep.id
        if f.superseded_in is None:
            if k in live:
                f.superseded_in = v  # repeats a detail the kept record already has: kept on record, no longer live
                moved["duplicates_superseded"] += 1
            else:
                f.version = v
                if f.entity_type == "company" and _same(f.entity_name, gone.name):
                    f.entity_name = keep.name
                live[k] = f
        moved["facts"] += 1
    # knowledge graph: one live identity per (kind, key) per company. An identity the kept record already has (the
    # company itself, the same director …) is merged into it — an audited merge, so every past reference resolves —
    # before it moves; the rest move as they are.
    from .models import EntityAlias
    kept_live = {(e.kind, e.key): e for e in s.query(Entity).filter_by(company_id=keep.id, merged_into=None).all()}
    with s.no_autoflush:
        for e in s.query(Entity).filter_by(company_id=gone.id).order_by(Entity.id).all():
            twin = kept_live.get((e.kind, e.key)) if e.merged_into is None else None
            if twin:
                e.merged_into = twin.id
                for a in s.query(EntityAlias).filter_by(entity_id=e.id).all():
                    if not s.query(EntityAlias).filter_by(entity_id=twin.id, norm=a.norm).first():
                        s.add(EntityAlias(entity_id=twin.id, name=a.name, norm=a.norm, source="merge"))
                s.add(EntityMerge(company_id=keep.id, kept_id=twin.id, merged_id=e.id, action="merge", actor=actor,
                                  reason="Company records consolidated (same registration number)"))
            elif e.merged_into is None:
                kept_live[(e.kind, e.key)] = e
            e.company_id = keep.id
            moved["entities"] += 1
        # evidence keys carry the company, so they do not collide; if one ever does, its revisions follow the kept ones
        top = {}
        for u in s.query(EvidenceUnit).filter_by(company_id=keep.id).all():
            top[u.unit_key] = max(top.get(u.unit_key, 0), u.revision or 0)
        for u in s.query(EvidenceUnit).filter_by(company_id=gone.id).order_by(EvidenceUnit.revision).all():
            if u.unit_key in top:
                top[u.unit_key] += 1
                u.revision = top[u.unit_key]
            u.company_id = keep.id
            moved["evidence"] += 1
    s.flush()
    for model, key in ((Signatory, "signatories"), (ExecutionAsset, "assets"),
                       (Declaration, "declarations"), (Project, "projects"), (Relationship, None), (EntityMerge, None)):
        for row in s.query(model).filter_by(company_id=gone.id).all():
            row.company_id = keep.id
            if key:
                moved[key] += 1
    for j in s.query(Job).filter_by(company_id=gone.id).all():
        j.company_id = keep.id
        moved["bids"] += 1
    gone.status, gone.merged_into = "archived", keep.id
    office.audit(s, org, actor, "companies_consolidated", kept=keep.id, merged=gone.id, kept_name=keep.name, merged_name=gone.name,
                 registration=rk or rg or typed, attested=bool(attested), **moved)
    s.flush()
    return dict(moved=moved, keep=keep.id)


def merge_duplicate_entities(company_id: int, actor: str) -> int:
    """After a consolidation: identities with the same kind and key (the company itself, the same person …) are merged
    with the audited knowledge-graph merge, so nothing is rewritten."""
    from . import kgraph
    from .db import session_scope
    kgraph.sync_entities(company_id)
    with session_scope() as s:
        groups = {}
        for e in s.query(Entity).filter_by(company_id=company_id, merged_into=None).order_by(Entity.id).all():
            groups.setdefault((e.kind, e.key), []).append(e.id)
    n = 0
    for (_, _), ids in groups.items():
        for other in ids[1:]:
            try:
                kgraph.merge_entities(company_id, ids[0], other, actor, "Company records consolidated (same registration number)")
                n += 1
            except Exception as e:  # never undo or fail a saved consolidation over a tidy-up step
                logging.getLogger("one_studio").warning("entity merge %s→%s skipped: %s", other, ids[0], e)
    try:
        kgraph.derive_relationships(company_id)
    except Exception as e:
        logging.getLogger("one_studio").warning("relationships not re-derived for company %s: %s", company_id, e)
    return n


def link_tenders(s, org: int, keep_id: int, other_id: int, actor: str, relation: str) -> None:
    """'version' — the other record is an earlier version of the kept tender (superseded, kept); 'lot' — separate lots of
    one procurement (both stay active, linked)."""
    a, b = s.get(Tender, keep_id), s.get(Tender, other_id)
    if not a or not b or a.org_id != org or b.org_id != org or a.id == b.id:
        raise ValueError("Both must be tenders of your office")
    if relation == "version":
        ob = dict(b.office or {})
        ob["superseded_by"] = a.id
        b.office = ob
        oa = dict(a.office or {})
        oa.setdefault("versions", []).append(b.id)
        a.office = oa
    elif relation == "lot":
        for x, y in ((a, b), (b, a)):
            o = dict(x.office or {})
            o.setdefault("lots_with", [])
            if y.id not in o["lots_with"]:
                o["lots_with"].append(y.id)
            x.office = o
    else:
        raise ValueError("Unknown relation")
    office.audit(s, org, actor, f"tenders_linked_{relation}", kept=a.id, other=b.id)


def supersede_bid(s, org: int, keep_id: int, other_id: int, actor: str) -> None:
    a, b = s.get(Job, keep_id), s.get(Job, other_id)
    if not a or not b or a.id == b.id or a.company_id != b.company_id or a.tender_id != b.tender_id:
        raise ValueError("Choose two bids of the same company for the same tender")
    if s.get(Company, a.company_id).org_id != org:
        raise ValueError("Not a bid of your office")
    o = dict(b.office or {})
    o.update(superseded_by=a.id, archived=True, superseded_at=datetime.now(timezone.utc).isoformat(timespec="minutes"))
    b.office = o
    office.audit(s, org, actor, "bid_superseded", kept=a.id, superseded=b.id)
