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


def fast_track(job_id: int) -> int:
    """Compress the latest technical revision to the time for completion — deterministic, no model calls — and save it as
    a new revision (every overlap recorded and listed to authorise)."""
    import copy

    from . import technical as eng
    from . import technical_studio as ts
    init_db()
    with session_scope() as s:
        org = s.get(Company, s.get(Job, job_id).company_id).org_id
        row = ts.latest(s, job_id)
        if not row:
            print("no technical revision yet")
            return 1
        model, base, ctx = copy.deepcopy(row.model), row.revision, ts.context(s, job_id, org)
    contract, how = eng.contract_workdays(ctx["completion_period"], model.get("start_date") or None, model["weekdays"], model["holidays"])
    if not contract:
        print(f"time for completion not known ({how})")
        return 1
    before = eng.examine(model, ctx)["working_days"]
    notes = eng.fast_track(model, ctx, contract)
    after = eng.examine(model, ctx)["working_days"]
    print(f"programme {before} -> {after} working days; time for completion {contract}")
    for n in notes:
        print(f"   {n}")
    if not notes:
        print("no change")
        return 0
    rev = ts.save(job_id, org, model, "Studio (fast-track)", base, origin="agent", ctx=ctx)
    print(f"saved as revision {rev}")
    return 0


def technical(job_id: int, generate: bool, budget: float | None) -> int:
    """Build 4 acceptance: the Technical Agent on the real provider and the real workspace, then the full report.
    With --generate the agent runs now (model calls charged to the workspace budget); without it, the report covers the
    latest saved revision."""
    import os
    import subprocess
    from collections import Counter

    from . import technical_studio as ts
    from .config import settings
    from .models import Task, Usage
    from .version import BUILD
    from .worker import run_pending
    init_db()
    with session_scope() as s:
        job = s.get(Job, job_id)
        org = s.get(Company, job.company_id).org_id
        if budget is not None:
            job.spend_limit_usd = budget
        spent_before = job.spent_usd
        usage_before = s.query(Usage).count()
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        commit = ""
    print(f"\n=== Technical proposal acceptance — workspace {job_id} ===")
    print(f"build {BUILD}{' (' + commit + ')' if commit else ''}; provider {settings.llm_provider}; models {settings.model_advanced} / {settings.model_light}")
    if generate:
        st = ts.state(job_id, org)
        ts.queue(job_id, org, "acceptance", st["revision"])
        print("Technical Agent running (this takes a few minutes on a large bill)…")
        run_pending()
        with session_scope() as s:
            t = s.query(Task).filter_by(job_id=job_id, kind="technical_propose").order_by(Task.id.desc()).first()
            print(f"agent task {t.id}: {t.status}{' — ' + t.error if t.error else ''}")
    st = ts.state(job_id, org)
    c, m, r = st["context"], st["model"], st["result"]
    with session_scope() as s:
        job = s.get(Job, job_id)
        calls = s.query(Usage).filter(Usage.id > 0).order_by(Usage.id).all()[usage_before:]
        print(f"model calls this run: {len(calls)} ({dict(Counter(u.model for u in calls))}); "
              f"tokens in {sum(u.input_tokens for u in calls):,} out {sum(u.output_tokens for u in calls):,}; "
              f"cost ${sum(u.cost_usd for u in calls):.2f}; workspace spend ${job.spent_usd:.2f} of ${job.spend_limit_usd:.2f} "
              f"(was ${spent_before:.2f})")
    print(f"\nrevision {st['revision']} · {st['approval']}{' · SOURCES CHANGED' if st['stale'] else ''}")
    print(f"bill: QS run {c['qs']['run_id']} ({'approved' if c['qs']['approved'] else 'not approved'}), {r['coverage']['total']} lines, "
          f"{r['coverage']['mapped']} mapped to exactly one work package; mapped cost KES {float(r['mapped_cost']):,.0f}")
    print(f"time for completion: {c['completion_period'] or 'not read'} -> {r['contract']['workdays']} working days ({r['contract']['basis']}); "
          f"planning target: {m.get('deadline_workdays') or 'none set'}; "
          f"programme: {r['working_days']} working days; week {m['weekdays']}; start {m.get('start_date') or 'not set'}")
    print(f"requirements addressed: {r['requirements']['addressed']} of {r['requirements']['total']}")
    print("\n--- work packages ---")
    sched = {x["id"]: x for x in r["schedule"]}
    for a in m["activities"]:
        x = sched.get(a["id"], {})
        print(f"{a['id']} {a['title'][:70]} | {len(a['boq_ids'])} lines | {x.get('duration', a.get('duration_days'))} d"
              f" | start {x.get('early_start', '?')} float {x.get('float', '?')}{' CRITICAL' if x.get('critical') else ''}"
              f" | {a['source']} | logic {[p['id'] + (p['type'] if p['type'] != 'FS' else '') for p in a.get('predecessors') or []]}"
              f" | resources {[x2['resource_id'] for x2 in a.get('allocations') or []]}")
        print(f"     method: {(a.get('methodology') or '')[:260]}")
    print("\n--- resources ---")
    for x in c["resources"]:
        print(f"{x['id']} {x['name']} [{x['kind']}] {x.get('selected') or x.get('role') or ''}"
              + (f" claimed {x.get('claimed')} evidenced {x.get('evidenced')}" if x["kind"] == "equipment" else ""))
    for x in m.get("proposed_resources") or []:
        print(f"{x['id']} {x['name']} [proposed commitment, to authorise] {x.get('basis', '')}")
    print("\n--- documents ---")
    for k, v in (m.get("documents") or {}).items():
        print(f"{k}: {len(v.split())} words — {v[:200]!r}")
    print("\n--- findings ---")
    for sev in ("blocking", "attention", "authorise"):
        fs = [f for f in r["findings"] if f["severity"] == sev]
        print(f"{sev}: {len(fs)}")
        for f in fs[:40]:
            print(f"   {f['message'][:200]}")
    out = os.path.join(settings.storage_dir, "acceptance", f"technical-job{job_id}-r{st['revision'] or 0}.zip")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "wb").write(ts.pack(st))
    print(f"\nproposal pack written: {out}")
    return 0


def submission(job_id: int) -> int:
    """Build 5 acceptance: examine the workspace, compose a draft (no model calls), and write every artefact to
    storage/acceptance/submission-job<N>-r<revision>/ — volumes, editable pack, examiner report, manifest."""
    import os

    from . import submission as sub
    from .config import settings
    from .models import SubmissionRevision
    from .worker import run_pending
    init_db()
    with session_scope() as s:
        org = s.get(Company, s.get(Job, job_id).company_id).org_id
    exam, _ = sub.examine(job_id, org)
    print(f"\n=== Submission Studio acceptance — workspace {job_id} ===")
    print(f"{exam['company']} x {exam['tender']} ({exam.get('reference') or 'no reference'}); closing {exam['closing']}")
    for k, v in (exam.get("instructions") or {}).items():
        if v and k != "two_envelope":
            print(f"tender instruction — {k}: {v[:200]}")
    print(f"forms {len(exam['forms'])}; evidence page references {len(exam['evidence'])}; pricing {'approved' if (exam.get('pricing') or {}).get('approved') else 'not approved'}; "
          f"technical {'revision ' + str(exam['technical']['revision']) + ' ' + exam['technical']['approval'] if exam.get('technical') else 'none'}")
    import re as _re
    from collections import OrderedDict
    for sev in ("blocking", "exception", "action"):
        fs = [f for f in exam["findings"] if f["severity"] == sev]
        print(f"\n{sev}: {len(fs)}")
        # form fields are grouped per form and reason, so the list reads as work to do, not as a field dump
        groups, other = OrderedDict(), []
        for f in fs:
            m = _re.match(r"(.+?): (.+): ([a-z_ ]+|authorised signature/seal required|outstanding proposed commitment)$", f["message"])
            if f["domain"] in ("forms", "execution") and m:
                groups.setdefault((f["domain"], m.group(1), m.group(3)), []).append(m.group(2))
            else:
                other.append(f)
        for f in other:
            print(f"   [{f['domain']}] {f['message'][:400]}")
        for (dom, form, why), fields in groups.items():
            print(f"   [{dom}] {form} — {why.replace('_', ' ')}: {len(fields)} field(s): {'; '.join(dict.fromkeys(fields))[:300]}")
    opt = sub.default_options(exam)
    print(f"\ncomposition: {opt}")
    rid = sub.queue(job_id, org, "acceptance", opt)
    run_pending()
    out = os.path.join(settings.storage_dir, "acceptance", f"submission-job{job_id}-r{rid}")
    os.makedirs(out, exist_ok=True)
    with session_scope() as s:
        r = s.get(SubmissionRevision, rid)
        print(f"revision {rid}: {r.status}{' — ' + r.error if r.error else ''}")
        if r.status != "compiled":
            return 1
        for name, meta in r.artifacts.items():
            open(os.path.join(out, name), "wb").write(sub.read_blob(r, meta))
        man = r.snapshot["manifest"]
    for v in man["draft_volumes"]:
        print(f"draft volume {v['name']}: {v['pages']} pages")
    print(f"execution volumes: {len(man['execution_volumes'])} ({'available after one approval' if man['execution_volumes'] else 'not yet: resolve the blocking items and exceptions'})")
    print("\ncontents:")
    for m in man["draft_pages"]:
        print(f"   v{m['volume']} p{m['page_from']}-{m['page_to']} [{m['section']}] {m['title'][:120]}")
    print(f"\nfiles written: {out}")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--job", type=int)
    p.add_argument("--find", help="show the pages of the company's documents that mention this (a word or pattern)")
    p.add_argument("--technical", action="store_true", help="build 4: the technical proposal report")
    p.add_argument("--generate", action="store_true", help="with --technical: run the Technical Agent now (real model calls)")
    p.add_argument("--budget", type=float, help="with --generate: set the workspace's spending limit in USD first")
    p.add_argument("--submission", action="store_true", help="build 5: examine and compose the draft tender package")
    p.add_argument("--fast-track", action="store_true", help="compress the latest technical revision to the time for completion (no model calls)")
    args = p.parse_args()
    if args.job and args.fast_track:
        return fast_track(args.job)
    if args.job and args.submission:
        return submission(args.job)
    if args.job and args.technical:
        return technical(args.job, args.generate, args.budget)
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
