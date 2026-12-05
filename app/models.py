"""Data model for Forms Lab 2.0.

Reusable knowledge:   Company, CompanyFact, Tender, TenderFact, Document
Tender-specific:      Form + Field (Form Master)
Company-tender job:   Job (preparation mandate), Question, QuestionDependency,
                      Response (Tender Response Master), Answer (field coverage register)
Execution:            Task (durable queue), Usage (tokens and cost)
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now():
    return datetime.now(timezone.utc)


class Organisation(Base):
    """A contractor or consultancy workspace (ONE STUDIO). Companies, tenders and everything under them belong to one."""

    __tablename__ = "organisations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # e.g. {"supply_only_uplift_pct": 15}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(300), unique=True)
    name: Mapped[str] = mapped_column(String(300))
    password_hash: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organisations.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")  # owner | admin | member | viewer
    # Build 7: access scope. None/{} = every company and tender of the organisation; {"companies":[ids],"jobs":[ids]}
    # limits a member or reviewer to assigned companies and bids (enforced in auth.guard, not by hiding links)
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    title: Mapped[str | None] = mapped_column(String(80), nullable=True)  # e.g. Tender preparer, Reviewer


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(300))
    master_version: Mapped[int] = mapped_column(Integer, default=0)
    # Build 6: document identity — logo asset, brand colours, letterhead lines (never procurement content)
    branding: Mapped[dict] = mapped_column(JSON, default=dict)
    # Build 7: active | archived (archiving never deletes tender history)
    status: Mapped[str | None] = mapped_column(String(20), nullable=True, default="active")
    # 1.8.1: set when this record was consolidated into another record of the same legal company (archived, kept)
    merged_into: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    facts: Mapped[list["CompanyFact"]] = relationship(back_populates="company")


class Tender(Base):
    __tablename__ = "tenders"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(500))
    reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(40), default="new")
    # Document structure: [{document_id, page_start, page_end, section_type, title}]
    sections: Mapped[list] = mapped_column(JSON, default=list)
    criteria_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # 2.4: extracted | none_found
    # Build 7 office metadata: {shortlisted, sector, procuring_entity, closing_date, source_url, notice}
    office: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_type: Mapped[str] = mapped_column(String(20))  # company | tender
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    filename: Mapped[str] = mapped_column(String(400))
    path: Mapped[str] = mapped_column(String(800))
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    pages: Mapped[list] = mapped_column(JSON, default=list)  # list[str] text per page
    status: Mapped[str] = mapped_column(String(40), default="uploaded")
    # ONE STUDIO build 3 — Company Vault: what the document is, its dates and how that was established
    doc_type: Mapped[str | None] = mapped_column(String(60), nullable=True)  # see evidence.TYPES
    doc_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)  # certificate / registration number
    issued_on: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    expires_on: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    type_method: Mapped[str | None] = mapped_column(String(20), nullable=True)  # auto | confirmed
    vault_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # how the type and dates were read (page, wording)
    confirmed_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # a certificate found inside a bundled PDF (e.g. a company profile carrying its certificates): owner_type
    # "company_section" and the pages it occupies in the parent file. The Forms engine never sees sections.
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sections_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # CI10: what reading this document produced and how far it got - pages whose facts are stored (a failed or stopped
    # run resumes from here, never repeats them), pages that failed, scanned pages nothing could be read from, and the
    # recorded contribution (new facts, new / enriched records, duplicates, conflicts, tender coverage before and after)
    ingest: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CompanyFact(Base):
    """Fact contract: entity/attribute/value with provenance, review status and version."""

    __tablename__ = "company_facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)  # master version that introduced it
    superseded_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entity_type: Mapped[str] = mapped_column(String(60))  # company, person, project, equipment, certificate, financial_period, shareholder
    entity_name: Mapped[str] = mapped_column(String(300))
    attribute: Mapped[str] = mapped_column(String(120))
    value: Mapped[str] = mapped_column(Text)
    value_type: Mapped[str] = mapped_column(String(30), default="text")
    unit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    method: Mapped[str] = mapped_column(String(40), default="llm_extraction")
    verified_quote: Mapped[bool] = mapped_column(Boolean, default=False)  # excerpt found verbatim on the cited page
    review_status: Mapped[str] = mapped_column(String(30), default="extracted")  # extracted | verified | proposed | conflicting
    effective_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    company: Mapped[Company] = relationship(back_populates="facts")


class TenderFact(Base):
    __tablename__ = "tender_facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), index=True)
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[str] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_quote: Mapped[bool] = mapped_column(Boolean, default=False)


class Form(Base):
    """Form Master: one row per form discovered in this tender version."""

    __tablename__ = "forms"
    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), index=True)
    code: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(400))
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    applicability: Mapped[str] = mapped_column(String(80), default="always")  # always | optional | if_joint_venture | if_sole | if_security_declaration
    # Tender classification (2.1): only status == "active" forms enter preparation.
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | deferred | routed | excluded | duplicate | reference
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    routed_to: Mapped[str | None] = mapped_column(String(40), nullable=True)  # qs | guarantee_provider | evidence
    family: Mapped[str | None] = mapped_column(String(120), nullable=True)
    section_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    responsible_party: Mapped[str | None] = mapped_column(String(40), nullable=True)
    procurement_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    response_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    template_family: Mapped[str | None] = mapped_column(String(40), nullable=True)  # Path A: validated template applied
    schema_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # variations vs the tender's own copy
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovery_status: Mapped[str] = mapped_column(String(30), default="discovered")
    # Verbatim transcription: [{type:text,text} | {type:field,field_key} | {type:table,caption,columns,rows,repeating,field_key}]
    blocks: Mapped[list] = mapped_column(JSON, default=list)
    # 2.5 Form Instance Compiler: a job-scoped instance of a template form (one PER-2 per assignment, one EQU per item).
    # Tender-level forms have job_id NULL. The parent form is instance 1; its instance_key names what it is for.
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    instance_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    instance_key: Mapped[str | None] = mapped_column(String(160), nullable=True)  # key_personnel:site_agent | equipment:excavator
    instance_label: Mapped[str | None] = mapped_column(String(300), nullable=True)  # Site Agent | Excavator (required: 1)
    template_rev: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fields: Mapped[list["Field"]] = relationship(back_populates="form", order_by="Field.order")


SOURCE_CLASSES = ["company", "tender", "decision", "derived", "generated", "authorisation"]


class Field(Base):
    __tablename__ = "fields"
    id: Mapped[int] = mapped_column(primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("forms.id"), index=True)
    order: Mapped[int] = mapped_column(Integer, default=0)
    field_key: Mapped[str] = mapped_column(String(160))  # stable id, e.g. ELI-1.1/legal_name
    label: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field_type: Mapped[str] = mapped_column(String(30), default="text")  # text|date|number|money|yes_no|selection|table|signature
    columns: Mapped[list] = mapped_column(JSON, default=list)  # for tables
    source_class: Mapped[str] = mapped_column(String(30))
    attribute_hint: Mapped[str | None] = mapped_column(String(160), nullable=True)
    decision_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    block_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cell: Mapped[str | None] = mapped_column(String(20), nullable=True)  # "row:col" for a blank cell in a fixed table
    na_reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # set by refinement: never answered, with reason
    context: Mapped[str | None] = mapped_column(String(40), nullable=True)  # e.g. sole_proprietor | partnership | registered_company
    form: Mapped[Form] = relationship(back_populates="fields")


MANDATES = {
    "complete": "Complete tender preparation",
    "forms_compliance": "Forms and compliance",
    "boq_costing": "BoQ and costing",
    "review_existing": "Review my existing tender",
    "tender_security": "Tender security",
}


class Job(Base):
    """Preparation job: company x tender, with a frozen master snapshot and a mandate."""

    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"))
    company_master_version: Mapped[int] = mapped_column(Integer)
    tender_version: Mapped[int] = mapped_column(Integer)
    mandate: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stage: Mapped[str] = mapped_column(String(10), default="A")  # A | B | C
    status: Mapped[str] = mapped_column(String(40), default="awaiting_instructions")
    spend_limit_usd: Mapped[float] = mapped_column(Float)
    spent_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Build 7 bid project: {assignee, outcome:{state, at, by, note, value}, archived, lot}
    office: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


ANSWER_STATUSES = [
    "populated", "proposed", "approved", "missing_evidence", "conflicting_evidence",
    "awaiting_decision", "not_applicable", "reserved_for_signature", "out_of_scope", "error", "pending", "failed_validation",
]


class Answer(Base):
    """Field coverage register entry for one field in one job."""

    __tablename__ = "answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("fields.id"), index=True)
    value: Mapped[object] = mapped_column(JSON, nullable=True)  # str or list[dict] for tables
    status: Mapped[str] = mapped_column(String(30), default="pending")
    source_refs: Mapped[list] = mapped_column(JSON, default=list)  # ["fact:12", "tender_fact:3", "response:4"]
    derivation: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    customer_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    verdict: Mapped[str | None] = mapped_column(String(20), nullable=True)  # reviewer: correct | incorrect | (blank)
    # 2.4 Knowledge Inspector: every resolution attempt for this field, successful or not, in order.
    # [{step, status, value, reason, refs, derivation, note}]
    trace: Mapped[list] = mapped_column(JSON, default=list)


class Criterion(Base):
    """2.4 Tender Master: a machine-testable qualification criterion (evaluated against the Company Master)."""

    __tablename__ = "criteria"
    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), index=True)
    category: Mapped[str] = mapped_column(String(30))  # personnel | experience | financial | equipment | other
    subject: Mapped[str] = mapped_column(String(300))  # role, contract type, metric or equipment item
    requirement: Mapped[str] = mapped_column(Text)  # the tender's wording
    rule: Mapped[dict] = mapped_column(JSON, default=dict)  # {min_value, count, period_years, min_years, qualifications, scope, quantity}
    source: Mapped[str] = mapped_column(String(30), default="tender_document")  # tender_document | tender_master
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_quote: Mapped[bool] = mapped_column(Boolean, default=False)


class Question(Base):
    """Question contract (blueprint 4.4, section 05)."""

    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    question_key: Mapped[str] = mapped_column(String(120))
    stage: Mapped[str] = mapped_column(String(5))  # A | B
    group: Mapped[str] = mapped_column(String(80))
    order: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    help_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_type: Mapped[str] = mapped_column(String(30))  # yes_no|selection|multi_selection|number|date|text|narrative|person|document
    options: Mapped[list] = mapped_column(JSON, default=list)  # [{"value":..,"label":..}]
    suggested: Mapped[object] = mapped_column(JSON, nullable=True)
    suggestion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    condition: Mapped[object] = mapped_column(JSON, nullable=True)  # {"key":..,"op":"eq|neq|in","value":..}
    decision_authority: Mapped[str] = mapped_column(String(30))  # confirmation | explicit_authorisation
    requirement_refs: Mapped[list] = mapped_column(JSON, default=list)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    dependent_tasks: Mapped[list] = mapped_column(JSON, default=list)
    promotable: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="unanswered")  # unanswered|proposed|confirmed|invalidated
    revision: Mapped[int] = mapped_column(Integer, default=0)
    # UX09: decision metadata kept with the question - duplicate_of / aliases (one answer serves every wording of the same
    # question), deferred_until (asked only once its requirement is established). The typed contract itself is derived
    # from the catalogue (app/decisions.py), so historical questions read the same way.
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)


class QuestionDependency(Base):
    __tablename__ = "question_dependencies"
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"), index=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("fields.id"), index=True)


class Response(Base):
    """Tender Response Master entry: one customer answer revision."""

    __tablename__ = "responses"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"), index=True)
    question_key: Mapped[str] = mapped_column(String(120))
    value: Mapped[object] = mapped_column(JSON)
    respondent: Mapped[str] = mapped_column(String(120), default="customer")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    promote_to_profile: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # UX09: the structured answer behind `value` (value stays the plain, backwards-compatible form every existing reader
    # uses): typed declarations with their details, per-person commitments, project selections with their use, equipment
    # commitment rows, the explicit confirmation of a legal declaration (who, when, the words confirmed)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="pending")  # pending|running|completed|failed|blocked_budget
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress: Mapped[str | None] = mapped_column(String(300), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # the worker's last sign of life on this task (progress report or heartbeat): what 'last activity' and 'stalled' mean
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Usage(Base):
    __tablename__ = "usage_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scope: Mapped[str] = mapped_column(String(40))  # company | tender | job
    scope_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_name: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(80))
    level: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RunSnapshot(Base):
    """2.5: the field register after each preparation run, for the run-to-run comparison report."""

    __tablename__ = "run_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(40))  # prepare_initial | prepare_rerun | prepare_followup | refresh
    build: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # {field_key: {status, value, refs, verdict}}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Acceptance(Base):
    """Engineering acceptance gates per form family: schema, answers, layout."""

    __tablename__ = "acceptance"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    family: Mapped[str] = mapped_column(String(40))
    gate: Mapped[str] = mapped_column(String(20))  # schema | answers | layout
    status: Mapped[str] = mapped_column(String(20))  # passed | failed
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer: Mapped[str] = mapped_column(String(80), default="engineering")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RateBook(Base):
    """ONE STUDIO build 2: a rate book uploaded once per organisation (e.g. Costs Handbook 2025/26) and used to price
    any tender. The file itself is sent to the QS engine with each pricing run."""

    __tablename__ = "rate_books"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(String(800))
    sha256: Mapped[str] = mapped_column(String(64))
    regions: Mapped[list] = mapped_column(JSON, default=list)  # region columns (Costs Handbook layout); [] = single rate
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class QsRun(Base):
    """ONE STUDIO build 2: one pricing run of a workspace's BoQ in the QS engine. Runs are immutable there; every
    reprice is a new run here too, linked by previous_id. The approved run's total is the workspace's tender price."""

    __tablename__ = "qs_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    previous_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    service_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # the QS engine's job id
    rate_book_id: Mapped[int] = mapped_column(Integer)
    region: Mapped[str | None] = mapped_column(String(80), nullable=True)
    document_id: Mapped[int] = mapped_column(Integer)  # tender document holding the BoQ
    status: Mapped[str] = mapped_column(String(30), default="pending")  # pending | running | completed | failed
    action: Mapped[str] = mapped_column(String(40), default="price")  # price | reprice
    overrides: Mapped[dict] = mapped_column(JSON, default=dict)  # QS decisions sent with this run
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    total: Mapped[float | None] = mapped_column(Float, nullable=True)
    needs_qs: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EvidenceRef(Base):
    """ONE STUDIO evidence-reference contract (build 2b, shared with the Evidence Manager in build 3): where a piece
    of knowledge came from. org_id NULL = shared evidence (a public web page); otherwise private to the organisation."""

    __tablename__ = "evidence_refs"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40))  # web_page | supplier_catalogue | supplier_quote | price_list | qs_decision | document
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    supplier: Mapped[str | None] = mapped_column(String(300), nullable=True)
    as_of: Mapped[str | None] = mapped_column(String(20), nullable=True)  # date shown on the source (YYYY-MM-DD)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    path: Mapped[str | None] = mapped_column(String(800), nullable=True)  # stored file, for uploads
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # a Company Vault document (build 3)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    captured_by: Mapped[str | None] = mapped_column(String(300), nullable=True)


class PriceObservation(Base):
    """ONE STUDIO build 2b Price Library: one dated price for one item, with its spec, unit, VAT, scope and source.

    scope 'shared' (org_id NULL): public web prices and supplier catalogues — seen by every organisation and used in the
    Construction Price Index. scope 'private': a contractor's own quotes, price lists and QS-approved tender rates —
    seen only by that organisation, never in the shared index."""

    __tablename__ = "price_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(10), index=True)  # shared | private
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(30))  # web | supplier_catalogue | supplier_quote | contractor_rate | approved_tender_rate
    description: Mapped[str] = mapped_column(Text)
    hint: Mapped[str] = mapped_column(String(300))
    key: Mapped[str] = mapped_column(String(300), index=True)  # normalised wording, for grouping and exact reuse
    spec: Mapped[dict] = mapped_column(JSON, default=dict)  # {"amp": ["32"], "size": ["150mm"]} as the QS engine reads it
    unit: Mapped[str] = mapped_column(String(20))
    price: Mapped[float] = mapped_column(Float)  # KES per unit, VAT inclusive (normalised)
    price_as_given: Mapped[float | None] = mapped_column(Float, nullable=True)
    vat_as_given: Mapped[str | None] = mapped_column(String(10), nullable=True)  # incl | excl | unknown
    price_basis: Mapped[str] = mapped_column(String(20), default="supply")  # supply | supply_and_fix | rate (complete bill rate)
    installation_scope: Mapped[str | None] = mapped_column(String(300), nullable=True)
    region: Mapped[str | None] = mapped_column(String(80), nullable=True)
    supplier: Mapped[str | None] = mapped_column(String(300), nullable=True)
    observed_on: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD
    approval: Mapped[str] = mapped_column(String(20), default="observed")  # observed | qs_approved
    category: Mapped[str | None] = mapped_column(String(300), nullable=True)
    tender_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    evidence_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # COM09: how far the price may be trusted. validated = every check passed (price found on the page, KES, VAT basis and
    # pack stated, specification exact or close); unverified = usable evidence a QS must look at (never applied
    # automatically). Rejected research results are kept in the search's history, not here.
    validation: Mapped[str] = mapped_column(String(20), default="unverified")
    # COM09 provenance: currency and price as given, pack quantity, page check, publication-date basis (published | retrieved),
    # retrieval date, the search, model and provider, the market location searched, the delivery basis
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class MarketSearch(Base):
    """One Market Agent search for a workspace: the representative lines searched (identical lines are searched once)
    and, once done, how many prices reached the Price Library."""

    __tablename__ = "market_searches"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[int] = mapped_column(Integer)
    service_id: Mapped[str] = mapped_column(String(64))
    groups: Mapped[dict] = mapped_column(JSON, default=dict)  # representative item_id -> [item_ids with identical wording/spec/unit]
    state: Mapped[str] = mapped_column(String(20), default="running")  # running | done | failed
    ingested: Mapped[int] = mapped_column(Integer, default=0)  # observations added to the library
    tokens: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # COM09: the Commercial Agent's batch (pipeline, base run, limits sent), the rejected candidates kept as research history,
    # duplicates skipped and when the results were ingested (ingestion happens once)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class EvidenceLink(Base):
    """ONE STUDIO build 3: a person's decision about one tender requirement's evidence — this document satisfies it,
    or it does not apply / is waived. Automatic matches are computed live; only decisions are stored."""

    __tablename__ = "evidence_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    req_key: Mapped[str] = mapped_column(String(200))
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decision: Mapped[str] = mapped_column(String(20))  # linked | not_applicable
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EvidenceRequest(Base):
    """ONE STUDIO build 3: one document asked of the contractor for a workspace, tracked until it arrives."""

    __tablename__ = "evidence_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(400))
    covers: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="forms")  # forms (unresolved form fields) | requirement
    count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | requested | received | resolved | waived
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str | None] = mapped_column(String(300), nullable=True)



# ================================================================== ONE STUDIO build 3b
# A. Canonical entity identity and relationship contracts (the Company Master as a knowledge graph).
# CompanyFact rows are never rewritten: facts are *pointed at* entities through fact_entities.

class Entity(Base):
    """A permanent identity in a company's knowledge graph: the company itself, a person, a project, an asset, a
    certificate instance, a financial period … Its id never changes; names are aliases."""

    __tablename__ = "kg_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(30))  # company | organisation | person | project | equipment | certificate | financial_period | bank | contact | other
    key: Mapped[str] = mapped_column(String(300), index=True)  # canonical key within (company, kind)
    name: Mapped[str] = mapped_column(String(400))  # display name (the best-known alias)
    merged_into: Mapped[int | None] = mapped_column(Integer, nullable=True)  # a later, deliberate merge
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EntityAlias(Base):
    __tablename__ = "kg_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(400))
    norm: Mapped[str] = mapped_column(String(300), index=True)
    source: Mapped[str] = mapped_column(String(30), default="fact")  # fact | cluster | manual


class FactEntity(Base):
    """Which entity a Company Master fact is about (one row per fact; the fact itself is untouched)."""

    __tablename__ = "kg_fact_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    fact_id: Mapped[int] = mapped_column(Integer, index=True, unique=True)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    method: Mapped[str] = mapped_column(String(20))  # company | cluster | key | alias | manual


class Relationship(Base):
    """An explicit, versioned relationship between two entities (or an entity and a value), with the facts it rests on.
    Predicates are a fixed contract: see kgraph.PREDICATES."""

    __tablename__ = "kg_relationships"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    subject_id: Mapped[int] = mapped_column(Integer, index=True)
    predicate: Mapped[str] = mapped_column(String(40))
    object_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    fact_ids: Mapped[list] = mapped_column(JSON, default=list)
    method: Mapped[str] = mapped_column(String(20), default="derived")  # derived | confirmed
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | superseded
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# B. Evidence intelligence: evidence units (from Company Master entities), assessments, requests.

class EvidenceUnit(Base):
    """A reviewed piece of evidence for one entity: exact source pages of an original document, or a recorded claim.
    Append-only: every confirmation, correction or withdrawal is a new revision of the same unit_key.

    holding: 'original' — the pages are the document itself (a certificate page, a CV, a statement)
             'claim'    — the Company Master knows it (e.g. a certificate number from a profile), no document page
    certified: True when a certification stamp (Commissioner for Oaths, notary) is on the pages; False when the
               pages are a plain copy; None when not known."""

    __tablename__ = "evidence_units"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    unit_key: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    doc_type: Mapped[str] = mapped_column(String(60))
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    category: Mapped[str | None] = mapped_column(String(60), nullable=True)  # e.g. NCA 2
    issued_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    expires_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    holding: Mapped[str] = mapped_column(String(10), default="original")  # original | claim
    certified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    basis: Mapped[str] = mapped_column(String(20), default="company_master")  # company_master | page_reader | manual
    fact_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="confirmed")  # confirmed | withdrawn
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EvidenceAssessment(Base):
    """A person's decision on one obligation of one workspace, append-only: 'not_applicable' (with its reason) or
    'accepted' (evidence reviewed against the clause). The fingerprint makes it stale when anything it rested on changes."""

    __tablename__ = "evidence_assessments"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    obligation_key: Mapped[str] = mapped_column(String(64), index=True)
    decision: Mapped[str] = mapped_column(String(20))  # accepted | not_applicable | withdrawn
    unit_ids: Mapped[list] = mapped_column(JSON, default=list)
    evidence_ref_ids: Mapped[list] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EvidenceObligationRequest(Base):
    """One thing asked of the contractor for one obligation component (traceable to the exact requirement)."""

    __tablename__ = "evidence_obligation_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    request_key: Mapped[str] = mapped_column(String(64), index=True)
    obligation_key: Mapped[str] = mapped_column(String(64))
    document: Mapped[str] = mapped_column(String(300))  # what to provide, e.g. "Certified copy of the NCA practising licence"
    reason: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(60))  # the requirement it serves, e.g. MR4
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | requested | received | resolved | review_required
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EvidenceRequestEvent(Base):
    __tablename__ = "evidence_request_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EntityMerge(Base):
    """Build 3b integrity: an audited decision that two identities are the same thing (e.g. 'A. Kanyi' from a CV and
    'Alexander Kimani Kanyi' from the CR12). Nothing moves: the merged entity points at the kept one (merged_into) and
    keeps its facts, aliases and history; readers follow the pointer. Reversible by recording an unmerge."""

    __tablename__ = "kg_merges"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    kept_id: Mapped[int] = mapped_column(Integer)
    merged_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(10), default="merge")  # merge | unmerge
    reason: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CataloguePublication(Base):
    """Build 3b integrity: the structured record of a supplier catalogue entering the shared library — on what
    authority, the evidence of it, who published, how many prices, and its withdrawal."""

    __tablename__ = "catalogue_publications"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)  # the organisation that published it
    evidence_id: Mapped[int] = mapped_column(Integer, index=True)  # the catalogue file (EvidenceRef)
    supplier: Mapped[str | None] = mapped_column(String(300), nullable=True)
    basis: Mapped[str] = mapped_column(String(40))  # published_by_supplier | supplier_authorised | uploaded_by_supplier
    authority_note: Mapped[str] = mapped_column(Text)
    prices: Mapped[int] = mapped_column(Integer, default=0)
    published_by: Mapped[str] = mapped_column(String(300))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    withdrawn_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class CommitmentRevision(Base):
    """Specialist C02: one revision of a workspace's canonical tender commitments (studio.tender-commitments.v1).
    A new revision is written only when the content changes; earlier revisions are kept (history)."""

    __tablename__ = "commitment_revisions"
    __table_args__ = (UniqueConstraint("job_id", "revision", name="uq_commitment_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    changed: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TechnicalRevision(Base):
    """Build 4: one revision of a workspace's technical proposal (work packages, logic, method statements, documents,
    resource allocations) with its calculated result. Append-only; part of the Tender Response Master for the job.
    state: draft | approved (approval authorises the listed assumptions and commitments)."""

    __tablename__ = "technical_revisions"
    __table_args__ = (UniqueConstraint("job_id", "revision", name="uq_technical_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    model: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(20), default="draft")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    authorised: Mapped[list] = mapped_column(JSON, default=list)  # the assumptions/commitments/attention items accepted
    actor: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(20), default="person")  # person | agent | approval
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SubmissionRevision(Base):
    """Build 5: one composition of the tender response — options, the examiner's snapshot (with its source fingerprint)
    and the stored artefacts (draft / execution volumes, editable pack). Immutable once compiled."""
    __tablename__ = "submission_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    created_by: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(30), default="queued")
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    artifacts: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SubmissionEvent(Base):
    """Build 5: an explicit authorised act on a submission revision — execution approval, final release. Append-only."""
    __tablename__ = "submission_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("submission_revisions.id"), index=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30))
    basis: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CommercialConfirmation(Base):
    """A contractor's recorded commercial commitment on a workspace (e.g. a discount and the evaluated price it gives).
    Bound to its basis: if the discount wording or the approved price changes, it no longer matches. Append-only."""
    __tablename__ = "commercial_confirmations"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(30))
    basis: Mapped[dict] = mapped_column(JSON, default=dict)
    actor: Mapped[str] = mapped_column(String(300))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# ----------------------------------------------------------------------------- Build 6: execution identity
class Signatory(Base):
    """An authorised representative of one legal company: who may sign its tenders, on what basis, until when.
    Linked to a Studio user by e-mail; only that user can authorise use of their signature."""
    __tablename__ = "signatories"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    position: Mapped[str] = mapped_column(String(200))
    authority: Mapped[str] = mapped_column(String(30), default="tender_signing")  # tender_signing | limited | none
    limits: Mapped[str] = mapped_column(Text, default="")
    user_email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    basis_asset_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # power of attorney / board resolution
    valid_until: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | withdrawn
    created_by: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ExecutionAsset(Base):
    """A company execution asset: stamp, seal, signature specimen, initials, power of attorney, board resolution.
    Stored by hash outside the web root; versions are kept (a replacement retires, never deletes)."""
    __tablename__ = "execution_assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    signatory_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str] = mapped_column(String(300), default="")
    filename: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(60))
    sha256: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | retired
    uploaded_by: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ExecutionLog(Base):
    """Append-only audit of execution identity: uploads, replacements, views, authorisations, applications, requests."""
    __tablename__ = "execution_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    revision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asset_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(300))
    action: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Project(Base):
    """Build 6: one AutoCompile session — what the customer asked for (tender, bidder, how they bid, what to prepare,
    their instructions) and the textual record of what Studio did, step by step. The work itself lives where it always
    has: Tender, Company, Job and their tasks. A project is the customer's view over them."""
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(500))
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    tender_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    scope: Mapped[str] = mapped_column(String(40), default="complete")  # complete | qualify | price | technical
    intake: Mapped[dict] = mapped_column(JSON, default=dict)  # bidding mode, partner, signatory, declarations, instructions
    steps: Mapped[dict] = mapped_column(JSON, default=dict)  # step -> {status, title, detail, at}
    messages: Mapped[list] = mapped_column(JSON, default=list)  # the customer's further instructions
    status: Mapped[str] = mapped_column(String(30), default="running")  # running | needs_you | ready | paused
    created_by: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# ---------------------------------------------------------------- Build 7: office coordination

class ActionState(Base):
    """Assignment, due date and resolution history of one Action Centre item. The action itself is always derived
    from the real question, evidence gap, decision or approval (key = its stable identity)."""
    __tablename__ = "action_states"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    key: Mapped[str] = mapped_column(String(200), index=True)
    assignee: Mapped[str | None] = mapped_column(String(300), nullable=True)
    due: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | in_progress | waiting (resolution comes from the record)
    history: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditLog(Base):
    """Permission, invitation, access and document-viewing events of an organisation (append-only)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    actor: Mapped[str | None] = mapped_column(String(300), nullable=True)
    kind: Mapped[str] = mapped_column(String(60))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    email: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="member")
    title: Mapped[str | None] = mapped_column(String(80), nullable=True)
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Declaration(Base):
    """A reusable company declaration (litigation, debarment, insolvency …): scoped, dated and versioned. Unknown is
    recorded as unknown — never defaulted to No. A new answer supersedes the previous one (kept for audit)."""
    __tablename__ = "company_declarations"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer, index=True)
    key: Mapped[str] = mapped_column(String(60))
    answer: Mapped[str] = mapped_column(String(20))  # yes | no | unsure
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    period: Mapped[str | None] = mapped_column(String(60), nullable=True)  # the period the answer covers, e.g. "last 5 years"
    version: Mapped[int] = mapped_column(Integer, default=1)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# ------------------------------------------------------------------ 1.8.2: the public procurement market (shared by
# every office on the installation; read from the AutoBonds tender and award feeds — never edited by a customer)

class MarketTender(Base):
    """A tender published on the national portal, as the AutoBonds feed reports it. `findings` holds what Studio read
    from the tender's own documents (site visits, pre-bid meetings, tender security), each with its page."""
    __tablename__ = "market_tenders"
    id: Mapped[int] = mapped_column(primary_key=True)
    feed_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    title: Mapped[str] = mapped_column(String(1000))
    entity: Mapped[str | None] = mapped_column(String(400), nullable=True, index=True)
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    method: Mapped[str | None] = mapped_column(String(160), nullable=True)
    financial_year: Mapped[str | None] = mapped_column(String(20), nullable=True)
    published_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    closes_on: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    closes_raw: Mapped[str | None] = mapped_column(String(80), nullable=True)
    fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    validity_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reservation: Mapped[str | None] = mapped_column(String(200), nullable=True)
    submission_method: Mapped[str | None] = mapped_column(String(200), nullable=True)
    documents: Mapped[list] = mapped_column(JSON, default=list)
    sector: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    read_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # read | no_document | unreadable | failed
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    findings: Mapped[dict] = mapped_column(JSON, default=dict)
    raw: Mapped[dict] = mapped_column(JSON, default=dict)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MarketAward(Base):
    """A published contract award (winning supplier, entity, value, date) from the AutoBonds award feed."""
    __tablename__ = "market_awards"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    reference: Mapped[str | None] = mapped_column(String(300), nullable=True)
    clean_reference: Mapped[str | None] = mapped_column(String(300), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    entity: Mapped[str | None] = mapped_column(String(400), nullable=True, index=True)
    supplier: Mapped[str | None] = mapped_column(String(400), nullable=True, index=True)
    supplier_email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    supplier_phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    awarded_on: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    financial_year: Mapped[str | None] = mapped_column(String(20), nullable=True)
    contract_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)


class MarketWatch(Base):
    """A tender an office is watching (shared by the office's members)."""
    __tablename__ = "market_watch"
    __table_args__ = (UniqueConstraint("org_id", "market_tender_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    market_tender_id: Mapped[int] = mapped_column(Integer, index=True)
    added_by: Mapped[str | None] = mapped_column(String(300), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MarketFile(Base):
    """A tender document fetched from the portal once and kept, so it opens inside Studio (and is not fetched twice)."""
    __tablename__ = "market_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    market_tender_id: Mapped[int] = mapped_column(Integer, index=True)
    doc_key: Mapped[str] = mapped_column(String(80))
    url: Mapped[str] = mapped_column(String(1200))
    filename: Mapped[str] = mapped_column(String(400))
    path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MarketSync(Base):
    """One run of a feed: what was fetched, how paging worked, and any error — shown on the page as source coverage."""
    __tablename__ = "market_syncs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # tenders | awards
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | complete | partial | failed
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    added: Mapped[int] = mapped_column(Integer, default=0)
    paging: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
