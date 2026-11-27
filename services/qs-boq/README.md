# ONE STUDIO — QS BoQ Service

Reads the Bills of Quantities in a tender PDF and prices every line the way a quantity surveyor would. Lines are priced from a rate book (e.g. the Costs Handbook), the company's own price list, and learned QS decisions. It handles unit conversions, composite build-ups, size and class scaling, extra-over items and preliminaries policy.

**Outputs**
- `priced_boq.xlsx`: Priced BoQ (rate, amount, total at the bottom), plus Build-ups, By bill and QS review sheets.
- `tender_priced.pdf`: the tender with rates written onto the BoQ pages.
- `boq_pages.pdf` and `boq_review.pdf`: the BoQ pages only (the review copy carries a colour-coded status layer).
- `report.json`: every line with status, rate, basis and alternatives.

It is a standalone, stateless-by-run HTTP service (FastAPI, port **8091**). Studio (port 3100) owns tenders, users and storage. This service keeps only job folders and the company's QS knowledge.

> **Integration:** see **INTEGRATION.md**. It is written as a brief for the engineer or coding assistant wiring this into Studio.

## Run
```bash
docker compose -f docker-compose.yml -f docker-compose.boq.yml up -d --build   # from the Studio repo root
curl localhost:8091/health
curl -F tender_pdf=@tender.pdf -F rate_library=@Costs_Handbook.xlsx -F region="S. Rift" localhost:8091/v1/boq/price
```
Local without Docker: `pip install -r requirements.txt -r requirements-dev.txt && uvicorn app.main:app --port 8091`.
Tests: `pytest -q` (43 tests).

**Local QS workbook (spreadsheet UI + both agents on your OpenAI key): `./run.sh` or `run.bat`, then http://127.0.0.1:8091. See RUN_LOCAL.md.**

## Environment
| Var | Default | Purpose |
|---|---|---|
| `JOBS_DIR` | `/data/boq-jobs` | One folder per run (inputs, outputs, `overrides.json`, `report.json`). Runs are immutable: every reprice creates a new job id linked by `previous` |
| `KNOWLEDGE_DIR` | `/data/qs-knowledge` | Company QS knowledge and learned mappings. **Must be writable and persistent** |
| `RATE_LIBRARY_DIR` | `/data/rate-library` | Named rate books for `library_id=` |
| `BOQ_API_KEY` | unset | If set, send `x_api_key` (form field) or the `X-API-Key` header (JSON endpoint) |
| `CORS_ORIGINS` | `http://localhost:3100` | |

## API (full schema in `openapi.json`, live docs at `/docs`)
| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | |
| POST | `/v1/boq/extract` | Read the bills only (no pricing) |
| POST | `/v1/boq/price` | `tender_pdf` + `rate_library` (or `library_id`). Optional: `company_rates`, `region`, `rate_overrides`, `policy`, `remember` |
| GET | `/v1/boq/{id}` | Full report |
| GET | `/v1/boq/{id}/items?status=market,closest,none,policy` | QS work queue |
| POST | `/v1/boq/{id}/reprice` | `rate_overrides` JSON `{item_id: rate}` or `{item_id: {"code": "R0041", "factor": 1}}`; `null` removes an override. Keeps the job's earlier overrides; learns the new ones (`remember=true` default). Only changed lines are re-priced (~1 s; PDFs rendered on first download); `full=true` runs the whole engine. Returns a new id |
| GET | `/v1/boq/{id}/files/{name}` | `priced_boq.xlsx`, `tender_priced.pdf`, `boq_pages.pdf`, `boq_review.pdf`, `report.json` |
| GET | `/v1/boq/{id}/sourcing?status=none,closest` | **Sourcing hook.** Lines for the search module: search hint, spec attributes, unit, qty, rate basis (VAT) |
| POST | `/v1/boq/{id}/market-prices` | **Sourcing hook.** JSON `{"prices": [...], "force": false}`; returns a new id plus `accepted` and `rejected` |
| GET / PUT | `/v1/qs/knowledge/{synonyms\|recipes\|policy}` | Company QS knowledge (PUT writes the company layer; shipped defaults stay) |
| GET / POST | `/v1/qs/mappings/{library_key}` | Learned mappings (view / teach one directly) |

| GET | `/v1/agent/tools` | QS agent tool definitions (JSON schema) |
| POST | `/v1/boq/{id}/agent/tools/{name}` | Run one agent tool: `open_lines`, `item_context`, `search_rates`, `spec_search`, `evaluate`, `propose`, `ask_qs`, `route` |
| POST | `/v1/boq/{id}/agent/run` | Start the built-in agent on the job's open lines (needs `AGENT_PROVIDER` and a key) |
| GET | `/v1/boq/{id}/agent` | Run status, proposals, questions, routed lines |
| POST | `/v1/boq/{id}/agent/apply` · `/accept` · `/reject` | Put proposals on the bill · accept them (QS decision, learned) · reject them |
| POST | `/v1/boq/{id}/agent/answer` | QS answers an agent question `{item_id, answer}`; re-run with `{"item_ids": [...]}` |
| POST | `/v1/boq/{id}/market/run` | **Market agent** (OpenAI web search): routed lines + `item_ids` + `statuses`. Background |
| GET | `/v1/boq/{id}/market` | Market run status and per-line offers (grounded links, unit price on rate-book VAT basis, suggested median) |
| POST | `/v1/boq/{id}/market/accept` | `{item_id, candidate: n \| "suggested"}` or `{item_id, price}` (own quote) → `market` line, new id |
| POST | `/v1/qs/market-policy` | Fixing uplift % on supply prices, VAT %, max age; with `job` re-prices its market lines |
| GET | `/v1/boq/{id}/sheet` | Spreadsheet view: rate book / market / our rate / amount per line + agent state |
| GET | `/v1/jobs` · `/v1/config` | Local jobs (latest versions) · what is configured (never the key) |
| GET | `/` | The QS workbook UI |

**QS agent:** see **AGENT.md** (OpenAI setup: `.env.example`, `scripts/agent_smoke.py`) and **STUDIO_QS_AGENT.md** (how it fits Studio). The agent proposes and the QS accepts. Rates are always computed by the service from rate-book components.

Item IDs (`I0001` …) are stable for the same tender PDF, so Studio can keep QS decisions against them.

## How it reads the bill
- **Columns from each page's own header** (ITEM / DESCRIPTION / UNIT / QTY / RATE / AMOUNT). It copes with QTY placed before UNIT, quantities that drift into the RATE column, pages with no DESCRIPTION header, and "Lump / Sum" written over two lines.
- **QS context:**
  - every item carries its bill, element and heading, plus the **lead-in** paragraph above it ("In-situ vibrated reinforced concrete class 25 MPa in:");
  - sub-headings ("Reducers", "Unions") are kept;
  - lettered lead-ins with roman sub-items ("K Miniature circuit breakers … i) 10A SP MCB") are kept together;
  - **"ditto"** is resolved ("50mm ditto" becomes "50mm full way gate valve …").
- **Item kinds:**

  | Kind | What it is | How it is priced |
  |---|---|---|
  | `measured` | unit + quantity | rate × quantity |
  | `sum` | item / lump sum | lump sum from the library |
  | `prelim` | preliminary clause | priced only on a confident match |
  | `fixed` | prime cost / provisional sum, or any amount the employer printed | stated amount kept unchanged; amounts written in words are parsed too ("Two Million, Five Hundred Thousand") |
  | `percent` | profit and attendance, overheads | % × the sums directly above it |

- **Left out:** summary, collection and grand-summary pages, and running totals.

## How it prices: the QS resolution ladder
Every line goes down the ladder and stops at the first step that gives a defensible rate. The step is recorded in the line's status, and the workings go in the **Build-ups** sheet.

| # | Status | What it does |
|---|---|---|
| 1 | `user` | QS override for this tender |
| 2 | `fixed` | PC / provisional sum as printed |
| 3 | `learned` | A decision the QS made before on the same description (any tender) for this library |
| 4 | `matched` / `converted` | Direct match, or the same rate in another unit: m³→m² by thickness, m²→m for DPC/membranes, m²→nr by window/door size, kg↔m by steel section mass |
| 5 | `built_up` | **Recipes** price composite items from parts, e.g. plaster by thickness, paint system = skim + undercoat + n finishing coats, window by area, screed to receive tiles, steel member by mass. Strips priced by girth |
| 6 | `scaled` | Interpolate/extrapolate within one product family by size or concrete class (e.g. 15mm plaster from 12/24mm rates; class 20 from 15/25) |
| 7 | `derived` | Extra-over = composite rate − base rate |
| 7a | `market` | Price from the sourcing (search) module, with its sources; flagged for the QS to confirm. Never learned |
| 8 | `closest` | Best unit-compatible rate (≥ `closest_floor`), flagged with the reason |
| 9 | `policy` | Preliminaries as % of measured works by clause weight, attendance/profit %, allowance items |
| 10 | `included` | Prelim clauses deemed included in rates |
| — | `none` | Left for the QS (or a supplier quote) |

**Hard rules at every step:**
- units must agree (SM = m², LM = m, No = Nr …);
- sizes are compared number by number;
- class/mix, bar, amps, cores, material, work type and trade (electrical vs plumbing) must not conflict.

## QS knowledge: how it generalises to any tender
Shipped defaults live in `app/boq/knowledge/`. A company copy in `KNOWLEDGE_DIR` overrides them. Nothing in them is project-specific.

| File / API | Purpose |
|---|---|
| `synonyms.json` — `GET/PUT /v1/qs/knowledge/synonyms` | Thesaurus: word groups (render = plaster, cill = sill…) and phrases (damp proof course → dpc) |
| `recipes.json` — `/v1/qs/knowledge/recipes` | Composite build-ups. Each recipe has: a pattern, units, and components (query, unit, qty expression, optional `if`, `work` filter). Builtins: `coats`, `finish_coats`, `thick`, `girth_m`, `per_m`, `w`, `h`, `area`, `steel_kg_per_m` |
| `policy.json` — `/v1/qs/knowledge/policy` | Region, VAT basis, thresholds, prelims %, clause weights, profit & attendance %. **Set by the company**: the defaults are placeholders |
| `mappings/<library_key>.json` — `GET/POST /v1/qs/mappings/{key}` | Learned mappings. Every QS override sent with `remember=true` (default on `/reprice`) is saved against the item's description signature and reused on later tenders |
| `company_rates` upload on `/v1/boq/price` | Company price list / supplier quotes, checked before the rate book |

**The loop:**
1. Price the tender.
2. Work the `closest` and `none` queue (`/items?status=closest,none`).
3. `/reprice` with the QS rates.
4. Those decisions are learned, so every later tender starts with fewer open lines.

## Rate library format
**Costs Handbook for Construction Works (2025/2026 consolidated workbook)** is read natively: Regional Rates (one column per region) + CPU Rates, with the handbook's own "Ditto" rows resolved. Pass `region` (e.g. `S. Rift` for Kajiado, Nakuru, Narok). Handbook rates include 16% VAT.

Any sheet with a header row containing **Description** and **Rate**, plus ideally Unit, Code and Trade/Section. Rows with a description but no unit or rate are read as section headers (the trade). `tests/fixtures/SAMPLE_rate_library.xlsx` shows the shape. **Its rates are placeholders for testing only.**


## Market prices (contract for the sourcing module)
Each price posted to `/v1/boq/{id}/market-prices`:
```json
{"item_id": "I0457", "price": 2150, "unit": "nr", "vat": "incl|excl", "price_basis": "supply|supply_fix",
 "confidence": 0.8,
 "sources": [{"supplier": "…", "url": "https://…", "price": 2150, "as_of": "2026-11-20"}]}
```
**Validation and conversion**
- **Rejected** (each with a reason): the unit doesn't match the bill unit, the `item_id` is unknown, or the line is already firm and `force=true` was not sent.
- **VAT:** the price is put on the rate book's VAT basis (`policy.rates_include_vat`, `market_prices.vat_pct`).
- **Supply-only prices:** `market_prices.supply_only_uplift_pct` is added to get a supply-and-fix rate. The company sets this; the default is 0, and the line then says no uplift was set.

**Result**
- The line becomes `market`. Its sources appear in the basis and in the QS review sheet, and the workbook total shows market value on its own row.
- Market prices are **not** saved as learned mappings, because they go stale. A QS who accepts one can confirm it through `/reprice`, and from then on it is a learned QS decision.


## Known limits
- Scanned (image-only) bills need OCR first.
- Collection and summary pages are not filled in on the PDF; the workbook carries the totals.
- The tender's own VAT and contingency lines on the Grand Summary are left to the QS. Costs Handbook rates already include 16% VAT.
- Policy defaults (prelims 6%, profit & attendance 5%, allowances 0.5%) are placeholders until the company sets them.
- The pricing is only as good as the rate book's coverage. Specialist M&E equipment and light fittings usually need supplier quotes (`company_rates`) or market prices.
