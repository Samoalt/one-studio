# Build 7 (1.8.0): Your Office and the Universal Document Viewer

This build is an integrated UI/UX and functional completion milestone, not an architectural redesign. Every page reads
the records the engines already keep: Tender Master, Company Master, Tender Response Master, QS runs, technical
revisions, submission revisions and execution assets. No module uses hard-coded demonstration data.

## Deploy (Mac, port 3200, existing data kept, legacy Studio on 3100 untouched)

```bash
cd ~/one-studio && git pull && docker compose up -d --build
```

### Database migration

The migration is additive only and runs automatically at start-up through `init_db`.

**New tables**
- `action_states`
- `audit_log`
- `invitations`
- `company_declarations`

**New nullable columns**
- `companies.status`
- `tenders.office`
- `jobs.office`
- `memberships.scope`
- `memberships.title`

Nothing is renamed or deleted.

### Back up before updating

```bash
docker compose exec db pg_dump -U studio studio > ~/Desktop/studio-before-1.8.0.sql
```

### Roll back

1. Check out the previous commit and rebuild:

   ```bash
   git checkout 2f2aa29 && docker compose up -d --build
   ```

   The 1.7.5 code ignores the new tables and columns, so a code rollback alone is safe.

2. Only if you also need the database exactly as it was, restore the backup:

   ```bash
   docker compose exec -T db psql -U studio -d studio < ~/Desktop/studio-before-1.8.0.sql
   ```

## Coverage matrix

**Status key**
- **Done**: implemented and exercised in the browser or by tests.
- **Partial**: part of the criterion is implemented; the gap is stated.
- **Open**: not implemented; the reason is stated.

### Universal Document Viewer (DV)

The viewer is built in `app/viewer.py` and `static/viewer/viewer.js`. Every internal document opens inside Studio by fetching it through its own route, as the signed-in person. Access is therefore decided where it always was. The viewer keeps a render cache keyed by content hash: there is no second document store, and originals are untouched.

| ID | Status | Evidence |
|---|---|---|
| DV-01, 02, 18 | Done | Any internal document link (sources, downloads, generated files) opens in the overlay. A global interceptor covers every page, including Studio. The few `target=_blank` and `window.open` uses for documents were removed. |
| DV-03 | Done | Thumbnails are rendered from the actual files (`/view/thumb`). |
| DV-04 | Done | Page navigation, zoom, fit, rotation, a thumbnail rail and text search (next/previous) are available. |
| DV-05, 06 | Done | `data-page` and `data-hl` open a source at its exact page. The quoted excerpt is highlighted using text coordinates. Scanned pages without a text layer get no highlight, by design. |
| DV-07 | Done | Full-screen, side-panel and inline modes. Inline is used in Submission Studio, the forms side-by-side view, requirement evidence and the CV preview. |
| DV-08 | Done | The viewer is an overlay: closing it restores the page untouched. Browser Back also closes it. |
| DV-09 | Done | "Replace document" sits in the document's context panel. The previous file is kept. |
| DV-10 | Done | Compare side by side (prepared form vs original pages) and version switching (clean or review forms copy, short or long template previews). |
| DV-11 | Done | Originals are never modified. Word and image files are converted only into the preview cache. |
| DV-12 | Done | A 300-page PDF opens in 0.03 s, renders any page in 0.03 s and searches the whole file in 0.3 s. Pages load lazily. |
| DV-13, 14 | Done | Organisation and scope checks run on every page request. Signature specimens are marked view-only and are not cacheable or downloadable from the viewer. Tests cover another organisation and a scoped reviewer. |
| DV-15 | Done | Download is a separate button and `download` link. |
| DV-16 | Done | Encrypted, damaged and unsupported files show a clear message with a download fallback. |
| DV-17 | Done | Viewing makes no AI calls. |
| DV-19 | Done | Earlier submission revisions are listed under Draft versions and open in the viewer. |
| DV-20 | Done | External links (notice source, market source page) are labelled "external" and open in a new tab. Internal documents never do. |

### Navigation and the global criteria

- **Done:**
  - The navigation matches the agreed structure, with icons, active state and counts (tenders, companies, open actions).
  - "Back to Studio" is in the sidebar.
  - The Studio / Your office switch sits on every office page; inside Studio's frame the header switch is used.
  - Deep links survive a refresh, for example `/#office=/companies/24`, `/#project=ID` and `/#new`.
- **Done:** diagnostics (register, Knowledge Inspector, gates, scorecard, runs, AI spend) moved to `/jobs/{id}/advanced`. They were not removed.
- **Done:** customer pages show no raw JSON, stage letters or workspace ids. The one exception is an explicit "Technical data (JSON)" link inside Examiner, which is clearly labelled.

### Overview (OV)

| ID | Status | Note |
|---|---|---|
| OV-01, 02, 03, 04, 05, 07, 08 | Done | Counts are real. Active, historical, submitted, awarded and unsuccessful tenders are kept apart. Deadlines link to the tender and actions to their resolution page. Running AutoCompile sessions can be resumed. Historical tenders are excluded from upcoming deadlines. |
| OV-06 | Done | An empty organisation sees an empty state that offers "Prepare a tender" and "Add a company". |

### Opportunities (OP)

| ID | Status | Note |
|---|---|---|
| OP-01 | Partial | **Data audit:** neither this repository nor legacy Studio (3100) contains a tender feed; legacy lists "Official tender portals — Not connected". Notices can be recorded with their original link, and uploaded tenders appear. |
| OP-02, 03, 04, 06, 08, 09, 10 | Done | Sector classification and filters. A repeated reference is added to the existing record as a notice, not as a new tender. The opportunity brief links to its source. "Assess" starts AutoCompile on the existing tender for the chosen company, and each company is assessed separately. Entity pages link to their records. Market figures are labelled as the organisation's own records, and unavailable figures are shown as "—". |
| OP-05 | Done | Done through the AutoCompile qualify scope. The requirement workspace then shows established, missing, partial and failed items. |
| OP-07 | Partial | Awards show your recorded outcomes (source, date, value). No published-award source exists to integrate. |

### My tenders (MT)

| ID | Status | Note |
|---|---|---|
| MT-01, 02, 03, 05, 06, 07, 09, 10 | Done | One row per bid (company × tender); revisions sit inside it. Filters cover stage, company, deadline and assignee. Outcomes are recorded. Opening a compiled tender goes to its working tender. |
| MT-04 | Done | A "Lot / bid label" keeps genuinely distinct bids apart. |
| MT-08 | Done | Duplicate candidates are flagged by tender reference and by company registration number. A name match alone is labelled as "not evidence". Nothing is merged. |

### Tender workstation (WS)

| ID | Status | Note |
|---|---|---|
| WS-01, 02, 03, 04, 05, 08, 09, 10 | Done | The output comes first (hero, "Open working tender", "What is missing"), then the components, then diagnostics. Engine failures are shown apart from customer gaps. A draft is never presented as eligible to submit. |
| WS-06, 07 | Done | Uses the existing engine behaviour. A company-records change shows a refresh banner, and customer edits survive recompilation. |

### Tender Master (TM)

| ID | Status | Note |
|---|---|---|
| TM-01, 02, 03, 05, 06 | Done | Sections are readable. Every fact and criterion opens at its page. The register is kept behind "Technical register". |
| TM-04 | Done | An addendum creates a new tender version and lists the change summary (particulars, criteria added or removed) and the affected bids. The earlier version is kept. |

### Requirements and evidence (RE)

| ID | Status | Note |
|---|---|---|
| RE-01, 02, 03, 06, 07, 09 | Done | Master–detail view showing the clause, the rule, the evidence opened inline at the exact page, the assessment, upload in place and "choose from company documents". |
| RE-04, 05 | Done | Uploads go to the company and are reassessed on the next view, so every tender of that company benefits. |
| RE-08 | Done | The engine refuses to override a failed mandatory requirement, and the interface says so. |
| RE-10 | Done | Tender security is reached from the requirement. |

### Forms (FM)

| ID | Status | Note |
|---|---|---|
| FM-01, 02, 03, 04, 06, 07, 08, 09, 10, 11, 12 | Done | Document-first rendering from the form's verbatim transcription. Unanswered fields open their question in place. Views: populated, original, side by side, and answer sources. Each form and the full pack can be previewed and downloaded. The reconciliation is shown. |
| FM-05 | Done | Unchanged engine behaviour: one answer feeds every dependent field. |

### Commercial QS (QS)

| ID | Status | Note |
|---|---|---|
| QS-01, 02, 03, 04, 06, 07, 09, 10, 11, 12 | Done | Spreadsheet view by bill, with live recalculation of lines and bill totals. Book rate opens the rate-book entry and its alternatives. Unpriced lines show as "unpriced", never 0. Bulk rate and Market Agent research run on selected lines. Original and priced XLSX open in the viewer. Approval and reconciliation are unchanged. |
| QS-05, 13 | Partial | Market source details show for market-priced lines (basis and sources). Observations for open lines are on the Market research page, not in the workbook column. |
| QS-08 | Done | Supply-only prices are labelled as such, and the uplift is labelled an assumption. |

### Technical (TP)

| ID | Status | Note |
|---|---|---|
| TP-01, 02, 03, 04, 06, 07, 08, 09, 10, 11 | Done | Editable Gantt: durations (+/−) and logic, with recalculation by the CPM engine. Shows contract period against calculated duration, critical path and float. Edited packages are kept. XLSX and PDF open in the viewer. |
| TP-05 | Partial | Uses the existing Resources tab; it was not restyled. |
| TP-12 | Partial | Uses the existing Requirements tab. |

### Submission Studio (SS)

| ID | Status | Note |
|---|---|---|
| SS-01, 02, 03, 04, 05, 07, 08, 09, 10, 11, 12, 13, 14, 15 | Done | Three panels: a rail from the real manifest, the actual PDF and a page inspector (section, source document with link, inclusion, placeholder rule, review notes). Design lets you reorder sections, choose the theme, set dividers and numbering, and start a new volume for a separate financial envelope. Tender instructions are shown as non-negotiable. A seven-step release sequence wraps the unchanged Build 5 safeguards. The stale banner offers regeneration. Versions are listed. |
| SS-06 | Partial | Reordering works for sections. The order of documents within a section follows the tender's register. |

### Companies (CO)

| ID | Status | Note |
|---|---|---|
| CO-01, 02, 03, 04, 05, 06, 07, 08 | Done | Add a company with its name and registration number, plus optional documents. Archive and restore. Duplicates are detected by registration number. Scoped access. |

### Company profile (CP)

| ID | Status | Note |
|---|---|---|
| CP-01 to CP-10 | Done | Category tiles. Thumbnails of the actual documents. Records added or corrected in place write canonical facts. The Company Master is one click away. Images only ever come from uploaded files. |

### Company Master (CM)

| ID | Status | Note |
|---|---|---|
| CM-01 to CM-10 | Done | Tabs by entity type, conflicts, all facts (search and pagination) and sources. Source pages open with a correction panel. Corrections create a new fact version; the old one is kept. Merges remain person-confirmed. |

### Personnel and CVs (CV)

| ID | Status | Note |
|---|---|---|
| CV-01 to CV-10 | Done | Person profile: each fact links to its page and can be edited. Shows supporting documents, tender assignments, and a standard CV inline plus as DOCX and PDF. Corporate officers are flagged. |

### Declarations (CD)

| ID | Status | Note |
|---|---|---|
| CD-01 to CD-09 | Done | Wizard with plain wording and the legal wording expandable. Answers are dated, versioned and scoped to a period. "Not sure" is never turned into No. Answers are reused only where a question's meaning and period match (litigation, debarment). Conflict of interest is deliberately not reused (it is specific to each tender). Save and continue later. |

### Stamps and signatures (ES)

| ID | Status | Note |
|---|---|---|
| ES-01 to ES-12 | Done | Build 6 behaviour, unchanged, inside the new shell. Specimens are view-only in the viewer. |

### Action Centre (AC)

| ID | Status | Note |
|---|---|---|
| AC-01 to AC-11 | Done | Built from questions, document requests (merged per company and document across tenders), expiring documents (with the affected tenders), approvals, signing requests, examiner mandatory items (cannot be dismissed) and AutoCompile needs. Studio problems are listed separately. Supports assignment to members only, due dates, working status and history. |

### Rate books (RB)

| ID | Status | Note |
|---|---|---|
| RB-01 to RB-06, 08, 09 | Done | Browse and search, filter by category, compare regions with spread, show sheet and row, resolve "Ditto" while showing the original text, paginate, and list the pricing runs that used the book. |
| RB-07 | Partial | Editions are kept side by side and runs stay linked to their book. There is no explicit "supersedes" link. |

### Price library (PL)

| ID | Status | Note |
|---|---|---|
| PL-01 to PL-07, 09 | Done | Search and inspect each observation (specification, unit, VAT, basis, supplier, source, date, access). Stale, duplicate and incomplete-basis observations are flagged. Private prices stay private. The uplift is presented as an assumption. |
| PL-08 | Partial | QS users select observations through Market research acceptance, not directly from the library list. |

### Price index (PI)

| ID | Status | Note |
|---|---|---|
| PI-01 to PI-10 | Done | Groups only comparable items (same item and specification, unit, price basis, region and scope). Repeats are counted once. Insufficient data is flagged when there are fewer than 3 observations or only 1 source. Wide ranges carry a warning. All underlying observations are listed. Handbook and QS-approved reference rates are marked as not being market transactions. |
| PI-11 | Done | The trend uses the same group each month, and points backed by a single observation are drawn hollow. |

### Document templates (DT)

| ID | Status | Note |
|---|---|---|
| DT-01 to DT-08 | Done | Four styles with a recorded style version. Per-company logo, colours, tagline and letterhead. Live previews built from representative data and the company's records, in short and long variants. Prescribed forms are never restyled. |

### Organisation and team (OR)

| ID | Status | Note |
|---|---|---|
| OR-01, 03, 04, 05, 06, 07, 08, 09, 10 | Done | Access levels (owner, administrator, tender preparer, reviewer, viewer, external reviewer). Company and tender scopes are enforced server-side, including in the viewer. Removing a member takes effect on their next request. Legal signatories are listed per company and are never inherited. Your profile name feeds the greeting. Audit log. |
| OR-02 | Partial | Invitations are secure, single-use links that expire after 7 days, and the invitee sets their own password. This installation has no mail service, so the administrator sends the link. |

### AutoCompile integration (AT)

| ID | Status | Note |
|---|---|---|
| AT-01 to AT-11 | Done | Same records. "Assess" in Opportunities and "+ New tender" open the Studio wizard and sessions. The workstation shows the session's activity. Users can leave and resume. Processing messages are unchanged from Build 6. |

## Tests

```text
python3 -m pytest -q   # 80 passed, 1 skipped
```

`tests/test_zbuild7_office.py` covers:
- every module renders from real records;
- viewer: PDF, text and spreadsheet, page render, search coordinates, rejection of external URLs and pages, and isolation from another organisation;
- fact correction keeps history;
- declarations: "not sure" is never No, and a Yes needs details;
- invitation, activation and enforcement of an external reviewer's scope (pages, documents and viewer);
- addendum versions;
- action assignment;
- names alone never merge companies;
- template previews and CV DOCX.

## Defect register

**Customer information gaps.** These are the company's to provide; Studio never invents them:
- a power of attorney;
- financial statements for the years required;
- equipment evidence;
- missing CV qualifications;
- the issued tender security.

**Intelligence deficiencies:**
- The tender BoQ's own collection and summary pages are blank where totals should carry. This comes from the QS engine's output. The Build 6 grand summary carries the correct totals.
- Highlighting needs a text layer, so scanned pages without one cannot be highlighted.
- Sector classification of opportunities uses keywords.

**Software defects found and fixed during this build:**
- A template variable clash broke pagination.
- Page offsets in the inline viewer were wrong.
- Rail thumbnails collapsed while loading.
- Milestones with a duration of 0 were blocked.
- Mandatory items showed as complete in the release steps.

**Software defects still open:** none found in the automated or browser runs. This does not mean the software has no defects. It means the 10 customer journeys still need to be run on live data.

**Incomplete functionality** (partial rows above):
- no tender or award feed exists to integrate;
- invitation e-mail delivery;
- reordering documents within a section;
- picking prices from the library directly into the workbook;
- an explicit link from one rate-book edition to the one it supersedes.
