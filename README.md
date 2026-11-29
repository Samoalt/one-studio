# ONE STUDIO

One application for preparing a tender: one sign-in, one customer workspace, one Company Master, one Tender Master,
one preparation process, one compiled tender.

This repository is the **separate, consolidated system**. It is built on the Forms Lab 2.6.3 knowledge core, which is
the most tested part of what we have. It runs alongside the existing applications and changes none of them:

| Application | Port | Touched by this repo |
|---|---|---|
| Original Studio (`alternative-studio`) | 3100 | no (its design tokens were copied, read-only) |
| Integrated Studio (4.0.1) | 3110 | no |
| Forms Lab | 8096 (db 5433) | no. Read once by the importer |
| QS Workbook + Market Agent | 8091 | no. ONE STUDIO runs its own copy of the QS engine internally (no port) |
| **ONE STUDIO** | **3200** (db 5434) | this repo |

When ONE STUDIO has passed acceptance with real tenders, the other four can be retired. Until then, nothing is turned off.

---

## 0. Product documents

The product mission, the verified state of every capability and the order of work live in `docs/`:
`STUDIO_PRODUCT_MISSION.md` · `STUDIO_CAPABILITY_REGISTER.md` · `STUDIO_BUILD_STATE.md` · `STUDIO_DEVELOPMENT_ROADMAP.md` ·
`STUDIO_MASTER_ARCHITECTURE.md` · `STUDIO_DATA_CONTRACT.md` · `STUDIO_AGENT_CONTRACT.md` · `STUDIO_UI_UX_CONTRACT.md` ·
`STUDIO_ACCEPTANCE_FRAMEWORK.md`. Read the capability register and the build state before changing anything.

## 1. The picture: one application with specialist engines inside it

The six specialist capabilities are not six products to connect together. They are **engines that read from and
write to one shared record**. Getting that shared record right is what makes the integration work. Bridges between
running applications, and migrations between their databases, are what slowed us down.

```
                         ONE STUDIO  (one app · one database · one sign-in · one worker queue)
 ┌───────────────────────────────────────────────────────────────────────────────────────────────┐
 │  Organisation ─ Users ─ Roles                                                                 │
 │                                                                                               │
 │  COMPANY MASTER            TENDER MASTER                 CUSTOMER DECISIONS                    │
 │  facts · people ·          requirements · criteria ·     what the contractor intends to offer  │
 │  equipment · projects ·    forms · security · BoQ ·      (questionnaire / wizard)              │
 │  finances · evidence       submission rules                                                    │
 │        ▲                         ▲                              │                              │
 │  Company Intelligence      Tender Intelligence                  │                              │
 │                                                                 ▼                              │
 │  ══════════════════════  TENDER RESPONSE MASTER  (the spine) ═════════════════════════════   │
 │   every answer, price, attachment and declaration for THIS tender, each with its source,      │
 │   status, validation outcome and reviewer verdict                                              │
 │     ▲ Forms Lab engine      ▲ QS engine (+ Market Agent)     ▲ Evidence Manager                │
 │     forms & qualification   priced BoQ → tender price        attachments, expiry, gaps         │
 │                                                                                               │
 │  INDEPENDENT EXAMINER — reads only the spine: accuracy · completeness · compliance · gate     │
 │                                                                                               │
 │  SUBMISSION STUDIO — renders only from the spine: designed PDF package, themes, TOC            │
 │  AUTOBONDS — tender security requested from the spine's security requirement + approved price │
 └───────────────────────────────────────────────────────────────────────────────────────────────┘
```

Six rules come out of this picture:

1. **One spine.** The Tender Response Master holds the response. The engines contribute to it; none of them keeps
   its own copy. The tender price on the Form of Tender is the QS engine's *approved* total, stored once and referenced
   wherever it is needed. It is never re-typed.
2. **Engines are modules and worker tasks, not apps.** The Company and Tender Intelligence engines, Forms Lab, the
   Examiner and the Compositor run as code inside this app and as tasks on its one worker queue. The *Preparation
   Orchestrator* is that queue plus the stage gates. It does not need to be a new product.
3. **One exception: QS stays an internal HTTP service for now**, because it is a tested engine with its own job model
   (immutable re-pricing runs, stable item ids). ONE STUDIO owns users, tenders and files and proxies to it. The
   browser never calls it directly, and it has no login of its own. The Market Agent ships inside it.
4. **Company Vault = Evidence Manager.** These are one component: the documents table with document types, expiry
   and the facts each document proves. They should not be two.
5. **The Examiner gates; the Compositor only renders.** Nothing is designed until the Examiner's gate passes or the
   remaining issues are knowingly accepted. The Compositor never decides content.
6. **Every number has a source.** This is the Knowledge Inspector principle, applied to prices and attachments as well
   as form answers.

**This repo replaces the 4.0.1 migration.** 4.0.1 exported Forms Lab into the old Studio's workspace format. Here,
Forms Lab's tables *are* the core schema. Moving the data is a straight copy with ids preserved (the importer below),
and the copy proves itself by recompiling every job and comparing the results.

---

## 2. The six builds

| # | Build | What it delivers | Acceptance |
|---|---|---|---|
| **1** | **Studio shell on the core** (this release) | Organisations, users, roles, sign-in; Companies, My Tenders, preparation workspace; Forms Lab 2.6.3 core; one-time Forms Lab import | Kajiado (job 2) opens with the same answers as in Forms Lab 2.6.3; ⟳ Recompile changes nothing |
| 2 | **QS service** (1.1.0, this release) | `services/qs-boq` in compose; *Price BoQ* in the tender workspace; review table; approved total → Form of Tender price (one value, referenced); Market Agent behind a flag | Kajiado BoQ priced; reprice keeps history; tender price on the form = approved QS total |
| 2b | **Construction Cost Intelligence: Price Library, Market Agent, Price Index** (1.2.0, this release) | See section 2b | A market price accepted on one tender is proposed on the next; the index shows a price history per item |
| 3 | **Evidence Manager** (1.3.0, this release) | Document types, expiry, "what this proves"; per-tender attachment list from the requirements; gaps → evidence requests | Each mandatory requirement shows the attachment that satisfies it, or the gap |
| 4 | **Submission Studio** | The Document Design and Composition Engine (themes, covers, dividers, TOC, bookmarks) rendering forms + priced BoQ + attachments; submission gate from the Examiner | One designed PDF package for Kajiado, in order, with page numbers and bookmarks |
| 5 | **AutoBonds** | Tender security request from the spine (amount, validity, beneficiary, approved price); status back into the workspace | Sandbox request and response round-trip. *Needs: AutoBonds API docs and sandbox credentials* |
| 6 | **Commercial pilot hardening** | Backups, audit log, invitations and password reset, usage limits per organisation, deployment off the laptop | A second contractor prepares a real tender without our help |

### 2b. Price Library, Market Agent and Construction Price Index (decided 28 Nov 2026)

**When market rates are used** (the order every BoQ line goes through; the first source that fits wins):
1. The contractor's own rates: past bills, price lists, real supplier quotes.
2. The rate book (Costs Handbook) for standard measured work: built-up rates covering materials, labour, plant and
   overheads.
3. Market rates for named products and brands, specialist and electrical equipment, volatile materials (steel,
   cement, cable), and as a check on high-value "closest" lines. A market price is usually supply-only: the company's
   supply-only uplift % (fixing, labour, transport, margin) turns it into a bill rate.

**Price Library.** Every accepted market price and supplier quote is kept with:
- product and spec (size, amps, class);
- unit, price and VAT basis;
- supplier, link and date;
- region, and the tender and line it priced.

Before searching the web, the library is checked. A recent price for the same spec is proposed at no search cost.
Each category has its own freshness (steel and cement expire sooner than fittings).

**Who sees what (decision: option 2).**

| Price source | Visible to |
|---|---|
| Public web prices | Shared across all ONE STUDIO organisations |
| A contractor's own quotes, price lists and rates | That organisation only |
| Supplier catalogues (published by the supplier) | Shared, marked as the supplier's own price |

**Supplier catalogues.** Suppliers such as Muthokinju publish their own prices and specs into the library: a feed or
a periodic upload, verified as the supplier. Their prices are matched to BoQ lines like any other source, with the
supplier named. The contractor can request a quote from inside the pricing review.

**Construction Price Index.** Built from shared prices (web and supplier catalogues; never a contractor's private
quotes):
- price history per item, category and region (median, range, trend, number of sources);
- shown beside each market line in the QS review;
- available as its own view, e.g. "C25 concrete, cement, Y12 bar, S. Rift, last 12 months".

**Later.** Contractor orders and quotes flowing to suppliers can link to trade finance and AutoBonds: supplier
credit, contract financing, and price-risk insight on a priced BoQ.

The later agents (Technical Proposal, Tender Evaluation, Project Financial Intelligence) are added as engines on the
same spine **after** build 6, not before.

**Inputs still needed from you:** `tender-template.zip` (the Document Design engine, for build 4); AutoBonds API
docs and sandbox (build 5); and your verdicts on the Kajiado benchmark worksheet (verified accuracy).

---

## 3. Run it

```bash
cp .env.example .env          # add your OpenAI key; optionally STUDIO_OWNER_* for the first owner
docker compose up -d --build  # project "one-studio": its own containers, database and volumes
open http://127.0.0.1:3200    # first visit: set up your organisation (if STUDIO_OWNER_* was not set)
```

Ports are bound to `127.0.0.1` only. Database: `127.0.0.1:5434`, user/password/db `studio`.

### Import your Forms Lab data (once)

Forms Lab must be running, because the importer reads its database on 5433. It never writes to Forms Lab.

```bash
docker compose -f docker-compose.yml -f docker-compose.import.yml run --rm importer
# options (env): IMPORT_ORG=PAVICON  FORMSLAB_FILES_VOLUME=forms-lab-2_formslab_files
#                SOURCE_DATABASE_URL=postgresql+psycopg://formslab:formslab@host.docker.internal:5433/formslab
```

Find your Forms Lab files volume name with `docker volume ls | grep formslab`. The importer:
- copies every Forms Lab table with ids preserved, so job 2 is still job 2 and every source reference still points
  at the same record;
- gives the companies and tenders to the organisation `IMPORT_ORG`;
- copies the document files;
- **recompiles every job and compares each field's status, value and sources** with Forms Lab. It prints
  `job 2: N fields, recompile changed 0`. The check runs on a throwaway copy, so your imported jobs stay exactly as
  they were. Jobs prepared on older Forms Lab builds may show changes: they are reported, not altered.

It needs a ONE STUDIO with no companies or tenders yet. Run it straight after setup. Users are not copied: you sign
up and add your team under **Organisation**.

### Tests

```bash
LLM_PROVIDER=mock pytest -q                                             # SQLite
DATABASE_URL=postgresql+psycopg://…/studio_test LLM_PROVIDER=mock pytest -q   # Postgres
cd services/qs-boq && pytest -q                                         # QS engine (47 tests)
```

---

## 4h. What build 7.2 contains (1.8.2): Opportunities from the national tender market

Opportunities now reads the two AutoBonds feeds: `https://api.autobonds.co.ke/tenders/active` (open tenders from the
national portal, with their document links) and `https://api.autobonds.co.ke/awardees/all` (published contract awards).
The worker refreshes tenders every 6 hours and awards daily while idle (`MARKET_SYNC_HOURS`, `MARKET_AWARD_SYNC_HOURS`);
owners and admins can press **Refresh now**. Open tenders (search, sector, category, entity, closing window, site visit,
security), a shared **watchlist**, **site visits & meetings** read from each tender's own notice and tender document
(with the page; calendar export), **market analytics** (who is buying, closing calendar, awarded value by month, year,
sector, biggest buyers and suppliers), **contract awards** with supplier and entity profiles. A tender opens with its
documents (viewed inside Studio, or downloaded), what Studio read in them, the entity's award history and similar past
awards; **Add to my tenders** fetches every document from the portal into the office's tender and starts reading it.
Settings: `MARKET_FEED=0` switches it off; `MARKET_FEED_URL`; `MARKET_FEED_PAGE_PARAM` if the feed's paging parameter
is not discovered automatically; `MARKET_DOC_HOSTS` (documents are fetched only from these hosts, over HTTPS);
`MARKET_MAX_DOC_MB` (80). Your own recorded notices are under Opportunities → Your notices.

## 4g. What build 7 contains (1.8.0): Your Office and the Universal Document Viewer

Your Office is reorganised around the work: Overview, Opportunities, My tenders, My companies, Action centre;
Cost intelligence (Rate books, Price library, Price index); Settings (Document templates, Organisation & team).
Each tender opens on its working output (the tender workstation) with Tender, Requirements, Forms, Commercial,
Technical, Documents, Submission and Instructions; the engineering diagnostics moved to `/jobs/{id}/advanced`.
Every internal document opens inside Studio in one viewer (thumbnails, zoom, rotation, search, source highlighting,
compare, versions, replace, explicit download), fetched through its own route so access rules are unchanged.
See `docs/BUILD7_ACCEPTANCE.md` for the coverage matrix, migration, rollback and the defect register.

## 4f. What build 6 contains (1.7.0): the contractor platform

The Complete Journey interface is served at `/` (public landing, sign-up, onboarding, home, wizard, AutoCompile,
project workspace, Action Centre); the professional back office moved to `/office` and opens inside it. New:
AutoCompile orchestration (`app/autocompile.py`), the customer API (`app/studio_api.py`), company execution identity and
Submission Studio's execution mode (`app/execution.py`, `app/execution_routes.py`), the standard CV from the Company
Master (`app/cv.py`) and the acceptance runner (`app/acceptance6.py`). See `docs/BUILD6_ACCEPTANCE.md`.

## 4e. What build 5 contains (1.6.0): Independent Examiner and Submission Studio

The **Submission Studio** tab of every workspace. GPT's build 5 package was reviewed and integrated; see
docs/BUILD5_ACCEPTANCE.md.

- **The Examiner consumes the engines; it does not re-decide them.** Evidence statuses come from the evidence
  engine, prices from the approved QS run, the programme and findings from the technical engine. It reports
  blocking items, exceptions and actions; a draft is always produced.
- **Exact evidence pages.** Each original is copied page for page only if its SHA-256 still matches the file that
  was read and the pages exist; otherwise it is refused with the reason.
- **Tender-specific arrangement.** By default the package follows the tender's own requirement register (MR1, MR2 …),
  each page appearing once. Serial numbering, envelopes and soft-copy rules are read from the tender's instructions.
- **Draft and execution copies are separate.** Drafts carry a DRAFT mark and placeholders (such as the tender
  security, which AutoBonds will issue in build 6). An execution copy exists only when nothing blocks; one signed-in
  approval releases it. The executed volumes are uploaded back and checked page by page, then released.
- **Stale detection.** Any change to a source (company facts, documents, prices, technical revision) makes the
  execution and final copies refuse to download; the history stays readable.
- **Outputs:** designed PDF volumes (4 themes, cover, dividers, contents, bookmarks), an editable pack (priced BoQ
  workbook, technical documents in Word), the examiner report and a JSON manifest.
- **Technical engine additions (from GPT's build 4 live review):** activity classes (works, mobilisation,
  continuous obligations, milestones, commercial items); automatic recovery of packages a model call missed;
  equipment shortfalls proposed as hire commitments; coverage of the method tracked per package.

Acceptance on the production machine: `python -m app.acceptance --job <N> --submission`.

---

## 4d. What build 4 contains (1.5.0): Technical Proposal Studio, and the 3b integrity gate (1.4.5)

**Rule:** automate the work, escalate the uncertainty, authorise the commitments.

**Integrity gate (1.4.5, from GPT's review of 1.4.4)**

- **Substantive checks decide each requirement.** These include qualifications, years of experience, cumulative
  project value, turnover, the amount and project-specificity of a bank facility, and equipment quantity and size.
  A confirmed document never overrides a failed or unknown check.
- **Requirements establish themselves.** One is `established` automatically when its originals and every check pass;
  no click is needed. Every requirement carries an autonomy level:
  1. established automatically;
  2. resolved by matching;
  3. needs the contractor's help;
  4. to authorise.

  These feed a "Studio needs your help with" list.
- **Decisions rest on a recorded basis.** The basis covers the tender wording, closing date, bidding structure, legal
  form, selections, every document (unit, revision, file hash, pages, number, dates, certification) and every check.
  If any of it changes, an `accepted` or `not_applicable` decision goes stale. Decisions and confirmations require a
  signed-in person.
- **`check_source` is the integrity gate.** A source must be readable, byte-identical to the file that was read, and
  its pages must exist.
  - The manifest is a draft: it lists attachments that passed the gate, and rejections with their reasons.
  - Confirmations go stale when their source changes.
- **Equipment** is assessed on three numbers: required, claimed and evidenced. An unknown size never satisfies a
  sized item.
- **Identity**
  - Certificates never join by name alias.
  - Entities can be merged and unmerged with an audit record, without moving any facts.
  - Unique indexes and retries make concurrent writes safe (tested on PostgreSQL).
- **Clauses** now parse "A and either B or C" and alternative groups, and recognise M1 / MR-1 / "Mandatory
  Requirement 1" numbering.
- **Supplier catalogues**
  - A publication record is kept.
  - Publishing shows a preview, and the confirmed price count must match it.
  - Published catalogues can be withdrawn.
  - Legacy shared catalogues are returned to the organisation that uploaded them.

**Technical Proposal Studio (1.5.0)**

The **Technical proposal** tab of every workspace. GPT's build 4 package was reviewed and integrated; see
docs/BUILD4_ACCEPTANCE.md.

- **Work packages come from the priced bill.** Lines are grouped by bill and element as the QS engine reads them,
  falling back to the lead-in heading. Every line is mapped exactly once, and percentage lines are not treated as
  work.
- **Deterministic engine** (`app/technical.py`):
  - FS/SS/FF/SF dependencies with working-day lag;
  - a working-week calendar with holidays;
  - early and late dates, float and the critical path;
  - concurrent resource load against evidenced capacity;
  - straight-line cost phasing from the priced lines;
  - the contract period read from the Tender Master;
  - findings classed as blocking, attention or authorise.
- **The Technical Agent** (`app/technical_studio.py`) runs on the worker and every call is charged to the
  workspace budget.
  - It works in batches of 12 work packages and writes each document section in its own call.
  - It proposes the method, logic, durations, resources (by canonical id) and requirement links.
  - It never changes facts, quantities or commitments, and never redrafts anything a person has edited.
- **Context comes from the three masters:**
  - people and equipment from the Company Master, with the key personnel chosen in Prepare and the claimed and
    evidenced equipment quantities;
  - requirements from the evidence register plus the technical clauses in the tender text;
  - the QS bill, including whether its approval is current.
- **Revisions and approval**
  - Revisions are append-only (`technical_revisions`), with optimistic concurrency.
  - One owner/admin approval authorises all assumptions and commitments together.
  - The approval goes stale when the bill, the resources, the requirements or the contract period change.
- **Outputs:** a printable technical proposal document (contents, method statements, sections, a bar-chart
  programme, resources and a requirement cross-reference), and a pack (.zip) with the programme, work packages,
  resources, cost phasing and findings as CSV, plus the source register.
- **Acceptance on the production machine:**
  `docker compose exec app python -m app.acceptance --job N --technical --generate --budget 5`

## 4c. What build 3b contains (1.4.0)

Build 3b puts the Evidence Manager on the three masters and makes the Company Master a product.

- **A. Permanent identity and the relationship contract** (`app/kgraph.py`):
  - every fact gets an entity (company, person, project, equipment, certificate, financial year, organisation) using
    the engine's own reconciliation rules (`canon_company`, `person_clusters`);
  - ids never move;
  - certificates are one entity per certificate number, so a renewed TCC is a new certificate and the same TCC found
    in two files is one;
  - relationships use a fixed vocabulary (`has_director`, `has_shareholder`, `employs`, `holds_qualification`,
    `holds_certificate`, `participated_in`, `executed`, `owns_or_accesses`, `reports_period`) and record the facts
    they rest on;
  - a relationship that stops holding is marked superseded, never deleted;
  - conflicts are shown with their **source authority**: a person's confirmation first, then the issuing document,
    then a profile's narrative. The latest upload does not win by default.
- **B. Evidence intelligence** (`app/evidence_intel.py`):
  - **evidence units** are proposed from Company Master entities and their exact pages, never from container dates;
  - every unit records **holding** (original pages, or only a claim), **certified** (Commissioner for Oaths or
    notary stamp read), number, NCA category and dates;
  - one click confirms a unit as an append-only revision;
  - **duplicates** (the same pages, or the same number, in two files) are kept once, listing every source;
  - **renewals** keep the earlier certificate as history;
  - the **register** is read from the tender's own text (labelled rows MR1…, the scored technical parameters, the
    itemised equipment) and merged with the Tender Master. Anything the Tender Master missed is added and named;
  - **clauses** are read for their structure:
    - AND / OR documents;
    - certified copy;
    - NCA categories;
    - "issued within the last N months";
    - JV-only requirements and sole-proprietorship-only documents;
    - routing to Forms, AutoBonds, Pricing, Submission Studio or the Technical Agent;
  - **criteria** use what you chose in Prepare: the Project Manager's CV and certificates, each chosen project's
    completion certificate and letter of award, equipment items and quantities by size, and each financial year;
  - statuses include verified, supported, claim only, needs certified copy, category mismatch, too old, expired,
    expires before closing, partial, missing, not applicable (with its reason) and routed;
  - decisions need a reason and go stale when the evidence changes;
  - requests are made per missing piece and close only when the evidence satisfies the requirement;
  - `resolve_ref` checks a reference before it is used;
  - `/api/jobs/{id}/evidence-manifest` lists the exact original pages and their hashes, for Submission Studio.
- **C. Company Master workspace** (company page):
  - identity, certificates and licences, people, projects, equipment, financial history;
  - each item with its facts, relationships and original documents;
  - where the documents disagree, and what is missing.
  - The evidence library (Vault) lists the units by entity.
- **Document-agnostic onboarding:**
  - a consolidated profile, separate documents, or both over time all converge on the same canonical knowledge;
  - this is tested: company A uploads one file, company B the same documents one by one, and both produce identical
    entities, relationships, facts, evidence units and Kajiado assessment, each with its own provenance;
  - progressive uploads, duplicate files and certificate renewal are tested too.
- **Three pricing domains:**
  - **private:** your price lists, quotes and approved rates. A supplier catalogue you upload is private too.
  - **shared:** web observations from the Market Agent, each linked to its page.
  - **verified supplier catalogues:** shared only when an owner or admin publishes them with the publication
    authority on record. Quotes and own price lists can never be published.
- **Acceptance report:** `docker compose exec app python -m app.acceptance --job N`.
  - It makes no model calls.
  - It checks that facts, answers and responses are unchanged.
  - It prints the register completeness against the tender text.
  - It prints the evidence chain for every requirement.

## 4b. What build 3 contains (1.3.0)

- **Company Vault** (company page → Vault):
  - every company document with its type, number, issue and expiry dates, validity, and how many Company Master
    facts it proves;
  - types and dates are read without AI, from the file name, the text ("Valid until …", "Date of issue …") and the
    facts already extracted; a person confirms or corrects them once.
  - Expiry is worked out where the type fixes it: tax compliance 12 months, NCA 12 months, AGPO 24 months, business
    permit to 31 December.
  - A company profile is recognised as a profile, even though it mentions every certificate.
- **Evidence tab** in each workspace:
  - every mandatory requirement and qualification criterion (CVs, completion certificates, logbooks, audited
    accounts), each with its status:
    - met
    - missing
    - expired
    - expires before the closing date
    - too old for "not older than N months"
    - dates unknown
    - partly met (e.g. 2 of 3 CVs)
    - met elsewhere (tender security → AutoBonds; priced BoQ → Pricing; forms → Forms)
  - a person can link a document by hand or mark a requirement not applicable; only those decisions are stored, and
    links are evidence references (`evidence_refs`, the same contract as the Price Library).
- **Evidence requests:**
  - one list of what to ask the contractor for: documents the forms still need plus requirement gaps, one name per
    document;
  - status open, requested, received or waived;
  - each closes by itself once the uploaded document does its job.
- **Matching rules learned from testing:**
  - a requirement naming NCA is never met by a certificate of incorporation;
  - an undated CR12 cannot meet "not older than 6 months".

## 4a. What build 2b contains (1.2.0)

- **Market prices tab** in every workspace:
  - lists the open lines (no rate or closest), most money at stake first, each with what the Price Library knows:
    your approved rates and price lists, supplier catalogues and earlier web prices, ranked by match (same unit; sizes,
    amps, cores, bar and class must agree);
  - **Search the market** runs the Market Agent only for lines the library cannot answer. Identical lines (same
    wording, unit and spec) are searched once, up to 20 per search, highest stake first, with a token ceiling;
  - the QS picks a price or the median, and **Put on the bill** re-prices the BoQ with those lines as *market*.
    Supply-only prices get the organisation's fixing uplift; complete rates do not. The QS still approves the run.
- **Price Library** (sidebar):
  - import your price lists and supplier quotes (private), or a supplier's catalogue (shared, named as theirs);
  - columns are found by heading; VAT is normalised;
  - set the supply-only uplift %.
- **Feedback loop:** approving a run saves every QS-decided rate as a private, QS-approved rate. On the next tender
  the same line is answered from it first. Usable web prices join the shared library as soon as a search finishes.
- **Construction Price Index** (sidebar): median, range, number of prices, monthly trend and suppliers per item, unit
  and region. Shared prices for everyone; your private prices are marked and shown only to you.
- **Evidence references** (`evidence_refs`), from day one: every price links to its source (web page, catalogue
  file, price list or QS decision), for the Evidence Manager in build 3.
- **Freshness:** web and catalogue prices are trusted for 90 days; steel, cement, cable and similar volatile items for
  30 days; your approved rates and price lists for a year.
- **Reconciliation:** the Pricing tab confirms that the Form of Tender price equals the approved BoQ total.
- **Not yet built:**
  - component-level build-ups for solar and specialist installations (supply + install + test + commission);
  - requesting a supplier quotation from inside the review;
  - verified supplier accounts (catalogues are uploaded by the contractor, named as the supplier's).

## 4. What build 2 contains (1.1.0)

- **Rate books** (sidebar): upload a rate book once per organisation. For the Costs Handbook, upload the handbook
  workbook (`.xlsx` with *Regional Rates* and *CPU Rates*); its regions are read from the file.
- **Pricing (QS) tab** in every workspace:
  - choose a rate book, region (Kajiado → S. Rift) and the tender PDF, then **Price BoQ** (runs on the worker);
  - summary by bill, status counts, and downloads (`priced_boq.xlsx`, `tender_priced.pdf`, BoQ pages, review copy),
    all streamed through ONE STUDIO;
  - **QS review**: lines needing a decision (no rate, closest, market, policy), each with its "why" and build-up.
    Type a rate or pick a rate-book alternative; one save re-prices every changed line as a new run, and the engine
    learns the decision for the same wording next time;
  - **Approve as the tender price**: only the latest run, and only once every line has a rate. The total becomes the
    workspace's `tender_price` answer (respondent `qs`). The Form of Tender's figures and words fill from that one
    value. Re-pricing after approval shows "approved price is out of date".
- **Budget control**: the tender's own estimate, approved budget or cost cap per m² (e.g. Kajiado p38: estimate
  KES 405,551,500; up to KES 40,000/m² on 11,111 m²) is found in the tender text without AI, with its page and
  sentence, and the BoQ total is shown against each. Above a control: a warning beside Approve.
- **The QS engine** (`services/qs-boq`) runs as the internal `qs-boq` service: no port on your computer, learned QS
  decisions kept in its own volume. Its QS agent and Market Agent stay switched off until they are wired in.
- **Core fix:** a reviewer-verified answer resisted every change, including a new decision. It now gives way to a
  new customer or QS decision (the old verdict is cleared, since the new value is unreviewed) but still resists
  re-resolution from the same knowledge.
- **Register export** rows are in a fixed order, so two registers can be compared directly.

## 5. What build 1 contains

- **Sign-in** (`app/auth.py`): scrypt password hashes; an HMAC-signed session cookie (`STUDIO_SECRET_KEY`, or a
  secret generated once in the storage volume); a one-time setup page, or an owner bootstrapped from `.env`.
- **Organisation boundary**: one middleware checks which organisation owns any company, tender, job, fact or task in
  the URL. Every route under those paths is covered, including future ones. Records of another organisation return
  404, the same answer as a missing record, so their existence is not revealed. Lists show only your organisation's
  records. A job can only pair a company and tender from the same organisation.
- **Roles**: owner, admin and member can change data; viewers can only read. Owners and admins add members.
- **Studio shell**: sidebar (Overview, My Tenders, Companies, Organisation) on the AutoBonds Studio design tokens
  (`app/static/design/`). The preparation workspace is the Forms Lab job page, unchanged in behaviour.
- **Core fix found by the import check**: ⟳ Recompile turned fields that are never asked of the customer (guarantor or
  bank particulars, post-award items, BoQ lines, procuring-entity use) from *out of scope* back to *awaiting
  decision*, because that rule only ran during question generation. Recompile now applies it too. This is the
  Forms Lab 2.6.3 core plus that one fix.
- **Version**: ONE STUDIO `1.0.1`, core `2.6.3` (`/api/version`). 1.0.1: the import check runs on a throwaway copy, so imported jobs stay exactly as they were in Forms Lab.

The history of the knowledge core (Forms Lab 2.0 → 2.6.3) is in `docs/FORMS_LAB_CORE_HISTORY.md`.
