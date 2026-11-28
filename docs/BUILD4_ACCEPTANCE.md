# ONE STUDIO 1.5.0: Build 4 integration review and acceptance report

**Scope:**
- the 3b integrity gate (1.4.5), answering GPT's review of 1.4.4 and the automation-first clarification;
- Technical Proposal Studio (1.5.0), integrating GPT's Build 4 package.

**Repository:** `Samoalt/one-studio`, branch `main`.

## 1. Review of GPT's Build 4 package against the actual repository

The package contained `technical.py` (engine), `technical_routes.py` (adapter), `technical_export.py`, `technical.html`, `install.py` and 13 unit tests.

### Kept
The deterministic scheduling contract was kept, adapted in `app/technical.py`:
- FS/SS/FF/SF dependencies with lag;
- topological order and cycle detection;
- early and late dates, float and the critical path;
- the calendar with holidays;
- concurrent resource load;
- cent-exact straight-line cost phasing;
- the BoQ mapped-once rule;
- CSV formula-injection protection in the exports.

### Changed, and why

| GPT package | Conflict with the repository or the product rules | Integrated as |
|---|---|---|
| One activity per BoQ line | The Kajiado bill has hundreds of lines, which makes an unreadable programme | Work packages per bill and element, as the QS engine reads them (lead-in fallback). Every line is still mapped exactly once |
| Every activity and requirement needs `confirmed` before approval | Hundreds of clicks, contrary to "automate the work, escalate the uncertainty, authorise the commitments" | Findings are **blocking / attention / authorise**. One owner/admin approval authorises all assumptions and commitments, and they are recorded with it |
| Capacity only from facts with `review_status == "verified"` | Human-verified facts are rare by design; this would leave all capacity unknown | Capacity is the **evidenced** quantity from the Evidence Manager (logbooks, vehicle records with plates, hire agreements). The claimed quantity is shown and flagged; a person counts as one |
| Model stored as a `Response` under a generated `Question` (`answer_type="narrative"`, stage B) | It would surface in Prepare and be editable or promotable through the generic question endpoints (the package's own review gate 1) | A dedicated append-only `technical_revisions` table: typed, unique per (job, revision), never shown in Prepare |
| Requirements by regex over every tender line, plus criteria | A parallel requirement reader next to the Build 3b register | The **evidence register's** technical rows (personnel, equipment, works programme, scored parameters), plus a narrow scan for the technical **documents** a tender asks for, deduplicated |
| `qs.items` field names (`description`, `kind`) | The real items carry `group`, `headings`, `leadin` and `resolved` | Mapped to the real QS engine output, tested against the real engine |
| `llm.call(..., scope_id=jid)` | The signature differs, and the budget check needs `job_id` | `llm.call(job_id=…, task_id=…)`, budget-checked per call. The worker marks the task `blocked_budget` at the limit |
| One narrative per document kind, the first one proposed in a batch | Incomplete and arbitrary | One call per document section, with the whole proposal as context |
| A separate `Jinja2Templates` and router, patched in by `install.py` | Bypasses the shared `page()` context (version, user, sidebar) and the CSRF/auth middleware assumptions | Routes in `main.py`, the template extends `base.html`, and org isolation comes from the existing middleware (`/jobs/{id}` and `/api/jobs/{id}`). There is no installer |
| Source fingerprint over the whole context | Any evidence status change (e.g. confirming a TCC) would make an approved programme stale | The fingerprint covers what the proposal rests on: BoQ lines and amounts, QS approval, resources with capacity and selection, requirement wording, contract period |
| Printable HTML per document | Not a proposal | One **technical proposal document**: cover, contents, method statements per work package, sections, a bar-chart programme with the critical path, resources and a requirement cross-reference. Marked DRAFT until approved |
| Agent output may contain circular logic across batches | The calculation would fail | Closing links are dropped and noted for review |

### Remaining limitations named in GPT's README: status
1. **Gate 1** (typed storage, auth and tenant boundaries, response endpoints): **done.** There is a dedicated table, and the existing middleware is verified by the tests (another organisation gets 404 on every technical route).
2. **Gate 2** (field types, QS item kinds, quantity conventions, selected roles bound to entities): **done.**
   - Key personnel come from Prepare, bound to their canonical entity.
   - Equipment uses evidenced quantities, and shared aliases are resolved by the knowledge graph (merged entities).
3. **Gate 3** (live generation with the real API, batch aggregation, approval of the narrative): **implemented.** The live run happens on the production machine (section 3).
4. **Gate 4** (work packages against the construction sequence; parallel, lagged, holiday and missing-data cases): **tested.**
   - **Not built:** detailed crew productivity libraries, availability date ranges per resource, and material take-off schedules. The agent proposes outputs per package with a stated basis.
5. **Gate 5** (designed submission documents): **this is Submission Studio (Build 5).** 1.5.0 provides the printable proposal and the pack.
6. **Gate 6** (revision concurrency, changed sources, stale approvals, cross-tenant denial): **tested.**
7. **Gate 7** (Kajiado benchmark and a materially different project): Kajiado-type and road projects are tested with the real QS engine. The **live** runs on PAVICON are section 3.

## 2. What was verified here

| Check | Result |
|---|---|
| SQLite regression and new tests | **49 passed, 1 skipped** (the concurrency test runs on PostgreSQL only) |
| PostgreSQL 16 | **49 passed, 1 skipped** (the importer test copies the SQLite DB by design) |
| QS engine (`services/qs-boq`) | **47 passed** |
| Integrity gate | **12 adversarial tests:**<br>• a qualification fails despite confirmed documents<br>• unknown qualifications are escalated<br>• requirements are established automatically<br>• cumulative value is judged on the sum<br>• accepted and not-applicable decisions go stale<br>• a decision needs a signed-in person<br>• the manifest rejects changed, missing and out-of-range files<br>• confirmations go stale when the source changes<br>• equipment is judged on claimed, evidenced and size<br>• audited merge and unmerge<br>• renewals never share a number<br>• clause structures and numbering<br>• concurrent identity and confirmation (PostgreSQL)<br>• long names |
| Building project (Kajiado BoQ sample, real QS engine, Kajiado tender text) | Work packages are fewer than lines, with all lines mapped exactly once. The programme is calculated. Peter Otieno is bound as the chosen Project Manager; the excavator is evidenced by its logbook. Then:<br>• the agent drafts 8 document sections;<br>• a person's edits survive a redraft;<br>• a stale save is refused;<br>• approval is by the owner with a note;<br>• re-pricing the bill makes the approval stale;<br>• the proposal and pack export;<br>• another organisation gets 404 everywhere |
| Road project (generated bill: site clearance, earthworks, pavement, drainage, road furniture; road rate library; 18-month period) | 5 work packages by element and 11 lines mapped. The contract period becomes 468 working days. Traffic management, asphalt quality control and environmental (ESMP/NEMA) clauses are found. The motor grader is claimed but has no logbook, so it is flagged. The programme and cost phasing are calculated, and the acceptance command runs |

Model calls in these tests use the mock provider, whose output is labelled "MOCK". No real model output was produced here: the API key and the PAVICON database live on the production machine.

## 3. Live acceptance on the production machine (to run)

```bash
git pull && docker compose up -d --build
docker compose exec app python -m app.acceptance --job 2 --technical --generate --budget 5 > technical-job2.txt 2>&1
docker compose exec app python -m app.acceptance --job 2 > evidence-job2.txt 2>&1
```

The technical report records:
- the build and commit, the provider and the models;
- model calls, tokens and cost against the workspace budget;
- the QS run and its approval, lines mapped, and mapped cost;
- the contract period against the programme;
- every work package, with its duration, float, critical flag, logic, resources and method;
- resources with claimed and evidenced quantities;
- each document's length and opening;
- findings by severity;
- the path of the exported pack.

**Acceptance criteria for the live run**
1. Facts and answers are unchanged, as checked by the evidence report's integrity line.
2. Every priced line is mapped once. The programme is calculated and within the contract period, or the overrun is reported as blocking.
3. The method statements and sections are specific to the Kajiado Modern Market: its bills, its quantities, PAVICON's named people and equipment. There is nothing invented.
4. Resource allocations use canonical ids. Claimed-only equipment is flagged.
5. The total spend is within the set budget.
6. After review: one approval, then the exported proposal document.

**For a materially different live project**, upload another tender with its BoQ (e.g. the Kisii tender), price it, and run the same command with its workspace number.
