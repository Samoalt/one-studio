"""CI10 - what each uploaded company document actually added, recorded once when it is read (never estimated).

For every document of an ingest run: the new facts it added, the records it created and the existing records it
enriched (by kind: equipment, person, project...), the facts it repeated (duplicates), the conflicts it raised, the
pages that could not be read, and - for every open tender workspace of the company - the coverage of the tender's
requirements before and after the run and the gaps that remain. Stored on Document.ingest["contribution"]; the
company page and Studio show it with links to the cited pages (inline evidence inspection).
"""
from .db import session_scope
from .models import CompanyFact, Document, Job

COVER_CATS = ("equipment", "personnel", "experience", "financial", "legal", "registration", "technical")


def coverage(job_id: int, org_id: int) -> dict:
    """The tender's requirements as the evidence register judges them now: satisfied / total per category and the
    separate equipment numbers per item. Deterministic, no model call."""
    from . import evidence_intel as ei
    try:
        a = ei.assess(job_id, org_id)
    except Exception:  # noqa: BLE001 - a workspace that cannot be assessed has no coverage to report
        return {}
    cats: dict = {}
    equipment, gaps = {}, []
    for r in a.get("rows") or []:
        c = r.get("category") or "other"
        if c not in COVER_CATS:
            continue
        x = cats.setdefault(c, dict(satisfied=0, total=0))
        x["total"] += 1
        ok = r.get("status") in ei.SATISFIED
        x["satisfied"] += int(ok)
        if c == "equipment" and r.get("subject"):
            q = r.get("quantities") or {}
            equipment[r["subject"]] = {k: q.get(k) for k in ("required", "inventory", "compatible", "evidenced", "purchased", "shortfall")}
        if not ok:
            gaps.append(dict(category=c, label=r.get("subject") or r.get("label") or "", note=(r.get("note") or "")[:220]))
    return dict(categories=cats, equipment=equipment, gaps=gaps[:40])


def open_jobs(s, company_id: int) -> list[tuple[int, int]]:
    from .models import Company
    c = s.get(Company, company_id)
    if not c:
        return []
    jobs = [(j.id, c.org_id) for j in s.query(Job).filter_by(company_id=company_id).order_by(Job.id.desc()).limit(25).all()
            if (j.status or "") not in ("archived", "cancelled", "submitted")]
    return sorted(jobs[:10])  # the most recent open workspaces


def before(company_id: int) -> dict:
    with session_scope() as s:
        jobs = open_jobs(s, company_id)
    return {jid: coverage(jid, org) for jid, org in jobs}


def record(company_id: int, doc_ids: list[int], prior: dict) -> dict:
    """Write each document's contribution; returns {document id: contribution}."""
    from . import equipment as eqp
    from . import kgraph
    kgraph.sync_entities(company_id)
    with session_scope() as s:
        jobs = open_jobs(s, company_id)
    after = {jid: coverage(jid, org) for jid, org in jobs}
    out = {}
    with session_scope() as s:
        live = s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
        emap = kgraph.entity_of_facts(s, [f.id for f in live])
        by_entity: dict = {}
        for f in live:
            if f.id in emap:
                by_entity.setdefault(emap[f.id], []).append(f)
        run_new = {i for did in doc_ids for i in ((s.get(Document, did).ingest or {}).get("new_fact_ids") or [])} if doc_ids else set()
        ents = {e.id: e for e in kgraph.entities(s, company_id)}
        reg = eqp.register(s, company_id, live)
        for did in doc_ids:
            d = s.get(Document, did)
            if not d:
                continue
            st = dict(d.ingest or {})
            new_ids = set(st.get("new_fact_ids") or [])
            facts = [f for f in live if f.id in new_ids]
            created, enriched = {}, {}
            for eid in sorted({emap[f.id] for f in facts if f.id in emap}):
                e = ents.get(eid)
                if not e:
                    continue
                older = [f for f in by_entity.get(eid, []) if f.id not in run_new]
                bucket = enriched if older else created
                bucket.setdefault(e.kind, []).append(dict(entity_id=eid, name=e.name,
                                                          facts=[dict(id=f.id, attribute=f.attribute, value=f.value[:160], page=f.page)
                                                                 for f in facts if emap.get(f.id) == eid][:12]))
            conflicts = [dict(entity=f.entity_name, attribute=f.attribute, value=f.value[:120], page=f.page)
                         for f in facts if f.review_status == "conflicting"]
            conflicts += [dict(entity=c["asset"], attribute=c["kind"] + " number", value=", ".join(c["values"]), page=None)
                          for c in reg["conflicts"] if any(fn == d.filename for fn, _ in c["sources"])]
            jobs_delta = []
            for jid, _ in jobs:
                b, a = prior.get(jid) or {}, after.get(jid) or {}
                if not a:
                    continue
                cats = {}
                for k, v in (a.get("categories") or {}).items():
                    pv = (b.get("categories") or {}).get(k) or dict(satisfied=0, total=v["total"])
                    cats[k] = dict(before=pv["satisfied"], after=v["satisfied"], total=v["total"])
                eq = {k: dict(before=(b.get("equipment") or {}).get(k) or {}, after=v) for k, v in (a.get("equipment") or {}).items()
                      if v != (b.get("equipment") or {}).get(k)}
                jobs_delta.append(dict(job_id=jid, categories=cats, equipment=eq, gaps=a.get("gaps") or []))
            unreadable = st.get("unreadable_pages") or {}
            c = dict(new_facts=len(facts), new_records={k: v for k, v in created.items()}, enriched_records=enriched,
                     duplicates=int(st.get("duplicates") or 0), rejected_unverified=int(st.get("rejected") or 0), conflicts=conflicts[:30],
                     unreadable_pages=unreadable, failed_pages=st.get("failed_pages") or {}, jobs=jobs_delta,
                     equipment_records=sum(len(v) for k, v in created.items() if k == "equipment"),
                     personnel_records=sum(len(v) for k, v in created.items() if k == "person"),
                     nothing_recovered=not facts and not st.get("duplicates") and bool(unreadable))
            st["contribution"] = c
            d.ingest = st
            out[did] = c
    return out


def text(c: dict) -> str:
    """The plain sentence a notification or the Company agent uses."""
    if not c:
        return ""
    bits = [f"{c['new_facts']} new fact(s)"]
    nr = sum(len(v) for v in (c.get("new_records") or {}).values())
    er = sum(len(v) for v in (c.get("enriched_records") or {}).values())
    if nr:
        bits.append(f"{nr} new record(s)")
    if er:
        bits.append(f"{er} existing record(s) enriched")
    if c.get("duplicates"):
        bits.append(f"{c['duplicates']} already known")
    if c.get("conflicts"):
        bits.append(f"{len(c['conflicts'])} conflict(s) to review")
    if c.get("unreadable_pages"):
        bits.append(f"{len(c['unreadable_pages'])} page(s) unreadable")
    return ", ".join(bits)
