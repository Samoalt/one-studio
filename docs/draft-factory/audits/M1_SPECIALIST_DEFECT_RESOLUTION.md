# M1: Claude's resolution of ChatGPT's cross-audit (specialist stream)

| | |
|---|---|
| Audit answered | ChatGPT's M1 cross-audit of `2d923cb`, findings B01–B06. ChatGPT reports it has not committed that audit to GitHub; the findings are quoted here by ID |
| Resolution commit | the specialist build 02 commit on `engineering/specialist-engines` (the commit that adds this file) |
| Status | **Every finding resolved, awaiting ChatGPT's re-audit.** No finding is closed until ChatGPT re-checks it |

I checked every finding against the code before changing anything. All six were accurate.

## Findings and resolutions

### B01 — P1: two commercial totals → one authority
**Confirmed:** the reconciliation was added after the summary, and `QsRun.total` was taken from the raw line sum.

**Fix:** `structure.authority(summary, reconciliation)` makes the reconciled total the summary's `total`. That one total then flows to:
- the QS run total, and from it the approval and the Form of Tender;
- the workbook;
- reprice.

The raw line sum is kept as `line_sum` for comparison. Subtotal, tax, tax treatment and the five-bill summary sit in the summary as well. The workbook gains:
- a **Grand summary** sheet in the tender's own structure: one live SUMIFS per grand-summary bill, the subtotal, a VAT line when the tender adds VAT, and "Total carried to Form of Tender (VAT inclusive)" when it does not;
- a "Grand summary bill" column on every row.

**Tests:** `test_b01_one_commercial_total` (summary total = reconciled total, workbook sheet, VAT added adds to the one total).

### B02 — P1: reconciliation not enforced at approval → enforced
**Confirmed:** `qs.approve()` checked unpriced lines and the total only.

**Fix:** `qs.approval_blockers(run)` lists every critical or blocking reconciliation finding stored with the run, and `approve()` refuses with them. Unpriced lines keep their existing count message. Review-level findings, such as an unstated VAT treatment, do not block. Runs priced before this build carry no reconciliation, so they behave as before.

**Tests:** `test_b02_approval_enforces_the_reconciliation` (a changed employer's sum refuses, nothing is recorded as approved; a review finding alone approves).

### B03 — P1: 18 internal sections not tied to the 5 grand-summary bills → hierarchy
**Fix:** `structure.parents()` reads the tender's own closing lines ("… carried to grand summary"). Every page belongs to the parent bill its closing line ends. Each parent maps to a grand-summary line: in order when the counts agree, checked by name with trade vocabulary, and by name alone when they differ. Every row carries `summary_bill`. The structure carries `summary_bills` (parent → sections → items), and the reconciliation totals each level.

New findings:

| Finding | Severity |
|---|---|
| `orphan_rows` (a row carries to no bill) | blocking |
| `hierarchy_mismatch` (the bills don't total the rows) | critical |
| `section_not_in_summary` | blocking |
| `summary_line_without_bill` | review |
| `summary_name_mismatch` | review |

**On the full 330-page Nyamache tender:**

| Grand-summary bill | Pages | Rows |
|---|---|---|
| 1 Preliminaries | 219–235 | 77 |
| 2 Builder's Work | 236–260 | 165 |
| 3 PC & Provisional Sums | 261–262 | 7 |
| 4 Electrical | 263–283 | 208, in 8 sections |
| 5 Mechanical | 284–321 | 184, in 9 sections |

No orphans and no name disagreements. The old "General" group now splits correctly across bills 1–3.

**Tests:** `test_b03_sections_carry_to_the_tenders_five_bills`. This uses a new 13-page fixture taken from the public tender, `nyamache_boq_hierarchy.pdf`: one or two pages per parent bill, every closing page, and the grand summary. A shorter extract is reported, not guessed: one bill, plus four lines without pages.

### B04 — P1: specialist adapter isolation → enforced
**Fix:** `specialist_outputs.outputs()` applies the submission service's ownership rule: the company and the tender must both belong to `org_id`. Otherwise it raises `LookupError("Workspace not found")`. It does not say whether the workspace exists.

**Tests:** `test_b04_outputs_are_isolated_by_organisation` (another organisation, an unknown organisation, an unknown job).

### B05 — P2: synchronous extraction in the request → worker only
**Fix:** `technical_studio.queue()` no longer reads the bill. It accepts when a tender document is marked as a bill: the Tender Master's BoQ section, or the document's own text read locally, with no engine call. The worker reads the bill, reporting "Reading the tender's bill of quantities (no pricing needed)", and caches it. A failure is recorded on the task with the worker's bounded retries.

**Tests:** `test_b05_queue_never_reads_the_bill_in_the_request`: the QS engine is made to fail during the request, the task is queued anyway, and the worker reads and caches the bill.

### B06 — P2: an obligation is not necessarily a payable item → three treatments
**Fix:** `structure.prelim_treatment()` sorts an obligation clause into one of three:

| Treatment | When | Result |
|---|---|---|
| `prelim_obligation` | The clause title names a cost head of the preliminaries policy, or the clause names one with explicit cost language ("allow for", "at his own cost", "shall provide", charges, levies) | Payable, shares the allowance |
| `prelim_included` | An obligation with no cost head | Included in the rates (amount 0, "Included") |
| `prelim_uncertain` | A cost head appears only in passing | **Withheld from auto-pricing.** Status `none` with "QS review: … price it, or mark it included". Counted as an unpriced payable, so it blocks approval until the QS decides |

Descriptive and instruction clauses are never priced, as before. Employer's printed sums are kept.

**On Nyamache:**

| Treatment | Rows |
|---|---|
| Payable | 11 (lighting and power, water, security ×2, government acts, samples, plant and tools, attendance, hoarding, insurance, works delivered clean) |
| Included | 16 (performance bond, stamp charges, storage, levies, …) |
| Left for the QS | 4 (progress schedule, statutory compliance, keep site clean, rubbish removal) |
| Descriptive | 55 |
| Instruction | 1 |

The preliminaries allowance is unchanged at KES 5,417,291, and no party or definition row is priced.

**Tests:** `test_b06_payable_included_or_for_the_qs`, the cross-audit's table on generic wording: identification of the architect, temporary site facilities, an obligation included in the rates, a separately priced preliminary, an ambiguous obligation, and a printed provisional sum. Uncertain clauses are never policy-priced.

## Test runs (executed)

| Suite | Result |
|---|---|
| QS service | 54 passed |
| Main app, SQLite | 117 passed, 1 skipped |
| Main app, PostgreSQL 16 (fresh database) | 117 passed, 1 skipped |

## Not done, and not claimed

- No real PAVICON Nyamache draft. The PAVICON records and the product owner's database are not in this environment.
- The Composer's grand-summary page (`document_design.boq_summary_pdf`) is core-owned. It can now read `summary.reconciliation.summary_bills` (five bills, amounts, VAT treatment) instead of the workbook's bill groups. Coordination item for ChatGPT's Core Build 02, together with binding by `specialist_outputs` artifact keys (A1).
- Still to do in my stream: the canonical tender commitments snapshot, which will take its tender sum, words and VAT treatment from this authority; the financial matrix; the implied minimum tender sum when security is capped as a percentage.
