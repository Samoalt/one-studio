# AutoBonds Studio 1.8.1: organisation-first office and consolidated actions (build 7.1)

Delivered on 1.8.0. Design system, Universal Document Viewer, engines and release safeguards are unchanged.

## 1. What changed

| Area | 1.8.1 behaviour |
|---|---|
| Organisation vs companies | The sidebar shows the **office** ("Demo Tender Consultancy · Office · 3 companies"), never a company. If the office has the same name as one of its companies (e.g. an office called "PAVICON" holding "PAVICON (K) LIMITED"), a notice asks the owner to rename the office, with a one-step rename. |
| Company filter | Overview, My tenders and Action centre have an "All companies" filter (default). Choosing a company narrows the figures. It never changes the office, and is limited to the companies a member may see. |
| Onboarding | "Name your office" (the workspace, not a bidder), then an optional first company ("Add my first company"). |
| Studio wizard | With several companies, the wizard asks **"Which company is bidding?"** and will not continue until one is chosen or added. With one company, that company is preselected. The bid, its forms and its evidence belong to that company. |
| Opportunities | One opportunity can be assessed against several companies side by side, and a bid started for any of them. |
| Action centre | **One task per underlying need.** Field findings are grouped by form family ("Complete your equipment information — 12 details"), questions are grouped per tender, document requests are merged across tenders per company, and engine failures are listed as "Studio problems" (not customer tasks). Tasks are tagged by level (office / company / tender). A measurements strip shows: your actions, required before release, individual checks behind them, resolved by Studio, past tenders not counted, and Studio problems. "Include past tenders" brings history back. |
| Filled by Studio | Before any page is drawn, Studio fills the tenderer's name (Company Master registered name), the tender reference/title and the procuring entity (read from the tender). Each value records its source and "Filled by Studio from …". Nothing is guessed: if there is no registered-name fact, the field stays a task. |
| Historical work | A bid is historical when its closing date has passed, it is not submitted, and nothing has been done on it for 14 days. Historical bids are left out of default counts but are shown with the toggle. |
| Customer wording | "not answered yet", "needs a supporting document", "Physical address", "12 recorded details · No linked project experience", "These records may refer to the same company or tender". |
| Company information | Corporate & KYC shows structured sections: legal identity, contact, addresses, directors & ownership, banking, advisers. Banking is masked for anyone who is not an owner or admin. Contamination is flagged, not shown as fact: a contact person that reads like a sentence, or an e-mail on another company's domain (e.g. elitekenya.com). |
| Selected document | A certificate inside a company profile opens as **its own document** (`/documents/{id}/selected.pdf`, its page range extracted on the fly; no duplicate file is stored). "Original source" opens the whole profile at that page. |
| Validity | The TCC wording "valid for twelve (12) months up to 11/09/2026" is read. Cards distinguish valid today, valid at the tender's closing, and renewal needed. **A company profile bundle has no expiry of its own.** Only the certificates inside it expire. Earlier builds gave the bundle the TCC's date and asked "Renew your company profile" (fixed and auto-corrected on existing data). |
| Personnel | Technical personnel and corporate officers (directors, shareholders, secretary) are shown separately in one canonical record. Completeness is judged by role, so an officer is never shown "4 to add". Project experience is never invented: "No linked project experience" is shown instead. |
| CV | The default export is a **professional CV** with no source annotations. "Internal review" mode keeps the sources. |
| Duplicates | `/reconcile` lists possible duplicate companies, tenders and bids. Companies are consolidated only when the registration numbers match, or when a person compares the certificates and types the number. **Names alone never merge.** Consolidation moves documents, facts, bids, projects, signatories, assets and declarations, then archives the other record with `merged_into`. Every step goes to the audit log. Tenders are linked, never merged. Duplicate bids are marked superseded. |
| Permissions | Director, authorised signatory and revision authorisation are separate roles. A member scoped to one company sees only that company, in the UI and the API. |

## 2. Acceptance scenario ("Demo Tender Consultancy")

Seeded on the dev instance (`/home/claude/dev/seed81.py`): 3 companies (Mlima Builders, Pwani Roads, Kati Supplies), 7 bids, at least 2 per company.

| Check | Result |
|---|---|
| Office shown as the organisation; filter never changes it | PASS (`test_office_is_the_organisation_and_filter_never_changes_it`, screenshots 0–1) |
| Office named like a company is prompted to rename | PASS (`test_office_named_after_a_company_is_prompted_to_rename`) |
| One opportunity assessed against all 3 companies | PASS (`test_one_opportunity_compared_and_assessed_for_several_companies`, screenshot 10) |
| Concurrent AutoCompile for 2 companies | PASS: two bids in "Studio is working" at once, each bound to its own company |
| Company document update affects only that company's tenders | PASS (`test_company_document_change_affects_only_that_companys_tenders`) |
| No leakage; member scoped to one company (UI and API) | PASS (`test_scoped_member_sees_one_company_in_ui_and_api`) |
| Aggregates correct | PASS: audit reports 22 actions for people (12 required before release) from 78 individual checks, and 6 filled by Studio |
| Findings consolidate; Studio fills known details | PASS (`test_findings_consolidate_into_one_task_and_studio_fills_known_details`) |
| Historical excluded from default counts | PASS (`test_historical_work_is_left_out_of_default_counts`) |
| TCC validity read; bundle never expires | PASS (`test_tcc_validity_wording_is_read`, `test_a_company_profile_bundle_never_expires_its_certificates_do`) |
| Certificate opens on its own | PASS (`test_certificate_inside_a_bundle_opens_on_its_own`) |
| Never merge on names | PASS (`test_reconciliation_never_merges_on_names`) |
| Structured company info; contamination flagged | PASS (`test_company_information_is_structured_and_flags_contamination`, screenshot 6) |
| Officers complete; professional CV has no sources | PASS (`test_officers_complete_and_professional_cv_has_no_sources`, screenshot 7) |

Full suite: **93 passed, 1 skipped**.

## 3. Your PAVICON data: how to check it

Run the read-only audit. It changes nothing.

    docker compose exec app python -m app.office_audit

The audit prints, for every office: whether the office is named like its company, each company with its registration number and where it was read from, each bid with its closing date and stage, possible duplicates, and the action measurements.

- **Two PAVICON company records:** open *My companies → Review possible duplicates*. If both carry the same registration number, consolidate. If one has no number, compare the two certificates of incorporation and type the number to confirm. The second record is archived, not deleted.
- **Three Kajiado bids:** the duplicates page lists them. Keep the one you worked on and mark the others superseded. All three closed on 11 Jun 2026 and are past, so after 14 days without activity they leave the default counts on their own.
- **Office name:** Organisation & team → Details → rename (e.g. "Samo's tender office"). Companies are not affected.

## 4. Legacy tender feed: audit result

The legacy Studio (`alternative-studio`) never had a live tender feed. Its Opportunities list was built from records seeded in the browser:
- demo tenders (ABC/XYZ/Rift Valley);
- historical examples (Kibirichia, Nyamache);
- Kajiado as a reference.

Its settings always showed "Official tender portals — Not connected", and the product screen map records the feed as "Partial — no live source". There are no retrieval code or document links to recover. Studio 1.8.1 does not invent a feed. Opportunities shows the tenders you add and the shortlist, with per-company assessment. A live source (e.g. tenders.go.ke) is a separate integration.

## 5. Migration, backup, rollback

- **Migration:** additive only (new nullable columns such as `Company.merged_into`, `Job.office.superseded_by`), applied on start. No data is removed.
- **Automatic correction:** auto-set expiry dates on company-profile bundles are cleared when the company page is next opened. Confirmed dates are never touched.
- **Backup before updating:** `docker compose exec db pg_dump -U studio studio > backup-before-1.8.1.sql`
- **Rollback:** `git checkout d93fc54 && docker compose up -d --build`. The added columns are ignored by 1.8.0.

## 6. Defect register

| # | Defect | Status |
|---|---|---|
| 1 | Sidebar presented the office as the company | Fixed |
| 2 | 545 actions: one per field/question | Fixed (consolidated + measurements) |
| 3 | Company profile bundle inherited the TCC's expiry ("Renew your company profile") | Fixed + auto-corrected |
| 4 | TCC "valid … up to dd/mm/yyyy" not read | Fixed |
| 5 | Corporate officers shown "4 to add" | Fixed |
| 6 | CV export carried source lines | Fixed (professional default, review mode separate) |
| 7 | Closed tenders listed first in "Continue working" | Fixed |
| 8 | Studio tabs showed the squeezed wordmark as the browser icon | Fixed (AutoBonds mark on every page) |
| 9 | Live tender feed | Not present in legacy; separate integration (open) |
| 10 | Google Fonts unreachable in offline environments | Cosmetic; system fonts used |
