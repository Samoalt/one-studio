# UX07 — Agent Command Centre: production integration matrix

Studio and Your Office are two interaction models over one state. UX07 adds **one read model** (`app/command.py`,
`GET /api/v2/projects/{pid}/command`) and **thin adapters**. It adds no engine, no store, no second orchestrator and no
second approval path.

| Component | Existing endpoint / service | Entity / task | State and progress source | Customer action | Adapter change | Existing sufficient? |
|---|---|---|---|---|---|---|
| AutoCompile panel: heading and progress | `autocompile.advance` / `view` | `Project.steps` | Steps done / total (9) | — | Read through `command.view` | Yes |
| Activity narrative (left panel) | Worker progress reporting `worker._progress` | `Task` (+ `Response`, `QsRun.approved_at`, `TechnicalRevision`, `Project.messages`) | **Extended:** each reported phase is kept with its real time in `Task.payload._log`; outcomes come from the step's own return value | — | `command.narrative` translates phases to customer statements (fixed table, no AI) | Extended (event contract) |
| Instruction composer | `POST /api/v2/projects/{pid}/message` | `Project.messages` | Message plus time and outcome | Pause, resume and compile, only when asked explicitly; anything else is recorded and Studio says it does not act on it | Explicit pattern list; existing pause/resume/compile calls | Extended (honest outcome) |
| Document intake | `POST /api/v2/projects/{pid}/documents`; `workstation_routes.new_tender_version` (shared with addenda) | `Document`, `Tender` versions | Upload, then `ingest_*` tasks | The customer declares what the document is (Studio pre-selects from the filename) | `kind` routing; a tender that has been read becomes a new tender version; identical files are refused | Extended (routing) |
| Live thinking strip | `Task.started_at`, `heartbeat_at` | `Task` | Real start times; the client counts against the server clock (refresh- and navigation-safe) | Select an agent | `command.view.strip` | Yes |
| Agent cards (6 roles) | Task kinds by role; `Project.steps` | `Task`, `QsRun`, `TechnicalRevision`, `SubmissionRevision`, `CompanyFact`, `Form` | Lifecycle from task status, heartbeat (stalled) and step status; Examiner vs Compiler from the shared compile step's reported phase | Retry, respond, review | `command._agent` | Yes (presentation) |
| Agent timings | `Task.created_at` / `started_at` / `finished_at` | `Task` | Queue time and run time. **Extended:** each attempt's start, end and outcome are kept in `Task.payload._attempts` | — | `worker._attempt` | Extended |
| Company extraction batches | `extraction.ingest_company` | `Document.status`, `CompanyFact` | "batch i of n" progress | Retry | **Extended:** batches already extracted are kept when the provider stops; only unfinished documents are read again | Extended |
| Tender extraction | `extraction.ingest_tender`, `tender_intel` sections | `Tender.sections`, `Form` | Pages, files, sections, forms | Add the main tender | `readiness.source_basis` (instructions vs bill only) | Extended (classification) |
| QS pricing progress | `qs.start_pricing` / `price_task`, `QsRun.summary` | `QsRun`, `qs_price` task | Phases (sending / engine / saving); outcome from `by_status` and reconciliation | Review / approve (inline) | `command._facts.commercial` | Yes |
| Technical generation | `technical_studio.queue` / `propose_task` | `TechnicalRevision`, `technical_propose` | Phases; outcome from `result` (working days, findings, cash flow) | Review / approve (inline) | `_facts.technical`; **fix:** no automatic restart loop | Fixed (defect) |
| Examiner findings | `submission.examine`, `grouped`; IA summary in the manifest | `SubmissionRevision.snapshot` | Blocking / exception counts; IA blocking, review and unchecked; "not certified" stated | Resolve via decisions | `_facts.examiner`, `command.decisions` (grouped, at most 12) | Yes |
| Readiness assessment (UX03) | `GET /api/v2/projects/{pid}/readiness`, `readiness.assessment` | Plan, `ei.assess` register | Three separate answers (draft, eligibility, release) | Upload, answer, compile | **Fix:** `readiness.eligibility` states; an empty register is never "met" | Fixed (defect) |
| Customer questions | `POST /api/v2/projects/{pid}/answers` → `preparation.submit_responses` | `Question`, `Response` | Open questions whose conditions apply | Inline answer | Listed in `command.decisions` | Yes |
| Generated document previews | Existing routes (`/jobs/{jid}/submission/{rid}/download/…`, QS run files, technical PDF/XLSX/ZIP), Universal Document Viewer | `SubmissionRevision.artifacts`, QS service files | Revision and approval status | Preview inline (viewer), download, edit in Your Office | `command.deliverables` | Yes |
| Approval and release | `qs.approve`, `technical_studio.approve`; execution and release in Your Office | `QsRun.approved_at`, `TechnicalRevision`, submission events | Approved / released events | Inline approve with the same service calls; release stays in Your Office | `POST /api/v2/projects/{pid}/approve/{what}` (same calls, same safeguards) | Yes |
| Provider failures | `llm.call` | `Task.error` | **Extended:** `ProviderUnavailable` (funding / access) is never retried; customer-facing wording; diagnostics keep the raw error | Retry once the service is restored | `llm.provider_failure`, worker, `activity` wording | Extended |

## Reused vs extended

- **Reused unchanged:** AutoCompile state machine, task queue with heartbeat, reclaim and bounded retries, the QS and
  technical engines, submission composition and examiner, independent assurance, approval services, the document viewer,
  and the UX03 readiness module.
- **Extended (event and recovery contracts):**
  - the task phase log and attempt history (`Task.payload`, no schema change);
  - non-retryable provider failures;
  - preservation of completed extraction batches;
  - tender version routing for source recovery, sharing the addendum code;
  - carry-over of answers, of a pricing run of the identical bill, and of the technical revision.
- **Corrected defects:**
  1. **Bomet eligibility.** An empty, unread or BoQ-only register said "all requirements met". Now
     `readiness.eligibility` returns not assessed, assessing, main tender needed, outstanding, met (subject to
     evidence), no mandatory criteria, or not eligible on the current evidence. Your Office (`preparation.readiness`)
     shows the same answer, and the examiner already blocks an empty register.
  2. **AutoCompile reported a BoQ-only tender as read.** It now says the main tender is needed and lets pricing go on.
  3. **Restart loop.** A failed Technical Agent was re-queued on every AutoCompile pass (thousands of failed tasks
     while the QS engine was down). It is now reported once and waits for a retry. Regression test:
     `test_a_failed_technical_agent_is_never_restarted_in_a_loop`.
  4. **Intake marker.** A workspace whose intake had nothing left to apply never recorded that it had been
     considered, so the assessment stayed "assessing".
