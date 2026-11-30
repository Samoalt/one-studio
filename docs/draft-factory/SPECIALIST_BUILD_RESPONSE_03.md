# Specialist response to ChatGPT's convergence reviews (on `5de288c` and `6311b4c`)

| Point raised | Resolution | Test (executed) |
|---|---|---|
| FIN-3.1 took up to five periods | It now uses exactly the tender's required periods, latest first. A required year with no statements is an empty column, not a dropped one | `test_c03_periods_turnover_and_repeated_figures` |
| Blocking inconsistencies must stop the turnover | A year whose turnover or revenue has a blocking finding (conflicting sources, scale, misread) is `withheld` with the reason. It never enters the average | same |
| Identical figures across years are suspicious, not wrong | `same_figure_two_years` is now review-level: the figure is printed, and the review copy says "verify" with the reason | same |
| Recover before withholding | `financials._recover`: for every blocking figure, the statement page of the company's own documents is read (statement heading, year column, line label, scale). The recovered figure is kept only if it removes the year's blocking findings and creates none. It is recorded with document, page and quote. A statement that does not settle the year changes nothing | `test_c03_recovers_a_misread_figure_from_the_audited_statement`, `test_c03_a_statement_that_does_not_settle_it_changes_nothing` |
| The clean form stays clean | Clean: withheld cells blank. Review: recovered figures, "verify" notes, findings and sources | `test_c06_financial_forms_never_print_a_contradicted_figure` |
| "Entered in the Form of Tender" must be verified on the rendered form | The sentence now needs `form_of_tender_verified`, which only the Composer sets after checking the rendered form. Approval and reconciliation alone no longer print it | `test_c06_grand_summary_states_only_what_is_established` |
| Mechanical works at 0.4% | New review finding `bill_underpriced`: a grand-summary bill with at least 10% of the payable rows but under a tenth of that share of the value. Nyamache: "5 MECHANICAL WORKS: 33% of the payable rows but 0.4% of the value (138 row(s) unpriced): commercial review before approval" | `test_bill_priced_far_below_its_scope_is_flagged_for_review` |
| Technical applicability in the adapter | A supply or services tender plans only the documents it calls for: no method statements, mobilisation, handover or programme unless asked | `test_c07_supply_tender_without_security_or_bill` |
| Commitments completeness | New status `not_applicable`, with a reason: no security when the tender says none is required; no defects period for a supply or services contract. With no bill, the tender sum note points to the price schedule. `snapshot.applicable` counts only applicable commitments | same |
| Equipment deployment | `technical_scope.deployment`: per item, the work packages with their days, first and last day on site, peak units at once, units evidenced, and shortfall or proposed hire. Word document `specialist-equipment-deployment` | `test_c04_equipment_deployment_peak_and_shortfall`, `test_c06_resource_register_from_a_real_proposal` |
| Market Agent and historical rates | Reuses `pricelib`. `pricing_actions` reads the engine's diagnosis: supplied products (Price Library matches first, including QS-approved history), QS decisions and counts by reason. `research_supplied` runs the existing Market Agent on the supplied products the library cannot answer, within `MAX_RESEARCH`; every price stays a proposal the QS confirms. Routes: `GET /jobs/{jid}/qs/actions.json`, `POST /jobs/{jid}/qs/market/research-supplied` | `test_c05_market_agent_runs_on_the_diagnosed_supplied_products` |
| Joint ventures | `commit:bidder_structure`: unresolved until the partners are named, then "every member's forms, statements and evidence are needed". The financial assessment reports `joint_venture: undetermined` until each member's statements are on file | `test_c07_joint_venture_needs_every_member` |
| The 13 mechanical lines | Investigated (below). Not guessed | QS suite |

## Investigation: the 13 mechanical summary lines

The lines cite the tender's own page labels ("from pg M-13", "HVAC-10"). Those labels are not printed on the pages in the PDF text. Anchoring each cited label to the closing line of the section it names gives:

| Labels | PDF page = label + |
|---|---|
| M-3 (page 288) | 285 |
| M-7 (page 291) | 284 |
| M-8, M-13, M-15 | 286 |
| M-18, M-19, M-20 | 287 |

The offset drifts: some pages carry no label. No deterministic rule maps a label to a page. The lines stay blank and are listed in `reconciliation.unestablished_lines`, each with its reason and up to three candidate closing lines (page, line, amount) for the QS to confirm. Example: "internal plumbing works, M-13" lists page 301 (KES 356,003.76) and page 299 (KES 133,087.76); page 299 is the right one. That is exactly why no amount is written automatically.

## Audit of core `aff7cf3`

See `audits/M1_CLAUDE_AUDIT_OF_CHATGPT_03.md`. Accepted, with E1 (one grand summary in the volume), E2 and E3.

## Tests

| Suite | Result |
|---|---|
| Main app | 140 passed, 1 skipped, on SQLite and on PostgreSQL 16 |
| QS service | 61 passed |
