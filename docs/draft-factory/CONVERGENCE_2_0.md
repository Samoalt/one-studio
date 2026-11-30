# ONE STUDIO 2.0: Product Convergence, record of the first engineering tranche

Branch: `convergence/one-studio-2.0`, created from `integration/draft-factory` (`68334aa` plus `356951a` and `ff4f23f`). It includes ChatGPT's `engineering/independent-assurance` up to `90fd20d`. `main` and every engineering branch are unchanged. It is not merged. Independent review and product-owner acceptance come first.

This record states what was established, what changed, what was measured, and what is still open. It is not an acceptance claim. The generated tender document remains the acceptance artifact. The real PAVICON drafts must be regenerated on the product owner's install (instructions at the end).

## 1. What the actual 174-page PAVICON draft showed (current implementation, established first)

The draft pack (`draft_1.zip`) was read in full: volume, manifest, production manifest, rendered audit and examiner. ChatGPT's bridge was also run on it. These are the root causes behind the visible defects; most are not "missing features".

| Visible defect | Root cause in the current implementation |
|---|---|
| No PER-1, no EQU (0/8), no CON-2; 22 Studio gaps | The live job still held the forms as discovered under 1.8 (`FORMFIN-3.1`, `FORMELI-1.1`…). The validated templates (PER-1, EQU, CON-2, FIN-3.x …) only applied at tender analysis or during an AI "Refresh intelligence". Regenerate with "re-apply form rules" (1.11) ran the instances and bindings, but never the templates or the form register. |
| FIN-3.1 still printed contradictory legacy figures | I01 binds the canonical financial matrix through template field hints (`fin:metric@year`). The un-templated FIN-3.1 had none. Same root cause as above. |
| `PER-2#structural_engineer`, `tenderers_eligibility_confidential_business_questi`, `entity:19`, `req:aa28…` printed in the contents and technical proposal | Titles used Studio's form codes. Technical prose (AI-written) used Studio's record identifiers, and nothing cleaned them before rendering. |
| MR04 "no CR12" while a CR12 sat on page 13 | The CR12 (a Business Registration Service letter, dated 6 Nov 2025) opens with an address block, so its type was never recognised. It was placed as part of the incorporation certificate. Its date was never read. |
| Grand summary 88.19 M, provisional | Pricing run 5 predates the structural engine (no reconciliation). It cannot be approved, but nothing told the QS why. |
| 160+ findings, customer and Studio defects mixed | No consolidation by responsible party. |
| No record of which code built the draft | The package carried no build commit or upstream revisions. |

## 2. What this tranche changed (commits on the branch)

| WS | Commit | Change |
|---|---|---|
| 1/8 | `ff4f23f` | Regenerate draft is permanent and needs no AI or approval; earlier revisions are kept. Each revision records its compile time, build, and the preparation, QS, technical and commitments revisions. Outdated drafts are flagged. Revision numbers match across screens. |
| 3 | `e4bf993` | **Deterministic refresh.** "Re-apply form rules (no AI)" now applies the validated templates, the form register, the instances and every binding, and carries customer edits to the template form. Legacy Nyamache forms give PER-1, 8 EQU, CON-2 and 11 PER-2. Tested with the AI disabled. |
| 5/6 | `5c8114a` | Internal identifiers never reach the tender: form titles use the tender's codes, and technical documents name people and requirements. The rendered audit flags any leak on a Studio page. |
| 8 | `4117c82` | The exact source commit is built into the image. It is recorded with the Company Master, tender, preparation, QS, technical and commitment revisions in every package (`review/provenance.json`) and in `/api/version`. A draft built by other code is flagged outdated. |
| 7 | `38a97a2`, `e4b9cbd` | ChatGPT's independent assurance (A01–A10, its own package) runs read-only on every package, with the original evidence bytes. Its report travels in the pack. It never gates or certifies. |
| 7/4 | `2d32318` | **Quality report per revision**, plus a **Quality & actions** tab: the six measures kept separate, and open items grouped into actions by who resolves them. Studio defects are never contractor tasks. The Pricing page explains a BoQ priced by the earlier engine and how to re-price it. |
| 2 | `deef3e0` | The CR12 is recognised inside the profile and dated "as at" its registry date, so MR04 reads "out of date" (6 Nov 2025 is more than six months before the 23 Nov 2026 opening), not "missing". Directors, secretaries, shareholders with their shares, the company number and the issued shares are read deterministically into the Company Master, with page and line. |
| 2/7 | `c7ec34e` | Company-level fields, facts and answers are exported read-only to the independent discovery check (A04). "Held but not used" becomes a Studio action; conflicting records become a contractor choice. |
| 3 | `994de29` | A tender's own personnel and equipment forms (KP-1, a CV form, an Equipment schedule) answer those requirements when the tender has no PPRA family. No family is invented, and no false gap is raised (Kajiado: 14 → 7). |

## 3. Measured (executed 30 Nov 2026 in the engineering workspace)

- **Application suite:** SQLite 157 passed and 1 skipped; PostgreSQL 16 157 passed and 1 skipped.
- **QS service suite:** 61 passed.
- **Independent assurance:** 57/57 passed.
- **Migration:** a 1.11.0 PostgreSQL database with data, initialised by this branch, keeps its data. There are no schema changes in this tranche; new facts are rows.
- **Test types:** all results are deterministic or use a mocked LLM. No AI-powered run was made here, and none is claimed.

**Benchmarks** (`scripts/benchmark_1_11.py`, drafts in `samples/2.0/`):

| Measure | Nyamache: real tender text, 1.8.3 baseline forms, deterministic refresh, empty company | Kajiado: fixture company |
|---|---|---|
| Requirement discovery | 42 (16 mandatory, 26 qualification) | 10 |
| Production planning | 42/42; 103 outputs | 10/10; 48 outputs |
| Document production | 34 produced; **Studio gaps 9, none of them forms** (was 22 PER-1/EQU/CON-2 in the PAVICON draft). The 9 are technical and QS outputs, absent because the benchmark has no priced BoQ or technical proposal | 12 produced; Studio gaps 7: second and third CV copies of the non-template CV form, plus QS and technical outputs |
| Information utilisation | 9/481 fields (empty benchmark company) | 60/88 |
| Rendered verification | 34 text-verified outputs; 0 assembly findings | 12; 0 |
| Submission readiness | Not ready (customer evidence and decisions) | Not ready |

`samples/2.0/nyamache-per1-equ-con2-fin31-after.png` shows the PER-1 (all 11 roles), EQU, CON-2 and FIN-3.1 pages that the PAVICON draft lacked.

## 4. Defect register, PAVICON Nyamache (before → status)

| # | Defect | Status | Owner |
|---|---|---|---|
| D1 | PER-1 missing | Fixed in code; appears after a Regenerate with "re-apply form rules" | Studio (done); product owner to regenerate |
| D2 | EQU 0/8 | Fixed in code (same) | same |
| D3 | CON-2 missing | Fixed in code (same) | same |
| D4 | FIN-3.1 contradictory figures | Fix path in code (template binding of the canonical matrix). **Must be checked on the regenerated PAVICON draft.** | Claude to verify on the PDF |
| D5 | Internal identifiers in contents and technical proposal | Fixed; the audit flags any leak | Studio |
| D6 | CR12 reported missing; shareholding unused | Recognised and read; shareholding facts added on refresh. The CR12 itself is out of date | **Contractor: obtain a CR12 dated within six months of opening** |
| D7 | Tax compliance certificate expired 11 Sep 2026 | Correctly reported | Contractor |
| D8 | Pricing run 5 is a legacy engine run | Flagged on the Pricing page | **QS: press Price BoQ again** (QS decisions are reused). Then Claude qualifies the structural run on the real BoQ |
| D9 | Technical proposal: organisation lists secretaries and directors as project personnel; 9 technical requirements not addressed | **Open.** Needs the technical generation to use the selected key personnel and the criterion-by-criterion assessment (WS5) | Claude |
| D10 | Mechanical summary page-label lines (13) | Open, QS decision (candidates listed) | QS |
| D11 | Form of Tender validity blank while the glance shows 120 days | Expected to fill via the validated Form of Tender template. **Check on the regenerated draft** | Claude to verify |
| D12 | Personnel names and evidence for 11 roles | Customer dependency (now one grouped action) | Contractor |

## 5. Cross-audit notes for ChatGPT (independent assurance)

- **Run on the real PAVICON pack:** 22 blocking findings (the same 22 Studio gaps) and 1,040 review items. Assembly is consistent with Studio's own audit. The `outside_volume` handling (earlier X1) is fixed on their side.
- **A04 utilisation on Kajiado:** 15 of 21 company-level fields are `unsupported_attribute`. The closed alias dictionary lacks Studio hints such as `company.country_of_registration`, `company.year_of_incorporation`, `company.email` and `company.telephone`. Recommendation: extend the aliases, or accept Studio's `company.*` hint names as canonical.
- **Adapter limitation:** the export covers company-level fields only. Person, equipment, project and financial scoping (entity, period, currency, scale, basis) is not exported yet. This is stated in every report.
- **Not integrated yet:** the A05 document families (only appropriate as supplementary documents), the A10 laboratory runner against isolated workspaces (WS8), and field-region expectations (A03).

## 6. Still open in the programme (this tranche did not do these)

- **WS1:** a single enforced production contract. Each artifact now declares its revisions in provenance, but approvals are not yet invalidated per dependency.
- **WS3:** instances of non-template per-person forms (Kajiado CV-2); project and JV instances; qualification-package documents (project sheets, equipment records).
- **WS4:** qualification of the structural QS engine on the real Nyamache BoQ. This requires the re-pricing on the product owner's install. Also the Market Agent and Price Library in QS review.
- **WS5:** technical generation from selected personnel and evaluation criteria, and an indicative criterion scorecard (D9).
- **WS6:** inline editing bound to records, stamps and signatures, and selective regeneration.
- **WS8:** the eleven synthetic scenarios through isolated workspaces, positive and negative execution tests, addenda, scanned evidence, and AI-powered runs.

## 7. Installing this branch (migration-safe) and rolling back

Run each command one at a time in the project folder (`~/Documents/GitHub/one-studio`):

1. Back up the database first:
   `docker compose exec -T db pg_dump -U studio studio > backup-before-2.0-convergence.sql`
2. Check the backup is not empty (the size should be more than 0):
   `ls -lh backup-before-2.0-convergence.sql`
3. Fetch the new branch:
   `git fetch origin`
4. Switch to it:
   `git checkout convergence/one-studio-2.0`
5. Rebuild and restart:
   `docker compose up -d --build`
6. Check the version. It should show `"commit"` starting `994de29` or later:
   `curl -s localhost:3200/api/version`

Then in Studio:

1. **Pricing:** press **Price BoQ** with the same rate book and document. Your QS decisions are reused.
2. **Submission Studio:** tick **Re-apply form rules first (no AI)**, then press **Regenerate draft**.
3. Open **Quality & actions** and download the draft. Send the PDF and the draft pack for audit.

To roll back:

1. `git checkout integration/draft-factory`
2. `docker compose up -d --build`
3. If needed, restore the backup: `docker compose exec -T db psql -U studio studio < backup-before-2.0-convergence.sql`

The deterministic refresh changes the job's forms: the validated templates replace the legacy forms. The legacy forms are kept with status `duplicate`, not deleted, and customer edits move to the template form. Restore from the backup if you need the exact earlier state.
