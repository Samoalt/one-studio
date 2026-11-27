# Integration brief: QS BoQ Service → ONE STUDIO

This brief is for the engineer or coding assistant wiring this service into the ONE STUDIO repo (`Samoalt/alternative-studio`). Studio is the web app on port 3100 and runs in Docker locally. Read this whole file before changing anything.

## 1. What this is
A standalone pricing engine for tender Bills of Quantities. Studio sends it a tender PDF and a rate book. It returns a priced BoQ (Excel and PDF) and a per-line report, and each line has a status the QS works through. The engine logic is already built and tested. **Your job is integration, not re-implementation.**

## 2. Hard rules
1. **Do not re-implement or "simplify" the pricing logic** in Studio (JS/TS or otherwise). Studio calls the HTTP API. Everything under `app/boq/` is the engine; change it only to fix a failing test, and keep `pytest -q` green.
2. **Studio owns tenders, users, files and permissions.** The service is internal; the browser never calls it directly. Add Studio server/API routes that proxy to it and hold `BOQ_API_KEY`.
3. **Jobs are immutable.** Every `reprice` / `market-prices` call returns a **new** job id (`previous` links back). Store the latest job id against the tender in Studio's data model, and keep the history.
4. **Item IDs (`I0001`…) are stable** for the same tender PDF. Store QS decisions against them.
5. **Do not create a second rate store or knowledge store.** Rate books are uploaded per run (or stored in `RATE_LIBRARY_DIR`). QS knowledge lives in the service's `KNOWLEDGE_DIR` volume and is managed only through `/v1/qs/*`.
6. **No hard-coded project or company data** (no Kajiado, PAVICON or Handbook assumptions in Studio code). Region, policy and rate book are per-tender or per-company settings.
7. If a form-completion service is already deployed that also exposes `/v1/boq/*`, **route all BoQ traffic to this service** (`qs-boq:8091`). Remove or ignore the BoQ routes on the form service. This service is the newer engine (market prices, override history).

## 3. Steps
1. **Add the service.** Copy this folder to `services/qs-boq/` in the Studio repo. Merge `docker-compose.boq.yml` into the compose setup: service `qs-boq`, port 8091, volumes `boq-jobs` and `qs-knowledge` (`qs-knowledge` must persist). Add `BOQ_SERVICE_URL=http://qs-boq:8091` and `BOQ_API_KEY` to Studio's env.
2. **Add Studio server routes** that proxy to the service. `studio-client/qsBoq.js` is a ready fetch client to use or port. Routes needed:
   - price a tender;
   - get a job's report;
   - get the work queue;
   - reprice;
   - download files (stream `priced_boq.xlsx` and the PDFs through Studio);
   - get and put knowledge (admin only).
3. **Persist** for each tender: `boq_job_id` (latest), the job history, `library_key`, `region`, the rate book used, and the summary (`total`, `firm_value_pct`, `by_status`).
4. **Build the UI in the existing tender workspace.** Don't make a separate app.
   - **Price BoQ action:** pick a rate book (upload, or a stored `library_id`), pick a region (for the Costs Handbook: Nairobi, Central, S. Rift, etc.), add an optional company price list, then run.
   - **Summary card:** total, firm %, value at "closest" and "market", lines with no rate, and download buttons.
   - **QS review table** from `GET /items?status=market,closest,none,policy`. Show:
     - description, unit, qty, status, rate, and the basis (`basis[]`, the "why");
     - up to 3 `alternatives`.

     The QS can type a rate, or pick an alternative (send `{code, factor}`). One Save triggers one `reprice` call carrying all the edits; then switch to the new job id.
   - **Build-up details:** expand a line's `components[]`. Each component has a code, description, unit, rate, qty and note.
   - **Company settings page (admin):** edit policy (prelims %, profit & attendance %, market uplift %, VAT basis), synonyms and recipes through `/v1/qs/knowledge/*`.
5. **Status colours / labels** (use these exact names):
   - green: `matched`, `learned`, `converted`, `user`, `fixed`;
   - blue: `built_up`, `scaled`, `derived`;
   - purple: `market`;
   - amber: `closest`, `policy`;
   - grey: `included`;
   - red: `none`.

## 4. The sourcing (search) module: planned, built separately
A separate service will find supplier and market prices online. It talks to this service through two endpoints only:
- `GET /v1/boq/{id}/sourcing?status=none,closest` returns, for each line: `item_id`, `description`, `search_hint`, `spec` (sizes / amps / cores / class that a price must respect), `unit`, `qty`, `bill`, `leadin`, plus the job's `rate_basis` (VAT-inclusive or not, KES).
- `POST /v1/boq/{id}/market-prices` with `{"prices": [{item_id, price, unit, vat, price_basis, confidence, sources[]}], "force": false}`. It returns a new job id plus `accepted` and `rejected`. See the README, section "Market prices", for the rules.

In Studio, add a "Find market prices" action **behind a feature flag** that calls the sourcing module when it exists. Until then, leave only the endpoint plumbing in place. Market lines show their source links in the review table, and the QS confirms each one (as a normal reprice) or replaces it.

## 4b. QS agent (see AGENT.md)
- **Review screen:** add an "Agent" tab that reads `GET /v1/boq/{id}/agent`. Show each proposal with:
  - the engine rate and the agent rate, and the value change;
  - the components (code × qty) and any allowances;
  - the rationale and confidence;
  - spec page links.
- **Actions:**
  - Accept, which calls `/agent/accept` and is learned;
  - Reject (with a reason), which calls `/agent/reject`;
  - Edit, which uses the normal `reprice` with the QS's own rate or code.
- **Questions:** render each one as a choice using its options. The answer goes through `reprice`.
- **Routed lines:** feed them to the sourcing module's queue.
- **Running it, two options:**
  - Server-side: set `AGENT_PROVIDER`, `AGENT_MODEL` and the key on the qs-boq container, then call `/agent/run`.
  - Studio's own assistant: load `/v1/agent/tools`, and proxy each tool call to `/v1/boq/{id}/agent/tools/{name}`.
- **Never** let the assistant write rates through `reprice`. Proposals must go through `propose`, so the service computes and checks them.

## 5. Acceptance tests
1. `cd services/qs-boq && pip install -r requirements.txt -r requirements-dev.txt && pytest -q`: **35 passed**.
2. `docker compose up`, then `GET http://localhost:8091/health` returns `{"ok": true, "service": "qs-boq"}`.
3. **Full flow from the Studio UI:**
   1. Upload `tests/fixtures/synthetic_finishes_bill.pdf` with `tests/fixtures/ladder_library.csv`. You get a job, the summary shows a total, and the Excel download opens with the rate, amount and TOTAL rows.
   2. Edit a `none` line's rate and save. You get a new job id, the line is `user`, and the earlier edits are still there.
   3. Price the same PDF again. The line edited in step ii now comes back `learned`.
4. **Regression on a real tender** (if the files are available): Kajiado SDHUD/784/ONT/028/2025-26 + Costs Handbook 2025/26, region `S. Rift`. Expected:
   - about 760 lines;
   - total about KES 365M;
   - firm about 78%;
   - about 173 lines with no rate.

   Treat these as a baseline. They should not drop after the integration.
5. The browser never sees `BOQ_API_KEY`. The service port is not exposed outside the Docker network in production.

## 6. Don't
- Don't recalculate amounts or totals in Studio from your own logic. Display the report's `amount` and summary. The Excel file has live formulas.
- Don't let the frontend edit the knowledge JSON files on disk. Use the API.
- Don't commit rate books, company price lists, or tender PDFs that contain client data.
