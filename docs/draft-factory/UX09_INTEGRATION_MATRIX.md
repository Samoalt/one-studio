# UX09: Intelligent Customer Decisions and Canonical Commitments

Branch `convergence/one-studio-2.0` (baseline COM09 `e8b71dd`). Main is untouched.

UX09 adds no parallel questionnaire, no separate company database and no competing commitment register. Every
decision is still:

- a `Question` of the workspace;
- answered by a `Response` revision, written through `preparation.submit_responses`;
- read back by the canonical commitment register (`commitments.py`), the form resolvers, the Technical Agent's context
  and the evidence register.

The new module `app/decisions.py` is a deterministic layer over those records.

## 1. Audit of the existing question and answer contracts (before UX09)

| Finding (Deluxe Ventures / Huduma Centres) | Root cause in the product (general, not tender-specific) |
|---|---|
| Unqualified director suggested as Surveyor | `matching.assess_people` matched role words and counted any "met" check. The role was never translated into a discipline, so "Surveyor" matched a director with no relevant qualification (and "Quantity Surveyor" matched "Surveyor"). |
| Witnesses and unrelated people in personnel dropdowns | `generate_questions` offered every `person` fact as an option. People named in sworn statements, the auditor and the company secretary are all `person` facts. |
| Malachi Odongo Otieno absent | The dropdown can only offer people in the Company Master, and Studio had no way to nominate anyone new. **The Deluxe Ventures company profile is not available in this environment, so his absence could not be checked against it.** If he appears only in the human-prepared submission, this is not an extraction failure. UX09 now supports nominating him as new personnel. The trace to run against the original profile is given in section 9. |
| Only one project could be selected | `experience_projects` was already `multi_selection`, but the UX07 Studio control rendered every option list as a single `<select>`. Office already used checkboxes. |
| Equipment presented as a paragraph to type | `equipment_commitment` was a `narrative` question with a typed proposal ("commit 0 owned + 1 hired/leased"). |
| Declarations had to be typed | `litigation`, `subcontracting`, `current_workload`, `commissions`, `technical_deviations` and `discount` were `narrative` or `text` questions. |
| Requirement descriptions truncated | The Command Centre cut `why` to 240 characters; readiness cut requirements to 140 characters and needs to 160; the generated help text cut criteria to 160 characters; Office help text was cut to 400 characters. |
| Duplicate or premature questions | Each form's own wording of the same decision became its own `custom:` question. `eligibility_confirmed` was always asked, even when no mandatory criteria were identified. Commitments and the tender amount were asked before their basis existed. |
| Company office address offered as a residence | `build_proposals` derived `signatory_residence` from the company's city or physical address. |

## 2. Integration matrix

| Need | Existing component (reused) | UX09 change |
|---|---|---|
| Decision catalogue | `catalogue.DECISIONS` | `TYPED`: a response type, agent, consumers, blocking class and legal flag for each decision. Options follow the interaction matrix (the "other" bidder structure and the "unsure" declarations are removed). |
| Answers and history | `Question`, `Response` (revisions) | `Response.detail` holds the structured answer and the explicit confirmation; `value` stays the plain value that every existing reader uses. `Question.meta` holds `duplicate_of`, `aliases` and `later`. Both are additive nullable JSON columns. |
| Personnel | `matching.assess_people`, `binding.person_clusters`, `kgraph` | Criteria are read from the role and the requirement (discipline, level, registration body, years). Each person is classified as technical, officer or external, and each candidate gets one of six categories. Similar names are flagged and never merged (identity stays with `kgraph`'s audited merges). |
| New personnel | Company Master (`CompanyFact`), `kgraph.sync_entities`, `ingest_company` | `decisions.nominate`: `method=customer_nomination`, `review_status=proposed`, and engagement recorded as stated (employee / external specialist / not stated). The CV is read by the existing ingestion. |
| Projects | `matching.assess_projects`, EXP-4.1 / EXP-4.2(a) templates | `project_attribution` (company vs individual, JV share, customer-added) and `experience_position` (counts and values). The selection is stored as `{specific, general}`. |
| Equipment | Evidence register (`evidence_intel` equipment rows: required / claimed / evidenced), Form Instance Compiler `EQU` | `equipment_register`, `commit_all_equipment`. Each row has a quantity and a sourcing (owned / hired / leased / unconfirmed). EQU forms and the schedule read the sourcing. |
| Commitments | `commitments.build` (C02) | Personnel: the appointment and time commitment per person, and the provisional status. Equipment: one commitment per item with its sourcing. Experience: the specific / general selection. |
| Forms | `preparation` resolvers | `records:team` uses each person's commitment. `personnel_commitment` on a PER-2 instance uses that role's commitment. `records:projects_selected` uses general experience on EXP-4.1 and specific on 4.2(a). `records:equipment` and `equipment.quantity/ownership` read the commitment. |
| Technical Agent | `technical_studio.context`, `technical.basis` (approval fingerprint) | Structured commitments enter the context and the fingerprint only when present, so approvals in existing workspaces are unchanged. A changed commitment marks the approval for re-check; nothing is regenerated. |
| Refresh | `submit_responses` → `prepare_followup` | Fields a decision governs by `decision_key` are marked stale, as are EQU forms and records on equipment changes and `records:team` on commitment changes. Pricing and the programme are not re-run. |
| New evidence | `ingest_company` | After an ingestion completes, the company's Studio workspaces move to the latest Company Master (`refresh_company_snapshot`). |
| Company declarations | `company_routes.apply_declarations` (Declaration register) | Reused answers carry the typed structure and the declarer's explicit confirmation. |
| Studio UI | UX07 Command Centre | `decisions.js` / `decisions.css`: a typed control for each decision, shown inline in Workspace and grouped in Decisions. |
| Your Office | Questionnaire, workstation questions | One "I confirm the declarations" box records explicit confirmation. Help text is shown in full. The Office still writes the same records. |

## 3. Structured decision schema (`GET /api/v2/projects/{pid}/decisions`)

Each decision has these fields:

- `id` (`decision:{job}:{key}`), `key`, `question_id`, `text`, `group`, `stage`
- `agent`, `response` (the type), `legal`, `authority`, `blocking` (processing | release), `consumers`
- `requirement`: `{text}` in full, plus `refs`
- `dependencies`, `options` (only those the tender permits)
- `recommendation`: `{value, reason, sources[]}`, plus `conflicts[]` (competing tender statements)
- `validation`, `value`, `display`, `detail`
- `reading`: `{structured, certain, historical, why}`
- `history[]`: revision, value, structured, by, at, confirmed
- `aliases`, `lots`, `lots_selected`
- `state`, `state_label`, `state_note`, `next` (what happens after confirmation)

Some fields only appear for one response type:

| Response type | Extra fields |
|---|---|
| `person_ranked` | `candidates`: role, criteria, recommended, others, external_count; `nomination` |
| `projects` | `projects`: items, recommended, position; `selected` |
| `equipment_commitments` | `register`, `proposal`, `sourcing_options` |
| `personnel_commitments` | `people`, `construction`, `time_options` |
| `financing` | `sources` |

**Response types:** boolean, declaration, single, multi, person_ranked, projects, number, money, date, duration,
personnel_commitments, equipment_commitments, financing, upload, confirm_value, approval, text.

**States:** outstanding, recommended, answered, provisionally committed, evidence outstanding, confirmed, requires
professional review, superseded, not applicable, and deferred (nominate later).

- An answer is not evidence.
- A provisional commitment is not approval.
- A completed form is not eligibility.

**Endpoints:**

| Method and path | Purpose |
|---|---|
| `POST /decisions/{key}` with `{value, details?, confirm?, later?}` | Record one answer |
| `POST /decisions/{key}` with `{action}`, where action is `commit_personnel`, `commit_equipment`, `select_recommended_projects` or `select_applicable_projects` | Bulk actions |
| `POST /decisions/{key}/nominate` (multipart) | Nominate new personnel |
| `POST /decisions/{key}/evidence` (multipart) | Upload evidence inline |
| `POST /projects` (multipart) | Add a new project |
| Legacy `POST /answers` | Unchanged, except that legal declarations now need `confirm: true` |

## 4. Candidate recommendation logic (`matching.assess_people`)

1. **Criteria.** `role_criteria` reads the following from the role name and the requirement wording (no AI):
   - the discipline (quantity surveying is matched before land surveying);
   - the level (certificate < diploma < degree < master's);
   - the minimum years;
   - the registration bodies (EBK, NCA, BORAQS, IQSK, ISK, BOAK, NEMA, DOSHS, IEK, AAK, ERC).
2. **Who a person is.** External parties (witness, auditor, advocate, commissioner for oaths, referee, banker…) are counted but never offered. An officer (director, shareholder, secretary) qualifies only with relevant credentials.
3. **Checks.** Each candidate is checked on role, discipline, level, the stated qualifications, registration and experience. Each check is met, not met or unknown, with its evidence. A qualification the customer typed is "unknown, stated" until a document is read.
4. **Categories.**

   | Category | When it applies |
   |---|---|
   | Evidenced suitable | The role matches and every check is met from documents |
   | Potentially suitable — evidence outstanding | Nothing fails, but some evidence is missing |
   | Qualification mismatch | Any check fails |
   | Insufficient information | Too little on record to assess |
   | Availability conflict | Already confirmed for another role |
   | External party | Named in the documents but not personnel |

   Only the first two are recommended. Candidates are ranked by category, then by checks and role match.
5. **The signatory** is ranked by authority to sign (director, managing, CEO, chair, authorised, attorney). External parties are excluded.

## 5. Multi-select experience, equipment and personnel commitments

**Experience**

- Controls: select all recommended, select all applicable, select individual projects, remove, add a new project (unverified), upload evidence.
- Each project can be marked for specific and general experience, or general experience only.
- Counts and values:
  - required versus selected;
  - the attributable selected value (a JV contract counts at the company's share);
  - the evidence-backed qualifying value;
  - outstanding projects and value.
- Individual and unverified experience never counts.

**Equipment**

- The register shows: requirement, specification, required quantity, quantity in the records, evidenced quantity, committed quantity, sourcing, lots and the evidence still needed.
- "Commit all required equipment" fills every requirement: owned up to what the records hold, the rest "sourcing unconfirmed".
- Owned beyond the records is refused.
- Hired and leased stay commitments with evidence outstanding.

**Personnel commitments**

- One bulk confirmation: full contractual period, full-time.
- Individual overrides (custom days, part-time, custom schedule, lots) are kept when the bulk action is repeated.
- The construction period (from the tender) and each appointment stay distinct. A longer appointment, such as the
  Surveyor's 450 days against 270 calendar days, is flagged for professional review and never "corrected".

## 6. Downstream propagation matrix

| Answer | Feeds (existing consumers) | Refresh |
|---|---|---|
| Personnel nomination | PER-1 schedule (`records:team`), PER-2 instances (Form Instance Compiler), CV fields (person attributes), technical context (`chosen` people), evidence register (personnel rows; `kgraph.find`), commitments `personnel:*`, Examiner and Draft Factory (through the forms and source state) | Fields of the decision; proposals standing on it; a new PER-2 instance. No pricing. |
| Personnel commitment | PER-1 duration and time columns per person, `personnel_commitment` fields per PER-2 role, commitments, technical context (`commitments.personnel`) | `records:team` and commitment fields; technical approval marked for re-check |
| Project selection | EXP-4.1 (general) and EXP-4.2(a) (specific): one record sheet per project; evidence register experience rows; commitments `experience`; compliance index and Draft Factory through the forms | Experience fields only; the programme is not regenerated |
| Equipment commitment | EQU per-item forms (quantity, ownership), equipment schedule (`records:equipment`, source column), commitments `equipment:*`, technical context (`commitments.equipment`) | EQU forms and records; technical approval marked for re-check (no AI) |
| Declarations | Choice fields (affirm / deny), "None declared" tables, details fields, Form of Tender, self-declarations; confirmation recorded | Fields of the decision only |
| Signatory | Form of Tender, declarations, power of attorney, covering letter | Fields of the decision only (no re-pricing, tested) |
| New evidence (CV, certificate, lease) | Company Master through ingestion, then the workspace snapshot refresh | Unresolved company fields; assessments read the new evidence |

## 7. Backwards compatibility

- No stored response is rewritten. `decisions.interpret` reads historical values at display time:
  - "Yes" / "No" become booleans;
  - "None" becomes a declaration of none;
  - "Full contract duration; Full time" becomes a structured commitment;
  - a single project becomes a selection of one;
  - "commit N owned + M hired/leased" becomes owned plus *unconfirmed* rows.
- Anything uncertain is marked "requires review" for targeted reconfirmation; free text is never turned into a verified fact. For example:
  - "maybe…" in a declaration;
  - "hired/leased";
  - an unreadable commitment;
  - a legal declaration recorded before explicit confirmation existed.
- Existing approvals keep their fingerprints: commitments enter `technical.basis` only when they are structured.
- Historical projects and answers stay accessible, both in "Recorded decisions" and in Your Office.

## 8. Known limitations

- **Multi-lot.** The lot selection, lot identifiers on every commitment and cross-lot conflicts (one person full-time in two lots, owned equipment) are recorded and shown. However, pricing, the working draft and qualification are still produced for the workspace as one response. Multi-lot qualification is not assessed per lot, and separate bid securities are needed (this is stated in Studio).
- **Technical resources.** A changed commitment marks the technical approval for re-check. The Technical Agent's proposed hire resources still come from the evidence register's numbers, not from the customer's sourcing.
- **Typed qualifications.** A nominee's typed qualifications are treated as claims. Their CV is read by the existing extraction, which is AI in live mode, and only when a CV is uploaded.
- **Office.** The Office questionnaire still shows `narrative` answers for equipment and financing; the structured controls are in Studio. Office records legal confirmation through one box per submission.
- **Duplicates.** Detection is deterministic (catalogue wordings plus 85% token overlap). Semantically similar questions that are worded very differently are not merged.

## 9. Diagnosing a named person against the original profile

To trace a person (for example Malachi Odongo Otieno) in a real workspace, run this inside the app container:

```
python -c "from app.db import session_scope; from app.models import *; import sys; n=sys.argv[1].lower(); s=session_scope().__enter__(); \
print([(f.entity_type,f.entity_name,f.attribute) for f in s.query(CompanyFact).all() if n in (f.entity_name or '').lower()]); \
print([(d.filename,i+1) for d in s.query(Document).filter_by(owner_type='company') for i,p in enumerate(d.pages or []) if n in (p or '').lower()])" "Malachi"
```

How to read the result:

- A name on a company document page with no fact is an extraction gap.
- No page at all means the person is new to the company's records.
