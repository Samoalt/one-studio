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
- SQLite: 60 passed, 1 skipped
- PostgreSQL 16: 60 passed, 1 skipped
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

## Live acceptance: PAVICON × Kajiado (production machine, 28 Nov 2026, 1.6.1 → 1.6.7)
Technical proposal (Build 4 live-review corrections):
- 757 of 757 bill lines are mapped to exactly one work package.
- Every package has a method and a duration.
- 44 of 44 technical requirements are addressed.
- The time for completion, 18 months, comes to 468 working days on a six-day week. The planning target is relative to Day 1, because no commencement date is set.
- The agent's programme (491 days) overran. The engine's fast-tracking brought it to **451 working days, 17 days within the limit**, with no model calls. Three critical overlaps were each recorded and authorised. Critical path and float are shown.
- Equipment shortfalls became hire commitments for the contractor to authorise:
  - tender requirement less evidenced units: hoist 1, mixers 5, excavators 3, tippers 4, rollers 1 + 1;
  - concurrent programme peaks, which do not double-count the tender hire.
- Approved as revision 6. Model cost: about $0.40 per agent run; workspace total $4.75.

Submission Studio, revision 3: one designed draft volume of 284 pages, produced with no model calls. In the tender's register order:
- **Mandatory section:**
  - MR4–MR6 are the best pages on record, banded TO RESOLVE: no Commissioner for Oaths certification, and the NCA licence expired on 31 Dec 2025;
  - MR7 is the TCC, established;
  - MR8 is the CBQ form;
  - MR9 is a CR12 page to insert.
- **Qualification evidence:** exact source pages, each with its SHA-256, deduplicated across requirements.
- 24 tender forms, the technical proposal (approved revision), the priced BoQ (113 pages) and a placeholder for the tender security (Build 6).
- Margin serial numbering taken from the tender's own "serialize all pages" instruction. Binding, soft-copy and envelope instructions were read and reported.
- Execution was correctly refused: 101 blocking items, 29 exceptions and 39 actions, all reported and none invented.

Outstanding items (genuine; for the contractor to supply):
- certified copies (MR4–MR6) and a renewed NCA licence;
- a CR12;
- hire agreements for the equipment forms;
- a project-specific bank facility letter;
- rates for about 190 unpriced BoQ lines;
- the 2023 accounts, which do not balance (KES 7.3M);
- the PER-2, CON-2, CITD, SD2 and Code of Ethics decisions;
- confirmation of a 2% discount recorded in Prepare;
- the tender security (AutoBonds).

Findings from the live review, fixed in the same milestone:
- Requirements that were not yet acceptable had been omitted from the draft. They now appear as banded pages or as pages to insert, never in an execution copy.
- Section titles now come from the tender's wording.
- The programme table is readable.
- Examiner findings are grouped per form and linked to where they are resolved.
- The examiner cross-checks equipment forms against the approved hire commitments and flags a discount for confirmation.

## Not claimed
These are synthetic tests. Commercial acceptance needs the live PAVICON × Kajiado run on the production machine (`python -m app.acceptance --job <N> --submission`), reviewed by a person, after the technical proposal has been regenerated and approved.
