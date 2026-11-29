# STUDIO_ACCEPTANCE_FRAMEWORK

Every build is accepted against a permanent library of benchmarks and metrics, on **both** SQLite and Postgres, before
it is shipped. A build that lowers a metric on any benchmark is a regression, whatever else it adds.

## How a build is verified
1. `python3 -m pytest -q` on SQLite (default) — all pass.
2. The same suite against Postgres (`DATABASE_URL=postgresql+psycopg://…`) — all pass. Added in 1.8.3 after two Postgres-only crashes.
3. The benchmark tests for each benchmark below.
4. For releases that change a document: compose the draft for each benchmark and run the PDF auditor (once built). Look at the pages.
5. Deterministic stages: two runs give identical output (asserted in tests). AI stages: run-to-run comparison report (`quality.py`).

## Benchmark library

| Benchmark | Fixture | What it tests | Status |
|---|---|---|---|
| Kajiado Modern Market | `tests/fixtures/kajiado_p33_40.json`, `tender*.txt`, company fixtures | MR-labelled requirements, technical register, forms, instances, evidence, QS, technical, submission | In suite |
| **Nyamache Level IV Hospital** | `tests/fixtures/nyamache_tender_pages.json.gz` (330 pages), `nyamache_draft_v1_pages.json.gz` (the 1.8.3 draft) | Numbered S/No mandatory table, marks summary, personnel and equipment lists, contradictions, space-stripped text, extensive BoQ | In suite (requirements, clarifications); forms/BoQ/PDF audit pending |
| Simple supply tender | — | Short forms, no BoQ | To add |
| Road construction | — | Civil works, equipment, QS | To add |
| International | — | Currency, foreign bidders | To add |
| Joint venture | — | Several companies qualifying together | To add |
| Scanned tender | — | Image-only pages, transcription | To add |
| Tender with addenda | — | Versioning, impact on bids | Partial (tests use synthetic addenda) |
| Contractor without a profile | — | Individual-document intelligence | Partial |
| Incomplete company records | — | Honest gaps, specific requests | Partial |
| Multiple-company organisation | — | Isolation, permissions, aggregates | In suite (`test_zbuild81_org.py`) |

## Metrics (targets from the mission; measured value where known)

| Metric | Target | Measured |
|---|---|---|
| Mandatory requirement recall | 100% on benchmarks | Nyamache 16/16 (1.8.4; was 0/16 in 1.8.3) · Kajiado in suite |
| Technical categories recall and pass mark | 100% | Nyamache 8/8, 100 marks, 70% (1.8.4) |
| Contradictions surfaced | All seeded/known | Nyamache: 5 of 5 named in the review, plus 3 more |
| Required form detection | 100% | Nyamache: PER-1 missed (1.8.3 draft) → 16 of 16 templates located (1.9.0) |
| Duplicate canonical forms | 0 | Nyamache 1.8.3 draft: 4 → 0 in the form register (1.9.0) |
| Forms not in the tender | 0 | Nyamache 1.8.3 draft: 1 (EPF Common Fund) → rejected (1.9.0) |
| Form instance coverage | 100% of required instances | Nyamache 1.8.3 draft: 1 of 11 PER-2, 1 of 8 EQU → 11 of 11, 8 of 8, PER-1 (1.9.0) |
| Unsupported factual answers | 0 | Not measured end to end |
| Cross-entity contamination | 0 | Guarded by `binding.py` / `integrity.py`; not measured on Nyamache |
| Financial schedule integrity | All anomalies flagged | Nyamache FIN-3.1: 0 of 5 anomalies flagged (1.8.3) |
| BoQ: descriptive rows priced | 0 | Nyamache: preliminaries particulars priced (1.8.3) |
| BoQ arithmetic and summary reconciliation | 100% | Nyamache: bill summary 0.00 against priced elements (1.8.3) |
| Compliance index completeness | Every requirement listed | Nyamache 1.8.3: 1 row; 1.8.4: 42 requirement rows (16 mandatory, 7 scored, 8 equipment, 11 personnel; to verify on a recomposed draft) |
| Company data isolation | No cross-company access | In suite (UI and API) |
| Repeatability | Identical results across runs | Deterministic readers asserted identical |
| False positives | Measured, kept low | Clarifications on Kajiado pages 33–40: 0 (asserted in tests, 1.8.4) |

The numbers marked "1.8.3 draft" are counted from the actual PDF produced on the owner's machine; they are the baseline
the next builds must improve.
