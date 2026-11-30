# C05 — QS pricing intelligence (specialist), first increment

## Existing cascade: inventoried and reused, not rebuilt

| Step | Where |
|---|---|
| QS decision | `resolve.Pricer._user`, with a recorded reclassification for non-payable rows (C01) |
| Employer's printed sums, kept exactly | `fixed` |
| Previously approved QS decisions | `learned`, via `kb.remember`. In the app, `pricelib.record_approved` keeps every QS-decided rate in the organisation's Price Library |
| Exact and normalised description and specification match | `match.Library` (`matched`) |
| Unit conversion | `converted` |
| Deterministic build-ups and recipes | `built_up` |
| Size or class scaling | `scaled` |
| Extra-over | `derived` |
| QS agent proposals with evidence | `services/qs-boq/app/agent`, `agent`: proposals only, accepted by the QS |
| Market research | `services/qs-boq/app/market`, `market`: supplier prices, expiring, never learned as QS decisions |
| Closest rate | `closest`: used, flagged for checking |
| Preliminaries and allowances policy | `policy` |
| Unresolved | `none` |

## This increment: say what every unpriced row needs

`structure.unpriced_rows()`, carried in every reconciliation as `pricing` and `unpriced`:
- **Coverage:** payable rows, priced, firm-priced, coverage % and firm %.
- **Per unpriced row:** the reason, the action needed, its grand-summary bill, and up to three candidate rates. The reasons:

| Reason | Meaning |
|---|---|
| `rate_book_gap` | No rate in a compatible unit |
| `too_far` | The nearest rate is too different |
| `market_candidate` | A supplied product (make or model, supply and install): run the Market Agent, then confirm |
| `qs_decision` | A preliminaries obligation, payable or included |
| `allowance_no_base` | An allowance with nothing to apply to |
| `percent_no_base` | A percentage with no sums above it |

The coverage figures and the counts by reason (`pricing`) also go into the app's run summary, so they reach `qs.grand_summary` and the specialist outputs.

**Nyamache, 330 pages, with the small sample library:**

| Measure | Value |
|---|---|
| Payable rows | 558 |
| Priced | 177 (31.7%) |
| Firm-priced | 73 (13.1%) |
| Unpriced: nearest rate too far | 312 |
| Unpriced: Market Agent candidates | 56 |
| Unpriced: allowances with no base | 9 |
| Unpriced: QS decisions | 4 |

The real coverage depends on the company's own rate book (for example the Costs Handbook), and is measured the same way.

**Fix found by the diagnosis:** three preliminaries clauses that mention attendance (pages 230–231) had been read as percentage lines. Long clause-like percentage rows now go through the preliminaries classifier.

## Tests (executed)

| Test | Covers |
|---|---|
| `test_c05_every_unpriced_row_says_what_it_needs` | Counts add up; every row has a reason, an action and a bill |
| `test_c07_incomplete_library_never_invents_and_runs_repeat` | With a one-rate library, nothing is invented and employer's sums are kept. Two identical runs give identical rows, classes, statuses, amounts, hierarchy, totals and total lines |

QS service: 58 passed.

## Not yet done (C05 continues)

- **Market Agent.** It is not yet run automatically on `market_candidate` rows; it needs agent credentials and budget, and remains QS-initiated.
- **Rate-book gap report.** No dedicated "gaps by trade and unit" export yet for rate-book completion.
- **Price Library reuse.** Not yet measured on real company history.
