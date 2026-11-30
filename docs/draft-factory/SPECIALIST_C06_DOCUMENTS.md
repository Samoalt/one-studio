# C06 — Specialist documents (first increment)

`app/specialist_docs.py` turns the specialist records into professional, editable Word documents, data first.

| Call | Returns |
|---|---|
| `data(job_id, org_id)` | The content of every document, from the records (C01 grand summary, C02 commitments, C03 financial schedules, C04 scope) |
| `docx(key, content, mode)` | Word bytes. `clean` is for the draft; `review` adds every reason and source |
| `documents(job_id, org_id, mode)` | Every document with its artifact key and content hash |
| `GET /jobs/{jid}/specialist/{key}.docx?mode=clean\|review` | One document as a Word file |
| Specialist outputs `job{id}:documents:{key}` | The artifact key the Composer places, e.g. `specialist-grand-summary`; it places the document and does not rebuild it |

## The documents

| Key | Content | Clean-document rules |
|---|---|---|
| `grand-summary` | The tender's own bills as printed, subtotal, VAT as the tender treats it (added at a rate, or "VAT inclusive"), the total carried to the Form of Tender | The amount in words, and the sentence "the total above is the amount entered in the Form of Tender", appear only when the tender sum is approved **and** the bill reconciles. Otherwise neither appears; the review copy says why |
| `fin-3.1` | Actual years as columns (never "Year 1") | A figure a check has withheld prints as a blank; the review copy gives the reason and the sources (document and page) |
| `fin-3.2` | Construction turnover per year and the average | Revenue is never printed as construction turnover; no average unless every required year is established |
| `procurement` | Long-lead items, the bill lines, the work package that installs them, its start day, whether it is critical | Lead time: "To be confirmed by the supplier". Only for works tenders |
| `resources` | People (selected or available); plant (claimed, evidenced, status); additions to be acquired | — |
| `risk-register` | Only risks Studio has established, each with its effect and action: commitments in conflict, financial findings, the bill not reconciling or not priced, critical long-lead items, a programme longer than the time for completion, plant claimed without evidence | — |

## Samples (`docs/draft-factory/samples/`)

| File | What it shows |
|---|---|
| `grand-summary-nyamache-approved-sample.pdf` | The Nyamache five bills and the reconciled total (sample library), as it prints once approved. The amount in words in this sample is illustrative; the real one comes from `commit:amount_in_words` |
| `fin-3.1-baseline-figures-review.pdf` | The baseline draft's figures: every contradicted figure withheld, with its reason |
| `risk-register-baseline-figures.pdf` | The register for the same figures |

## Tests (executed)

| Test | Covers |
|---|---|
| `test_c06_grand_summary_states_only_what_is_established` | No claim or words before approval; both after; the route |
| `test_c06_financial_forms_never_print_a_contradicted_figure` | Withheld figures, actual years, revenue not printed as turnover, review sources |
| `test_c06_every_document_renders_and_is_isolated` | Every document renders; repeatable hashes; organisation isolation; adapter artifact keys |
| `test_c06_resource_register_from_a_real_proposal` | Built from a drafted road proposal |

Main app: 132 passed on SQLite and on PostgreSQL.

## Next

- **Composer.** Placing these documents needs the Composer to take the `specialist-*` artifact keys (core). Until then they are downloadable from the workspace.
- **Programme document.** It stays the engine's (`technical-programme` plus `technical-gantt`).
- **Equipment deployment schedule by period.** To follow.
