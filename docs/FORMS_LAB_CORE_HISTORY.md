> History of the knowledge core this system is built on (Forms Lab 2.0 → 2.6.3), kept for reference. The current README is at the repository root.

# Forms Lab 2.6.3 — Knowledge integrity and compiler stabilisation

**2.6.3:** ⟳ Recompile no longer fails when an equipment form's "owned" answer is kept from an earlier run (KeyError in
the owned-equipment rule); the recompile test now also proves both recompiles completed. ONE STUDIO 4.0.1's bridge
accepts only 2.6.1/2.6.2 — add "2.6.3" to its version check (export_forms.py and integrated_compiler.py) before using it
with this build.

**2.6.2 (from run 12):** the equipment page check needs half of the item's distinctive words, not all (run 12 withdrew
the tipper truck's own "owned" answer because page 36 does not say "tipper" — so PAVICON reappeared as owner of its own
truck); a figure that is plainly a year (2023 operating cash flow "2,023") is quarantined whatever extracted it.

**2.6.1 adds:** declaration authority (the AI review can only answer a declaration from that declaration's own decision —
never "no contract non-performance" from "no litigation") and **⟳ Recompile** next to **↻ Refresh intelligence**:
Recompile uses the same knowledge and decisions with no AI calls, so two recompiles must give identical registers;
Refresh intelligence searches for new evidence and re-runs AI resolution, and every change shows on the Runs tab.
See `ACCEPTANCE-2.6.md` for the test results, the run 10/11 regression fixtures and known limitations.

Baseline: 2.5.1, PAVICON / Kajiado job 2, runs 10 and 11. `app/version.py` says `2.6.0`; so do the header and `/api/version`.
Database, job 2, confirmed decisions, templates, verified evidence and port 8096 are preserved.

## Why 2.6

Runs 10 and 11 were identical inputs on the same build, yet 26 of 413 answers changed, and the system could still
put one entity's evidence into another's field: Alexander's degree on David's CV (the AI review was allowed every selected
person's facts on every form), the SHACMAN truck's details on both rollers (the equipment matcher accepted the shared word
"ton"), PAVICON as "owner" of its own truck (the owned-equipment rule ran before the restored answer arrived), a working
capital calculated from a figure in conflict. Each stage had its own safeguards; a later stage could undo an earlier one.

## Knowledge Integrity Layer (`app/integrity.py`)

One deterministic pass at the end of every preparation run, over **every answer whichever route wrote it** (record
binding, document search, AI review, customer decision, calculation, recovered history):

| Check | Rule |
|---|---|
| Person ownership | A PER-2's particulars must come from that form's own person: facts of that person (or name variants reconciled with corroborating evidence) or a document page that names them. Otherwise withdrawn with the reason. An unassigned role's CV waits for the person (no employer details or commitments before anyone is named). |
| Equipment ownership | An equipment form's details must come from that item's record, matched on the item's distinctive words (a roller never takes a truck's record because both say "ton"), or a page that names the item. |
| Period context | A financial figure in a year's column must come from that year (fact period or the quoted page). |
| Applicability, re-evaluated | Conditional rules run after all evidence has arrived: owned equipment has no owner or rental agreement, whenever "owned" is established. |
| Temporal validity | A certificate or registration valid only until a year before the tender closes is turned into a proposal: confirm a current one. |
| Validation outcome | Each answer records structure · entity · evidence · applicability · accounting (register column *Validation*). |

The AI review on a CV now sees only that CV's person and decision.

## Financial Examiner, completed

- Total assets exactly equal to current assets → flagged as a likely misread (run 10, 2024: 619.45M both).
- Negative liabilities → flagged.
- **Dependants inherit conflicts**: working capital, net worth, derived liabilities, KES equivalents and the average turnover become conflicts when an input is in conflict ("awaiting reconciliation").
- A recovered fact behind an implausible or misread figure is **quarantined** in the Company Master (kept with its history, no longer used by any binding or tender) — e.g. the 2023 cash flow "2,023".
- Findings appear in Blocking items and the Scorecard, not only in the field history.

## Compiler and documents

- Requirement list de-duplicated before counting: form coverage is measured against the tender's requirements, not against what was generated.
- PER-1 lists every required role, with the name blank until someone is assigned.
- PER-2 "Job title" (present employment) is the person's current job from their record, never the role proposed in this tender.
- **FIN-3.3 revision 2** is never placed on the FIN-3.4 page; revised templates are located again and the forms they wrongly superseded come back. **New template FIN-3.4** (current commitments; "None declared" from your answer).
- **New template CON-2**: the three statements are explicit choices from your answers (new question: non-performance), and the reporting year is written into them ("since 1st January 2021") — from Section III when stated, otherwise the standard 5 years, proposed for confirmation.
- Clean and review copies say **DRAFT — not for submission (n items outstanding)** until the submission gates pass; the review copy no longer says "print the clean copy for submission". Signature blocks are kept together.

## Repeatability

Model calls run at temperature 0 with a fixed seed; recovered evidence is reused from the Company Master; unanswered
proposal questions are refreshed every run, so a suggestion stored by an earlier run (the "Kangi" Site Agent) never
contradicts the forms. Re-run twice and compare on the **Runs** tab.

**Upgrading from 2.5.1:** start-up needs no new columns. Re-run job 2 twice. Expect on the first run: CON-2 and FIN-3.4
templates applied (one new CON-2 question), FIN-3.3 re-located, integrity withdrawals listed in Blocking items (David's
degree, roller details) and financial conflicts on 2024. The second run is the repeatability comparison.

## 2.5.1 — fixes from job 2, run 9 (first run on 2.5.0)

| Finding in run 9 | Fix |
|---|---|
| PER-2#project_manager compiled twice (46 fields): the tender's criteria state the Project Manager twice. | Roles and items are de-duplicated before compiling; an existing duplicate instance is withdrawn on the next run (status duplicate, with the reason). |
| 2023 operating cash flow "2,023.00" — a year read as a figure. | The Financial Examiner flags figures that are implausible beside the year's other figures (a year, a page number) as conflicts; the statement search never records a year as an amount. |
| Tipper truck found "owned" by the document search, yet the Owner field was filled. | After the search, owner and agreements are N/A whenever the source is owned, as the form instructs. |
| Equipment details found in PAVICON's documents (SHACMAN F2000, Meengotti 190 ES) stayed in the forms only. | They join the Company Master as equipment candidates, so the next tender binds them directly. |

## 2.5 — Acceptance run A: complete compilation

| Area | 2.5 |
|---|---|
| Form Instance Compiler | Decides how many copies of each form the response needs: **one PER-2 per personnel assignment** (every required role, every person you name) and **one Equipment form per required equipment item**. The tender's own form is instance 1; further instances are job-scoped with stable keys (`PER-2#site_agent`, `EQU#concrete_mixer`) and resolve independently — an unassigned Project Manager never blocks the Site Agent's CV; missing equipment evidence never hides an equipment category. Instances no longer needed are withdrawn with the reason, never deleted. |
| Equipment (template revision 2) | One field per attribute (manufacturer, model and power rating, capacity, year, location, current commitments, source, owner, agreements), bound to the matching equipment-register entry; owner and agreements are N/A for owned equipment, as the form instructs. Every equipment requirement in the Tender Master is now a criterion (run 8 had 1 of 6). Existing tenders are upgraded in place on the next re-run (template revisions). |
| Attribute-level measurement | Five measures replace the single percentage: **form coverage**, **evidence coverage**, **preparation** (table cells counted individually), **decision readiness** (decisions and declarations resolved, proposals pending) and **verified accuracy**. Shown on the job page, the Scorecard and the register. |
| Consolidated evidence requests | After the Company Master and the original documents have been searched, Studio lists the *documents* that would complete the tender — one entry per document, with every form attribute it resolves (e.g. "Equipment register… resolves 16 items in EQU, EQU#concrete_mixer"). Uploads enrich the permanent Company Master; "Use new evidence" re-runs the affected answers. |
| AI review restrictions | The whole-form AI review may not decide applicability (it can only close the alternative your own decision rules out), may not write notes such as "Not Applicable" or "not found" as answers, and may not set tables, records or financial figures. Answers it set that way in earlier runs are withdrawn on the next run (the EXP-4.2(b) "Not Applicable (no sub-contractor)" and the 2022 total assets of run 8). Financial answers come only from records, quote-verified statement extraction and calculations. |
| Financial Examiner | Per year: current assets ≤ total assets; assets = liabilities + equity; working capital = current assets − current liabilities; current ≤ total liabilities; total liabilities equal to current liabilities is noted for confirmation. Inconsistent figures become conflicts with the reason on both figures — never corrected silently. |
| Semantic validation | Shell records (a row naming an item with no details) are not "populated". Composite fields keep a supported part (CBQ "Name and email of contact person" keeps the name when the e-mail is not on file). |
| Benchmark accuracy worksheet | Accuracy tab → **Benchmark accuracy worksheet**: every answer on the seven benchmark forms (and their instances) with its evidence excerpt, source page and an automated check (Level 1 structure, Level 2 evidence: matches the excerpt / calculation / customer decision / no evidence). Mark only what the checks cannot settle and upload it back; confirmed answers are protected and become the regression baseline. |
| Run comparison | Every preparation run is recorded. **Runs** tab and `comparison.xlsx`: added, retained, changed, withdrawn and unresolved answers between the last two runs; a change to an answer you verified is flagged. |
| Document production | Each repeating record (projects, CV entries) is kept together on one page where possible. |

## 2.5 — Acceptance run B: complete knowledge resolution

| Area | 2.5 |
|---|---|
| Person reconciliation | Name variants are merged only with corroborating evidence — the same ID, e-mail, telephone or registration number, or the same role and qualification — never on similar names alone. Unconfirmed similarities are listed, not merged. A person's details are gathered across the reconciled variants. |
| Personnel-to-project links | PER-2 "Project experience" is filled from project records that name the person (role, duration, value, client); otherwise the person's CV is requested. |
| Equipment ownership and availability | From the equipment register; targeted document search per item before anything is requested. |
| Typed addresses, knowledge persistence, feedback loop | As in 2.4.1–2.4.2, preserved. |

**Upgrading from 2.4.2:** start-up adds the new columns and the `run_snapshots` table. Open job 2 and click
**↻ Re-run preparation** twice: the first run upgrades the Equipment form, compiles the instances and records a
snapshot; the second gives the run-to-run comparison (expect "retained" for nearly everything).

## 2.4.2 — fixes from job 2, run 6 (first run on 2.4.1)

| Finding in run 6 | Fix |
|---|---|
| 15 answers populated in run 5 were replaced with nothing (FIN-3.1 total assets 2023–24, FIN-3.2 turnover 2023–24, ELI-1.1 e-mail, CBQ registering body). The guard only trusted Company Master facts, not quotes from the company's documents. | A quote from a company document that is still uploaded now counts as standing evidence: the answer is kept and its figure is fed into the Company Master. An answer the Examiner proves wrong is still withdrawn, with the reason. |
| Those 15 answers are already gone from the database. | On the next re-run, every answer an earlier run replaced with nothing is **restored as a proposal** from the Inspector's record (with the reason). Restored figures join the Company Master as unverified candidates (`restored_answer`), so the KES equivalents and average turnover are calculated — as proposals until you confirm them against the statements. |
| The statement search looked at 6 pages for all three years at once, so results varied from run to run. | One focused search per year (8 pages each, ranked by that year). Anything found is kept in the Company Master, so it never needs finding again. A figure must be a number. |
| PER-2 followed the tender's first criteria role (Project Manager, unanswered) instead of Alexander, your confirmed Contractor's Representative: 11 fields waiting. | PER-2 follows the person you confirmed. |
| Alexander proposed twice (profile spells him "Kangi", your answer "Kanyi"). | A person already confirmed under a name variant is not proposed for another role. |
| CBQ contact person filled with the AI's "not found explicitly…" sentence. | The Examiner rejects notes that the information was not found. |


## 2.4.1 — knowledge feedback loop (from the review of job 2, run 5)

Run 5 showed turnover for 2022–2024 in FIN-3.2 while the average said "available for 1 of 3 years" and the KES
equivalents were missing. Cause (confirmed in the code): figures the Form Agent recovered from the statements were
written into that one form answer only; the calculations read the Company Master, which never received them.

| Area | 2.4.1 |
|---|---|
| Feedback loop | A figure or company particular the Form Agent recovers from the original evidence (quote verified) is registered in the Company Master as a **candidate** fact (`method = form_agent_retrieval`), reconciled with the existing records (consistent or conflict). Tender-specific decisions never go there. |
| Dependency recalculation | After new candidates, every deterministic binding and calculation in the job is re-run with no AI calls: KES equivalents, average turnover, working capital, net worth, the same company attribute on other forms. Recalculation only adds or corrects; it never empties an answer. Each change is recorded as *Knowledge feedback* in the Inspector. |
| Accounting relationships | Total liabilities = total assets − equity; total assets = liabilities + equity; current liabilities = current assets − working capital (plus the existing working capital and net worth), within one period, with the formula and sources recorded. |
| Preservation | The regression guard now also keeps a representative's or staff member's detail (e.g. ELI-1.1 telephone) when the same person is still selected and the same fact is still on file. |
| Typed addresses | A generic "address" is postal only when it is a P.O. Box. Building and floor from a different address record than the location are *proposed* with the reason instead of being merged silently. |
| Inspector | Each answer shows its origin: canonical knowledge, targeted evidence retrieval, AI reasoning, customer decision, Studio proposal or deterministic calculation; each fact shows which fields it has reached. Register column *Answer provenance*. |


## 2.4 — what changed

**Check the running build first.** The header shows `build 2.4.0`; `curl http://127.0.0.1:8096/api/version` returns it too,
and the app logs `[forms-lab] … build 2.4.0` at start-up. If you still see 2.3.x, the image was not rebuilt from this
folder: run `docker compose up --build` from the folder you unzipped 2.4 into.

| Area | 2.4 |
|---|---|
| Knowledge Inspector | Every field records each resolution attempt on every run, including failed ones: field contract → Company Master binding → document search → decisions/proposals → Tender Master → calculation → statement search → Form Reasoner → Examiner → regression guard. Job tab **Knowledge Inspector** groups unresolved fields by where they stopped (never extracted, extracted under another name, extracted but not retrieved, evidence conflict, rejected by the Reasoner or the Examiner, waiting for a decision). Each register row has **inspect**: binding, history, evidence, related facts and financial candidates. The register gains *Origin* and *Resolution history* columns. JSON at `/api/jobs/{id}/inspect/{answer_id}`. |
| Tender criteria | New `criteria` table: testable rules (min value, count, look-back years, qualifications, min years, quantity) read from the qualification and data-sheet pages (quote-verified, one Level 2 pass), with Tender Master facts filling any category the pages do not give. Existing tenders gain criteria on their next re-run; the tender page shows them and can re-read them. |
| Propose, then confirm | Before any question is answered, Studio proposes the team (people ranked against each role's criteria, one person per role), the staff commitment, the similar projects (ranked by the criteria: value, recency, scope, role, evidence — not by size), the authorised representative, the signatory's residence and the equipment schedule. Those answers print in the draft and are `proposed` (marked in the review copy and in Blocking items) until confirmed. **Confirm all proposals** on the Prepare tab, or change any of them. Legal declarations, prices and commercial offers are never proposed. |
| Financial reconciliation | All candidate figures per year are kept. Two different figures for the same year and metric are a **conflict** with both shown; the first one never wins silently. Reported revenue and construction turnover are separate measures: revenue is proposed as the FIN-3.2 proxy (marked, never shown as verified construction turnover). Years are counted back from the latest year on file, so a missing year cannot shift the columns. |
| Regression guard | A previously populated, fact-backed answer is kept when a re-run fails to find it while its evidence is still on file; a reviewer-verified answer (verdict *correct*) is kept against any change. Every replacement is recorded in the Inspector. |
| Templates | New: FIN-3.3 Financial Resources, Equipment (one record per required item, matched to the equipment register), SD1, SD2 and the Code of Ethics. The declarations write answers into the sentence itself (`I, Joel Kanyi Kimani, of Post Office Box …`). Their statements need an explicit customer confirmation (SD1 from the debarment answer; new questions for SD2 and the Code of Ethics). |
| Fixes from job 2 (run 4) | FIN-3.2 rows beyond the required years are N/A; "N/A/none" for current contracts prints "None declared" on FIN-3.4; the JV/sub-contractor participation column says "Not applicable (prime contractor)" instead of repeating the contract value; CBQ listing, company type and maximum business value are proposed from the records; the addenda question no longer suggests the tender's generic clause; questions that only serve a conditional form (e.g. the tender-securing declaration) appear only when that form applies. |
| Scorecard | Job tab and register sheet: benchmark forms located, provenance coverage, unsupported declarations, silent conflicts, answers lost, resolution history coverage, proposals pending, customer effort, AI cost per prepared field, benchmark gates passed. |

**Upgrading from 2.3.x:** no data is lost. New columns (`answers.trace`, `tenders.criteria_status`) and the `criteria`
table are added at start-up. Open job 2 and click **↻ Re-run preparation**: the new templates are located, criteria
are read, proposals and resolution history are recorded. Your answers and edits are kept.


## 2.3.1 — fixes from the first 2.3 run (job 2)

| Finding | Fix |
|---|---|
| FIN-3.1 and FIN-3.2 mostly empty; one year's turnover (748m) shown under 2022 | Periods describing the same year under different names ("2023", "Year ended 31 December 2023", "FY2022/2023") are merged, and the period's closing year is used. Figures not in the Company Master are searched in the original statements, year by year, with the quote verified |
| Years 4–5 of FIN-3.2 shown as "missing" | The years required are also read from the tender's own text ("last three years … audited financial statements"); rows beyond them are N/A |
| Form Reasoner overrode template answers (marked CITD's statement and "state-owned" N/A, replaced FIN figures, rejected the representative's verified e-mail) | On template forms the reasoner may only fill gaps; it can't touch declarations, deterministic answers or quote-verified evidence |
| Directors: Joel 100%, Josephine blank | A percentage is calculated only from issued shares or a complete register; a partial register leaves the percentages for confirmation |
| Valid telephone numbers rejected ("… 086 \| … 838") | Several numbers in one field are accepted |
| SD1 "I, …" with the representative's name rejected | "I, …" asks for the declarant's name |

## 2.3 — the Template Library (Path A)

Upgrade as before: replace the code, keep `.env`, run `docker compose up --build`. Then either:
- open an existing job and click **↻ Re-run preparation**; templates are applied to the tender automatically, and your answers are kept; or
- re-analyse Kajiado as a new version; templates are applied at the end of analysis.

**The Form Master defines the structure, the Form Agent supplies the intelligence, the Examiner validates each answer, and the template produces the document.**

| Component | What 2.3 does |
|---|---|
| **Template Library** (`app/form_templates.py`) | Validated schemas for ELI-1.1, PER-1, PER-2, FIN-3.1, FIN-3.2, EXP-4.2(a), the Confidential Business Questionnaire, the Form of Tender and the Certificate of Independent Tender Determination. Each field has a precise binding (company attribute, tender particular, customer decision, calculation or signatory), and each alternative declaration is an explicit choice. |
| **Locator** (`app/template_engine.py`) | Finds each known form by its **content**: the heading at the top of the page plus content anchors on that page, searching the Tendering Forms section first. Discovery order and discovery codes don't matter. Discovered forms that overlap are **superseded**; a discovered form carrying the template's code at the wrong pages is marked **mislabelled**. This is what fixes the FIN-3.2/FIN-3.3 swap and the Form of Tender boundary. Wording in the tender's own copy that the template doesn't cover is recorded as a **variation** for Gate 1. |
| **Record binding** (`app/binding.py`) | Deterministic, no AI. Company attributes by alias. **Financial periods** as a matrix, latest year first, limited to the years the tender requires, with **working capital, net worth, KES equivalents and average annual turnover calculated** (e.g. Kajiado: (337.3m + 319.8m + 84.5m) ÷ 3 = 247,189,733.00). **Directors** as typed records with nationality, citizenship and **ownership % calculated** from shares held ÷ issued shares. **Project team** rows from the confirmed staff. **Similar projects** from a project-selection decision (largest contracts suggested). |
| **Explicit declarations** | Independent Tender Determination (a or b), state-owned (yes or no), eligibility/no conflict and not suspended (affirmed only if the customer said "no"), commissions ("none" becomes **None declared**), and disclosure cells ("No"). An option is ticked only from the customer's answer to that exact declaration. If the answer contradicts a statement, it shows as a conflict and blocks submission. |
| **Signatory particulars** | The name and title of the signing person wait for the representative and are then filled in. Only signature, stamp and signing date are reserved for execution. |
| **Acceptance gates** | New **Acceptance gates** tab: Gate 1 Schema, Gate 2 Answers (supported by the Accuracy tab's field verdicts) and Gate 3 Layout, for the seven benchmark forms, with pass or fail, a note and the reviewer. A form is accepted only when all three pass. |

Unfamiliar forms still go through Path B (AI transcription). Once a Path B form has passed all three gates, it can be added to the Template Library.


## 2.2.2 — fixes from job 3

- Extraction markers such as `=== DOCUMENT 4 PAGE 59 ===` are removed from transcriptions and from both documents.
- "Who is your proposed Key Staff?" now always becomes a named role. When the tender lists no roles, it is the Contractor's Representative, the first PER position in the PPRA standard forms.
- On CV forms (PER-2), "Procuring Entity" details mean the candidate's present employer, the bidder. The procuring entity's address and contact are no longer filled in there.
- Declarations answered "No" fill their detail tables with an explicit **None declared**, instead of an empty table counted as populated.
- The Form Reasoner may only select a declaration option when a customer decision explicitly covers it.
- The company's name is written in its most frequent official spelling (e.g. PAVICON (K) LIMITED, not "Pavicon (k) limited").

## 2.2.1 — fixes from the 2.2 re-run of job 2

Upgrade, then click **↻ Re-run preparation** on job 2 again. Answers and edits are kept.

| Finding | Fix |
|---|---|
| Signing dates (Date, Date signed, Date of this Tender submission) changed from "reserved for signature" to "missing" by the Form Reasoner | The reasoner can no longer touch signature or signing-date fields |
| Tender price fields cleared while the price question was still open | The reasoner can't set or clear a field that is awaiting a customer decision |
| The representative's telephone and e-mail filled with the company's | A selected person's attribute may only come from that person's own record or a document page about that person |
| CBQ directors table and an EXP-4.2(a) project table rejected whole for one bad cell | The Examiner now checks each cell, blanks only the bad one and keeps the rest; "Names of Director" columns and year-only or "ongoing" completion dates are accepted |
| "Who is your proposed Key Staff?" bundled 15 fields | General personnel fields attach to the tender's first required role. Role requirements split on ";" only, so qualifications are no longer read as roles |
| Questions still shown for lots, the tender-securing declaration and other lines that no longer apply | A question is withdrawn when nothing that still applies depends on it |
| The foreign-tenderer 40% local-content table asked of a Kenyan company | Marked N/A: applies only to foreign tenderers |
| "Brief description of the Works" asked as a question | Taken from the tender title |
| SD1 "I, ……" left blank | Filled with the authorised representative's name |
| Very wide tables (EXP-4.2(b)) squeezed into narrow columns | Tables with 10 or more columns are shown as one record sheet per row, or as a blank record if none |

## 2.2 — from the job 2 document review

Upgrade as before: replace the code, keep `.env`, run `docker compose up --build`. On job 2, click **↻ Re-run preparation**; your answers and edits are kept. New columns are added automatically.

The Forms Service now has four parts:

| Component | What it does |
|---|---|
| **Form Analyst** | Transcription, refinement, and **targeted re-transcription** when a form's content is headed by a different form or section (the "Equipment" form that held the foreign-tenderer table). Forms you have already worked on are never re-transcribed. |
| **Form Reasoner** | **Entity binding:** choosing a person picks a *person record*, and each field reads its own attribute from that record (e-mail, telephone, date of birth, address, nationality, qualifications, experience, job title). A missing attribute is flagged on its own and is never filled with the name. One **form-level review** per form (Level 3) checks the answers against the form's own wording: it chooses one of two alternative declarations, applies JV-only, sole-proprietor and year-limited lines, and clears values that don't answer the field. |
| **Form Examiner** | Deterministic checks that can reject any answer before it reaches a document: e-mail and telephone format, dates, percentages 0–100, years, amounts, "tender number **and** title", a person's name in a non-name field, table cells by column, and mutually exclusive statements answered the same way. Rejected answers show as `failed_validation`, with the reason, in the register. |
| **Form Renderer** | A **clean copy** for printing and signing: no codes, markers or reasons, N/A where a line doesn't apply, blank lines where you must write, company **letterhead** where the form requires it, landscape pages for wide tables, column widths fitted to content, and one record sheet per row for very wide tables. A separate **review copy** keeps every highlighted reason. |

Also in 2.2:

- Financial history is limited to the number of years the tender requires.
- JV member lines are N/A for a sole bidder and re-open if you switch to a JV.
- The "date of submission" is treated as the signing date, not the closing date.
- Tender security has moved to **Final review** (Stage C).
- **Validated accuracy:** download the register, mark each prepared answer *correct* or *incorrect* in the last column, and upload it on the **Accuracy** tab. Each form shows its accuracy and whether it passed; ★ marks the seven benchmark forms (ELI-1.1, PER-1, PER-2, FIN-3.1, EXP-4.2(a), CBQ, Form of Tender). A form passes only when every prepared answer has been reviewed and none is incorrect.

Cost note: the Form Reasoner adds one advanced-model call per active form, roughly 20 calls on Kajiado. Set `FORM_REASONER=off` to compare cost and quality.

Still not built: placing answers on the original PDF layout. Where the tender demands its exact layout, print the original and copy the answers from the clean copy.


## Upgrading from 2.0

Replace the code, keep your `.env`, then run `docker compose up --build`.

- New database columns are added automatically. Companies, facts and jobs are kept, so you don't need `down -v`.
- Tenders analysed with 2.0 keep their old form inventory. Open the tender and click **Re-analyse as a new version**, which reuses the same PDF. Then start a new job on that version.

## 2.1.1 — fixes from the second Kajiado run (job 2)

No re-analysis is needed. Update the code, run `docker compose up --build`, open job 2 and click **↻ Re-run preparation**. Your answers and edits are kept.

| Finding in job 2 | Fix |
|---|---|
| CBQ, SD1 and SD2 marked "if joint venture" / "if security declaration", so they were skipped | These conditions only stand if the form's own title names JV or securing declaration; otherwise the form is mandatory |
| The CBQ prepared twice under two names | Title-based de-duplication; forms with different numbered codes, such as FIN-3.1 and FIN-3.2, are never merged |
| The qualification checklist (pp 43–44) printed as a form | Active forms with nothing for the bidder to fill are excluded |
| A CV's date of birth, address and e-mail filled with the person's name | Name fields get the name, position fields get the role, other person fields come from the person's facts or a CV search |
| "Date:" in ELI-1.1 asked of the Tender Master | Signing dates (including labels with hidden characters) go with the signature |
| Sole-proprietor and partnership parts of the CBQ asked of a limited company | Section context is read from the form; parts that don't apply are marked not applicable |
| "Name of tenderer" flagged as conflicting (LIMITED / LTD / "PA VICON") | Spelling variants of one name are treated as one fact |
| Foreign-currency, lot-price, page-number and "alternative" fields left open | Marked not applicable, each with a reason |
| Words fields waiting for the price | Written in words from the confirmed price |
| Telephone, fax and contact fields routed to the Tender Master | Re-routed to company evidence; "ITT No. and title" combines reference and title |
| Conflict-of-interest detail tables left open after "No" | Recorded as "None" |
| 45 separate FIN-3.1 blocking items | Grouped per form, with the document to upload (e.g. audited statements for the years required) |

## What 2.1 changes (from the first Kajiado run)

| Acceptance criterion | How 2.1 meets it |
|---|---|
| Only applicable bidder forms enter preparation | Each page is mapped to a section first: instructions, data sheet, qualification, forms, BoQ, specifications, conditions, contract forms. Forms are only looked for in form-bearing sections. Every form is classified by responsible party, procurement stage, response method and applicability, and only *active* forms are transcribed and prepared. |
| No procuring-entity forms; no post-award questions | Deterministic rules on top of the model: notifications, letters of award and requests for review are **excluded**. Contract agreements and performance, advance-payment and retention securities are **deferred** and kept for AutoBonds. Question validation also blocks guarantor/surety, BoQ-item and "for procuring entity use" fields. |
| No duplicate forms; references are not forms | Checklist and instruction mentions are kept as **references**. Copies of the same form family are de-duplicated: the one in the Tendering Forms section is kept, and the others are marked **duplicate** with a pointer to it. |
| No BoQ cells as form questions | The BoQ section is never searched for forms; BoQ goes to the QS service. Tender requirements, such as equipment, are only read from instruction, data-sheet and qualification sections, never from specifications. |
| All company facts tried before asking | Answers are looked for in this order: Company Master, then a search of the original company documents (with a verified quote), then calculation. Fields the model mislabels as decisions but which are really company data (financials, addresses, registration, directors, experience) go back to evidence. Company name variants are matched as one entity. |
| Customer asked only for genuine decisions | Identical wording across forms becomes one question. Signing-date components go with the signature. Missing company data is a blocking item to fix with evidence, not a question. |
| Every excluded form has a reason | The tender page groups forms as Active / Routed / Deferred / Duplicate / Reference / Excluded, each with a reason. |
| Certificates and guarantee templates handled properly | Routed to **evidence** (attach) or the **guarantee provider** (AutoBonds), and listed on the job page as "Handled outside the forms". |

New supporting features:

- Amounts are written in words automatically from the approved price.
- When you upload new company evidence, a job can switch to the newer Company Master and re-check only the missing fields.


The ONE STUDIO 4.4 blueprint (Phase 1), as a standalone service. It runs on its own port (8096) and its own database, so it doesn't touch Studio (3100), QS (8091) or Forms Lab 1 (8095).

**Flow:** register a company once → analyse a tender once → *Prepare my tender*
→ **Stage A** (mandate, bidder structure, lots, eligibility, site visit)
→ **initial preparation** (every in-scope applicable field resolved)
→ **Stage B** (structured, de-duplicated questions with evidence-based suggestions)
→ **follow-up pass** (only dependent fields re-run)
→ **Stage C** (register, approvals, blocking items, DOCX/XLSX exports).

---

## 1. Run it on your Mac

Prerequisites: [Docker Desktop](https://www.docker.com/products/docker-desktop/) running, plus `git`.

```bash
cd ~/Projects                      # wherever you keep code
unzip ~/Downloads/forms-lab-2.zip
cd forms-lab-2
cp .env.example .env
open -e .env                       # paste your OPENAI_API_KEY; check the model names and prices
docker compose up --build
```

Open **http://localhost:8096**.

- Stop it: `Ctrl+C`, then `docker compose down`. Your data is kept in Docker volumes.
- Start again: `docker compose up`.
- Wipe all data: `docker compose down -v`.
- Watch the worker log: `docker compose logs -f worker`.

To try it without an API key, set `LLM_PROVIDER=mock` in `.env`. The mock follows the simple formats in `tests/fixtures`. It exercises the workflow; it does not read real tenders.

## 2. Put it on GitHub

Create an empty **private** repo on github.com named `forms-lab-2`, with no README. Then:

```bash
cd forms-lab-2
git init -b main
git add .
git commit -m "Forms Lab 2.0: form intelligence, customer intent and dynamic preparation"
git remote add origin https://github.com/Samoalt/forms-lab-2.git
git push -u origin main
```

`.env` is in `.gitignore`, so your API key is never committed.

## 3. Run the tests

```bash
docker compose run --rm -e LLM_PROVIDER=mock -e DATABASE_URL=sqlite:////tmp/test.db app pytest -q
```

Ten tests: the generic path (`test_pipeline.py`) and the template path on an SBD-style tender (`test_templates.py`). The generic end-to-end test covers:

- company extraction, with every fact quote-verified (and a separate test that a fabricated fact is rejected)
- verbatim form transcription: declaration wording, fixed table rows and blank-cell slots
- tender analysis and the Form Master
- Stage A
- automatic population with provenance
- JV forms excluded for a sole bidder
- calculated validity expiry
- Stage B questions (no suggestions for declarations; matched personnel; equipment shortfalls)
- the follow-up pass
- signatory capacity taken from the confirmed representative
- customer edits surviving re-runs
- switching to a JV, which raises a targeted new question
- separate completeness and eligibility measures
- exports: the Word draft keeps the verbatim declaration and fills table cells
- the budget hard stop

## 4. Kajiado / PAVICON acceptance run

1. **Companies → Add**, then upload the PAVICON evidence: profile, CR12, certificates, CVs, financials, equipment list. Check the facts and click *verify* on the key ones.
2. **Tenders → Add**, then upload the Kajiado tender and any addenda. Click **Analyse tender**.
3. Review the **Form Master**: are all forms found, with correct page ranges, fields and answer sources? This is the discovery-recall check.
4. **Prepare my tender**, then answer Stage A and Stage B.
5. Download **Register (XLSX)**. Mark each row correct or incorrect against a human-reviewed answer key. Measure accuracy separately for `company`/`tender` fields (retrieval) and `decision` fields.
6. Record the cost from **Usage and tasks**. That gives the per-tender benchmark the spending limits should be set from.

## 5. How it maps to the blueprint

| Blueprint concept | Where |
|---|---|
| Company Master, fact contract, conflicts preserved, versioned snapshots | `models.CompanyFact`, `extraction.ingest_company`, `preparation.snapshot_facts` |
| Tender Master | `models.TenderFact`, `extraction.ingest_tender` |
| Form Master: verbatim transcription (text, fields, fixed and repeating tables), answer-source classification per field and per blank table cell | `models.Form.blocks`, `models.Field.cell`, `extraction.FIELDS_SYSTEM`, `extraction._store_transcription` |
| Facts only kept if their quote appears verbatim on the cited page | `extraction.verify_excerpt` (company and tender facts) |
| Draft forms rebuilt from the transcription, answers in their slots | `exports._render_blocks` |
| Preparation mandate, Stage A/B/C | `models.Job`, `preparation.generate_stage_a`, `templates/job.html` |
| Question contract and Question Engine | `models.Question`, `catalogue.DECISIONS`, `preparation.generate_questions` |
| Tender Response Master, promotion to profile | `models.Response`, `preparation.submit_responses/_promote` |
| Decisions drive actions, dependency mapping | `models.QuestionDependency`, `preparation.prepare_followup` |
| No fabrication (answers must cite facts) | `preparation._resolve_company_fields` rejects uncited answers |
| Reasoning hierarchy (L0 to L3) | keyword filters → retrieval → light model → advanced model (`llm.call(level=…)`) |
| Per-job spending limit, warning and hard stop | `llm.check_budget`, `llm.job_level_cap`, `Usage` |
| Durable workflow manager | `models.Task`, `worker.py` (SKIP LOCKED claiming, retries, stale-task recovery) |
| Readiness: completeness vs eligibility | `preparation.readiness` |
| Field coverage register | `models.Answer`, `exports.register_xlsx` |
| JSON API for Studio integration | `GET /api/jobs/{id}` |

## 6. Known limits (honest status)

- **Not yet run against the live OpenAI API or real Kajiado documents.** Prompts and the form-page filter will need tuning on the first real run.
- **Scanned pages** are transcribed with the light model (vision), page by page, and the cost is recorded. Check the transcription quality on certificates.
- **Rendering** rebuilds each form in Word from its verbatim transcription, with answers placed in their slots and unresolved items highlighted. Filling the original PDF layout is not built yet.
- **Quote verification** drops any fact whose excerpt isn't found on the cited page. If a scan's transcription is poor, genuine facts can be dropped too; the ingest task reports `rejected_unverified` so you can spot it.
- **Out of scope here:** BoQ pricing (QS service), technical narratives (Technical Agent) and the live AutoBonds transfer. Those fields show `out_of_scope` with a reason.
- **Re-analysing a tender** that already has jobs is blocked. Create a new tender instead; this protects job snapshots.
- **No login or multi-tenant isolation yet.** It's built for local use only; don't expose it to the internet.

## 7. Merge note

This build merges the "first acceptance build" update to the original Forms Lab (port 8095) into Forms Lab 2.0. From that update it adopts:

- word-for-word form transcription and rendering
- quote verification for every extracted fact
- cell-level table slots

It keeps 4.4's architecture: reusable masters, mandate and stages, consolidated questions, the durable worker and spending limits. Run one Forms Lab: this one, on port 8096.
