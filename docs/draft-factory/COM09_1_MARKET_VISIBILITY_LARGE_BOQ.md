# COM09.1: Market Intelligence visibility and the large-BoQ workbook fix

Branch `convergence/one-studio-2.0` (baseline UX09 `758536f`). Main is untouched. No CI10 branch or commit exists on the
remote, so this correction was built on the current convergence head and is ready to sit alongside CI10 when CI10 arrives.

## 1. Market Rate Agent (presentation over COM09, no new backend agent)

**State model.** `commercial.market_view(s, job)` derives the agent's state from records COM09 already keeps:

- the research policy;
- the commercial ledger (line categories, counts, batches, events);
- `MarketSearch` rows, including searches the QS starts in Your Office;
- the evidence observations the research saved;
- any pending `commercial_intel` task.

There is no task kind, worker, queue or paid call of its own.

| State | When |
|---|---|
| idle | No priced bill yet, or nothing needs research |
| awaiting authorisation | Product lines have no usable Price Index price and research is not authorised |
| queued | Authorised; the next batch waits on the worker |
| researching | A search is genuinely running in the QS service |
| paused | Paused by you (or a pause recorded by the ledger) |
| interrupted | The last batch died with the service; its lines are re-queued |
| budget exhausted | A token, web-search or USD limit has been reached |
| completed | Research done; the outcome stays visible |

**Metrics shown:**

- eligible product lines and lines waiting;
- distinct specifications researched;
- lines answered from the existing Price Index;
- supplier observations and verified observations (counted from the observations' own provenance);
- provisional rates applied, researched prices proposed, quotations still needed;
- tokens, web searches, known expenditure (USD/KES only when provider prices are configured: "not known", never zero);
- remaining budget.

**Live activity.** While a batch runs, the card shows:

- elapsed seconds from the search's own start time;
- the batch's progress (done / total, and the current item), as last reported by the QS service through `commercial.collect` on the worker tick, without any extra service call from the browser;
- the current research stage.

**Studio.**

- **Card.** The seventh agent appears on Workspace and Activity as a wider card.
  - It carries the authorise, pause, resume, inspect evidence (Price Index) and review proposed prices actions.
  - Authorise and pause or resume are shown to owners and admins only; the endpoint enforces this.
- **Thinking strip.** The agent appears there only while a search is running.
- **Narrative.** Research events are attributed to the Market Rate Agent.
- **Attention area.** "Authorise market research", "Authorise additional market research" or "Resume market research" is now a customer decision in the Workspace attention area. It is no longer filed under professional review.

**The Commercial Agent stays the coordinator** of pricing, reconciliation and downstream revisions. While a research batch
runs, it shows "waiting for the Market Rate Agent's research batch". All COM09 safeguards are unchanged:

- the policy endpoint is owner/admin only;
- research needs authorisation and stops at the budget and funding limits;
- the strict evidence rules apply;
- applied rates are provisional, never approved;
- protected amounts are never forced.

## 2. Large-BoQ failure: "Too many fields. Maximum number of fields is 1000."

**Failing request.** `POST /jobs/{jid}/qs/reprice` from the Office QS workbook. "Market Agent: research selected" used the
same form, so it also posted to `/jobs/{jid}/qs/market/research`.

**Root cause.**

- The workbook was one HTML form with a named rate input (`rate_<item>`) and a named selection box (`item_ids`) for every payable line.
- Browsers send every named input, including empty ones.
- Starlette's form parser (`Request.form()`, `max_fields=1000`) refuses the request before Studio's code runs, and FastAPI returns `{"detail": "Too many fields..."}` as raw JSON.
- Any bill over about 1,000 rate inputs (the Deluxe bill has 2,541) could therefore not be saved, re-priced or researched from the workbook.
- The market proposals page had the same pattern: one `choice_<item>` select per open line. Its markup was also corrupted: a cost paragraph had been pasted inside two tag attributes.

**Audit of large-workbook operations.**

| Operation | Before | Now |
|---|---|---|
| Save rates and re-price | One field per line | `POST /qs/reprice.json` with `{run_id, rates: {changed only}}`. Validated as a whole: every change must be valid or nothing is saved (one pricing revision). A request made against an outdated run is refused (409). Fixed and percentage lines cannot be edited. |
| Apply rate to selected lines | Client side, then the full post | Client side, then the same changed-only save |
| Market Agent: research selected | Full form | `POST /qs/market/research.json` with `{item_ids: selected}`. Still bounded by `MAX_RESEARCH` searches. |
| Market proposals: put prices on the bill | One select per open line | `POST /qs/market/accept.json` with `{choices: chosen only}` |
| Commercial approval | Small form (run id and resolution codes) | Unchanged (not affected) |
| Technical programme form (`/jobs/{id}/technical`) | 5–6 fields per activity | Not affected at current scale (activities are work packages, not BoQ lines). Listed for watch: about 160 activities would reach the limit. |

**Guards and recovery.**

- Server request limits were not raised. The JSON endpoints have their own bounds (4 MB, 20,000 changes), which return actionable 413 messages rather than truncating.
- Unsaved rates are kept in the browser's session storage. They are restored after a failed request or a reload; an earlier run is flagged, and they can be discarded.
- Errors are shown inside the workbook and name the line. The page is not left.
- Any Office form post that fails with an HTTP error (including the field-limit error) is now answered with an Office page that explains what to do next, never raw JSON. API and fetch requests keep their JSON errors.
- The QS engine now refuses a document with no readable bill lines with a clear 422. Before, it crashed while writing an empty workbook.
- Workbook rate cells now have a visible control boundary (WCAG 1.4.11), found by the contrast audit.

## 3. Also corrected

- COM09 test and presentation: the Commercial card no longer pretends to be the researcher; the Market Rate Agent card does.
- The UX07 agent list now includes the seventh agent.

## 4. Evidence

`tests/test_zcom091_market_large.py`:

- **Market Rate Agent.**
  - It is visible before authorisation; the authorise decision is prominent; nothing is paid.
  - After authorisation from Studio it is queued; then researching, with its start time and progress, in the thinking strip.
  - It completes with its observations, verified count, spend and remaining budget, and its events appear in the narrative.
  - Pause and resume work; rates stay provisional.
- **Large workbook.**
  - A synthetic bill of 3,450 lines is priced by the real QS engine, giving at least 3,000 payable lines.
  - The page renders no per-line form fields.
  - The old post is reproduced: it fails with "Too many fields", now rendered as guidance.
  - An invalid change saves nothing and names the line; an outdated run is refused.
  - 3,000 changed rates are saved as one new pricing revision (provisional).
  - "Research selected" sends only the identifiers.

`scripts/com091_walkthrough.py` produces the screenshots and contrast report: awaiting authorisation, researching (with
the Activity view), completed, and the large workbook (refused change, restored entries, saved).
