# Build 4 — Technical execution foundation
This branch extends consolidated ONE STUDIO (3200), not the legacy Studio.
Run from the existing checkout:
```sh
git fetch origin
git switch feature/build4-technical-intelligence
docker compose up -d --build
```
Open a tender preparation job and select Technical execution workspace.
The initial BoQ mapping is a draft. One-day durations are placeholders; enter real assumptions and dependencies before relying on the programme. The engine supports finish-to-start relationships, calendars, CPM and concurrent resource capacity checks. The current editor is JSON, and export is draft JSON only.
The adapter reads current Company and Tender facts and QS run, uses existing Response revisions, and flags a change in source fingerprint. No final approval or claims of compliance are implemented. Resource fact references do not establish entity-level capacity; production capacity binding remains outstanding.
Run `LLM_PROVIDER=mock pytest -q` using the repository's existing test environment. The new unit tests have not been executed by the author in the live repository environment.
Outstanding before acceptance: entity-bound resource capacities, automated technical extraction and AI methodology generation using the existing budgeted worker, requirements and criteria coverage beyond TenderFact key matching, commercial reconciliation, structured editor, technical document exports, approval workflow, response master consumer integration tests, tenant and regression tests, real Kajiado and second-project acceptance.
README's old Build 4 label referred to Submission Studio. The product decision now inserts Technical Intelligence as Build 4; Submission Studio follows as Build 5.
