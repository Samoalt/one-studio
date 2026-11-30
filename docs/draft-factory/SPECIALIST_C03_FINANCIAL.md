# C03 — Financial Intelligence Engine (specialist)

## The investigation: why the existing Financial Examiner did not protect the baseline Nyamache draft

The baseline draft's FIN-3.1 (page 26) printed these figures (`tests/fixtures/nyamache_draft_v1_pages.json.gz`):

| | Year 1 | Year 2 | Year 3 |
|---|---|---|---|
| Total assets | 330,067,569 | 556,676,289 | 619,453,511 |
| Total liabilities | 101,766,705 | 53,248,924 | blank |
| Net worth | blank | 510,717,301 | 715,881,971 |
| Current assets | 337,309,077 | 402,096,748 | 619,453,511 |
| Current liabilities | 101,766,705 | 53,248,924 | 81,621,037 |
| Profit before tax | 306,645,451 | 306,645,451 | 291,221,420 |
| Operating cash flow | blank | 53,248,924 | blank |

The PDF metadata says Build 6, which already had the examiner (`quality.financial_examiner`).

**What was established:**

1. **The examiner's rules are sound on these figures.** Loaded as FIN-3.1 answers from our own template, the unchanged examiner flags:
   - current assets above total assets in Year 1;
   - assets not equal to liabilities plus equity in Year 2;
   - total assets equal to current assets in Year 3.

   The clean renderer then prints a blank in those cells (`exports.Renderer.answer`). Reproduced in `test_c03_why_the_existing_examiner_let_them_through`.
2. **So the figures that printed were not flagged when the draft was made.** The examiner runs after every field resolution (`preparation.resolve_fields`). It deliberately skips any answer a person edited or approved (`customer_edited`), and gives no other signal. The test shows that an edited Year 1 prints its contradictory assets unchanged.

   Whether this caused the baseline, or whether answers changed after the examiner's last run, cannot be decided without the product owner's database. The `diagnose` command below decides it on the real workspace.
3. **Six anomalies had no rule:**
   - equity above total assets when liabilities are missing (Year 3);
   - a figure repeated across years (profit before tax);
   - one figure given for two measures (operating cash flow = total liabilities, Year 2);
   - year labels never bound ("Year 1", "Year 2", "Year 3");
   - revenue printed as construction turnover (FIN-3.2 amounts equal total revenue);
   - an average over fewer years than required (Section III table: KES 1,211,366,768 over two years).
4. **Findings lived on form answers only.** The Section III evaluation table (draft page 14, now excluded by the form register) showed the same figures shifted by one cell, unchecked.

## The engine (`app/financials.py`)

| Function | What it does |
|---|---|
| `matrix(s, company_id)` | Returns `studio.financial-matrix.v1`, built on `binding.periods` (the existing merge of every document's figures per year: two sources that disagree are a conflict with no value). Per period and metric it gives the value, the state (`verified`, `quote_checked`, `extracted`, `conflicting`, `scale_unclear`), the statement, and every source with fact, document, page, quote, method, review state and scale. It applies the examiner's rules plus the six new ones, before any form, independent of who edited a form. Ratios (current ratio, working capital, debt ratio, PBT margin, net worth calculated) use consistent figures only |
| `requirements(s, tender)` | The tender's years of statements, minimum average annual construction turnover with its years, and financial resources. Read deterministically; a blank "[insert amount]" is reported as not stated |
| `assess(s, job)` | The matrix with the tender applied: the periods used and the turnover per year. Construction turnover is used only when evidenced; otherwise the year is "revenue only, unconfirmed", with no value. The average is computed only over the full required years. Each check gives pass, fail, undetermined or not stated, with the reason |
| `schedule(assessment, family)` | The data contracts. **FIN-3.1:** actual years as columns, latest first; every cell with value, state, sources and a withheld reason (a figure with a blocking finding is withheld, never printed as verified). **FIN-3.2:** turnover rows and the average, or the reason it is withheld. **FIN-3.3:** the requirement and working capital; sources of finance come from the evidence register. **FIN-3.4:** declares its source is ongoing projects |
| `diagnose(job_id)` | Every financial answer of a live workspace: value, state, whether a person edited it, the examiner's last trace, and agreement with the matrix |

It is exposed as the specialist outputs `job{id}:financial:financial-matrix` and `job{id}:financial:fin-3.1` to `fin-3.4` (state `blocked` while figures are withheld), and as `GET /jobs/{jid}/financials.json`. ChatGPT owns binding these into the forms; the forms should read `schedule()` rather than interpret statements.

## Tests (executed)

| Test | Covers |
|---|---|
| `test_c03_baseline_figures_every_anomaly_before_any_form` | Every anomaly the review saw is found from the facts. Revenue is never turnover. FIN-3.1 carries actual years, withholds contradictory figures with the reason, and keeps sources with pages |
| `test_c03_why_the_existing_examiner_let_them_through` | The reproduction above, and the diagnosis |
| `test_c03_conflicting_statements_scales_and_qualification` | Two statements disagreeing on 2024 assets: conflicting, no value, both sources. Figures in KES '000 against shillings. The tender's 650M minimum over 3 years passes on evidenced construction turnover. Years stay undetermined while a conflict is open |

Full suites: 124 passed on SQLite and on PostgreSQL. QS service: 56 passed.

## For the product owner: decide point 2 on the real Nyamache workspace

```
docker compose exec app python -m app.financials <workspace id>
```

The workspace ID is the number in the address, `/jobs/<id>`. Look at the `summary` at the end of the output:
- `customer_edited` counts answers the examiner left alone;
- `disagree_with_matrix` counts printed figures that differ from the Company Master's.

## Limitations

- **Form binding.** Binding the contracts into the FIN forms is the core stream's; until then the forms still read answers.
- **Statement types.** Audited and management accounts are not yet told apart: both are sources, and a disagreement is a conflict.
- **Foreign currency.** Conversion is not in the matrix. FIN-3.2's existing per-year exchange-rate fields stay with the forms.
