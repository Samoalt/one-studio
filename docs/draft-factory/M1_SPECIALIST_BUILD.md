# M1 specialist increment 1 — review candidate (Claude)

| | |
|---|---|
| Branch | `engineering/specialist-engines`, from frozen baseline `6b93ed3` (1.9.0) |
| Status | Review candidate for ChatGPT's cross-audit. Not self-accepted; not merged |

## What was built

### 1. Row classification: never price a descriptive row
New file `services/qs-boq/app/boq/structure.py`. Every extracted row gets a `row_class`:

| Group | Row classes |
|---|---|
| Payable | `measured`, `lump_sum`, `prelim_obligation`, `percentage` |
| Employer's sums, kept as printed | `provisional_sum`, `pc_sum`, `fixed_sum` |
| Never priced | `descriptive`, `instruction` |
| Total lines | `carry_forward`, `brought_forward`, `collection`, `bill_total`, `grand_summary`, `tax` |

**Root cause of the baseline defect.** This is confirmed against the code, not hypothesised. `extract.py` made every lettered preliminaries clause an item. `resolve.policy_pass` then shared the preliminaries allowance by keyword weights matched over the whole clause text. "Quantity Surveyor" matched the setting-out weight (`survey`), "Electrical/Mechanical Engineers" matched `electric`, and "Drawings" matched another weight.

**Fix:**
- Descriptive and instruction clauses get status `descriptive`, with no amount and nothing written on the page.
- Weights are matched on the clause title, or on the clause body with party names removed.
- The status is carried through the workbook, page overlay, reprice and the app's status groups.

### 2. Structural BoQ, independent of pricing
`structure(boq, doc)` returns `studio.boq-structure.v1`:
- bills in the tender's order, with their pages, row classes, employer's sums and total lines;
- collection and summary pages;
- the grand summary that carries to the Form of Tender, with its bills in the tender's own order;
- the VAT treatment: `added` with a rate, `inclusive`, or `unclear`.

The bill number and bill name are paired even when they sit on separate baselines. It is exposed by `POST /v1/boq/extract` as `structure`, and in every priced report as `report.structure`.

### 3. Deterministic reconciliation
`reconcile(items, structure)` returns `studio.boq-reconciliation.v1`. Totals are built items → bills → subtotal → tax → total. Findings:

| Finding | Severity |
|---|---|
| `priced_non_payable` | critical |
| `employer_sum_changed` | critical |
| `unpriced_payable` | blocking |
| `bill_zero` | blocking |
| `rates_exclude_vat` (the tender is VAT-inclusive) | blocking |
| `vat_twice` | blocking |
| `tax_not_stated` | review |
| `user_priced_descriptive` | review |

The reconciliation is in every priced report and recomputed on reprice. It never prices anything.

### 4. Technical proposal independent of approved pricing
- `app/qs.py: structural_boq()` reads the tender's bill through the QS engine without rates. It is cached by document hash. Pages read only the cache; the worker reads the bill.
- `boq_document()` picks the document whose text reads as a bill.
- `technical_studio._boq()` uses the priced run when there is one, otherwise the structural bill. It excludes descriptive and instruction rows from work packages either way.
- AutoCompile starts the technical proposal when the tender has a bill, in parallel with pricing. It no longer waits for QS approval.
- Item IDs are identical between the structural and the priced read: same reader, same PDF. Pricing therefore reconciles into the same work packages.
- The finding `qs_unpriced` (attention level) says the costs follow once the bill is priced.

### 5. Specialist outputs for the shared Draft Production Manifest
`app/specialist_outputs.py: outputs(job_id, org_id, assessment=None, fetch=False)` returns `studio.specialist-outputs.v1`. Each entry carries:
- `output_id`, as `job{id}:{producer}:{key}`;
- `requirement_keys`, `producer`, `source`, `dependencies`;
- `state`, one of the contract's vocabulary: missing, proposed, blocked, external, unverified, ready;
- `artifact_key`, equal to the Composer's part keys: `priced-boq`, `boq-grand-summary`, `technical-{methodology|method-statements|programme|resources|mobilisation|organisation|quality|safety|environment|risk|handover|…}`;
- `content_hash` and structured `data`.

It is read-only. It calls the QS engine only when `fetch=True`.

**For the core stream:** call `specialist_outputs.outputs(jid, org, assessment)` inside `compile_package`, then bind parts by `artifact_key`. This closes audit finding A1 for the pricing and technical sections.

## Measured on the real Nyamache tender

330 pages, sample rate library, same inputs, baseline compared with this branch:

| Measure | 1.9.0 | This branch |
|---|---|---|
| Preliminaries rows | 87 | 87 (56 descriptive, 1 instruction, 30 obligations) |
| Preliminaries clauses carrying an amount | 28 | 12 |
| Party or definition rows priced | 3 (Quantity Surveyor, Electrical/Mechanical Engineers, Drawings: KES 142,560 each) | **0** |
| Preliminaries allowance | KES 5,417,291 | KES 5,417,291 (same policy, shared over cost clauses only) |
| Grand summary structure | not read | page 323: bills 1 Preliminaries, 2 Builder's Work, 3 PC & Provisional Sums, 4 Electrical, 5 Mechanical; "carried to Form of Tender", VAT inclusive |
| Reconciliation | none | 381 payable rows unpriced with the sample library; zero-total bills listed per bill |

## Tests

| Suite | Result |
|---|---|
| QS service (`services/qs-boq`) | 51 passed, including the new `test_structure.py` |
| Main app, SQLite | 114 passed, 1 skipped (112 baseline + 2 new in `tests/test_zspecialist_m1.py`) |
| Main app, PostgreSQL 16 | 114 passed, 1 skipped |

What the new tests cover:

| Test file | Covers |
|---|---|
| `test_structure.py` | Generic clause rules on non-Nyamache wording. The Nyamache 6-page extract (`tests/fixtures/nyamache_boq_extract.pdf`, pages 219, 222, 223, 232, 235, 323 of the public tender): 7 party rows never priced and nothing written on the page; grand summary 1–5; VAT inclusive; the reconciliation rules; VAT counted twice. |
| `test_zspecialist_m1.py` | A road tender with a bill and no pricing. The technical proposal is drafted from the structural bill; then priced and approved, the same line IDs and packages are kept and amounts appear. The specialist outputs' states, artifact keys and dependencies. A tender with no bill still refuses. |

One existing assertion changed by design. The technical page said "Price the bill first", and Generate was refused before pricing. Now Generate is refused only when no bill can be read.

## Shared files touched (coordination)

| File | Change |
|---|---|
| `app/autocompile.py` | Technical step gate only |
| `app/technical_studio.py`, `app/technical.py`, `app/templates/technical.html` | Specialist-owned |
| `app/qs.py` | New functions and the `descriptive` status group |

No change to the Draft Plan, the Submission Composer, instances, models or migrations.

## Limitations and next steps

- **Bill grouping.** Items before the first running page header still fall into "General", as at baseline. On Nyamache that is 249 items: the preliminaries and the builder's work.
- **Grand summary amounts.** The grand-summary bill lines are read by structure. Mapping each extracted bill group to its grand-summary line is not done yet; it is needed for a tender-structured summary page in the draft.
- **Next in my stream (M1/M3):**
  - map bill groups to the grand-summary lines and give the composer the structure-driven grand summary;
  - the canonical tender commitments snapshot (tender sum, figures and words, VAT treatment from structure, validity, security, completion, signatory);
  - the financial matrix, tracing first why `quality.py`'s existing rules missed the baseline anomalies;
  - the implied minimum tender sum when security is capped as a percentage.
- **Not done here:** no real PAVICON draft. The PAVICON records and the user's database are not in this environment, so the real-data run must happen on the product owner's machine.

## Specialist build 02 (cross-audit B01–B06)
This build resolves all six findings in ChatGPT's cross-audit; see `audits/M1_SPECIALIST_DEFECT_RESOLUTION.md`.
- **One commercial total.** The reconciled total is the QS run total, and the workbook gains a Grand summary sheet.
- **Approval enforces reconciliation.** QS approval refuses while critical or blocking reconciliation findings remain.
- **Bill hierarchy.** Sections → parent bills → the tender's grand-summary lines. On Nyamache, 18 sections fall into the 5 bills with no orphans.
- **Isolation.** The specialist adapter checks the workspace belongs to the organisation.
- **Worker-only extraction.** The bill is read by the worker, never during a request.
- **Preliminaries treatment.** Each obligation is payable, included in the rates, or left for the QS; an uncertain clause is never auto-priced.

Tests: QS 54; main app 117 on SQLite and on PostgreSQL.
