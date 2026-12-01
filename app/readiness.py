"""UX03 — progressive company intelligence: what Studio can do now with what the customer has supplied, whatever the
entry path (individual documents uploaded one at a time, details entered by hand, or a consolidated profile - all
feed the same Company Master), and what to supply next.

Four separate measures, never one score:
  company_coverage   which kinds of company information the Company Master holds (identity, registrations,
                     financial, personnel, experience, equipment, ownership)
  tender_coverage    how much of this tender's applicable form content and requirements are answered or evidenced
  compile_ready      the minimum baseline for a working draft: a company name and a tender Studio has read. Nothing
                     else is required: a partial working draft states what is missing
  submission_ready   a separate, much higher bar: the latest draft's examiner has no blocking or exception finding
                     and the production plan has no open customer or Studio item

It also says what each supplied document or record unlocked (fields it filled, requirements its pages evidence) and
the most valuable next information to provide (what would close the most open items). Read-only; calls no AI."""
from collections import Counter, defaultdict

from .models import Answer, Company, CompanyFact, Document, SubmissionRevision, Tender

DOMAINS = [("identity", "Company identity and contacts"), ("registration", "Registrations and certificates"),
           ("financial", "Financial statements"), ("personnel", "Key personnel"), ("experience", "Contract experience"),
           ("equipment", "Equipment"), ("ownership", "Ownership and directors")]
ENTITY_DOMAIN = {"company": "identity", "certificate": "registration", "financial_period": "financial", "person": "personnel",
                 "project": "experience", "equipment": "equipment", "shareholder": "ownership", "bank": "financial"}
FIELD_DOMAIN = {"company": "identity", "registration": "registration", "financial": "financial", "personnel": "personnel",
                "experience": "experience", "equipment": "equipment", "ownership": "ownership", "litigation": "identity", "other": None}
NEXT_TEXT = {"identity": "your company's registration details and contacts (or a certificate of incorporation / CR12)",
             "registration": "your registration certificates (NCA, tax compliance, business permit ...)",
             "financial": "audited financial statements for the years the tender asks for",
             "personnel": "the CVs and certificates of the key staff you will propose",
             "experience": "completion certificates or award letters for similar contracts",
             "equipment": "logbooks, ownership or hire agreements for the equipment the tender lists",
             "ownership": "your CR12 (directors and shareholders)"}
FILLED = ("populated", "approved", "proposed")
CLOSED = ("not_applicable", "out_of_scope", "reserved_for_signature")


def company_coverage(s, company_id: int) -> dict:
    facts = s.query(CompanyFact).filter(CompanyFact.company_id == company_id, CompanyFact.superseded_in.is_(None),
                                        CompanyFact.review_status != "quarantined").all()
    by = Counter(ENTITY_DOMAIN.get(f.entity_type, "identity") for f in facts)
    methods = Counter("entered by hand" if f.method == "manual" else "read from documents" for f in facts)
    rows = [dict(key=k, label=l, records=by.get(k, 0), state="held" if by.get(k, 0) >= 3 else "partial" if by.get(k) else "missing")
            for k, l in DOMAINS]
    held = sum(1 for r in rows if r["state"] == "held") + 0.5 * sum(1 for r in rows if r["state"] == "partial")
    return dict(domains=rows, records=len(facts), sources=dict(methods), pct=round(100 * held / len(rows)))


def tender_coverage(s, job, plan: dict | None) -> dict:
    from . import preparation as prep
    from .form_register import canonical
    from .utilisation import _domain_of_field
    answers = {a.field_id: a for a in s.query(Answer).filter_by(job_id=job.id)}
    applicable = filled = 0
    open_by = Counter()
    for fm in prep.job_forms(s, job).all():
        fam = canonical(fm.code or "", fm.title or "", fm.template_family or fm.family) or fm.code or ""
        for fl in fm.fields:
            a = answers.get(fl.id)
            st = a.status if a else None
            if st in CLOSED:
                continue
            applicable += 1
            if st in FILLED and a.value not in (None, "", [], {}):
                filled += 1
            elif fl.source_class == "company":
                d = FIELD_DOMAIN.get(_domain_of_field(fl.attribute_hint, fam))
                if d:
                    open_by[d] += 1
    m = (plan or {}).get("measures") or {}
    return dict(fields=dict(applicable=applicable, filled=filled, pct=round(100 * filled / applicable) if applicable else 0),
                requirements=dict(total=m.get("requirements"), planned_pct=m.get("coverage"), ready_pct=m.get("readiness"),
                                  customer=m.get("customer_actions"), studio=m.get("system_gaps")),
                open_by_domain=dict(open_by))


def unlocked(s, job, plan: dict | None) -> list[dict]:
    """What each company document (and the details entered by hand) contributed to this tender."""
    answers = s.query(Answer).filter_by(job_id=job.id).all()
    facts = {f.id: f for f in s.query(CompanyFact).filter_by(company_id=job.company_id)}
    fields = defaultdict(set)
    for a in answers:
        if a.status not in FILLED:
            continue
        for r in a.source_refs or []:
            k, _, i = str(r).partition(":")
            if k == "fact" and i.isdigit() and int(i) in facts:
                f = facts[int(i)]
                fields["manual" if f.method == "manual" else f.document_id].add(a.field_id)
    reqs = defaultdict(set)
    for it in (plan or {}).get("items") or []:
        for o in it.get("outputs") or []:
            d = (o.get("source") or {}).get("document_id")
            if d and o.get("kind") != "form" and o.get("state") in ("ready", "proposed"):
                reqs[d].add(it.get("label"))
    out = []
    docs = {d.id: d for d in s.query(Document).filter_by(owner_type="company", owner_id=job.company_id)}
    for key in set(fields) | {k for k in reqs if k in docs}:
        d = docs.get(key) if key != "manual" else None
        if key != "manual" and d is None:
            continue
        out.append(dict(source="Details entered by hand" if key == "manual" else d.filename, document_id=None if key == "manual" else key,
                        fields=len(fields.get(key, ())), requirements=sorted(x for x in reqs.get(key, ()) if x)[:8]))
    return sorted(out, key=lambda x: -(x["fields"] + 3 * len(x["requirements"])))


def next_best(cov: dict, tcov: dict, plan: dict | None) -> list[dict]:
    """The information that would close the most open items, highest first: a missing document a requirement names
    (customer outputs of the production plan, grouped by what they ask for) and kinds of company information that open
    form fields need."""
    ask = Counter()
    for it in (plan or {}).get("items") or []:
        for o in it.get("outputs") or []:
            if o.get("state") == "customer" and o.get("kind") in ("original", "unresolved"):
                ask[o.get("title") or "a document"] += 1
    out = [dict(what=t, why=f"needed for {n} requirement{'s' if n != 1 else ''} of this tender", score=3 * n) for t, n in ask.items()]
    for d, n in (tcov.get("open_by_domain") or {}).items():
        state = next((r["state"] for r in cov["domains"] if r["key"] == d), "missing")
        out.append(dict(what=NEXT_TEXT[d], why=f"would fill up to {n} open form field{'s' if n != 1 else ''}"
                        + (" (Studio holds none of this yet)" if state == "missing" else ""), score=n + (5 if state == "missing" else 0)))
    return sorted(out, key=lambda x: -x["score"])[:5]


def state(s, job, plan: dict | None = None) -> dict:
    company, tender = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
    cov = company_coverage(s, job.company_id)
    tcov = tender_coverage(s, job, plan)
    missing = []
    if not (company and (company.name or "").strip()):
        missing.append("the company's registered name")
    if not tender or tender.status != "analysed":
        missing.append("a tender Studio has read")
    rev = s.query(SubmissionRevision).filter_by(job_id=job.id, status="compiled").order_by(SubmissionRevision.id.desc()).first()
    exam = ((rev.snapshot or {}).get("examiner") or {}) if rev else {}
    blockers = [f for f in exam.get("findings") or [] if f.get("severity") in ("blocking", "exception")]
    open_items = (tcov["requirements"].get("customer") or 0) + (tcov["requirements"].get("studio") or 0)
    return dict(company=cov, tender=tcov,
                compile=dict(ready=not missing, missing=missing,
                             note="A working draft can be compiled now: whatever is not yet supplied is shown in it as open."
                             if not missing else "Studio needs " + " and ".join(missing) + " to compile a working draft."),
                submission=dict(ready=bool(rev) and not blockers and not open_items,
                                note=("No compiled draft yet." if not rev else
                                      f"{len(blockers)} examiner finding(s) and {open_items} open item(s) before final submission."
                                      if blockers or open_items else "No open findings. Final submission is still your decision.")),
                unlocked=unlocked(s, job, plan), next=next_best(cov, tcov, plan))


def assessment(s, job, plan: dict) -> dict:
    """UX03 in Studio: the tender assessed against what the company has supplied so far, in the agent's words.
    satisfied   requirements whose every planned output is in hand (ready or prepared for confirmation)
    missing     mandatory and qualification requirements that still need the customer, with what each needs
    next        the information that would unlock the most outstanding requirements (next_best)
    compile     a working draft can be compiled now (the minimum baseline only - never a completeness percentage)
    eligibility whether the mandatory and qualification requirements are all met: a different question from compiling
    submission  final-submission readiness: a third, separate question"""
    st = state(s, job, plan)
    items = [i for i in plan.get("items") or [] if i["key"] != "forms:section"]
    sat, missing, studio = [], [], []
    for i in items:
        outs = i.get("outputs") or []
        if outs and all(o["state"] in ("ready", "proposed") for o in outs):
            sat.append(dict(label=i["label"], text=i["text"][:140], how="; ".join(o["title"] for o in outs[:3])[:200]))
        cust = [o for o in outs if o["state"] == "customer"]
        if cust and (i.get("stage") in ("mandatory", "qualification", "eligibility", "preliminary") or
                     any(o["kind"] == "original" for o in cust)):
            missing.append(dict(label=i["label"], text=i["text"][:140], stage=i.get("stage"),
                                needs=[dict(what=o["title"], why=(o.get("why") or "")[:160]) for o in cust[:4]]))
        if any(o["state"] == "system" for o in outs):
            studio.append(i["label"])
    mand = [m for m in missing if m["stage"] in ("mandatory", "eligibility", "preliminary")]
    eligibility = dict(met=not missing, mandatory_open=len(mand), qualification_open=len(missing) - len(mand),
                       note=("Every mandatory and qualification requirement Studio found is met by what you have supplied."
                             if not missing else f"{len(mand)} mandatory and {len(missing) - len(mand)} qualification requirement(s) still need "
                             "you before you are eligible to bid. You can still compile a working draft now."))
    return dict(company=st["company"]["domains"], records=st["company"]["records"], sources=st["company"]["sources"],
                satisfied=sat, satisfied_count=len(sat), requirements=len(items), missing=missing[:25], missing_count=len(missing),
                studio_items=studio, next=st["next"], unlocked=st["unlocked"], compile=st["compile"], eligibility=eligibility,
                submission=st["submission"], fields=st["tender"]["fields"])
