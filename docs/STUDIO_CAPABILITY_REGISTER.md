# STUDIO_CAPABILITY_REGISTER

**What exists, against the product mission** (`STUDIO_PRODUCT_MISSION.md`).
- Audited 30 Nov 2026 against `Samoalt/one-studio` at **1.8.4** and `Samoalt/alternative-studio` (legacy Studio and its patch builds).
- The Nyamache Level IV Hospital draft is the outcome evidence. It was produced by 1.8.3 on the owner's machine with the OpenAI provider.

## Status vocabulary

| Status | Meaning |
|---|---|
| **WORKS** | Works inside ONE STUDIO, covered by tests, and seen working in a real run |
| **PARTIAL** | Exists inside ONE STUDIO, but is missing parts the mission requires |
| **DEFECTIVE** | Exists inside ONE STUDIO, but produced wrong output on a benchmark (a regression or a design gap). Root cause given |
| **INDEPENDENT** | Built outside ONE STUDIO (legacy Studio patch builds) and not ported. Reuse means porting the logic, not installing the patch |
| **NOT BUILT** | No implementation found |

Evidence is a file, a test, or an observed output. "Tests" counts only automated tests in `tests/` and `services/qs-boq/tests/`.

## Headline

Most of the engines the mission needs exist. What fails is the **contract between them**. The Nyamache draft showed this:
- **Requirement register:** the deterministic readers knew only one tender layout. They returned 1 requirement instead of 42.
  - Everything downstream was correct for the input it got: the compliance index, the instance compiler and evidence matching all consumed that single row.
  - This is fixed in 1.8.4.
- **Technical proposal:**
  - the Technical Agent was never started, because AutoCompile gates it on a fully priced BoQ;
  - the scheduling engine works.
- **Unchecked AI form discovery:** discovered forms are not checked against the tender pages they claim to come from. That let an unrelated "EPF Common Fund" insurance form (in Malaysian ringgit) into the bid.
- **QS engine:** its preliminaries rule prices every lettered clause, including the definitions ("C — Quantity Surveyor").
- **Assurance:** the Examiner checks the database, not the PDF. Nothing re-reads the document the contractor would submit.

---

## Mission 01 — Organisation and digital office

| Capability | Status | Evidence / gap |
|---|---|---|
| Organisation with several companies, filter, rename prompt | WORKS | 1.8.1; `office.py`, `office_routes.py`; `tests/test_zbuild81_org.py` (scoped member UI and API, aggregates, no leakage) |
| Roles, scoped members, invitations, audit log | WORKS | 1.8.0; `settings_routes.py`, `auth.scope_allows`, `AuditLog`; `test_zbuild7_office.py` |
| Company administration (legal identity, directors, ownership) | PARTIAL | `company_info.py` structures the identity facts and flags contamination. Not an editable typed record; values remain extracted facts |
| People (employees, CVs, availability) | PARTIAL | Person profiles, the CV engine `cv.py`, and the split between technical staff and officers. No availability or allocation across tenders |
| Document Vault with inline viewing | WORKS | `viewer.py` and `static/viewer/` (1.8.0); expiry dates; per-section extraction of embedded certificates (1.8.1) |
| Assets and equipment register | PARTIAL | Equipment is stored as facts and `ExecutionAsset`. No asset register with maintenance, specifications or hire status |
| Projects (completed, ongoing, references) | PARTIAL | Project facts and knowledge-graph entities; linking people to projects is partial ("No linked project experience") |
| Finance records | PARTIAL | Financial-period facts; Financial Examiner (`quality.py`). No integrity reconciliation (see Mission 07) |
| Company templates (CV, letterhead, theme) | WORKS | `settings_routes.py` templates, theme, branding, live previews |
| Signatories, signatures, stamps | PARTIAL | `execution.py`: stored by hash, signing requests, execution mode. No witness management |
| Work management (tasks, assignments, approvals) | PARTIAL | Action centre with assignment and due dates (`ActionState`), consolidated in 1.8.1. No free-standing tasks, no approval workflow engine |
| Calendar | PARTIAL | Deadlines on the Overview; site visits as an `.ics` export (1.8.2). No office calendar, no expiry calendar |

## Mission 02 — Intelligent Company Master

| Capability | Status | Evidence / gap |
|---|---|---|
| Extraction from a profile or from single documents | WORKS | `extraction.py`; profiles split into sections (`evidence.split_bundle`) |
| Every fact with source, page, excerpt and verification status | WORKS | `CompanyFact.document_id/page/excerpt/verified_quote/review_status/effective_date` |
| Confidence level and owner per fact | NOT BUILT | No confidence or owner column. `method` and `review_status` only |
| Canonical identities and relationships (person to qualification to project) | PARTIAL | `kgraph.py`: entities, aliases, audited merges, relationships. The 1.8.3 consolidation fix covers duplicate identities. Experience-to-company ownership is not modelled |
| Conflict resolution, provenance, duplicates | PARTIAL | `integrity.py`, `reconcile.py` (never merges on names). Conflicting values are flagged; there is no resolution workflow per fact |
| Typed, verified fields (e.g. nature of business checked against the sector) | NOT BUILT | The Nyamache draft printed "provision of telecommunication technology services" for a construction bid unchecked |
| Legacy Company Intelligence 2.0 / 4.0 / 4.1 and Personnel Intelligence 4.2 / 4.3 | INDEPENDENT | `alternative-studio/company_intelligence_*`, `personnel_*`. JS patches to the old app; logic not ported |

## Mission 03 — Document and template infrastructure

| Capability | Status | Evidence / gap |
|---|---|---|
| Original evidence immutable, versioned, hashed | WORKS | `documents.store_upload` (sha256, dedupe); replace creates a version (1.8.0) |
| Reusable company templates | PARTIAL | CV template, letterhead and theme. No policy or standard-letter library |
| Tender working documents (forms, proposals, schedules) | WORKS | `exports.py` (form renderer), `technical_studio` pack, QS workbook |
| Executed documents with controlled versions | PARTIAL | `SubmissionRevision` plus execution archive hash. No locked final-PDF register with submission receipts |
| One reusable document-generation service | PARTIAL | `document_design.py` serves the submission. CV, forms and technical documents each have their own renderer |

## Mission 04 — Opportunity Intelligence

| Capability | Status | Evidence / gap |
|---|---|---|
| Discover: national portal feed, awards, watchlist | PARTIAL | 1.8.2: `market.py` and `market_routes.py`, 6 tests on a fake feed. **Not yet run against the live feed:** paging of `api.autobonds.co.ke` not confirmed |
| Enrich: documents fetched; site visit, pre-bid and security read | WORKS (offline) | `market.read_tender`; Nyamache-style text verified in tests |
| Match: explainable capability match % per company | NOT BUILT | `company_fit` lists core documents, NCA, years and personnel counts per company; no score, no explanation of a match % |
| Evaluate: likely technical score, commercial potential | NOT BUILT | The scorecard is now read (1.8.4); not yet simulated |
| Decide: bid, investigate, partner or decline | NOT BUILT | Watch or adopt only |
| Activate: workspace from an opportunity | WORKS | Add to my tenders; AutoCompile step 1 finds a tender by number (1.8.3) |

## Mission 05 — Tender Master

| Capability | Status | Evidence / gap |
|---|---|---|
| Identity, particulars, contract facts (AI, quote-verified) | WORKS | `extraction.ingest_tender`: facts kept only when the excerpt is found verbatim on the page |
| Page segmentation (sections) | WORKS | `tender_intel.segment` |
| Mandatory requirements | WORKS (1.8.4) | Was DEFECTIVE: the reader knew only "MR1" labels and read 1 of 16 on Nyamache. Now `requirements.mandatory` reads numbered S/No tables too. Benchmark: 16 of 16 (`tests/test_znyamache_requirements.py`) |
| Technical scoring (categories, marks, pass mark) | WORKS (1.8.4) | Was DEFECTIVE: Kajiado layout only. Now 8 of 8 categories, 100 marks, 70% |
| Personnel and equipment asked for | WORKS (1.8.4) | 11 roles at three qualification levels; 8 equipment items |
| Submission rules (portal, handwritten BoQ, hard copy, serialisation) | WORKS (1.8.4) | `requirements.submission_rules` |
| Contradictions (Clarifications Register) | WORKS (1.8.4) | Was NOT BUILT. Now `clarifications.py` finds all five contradictions the review named, plus two the review missed. Open critical items block release |
| Financial evaluation rules (arithmetic, rates consistency) | NOT BUILT | Text is read as facts, not as rules |
| Eligibility and qualification criteria (machine-testable) | PARTIAL | `criteria.py` (AI) and `matching.py`. Depends on the AI extraction; sparse on Nyamache |
| BoQ structure | PARTIAL | `qs-boq/extract.py`. See Mission 10 for the classification defect |
| Contract obligations register | PARTIAL | Facts for retention, liquidated damages and periods. No obligations register |
| Addenda: versioning and impact | WORKS | 1.8.0: new tender version, changed particulars and affected bids |
| Requirement identity (a stable key per requirement) | WORKS | `evidence_intel.obligations` digests a key per requirement. Not stored as a table (see Data Contract) |

## Mission 06 — Qualification and compliance intelligence

| Capability | Status | Evidence / gap |
|---|---|---|
| Requirement-by-requirement evidence assessment | WORKS | `evidence_intel.assess`: verified, established, missing, expired, not met …, judged on the closing date |
| Distinguish: has evidence / needs evidence / fixable by hiring or finance / does not qualify / ambiguous | PARTIAL | Evidence states exist. "Fixable by hiring, subcontracting or financing" and "ambiguous" (now possible through clarifications) are not separate outcomes |
| Technical scoring simulator | NOT BUILT | The scorecard is now available as input |

## Mission 07 — Forms Studio (Forms Lab integration)

| Capability | Status | Evidence / gap |
|---|---|---|
| Discovery | DEFECTIVE | AI discovery (`tender_intel.discover`) is not grounded. The EPF insurance form exists nowhere in the tender text and was admitted. **Fix:** check each form against its source pages |
| Classification (bidder form, evaluation table, post-award) | DEFECTIVE | The Section III qualification table was read as forms, so CON-2, FIN-3.2, EXP-4.1 and EXP-4.2(a) each appear twice. The security route was not applied (a securing declaration was included where a bank guarantee is required) |
| Field mapping and template library (2.3) | WORKS | `form_templates.py` (16 PPRA form families), `template_engine.py` |
| Instance compilation (2.5) | WORKS, but starved | `instances.py` makes one PER-2 per role and one EQU per item. It was fed only by the AI criteria (empty on Nyamache), so one generic PER-2 and one EQU. 1.8.4 now supplies 11 roles and 8 items to the register; feeding the compiler is next |
| Answer reasoning and integrity (2.2–2.6) | WORKS | `form_agent.py`, `binding.py`, `integrity.py`, `inspector.py` |
| PER-1 schedule | DEFECTIVE | Template exists (`form_templates` PER-1). Not discovered on Nyamache (tender page 42) |
| Rendering and coverage verification | WORKS | `exports.py`, form coverage reconciliation (1.7.4) |
| Financial schedules integrity (assets vs liabilities vs equity, year labels) | NOT BUILT | FIN-3.1 on Nyamache: current assets above total assets, equity above assets, year columns unlabelled. Nothing flagged |
| Legacy Form Fidelity 1.5 / 1.6 / 1.7 | INDEPENDENT | `alternative-studio/form_fidelity_*`. The Forms Lab 2.x core *is* integrated (core 2.6.3) |

## Mission 08 — Evidence matching and gap resolution

| Capability | Status | Evidence / gap |
|---|---|---|
| Evidence chain requirement → fact → document pages | WORKS | `EvidenceUnit` (exact pages, sha), `EvidenceAssessment` |
| Specific, assigned document requests | PARTIAL | `EvidenceObligationRequest`, consolidated per company in the Action centre. Wording is document-level, not field-level ("… including the statement of financial position") |
| Evidence attached and indexed in the submission | WORKS when the register is right | The composer places evidence pages per requirement. Nyamache had none because the register had 1 row |

## Mission 09 — Technical Proposal Studio

| Capability | Status | Evidence / gap |
|---|---|---|
| Scheduling engine (FS/SS/FF/SF, CPM, calendars) | WORKS | `technical.py`, Gantt editable (1.8.0); `tests/test_vault_technical.py` |
| Technical Agent (methods, sequencing, resources) | WORKS | `technical_studio.py`; acceptance 1.7.4 on Kajiado |
| Included in the AutoCompile journey | DEFECTIVE | `autocompile.py`: technical waits for the priced BoQ. Nyamache pricing never completed, so no proposal and no programme |
| QA, HSE, environmental, risk plans | PARTIAL | Sections in the pack; not driven by the tender's scoring parameters |
| Cash flow, procurement schedule, commissioning | NOT BUILT | Cost phasing exists (1.7.4); no cash-flow forecast |

## Mission 10 — QS Studio

| Capability | Status | Evidence / gap |
|---|---|---|
| BoQ extraction | WORKS | `qs-boq/app/boq/extract.py`, 47 service tests |
| Row classification (measured, lump sum, provisional, descriptive, heading, collection) | DEFECTIVE | `extract.py`: in preliminaries every lettered clause becomes a priced item, and `resolve.py` spreads the preliminaries percentage over all of them, so "B — Architect" and "C — Quantity Surveyor" get KES 109,456.69 each. Particulars and definitions must be classified as descriptive |
| Rate construction ladder (company book, handbook, library, agent) | WORKS | `resolve.py`, `pricelib.py`; QS agent (`agent/runner.py`) |
| Market research agent | WORKS (needs OpenAI) | `qs-boq/app/market/agent.py`; URLs must come from the search; median of usable prices |
| Reconciliation items → collections → bills → grand summary | DEFECTIVE | Nyamache: the bill summary page stayed 0.00; Studio's own grand summary did not follow the tender's 5-bill structure and lumped three bills into "General"; no VAT line where the tender's total is VAT inclusive |
| Budget and price controls | PARTIAL | `budget.py`: estimate, budget and per-m² cap. Misses squashed text and the "security ≤ 2% of tender sum" implied minimum |
| Commercial simulation (overheads, risk, profit, tax) | NOT BUILT | Policy percentages exist; no interactive model |
| One authoritative tender sum in every document | DEFECTIVE | Form of Tender price blank while the grand summary claimed equality. The Examiner blocks release on the mismatch (correct), but the draft wording is wrong |
| Handwritten-BoQ tenders | NOT BUILT | Now detected (1.8.4 clarifications). The output for hand-copying is not built |
| Legacy QS 3.6–3.9 (rate analysis, knowledge bank, narrative agent, project model) | INDEPENDENT | `alternative-studio/qs_*`; overlap with `qs-boq` not verified |

## Mission 11 — Procurement intelligence

| Capability | Status | Evidence / gap |
|---|---|---|
| Market price discovery for BoQ lines | WORKS (needs OpenAI) | `qs-boq/app/market/agent.py` (the "procurement agent" is this market-price agent) |
| Quotation requests, supplier comparison, purchase orders, marketplace | NOT BUILT | — |
| Material demand from the BoQ | NOT BUILT | — |

## Mission 12 — AutoBonds and embedded finance

| Capability | Status | Evidence / gap |
|---|---|---|
| Tender security as an external-provider handoff | PARTIAL | 1.7.4: security requirement read, issued guarantee uploaded. Amount and validity now checked for contradictions (1.8.4). No API link to AutoBonds |
| Wallet and guarantees UI | INDEPENDENT | `alternative-studio/wallet_guarantees_1_1`, `tender_guarantee_wallet_1_2`, `tender_security_1_3` (UI demos, simulated) |
| Financing need detection (capacity, cash flow, imports) | NOT BUILT | — |

## Mission 13 — Submission Composer

| Capability | Status | Evidence / gap |
|---|---|---|
| Designed volumes: cover, covering letter, at a glance, contents, index, dividers, frames, serial pages, watermark | WORKS | 1.7.5: `submission.compose`, `document_design.py`. Nyamache confirms the presentation |
| Requirement-driven manifest | PARTIAL | The composer orders by section kinds and includes what the examiner returns. It still discovers forms itself, rather than consuming an approved manifest |
| Compliance index | WORKS (1.8.4) | Was DEFECTIVE (1 row). Now one row per requirement, with a status where unanswered (missing, decision needed, prepared in Studio …) |
| Two envelopes, file-size limits, bookmarks | PARTIAL | Envelopes read from the text (`tb.ins.two_envelope`); volume breaks exist; no size limits or bookmarks |

## Mission 14 — Independent Tender Assurance

| Capability | Status | Evidence / gap |
|---|---|---|
| Examiner over the records (forms, evidence, pricing, technical, security) | WORKS | `submission.examine`; blocks release on findings |
| Audit of the **actual PDF** against the tender | NOT BUILT | Nothing re-reads the composed document. Next build: re-read the PDF for duplicated forms, forms not in the tender, the price in the Form of Tender versus the grand summary, index rows versus the register, blank mandatory fields |
| Audit of a submission prepared outside Studio | NOT BUILT | Follows from the PDF auditor |

## Mission 15 — Execution and submission

| Capability | Status | Evidence / gap |
|---|---|---|
| Authorised signatories, specimens, stamps, signing requests, execution copy bound to the examiner fingerprint | WORKS | `execution.py`, `test_zbuild6_execution.py` |
| Witnesses; physical versus electronic signature distinction | NOT BUILT | — |
| Submission receipts and the exact submitted version | PARTIAL | Outcome recording (1.8.0); no receipt upload tied to a locked PDF hash |

## Missions 16–17 — Project Studio and business intelligence

| Capability | Status | Evidence / gap |
|---|---|---|
| Convert an awarded tender to a project | NOT BUILT | — |
| Market analytics (who buys, who wins, awards by sector) | WORKS (offline) | 1.8.2 Opportunities analytics |
| Win/loss and margins over time | NOT BUILT | Outcomes recorded per bid; no analysis |

## Missions 18–20 — Agents, data contract, quality

| Capability | Status | Evidence / gap |
|---|---|---|
| Orchestrator | PARTIAL | `autocompile.py`, a state machine over the records (good). The gating defect is above |
| Specialist agents | PARTIAL | Form Agent, Technical Agent, QS Agent, Market Agent. No Compliance, Evidence, Finance, Assurance or Office agents |
| Model gateway with budget | WORKS | `llm.py`: structured outputs, cost per job, spending limit |
| Shared data contract | PARTIAL | See `STUDIO_DATA_CONTRACT.md`. Requirement, Decision, Proposal and Manifest are not first-class stored objects |
| Benchmarks | PARTIAL | Kajiado (fixtures), Nyamache (1.8.4). The other 9 benchmark types in the mission: none |
| Postgres parity | WORKS | The suite runs on SQLite and Postgres since 1.8.3 |
| Repeatability | PARTIAL | Deterministic readers are tested for identical output. Two-run comparison of AI stages exists for forms (`quality.py`) only |

---

## Nyamache defects → root cause → status

| # | Observed in the draft | Root cause (verified in code) | Status |
|---|---|---|---|
| 1 | Compliance index with 1 row | Requirement readers tuned to the Kajiado layout (`checklist_rows`, `technical_register`) | Fixed 1.8.4 (16 + 8 + 8 + 11 rows) |
| 2 | Contradictions adopted silently | No clarification engine | Fixed 1.8.4 (Clarifications Register; critical items block release) |
| 3 | Handwritten-BoQ rule not flagged | No submission-rule reader | Detected 1.8.4; output for hand-copying not built |
| 4 | EPF Common Fund form included | AI form discovery not grounded on its source pages | Open: form grounding check |
| 5 | Duplicate CON-2 / FIN-3.2 / EXP-4.1 / EXP-4.2(a); qualification table as a form | Section III evaluation table read as forms | Open: classify evaluation-section pages; canonical deduplication |
| 6 | Tender-securing declaration included | Security route not applied to the form list | Open: route from MR03 |
| 7 | One generic PER-2, one EQU, no PER-1 | Instance compiler fed only by AI criteria; PER-1 not discovered | Register fixed 1.8.4; compiler feed open |
| 8 | Prelim definitions priced (KES 109,456.69 against "Quantity Surveyor") | `qs-boq` prelim rule prices every lettered clause | Open |
| 9 | Bill summary 0.00; grand summary not in the tender's structure; no VAT | Composer builds its own summary from engine bills | Open |
| 10 | Form of Tender price blank, yet "equals the grand summary" printed | Fixed wording in the composer | Open (wording); the release block already exists |
| 11 | FIN-3.1 figures that do not reconcile | No financial integrity checks | Open |
| 12 | "Telecommunication technology services" as the nature of business | No typed company fields or sector check | Open |
| 13 | Technical proposal and programme absent | AutoCompile gates technical work on a complete priced BoQ | Open |
| 14 | No supporting documents attached | Follows from #1 (no requirements to attach evidence to) | Expected fixed by 1.8.4; to verify on re-run |
| 15 | No audit of the produced PDF | Examiner reads records only | Open: PDF auditor |
