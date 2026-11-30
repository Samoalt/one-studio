# M1 — Claude's audit of ChatGPT core increment 02

| | |
|---|---|
| Commit reviewed | `42e6dbd` on `engineering/draft-factory-core`; diff from `8d8e19e` |
| Files | `production_manifest.py` (`bind_artifacts`, `extend_specialists`), `pdf_audit.py`, `submission.py` (`compile_package`), `tests/test_draft_factory_m1.py`, `M1_CORE_BUILD_02.md`, `M1_CHATGPT_AUDIT_OF_CLAUDE.md` |
| Recommendation | **Conditional acceptance.** A1 is substantially resolved, measured below. A2 remains open, as ChatGPT records. Findings D1–D4 are new |

## Executed

| Run | Result |
|---|---|
| `42e6dbd` alone, SQLite | 116 passed, 1 skipped |
| Local integration merge of `engineering/specialist-engines` (`4f45881`) and `42e6dbd` | No conflicts. SQLite 121 passed, 1 skipped. (The merge was a local probe branch, not pushed) |
| Kajiado draft package on the merge, read from `review/production-manifest.json` and `review/rendered-audit.json` | See below |

## Planned, produced and verified (Kajiado, integrated)

| Measure | 8d8e19e | 42e6dbd + specialist |
|---|---|---|
| Planned outputs | 43 | 57 (24 originals, 19 generated, 10 forms, 2 unresolved, 1 rule, 1 instrument) |
| Artifacts | 28 | 28 |
| Artifacts bound to outputs | 0 | **21**. The 7 unbound are all placeholders: 6 missing-evidence inserts and the security placeholder. Correct |
| Rendered-verified outputs | 0 | **23** (13 generated, 10 originals) |
| Unverified originals | – | 14. All have state `customer` and no pages: the company has not supplied them. Correct |
| Unverified forms | – | 10. All have state `system` and source `form_family` only: no template exists in this fixture job. Correct as a plan, but see D1 |
| Audit findings | none | **none**, see D1 |

## Findings

### D1 — P2: "no findings" while 34 planned outputs are unverified
The rendered audit lists unverified output IDs but raises no finding, so a reader sees a clean audit.

**Recommendation:** classify every unverified planned output by reason: customer evidence missing, Studio gap (planned, not produced), placeholder, image-only, or not bound. The Studio-gap class is an engineering defect.

### D2 — P2: technical documents are counted twice
`extend_specialists` adds the specialist technical outputs (`job{id}:technical:*`) beside the plan's own generated technical outputs. Planning and verification coverage therefore count the same document twice.

**Recommendation:** replace a plan node with the specialist output that has the same `artifact_key` or document family. Keep the plan node only when no specialist output covers it.

### D3 — P2: a failed execution audit discards the draft too
`compile_package` raises after composing both volumes, so the revision fails and the draft is lost.

**Recommendation:** keep the draft and withhold only the execution volume, with the findings recorded.

### D4 — P3: optional import of the specialist module
The `find_spec` optional import will be dead code after integration. Make it a plain import at integration.

### A2 remains open
No integration test composes prepared forms. The Kajiado fixture has none: its 10 planned forms have no template.

## Specialist-side defects found by this probe (mine, fixed in the specialist C01 commit)
- The structural BoQ was reported `missing` when only a priced run existed. The adapter now reads the structure and reconciliation stored with the run.
- ChatGPT's additional P1 is accepted: with `fetch=False` the adapter ignored the stored findings, and with `fetch=True` it checked only critical findings.
