# CI10 – Company intelligence integrity, equipment and organograms

Branch `convergence/one-studio-2.0`, started from 2dde7b4. Main is untouched. All fixtures are synthetic (invented
companies, people, plates and invoices). No private PAVICON or Deluxe document is used in a test or committed. No paid
AI was run.

## 1. Pipeline traced

Ingestion runs as follows:

1. `documents.store_upload` stores the file (the sha256 hash stops the same file being read twice).
2. `documents.extract_text` reads the text of each page.
3. `extraction.ingest_company` groups pages into batches (`page_batches`, 24,000 characters each). It makes one
   structured `company_facts` call per batch, checks every excerpt against its page, and writes `CompanyFact` at a new
   master version.
4. `kgraph.sync_entities` and `derive_relationships` build the canonical entities.
5. The evidence units feed `evidence_intel.assess`, the requirement register. Its equipment branch gives the required,
   claimed and evidenced quantities.

Downstream consumers:

- `decisions.equipment_register` drives the UX09 controls.
- `commitments.build` is the C02 register.
- The forms use `prep.snapshot_facts` through the job snapshot.
- `technical_studio.context` and the hire proposals feed the Technical Agent.
- `submission` is the Draft Factory.

## 2. Root-cause analysis: why the equipment did not update or went back to zero

Each cause below was reproduced with a deterministic test before it was fixed.

| # | Cause | Effect seen | Fix |
|---|---|---|---|
| R1 | Facts were kept in memory until the last batch had been read. A batch that failed with a non-provider error (an answer cut off at the output limit is invalid JSON, so it fails) raised before anything was stored. The task then retried and read every batch again. At temperature 0 the same batch failed the same way each time. | A dense equipment register or schedule produced no facts at all, and the paid calls were repeated. | Each batch's facts are stored as soon as it is read. The pages read are recorded on the document. A failed batch is split and read again, and a page that still fails is recorded. The run carries on. |
| R2 | Equipment matching required one item's words to be a subset of the other's. "Tipper truck" never matched "TATA LPK 1613 Tipper". Sizes were any digits, so a model number (1613), a plate (123) or a size the tender did not ask for excluded an item. | Inventory showed as 0 ("0 of N in the Company Master"). The real tippers and generators disappeared. | Equipment types use a category vocabulary, so a tipper, dump truck or tipping lorry is one type. Sizes are read only together with their unit (m³, litres, kVA, kW, tonnes). |
| R3 | When an item's size did not meet the requirement, the item was dropped from the count. | A tender asking for a 100 kVA generator reported zero generators, although four 45 kVA units are on record. | Inventory, specification-compatible, unknown specification, incompatible (with the reason), evidenced, purchase evidence and shortfall are kept as separate numbers. |
| R4 | Quantities were added up across every record whose name matched. A repeated invoice copy, or the same item spelled differently, multiplied the count. | Two copies of one invoice turned 2 mixers into 4. | An asset register: plates, serial numbers and chassis numbers identify assets. Copies of the same invoice count as one purchase. A type's quantity is the larger of its identified assets and its best single statement, never the sum of every mention. |
| R5 | A scanned page with no vision provider was dropped silently. A transcription error was passed on to the model as page text. | The scans were "processed" but nothing came of them, with no warning. | The page is recorded on the document as unreadable, with the reason. The contribution says plainly when nothing was recovered. |
| R6 | One unopenable file failed the whole ingest. | Nothing from the other documents was stored. | That file is marked `unreadable` and the other documents are still read. |

The snapshot logic does not lose facts. `snapshot_facts` reads `version <= job version`, and new facts are never
superseded on ingest. The evidence register reads the live master.

## 3. The apparent 250-fact ceiling

No code limits facts to 250. Only two 250 constants exist:

- `evidence.page_type` uses a 250-character title window.
- The Company Master facts table shows 50 rows per page.

The ceiling is the size of one structured answer. gpt-4.1 returns at most 32,768 output tokens. One fact with its
excerpt is about 115 tokens (measured on a typical equipment fact), so one call can return about 250–290 facts.

A batch of up to 24,000 characters of dense register pages needs more than that. Two things then happen:

- The answer is cut off, which is invalid JSON. Before CI10 this triggered R1.
- Or the model stops early and the batch is under-read.

CI10 handles both:

- An answer with 200 or more facts (`FACT_SATURATION`) is treated as possibly cut short. Its pages are read again in
  halves, down to single pages and then half-pages, at most 3 levels deep.
- An invalid answer is split the same way.

Facts that repeat are deduplicated, so a re-read never stores a fact twice. This could not be confirmed against the live
Deluxe usage log: the private run is not available here. That confirmation is listed as a limitation.

## 4. Before and after (synthetic benchmark, `scripts/ci10_walkthrough.py`)

| Requirement | Before CI10 | After CI10 |
|---|---|---|
| Tipper truck (3), with 2 × "TATA LPK 1613 Tipper" on record | claimed 0, missing | inventory 2, compatible 2, evidenced 2 once logbooks were added |
| Generator 100 kVA (1), with 4 × 45 kVA on record | claimed 0, "no Generator in the Company Master" | inventory 4, compatible 0, incompatible 4 ("45 kVA does not meet 100 kVA") |
| Concrete mixer, with an invoice uploaded twice | 2 rose to 4 (multiplied) | inventory 2, purchase evidence 1 |
| Register page cut off by the output limit | whole ingest failed, every batch read again | 6 pages stored, one task attempt, batch 1 read once |

## 5. Changes

**Persistent, incremental intelligence** (`extraction.ingest_company`, `documents.extract_text`,
`Document.ingest` JSON column added by additive migration):

- Only unread documents are read, and within a document only its unread pages.
- Each batch's facts are stored as soon as the batch is read.
- Splitting and saturation handling as described in section 3.
- `facts_partial` and `unreadable` document states.
- Duplicates and rejected excerpts are counted per document.
- Nothing is ever superseded by ingest.
- The prompt (version 2.2.0) asks for equipment identity, capacity with unit, tare weight, supplier, invoice number and
  evidence type, and for every item of a multi-item document. For people it asks for department, reports_to and
  engagement.

**Equipment** (`app/equipment.py`, used by `evidence_intel`):

- The register: assets and aggregates, identity by plate, serial and chassis number, conflict flags.
- Evidence classes: mentioned, purchase, registered ownership, hire, asset register, specification, schedule.
  Certified-copy markings are recorded on each source.
- `match` returns the separate numbers. A purchase is never counted as proof of current ownership or availability.

**Assessment, decisions and commitments:**

- The evidence row carries `quantities` with these keys: required, claimed (= compatible), evidenced, inventory,
  compatible, unknown, incompatible, purchased, shortfall. It also carries `equipment_match`, with a summary, the
  conflicts and the per-asset sources.
- The UX09 equipment control shows inventory, units meeting the specification, evidenced units and purchase evidence,
  plus the mismatches and conflicts.
- "Commit all" counts as owned only the units that meet the specification.
- Owned units committed beyond the compatible ones are refused.
- Cross-lot conflicts are flagged (`equipment_lot_conflicts`).

**Document contribution** (`app/contribution.py`):

- Recorded at ingest:
  - new facts;
  - new and enriched records by kind;
  - duplicates;
  - conflicts;
  - unreadable and failed pages;
  - for each open workspace, coverage before and after, the equipment numbers that changed, and the remaining gaps.
- Shown on the company page ("What your latest documents added"), with links to each cited page in the viewer.
- Summarised in the Company agent's outcome in Studio.

**Technical consistency** (`technical_studio.hire_resources`; fixes the UX09 limitation):

- Units committed as owned that meet the specification are never proposed for hire.
- Committed hire or lease is carried as committed hire capacity, with the agreement still to be evidenced. It is not
  treated as confirmed availability.
- Only the uncovered remainder is proposed for hire.
- A committed hire does not also appear as a new "to be hired" commitment.
- The approval fingerprint still reads only required, claimed and evidenced, so existing approvals are not marked stale
  by the new fields.

**Organograms** (`app/organogram.py`):

- *Company organogram.* Built from Company Master facts: role, department, reports_to and engagement.
  - Lines read from a document are proposals until confirmed.
  - Lines can be edited in Your Office (`/companies/{id}/organogram`): manual facts, with history kept.
  - Vacancies and external specialists can be recorded.
  - Witnesses, auditors and commissioners are excluded.
  - The original organogram document is listed as evidence, unchanged.
- *Project organogram* (Technical deliverable).
  - Built from the required positions (tender reading and personnel criteria) and the canonical commitments.
  - Confirmed and provisional nominations are distinct, and lots are shown.
  - Reporting lines are taken only from confirmed company lines. Otherwise the role structure is drawn dashed and
    labelled "to confirm".
  - No named relationship and no workforce number is invented.
  - It is redrawn from the current commitments on every view and every compile, with no stored copy to go stale.
- *Rendering.*
  - Deterministic tidy layout. Leaf-only levels with more than 5 boxes are stacked into columns.
  - Text is wrapped and the legend is sized to its labels. White background.
  - SVG for the screen. Native PDF drawing on A4 landscape, because MuPDF's SVG import drops dash patterns.
  - Shown inline in the Technical workspace (Organogram tab) and in the Studio technical panel.
  - Placed in the compiled tender's technical section (`technical-organogram`), with an editable SVG under
    `editable/`.
  - No stamps or signatures are ever applied.

## 6. Integration matrix

| Area | Reads | Writes | Verified by |
|---|---|---|---|
| Ingestion | documents | CompanyFact (enrich only), Document.ingest | `test_new_documents_enrich…`, `test_a_page_that_cannot_be_read…`, `test_a_stopped_provider…`, `test_an_answer_that_may_have_been_cut_short…` |
| Equipment register | equipment facts, documents, entities | nothing (derived) | `test_repeated_invoices…`, `test_certified_markings…`, `test_inventory_and_qualifying…` |
| Scanned pages | PDF pages | Document.ingest.unreadable_pages | `test_a_scanned_page…` |
| Evidence register | register + evidence units | row quantities, equipment_match | `test_vault_integrity` (updated), CI10 tests |
| UX09 decisions | evidence rows | unchanged responses | `test_new_evidence_updates…`, `test_commit_all_equipment…`, `test_zux09_decisions` |
| Forms | commitments | answers | `test_new_evidence_updates…` (EQU sourcing) |
| Technical Agent | equipment rows + commitments | proposed_resources | `test_technical_hire_proposals_consume…` |
| Contribution | assess before/after | Document.ingest.contribution | `test_each_document_shows…` |
| Company organogram | person facts | manual person facts | `test_the_company_organogram…` |
| Project organogram | requirements, commitments, company lines | nothing (drawn on demand) | `test_the_project_organogram…`, `test_a_wide_organisation…` |
| Draft Factory | project organogram | technical section PDF + editable SVG | `test_the_project_organogram…` (specialist_inputs) |
| No AI | – | – | `test_assessment_register_contribution_and_organograms_never_call_a_model` |

## 7. Deluxe benchmark and the Surveyor

The Deluxe source documents are not available in this environment, so the preliminary items have not been inspected:

- two TATA tippers;
- a FIAT water bowser;
- a BOMAG roller;
- mixers and hoists;
- four 45 kVA generators;
- pumps and compressors;
- total stations, compaction equipment, vibrators and survey equipment;
- an organogram.

The synthetic benchmark reproduces each of these patterns. The Surveyor (Malachi Odongo Otieno) is not assumed to be in
the profile. UX09 already lets the customer nominate him as a provisional external specialist. CI10 places that
nomination in the project organogram as provisional, and in the company organogram as an external specialist. Whether
he appears in Deluxe's own organogram can only be confirmed by reading that document, which should be done on the live
workspace without regenerating it.

## 8. Limitations

- The 250-fact explanation is an inference from output limits and the code path. The live usage records (output tokens
  per `company_facts` call) should be checked on the Deluxe workspace to confirm it.
- Re-reading saturated batches costs extra calls, by design and only when an answer is near the limit.
- Reading scans visually needs the OpenAI provider. Without it, pages are reported as unreadable rather than read.
- When there is no confirmed company line, the project hierarchy is a generic role structure, clearly labelled as one
  to confirm.
- Cross-lot conflicts are flagged within one workspace. Conflicts across different tenders are not yet checked.
- Equipment categories are a fixed vocabulary. An unusual item falls back to word matching.
- Documents read before CI10 have no recorded contribution. Their facts are unaffected.

## 9. Results (all suites run after the final changes)

| Suite | Result |
|---|---|
| SQLite | 255 passed, 1 skipped (includes 14 new CI10 tests) |
| PostgreSQL | 255 passed, 1 skipped |
| QS | 70 passed |
| Independent assurance | 114 OK |
| Lab benchmark | 22/22 |
| Contrast, CI10 screens | 0 failures (6 screens, from the walkthrough) |
| Contrast, rendered suite | passes (inside the SQLite and PostgreSQL runs) |

The screenshots, sample organogram PDFs and SVG, and `report.json` (before and after numbers, the compiled-inclusion
record) are in `samples/ci10/`.
