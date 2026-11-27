# QS workbook — run it on your machine

A local app for pricing a tender BoQ: a spreadsheet in your browser, the pricing engine, and two AI agents on your OpenAI key.

```
tender PDF + QS rate book ──► engine prices what it can ──► QS agent works the open lines ──► market agent prices products
                                        │                          │ (rate-book build-ups)          │ (web search, Kenya)
                                        ▼                          ▼                                ▼
                    Item | Description | Unit | Qty | Rate book | Market rate | Our rate | Amount | Source
                                                                                  ▲
                                                                     the QS edits this column
```

## 1. Start it

You need **Python 3.10+** and an **OpenAI API key** whose account has access to a GPT-5.x model and the web search tool.

| | |
|---|---|
| macOS / Linux | `./run.sh` |
| Windows | double-click `run.bat` |

On the first run the script does three things:
- It creates `.venv` and installs the packages.
- It creates `.env` from `.env.example`.
- It opens **http://127.0.0.1:8091**.

Put your key in `.env` (`OPENAI_API_KEY=sk-...`), check that the model names in it are ones your account has, and start it again. The top-right badge then says *OpenAI key set*.

The key is only read by the local server. The browser never sees it, and `/v1/config` only reports whether a key is set. The app listens on 127.0.0.1 only.

Data lives in `./data`:
- `jobs/` holds one folder per priced version.
- `knowledge/` holds learned rates and company policy.
- `rate-library/` holds rate books you want to reuse. Drop `Costs_Handbook.xlsx` there and it appears as a choice on the New BoQ form.

## 2. Use it

1. **New BoQ.**
   - Upload the tender PDF and your rate book (the Costs Handbook .xlsx works as it is).
   - Optionally add a company price list, and the rate-book region column (e.g. `S. Rift` for Kajiado).
   - The engine reads the bills and prices every line. A 700-line tender takes about a minute.
2. **Run QS agent.** It works the lines the engine couldn't price, or only priced on a weak match. Largest value first; set how many lines per run. For each line it does one of three things:
   - **proposes** a rate built only from rate-book items (the server computes the rate; the model can't type one);
   - **asks you** a question, which appears under *Questions*;
   - **routes** the line to the market. Light fittings, switchgear, pumps and other manufactured products go there.

   When the run ends, **Put N proposals in the sheet**: they appear in *Rate book* and *Our rate* as `Agent · 0.85`.
3. **Search market prices.**
   - The market agent searches the web (located in Nairobi) for every routed line, plus all no-rate lines if you tick the box.
   - *Market rate* shows the median of the usable offers. Click a line to see each offer: supplier, product, link, VAT, pack size, date and how well it matches the spec.
   - **Use** puts that price on the bill (status *Market price*). You can also enter your own quote.
   - **Fixing uplift %** is added to supply-only prices for labour, accessories, transport and margin. It defaults to 0 until you set it.
4. **Edit like Excel.**
   - Type in *Our rate*; Enter or the arrow keys move between cells, and you can paste a column copied from Excel. Edits stay yellow until you click **Save changes**.
   - Saving re-prices the bill in about a second and remembers your rates for the same wording on future tenders.
   - Agent and market rates are never learned until you accept them.
5. **Accept or reject** agent rates one by one or in bulk (*Accept agent ≥ 0.85*). Answer the agent's questions; it then re-prices that line with your answer.
6. **Export.**
   - *Export .xlsx* gives the priced BoQ with build-ups, totals per bill and a QS review sheet.
   - *Priced PDF* gives the tender with the rates written onto the BoQ pages. It is rendered on first download after edits.

Every save makes a new version of the job: nothing is overwritten. The dropdown at the top shows the latest version of each BoQ.

## 3. What the agents can and can't do

**QS agent** (OpenAI Responses API with function tools)
- It reads the line, its lead-in and headings, the neighbouring rates and the specification pages, then searches your rate book.
- It proposes rate-book codes × quantities plus named allowances, capped at 25% in total. The rate is computed by the server.
- It can't invent a code or a number; evaluate rejects anything not in the rate book.

**Market agent** (OpenAI Responses API with the hosted `web_search` tool)
- It returns supplier offers as JSON. The code then:
  - drops any offer whose link isn't one of the pages the search actually returned;
  - divides pack prices by pack size;
  - aligns VAT to your rate book (16% by default);
  - flags prices older than 90 days and products that differ from the spec;
  - lists non-KES prices but never uses them for a rate.
- With `MARKET_VERIFY_PAGES=1` the server also opens each page and checks that the price appears on it ("price seen on page").
- Some shops build their pages with JavaScript, so a missing check doesn't mean the price is wrong. Open the link.

Web prices are a starting point, not a quotation. For large items, get a supplier quote and enter it with **Use quote**.

## 4. Cost control

Each run stops cleanly at its token cap: `AGENT_MAX_TOKENS_PER_RUN` and `MARKET_MAX_TOKENS_PER_RUN` in `.env`. The status line shows the tokens used.

Run the QS agent on 40 lines at a time and look at the results before running more. A market search costs one web-search tool call or more per line, on top of tokens. See OpenAI's pricing page for current prices.

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| Badge says *No OpenAI key* | Put `OPENAI_API_KEY` in `.env` and restart |
| Run ends with `404 … model` | Set `QS_AGENT_MODEL` / `MARKET_AGENT_MODEL` to a model your account has |
| Market run: `400 … format` | Handled automatically: the agent asks again without structured output |
| `429` rate limits | Retried with back-off; lower the lines per run |
| A run looks stuck | Runs are tracked in the job folder; a stale run is released after 20 minutes |
| UI calls fail with 401 | Leave `BOQ_API_KEY` empty for the local app |
