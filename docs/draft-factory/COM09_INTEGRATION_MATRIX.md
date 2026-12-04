# COM09: Autonomous Commercial Intelligence and Market Agent Integration

Branch `convergence/one-studio-2.0`. Main is untouched. This adds no second Price Index, no second pricing engine and no
parallel orchestration. The Commercial Agent is a coordinator (`app/commercial.py`) over the services that already
exist. It runs as one resumable worker step (`commercial_intel`) on the existing task queue.

## 1. Integration matrix: reused vs extended

| Capability | Existing component (reused) | COM09 change |
|---|---|---|
| Bill reading and rate-book matching | QS engine `services/qs-boq` (`/v1/boq/price`) | Pricing now runs in a separate spawned process (`app/offload.py`), which fixes the large-BoQ worker deaths (section 5). |
| Company rates and quotations (tier B) | `PriceObservation` scope=private, `pricelib.find_for_lines` | Approved private rates rank first. Another organisation's private rates are never visible. |
| Price Index (tier C) | `PriceObservation` + `EvidenceRef`, `pricelib.suggestion` | `validation` and `meta` columns added (additive migration). The median is formed within one price basis only and excludes rejected observations. |
| Market research (tier D) | QS-service `MarketRunner` (OpenAI Responses + web search), families, `assess()`, `verify_page` | Per-run `max_tokens` / `max_web_searches` limits. A funding failure stops the run and is never retried. Stale-run detection. A deterministic fixture provider is used for tests. |
| Applying prices | `pricelib.accept` → QS `/rerun` (new QS revision) | `force=False` for the agent, so protected amounts are never forced. Applied by "Commercial Agent (provisional, not approved)". |
| Reconciliation | QS engine reconciliation in the run summary | Read and reported. No second reconciler. |
| Downstream refresh | `eng.reconcile` + `ts.save(origin="pricing")`, AutoCompile submission refresh | Runs once per coherent revision. The draft is not refreshed while the commercial ledger is open. |
| Orchestration | Worker task queue, `preparation.enqueue`, the worker's idle tick | New task kind `commercial_intel` (single per job) and `commercial.tick()` every 20 s. These replace browser polling. |
| Studio presentation | UX07 Command Centre (`app/command.py`, `command.js`) | Commercial sub-operations, the Market Rate Agent in the thinking strip, ledger events in the narrative, the authorise, proposals and quotations decisions, and the outcome panel. |
| Office | `/jobs/{id}/qs/market`, `/price-index` | Linked from Studio. Unchanged. |

## 2. Workflow (spec section 3)

1. QS pricing completes → `qs.price_task` enqueues `commercial_intel`.
2. The step reads the latest completed run: unpriced payable lines only. Prescribed, fixed and provisional amounts are untouched (tested: fixed amounts are identical before and after).
3. **Index pass.** Each line is matched against tiers B and C under the strict rules. Lines that pass are applied in one QS revision; lines that don't become proposals.
4. **Research pass** (only if authorised). The remaining product gaps are grouped into families and deduplicated, then researched in bounded batches via the QS Market Agent.
5. The worker tick collects finished searches. **Ingestion** is idempotent (row lock plus state check), deduplicated, and records evidence and full provenance.
6. The research evidence is reassessed under the same strict rules: applied, proposed or quotation required.
7. **Finish**: reconcile, count, record the value change, then refresh the technical costs and the draft once.

Every unresolved line carries one category: existing price, existing proposal, research needed, not authorised, research
running, research applied, research proposed, quotation required, composite rate, QS decision, specification
insufficient, budget exhausted or research failed.

## 3. Automatic-application rules (`commercial.check`)

A price is applied automatically only if every one of these holds:
- same unit;
- identity: exact key, or Jaccard ≥ 0.8 with the same spec;
- KES;
- pack of 1;
- fresh (within the freshness window);
- for web prices:
  - validated;
  - a published date or a successful page check (retrieval date is never treated as publication date);
  - VAT stated;
  - geography allowed by policy;
- private rates: approved rates only;
- a compatible basis: an installed line never uses a supply-only price without the organisation's configured fixing uplift.

A single observation is accepted only on an exact key. Several observations need a same-basis spread ≤ 1.6. A failed
page check is rejected (kept in the search history and never in the Index). Nothing is ever marked approved: approval
stays with the QS.

## 4. Policy, budget and expenditure (spec section 14)

- **Research authority** lives in organisation `settings.research` and is overridden per tender in `job.office.research`.
  - Defaults: `authorised: false` (existing projects never incur research silently), `max_tokens` 400,000, `max_web_searches` 80, `batch` 8, `max_usd` unset.
  - Owners and admins set it from Studio ("Authorise market research"): `POST /api/v2/projects/{pid}/commercial` with action authorise, pause, resume or withdraw.
- **Expenditure.**
  - Tokens and web searches are counted per batch.
  - USD is shown only when provider prices are configured (Studio settings `MARKET_PRICE_INPUT_PER_M`, `MARKET_PRICE_OUTPUT_PER_M`, `MARKET_PRICE_PER_WEB_SEARCH`). Otherwise Studio says "not known: provider prices are not configured" and never shows zero.
  - If a USD limit is set but cost is unknown, research is blocked rather than run blind.
- **Provider.** OpenAI Responses + web search, configured independently of the core extraction model (`MARKET_AGENT_MODEL`, `MARKET_PROVIDER`, `MARKET_COUNTRY`, `MARKET_CITY`). A funding failure (quota, billing, 401/402) stops paid work and keeps the results already gathered. It is not retried automatically.

## 5. Large-BoQ reliability (spec section 10)

- **Root cause.** The worker deaths on large bills (Deluxe Ventures) came from uvicorn's multiprocess supervisor. It pings every worker and kills one that does not answer within `--timeout-worker-healthcheck` (5 s). CPU-bound pricing (C extensions holding the GIL) in the request process starved the thread that answers the ping, so the worker was killed mid-request. The result was a RemoteProtocolError, with no OOM and no container restart.
- **Fix.** Pricing and re-pricing run in a spawned `ProcessPoolExecutor` (`QS_PRICING_PROCESSES`, default 1; tasks per process 20). The request worker stays responsive.
  - A dead pricing process becomes a 503 `retryable` response and the pool is rebuilt.
  - The longer health-check timeout (180 s) is no longer needed.
- **Tests.** A GIL-holding computation delays a pong thread when run inline and does not when offloaded. A killed child is reported and the next call succeeds.

## 6. Limitations and multi-lot issues

- **Web prices are Nairobi-market supply prices.** Delivery and transport to a specific site, and site-specific installation, are not modelled. Unless the organisation's policy lists the site region (or `"*"`) in `auto_apply_web_regions`, such prices are proposed rather than applied.
- **Composite rates** (work items: excavation, concrete, labour-and-material) are not researched. They need a rate build-up by the QS (`composite_rate`).
- **Multi-lot tenders.** The ledger follows the job's latest QS run. Where lots are priced as separate bills within one job, the agent treats all payable lines together: lot-level budgets and lot-level research limits are not separated. Per-lot reporting is a later improvement.
- **Provider cost.** USD expenditure depends on configured provider prices. Without them only tokens and searches are reported.
- **Live provider.** Research quality depends on what suppliers publish. Items with no published price become `quotation_required`.

## 7. Evidence

- **Browser independence.** Every test drives the agent only through `run_pending()` and `commercial.tick()`. There is no HTTP client polling and no browser.
- **Restart and idempotency.**
  - A search that died with the service is collected as `interrupted`, and its unfinished lines go back to the queue.
  - A concurrent duplicate ingestion is kept once.
  - Re-collecting a finished search adds nothing.
- **Paid research.** Tests use the fixture provider (no web, no OpenAI, no cost). No paid research was run against any private tender workspace.
