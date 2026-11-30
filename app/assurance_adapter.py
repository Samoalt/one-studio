"""2.0 WS2/WS7: the read-only export the independent discovery check (independent_assurance.discovery, A04) needs from an
owned job - company-level fields with their canonical attribute, the company's current facts with their exact source,
and the answers Studio gave. Nothing here decides an answer: the independent check says which information Studio holds
but did not use, which conflicts, and which answers lack provenance. Person, equipment, project and financial fields
need entity and period scoping the export does not yet provide, so they are left out (reported as a limitation)."""
from .models import Answer, CompanyFact, Field, Job

LIMITATION = "Company-level fields only: person, equipment, project and financial fields are not yet exported with their entity and period scope."


def discovery_input(s, job_id: int) -> dict:
    from . import preparation as prep
    job = s.get(Job, job_id)
    cid = job.company_id
    fields, answers = [], {}
    for f in prep.job_forms(s, job).all():
        for fl in f.fields:
            hint = (fl.attribute_hint or "").split(",")[0].strip()
            if not hint.startswith("company."):
                continue
            fields.append(dict(id=fl.id, company_id=cid, domain="company", attribute=hint, label=fl.label, form=f.code))
    ids = {x["id"] for x in fields}
    for a in s.query(Answer).filter(Answer.job_id == job_id, Answer.field_id.in_(ids)).all() if ids else []:
        refs = [int(r.split(":", 1)[1]) for r in a.source_refs or [] if str(r).startswith("fact:") and r.split(":", 1)[1].isdigit()]
        answers[a.field_id] = dict(value=a.value if isinstance(a.value, str) else None, state=a.status, fact_ids=refs)
    facts = []
    for f in s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None, entity_type="company"):
        if f.review_status == "quarantined":
            continue
        facts.append(dict(id=f.id, company_id=cid, entity_id=None, domain="company", attribute=f.attribute, value=f.value,
                          state="verified" if (f.verified_quote or f.review_status == "verified") else "extracted",
                          source=dict(document_id=f.document_id, page=f.page, quote=f.excerpt or "")))
    return {"fields": fields, "facts": facts, "answers": answers}


def financial_records(s, job_id: int) -> list[dict]:
    """The financial periods on file as the independent financial examiner (B01) reads them: one record per year, with the
    balance-sheet figures the matrix holds (None when conflicting or unclear)."""
    from . import financials
    job = s.get(Job, job_id)
    mx = financials.matrix(s, job.company_id)
    out = []
    for p in mx.get("periods") or []:
        m = p.get("metrics") or {}
        v = lambda k: (m.get(k) or {}).get("value")  # noqa: E731
        out.append(dict(company_id=job.company_id, year=p.get("year"), currency=p.get("currency") or "KES", scale="1",
                        statement_basis="audited", assets=v("total_assets"), liabilities=v("total_liabilities"), equity=v("net_worth"),
                        current_assets=v("current_assets"), current_liabilities=v("current_liabilities")))
    return out


def telemetry(s, job_id: int) -> list[dict]:
    """Observed processing of this job as operational events (B04): every finished background task with its real start
    and end, and its actual AI spend where the usage ledger recorded one (live AI); no spend is ever inferred."""
    from .models import Task, Usage
    events = []
    for t in s.query(Task).filter(Task.job_id == job_id, Task.status.in_(["completed", "failed"])).order_by(Task.id):
        start, end = t.started_at or t.created_at, t.finished_at
        if not start or not end:
            continue
        cost = sum(u.cost_usd or 0 for u in s.query(Usage).filter_by(task_id=t.id))
        calls = s.query(Usage).filter_by(task_id=t.id).count()
        iso = lambda d: (d if d.tzinfo else d.replace(tzinfo=__import__("datetime").timezone.utc)).isoformat()  # noqa: E731
        events.append(dict(id=f"task:{t.id}", run_id=f"job:{job_id}", stage=t.kind, start=iso(start), end=iso(max(end, start)),
                           mode="live_ai" if calls else "deterministic", status=t.status,
                           **({"cost": f"{cost:.6f}", "currency": "USD"} if calls else {})))
    return events
