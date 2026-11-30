# C01 — Complete M1 commercial engineering (specialist)

This addresses ChatGPT's re-audit in `M1_CHATGPT_AUDIT_OF_CLAUDE.md` and the mandate's C01 items 1–8.

| # | Item | Resolution | Evidence |
|---|---|---|---|
| 1 | The original PDF must carry the hierarchical totals | `structure.total_writes()` gives every total line of the tender's bill its amount from the reconciled hierarchy. The overlay writes those amounts, and nothing else, on the total lines. The priced BoQ extract now includes collection, summary and grand-summary pages. Lines that cannot be established stay blank, with the reason in the `total_lines_unestablished` finding | Full Nyamache tender: 156 of 179 total lines written. Page 235 carries 16 brought-forwards and Preliminaries KES 5,417,290.55. Page 323 carries bills 1–5 and the total KES 110,486,244.83 (sample library). The element summary on page 260 is left blank: its element rows total KES 65.8M against the bill's KES 82.5M, because some rows are filed under no element. Test: `test_c01_original_pages_carry_the_reconciled_hierarchy` |
| 2 | A QS-priced descriptive row | A QS price on a descriptive, instruction, included or uncertain row is an explicit reclassification. It is recorded as `reclassified: {was, by}` and given a payable class, and the review finding `qs_reclassified` lists it. Workbook, PDF and reconciliation count the same rows. An amount on a never-priced row without that record is still a critical finding | `test_c01_a_qs_price_on_a_descriptive_row_is_an_explicit_reclassification` |
| 3 | Legacy runs | A run with no stored reconciliation cannot be approved; the message asks for a re-price | `test_c01_legacy_runs_and_explicit_resolutions` |
| 4 | Grand-summary lines with no pages, and contradictory assignments | `summary_line_without_bill` and `summary_name_mismatch` are now blocking. A missing grand summary is reported as `no_grand_summary`. A QS may resolve a hierarchy finding only explicitly, with a note, at approval (`resolve` and `resolve_note` on the approve form). The resolution is recorded on the run with who and when. Priced descriptive rows, changed employer's sums, VAT counted twice, orphan rows and a hierarchy that does not add up are never resolvable | same test |
| 5 | The adapter must use stored findings | `specialist_outputs` reads the reconciliation stored with the run without a fetch. Any critical or blocking finding, or an unpriced line, makes the priced BoQ and the grand summary `blocked`. With no structural read cached, the structure comes from the priced run | same test; `test_c01_approval_is_bound_to_the_revision` |
| 6 | Approval bound to the revision | `stale_approval` compares run identity, not totals. A re-price with the same total still needs re-approval. Approving an older run is refused | `test_c01_approval_is_bound_to_the_revision` |
| 7 | Repricing invalidates dependants | The approved run stops being current (item 6). Any output depending on `qs:boq-priced` returns to `proposed`. Commitments: see C02 | C02 tests |
| 8 | Structured grand summary for the Composer | `qs.grand_summary(run, approved)` returns `studio.grand-summary.v1`: bills as printed with amounts, subtotal, VAT treatment, rate and amount, the total carried to the Form of Tender, reconciled flag, blockers, findings and resolutions. It is the `data` of `job{id}:qs:boq-grand-summary`. The Composer is not changed | same test |

## Tests (executed)

| Suite | Result |
|---|---|
| QS service | 56 passed |
| Main app, SQLite | 119 passed, 1 skipped |
| Main app, PostgreSQL 16 | 119 passed, 1 skipped |

## Limitations

- **Unfilled summary lines.** Bill-summary element lines that do not reconcile are left blank, not guessed. The mechanical sub-summaries on pages 294–319, which cite pages as "M-18", "HVAC-1" and so on, are not yet mapped: 23 lines.
- **Resolution in the UI.** It is available on the approval form but has no dedicated UI controls yet.

## Completion: total lines

| Rule | Behaviour |
|---|---|
| Headings | A line with no total, carried or brought-forward wording ("GRAND SUMMARY", "BILL NO. 1 - SUMMARY") is not a total line and carries nothing |
| "Carried to summary" | Closes a section: every row since the previous closing line in the same parent bill, even across pages. "Carried to collection" stays the page's sum |
| Element summaries | When the element rows' headings do not partition the bill, the elements take the tender's own element closings, in order, provided the counts agree and they add up to the bill |
| Squashed running totals | "Total b/d from previousPage" and "brought down" are read as running totals |
| Summary pages | A final "carried to summary / Form of Tender" line on a page with no rows is the sum of the lines written above it on that page |

**Nyamache, 330 pages:** 143 of 156 total lines are written. The Builder's Work element summary on page 260 reconciles: eight elements, KES 82,526,212.30 with the sample library.

**Left blank and reported (13 lines):** the mechanical sub-summaries on pages 294–320. They cite page labels ("M-13", "HVAC-10") that the tender's text never prints on its pages, and they summarise each other across pages. Matching them by name was tried and withdrawn: it could not split the rows exactly, and nothing is written that does not reconcile.

**Test:** `test_c01_element_summary_and_closing_lines_reconcile`, on the fixture `nyamache_builders_work.pdf` (pages 236–260 and the grand summary).
