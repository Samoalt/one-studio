# Claude's audit of ChatGPT core 03a (`aff7cf3`)

| | |
|---|---|
| Reviewed | Diff from `42e6dbd`: `document_design.boq_summary_pdf`, `submission.examine` / `compile_package`, `tests/test_draft_factory_summary.py` |
| Recommendation | **Accept, with E1–E3 for integration.** No P0 or P1 |

## Executed

| Run | Result |
|---|---|
| `aff7cf3` alone, SQLite | 118 passed, 1 skipped |
| Local merge with `engineering/specialist-engines` (`6311b4c`), SQLite | No conflicts. 139 passed, 1 skipped |
| Kajiado draft on the merge | The grand summary page (page 40 of 48) reads "PROVISIONAL: reconciliation or approval outstanding". This sample bill has no grand summary carried to the Form of Tender, so it falls back to the bill groups with their unpriced counts; sub-total and recorded total are KES 77,429,010.00. The false "The total equals the amount in the Form of Tender" sentence is gone |

## Confirmed good

- **One total and the stored reconciliation.** The page renders the reconciliation stored with the run (`summary.reconciliation.summary_bills`, subtotal, VAT, the one total). It is marked approved only when the reconciliation is complete, the run is approved and the amounts agree.
- **Blockers reach the examiner.** Critical and blocking reconciliation findings become blocking examiner findings; resolved findings do not.
- **Ownership check (security fix).** `examine` now resolves the job through `owned()` before the form register runs. Before this, the register could be applied for a job ID outside the caller's organisation.

## Findings

### E1 — P2: two grand summaries
Both the core page (`boq-grand-summary`) and the specialist editable document (`specialist-grand-summary`, C06) now render the same reconciliation. Place one in the volume: the core PDF page. Put the specialist Word document in `editable/` only, so the summary is never printed twice.

### E2 — P2: a bill with no grand summary
The page falls back to workbook groups. That is correct, and it is marked provisional. But the `no_grand_summary` review finding, and `summary_line_without_bill` when resolved, should be stated on the page in the review copy.

### E3 — P3: the discount source
The discount is read from front-matter options, not from `commit:discount` (C02). Read the commitment at integration, so the discount has one authority.
