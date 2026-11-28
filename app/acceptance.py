"""Build 3b acceptance report for one workspace (e.g. PAVICON x Kajiado). No model calls, no new extraction.

    docker compose exec app python -m app.acceptance            # lists the workspaces
    docker compose exec app python -m app.acceptance --job 2    # the report for workspace 2

It gives every existing fact its entity and derives the relationships (adding rows to the new tables only), checks
that no fact, answer or response changed, checks the requirement register against the tender's own text, and prints
the evidence chain for every requirement: the tender page, your choice, the entity, the facts, the exact original
pages, and the status.
"""
import argparse
import hashlib
import json
from datetime import date

from . import evidence as ev
from . import evidence_intel as ei
from . import kgraph
from .db import init_db, session_scope
from .models import Answer, Company, CompanyFact, Document, Job, Response, Tender, Usage


def _fingerprint(s, job: Job) -> dict:
    def h(rows):
        return hashlib.sha256(json.dumps(sorted(rows), default=str).encode()).hexdigest()[:16]
    facts = [(f.id, f.entity_type, f.entity_name, f.attribute, f.value, f.review_status, f.version, f.superseded_in)
             for f in s.query(CompanyFact).filter_by(company_id=job.company_id)]
    answers = [(a.id, str(a.value), a.status) for a in s.query(Answer).filter_by(job_id=job.id)]
    responses = [(r.id, str(r.value), r.revision) for r in s.query(Response).filter_by(job_id=job.id)]
    return dict(facts=(len(facts), h(facts)), answers=(len(answers), h(answers)), responses=(len(responses), h(responses)),
                usage_rows=s.query(Usage).count())


def report(job_id: int) -> int:
    init_db()
    with session_scope() as s:
        job = s.get(Job, job_id)
        company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
        org = company.org_id
        before = _fingerprint(s, job)
        files = {d.id: d.filename for d in s.query(Document).filter_by(owner_type="company", owner_id=company.id)}
    print(f"\n=== {company.name} x {tender.title} (workspace {job_id}) ===")
    print("identity:", kgraph.sync_entities(company.id), "| relationships:", kgraph.derive_relationships(company.id))
    a = ei.assess(job_id, org)
    with session_scope() as s:
        after = _fingerprint(s, s.get(Job, job_id))
    same = all(before[k] == after[k] for k in before)
    print(f"\nfacts {after['facts'][0]}, answers {after['answers'][0]}, responses {after['responses'][0]}: "
          f"{'UNCHANGED' if same else 'CHANGED — STOP AND REPORT THIS'}; model calls made: {after['usage_rows'] - before['usage_rows']}")
    c = a["check"]
    print("\n--- register completeness (from the tender text) ---")
    print(f"source: {c['source']}")
    print(f"mandatory rows printed: {c['checklist_rows']} {c['labels']}; numbering gaps: {c['numbering_gaps'] or 'none'}")
    print(f"technical parameters: {len(c.get('technical_parameters') or [])} "
          f"({sum(p[2] for p in c.get('technical_parameters') or []):g} points, minimum {c.get('technical_minimum')})")
    print(f"equipment items in the tender: {[(e['item'], e['quantity']) for e in c.get('equipment_items') or []]}")
    print(f"criteria in the Tender Master: {c['criteria']}; added from the tender text: {c.get('added_from_tender_text') or 'none'}")
    if c["summary_items_not_in_checklist"]:
        print(f"Tender Master summary items not in the printed rows: {c['summary_items_not_in_checklist']}")
    print(f"\nclosing {a['closing']}; bidding as {a['structure'] or 'NOT ANSWERED'}; legal form {a['legal_form']}")
    from .preparation import latest_responses
    with session_scope() as s:
        team = {k: r.value for k, r in latest_responses(s, job_id).items() if k.startswith("key_personnel:")}
    print("people chosen in Prepare:", team or "none")
    for stage in ("mandatory", "qualification"):
        print(f"\n--- {stage} ---")
        for r in a["rows"]:
            if r["stage"] != stage:
                continue
            lv = {1: "auto", 2: "matched", 3: "NEEDS HELP", 4: "AUTHORISE", "human": "decided", "elsewhere": "elsewhere"}.get(r.get("level"), "")
            print(f"\n{r['label']} [{r['status'].upper()} · {lv}]  tender p{r.get('page')}: {r['text'][:160]}")
            if r.get("stale"):
                print("   STALE:", r["stale"])
            if r.get("quantities"):
                print("   quantity:", r["quantities"])
            cl = r["clause"]
            flags = [x for x in (cl["certified"] and "certified copy", cl["categories"] and f"NCA {cl['categories']} only",
                                 cl["recency_months"] and f"issued within {cl['recency_months']} months", cl["condition"]) if x]
            if flags:
                print("   clause:", "; ".join(flags))
            if r.get("selected"):
                print("   your choice:", ", ".join(map(str, r["selected"])))
            for comp in r.get("components", []):
                u = comp.get("best")
                where = (f"{files.get(u['document_id'], '?')} p{u['page_from']}-{u['page_to']} ({u['holding']}"
                         f"{', certified' if u.get('certified') else ''}{', confirmed' if u.get('confirmed') else ''}"
                         f"{', facts ' + str(u['fact_ids']) if u.get('fact_ids') else ''})") if u and u.get("document_id") else "no page"
                print(f"   - {' or '.join(ev.TYPES.get(t, (t,))[0] for t in comp['types'])}"
                      f"{' / ' + comp['entity'] if comp.get('entity') else ''}: [{comp['status']}] {where} — {comp['note']}")
            if not r.get("components"):
                print("   ", r.get("note", ""))
            for ch in (r.get("checks") or [])[:5]:
                print(f"     check {ch.get('criterion')}: {ch.get('result')} — {ch.get('detail')}")
    print("\nstatus counts:", a["counts"])
    L = a["levels"]
    print(f"autonomy: established automatically {L[1]}, resolved by matching {L[2]}, needs your help {L[3]}, "
          f"to authorise {L[4]}, decided by a person {L['human']}, elsewhere {L['elsewhere']}")
    print("\n--- Studio needs your help with ---")
    for h in a["help"]:
        print(f" {'[authorise] ' if h['level'] == 4 else ''}{h['label']}: {h['ask'][:220]}")
    m = ei.manifest(job_id, org)
    print(f"\nmanifest (draft): {len(m['attachments'])} attachments passed the integrity gate; {len(m['rejected'])} rejected; "
          f"{len(m['outstanding'])} requirements outstanding")
    for x in m["rejected"]:
        print("  rejected:", x["requirement"], "—", x["reason"])
    return 0 if same else 1


def find(job_id: int, pattern: str) -> int:
    """Where the company's documents mention something (e.g. 'practi' for the practising licence, 'CR12'), with the
    type each page was read as — to see why a document was or was not recognised."""
    import re
    init_db()
    rx = re.compile(pattern, re.I)
    with session_scope() as s:
        job = s.get(Job, job_id)
        for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id).order_by(Document.id):
            for i, t in enumerate(d.pages or []):
                m = rx.search(t or "")
                if m:
                    flat = " ".join((t or "").split())
                    at = max(0, flat.lower().find(m.group(0).lower()) - 80)
                    print(f"{d.filename} p{i + 1} [read as: {ev.page_type(t) or '-'}] top: {flat[:110]!r}")
                    print(f"      …{flat[at:at + 220]}…")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--job", type=int)
    p.add_argument("--find", help="show the pages of the company's documents that mention this (a word or pattern)")
    args = p.parse_args()
    if args.job and args.find:
        return find(args.job, args.find)
    if not args.job:
        init_db()
        with session_scope() as s:
            for j in s.query(Job).order_by(Job.id):
                print(j.id, s.get(Company, j.company_id).name, "x", s.get(Tender, j.tender_id).title)
        return 0
    return report(args.job)


if __name__ == "__main__":
    raise SystemExit(main())
