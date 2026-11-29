# STUDIO_BUILD_STATE

Current verified build and what is outstanding. Update this file with every build.

## Build 1.9.0 — draft engineering packages A and B (part) (30 Nov 2026)

**Verified:** 112 passed, 1 skipped (SQLite). New benchmark tests `tests/test_znyamache_forms.py` (5).

**What 1.9.0 changed**
- **Form register** (`app/form_register.py`, Mission 04):
  - every tender-level form is classified against the tender's own pages: bidder form, duplicate, evaluation table, reference, not in the tender, post-award, unselected alternative, or instrument;
  - it runs after reading a tender, before every preparation pass, when a bid is examined and when the Tender Master opens;
  - it is reversible and never overrides a person's choice.
- **Template locator** works on space-stripped tenders and prefers the page whose heading is at the top. Nyamache: 16 of 16 templates on the right pages (PER-1 p42, PER-2 p43, EQU p41, FIN-3.3 p52, Code of Ethics p69).
- **Instance compiler** (Mission 05) is fed from the requirement register when the AI criteria are empty. Nyamache: PER-1 ×1, PER-2 ×11, EQU ×8.
- **Draft plan** (`app/draft_plan.py`, Mission 03):
  - every requirement gets its planned outputs (form, original document, prepared document, commitment, instrument, rule);
  - each output has a state: ready, to confirm, needs you, third party, Studio gap, or blocked by a clarification;
  - it computes the coverage and readiness measures;
  - page: `/jobs/{id}/plan` (and `.json`).
- **Inventory:** `docs/DRAFT_ENGINEERING_INVENTORY.md`, against `docs/STUDIO_DRAFT_MISSION.md`.

**Known test-order quirk (pre-existing):** `tests/test_templates.py` run *before* `tests/test_pipeline.py` makes one pipeline test fail; the normal suite order passes. To be fixed.

## Build 1.8.4 — tender requirement and clarification registers (30 Nov 2026)

**Verified**
- Test suite: 107 passed, 1 skipped on SQLite. The 1.8.4 code passed the full suite on Postgres (106 at the time; the 7th benchmark test was added after).
- Benchmarks: Kajiado (in suite); Nyamache requirements and clarifications (`tests/test_znyamache_requirements.py`, 7 tests).

**Running on the owner's Mac:** 1.8.3 (update to 1.8.4 with `git pull` and `docker compose up -d --build`).

## What 1.8.4 changed
- **`app/requirements.py`** reads the tender's requirement register deterministically from its own text:
  - numbered S/No mandatory tables (as well as MR labels);
  - the marks summary with its total and pass mark;
  - the key personnel by qualification level and the equipment the scoring lists;
  - submission rules: electronic only, a handwritten BoQ, hard-copy security, serialisation, letterhead, power of attorney.

  It tolerates space-stripped text and re-spaces it for display.
- **`app/clarifications.py`** is the Tender Clarifications Register:
  - **What it finds:** contradictory security amounts and validity periods, a handwritten BoQ against electronic submission, physical delivery against electronic only, differing experience periods, mismatched personnel counts, and criteria the tender left blank.
  - **Evidence:** each item has its pages and quotes, plus the safe course.
  - **Release:** open critical items block release.
  - **Resolution:** recorded on the Tender Master with who and why.
- **Pipeline:** `evidence_intel.obligations` consumes the register. On Nyamache that means 16 mandatory requirements, 7 scored parameters, 8 equipment items and 11 personnel roles (one parameter, equipment, is itemised).
  - Automatic routing patterns tolerate missing spaces.
  - The compliance index shows each requirement's status where it is not yet answered in the document.
- **Tender Master page:** "What the tender requires" and "Tender clarifications" sections.

## Outstanding (from `STUDIO_CAPABILITY_REGISTER.md`, Nyamache defects 4–15), in the order they will be built

| # | Work | Module |
|---|---|---|
| 1 | ~~Form register~~ (done 1.9.0) | `form_register.py` |
| 2 | ~~Feed the Form Instance Compiler from the register~~ (done 1.9.0) | `instances.py`, `preparation.required_roles` |
| 3 | Technical proposal no longer gated on a complete priced BoQ (start from the BoQ structure; refresh when pricing completes) | `autocompile.py`, `technical_studio.py` |
| 4 | Financial schedule integrity checks; turnover from verified construction years | new checks in `quality.py` / `binding.py` |
| 5 | QS: preliminaries particulars and definitions classified as descriptive, never priced | `services/qs-boq/app/boq/extract.py`, `resolve.py` |
| 6 | QS: bill summaries filled from priced elements; grand summary in the tender's own structure; VAT treatment stated; implied minimum from "security ≤ x% of tender sum" | `qs-boq`, `submission.py`, `budget.py` |
| 7 | One authoritative tender sum in the Form of Tender, covering letter and grand summary; no "equals" claim unless true | `submission.py`, `document_design.py` |
| 8 | Handwritten-BoQ output: hand-copy worksheet and blank tender BoQ pages in the volume | `submission.py` |
| 9 | Independent PDF auditor: re-read the composed PDF against the register (index rows, duplicates, forms not in the tender, price consistency, blank mandatory fields) | new `assurance.py` |
| 10 | Typed company fields with sector check (nature of business) | `company_info.py` |
| 11 | Re-run Nyamache end to end twice; acceptance report against AC01–AC26 | `docs/` |

## Known limitations
- The live AutoBonds market feed has not yet been run (paging of `api.autobonds.co.ke` is unconfirmed).
- AI stages need `LLM_PROVIDER=openai` on the owner's machine; the build environment runs with the mock provider, so AI outputs are verified on the owner's runs.
