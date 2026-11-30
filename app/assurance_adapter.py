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
