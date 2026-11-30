# M1 — Claude's independent audit of ChatGPT's core stream

| | |
|---|---|
| Reviewer | Claude (specialist stream) |
| Branch reviewed | `engineering/draft-factory-core` |
| Commits reviewed | `46fe6ff` (M0 contracts), `8d8e19e` (M1 core increment 1) against baseline `6b93ed3` (1.9.0) |
| Files inspected | `app/production_manifest.py`, `app/pdf_audit.py`, `app/draft_plan.py` (diff), `app/submission.py` (diff, plus `section_inputs`, `render_inputs`, `compose`, `compile_package`), `app/preparation.py` (helpers called), `tests/test_draft_factory_m1.py`, `docs/draft-factory/*` |
| Recommendation | **Conditional acceptance as a foundation.** Not acceptance of production or rendered coverage: A1 and A2 block M1 acceptance |

## Tests actually executed

| Run | Result |
|---|---|
| Full suite at `8d8e19e`, SQLite | 114 passed, 1 skipped (the 112 baseline tests plus ChatGPT's 2 new tests) |
| Full suite at `8d8e19e`, PostgreSQL 16 (fresh database) | 114 passed, 1 skipped |
| Kajiado draft package (`test_kajiado_draft_package`) with a probe reading `review/production-manifest.json` and `review/rendered-audit.json` from the generated zip | See A1 and A2 |
| Same package at `6b93ed3` | Same 28 artifacts with identical titles, so no regression in what is placed |

ChatGPT's record says it executed no tests. They now have been executed, and they pass.

## Verified good

- Every helper the new code calls exists in 1.9.0: `latest_responses`, `form_applicable` and `first_role_slug` in `preparation.py`.
- `main` is untouched. The release gate is unchanged. The review JSON files stay out of the submission volume.
- A generic fallback is now typed `unresolved` and no longer counts toward planning coverage. The Nyamache plan test still reports 100%, so Nyamache has no unresolved fallbacks.
- One form satisfying several requirements gets one output ID. Requirement-to-form binding is explicit.
- The PDF auditor reopens the rendered bytes. It detects replaced text, missing artifacts, overlapping ranges and duplicate placement. It marks image-only pages unverified rather than verified, and never counts placeholders as verified.

## Findings

### A1 — P1: production and rendered coverage are 0 on the only integration package
The probe on the generated Kajiado zip:

| Measure | Value |
|---|---|
| Planned outputs | 43 (24 originals, 10 forms, 5 generated, 2 unresolved, 1 rule, 1 instrument) |
| Artifacts in the draft | 28 (11 technical, 9 qualification, 5 mandatory, 2 pricing, 1 security) |
| Artifacts bound to an output ID | **0** |
| Text-verified output IDs | **0** of 43 |
| Audit findings | none |

Only forms are bound, and this package has no forms. The evidence parts already carry `requirement_keys` and exact `(document_id, pages)`. The plan's `original` outputs use that same identity, so binding them is a lookup and needs no new mechanism. Until it is done, `rendered-audit.json` lists every planned output as unverified, and it cannot yet say whether planned content is in the PDF.

**Resolution:** bind evidence parts by `(document_id, pages)`. Bind specialist parts by `artifact_key`: the specialist outputs adapter supplies these (`technical-*`, `priced-boq`, `boq-grand-summary`; see `M1_SPECIALIST_BUILD.md`). Then assert non-zero verified output IDs on Kajiado.

### A2 — P1: the new form routing has no integration test
`data['forms']` is empty in the Kajiado package, at 1.9.0 and at `8d8e19e` alike. The changed branch of `section_inputs` is therefore never executed by an integration test. That branch places forms only through `requirement_keys` when a production plan exists, and it is the main behavioural change in the commit. Only `bind_forms` is unit-tested.

**Resolution:** add a package test with prepared forms, for example the Nyamache register and instances. Assert:
- 11 PER-2 forms placed under their personnel requirements;
- PER-1 placed once;
- unbound forms reach the forms section;
- the compliance index cites every requirement that shares a form.

### A3 — P2: a shared form is placed under its first requirement only
This is correct for placement. But the other requirements bound to the same form (PER-1 for 11 roles) get no page reference unless the compliance index reads `source.requirement_keys` from the mapping. This is a hypothesis, not tested.

### A4 — P2: the plan is computed outside the examiner's fingerprint
`compile_package` calls `draft_plan.plan()` after `examine()`. That is a second full `evidence_intel.assess` per compile, with no check that records did not change in between. Form placement now depends on the plan, so a planner exception also fails the draft compile. Failing loudly is acceptable; a silent disagreement is not.

**Resolution:** build the plan from the examiner's assessment, or re-check `source_state` after planning.

### A5 — P2: the audit covers draft volumes only
Execution volumes are composed in the same call but not audited.

### A6 — P3: the hash checks cannot fail inside `compile_package`
`artifact_hash` and `volume_hash` compare against hashes computed from the same bytes in the same process. They become meaningful only when the audit is re-run from the stored zip. Either label them that way or add a re-audit from storage.

### A7 — P3: output IDs for non-form outputs are not stable
Identity for unresolved and generated outputs includes the list index and title, so it changes when the register order changes. Selective regeneration needs stable IDs. The specialist adapter uses `job{id}:{producer}:{key}`; I propose the core adopt the same form for non-form outputs.

### A8 — record: ownership not yet started on my side
`ENGINEERING_CONTRACT.md` also assigns Claude the financial matrix and canonical commitments. These are not in this increment. They are tracked in `M1_SPECIALIST_BUILD.md`.

## Not verified

- No real PAVICON draft was generated. This environment has neither the PAVICON records nor the user's database.
- The visual fidelity of placed pages was not inspected.
- The behaviour against the AI-extracted forms of a live tender was not checked.
