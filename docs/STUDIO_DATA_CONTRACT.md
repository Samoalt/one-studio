# STUDIO_DATA_CONTRACT

The canonical objects every module must share, mapped to where they live in ONE STUDIO today (1.8.4). A module that
needs one of these reads it from here: it never re-extracts or keeps its own copy.

**Rules (permanent)**
1. One owner per object. Other modules read it; only the owner writes it.
2. Every fact-bearing object carries its source: document id, page, excerpt, method, and review status.
3. Derived objects are re-derived, never edited by hand. They are: requirements read from text, assessments, findings, and the compliance index.
4. Decisions are recorded with who, when and why, and never overwritten. A new decision supersedes the old one.
5. An approved output is frozen. The examiner fingerprint and the execution archive hash bind it.

## Objects

| Canonical object | Lives in | Owner (writes) | State | Gap to close |
|---|---|---|---|---|
| **Organisation** | `organisations`, `memberships`, `users`, `invitations` | Your Office (`auth.py`, `settings_routes.py`) | Stored | — |
| **Company** | `companies` (`status`, `merged_into`) | Your Office / Company Master | Stored | Typed legal fields (nature of business, registered address …) are facts, not columns |
| **Person** | `kg_entities` (kind=person) + `kg_aliases` + `company_facts` | Company Master (`kgraph.py`) | Stored | Availability; ownership of experience across companies |
| **Asset** | `kg_entities` (kind=equipment) + facts; `execution_assets` (stamps, specimens) | Company Master; Execution | Partly stored | Asset register (spec, ownership proof, hire status) |
| **Project (completed / ongoing contract)** | `kg_entities` (kind=project) + facts | Company Master | Stored as entities | Name collision: the table `projects` is an **AutoCompile bid session**, not a construction project. Rename to `bid_sessions` in a later migration |
| **Document** | `documents` (owner_type: company, company_section, tender), `market_files` | Document Vault (`documents.py`, `evidence.py`, `market.py`) | Stored, hashed | Document class (original / template / working / executed) is implicit in owner_type and the path |
| **Fact** | `company_facts` (company), `tender_facts` (tender) | Company Master / Tender Master | Stored, source-linked | Confidence and owner columns |
| **Tender** | `tenders` (version, office JSON) | Tender Master | Stored | — |
| **Requirement** | Derived: `evidence_intel.obligations()` (key = digest), `requirements.read_tender()` (1.8.4), `criteria` (AI) | Tender Master | **Derived, not stored** | Persist as `requirements` with a stable key, kind (mandatory / scored / submission rule), source page, and the clarification links |
| **Clarification** | Derived: `clarifications.for_tender()`; resolution in `tenders.office.clarifications` | Tender Master | Derived + stored decisions | Move resolutions into the Decision object |
| **Evidence link** | `evidence_units` (exact pages, sha), `evidence_assessments`, `evidence_links`, `evidence_refs`, requests | Evidence Manager (`evidence_intel.py`) | Stored | — |
| **Form definition** | `forms` with `job_id` null (template_family, blocks), `form_templates.py` | Forms (tender level) | Stored | Grounding flag (found on its source pages), class (bidder form / evaluation table / post-award) |
| **Form instance** | `forms` with `job_id` (instance_of, instance_key) | Form Instance Compiler (`instances.py`) | Stored | Feed from the requirement register (roles, equipment) |
| **Field answer** | `answers` (value, status, source_refs, derivation, trace) | Forms (resolver, Form Agent, customer) | Stored | — |
| **BoQ item** | `qs-boq` job folder: `report.json` per line (kind, status, rate, basis) | QS engine (service) | Stored in the service | Row class "descriptive" (never priced); bill and summary rows as first-class |
| **Rate** | `rate_books`, `price_observations`, QS knowledge dir | QS / Price library | Stored, sourced | — |
| **Proposal** | `answers.status = proposed`, `technical_revisions` (draft), market candidates | Each producing module | Scattered | One shape: proposed value, basis, proposer (agent / rule / person), awaiting approval |
| **Decision** | `responses` (Tender Response Master), `commercial_confirmations`, `action_states`, `kg_merges`, `tenders.office.clarifications`, `audit_log` | The deciding person | Stored, scattered | One decision log with authority |
| **Submission manifest** | `submission_revisions.snapshot.manifest` | Submission Studio | Stored per revision | Built from the requirement register, not by form discovery inside the composer |
| **Execution record** | `submission_revisions` (execution), `execution_log`, `submission_events` | Execution | Stored | Submission receipt and the exact submitted file hash |
| **Market tender / award / watch** | `market_tenders`, `market_awards`, `market_watch`, `market_syncs` | Opportunities (`market.py`) | Stored (shared public data) | — |

## Interfaces between modules (today)

| From → To | Interface | Notes |
|---|---|---|
| Tender Master → Evidence | `evidence_intel.obligations(s, job)` | Now includes the deterministic register (1.8.4) |
| Evidence → Examiner | `evidence_intel.assess(job, org)` → `rows` | Statuses are the vocabulary in `evidence_intel.RANK` |
| Forms → Examiner | `prep.job_forms`, `answers` | Instances via `instances.compile_instances(job)` |
| QS → Studio | HTTP `services/qs-boq` (`qs.py` client), `qs_runs` | Studio never recomputes the engine's amounts |
| Technical → Examiner | `technical_studio.state(job, org)` | |
| Examiner → Composer | `examine()` → `data` (forms, evidence, requirements, pricing, technical, security, findings) | Composer must not decide inclusion itself (target) |
| Clarifications → Examiner | `clarifications.for_tender(s, tender)` | Open critical items are blocking findings |
| Opportunities → My tenders | `market_routes.take_into_office()` | One tender per office per reference |
