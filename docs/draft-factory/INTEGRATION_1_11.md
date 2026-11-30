# ONE STUDIO 1.11.0 — Integrated Draft Factory (integration candidate)

Branch: `integration/draft-factory` (from core `aff7cf3` + specialist `fefb613`). `main` (1.9.0, `6b93ed3`) and both
engineering branches are unchanged. Not merged into main: product-owner acceptance is required.

## Commits, by package

| Package | Commits |
|---|---|
| Merge | `acc6b4a` core into specialist, no conflicts |
| I02 + I04 + I05 (part) | `1e8b9ef`, `e675f27`: commitments bound to the Form of Tender, one discount authority (E3), one grand summary in the PDF with the Word version editable (E1), reconciliation in the review package (E2), specialist documents placed by applicability and placement, D1, D2, D3 |
| I01 | `5c9f775`: the prescribed FIN forms read the canonical financial matrix |
| I05 | `38a59e7` (A2, A3, A6, A7), `c730a71` (security page in the index), plus D4 in the release commit |
| I03 | `d79b47d`, `37025f1`, `b55bde4`, `91df148` |
| I06 | `37025f1` (benchmark script), release commit (version, this record, samples) |

## What each package does

**I01: financial binding.** The FIN forms read `studio.financial-matrix.v1`. The actual financial years come from the tender's required periods. Recovered figures (from statement pages) keep the original value, the recovered value and the reasoning in the internal review package. Contradictory years are withheld, not printed. Turnover is withheld while blocking findings stand. No second financial schedule is placed in the volume: the specialist FIN-3.1 and FIN-3.2 go to `review/` only.

**I02: commercial binding.**
- The Form of Tender reads `commit:tender_sum` and `commit:amount_in_words`. These are awaiting a decision until approved, or confirmed when the price was set outside Studio.
- The discount appears only when approved through `CommercialConfirmation` (E3).
- One grand summary goes in the PDF; the specialist Word version is in `editable/` (E1).
- The reconciliation is in `review/commercial-reconciliation.json` (E2).
- The "entered in the Form of Tender" sentence is printed only when `form_of_tender_verified` is set, after the rendered form has been checked.
- The 13 unestablished mechanical summary lines stay blank, with their QS candidates listed as outstanding commercial decisions.
- Market Agent proposals are never approved automatically.

**I03: qualification packages.**
- Job-specific PER-2 and EQU instances. Nyamache test: PER-1 ×1, PER-2 ×11, EQU ≥8.
- PER-1 lists every required role before names are given. These rows are proposed: they show in the draft and still block execution.
- A CV is produced per person named for a role, from that company's own records, and placed after the role's PER-2. It is bound to the planned "CV — role" output. In the Kajiado draft: Peter Otieno and Amina Hassan. Grace Muthoni is named but not in the records, so she gets no CV.
- A person the bidding company's records do not hold never gets a CV, even if another company bidding the same tender holds them (test `test_zintegration_i03`).
- Deterministic scoring roles are reconciled with the AI criteria: added, never duplicated. "Site Agent" and "Site Engineer" stay distinct.

**I04: specialist documents.** The Gantt, procurement schedule and equipment deployment go in the volume (equipment deployment for works only). The resource register is editable. The risk register, FIN review and commercial reconciliation stay internal.

**I05: assurance.** A1–A7 and D1–D4 are all closed (table below). Every unverified output carries a reason:
- customer evidence missing
- Studio gap
- not produced yet
- blocked
- external
- placeholder
- image only
- not a document
- outside the volume (by design)

| Finding | Status |
|---|---|
| A1 coverage 0 | Closed: Kajiado 12 and Nyamache 33 outputs text-verified in the rendered PDF |
| A2 form routing untested | Closed: `test_zintegration_i05_nyamache` composes and verifies the actual prepared forms |
| A3 shared form under the first requirement only | Closed: shared parts carry every requirement key; the index cites each requirement's page; the security page is cited |
| A4 plan outside fingerprint | Closed: source state is re-checked after planning |
| A5 draft-only audit | Closed: the execution copy is audited separately |
| A6 hash checks cannot fail | Closed: `pdf_audit.verify_stored` re-audits a stored package from its bytes; tampering is detected (tested) |
| A7 unstable output IDs | Closed: IDs no longer depend on list position |
| D1 unverified outputs unclassified | Closed |
| D2 technical documents counted twice | Closed: equivalences recorded |
| D3 failed execution audit discards the draft | Closed: the draft is kept and the execution copy withheld |
| D4 optional specialist import | Closed: hard dependency |

**Rendering fix found in acceptance.** Prescribed forms were scaled down with their LibreOffice margins (FIN-3.1 at 6.3 pt). Studio-prepared pages are now placed without those blank margins, never enlarged. Original evidence is never trimmed. CVs drop their own header and footer inside the tender frame. ChatGPT's visual inspector went from 57 small-text findings to 0 (Nyamache), and from 6 to 0 (Kajiado).

## I06: acceptance

Executed on 30 Nov 2026 in the engineering workspace:

- SQLite application suite: **152 passed, 1 skipped**
- PostgreSQL 16 application suite: **152 passed, 1 skipped**
- QS service suite: **61 passed**
- ChatGPT `independent_assurance` (`7c3ef2c`): **45/45 passed**
- Schema migration on PostgreSQL: a 1.9.0 database (with data) initialised by 1.11.0 keeps its data. Changes are additive only (new tables, new columns).

### Benchmark packages and the six metrics, reported separately

Script: `python scripts/benchmark_1_11.py OUT [--assurance PATH]`. The drafts are in `samples/1.11/`.

| Metric | Kajiado (test fixture company) | Nyamache (real tender text, empty benchmark company) |
|---|---|---|
| Requirement discovery | 10 requirements (3 mandatory, 7 qualification) | 42 (16 mandatory, 26 qualification) |
| Planning coverage | 10/10 requirements planned; 55 outputs | 42/42; 102 outputs; 4 specialist equivalences |
| Information utilisation | 60/88 applicable fields filled, all 60 traceable (68%) | 9/587 (1.5%): the benchmark company has no records |
| Artifact production | 12 of 55 planned outputs produced; 25 parts placed; 13 placeholders | 33 of 102; 42 parts; 9 placeholders |
| Rendered verification | 12 text-verified; 0 assembly findings; unverified by reason: customer 14, studio gap 14, not a document 8, outside volume 5, not produced yet 2 | 33 verified; 0 assembly findings; customer 41, not a document 11, studio gap 9, outside volume 5, not produced yet 2, blocked 1 |
| Submission readiness | Execution not preparable (31 blocking findings); draft produced | Not preparable (539 blocking: mostly unanswered personnel and fields of an empty company); draft produced |

The Nyamache benchmark is not the PAVICON draft. It uses the real tender text with an empty company, because PAVICON's records live on the product owner's machine. **The PAVICON Nyamache draft must be generated on the 1.11 install** (deployment steps below) and passed to ChatGPT for audit.

### Remaining gaps and owners

| Gap | Owner |
|---|---|
| Kajiado studio gaps 14: the fixture has no prescribed EQU/PER templates (forms in `system` state) plus specialist outputs that need a priced BoQ and an approved programme | Fixture: Claude. Real tenders: none (templates exist) |
| Priced BoQ, grand summary, programme, procurement and equipment deployment are not produced in either benchmark (no approved QS run or technical approval in the fixtures) | Product owner (approvals on the real job). Claude to add an approved-pricing fixture to the benchmark |
| 13 mechanical page-label summary lines need a QS decision | Product owner / QS |
| Form of Tender amount sentence waits for an independent check of the rendered form (`form_of_tender_verified`) | ChatGPT (independent assurance A11) |
| Tenderer's name on forms comes only from Company Master facts, not the company record name | Claude (next release; deliberately not inferred here) |
| Utilisation is measured as filled/traceable, not correctness | ChatGPT (A04 adjudicated utilisation via adapters) |
| Independent-assurance interface differences (see `audits/I06_CLAUDE_REVIEW_OF_INDEPENDENT_ASSURANCE.md`) | ChatGPT |

## Installing 1.11 on your Mac (migration-safe)

Run each command one at a time in Terminal. Wait for each to finish before pasting the next.

1. Go to the project folder:
   `cd ~/one-studio`
2. Back up the database first. This writes a file you can restore from:
   `docker compose exec -T db pg_dump -U studio studio > ~/studio-backup-before-1.11.sql`
3. Check that the backup is not empty. It should show a size larger than 0:
   `ls -lh ~/studio-backup-before-1.11.sql`
4. Fetch the new branch:
   `git fetch origin`
5. Switch to the integration candidate:
   `git checkout integration/draft-factory`
6. Get its latest commits:
   `git pull`
7. Rebuild and restart. Your data is kept; the database only gains new tables:
   `docker compose up -d --build`
8. Confirm the version. It should say 1.11.0:
   `curl -s http://localhost:3200/api/version`
9. Open http://localhost:3200, open the PAVICON Nyamache job, and generate the draft from the Submission tab.

To go back to 1.9.0, run these three commands:
- `git checkout main`
- `docker compose up -d --build`
- `docker compose exec -T db psql -U studio studio < ~/studio-backup-before-1.11.sql` (only if needed)
