# ONE STUDIO 2.0: Product Convergence, record of the first engineering tranche

Branch: `convergence/one-studio-2.0`, created from `integration/draft-factory` (`68334aa` plus `356951a` and `ff4f23f`). It includes ChatGPT's `engineering/independent-assurance` up to `90fd20d`. `main` and every engineering branch are unchanged. It is not merged. Independent review and product-owner acceptance come first.

This record states what was established, what changed, what was measured, and what is still open. It is not an acceptance claim. The generated tender document remains the acceptance artifact. The real PAVICON drafts must be regenerated on the product owner's install (instructions at the end).

## 1. What the actual 174-page PAVICON draft showed (current implementation, established first)

The draft pack (`draft_1.zip`) was read in full: volume, manifest, production manifest, rendered audit and examiner. ChatGPT's bridge was also run on it. These are the root causes behind the visible defects; most are not "missing features".

| Visible defect | Root cause in the current implementation |
|---|---|
| No PER-1, no EQU (0/8), no CON-2; 22 Studio gaps | The live job still held the forms as discovered under 1.8 (`FORMFIN-3.1`, `FORMELI-1.1`…). The validated templates (PER-1, EQU, CON-2, FIN-3.x …) only applied at tender analysis or during an AI "Refresh intelligence". Regenerate with "re-apply form rules" (1.11) ran the instances and bindings, but never the templates or the form register. |
| FIN-3.1 still printed contradictory legacy figures | I01 binds the canonical financial matrix through template field hints (`fin:metric@year`). The un-templated FIN-3.1 had none. Same root cause as above. |
| `PER-2#structural_engineer`, `tenderers_eligibility_confidential_business_questi`, `entity:19`, `req:aa28…` printed in the contents and technical proposal | Titles used Studio's form codes. Technical prose (AI-written) used Studio's record identifiers, and nothing cleaned them before rendering. |
| MR04 "no CR12" while a CR12 sat on page 13 | The CR12 (a Business Registration Service letter, dated 6 Nov 2025) opens with an address block, so its type was never recognised. It was placed as part of the incorporation certificate. Its date was never read. |
| Grand summary 88.19 M, provisional | Pricing run 5 predates the structural engine (no reconciliation). It cannot be approved, but nothing told the QS why. |
| 160+ findings, customer and Studio defects mixed | No consolidation by responsible party. |
| No record of which code built the draft | The package carried no build commit or upstream revisions. |

## 2. What this tranche changed (commits on the branch)

| WS | Commit | Change |
|---|---|---|
| 1/8 | `ff4f23f` | Regenerate draft is permanent and needs no AI or approval; earlier revisions are kept. Each revision records its compile time, build, and the preparation, QS, technical and commitments revisions. Outdated drafts are flagged. Revision numbers match across screens. |
| 3 | `e4bf993` | **Deterministic refresh.** "Re-apply form rules (no AI)" now applies the validated templates, the form register, the instances and every binding, and carries customer edits to the template form. Legacy Nyamache forms give PER-1, 8 EQU, CON-2 and 11 PER-2. Tested with the AI disabled. |
| 5/6 | `5c8114a` | Internal identifiers never reach the tender: form titles use the tender's codes, and technical documents name people and requirements. The rendered audit flags any leak on a Studio page. |
| 8 | `4117c82` | The exact source commit is built into the image. It is recorded with the Company Master, tender, preparation, QS, technical and commitment revisions in every package (`review/provenance.json`) and in `/api/version`. A draft built by other code is flagged outdated. |
| 7 | `38a97a2`, `e4b9cbd` | ChatGPT's independent assurance (A01–A10, its own package) runs read-only on every package, with the original evidence bytes. Its report travels in the pack. It never gates or certifies. |
| 7/4 | `2d32318` | **Quality report per revision**, plus a **Quality & actions** tab: the six measures kept separate, and open items grouped into actions by who resolves them. Studio defects are never contractor tasks. The Pricing page explains a BoQ priced by the earlier engine and how to re-price it. |
| 2 | `deef3e0` | The CR12 is recognised inside the profile and dated "as at" its registry date, so MR04 reads "out of date" (6 Nov 2025 is more than six months before the 23 Nov 2026 opening), not "missing". Directors, secretaries, shareholders with their shares, the company number and the issued shares are read deterministically into the Company Master, with page and line. |
| 2/7 | `c7ec34e` | Company-level fields, facts and answers are exported read-only to the independent discovery check (A04). "Held but not used" becomes a Studio action; conflicting records become a contractor choice. |
| 3 | `994de29` | A tender's own personnel and equipment forms (KP-1, a CV form, an Equipment schedule) answer those requirements when the tender has no PPRA family. No family is invented, and no false gap is raised (Kajiado: 14 → 7). |

## 3. Measured (executed 30 Nov 2026 in the engineering workspace)

- **Application suite:** SQLite 157 passed and 1 skipped; PostgreSQL 16 157 passed and 1 skipped.
- **QS service suite:** 61 passed.
- **Independent assurance:** 57/57 passed.
- **Migration:** a 1.11.0 PostgreSQL database with data, initialised by this branch, keeps its data. There are no schema changes in this tranche; new facts are rows.
- **Test types:** all results are deterministic or use a mocked LLM. No AI-powered run was made here, and none is claimed.

**Benchmarks** (`scripts/benchmark_1_11.py`, drafts in `samples/2.0/`):

| Measure | Nyamache: real tender text, 1.8.3 baseline forms, deterministic refresh, empty company | Kajiado: fixture company |
|---|---|---|
| Requirement discovery | 42 (16 mandatory, 26 qualification) | 10 |
| Production planning | 42/42; 103 outputs | 10/10; 48 outputs |
| Document production | 34 produced; **Studio gaps 9, none of them forms** (was 22 PER-1/EQU/CON-2 in the PAVICON draft). The 9 are technical and QS outputs, absent because the benchmark has no priced BoQ or technical proposal | 12 produced; Studio gaps 7: second and third CV copies of the non-template CV form, plus QS and technical outputs |
| Information utilisation | 9/481 fields (empty benchmark company) | 60/88 |
| Rendered verification | 34 text-verified outputs; 0 assembly findings | 12; 0 |
| Submission readiness | Not ready (customer evidence and decisions) | Not ready |

`samples/2.0/nyamache-per1-equ-con2-fin31-after.png` shows the PER-1 (all 11 roles), EQU, CON-2 and FIN-3.1 pages that the PAVICON draft lacked.

## 4. Defect register, PAVICON Nyamache (before → status)

| # | Defect | Status | Owner |
|---|---|---|---|
| D1 | PER-1 missing | Fixed in code; appears after a Regenerate with "re-apply form rules" | Studio (done); product owner to regenerate |
| D2 | EQU 0/8 | Fixed in code (same) | same |
| D3 | CON-2 missing | Fixed in code (same) | same |
| D4 | FIN-3.1 contradictory figures | Fix path in code (template binding of the canonical matrix). **Must be checked on the regenerated PAVICON draft.** | Claude to verify on the PDF |
| D5 | Internal identifiers in contents and technical proposal | Fixed; the audit flags any leak | Studio |
| D6 | CR12 reported missing; shareholding unused | Recognised and read; shareholding facts added on refresh. The CR12 itself is out of date | **Contractor: obtain a CR12 dated within six months of opening** |
| D7 | Tax compliance certificate expired 11 Sep 2026 | Correctly reported | Contractor |
| D8 | Pricing run 5 is a legacy engine run | Flagged on the Pricing page | **QS: press Price BoQ again** (QS decisions are reused). Then Claude qualifies the structural run on the real BoQ |
| D9 | Technical proposal: organisation lists secretaries and directors as project personnel; 9 technical requirements not addressed | **Open.** Needs the technical generation to use the selected key personnel and the criterion-by-criterion assessment (WS5) | Claude |
| D10 | Mechanical summary page-label lines (13) | Open, QS decision (candidates listed) | QS |
| D11 | Form of Tender validity blank while the glance shows 120 days | Expected to fill via the validated Form of Tender template. **Check on the regenerated draft** | Claude to verify |
| D12 | Personnel names and evidence for 11 roles | Customer dependency (now one grouped action) | Contractor |

## 5. Cross-audit notes for ChatGPT (independent assurance)

- **Run on the real PAVICON pack:** 22 blocking findings (the same 22 Studio gaps) and 1,040 review items. Assembly is consistent with Studio's own audit. The `outside_volume` handling (earlier X1) is fixed on their side.
- **A04 utilisation on Kajiado:** 15 of 21 company-level fields are `unsupported_attribute`. The closed alias dictionary lacks Studio hints such as `company.country_of_registration`, `company.year_of_incorporation`, `company.email` and `company.telephone`. Recommendation: extend the aliases, or accept Studio's `company.*` hint names as canonical.
- **Adapter limitation:** the export covers company-level fields only. Person, equipment, project and financial scoping (entity, period, currency, scale, basis) is not exported yet. This is stated in every report.
- **Not integrated yet:** the A05 document families (only appropriate as supplementary documents), the A10 laboratory runner against isolated workspaces (WS8), and field-region expectations (A03).

## 6. Still open in the programme (this tranche did not do these)

- **WS1:** a single enforced production contract. Each artifact now declares its revisions in provenance, but approvals are not yet invalidated per dependency.
- **WS3:** instances of non-template per-person forms (Kajiado CV-2); project and JV instances; qualification-package documents (project sheets, equipment records).
- **WS4:** qualification of the structural QS engine on the real Nyamache BoQ. This requires the re-pricing on the product owner's install. Also the Market Agent and Price Library in QS review.
- **WS5:** technical generation from selected personnel and evaluation criteria, and an indicative criterion scorecard (D9).
- **WS6:** inline editing bound to records, stamps and signatures, and selective regeneration.
- **WS8:** the eleven synthetic scenarios through isolated workspaces, positive and negative execution tests, addenda, scanned evidence, and AI-powered runs.

## 7. Installing this branch (migration-safe) and rolling back

Run each command one at a time in the project folder (`~/Documents/GitHub/one-studio`):

1. Back up the database first:
   `docker compose exec -T db pg_dump -U studio studio > backup-before-2.0-convergence.sql`
2. Check the backup is not empty (the size should be more than 0):
   `ls -lh backup-before-2.0-convergence.sql`
3. Fetch the new branch:
   `git fetch origin`
4. Switch to it:
   `git checkout convergence/one-studio-2.0`
5. Rebuild and restart:
   `docker compose up -d --build`
6. Check the version. It should show `"commit"` starting `994de29` or later:
   `curl -s localhost:3200/api/version`

Then in Studio:

1. **Pricing:** press **Price BoQ** with the same rate book and document. Your QS decisions are reused.
2. **Submission Studio:** tick **Re-apply form rules first (no AI)**, then press **Regenerate draft**.
3. Open **Quality & actions** and download the draft. Send the PDF and the draft pack for audit.

To roll back:

1. `git checkout integration/draft-factory`
2. `docker compose up -d --build`
3. If needed, restore the backup: `docker compose exec -T db psql -U studio studio < backup-before-2.0-convergence.sql`

The deterministic refresh changes the job's forms: the validated templates replace the legacy forms. The legacy forms are kept with status `duplicate`, not deleted, and customer edits move to the template form. Restore from the backup if you need the exact earlier state.


## 8. Tranche 2 (after ChatGPT's review of the 61-page benchmark and the original 174-page package)

| Finding / workstream | Change (universal, not Nyamache-specific) | Commit |
|---|---|---|
| 1. EXP-4.1 "field register unavailable" | Validated EXP-4.1 template. A prescribed form Studio has not transcribed is placed as the tender prints it (its own pages, or its text), never as a stub; transcribing it is a Studio action | `1b8bda7` |
| 2. PER-2 position blank | A personnel form's position is the role it is for (instance label, or the first role for the tender's own copy), cited to the tender | `1b8bda7` |
| 3. Tender identifiers inconsistent | Every tender-identifier field is filled from the Tender Master, else the tender record (`tender:<id>`) | `1b8bda7` |
| 4. Personnel index → PER-1 only | The compliance index cites the most specific page (the role's PER-2); the shared PER-1 stays in the evidence text | `1b8bda7` |
| 5. Letter cites an absent BoQ | The covering letter states only what the volume holds (BoQ, security enclosed or to accompany) | `1b8bda7` |
| 6. Security template, no register | The bank's tender-security format is an external issuer document (`routed`), never a bidder form; the security placeholder carries it | `1b8bda7` |
| 968 small-text / 30 overlap signals | Independent visual signals are grouped into one action per document family and signal, counted by page. Print on original evidence is recorded, not an action | `1b8bda7` |
| B01–B05 (`f100ac3`, 87 tests pass) | Merged. The priced-workbook examiner (B05), financial examiner (B01, from the financial matrix), document standards (B04, on Studio-generated parts only) and operational metrics (B04, from real task timings and the usage ledger; AI spend only where recorded) run as independent stages on every package | `1b8bda7`, `d617b89` |
| Verified critical defects | An approved priced workbook whose total or line amounts do not recompute withholds the execution copy (never the draft) and becomes a blocking QS action | `d617b89` |
| WS5 canonical personnel binding | The project organisation document is the canonical team: one row per position the tender requires, with the person named for it or "to be named". The AI narrative no longer decides who is on the team | `652a62f` |
| WS6 selective regeneration | Unchanged documents reuse their rendering (keyed by content); only changed ones are rendered, and each part records which | `8b0d623` |
| WS8 eleven synthetic tenders | `scripts/lab_runner.py`: isolated database and storage, one organisation per scenario, the application's own upload and analysis routes, setup actions only from `upload.json`. Judged by the A06 oracle after the draft exists | `426b719` |

**Suites after tranche 2 (executed here):** application suite SQLite 160 passed and 1 skipped; PostgreSQL 160 passed and 1 skipped; QS service 61 passed; independent assurance 87 passed.

**Laboratory, mocked mode, executed here** (`samples/2.0/lab-report-mocked.json`): **0/11 pass.**
- **Passing everywhere:** isolation, draft availability, applicability (evaluator and post-award forms never rendered) and execution withholding.
- **Failing everywhere:** production and fields. The AI test doubles read only Studio's own fixture syntax, so form and requirement discovery from plain tender prose is absent. This is a floor, not a product measure.
- **Product measure:** the live run, which needs the API key. Run it on the product owner's machine; it writes only under the output folder:
  `docker compose exec app python scripts/lab_runner.py /data/lab-run --mode live`

**Benchmarks after tranche 2:**
- **Nyamache:** 60 pages; utilisation 37/455 (was 9); Studio gaps 9, all QS or technical, none forms.
- **Kajiado:** Studio gaps 7.

**Existing, verified, not rebuilt:**
- **Signatures and stamps** (Build 6, `app/execution.py`): company assets, signatories with authority, authorisation bound to the fingerprint, and lapse on change.
- **Execution tests:** positive end-to-end and negative (changed price).

**Still open:**
- **WS3:** JV member forms (ELI-1.2 per member). Instances of a tender's own per-person forms (non-template CV forms).
- **WS4:** structural QS qualification on the real Nyamache BoQ. This needs the re-pricing on the product owner's install; the B05 examiner then checks it independently.
- **WS6:** inline editing of document text bound to records, beyond field answers.
- **WS8:** the live-AI laboratory run, and scanned-evidence OCR.

### Notes for ChatGPT (B01–B05 integration)

- **B05 `workbook_adapter`:** it returns `not_run` when the pack has no priced workbook (both benchmarks), so a missing workbook is never a pass. Its `reported_approved` is read from `review/commercial-reconciliation.json`.
- **B01 `examiner.financial`:** it receives `None` for figures the matrix withholds (conflicting or scale unclear). It then reports `balance_missing` rather than arithmetic on withheld values. This is the intended behaviour; please confirm.
- **B04 `standards.qualify`:** it is given only the Studio-generated artifact keys. Evidence, security and placeholders are never subjected to design rules.
- **B04 operations:** every event is `deterministic` unless the job's task has usage-ledger rows (then `live_ai` with the recorded USD). Mocked runs are not recorded as tasks with usage, so they appear as deterministic. Please advise whether the runner should tag `mocked_ai` explicitly.
- **A04:** still 15 `unsupported_attribute` on Kajiado company fields; the alias recommendation in section 5 stands.


## 9. Laboratory qualification corrections (product owner's review of `78757af`)

These corrections stay within the existing runner and the frozen 2.0 scope.

| Review point | Correction |
|---|---|
| Rendered judged from titles and ranges | An artifact is `rendered` only when all of its pages exist in the actual volume and carry its own content: a distinctive title word in the page body (running header and footer excluded), or an image for a scanned original. Placeholders are detected from the source and from the "to be inserted" text on the page. |
| Only `company.legal_name`, found anywhere | Every oracle field key is looked up in Studio's own field bindings (company, person-in-role, equipment item, financial metric and year, tender fields). A field is `verified` only when Studio's answer is printed **inside that form's pages**; the form and page are recorded. |
| Withheld values not verified | A withheld value is `blank_verified` only when Studio's answer is empty, the form is placed, and no candidate value from the company's records is printed on that form's pages. Any printed candidates are listed. |
| `bidder_structure` always sole | The setup is read from `upload.json` actions: the JV structure and partner, the people and roles (case-insensitive), the company whose draft is inspected, and addendum sequencing (prepare first, then upload and re-read). The setup taken is saved per case. |
| Role mapping by first word | Observed keys use the full role or item (`per_2:structural_engineer`). An oracle key such as `per_2:engineer` matches only when exactly one observed key of that kind contains its words; ambiguity matches nothing and is recorded. |
| Output folder reuse | A folder that already holds a laboratory database is refused. |
| Packages not retained | Each case keeps `cases/<id>/draft.zip`, `observation.json`, `provenance.json`, `setup.json` and `oracle-result.json` (or `error.txt`). |
| Isolation inferred | `app.assurance_adapter.cross_company_check` checks explicitly that every placed original is the bidding company's own document, every cited fact is the company's own, and no other company's name is printed (a declared JV partner excepted). It is tested with a leak, which it catches, and reported per case. |
| Mode | `--mode mocked\|live` is required. Live refuses to start without `OPENAI_API_KEY` and forces the real provider, so it never inherits a mock. The run asserts that the provider matches the mode and that the database is the laboratory's own. |
| Mocked AI labelled deterministic | Operational events with mock usage are `mocked_ai`, with no cost. Ingestion tasks of the job's company and tender are included. |
| B05 absent workbook | `not_run` stays. When the tender requires a priced BoQ, it is recorded as a blocking production gap: an independent finding and a QS action. |
| A04 aliases | The canonical company attributes Studio uses are added to the independent alias dictionary (country of registration, year of incorporation, e-mail, telephone, fax, contact, city, building, floor, trade licence, registering body, nature of business, capital, company type, website). |

**Studio defects the corrected runner exposed (fixed):**
- **Silent fields:** in the deterministic recompile, a company field the records could not answer got no answer row at all. It now gets an explicit reason.
- **Legal name aliases:** `legal_name` did not read `registered_name` or `company_name` facts. It does now.

**Mocked run with the corrected runner (executed here):** 0/11 pass; isolation 11/11.
- **Construction:** `company.legal_name` is now verified inside FIN-3.1 (page 6).
- **Outputs:** `samples/2.0/lab-report-mocked.json`, plus the construction case files in `samples/2.0/lab-mocked-construction/`.
- **Status:** a floor, not a product measure.

**Live qualification, to be run on the product owner's install (it needs the API key; it never touches customer data):**
1. Run one live construction scenario:
   `docker compose exec app python scripts/lab_runner.py /data/lab-live-construction --mode live --case construction`
2. Copy `cases/construction/` (`draft.zip`, `observation.json`, `oracle-result.json`) for independent verification of the observation against the actual PDF.
3. After that check, run the full suite:
   `docker compose exec app python scripts/lab_runner.py /data/lab-live-all --mode live`

**Suites:** application SQLite 163 passed and 1 skipped; PostgreSQL 163 passed and 1 skipped; QS 61 passed; independent assurance 87 passed.

## 10. P0: XML-forbidden characters in a Word rendering (first live construction run, `c614081`)

- **Defect:** `exports.Renderer.heading` → `add_heading` raised "All strings must be XML compatible" on text read from the tender (a control character), and the whole composition failed.
- **Fix:** `app/xml_safe.py`, installed when the `app` package loads, sits at the one point where python-docx turns a string into run content. Headings, paragraphs, runs, table cells, headers and footers, field answers, technical narratives and specialist documents all pass through it.
  - A form feed or vertical tab becomes a line break.
  - NUL, other C0 control characters, U+FFFE/U+FFFF and unpaired surrogates are dropped.
  - All valid Unicode, tabs, line breaks and mathematical symbols are kept.
  - Stored facts, answers and original evidence are never changed; only the rendered text is.
- **Regression tests (`tests/test_zxml_safe.py`):** the cleaning rule; every python-docx text path; Studio's renderers (form heading, canonical organisation, identifier cleaning); and an end-to-end composition whose form title and customer answer carry forbidden characters. The draft is produced and the stored answer is unchanged.
- **Resuming:** `scripts/lab_runner.py OUT --mode live --resume [--case X]` re-composes a case from its existing laboratory database. It makes no upload, no analysis and no AI call; it re-applies the setup responses (idempotently), then runs the deterministic refresh, the composition and the observation. The report is written to `lab-report-resumed.json`, and the case files carry `"resumed": true`.
- **Suites:** SQLite 167 passed and 1 skipped; PostgreSQL 167 passed and 1 skipped.

## 11. Live construction audit (61e16a9) – production fixes and L09–L11 integration

**Cross-review of `engineering/convergence-qualification-fixes` (472cf6e).** The branch is integrated with two adaptations:
- `stage()` now returns `{'state':'not_run','reason':…}` for a stage that did not run. The quality report and the required-workbook check read both shapes (`commercial_not_run`), so a missing workbook is still a blocking production gap, not a silent pass.
- `lab_runner._own_content` delegates to `qualification_fixes.own_content`. Note: its patterns include role words from the synthetic corpus (e.g. architect / structural engineer). They are acceptable for an observer, but must never move into the product.

**Root causes and fixes (universal; no case-specific code):**

| # | Defect | Root cause | Fix |
|---|---|---|---|
| 2 | One PER-2 | Instances compiled only from validated templates; live forms were AI-discovered | A tender's own active form whose fields carry the family key is used as the instance parent |
| 3 | Name printed as position and qualification | Person decisions recorded as text questions went through the "simple" resolver | Person resolution by decision key: position gets the role, name gets the person, attributes are never filled with the name |
| 4 | Generic EQU | Same as 2, plus no label binding | Equipment-type fields on an instance get the instance label |
| 6 | Conflicting security printed as settled | Amount fact used even with an open clarification | An open security-amount clarification clears the amount; the glance, placeholder and letter say "not settled" |
| 7 | Letter claims guarantee is enclosed | Unconditional wording | Letter claims a security only when one is enclosed |
| 8 | No methodology, programme or priced BoQ | **The laboratory never initiated the workflows**; engine performance was not tested | Lab now initiates technical generation and records the outcome; pricing is recorded as not initiated (no rate book in the corpus, A10) |

**Examiner corrections:** artifact recognition is content-aware (L09), the security conflict is recognised from the clarification finding (L10), and summaries are recalculated (L11). The field record now keeps presence (`printed`/`absent`) separate from semantic accuracy (`consistent`/`suspect`/`unknown`).

**Not fixed – needs the live database, possibly renewed AI analysis:** Defect 1 (two mandatory requirements; forms not linked to requirements) and defect 5 (financial accounts absent). With no AI, the requirement reader finds nothing in the synthetic prose, so the live result depends on what the AI extracted. These are diagnosed from the existing `lab.db` first. Only if the extracted criteria themselves are wrong is a new paid analysis needed; that will be stated before it is run.

**Regression tests (`tests/test_zlab_live_defects.py`):** AI-shaped PER-2 and EQU forms with text-type person decisions (two PER-2s, correct position, name and qualification, EQU type) and a tender with conflicting security amounts (no settled amount, no enclosure claim, conflict recognised by the observer).

**Suites:** SQLite 169 passed and 1 skipped; PostgreSQL 169 passed and 1 skipped on two fresh databases (one earlier run had a single failure that did not recur and is being watched); QS 61 passed; independent assurance 93 OK.

## 12. Second live construction audit (638a1f1) – requirement register, evidence classification, observer

Every fix below was reproduced and verified against the audited `lab.db` itself, resumed with no AI. The usage ledger is unchanged: 10 calls, USD 0.041372.

| # | Audit finding | Root cause | Fix (universal) |
|---|---|---|---|
| 1 | Zero criteria; only 2 requirements reported | The laboratory never completed Stage A (its `price_boq` question was unanswered), so preparation – which turns Tender Master facts into criteria – never ran. `deterministic_refresh` did not include that step. | `deterministic_refresh` now runs `merge_master_criteria` (no AI). Tender Master criteria are read again with the current rules. Response instructions ("submit PER-1 and a separate PER-2") are no longer taken as qualifications, and a bare year count becomes "Audited financial statements for N years". |
| 1 | Methodology, programme and BoQ requirements missing | No reader for them | `requirements.deliverables` reads them from the instruction that asks for them (the item must be the object of submit, provide, attach, furnish or enclose). Each becomes a register row routed to the Technical or Pricing studio, and is never a duplicate of an existing row. |
| 2 | EQU blank on the tender's own form | The AI classified its fields as decisions; equipment binding read only template hints | On an equipment instance form, a field whose wording asks for quantity, ownership, owner, make, model, capacity, year or location reads that item's equipment-register entry. |
| 3 | Construction turnover printed as revenue; FIN-3.2 blank | Extracted under the generic name `turnover` | `binding.fin_metric`: the label printed in the fact's own evidence decides the measure. "Construction turnover" counts as construction turnover only, never as total revenue. The regression guard withdraws an answer whose evidence now names another measure, and kept answers read from the Company Master are no longer fed back as new facts (this had created revenue facts in a second run). |
| 4 | accounts.pdf untyped, not attached | "Audited statements 2024" matched no type pattern and no year pattern; deterministic refresh never typed documents | The audited-accounts pattern and file-name hint are broadened, and the "statements YYYY" year is read. `deterministic_refresh` types the vault (`evidence.autofill`; confirmed types are never overwritten). |
| – | B. Example's CV was the Architect's page (found while verifying) | A person was matched by name tokens; "B. Example" reduced to "example", which also appears in the employer's name | A name with initials or a single word is matched as the whole name. |
| 5 | Architect PER-2 and BArch were false negatives | The observer relied on `instance_label` | The observer takes a personnel form's role from its instance label, else the position the form actually prints, else the role it is bound to. Form-code keys (PER-1, FIN-3.x, Form of Tender) are observed only on a rendered form, never on evidence whose title quotes a requirement. |

**Result of the resumed audited database (no AI):** 19/22.
- The only remaining failures are methodology, programme and BoQ production. Those workflows were not initiated (technical) or cannot be initiated (pricing: no rate book in the corpus, A10). This is not an engine result.
- The draft is now 26 pages and includes the audited statements, each person's own CV, and the populated EQU and FIN-3.2 (average KES 1,800,000). The compliance index now lists the three routed deliverables.
- FIN-3.1 2024 total assets stays withheld: the synthetic statement does not balance (1,000,000 ≠ 200,000 + 900,000).

**What a fresh live run would add:** the laboratory still does not answer `price_boq`, so it never starts the product's own preparation pass, including the AI page reading of qualification criteria. Making it do so is a lab change that triggers paid AI analysis. It is deliberately not made in this round, and it should be the next live run's decision.

**Regression tests** (`tests/test_zlab_live_defects.py`, built on the live database's own shape):
- requirements become the register;
- EQU binds on the tender's own form;
- documents are typed;
- deliverables are routed;
- construction turnover is classified correctly and not fed back as revenue on a second run;
- each CV is matched to its own person;
- audited statements are classified and their years read.

**Suites:**
- SQLite: 173 passed, 1 skipped.
- PostgreSQL: 173 passed, 1 skipped, on two fresh databases.
- QS: 61 passed.
- Independent assurance: 93 OK.

### Release register (open items carried to release)

| ID | Item | Status |
|---|---|---|
| R-01 | Intermittent PostgreSQL failure in an execution-assembly test (seen once at 638a1f1; not reproduced in 5 later fresh-database runs). Lead, unconfirmed: the server log shows `uq_evidence_unit_rev` duplicate-key errors from concurrent evidence-unit revisions. | Open – must be root-caused before release |
| R-02 | Laboratory Stage A completion (`price_boq`) and the AI criteria pass on fresh live runs | Open – needs a paid live run; decision pending |
| R-03 | Technical and pricing workflows not qualified (not initiated; no rate book) | Open – A10 fixtures outstanding |

## 13. BoQ, pricing and technical qualification (construction case)

The engines were run in their dependency order on the synthetic tender. Nothing was mocked or hard-coded: the bill below is read by the QS engine itself.

1. **Was the synthetic BoQ valid?** No. The A10 tender printed its bill as two text lines ("Excavation | m3 | 100 | Rate ____ | Amount ____"). It had no column header row, item references, ruled table or collection line. The QS engine reads a bill by its column header (ITEM / DESCRIPTION / UNIT / QTY / RATE / AMOUNT) and correctly found 0 lines. This is a fixture defect, not an engine defect. **Fix (A10 input fixture):** the construction bill is now a realistic page: Bill No. 1 Substructure, two elements, six measured items, a ruled table and "Carried to Collection". The engine reads all six with their units and quantities.
2. **Did the laboratory start BoQ extraction before technical generation?** Only implicitly: the Technical Agent's worker asks the QS engine for the structural bill. The lab now runs, and records, (a) structural extraction, (b) pricing and (c) technical generation, in that order. It also answers Stage A's "Who prices the BoQ?" ("Studio"). That starts the product's own preparation pass, which is paid AI in live mode.
3. **Is the bill persisted and shared?** Yes. The structural bill is cached by the document's hash (`storage/qs-structure`). It feeds Technical Studio when no priced run exists; once pricing completes, Technical uses the priced run's lines (same reader, same item ids). The priced run is stored as a `QsRun` (service id, total, coverage), and the draft's priced BoQ comes from that run.
4. **Can Technical generate from those work packages?** Yes in the mocked run: 2 work packages (one per element), methodology, method statements and a work programme rendered in the draft. The live measure needs a fresh live run.
5. **Does the synthetic rate book enable pricing?** The corpus had none (A10 outstanding). A fictional rate book is now supplied with the case, in the bidder's own wording. The QS engine priced 6 of 6 lines (5 matched, 1 "closest", flagged for the QS) for KES 921,200. Every amount equals quantity × the rate-book rate. Pricing is never approved, per the case's actions, so the draft marks it **PROVISIONAL**.

**Mocked fresh run** (QS engine real, AI test doubles): production rose from 2/10 to 5/10. Methodology, programme and BoQ now pass; every other category is unchanged. The resumed live database still scores 19/22, with no AI.

**Tests:**
- `services/qs-boq/tests/test_lab_fixture.py`: every printed item is read, and amounts are checked only against quantity × the book's rate, with no expected totals.
- The A10 test now also accepts a tabular rate book (hash-checked and marked synthetic).
- Suites: SQLite 173 passed, 1 skipped; PostgreSQL 173 passed, 1 skipped; QS 63 passed; independent assurance 93 OK.

**Note for the independent-assurance owner:** the bill and rate book were authored inside `laboratory.py` (A10). They are inputs only; the oracle is unchanged. Bill names carry the fixture disclaimer as their running header. Roads still has a one-line bill.

## 14. Fresh live benchmark (b295d9a): repeatability and technical coherence

**Examiner (ChatGPT, 836fb85).** Cross-reviewed and integrated by fast-forward, with no overlap with Studio code. The manifest keys it relies on (`technical-gantt`, `boq-grand-summary`, `form-N`) are the ones the Composer emits.

Re-observing the audited database with no AI and no production change gave **20/22**, as expected. Remaining: EQU and accounts.

Note on that re-observation: the priced run's QS job lives in the user's QS container. In this workspace, the same tender and rate book were priced again by the deterministic engine and served under that job id, purely as a local stand-in.

**Root causes and fixes:**
- **Fresh extraction returned 8 facts and no criteria.** The AI read no personnel, equipment or financial requirement facts, and the criteria pass only looks at pages segmented as qualification or data sheet, but page 1 was segmented as front matter.
  - **Fix:** `requirements.stated_requirements` reads roles, equipment items with quantities, and financial years from the tender's own requirement sentences. `merge_master_criteria` adds any of these that the facts lack, recorded as `source=tender_document` with a verbatim excerpt. It runs in every preparation and in the deterministic refresh.
  - Effect: criteria, EQU, the audited accounts and the CVs no longer depend on one extraction call.
- **PER-1 was blank.** Schedule lines labelled with the role itself ("Architect: ____") went to the AI path, and the examiner then rejected the name.
  - **Fix:** a line labelled with the role takes the person named for that role, and the examiner accepts it.
- **FIN-3.1 printed construction turnover as total revenue.** The AI company-document search returned the "Construction turnover" line for the Total Revenue field.
  - **Fix:** a found line whose label names another measure is rejected. The regression guard also withdraws a kept answer whose cited statement page holds that figure under another measure.
- **Two blocking assembly gaps (procurement and equipment deployment).**
  - Procurement with no long-lead items is now `not_applicable`.
  - Equipment deployment with no allocation, when the tender requires equipment, is now an external decision for the contractor, not a Studio gap.
  - The duplicate unsourced "ownership evidence" output was removed: the sourced evidence component already plans it.

**Technical coherence** (`technical.cohere`, `document_findings`; deterministic, no new engine):
- A package cannot be shorter than its own lines in sequence (quantity ÷ daily output ÷ gangs, read from its stated basis) unless an overlap is actually modelled. "Overlap where possible" is not a model.
- A line that the method places after another package ("backfilling after concrete works") becomes its own package, after that package, with the curing lag the methods state. When no curing period is stated, that is raised as a finding.
- A person's edited package is reported, never changed.
- The examination reports where the narrative disagrees with the canonical revision:
  - durations per package and per line;
  - a resource said to be unused in one place and used in another;
  - a person listed twice in one line.
- These reach the quality report as technical actions and exceptions.
- `recohere` records the correction as a new revision (origin `consistency`). Fresh runs apply it before the sequencing and document passes, so the narrative is written from the corrected durations.
- **Result on the live revision:**
  - 18 → 30 working days (earthworks 12, concrete 14, backfill 4 after concrete).
  - Findings: curing unstated; crane allocation inconsistent; four document durations that disagree.
  - The already-generated narrative still contains the old figures. It changes only when the documents are regenerated, which is a paid step.

**Re-observed (no AI, 29 calls / USD 0.149796 unchanged):**
- Oracle 22/22.
- Independent quality report: 0 blocking findings (previously 2).
- Technical coherence: `review_required` (not qualified).
- This is a score, not a certification.

**Mocked fresh run:** production 4/10. The examiner's substantive-content check now correctly refuses the mock methodology text.

**Suites:**
- SQLite: 177 passed, 1 skipped.
- PostgreSQL: 177 passed, 1 skipped.
- QS: 63 passed.
- Independent assurance: 98 OK.
- R-01 remains open.

## 15. Closing the synthetic construction milestone; preparing real-world qualification

**Accepted (product owner):** synthetic construction production, 22/22 oracle checks at 08d2bb3. Technical approval and release readiness remain separate decisions.

**Bounded closures:**
1. **Regeneration conflict.** The product's revision control was correct: generation is refused unless the request names the revision on screen. The laboratory posted no revision after the consistency check had created revision 2. It now posts the latest revision, as the Technical page does. Mocked check: resume with `--initiate-technical` completed revision 2.
2. **Narrative from the canonical revision.**
   - The document pass now runs after the coherence check. It receives each package's duration, predecessors, per-line durations and allocated equipment, and is told not to compute, compress or overlap durations of its own.
   - Each document records the programme digest it was written against (`documents_basis`).
   - **Stale-document safeguard:** a document whose digest differs from the current programme is flagged `document_stale`. In the quality report this is one technical exception that lists the documents. It covers the consistency revision, a person's later edits, and edited documents that are kept.
3. **Explicit review items.** `curing_unstated` stays a coherence finding until the methods state a curing period. `equipment_unallocated` (a crane the tender requires, allocated to no package) is raised by the engine itself, whatever the narrative says.
4. **Procurement "production gap".** The rendered-audit (`pdf_audit`) still counted a planned output in the `not_applicable` state as a Studio gap. It is now reported as `not_applicable`, so procurement with no long-lead items no longer appears as a production gap.
5. **PER-1 presentation** (blank printed labels followed by the populated values): recorded for UX qualification; not changed here.

**Suites:**
- SQLite: 179 passed, 1 skipped.
- PostgreSQL: 179 passed, 1 skipped.
- QS: 63 passed.
- Independent assurance: 98 OK.
- R-01 remains open.

**Next: PAVICON / Kajiado real-world qualification.** This runs through the product itself (customer workspace), never the laboratory runner, which is synthetic-only by design.
- **Inputs:** the real tender PDFs, PAVICON's company evidence, and the rate book (Costs Handbook) with the region.
- **Measures, recorded per run:**
  - requirement register against the tender's own numbered requirements;
  - form fields, presence and semantic accuracy kept separate;
  - attachments against the evidence each requirement names;
  - FIN figures against the audited statements;
  - priced BoQ coverage and reconciliation on the full bill;
  - technical coherence findings;
  - independent blocking findings;
  - AI cost from the usage ledger.
- Every result is reviewed against the PDF a person can read. A score is never a certification.

## 16. Documents and programme regenerated separately

**Verified regression (15ff299, revision 3):** the documents regeneration rebuilt the work packages from the bill and re-planned them. The corrected 30-day programme (earthworks 12 → concrete 14 → backfilling 4) became 23 days with no backfilling package, while page 29 still sequenced backfilling after concrete.

**Fix (existing workflow, no new engine):**
- `technical.programme_settled`: the same bill, every line in exactly one package, and every package with a method statement and a duration.
- **Documents (default).** With a settled programme, *Rewrite the documents (programme kept)* skips every planning pass (packages, sequence, compression, fast-track) and writes the documents only. It carries the canonical activities, quantities, durations and dependencies unchanged. A guard compares the programme digest before and after: if anything changed, nothing is saved and the canonical revision stands. The new revision's origin is `agent-documents`.
- **Programme (deliberate, `mode=programme`).** *Recalculate the programme and documents* re-plans what a person has not edited. The coherence checks run before any document is written from it.
- An unsettled programme (bill changed, a line unmapped, a package without method or duration) is always recalculated.
- **Revision control:** the generate request must name the revision on screen.
- `curing_unstated` and `equipment_unallocated` remain explicit technical review items.

**Regression tests** (`tests/test_ztechnical_regeneration.py`; real QS engine on the lab bill, mock Technical Agent, no paid call):
- A documents regeneration keeps the corrected backfilling package and its dependency on the concrete package, its documents are not stale, and curing stays flagged. On the previous code this test fails exactly as the live run did.
- A programme recalculation passes coherence before its documents are written.
- The digest guard refuses to save a documents regeneration that changed the programme.

**Results:**
- The resumed live database still scores 22/22, with no AI.
- Suites:
  - SQLite: 181 passed, 1 skipped.
  - PostgreSQL: 181 passed, 1 skipped.
  - QS: 63 passed.
  - Independent assurance: 98 OK.
- R-01 remains open.
- Per the product owner, no further paid synthetic run was made to demonstrate this.

## 17. Real-world qualification build – first tranche (baseline 354af4b)

**Workstream E (ChatGPT, 1efda79 and 872a131).** Integrated by fast-forward. Cross-review of `app/submission.py`:
- `enrich` runs inside `independent_report`, and `refresh_presentation` runs after the final production findings.
- The technical cost snapshot is written before the independent report reads it (verified in compile order).
- The structural-commercial blockers join `critical_findings`.
- No overlap with Studio code.
- On the synthetic package: phased cost reconciles (921,200.00 = 921,200.00). The commercial structure check is `not_run` (no declared summary bills), and is reported under "Not examined".

**Consumed in Quality & Actions:**
- The manifest carries `independent_presentation`: grouped findings, blocking first; unexamined stages with reasons; utilisation counts with their limitations; `certified: false`.
- The Quality & Actions tab shows them.
- **Advanced diagnostics** serves every raw finding (`/jobs/{id}/submission/{rid}/download/diagnostics.json`, from the stored draft pack).

**Production corrections in this tranche** (universal; tested without customer data):
- **C1.** Each line of a works bill is classified on its own words:
  - builder's work in connection / attendance → continuous, alongside the trades (its own package per bill);
  - provisional and prime-cost sums, contingencies, dayworks → commercial;
  - testing, commissioning and handover → its own discrete package.
  
  These no longer extend the critical path (Nyamache WP012, ELEMENT NO. 8, is two lump-sum "allow for builder's work" lines in the `nyamache_builders_work` fixture).
- **C3.** Commercial-only value (percentage lines, and an amount found on a non-work row) is kept in the cost schedule, phased with the works in proportion. `cost_reconciliation` records `commercial_only`, `commercial_only_lines` and `phased_total` = priced total. Whether this is all of Kajiado's KES 1,846,500 needs the Kajiado run (below).
- **B3.**
  - Descriptive and instruction rows show "not payable", with no rate box and no "unpriced".
  - Budget controls are `provisional` while payable lines are unpriced. Being over a control stays "above".
- **D3.** A printed blank ("Architect: ______") that the form also carries as a field is shown once, filled. Synthetic PER-1: "Architect: A. Example Structural Engineer: B. Example".

**Needs the real packages (not reproducible without them):**
- A1 (inventory gaps)
- A2 (utilisation register on real fields)
- A3 (FIN against the real statements)
- A4 (Kajiado source page 39; document 2 pages 34 and 509)
- B1 (Kajiado grand-summary hierarchy, KES 77,326,002.28)
- B2 (specialist pricing gaps)
- C2 (resource bindings)
- C4 (Kajiado mobilisation 10 vs 5 days: the stale-document and duration checks of §14–16 should flag it once re-run)
- D1 (universal agent activity) and D2 (root-cause action centre): customer-experience work, scheduled after the production corrections.

**Suites:**
- SQLite: 184 passed, 1 skipped.
- PostgreSQL: 184 passed, 1 skipped.
- QS: 63 passed.
- Independent assurance: 105 OK.
- Synthetic construction: 22/22.
- R-01 open.

## 18. B1 – Kajiado grand-summary reconciliation (real tender, deterministic QS engine)

The Kajiado tender PDF (528 pages) and the Costs Handbook (Central) were run through the QS engine: no AI, and no tender pages in Git.

**Before:** total KES 345,847,895.67, but the grand-summary bills came to KES 268,521,893.39. The engine had taken page 408 (the market block's mechanical summary, 2 lines) as "the grand summary". 403 rows reached no grand-summary line.

**Root causes (all universal):**
1. **The real grand summary (pages 487–488) was never read.** Its table is titled on the previous page ("GRAND SUMMARY", alone on page 487), and the table itself never says "summary". Its lines are numbered "1.00 PARTICULAR PRELIMINARIES".
   - Now: a page titled by the page before it, or carrying the total "carried to Form of Tender" or "grand total", is read as a summary.
   - Numbering such as "1.00" is read.
2. **Civil works (pages 339–346, 30 payable rows, KES 3,071,950) were not read at all.** The header prints QTY | UNIT, but the rows are laid out unit | quantity.
   - Now: the cells decide which is which.
   - The same fix recovers 37 Nyamache drainage rows (pages 300–302) that run 7 had dropped.
3. **A trade's own summary of summaries** ("SUMMARY FOR MECHANICAL SERVICES FOR MARKET / COLDROOMS / SERVICE BUILDING / GARBAGE", "GRAND SUMMARY PAGE ELECTRICAL") now closes one grand-summary bill. It absorbs the sub-sections of the same trade before it.
   - "Total … carried to Summary of Bill No. 1" closes a top-level bill only where that fits the grand summary: Kajiado lists each preliminaries bill separately, whereas Nyamache's element closings stay element closings (its regression test passes).
4. **Sections whose page order differs from the grand summary** (Kajiado prints Service Building before Power House) are matched by name. The bill's own closing words carry the most weight ("TOTAL FOR POWER HOUSE TO GRAND SUMMARY"). Assignment is one-to-one, and the tender's order is kept with a finding when the names are ambiguous.
5. **Percentage additions printed on the grand summary** ("ADD CONTINGENCY (7.5%)") are now part of the total carried to the Form of Tender.
   - Applied to the sub-total, before VAT.
   - Written on the priced page beside "SUB-TOTAL", the contingency line and the grand total, in the amount column.
   - The amount column's position is found from its header, never from the signature block.

**After:**
- All 685 payable rows reach exactly one of the 11 grand-summary bills.
- Sum of the bills = line sum = KES 349,293,975.75.
- Contingency 7.5% = KES 26,197,048.18.
- Total carried to the Form of Tender (VAT inclusive, as printed) = KES 375,491,023.93.
- No orphan, section, name or hierarchy findings remain.
- Still blocking, correctly: 194 unpriced payable rows, and "External electrics" totalling zero.
- The change in total from run 6 is attributable, not hidden:
  - civil works now read (KES 3,071,950);
  - three further rows read (KES 374,130.08);
  - the contingency the tender prints (KES 26,197,048.18);
  - the region is Central in both runs.

**Nyamache (Central):** the hierarchy is unchanged (5 bills reconcile). Total KES 88,766,025.53 against run 7's 88,187,334.04; the difference is the 37 drainage rows now read (pages 300–302) plus 2 on page 318.

**Regression:** `services/qs-boq/tests/test_hierarchy_patterns.py` reproduces the patterns synthetically:
- the swapped QTY/UNIT header;
- the grand summary titled on its own page with 1.00-style numbering;
- out-of-order sections matched by name;
- contingency and VAT-inclusive treatment;
- writes on the priced page.

**Suites:**
- QS: 65 passed.
- SQLite: 184 passed, 1 skipped.
- Independent assurance: 105 OK.
- Synthetic construction: 22/22.

## 19. A1 – requirement-to-form coverage (real workspaces, deterministic replay)

Measured by replaying the exported Nyamache (job 4) and Kajiado (job 2) workspaces into a private local database from the original
PDFs (company data kept outside Git). No AI was called; every figure below is deterministic.

**Root cause (universal, not tender-specific).** Two engines set each other's forms aside. The template engine superseded the AI's
transcription with the validated template; the form register then saw both as copies and kept the AI copy (more fields), so
neither stayed active. PER-1 was also superseded by the PER-2 template because they shared a page.

**Fixes.**
- Form register: only active forms, or copies the template engine itself set aside, compete; a validated template outranks a copy with more fields.
- Template engine: never supersedes a form whose canonical family is another known template family.
- Instances: a generic equipment criterion ("Contractor's equipment") expands to the items the scoring lists.
- Draft plan: a scored or "other" criterion without an output is routed by category (non-performance → CON-2 with litigation history); a joint-venture-only requirement is not applicable to a sole bid; a register row already routed to the technical/pricing studio is not duplicated as a deliverable.

| Measure | Nyamache before | after | Kajiado before | after |
|---|---|---|---|---|
| Active forms | 22 | 36 | 18 | 25 |
| Fields | 364 | 560 | 271 | 341 |
| Filled fields | 113 | 186 | 166 | 212 |
| Studio form gaps | 25 | 0 | 4 | 0 |
| Requirement coverage | – | 100% | 86.7% | 100% |

Remaining system gaps (4 per tender) are the technical documents, absent only because technical revisions are not part of the replay.
Regression: `tests/test_znyamache_forms.py::test_a_validated_template_and_the_copy_it_superseded_never_set_each_other_aside`
fails on 354af4b and passes now. SQLite 185 passed / 1 skipped; PostgreSQL 185 / 1; QS 65; independent assurance 105; synthetic
construction lab 22/22 (offline resume, no AI). R-01 (intermittent PostgreSQL assembly) remains open.

## 20. Real-world qualification – consolidated integration candidate (A2–A4, B2–B3, C1–C4, D1–D2)

Measured on the exported real workspaces (Kajiado job 2, Nyamache job 4), replayed privately from the original PDFs, and
on the saved QS runs (Kajiado run 6, Nyamache run 7) re-priced by the local deterministic QS engine. Company data stays outside
Git; the figures below are counts and engine totals only. No AI was called for any measurement.

### What changed (universal; nothing tender-specific)

| Item | Change |
|---|---|
| A2 | `app/utilisation.py`: Studio's own register of every Company Master record: used, located awaiting the customer, available but unused (a Studio defect), not chosen, not asked, excluded. In the draft pack (`review/information-utilisation.json`), in Quality & actions, and as Studio actions. |
| A3 | `financials`: the audited statement is the authority for its own figures. Statements are read by word position (column layouts lose rows in plain text). "Capital employed / represented by" balance sheets are read via section subtotals and kept only when they balance. Profit before tax is read from the face of the income statement (the line before the tax charge), and operating cash flow from the cash-flow statement (a misprinted "2023 2023" header is corrected from the title year). Figures from a previously completed tender form, a tax note or a misread line are replaced, each with a `superseded_by_statement` finding. Currency is spelled KES in every year. |
| A4 | Original pages keep their annotations: certification stamps, signatures and labels are baked into page content before placement. Certification is read from stamp annotations. On scanned pages it is "unknown" and never claimed absent. A section divider page ends the document before it. |
| B2 | QS engine `diagnose_unpriced`: a root cause for every unpriced row (rate-book gap, matching, unit, extraction, market, decision), with the nearest rate-book evidence. It prices nothing. Shown on the QS page. |
| B3 | `qs.suggest_region`: the rate book's own Regions sheet places the site, and the QS page warns when a run used another region. The previous hard-coded default region is removed. |
| C1 | `reclassify_packages`: a package whose every line is a provisional/PC sum or a continuous obligation spans the contract instead of sitting on the critical path. |
| C2 | `allocate_required`: required equipment no package uses is allocated to the packages whose lines are its work. It prefers the contractor's own evidenced unit, else the proposed hire, and is authorised as a commitment. Proposed hire counts toward the allocation check. |
| C3 | Verified on the real data: commercial-only lines (overheads/profit and attendance) are phased (9ebddab). |
| C4 | `align_documents`: a narrative line stating a package's duration differently from the programme is corrected to the programme's figure and recorded. A person's edited document is only reported. Recohere saves document-only changes. |
| D1 | `app/activity.py`: on every workspace page, what Studio is reading, thinking about, processing and checking (from its own task records), what is ready for review, and Studio's own failures as Studio's. |
| D2 | Action centre: group by who resolves it (contractor, QS, technical lead, signatory, procuring entity, Studio) or by root cause. |

### Before / after on the real tenders

| Measure | Kajiado before | Kajiado after | Nyamache before | Nyamache after |
|---|---|---|---|---|
| Active forms / fields | 18 / 271 | 25 / 341 | 22 / 364 | 36 / 560 |
| Filled fields | 166 | 223 | 113 | 197 |
| Studio form gaps | 4 | 0 | 25 | 0 |
| Requirements with a planned output | 86.7% | 100% | – | 100% |
| Customer actions in the production plan | 59 (after A1) | 53 | 91 (after A1) | 90 |
| FIN-3.1 cells wrong / open | 3 wrong, 11 open | 0 wrong, 0 open | FIN-3.1 not active | 0 wrong, 0 open |
| FIN-3.2 construction turnover | withheld | withheld (customer confirmation) | withheld | withheld |
| Company records used or located (A2) | – | 136 of 136 usable | – | 96 of 96 usable |
| Original pages losing stamps or text (A4) | 3 observed (most profile pages carry annotations) | none | same profile | none |
| Unpriced rows by root cause (B2) | 194 (169 "too far") | rate-book gap 155, matching 19, unit 3, market 11, extraction 2, decision 4 | 253 | 198 / 10 / 3 / 26 / 4 / 12 |
| Pricing region | Central (book: S. Rift) | warned; S. Rift total +5.3% | Central (book: Western) | warned; Western total +4.3% |
| Programme working days | 352 | 352 | 1,043 (> 130 weeks) | 368 |
| Phased cost vs QS total | short by the commercial-only lines | equal | equal | equal |
| Mobilisation narrative vs programme | 10 vs 5 days | aligned to 5 | – | – |
| Required equipment unallocated | 4 | allocated or hire authorised | 8 | allocated where the works use it |

Replay limitations: technical revisions, evidence requests and AI-transcribed page text are not part of the export, so
the four technical-document gaps per tender and one scanned certificate page appear only in the replay.

### Regression (this candidate)

SQLite 195 passed / 1 skipped · PostgreSQL 195 / 1 · QS engine 66 · independent assurance 105 OK · synthetic construction
lab 22/22 (offline resume, no AI). One earlier test was updated deliberately: a narrative duration that disagrees with the
programme is now aligned (C4), not only reported.

### Outstanding release-blocker register

| # | Blocker | Owner | State |
|---|---|---|---|
| R-01 | Intermittent PostgreSQL assembly failure | Studio | open (not reproduced in this candidate's runs) |
| RB-02 | Unpriced rows: rate-book gaps and matching (Kajiado 174, Nyamache 208) | QS / customer | open – QS rates or rate-book entries |
| RB-03 | Supplied products needing supplier prices (Kajiado 11, Nyamache 26) | QS (Market Agent) | open – needs a live Market Agent run |
| RB-04 | Studio extraction failures in the bills (Kajiado 2, Nyamache 4 rows read with only their lead-in) | Studio | open |
| RB-05 | Pricing region: both runs priced at Central; the rate book places the sites in S. Rift and Western | Customer / QS | decision required, then re-price |
| RB-06 | QS runs not approved (both) | QS | open |
| RB-07 | Construction turnover (FIN-3.2) not evidenced as construction | Customer | confirmation or certified payment summary |
| RB-08 | Certified copies Studio cannot confirm on scanned pages (e.g. incorporation certificate) | Customer | confirm the stamp, or supply a certified copy |
| RB-09 | Documents not held (NCA practising licence; subcontractor licences and completions) | Customer | open |
| RB-10 | Technical proposals: re-run the consistency check on the deployed build, then approve | Technical lead | open |
| RB-11 | Draft packs regenerated with this candidate, and independent assurance re-run on them | Customer / ChatGPT | after deployment |
| RB-12 | Technical approval and release readiness | Customer | separate decisions; nothing here certifies a submission |

## 21. Qualification confirmations, UX03 and UX04 (after 699f5a7)

### B1 – Kajiado grand-summary discrepancy (the independent audit's critical finding)

Before (QS run 6, Central): the priced lines totalled KES 345,847,895.67, but the bills reached by the grand summary totalled
KES 268,521,893.39. That left a gap of KES 77,326,002.28, from 403 rows that reached no grand-summary bill.

Now: the original tender PDF was re-priced by the deterministic QS engine of this candidate, locally and without AI.

- At S. Rift rates, 684 payable rows are read (the 685th, a summary-page row, is now dropped – see below). 499 rows carry an amount.
- **0 rows reach no grand-summary bill**, and every bill's total equals the sum of its rows.
- The 11 bill totals add up to a subtotal of KES 367,703,348.08, which equals the sum of every amount. The printed 7.5% contingency adds KES 27,577,751.11, for a total of **KES 395,281,099.19 (VAT inclusive)**.
- At Central rates (the deployed run's region), the subtotal is KES 349,293,975.75 and the total KES 375,491,023.93.

**Status: closed in the engine (a5c8f82), verified on the original document by the local engine. It is not yet verified on
the deployed engine:** the deployed run 6 predates the fix and must be re-priced. The pricing blockers that remain are not
structural: 192 rows have no rate, and one bill (External Electrics, 6 rows, all rate-book gaps) totals zero.

Nyamache (Western) on the same basis: 596 payable rows, 0 rows reaching no grand-summary bill, five bills that add up to the
total of KES 92,589,656.93. Three bills total zero because every one of their rows is unpriced.

### The six misread bill lines: corrected, not just diagnosed

In `extract._fill_blank_descriptions`, an item row read with no description takes the run of plain description-column
lines around its own row. A bold heading or a paragraph gap ends the run. A lead-in ending ':-' stays the next items'
lead-in, and a titled cell whose quantity sits below its paragraph takes that paragraph with its title. A row inside a
summary page is dropped.

| Row | Before | After |
|---|---|---|
| Kajiado I0421 (p336) | blank | "32mm thick coloured cement sand screed mix 1:3 …" → rate-book gap |
| Kajiado I0581 (p398) | blank | a summary-page line → dropped (never priced) |
| Nyamache I0475 (p288) | blank | "Robe hook in vitreous china …" → supplied product (Market Agent) |
| Nyamache I0646 (p312) | blank | "Medical oxygen flow meter … probes & humidifier" → rate-book gap |
| Nyamache I0647 (p312) | blank | "Allow for training of three personnel …" → QS decision |
| Nyamache I0653 (p313) | blank | "Allow for testing and commissioning …" → QS decision |

Extraction failures are now 0 in both tenders. None of these rows was priced automatically.

### Unpriced root causes do not overlap

Each unpriced row is given exactly one cause, tested in this order: decision, market, extraction, matching, unit,
rate-book gap. The counts add up to the unpriced total:

| Tender | Unpriced rows | Rate-book gap | Matching | Unit | Market | Decision | Extraction |
|---|---|---|---|---|---|---|---|
| Kajiado (S. Rift) | 192 | 155 | 19 | 3 | 11 | 4 | 0 |
| Nyamache (Western) | 253 | 199 | 10 | 3 | 27 | 14 | 0 |

### UX04 – automatic regional pricing

AutoCompile priced with the rate book's first region column, which is Central; that is how both runs came to use Central.

- `qs.resolve_region` reads the handbook's own Regions sheet. The project location decides first (site or project location, then the tender's title); the procuring entity's name and address are the fallback.
- When the place is ambiguous (two regions named by the same source) or unknown, AutoCompile stops with "Which region?" and the QS page asks. It never falls back silently to the first region.
- On the QS page the resolved region is preselected with its source, and the customer can override it.
- With the current Costs Handbook: Kajiado resolves to **S. Rift** (from the tender's title, not the ministry's Nairobi address), and Nyamache to **Western** (from the procuring entity, Kisii).

### UX03 – progressive company intelligence

- **Baseline:** a working draft needs only the company's name and a tender Studio has read. AutoCompile now opens the workspace for a company with no records, instead of stopping at "I have no records".
- **Four measures** on the workspace hub (`app/readiness.py`), kept separate: company information coverage, this tender's information coverage, working draft compilable, and final submission ready.
- **What each source unlocked:** for every document and for details entered by hand, the fields it filled and the requirements it evidences.
- **Most valuable next information:** what would close the most open items.
- **One Company Master:** documents uploaded one at a time, details typed in and a consolidated profile all feed it. Ingestion reads only new documents, and refresh keeps customer and verified answers.
- **Journey test** (`tests/test_zrealworld_progressive.py`): no profile, then a detail typed in, then one document. It checks that each step fills more, the customer's answer is kept, and only the new document is read by the model.

### Regression

| Suite | Result |
|---|---|
| SQLite | 200 passed, 1 skipped |
| PostgreSQL | 200 passed, 1 skipped |
| QS engine | 67 passed |
| Independent assurance | 105 OK |
| Synthetic construction lab | 22/22 (offline resume) |

R-01 remains open.

Construction turnover stays withheld without evidence. Missing contractor evidence and equipment commitments remain
customer dependencies (RB-07 to RB-09). RB-05 is settled by the handbook's classification: S. Rift for Kajiado, Western for Nyamache.

## 22. D1 reworked after UX review, and the pricing lifecycle (operational reliability)

### What kept the Kajiado BoQ "processing" (found by inspection and reproduced locally)

1. **The QS engine priced on its event loop.** `/v1/boq/price` ran the whole pricing inside an `async` handler, so its worker answered nothing else until the pricing finished.
   - Reproduced locally: during a 29.5-second pricing of the Kajiado PDF, `/health` timed out after 5 seconds.
   - Consequences in Docker:
     - the container's healthcheck (5 s) fails;
     - Studio's `qs.available()` (3 s) reports the engine down;
     - item reads time out;
     - with two uvicorn workers, every second request lands on the blocked one.
   - **Fixed:** pricing and every reprice run in a thread pool. `/health` now answers in 0.03 s during a pricing.
2. **A run could stay "pending/running" forever.** Only an engine refusal set a run to failed. A timeout, a lost task or a final failure left the run "running", which kept the QS page and AutoCompile saying "Pricing…" and disabled the Price button.
   - **Fixed:** `qs.reconcile_runs` runs after every task, on every page and on the activity endpoint. A run is pending/running only while its task is; otherwise it is failed, with the task's own reason.
3. **Liveness was guessed from the start time.** A task "running" for 30 minutes was requeued even if its worker was alive and still waiting on the engine (HTTP timeout 30 min × 3 attempts), and a dead task stayed invisible for 30 minutes.
   - **Fixed:** the worker records a heartbeat every 20 s while a task runs (`Task.heartbeat_at`, added automatically to existing databases).
     - A task is shown as stalled after 3 minutes without one, and is reclaimed by the worker.
     - A long task that is alive is never reclaimed.
4. **Duplicates were possible.** A second "Price BoQ" queued a second run.
   - **Fixed:**
     - pricing refuses a second run while one is pending/running for the tender;
     - queued ingestion and preparation steps are not queued twice;
     - "Try again" never duplicates a queued retry;
     - processing buttons disable on the first click.
5. **AutoCompile restarted a failed pricing automatically.** This could loop.
   - **Fixed:** a failed run is reported with its reason and a "Price the BoQ again" action, and is never restarted on its own.

The customer's own deployed state could not be inspected from here. The read-only check in the reply lists the last pricing tasks and runs.

### The agent panel (D1, replacing the status strip)

**On every workspace page:** a prominent "Studio is working on this tender" panel shows each operation with:
- its meaningful stages, taken from the step's own progress reports (no simulated percentages);
- the backend's start time, live elapsed time and last sign of life;
- a "Now running" section kept separate from the previous result, which stays on screen until the new one finishes;
- the outputs finished earlier that still wait for review.

**On every other page:** a dock carries the office's operations across companies and tenders.

**States:**
- queued;
- running;
- stalled (no sign of life for 3 minutes; restarted automatically, or "Try again");
- retrying (attempt n of m, with the reason);
- failed (Studio's own processing, never the customer's task; "Try again");
- completed (a direct review link, plus a completion bar on the page that started it).

**Updates in place:** `/api/activity` re-renders the panel without reloading. The page-wide 4-second meta refresh is removed, so a workspace is never blanked while it refreshes.

Rendered with a headless browser for review. Tests: `tests/test_zrealworld_activity.py` covers states, stages, previous result, stall, retry and no duplicates, run reconciliation and heartbeat reclaim.

### Regression

| Suite | Result |
|---|---|
| SQLite | 202 passed, 1 skipped |
| PostgreSQL | 202 passed, 1 skipped |
| QS engine | 67 passed |
| Independent assurance | 105 OK |
| Synthetic construction lab | 22/22 (offline resume) |

R-01 remains open.

## 23. UX05 – adaptive agent activity panel (presentation only; task infrastructure unchanged)

These rules apply to both the workspace panel and the office-wide floating panel.

- **Collapsible:** each panel is a collapsible strip.
  - It is open by default while something runs or needs attention.
  - With nothing running it is a one-line strip: "Studio · Nothing running · N finished recently — latest: …", with the latest review action.
- **Finished operations fold:** each becomes one line (what finished, when, and its review button). The two latest are shown; older ones, and outputs finished earlier that await review, move into a collapsible "Activity history".
- **Problems stay prominent:** stalled and failed operations are listed first and in full, the headline says "n need attention", and the floating panel's border turns red.
- **Preference remembered:** the customer's open or collapsed choice for each panel and its history is kept across pages (browser storage). The choice is saved only when the customer clicks, never when Studio updates the panel. A collapsed panel reopens by itself only when a new operation starts or a new problem appears.
- **No layout shift:**
  - The choice is applied before first paint by an inline script.
  - Background updates are swapped in place only when the content changed, keeping open/closed states.
  - When the panel above the reader changes height, the page scrolls by the difference.

Rendered with a headless browser (active, idle strip, collapsed-and-navigated). Test: `test_ux05_finished_work_folds_to_a_strip_and_problems_stay_open`.

Regression: SQLite 203 passed, 1 skipped. No server, task or QS change in this step.

## 24. Final real-world qualification findings against 9956f91 (commit 0112b59)

All four are universal fixes, not tender-specific.

1. **Nyamache programme missing, Gantt only.** A re-pricing added bill lines; reconciliation put them into new packages that
   had no duration yet, and `technical.examine` then dropped the whole schedule. Now a package without a duration is kept off
   the programme and flagged "no duration yet"; the programme and documents for everything else are produced.
2. **Nyamache empty `phased_cost`.** Same root cause. The cost of unscheduled packages is shown on its own line, and the
   snapshot says why when a cash flow is empty.
3. **Kajiado completion certificates "ready" from the incorporation date.** `draft_plan.experience_outputs` separates
   company age (EXP-4.1, from the certificate of incorporation), general experience and specific completion evidence
   (EXP-4.2). Company age never satisfies a completion-certificate output, so page 39 maps to incorporation only.
4. **Kajiado grand summary missing the 7.5% contingency; phasing reconciled to the subtotal only.** Commercial additions
   (contingency) are explicit reserves. They print on the grand summary between the subtotal and the total and are never
   spread into activities. The cost reconciliation is: phased + unscheduled + reserves + tax = QS total, and it is flagged
   when it does not agree. Kajiado (local replay): 367,703,348.08 phased + 27,577,751.11 reserve = 395,281,099.19.

Regenerating the two submissions needs the deployed database; no paid AI is required (deterministic refresh, QS re-run
offline, technical recohere, compile).

## 25. UX06 dual environment and UX03 in Studio

**UX06 (design language).**
- Studio uses the dark palette (#141D1A / #202C27 / #26362E, text #F0F4F1 / #A5B6AF, accent #C0E3D0, borders #34433D).
  The token set is shared with the Office's dark option (`[data-theme="dark"]` in `tokens.css` and `studio.css`).
- Your Office stays light; its layouts are unchanged.
- Defaults are Studio dark and Office light. Customers can change either (Studio → profile → Appearance, or the Office
  sidebar's Appearance control). The choice is stored as `studio.appearance` and applied by an inline script before first
  paint. The `html` background is set at the same moment and the office frame carries the office's colour, so there is no
  white flash.
- Documents are never re-themed: page images, PDF previews, thumbnails and generated submission themes keep white paper.
- The UX05 agent panels use the shared variables, so they follow the environment. The office-wide dock is also shown in
  Studio (its preference script now lives in `agent-prefs.js`, used by both).
- On phones the dock spans the margins and the Studio composer buttons wrap.

**UX03 in Studio.** The Progress tab opens with *Studio's assessment*. It reuses `readiness`, through
`readiness.assessment` and `GET /api/v2/projects/{pid}/readiness`, and shows:
- what is already satisfied, and from which records;
- what is missing for eligibility (mandatory and qualification requirements);
- the most valuable next information, ranked by what it unlocks;
- three separate answers: working draft (can be compiled now; never gated on a completeness percentage), eligibility to
  bid, and final submission.

It is reassessed after every document. "Compile a working draft now" calls `POST /api/v2/projects/{pid}/compile`. A partial
reading is never shown as the assessment: while the tender is being read, the state is *assessing*. Decisions only the
customer can make (for example the site visit) are asked inline first, then the forms' requirements are assessed. Detailed
records and readiness diagnostics stay in the light Office.

Journey test (`test_studio_assesses_a_tender_for_a_new_company_and_reassesses_as_documents_arrive`):
- a newly registered company with no profile, through the Studio API;
- one decision is answered, giving 10 requirements with 0 company records; a draft can be compiled and the company is not
  eligible;
- after one company document (CR12) is added, records come from documents and the missing items do not increase;
- a working draft is compiled.

Regression: SQLite 208 passed, 1 skipped; PostgreSQL 208 passed, 1 skipped; QS 67 passed; independent assurance 105 OK;
synthetic construction lab PASS 22/22. Screenshots were taken for Studio and Office on desktop and mobile.

## 26. UX06.1 – theme integrity and accessibility (correction, not a redesign)

**Defect.** In dark Studio, the New Project wizard's tender cards and the selected "Find by tender number" control had a
hard-coded white fill, but their text inherited the theme's near-white colour, so they were almost unreadable. An audit
found the same pattern elsewhere:
- in the Office's dark option, the forms-in-document view, the stepper, the inverse hero card and the stat tiles;
- the agent panel's stage pills;
- three job-page notices;
- form-control borders (2.6–2.9:1 in both themes) and the light focus ring (2.6:1), both below the 3:1 non-text minimum.

**Contract.**
- A fill always comes with its own foreground. Paired tokens:
  - `--raised` / `--raised-fg` / `--raised-fg-muted`;
  - `--selected-bg` / `--selected-fg`;
  - `--highlight-bg` / `--highlight-fg` / `--highlight-fg-muted`;
  - plus the existing pass / fail / review / AutoBonds pairs.
- The inverse surface's secondary text and lines are defined for each theme.
- Document surfaces re-apply the whole light token set inside themselves, so content inside a document always pairs with its
  own white page and is never inverted. These are paper pages, form-in-document views, specimens, viewer pages and
  spreadsheets, thumbnails and document grids.
- Control boundary: #737F79 light, #7A8E86 dark. Light focus ring: #13718C.
- Pending stages are marked with muted text and a dashed outline instead of opacity. Status keeps its text label or ✓.
- Layout, typography, navigation and functionality are unchanged. Your Office's light design is unchanged apart from these
  accessibility values.

**Automated checks** (`tests/test_ztheme_contrast.py`, with `tests/theme/contrast.js`):
1. Static: no interface rule paints a hard-coded fill and lets its text inherit. Inline styles in templates and
   script-injected stylesheets are included.
2. Static: every colour token used is defined, because an undefined token silently falls back to its light value.
3. Static: in both token sets, ink and muted ink are at least 4.5:1 on every surface, control boundaries and focus are at
   least 3:1, and status pairs are at least 4.5:1.
4. Rendered (headless Chrome, skipped where unavailable): Studio dark and light, and Office light and dark.
   - Covered: the wizard, the tender search, the assessment, appearance, and the office pages.
   - Every visible text element is measured against its composited background (AA 4.5:1, large text 3:1); control
     boundaries must reach 3:1.
   - Keyboard focus must be visible, and the theme must be applied before first paint.
   - Fed the original defect, both the static and the rendered checks fail.

**Visual audit.** 224 screens, all with 0 contrast failures:
- Studio and Office, each in both appearances, on desktop (1400×900) and mobile (390×844);
- the landing page, the five wizard steps (find, results, picked, upload, company, scope, instructions, review), all project
  tabs, the assessment before and after a document upload with details expanded, add-document, appearance, companies, add
  company, inbox, opportunities, projects, toasts, and the agent dock while open and active;
- 24 Office pages.

Regression: SQLite 212 passed, 1 skipped; PostgreSQL 212 passed, 1 skipped; QS 67 passed; independent assurance 105 OK;
synthetic construction lab PASS 22/22.

## 27. UX07 – Agent Command Centre (Studio over the same production state)

Studio's project experience is now the approved V4 Command Centre:
- a persistent AutoCompile panel on the left (the narrative and the instruction composer), collapsible and independently
  scrollable;
- four destinations: **Workspace**, **Activity**, **Decisions** and **Deliverables**.

The dark Office-desk tabs (Tender, Company, Requirements, Forms, Commercial, Technical, Examiner, Execution) are no longer
Studio's navigation. Every detailed desk stays in Your Office and is linked in context. The integration matrix is in
`UX07_INTEGRATION_MATRIX.md`.

**Read model.** `app/command.py` (`GET /api/v2/projects/{pid}/command`) has six agent roles over the existing task kinds:
Tender Intelligence, Company Intelligence, Commercial, Technical, Examiner and Compiler. It provides:
- states: processing, queued, waiting for dependencies, needs you, needs specialist review, interrupted, completed and not
  needed;
- real timings: queue time, run time and earlier attempts;
- actual outcomes and findings;
- the narrative of recorded events;
- decisions by ownership: customer decision, information needed, professional review and Studio recovery, consolidated
  and prioritised;
- deliverables: the actual documents with revision, status, preview, download and edit links.

**Event contract (extended, no schema change).**
- `Task.payload._log` holds every reported phase with its real time.
- `Task.payload._attempts` holds every attempt's start, end and outcome.

**Defects corrected, each with a regression test in `tests/test_zux07_command.py`:**
1. Bomet eligibility. An empty, unread or BoQ-only register never says "met". The states are shared by Studio, Your
   Office and the examiner.
2. A BoQ-only tender is not reported as read.
3. Provider credit exhaustion:
   - not retried automatically;
   - customer wording, with the raw error kept in diagnostics;
   - completed extraction batches kept;
   - recovery reads only the unfinished documents.
4. The Technical Agent restart loop (thousands of failed tasks while the QS engine was down).
5. The intake marker for a workspace with nothing left to apply.
6. Office stepper ✓ contrast (3.4:1, now paired tokens).

**Source recovery.** The main tender, or an addendum, added to a read tender creates a new tender version of the **same
project**, through the addendum code:
- the customer's answers carry over;
- a completed pricing run of the identical bill (same SHA-256) carries over, so it is not priced twice;
- the technical revision carries over and must be re-checked;
- the earlier workspace and its work are kept;
- an identical file is refused.

**Instructions.** Pause, resume and compile run when asked explicitly. Everything else is recorded and Studio says it does
not act on free text. Studio never pretends to have acted.

**Approvals.** Inline approval calls the same `qs.approve` and `technical_studio.approve`, with the same safeguards. Final
execution and release stay in Your Office.

**Results.** SQLite 218 passed, 1 skipped; PostgreSQL 218 passed, 1 skipped; QS 67 passed; independent assurance 114 OK;
synthetic construction lab PASS 22/22. The theme and contrast regression (extended to the UX07 destinations and intake)
passes. The reproducible walkthrough (`scripts/ux07_walkthrough.py`) covered 30 screens: Studio dark and light, desktop
and mobile, Your Office light. It found 0 contrast failures and produced a recording.

**Known limitations.**
- A bill priced by the customer, the customer's own technical proposal and other supporting documents have no Studio
  reader. They are declined with a pointer to the Your Office workspace that holds them; nothing new was built.
- Carried-over approvals are not carried: a new tender version is reviewed afresh.
- R-01, the intermittent PostgreSQL assembly issue, remains open.

## 28. COM09 – Autonomous Commercial Intelligence (the Commercial Agent over the existing engines)

The QS engine, rate books, the Price Library / Price Index and the Market Agent now run as one autonomous Commercial Agent
workflow. It adds no second index, no second pricing engine and no parallel orchestration. The full matrix, policy and
limitations are in `COM09_INTEGRATION_MATRIX.md`.

**Coordinator.** `app/commercial.py` is one resumable worker step (`commercial_intel`), enqueued after QS pricing and
resumed by the worker's idle tick (`commercial.tick`, every 20 s). It never depends on the browser. The order of the
work:
- payable unpriced lines only (prescribed and fixed amounts untouched);
- tiers A > B (approved company rates) > C (validated Price Index) > D (research);
- strict automatic-application rules;
- bounded, deduplicated research batches through the QS-service Market Agent;
- idempotent ingestion with evidence and provenance;
- one provisional QS revision per application (never approved);
- reconciliation;
- one refresh of the technical costs and the draft.

Every unresolved line carries a category and its reason.

**Policy.**
- Research is off by default. Owners and admins authorise it per tender with token, web-search, USD and batch limits (`POST /api/v2/projects/{pid}/commercial`).
- An unknown cost is never shown as zero.
- A funding failure stops paid work, keeps the results and is not retried.

**Large-BoQ reliability.** Pricing runs in a separate process (`services/qs-boq/app/offload.py`, `QS_PRICING_PROCESSES`).
- Root cause: GIL-bound pricing starved uvicorn's worker health-check reply, so the supervisor killed the worker.
- The 180 s health-check override is no longer needed.

**Price Library corrections.**
- The median is formed within one price basis only.
- Retrieval date is no longer treated as publication date.
- Failed page checks are rejected.
- Ingestion is deduplicated.
- Observation region is no longer set from the rate region.

**Studio.**
- The Commercial Agent shows five specialist operations with real times: BoQ Intelligence, Rate-book matching, Price Index retrieval, Market Rate Agent and Commercial reconciliation.
- The Market Rate Agent appears in the thinking strip only while a search is genuinely running.
- Its events appear in the narrative.
- New decisions: authorise research, review proposed prices, supplier quotations.
- A consolidated outcome panel shows coverage before and after, the index and research contributions, the value change, categories, reconciliation, tokens, searches, cost and remaining budget, with the §12 actions.

**Also corrected.** A bill the QS engine refuses to read is no longer reported to the Technical Agent as "QS engine not reachable".

**Tests.** `tests/test_zcom09_commercial.py` (6) and `services/qs-boq/tests/test_offload_market_com09.py` (3) use a
deterministic research fixture: no web, no OpenAI, no cost.

## 29. UX09 – Intelligent customer decisions and canonical commitments

Studio now asks evidence-backed, typed decisions instead of a generic questionnaire. The full audit, schema, logic,
propagation matrix and limitations are in `UX09_INTEGRATION_MATRIX.md`.

**Decision contract.** `app/decisions.py` is a deterministic layer over the existing `Question` and `Response` records
and the C02 commitment register:
- `catalogue.TYPED` gives every decision a response type, agent, consumers, blocking class and legal flag;
- `Response.detail` holds the structured answer and the explicit confirmation;
- `Question.meta` records duplicates, aliases and "nominate later".

**What the customer gets.**
- Personnel are ranked against the role's actual criteria; witnesses, auditors and other external parties are never offered.
- New personnel can be nominated, and stay provisional until evidenced.
- Projects are chosen from a multi-select that shows the qualification arithmetic. Individual and unverified experience never counts, and a JV contract counts at the company's share.
- All required equipment can be committed in one action, with owned, hired, leased and unconfirmed kept distinct.
- Personnel commitments can be confirmed in bulk, with individual overrides. The appointment and the construction period stay distinct.
- Declarations are answered yes / no / declare details, with explicit confirmation required in Studio, in the legacy answer API and through a confirmation box in Your Office.
- Values Studio identified are confirmed with their sources.
- Duplicate questions are merged (one answer serves every wording); unidentified criteria, JV evidence when bidding independently, and the provisional tender amount are not asked.
- Requirement texts are shown in full.
- The company office address is no longer proposed as the signatory's residence.

**Answer once, refresh only what is affected.** Answers propagate to:
- PER-1 and PER-2;
- EXP-4.1 (general) and EXP-4.2(a) (specific);
- EQU and the equipment schedule;
- commitments, the technical context and the evidence register.

Only the affected fields are refreshed. A signatory or project change re-prices nothing and regenerates no programme. A
commitment change marks the technical approval for re-check, without running any AI. New evidence refreshes the
company's Studio workspaces.

**Also corrected.**
- COM09's `GET /api/v2/projects/{pid}/commercial` shadowed the existing commercial read used by `live.js`; it is now `/commercial/agent`.
- The side panel read "Agents agents working" while no agent was counted.

**Tests and walkthrough.**
- Tests: `tests/test_zux09_decisions.py` (12 tests, deterministic synthetic fixtures, no AI).
- Browser walkthrough: `scripts/ux09_walkthrough.py`.

## 30. COM09.1 – Market Intelligence visibility and the large-BoQ workbook

**Market Rate Agent.** It is now a permanently visible seventh agent in Studio. It is a presentation of the research the
Commercial Agent coordinates (`commercial.market_view`), with no second backend agent and no paid execution of its own.
- Every state is shown: idle, awaiting authorisation, queued, researching, paused, interrupted, budget exhausted, completed.
- Its metrics, spend and remaining budget are taken from the actual records.
- It appears in the thinking strip only while a search runs.
- Authorisation is a prominent Workspace decision.
- Owner/admin permissions, budget limits, evidence rules and provisional pricing are unchanged.

**Large BoQ.** The "Too many fields (1,000)" failure came from the Office workbook posting one form field per line; the
Deluxe bill has 2,541 lines.
- Save, research-selected and accept-prices now send only the changed rates, selected identifiers or chosen prices, as validated JSON.
- Each save is one atomic pricing revision; an outdated run is refused.
- Unsaved rates are kept in the browser.
- Errors are shown in the page; a failed Office form post is answered with guidance instead of raw JSON.
- Tested on a synthetic bill of over 3,000 payable lines with the real QS engine.

See `COM09_1_MARKET_VISIBILITY_LARGE_BOQ.md` for the root cause, the operation audit and the evidence.

## 31. CI10 – Company intelligence integrity, equipment and organograms

The equipment inventory and the tender assessment stopped updating, and sometimes fell back to zero, for six reasons:

1. Facts were stored only after every batch had been read.
2. An answer cut off at the output limit (the apparent "250-fact ceiling", about 250–290 facts per call) failed the
   whole ingest, and every retry failed the same way.
3. Equipment names were matched word for word, and any digits were treated as a size.
4. A specification mismatch removed the inventory from the count.
5. Repeated invoices were added up.
6. Scanned pages were dropped silently.

CI10 fixes these as follows:

- Ingestion stores each batch as soon as it is read and resumes from the pages already done.
- A failing or saturated batch is split and read again. A page that still fails is recorded, never silently dropped.
- An asset register (`app/equipment.py`) keeps assets separate from their documents. It identifies an asset by plate,
  serial or chassis number, never multiplies repeated invoices, flags conflicting numbers, and reads capacities with
  their units.
- The assessment shows required, inventory, specification-compatible, evidenced, purchase evidence and shortfall as
  separate numbers.
- Each document's actual contribution is recorded and shown (`app/contribution.py`).
- The Technical Agent's hire proposals use the structured sourcing commitments.
- The company organogram and the project organogram are drawn as deterministic SVG and PDF. The project organogram is
  included in the compiled tender.

Details and the integration matrix are in [CI10_COMPANY_INTELLIGENCE.md](CI10_COMPANY_INTELLIGENCE.md).
