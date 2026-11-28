"""Data model for Forms Lab 2.0.

Reusable knowledge:   Company, CompanyFact, Tender, TenderFact, Document
Tender-specific:      Form + Field (Form Master)
Company-tender job:   Job (preparation mandate), Question, QuestionDependency,
                      Response (Tender Response Master), Answer (field coverage register)
Execution:            Task (durable queue), Usage (tokens and cost)
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now():
    return datetime.now(timezone.utc)


class Organisation(Base):
    """A contractor or consultancy workspace (ONE STUDIO). Companies, tenders and everything under them belong to one."""

    __tablename__ = "organisations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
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


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(300))
    master_version: Mapped[int] = mapped_column(Integer, default=0)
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
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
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

