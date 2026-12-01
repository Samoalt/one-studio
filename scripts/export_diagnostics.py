"""Read-only diagnostic export of one or more ONE STUDIO workspaces (jobs), for qualification work.

    python scripts/export_diagnostics.py OUT_DIR JOB_ID [JOB_ID ...] [--with-text]

Writes OUT_DIR/job-<id>.json per job: the job, its tender (facts, sections, criteria, the requirement register as
Studio reads it), the form inventory (every form of the tender and the job's instances, with fields), every answer with
its status, value, sources, derivation, reason and binding trace, the questions and responses, the Company Master facts
with their provenance, documents (metadata; page text only with --with-text), QS runs, technical revisions (summary) and
submission revisions (manifest summary). The database transaction is READ ONLY: nothing can be written, nothing is
re-run, no AI is called. Output contains company data: keep it private.
"""
import json
import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import (Answer, Company, CompanyFact, Criterion, Document, Field, Form, Job, QsRun, Question,  # noqa: E402
                        Response, SubmissionRevision, TechnicalRevision, Tender, TenderFact)


def row(o, skip=()):
    return {c.name: getattr(o, c.name) for c in o.__table__.columns if c.name not in skip}


def default(x):
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, (bytes, bytearray)):
        return f"<{len(x)} bytes>"
    return str(x)


def export(s, jid, with_text):
    job = s.get(Job, jid)
    if job is None:
        raise SystemExit(f"Job {jid} not found")
    tender, company = s.get(Tender, job.tender_id), s.get(Company, job.company_id)
    out = dict(schema="studio.diagnostic-export.v1", exported_at=datetime.now(timezone.utc).isoformat(), read_only=True,
               job=row(job), company=row(company), tender=row(tender))
    out["tender_facts"] = [row(f) for f in s.query(TenderFact).filter_by(tender_id=tender.id).order_by(TenderFact.id)]
    out["criteria"] = [row(c) for c in s.query(Criterion).filter_by(tender_id=tender.id).order_by(Criterion.id)]
    try:  # the requirement register as Studio reads it (deterministic reading; no writes)
        from app import evidence_intel as ei
        rows, check = ei.obligations(s, job)
        out["requirement_register"] = dict(rows=rows, check=check)
    except Exception as e:  # noqa: BLE001
        out["requirement_register"] = dict(error=f"{type(e).__name__}: {e}")
    forms = s.query(Form).filter((Form.tender_id == tender.id) & ((Form.job_id.is_(None)) | (Form.job_id == jid))).order_by(Form.id).all()
    answers = {a.field_id: a for a in s.query(Answer).filter_by(job_id=jid)}
    out["forms"] = []
    for fm in forms:
        fields = []
        for fl in sorted(fm.fields, key=lambda f: (f.order or 0, f.id)):
            a = answers.get(fl.id)
            fields.append(dict(row(fl), answer=row(a) if a is not None else None))
        out["forms"].append(dict(row(fm), fields=fields))
    out["questions"] = [row(q) for q in s.query(Question).filter_by(job_id=jid).order_by(Question.id)]
    out["responses"] = [row(r) for r in s.query(Response).filter_by(job_id=jid).order_by(Response.id)]
    out["company_facts"] = [row(f) for f in s.query(CompanyFact).filter_by(company_id=company.id).order_by(CompanyFact.id)]
    docs = s.query(Document).filter(((Document.owner_type == "tender") & (Document.owner_id == tender.id)) |
                                    ((Document.owner_type.in_(["company", "company_section"])) & (Document.owner_id == company.id)))
    out["documents"] = [row(d, skip=() if with_text else ("pages",)) for d in docs.order_by(Document.id)]
    out["qs_runs"] = [row(r) for r in s.query(QsRun).filter_by(job_id=jid).order_by(QsRun.id)]
    out["technical_revisions"] = [dict(row(r, skip=("model", "result")),
                                       activities=[{k: a.get(k) for k in ("id", "title", "nature", "spans", "boq_ids", "duration_days",
                                                                         "predecessors", "allocations", "basis", "source", "edited")}
                                                   for a in (r.model or {}).get("activities") or []],
                                       documents_basis=(r.model or {}).get("documents_basis"),
                                       working_days=(r.result or {}).get("working_days"),
                                       findings=(r.result or {}).get("findings"),
                                       cost_reconciliation=(r.result or {}).get("cost_reconciliation"),
                                       phased_cost=(r.result or {}).get("phased_cost"))
                                  for r in s.query(TechnicalRevision).filter_by(job_id=jid).order_by(TechnicalRevision.revision)]
    out["submission_revisions"] = []
    for r in s.query(SubmissionRevision).filter_by(job_id=jid).order_by(SubmissionRevision.id):
        m = ((r.snapshot or {}).get("manifest") or {})
        out["submission_revisions"].append(dict(id=r.id, status=r.status, created_at=r.created_at,
                                                quality=m.get("quality"), independent_assurance=m.get("independent_assurance"),
                                                draft_volumes=m.get("draft_volumes"), draft_pages=m.get("draft_pages")))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        raise SystemExit(__doc__)
    dest, jobs = args[0], [int(x) for x in args[1:]]
    os.makedirs(dest, exist_ok=True)
    s = SessionLocal()
    try:
        if s.bind.dialect.name == "postgresql":
            s.execute(text("SET TRANSACTION READ ONLY"))  # enforced by the database: any write fails
        for jid in jobs:
            data = export(s, jid, "--with-text" in sys.argv)
            path = os.path.join(dest, f"job-{jid}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False, default=default)
            print(f"job {jid}: {len(data['forms'])} forms, {sum(len(f['fields']) for f in data['forms'])} fields, "
                  f"{len(data['company_facts'])} company facts, {len(data['criteria'])} criteria -> {path}")
    finally:
        s.rollback()
        s.close()


if __name__ == "__main__":
    main()
