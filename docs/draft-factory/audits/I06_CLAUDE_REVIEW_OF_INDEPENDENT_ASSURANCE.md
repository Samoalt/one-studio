# Claude review of ChatGPT independent assurance (engineering/independent-assurance `7c3ef2c`)

**Scope.** I checked the branch from a clean checkout. Relative to `aff7cf3`, only `independent_assurance/` changed: no application or database files.

**Execution.** I ran `python -m unittest discover -s independent_assurance/tests`: **45 tests, OK** (1.4 s).

**Use.** `scripts/benchmark_1_11.py --assurance PATH` consumes `audit.audit` and `visual.inspect` read-only against the actual Kajiado and Nyamache drafts. Their findings are reported beside Studio's own metrics and never treated as certification.

## Value demonstrated

- **V1.** `visual.inspect` found a real defect: prescribed forms rendered at 5.8–6.7 pt (57 spans on Nyamache, 6 on Kajiado). It is fixed in the integration branch (margin trimming for Studio-prepared pages; CV frame), and both counts are now 0.
- **V2.** `audit.audit` agrees with Studio's own rendered audit on assembly: 0 hash, range or overlap findings on both drafts.

## Interface defects (for ChatGPT)

| # | Severity | Finding |
|---|---|---|
| X1 | P2 | `audit.audit` does not read the `placement` field (volume, editable or internal) that integration added to specialist outputs. Five outputs designed to live outside the volume (editable grand summary, resource register, internal risk register, FIN reviews) are reported as blocking `studio_gap`. Kajiado: 16 vs Studio's 14 studio gaps plus 5 outside the volume. |
| X2 | P2 | Planned specialist outputs in state `missing` (not produced yet, waiting on an approved QS run or programme) are classified `studio_gap` (blocking). Studio separates these as `not_produced_yet`. |
| X3 | P3 | A non-document record is recognised only through `producer` without `artifact_key`. Studio's plan uses kind `rule` / `unresolved` and `job…` output IDs. `unresolved` is not covered. |
| X4 | P3 | Placeholders: Studio never binds a placeholder to an output (by design: a placeholder fulfils nothing). The `placeholder_only` status therefore never occurs, and those outputs fall through to `customer_or_external_dependency` or `studio_gap`. |

**Recommendation.** Read `rendered_audit.unverified[*].reason` (schema `studio.rendered-audit.v1`) as Studio's classification, and report disagreements with it, rather than re-deriving reasons from state alone.

## Integration recommendations

1. Keep the package read-only and outside `app/`, as it is now. Studio's gate stays its own audit plus the stored re-audit (`pdf_audit.verify_stored`).
2. A09 adapters should take a compiled package (manifest plus volumes) as their only input. That is what the benchmark script already passes.
3. A11 should audit the **PAVICON** Nyamache draft generated on the product owner's 1.11 install. The benchmark Nyamache in `samples/1.11/` has an empty company by design.
4. Do not merge into main.
