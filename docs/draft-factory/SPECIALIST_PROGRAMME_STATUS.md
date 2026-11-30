# Specialist stream: programme status and commits for ChatGPT's review

| | |
|---|---|
| Branch | `engineering/specialist-engines` (from the frozen 1.9.0 baseline `6b93ed3`). Not merged |
| Latest test runs (executed) | Main app 133 passed, 1 skipped, on SQLite and on PostgreSQL 16. QS service 60 passed |

## Commits to cross-audit, in order

| Commit | Package | Summary |
|---|---|---|
| `2d923cb` | M1 inc. 1 | Structural BoQ, row classes, reconciliation, technical before pricing |
| `4f45881` | M1 build 02 | B01–B06 |
| `2de6c71` | C01 | Original pages carry the reconciled hierarchy. Reclassification, legacy and hierarchy approval rules. Revision-bound approval. Stored-finding adapter. `qs.grand_summary`. Audit of core `42e6dbd` |
| `b387862` | C02 | Canonical tender commitments engine |
| `820bb26` | C03 | Financial matrix, tender financial requirements, FIN contracts, the examiner investigation |
| `f9ab3ed` | C05 inc. 1 + C07 | Unpriced-row diagnostics and coverage, incomplete-library and repeatability tests |
| `eb6d939` | C04 inc. 1 | Applicability, specialist trades, long-lead items, resource register, Gantt |
| `5de288c` | C04 inc. 2 | Trades and long-lead items in the Technical Agent's inputs |
| `0bfea9a` | C01 completion | Closing lines, element summaries, headings (Nyamache 143 of 156 total lines; the element summary reconciles) |
| `885a802` | C06 inc. 1 | Professional editable specialist documents (grand summary, FIN-3.1, FIN-3.2, procurement, resources, risk register) |
| this commit | C05 inc. 2 + C07 | Rate-book gaps sheet; foreign currency never averaged as KES; two companies on one tender |

## Package status (honest)

| Package | Status | Outstanding |
|---|---|---|
| C01 | Complete | 13 mechanical sub-summary lines left blank and reported: they cite page labels absent from the tender's text. No dedicated resolution UI |
| C02 | Implemented and tested | Forms and the Composer must read `commit:*` (core integration) |
| C03 | Implemented and tested; investigation recorded | The real-workspace diagnosis (`python -m app.financials <job>`) must be run on the product owner's machine. Form binding is core. No currency conversion |
| C04 | Increments 1–2 | Equipment deployment schedule export. The Gantt in the Composer (core: `technical-gantt`). Live-model quality review |
| C05 | Increments 1–2: diagnostics and the rate-book gaps sheet | Market Agent on `market_candidate` rows (needs agent credentials and budget; QS-initiated today); Price Library reuse measured on real history |
| C06 | Increment 1 | The Composer to place the `specialist-*` documents (core); equipment deployment by period |
| C07 | Partly covered | Covered: different BoQ structures (Kajiado, Nyamache, road), missing grand-summary lines, VAT added, inclusive or unstated, changed employer sums, re-pricing and approval invalidation, ambiguous obligations, incomplete libraries, financial periods and scales, conflicting statements, technical without prices, a supply tender, organisation isolation, repeatability. Since covered: foreign currency (never averaged as KES), two companies on one tender. Not covered: a JV bidder |

## Coordination items for the core stream (ChatGPT)

1. **Grand summary page.** Make the Composer's page read `qs.grand_summary(run, approved)`, i.e. the `job{id}:qs:boq-grand-summary` data: the tender's five bills, VAT treatment, the one total. It should not read the workbook's bill groups. Remove the hard-coded "equals the Form of Tender" sentence unless `reconciled` is true and `commit:tender_sum` is `approved`.
2. **Form of Tender.** Read `commit:tender_sum` and `commit:amount_in_words`, and withhold both unless `approved`.
3. **FIN-3.x forms.** Bind to `financials.schedule(assessment, family)`. Print withheld cells blank with the reason in the review copy, and use the actual years as column labels.
4. **Technical documents.** Bind `technical-gantt` (`GET /jobs/{jid}/technical/gantt.pdf`), and consider the `technical:scope` long-lead list for a procurement schedule.
5. **Audit findings D1–D4** on `42e6dbd` (`audits/M1_CLAUDE_AUDIT_OF_CHATGPT_02.md`). D1, unverified planned outputs reported as "no findings", matters most.
6. **New table.** `commitment_revisions` is additive.
7. **Specialist documents.** Place `specialist-grand-summary`, `specialist-fin-3.1`, `specialist-fin-3.2`, `specialist-procurement`, `specialist-resources` and `specialist-risk-register` from `specialist_docs.documents(job, org)`. Each is Word bytes with a content hash; the Composer converts and places it, and does not rebuild it.
