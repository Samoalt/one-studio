# Build 5 (1.6.0) — Independent Examiner and Submission Studio: acceptance

## What was integrated
GPT's build 5 package (written against 1.4.4) was merged into the consolidated 1.5.1 repository. Nothing was kept as a parallel path:
- `app/submission.py`: the examiner, strict page copy, the compositor (4 themes, cover, dividers, contents, bookmarks, serial margin numbering) and the release workflow.
- `app/submission_routes.py` and `submission.html`: the Submission Studio tab.
- `SubmissionRevision` / `SubmissionEvent`: revisions and the approval/release audit trail.
- The worker task `submission_compile`.
- LibreOffice in the image for converting the editable Word documents to PDF.

## Changes from GPT's package
- The Examiner reads the evidence engine's statuses (verified / accepted / established), not its own copy of the rules. A mandatory requirement the engine has not established is blocking; a non-mandatory one is an exception.
- The technical findings come from `technical_studio.state`: blocking findings block, requirement or document gaps are exceptions, and an unapproved proposal is an action.
- By default the package is arranged by the tender's requirement register, and pages are deduplicated across requirements. GPT's by-kind arrangement remains available as an option.
- The tender's own instructions (serialise, binding, soft copy, envelopes) set the default composition.
- The tender security is a placeholder, excluded from execution copies, with the amount and validity ready for the AutoBonds hook (build 6).
- Composed text uses a searchable base font.
- The examiner report is written as a PDF in every pack.

## Build 4 live-review corrections (same milestone)
- Activity classification: works, mobilisation, continuous, milestone (zero duration) and commercial.
- Recovery rounds (6, then 2) for packages a model call did not return.
- Equipment shortfalls become hire commitments (quantity = the shortfall), each with a commitment finding until it is used.
- Method coverage is tracked per package.

## Regression results (this build)
- SQLite: 57 passed, 1 skipped
- PostgreSQL 16: 57 passed, 1 skipped
- QS engine: 47 passed

## Acceptance tests
1. **Kajiado-type workspace.** It uses PDF company originals, the real Kajiado register, the real QS engine and a technical proposal, and produces a designed draft:
   - MR sections in register order;
   - serial numbering, taken from MR1's wording;
   - method statements, the priced BoQ and the security placeholder;
   - the examiner report.

   Execution is correctly refused while security, pricing approval and technical approval are outstanding.
2. **Rural road tender** (materially different):
   - the examiner passes;
   - an execution copy is made and requires approval;
   - the approval is recorded;
   - the executed volumes are uploaded and verified;
   - final.zip is released;
   - a later company-fact change makes final.zip refuse (409), while the draft history remains readable.
3. **Strict copy refusals:** an out-of-range page, a changed hash, a missing file, or a file from another organisation.
4. **A changed price** in an "executed" copy is refused.

## Not claimed
These are synthetic tests. Commercial acceptance needs the live PAVICON × Kajiado run on the production machine (`python -m app.acceptance --job <N> --submission`), reviewed by a person, after the technical proposal has been regenerated and approved.
