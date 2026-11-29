# STUDIO_MASTER_ARCHITECTURE

How ONE STUDIO is built today (1.8.4), and the boundaries every new build must respect.

## Runtime

| Process | Code | Role |
|---|---|---|
| **app** (port 3200 on the owner's Mac) | `app/main.py` + routers | Web pages, the Studio journey (`/`), the APIs (`/api/v2/*`). Server-rendered Jinja |
| **worker** | `app/worker.py` | Durable task queue (`tasks` table): reading tenders and company documents, preparation passes, pricing, the technical proposal, compiling submissions. Refreshes the market feeds when idle |
| **qs-boq** (internal port 8091) | `services/qs-boq` | Stateless-by-run QS engine: BoQ extraction, the pricing ladder, the QS agent, the market-price agent. Studio owns storage; the service keeps job folders and QS knowledge |
| **db** | Postgres (SQLite in tests and dev) | All records. Additive migrations at start (`db._add_missing_columns`), partial unique indexes |
| storage volume | `STORAGE_DIR` | Originals (by sha), previews, market documents, execution assets (outside the web root) |

## Layers (dependency direction: top may call down, never up)

```
 Journeys / pages           Studio journey (studio_api, static/studio), Your Office (office_*, company_*, workstation_*,
                            market_*, cost_*, settings_*), Submission Studio (submission_routes, execution_routes)
 Orchestration              autocompile.py (state machine over the records), worker.py
 Intelligence (may use AI)  extraction.py, tender_intel.py, criteria.py, form_agent.py, technical_studio.py (agent),
                            qs-boq agent + market agent
 Deterministic engines      requirements.py, clarifications.py, evidence.py, evidence_intel.py, matching.py, binding.py,
                            integrity.py, instances.py, template_engine.py, technical.py (CPM), budget.py, pricelib.py,
                            reconcile.py, office.py, market.py
 Composition / assurance    submission.py (examine, compose), document_design.py, exports.py, cv.py, viewer.py
 Data                       models.py, db.py, kgraph.py (identity), documents.py (vault)
```

## Boundaries (permanent)

1. **The tender decides what is produced.** The requirement register (Tender Master) is the authority. Composition consumes approved outputs and never discovers requirements or forms itself (target; today the composer still selects forms).
2. **AI proposes, code decides.** Model outputs are accepted only through deterministic checks:
   - quotes found verbatim on the page;
   - URLs from the search;
   - amounts recomputed by the code;
   - forms found on their source pages (to add).
3. **One calculation, one place.** BoQ arithmetic happens in `qs-boq`, scheduling in `technical.py`, validity dates in `evidence.py`, and money formatting in one helper per module. Nothing recomputes another engine's result.
4. **Generation and assurance are separate.** The Examiner and the (planned) PDF auditor never write the outputs they judge.
5. **Organisation scope everywhere.** Every path is ownership-checked in `auth.guard` (`_OWNED`), and member scope uses `auth.scope_allows`. Market data is the only cross-office data, and it is public.
6. **Every document opens inside Studio.** The Universal Viewer fetches through the document's own route, so ownership and scope rules apply.

## The submission pipeline (target, with today's state)

| Step | Module | Today |
|---|---|---|
| Read tender | extraction, tender_intel, **requirements**, **clarifications** | Register and clarifications deterministic (1.8.4) |
| Qualify | evidence_intel.assess, matching | Works; scoring simulator not built |
| Prepare forms | template_engine, instances, form_agent, integrity | Discovery not grounded; compiler feed open |
| Evidence | evidence, evidence_intel | Works when the register is complete |
| Price | qs-boq, qs.py, pricelib, budget | Prelim classification and summary reconciliation open |
| Technical | technical_studio, technical | Works; AutoCompile gating open |
| Security | evidence_intel (security workflow), clarifications | Handoff only |
| Examine | submission.examine | Works over records |
| Compose | submission.compose, document_design | Works |
| **Audit the PDF** | (new) | Not built |
| Execute | execution.py | Works |
