# QS agent

How it fits into Studio's screens, data and roles: **STUDIO_QS_AGENT.md**.

The rules engine prices most of a bill. The QS agent works the lines it can't: those with no rate, and those with only a weak "closest" match. It does what a quantity surveyor does with them:

- reads the item, its lead-in, the neighbouring lines and the specification;
- finds the equivalent work in the rate book, or builds the rate up from rate-book items;
- asks a specific question when a fact is missing;
- sends manufactured products to the sourcing module.

## Division of labour

| Agent (model) | Service (code) |
|---|---|
| Understands what the item physically is | Reads the bill, specification pages and the rate book |
| Chooses rate-book components and quantities per bill unit | Checks every code exists and the units make sense |
| Names any allowance (waste, laps, arrises) and why | Caps allowances (25% total) and computes the rate |
| Writes a short, checkable rationale and a confidence | Stores the proposal and puts it on the bill as **Agent proposal – confirm** |
| Asks the QS, or routes to sourcing | Learns nothing until a QS accepts |

**The model never supplies a number that becomes a rate.** The rate is whatever `evaluate` computes from the components.

## Tools

The tool definitions are served at `GET /v1/agent/tools` (JSON schema). Call a tool with `POST /v1/boq/{job}/agent/tools/{name}`.

| Tool | Purpose |
|---|---|
| `open_lines` | Open lines, largest value at risk first. Excludes lines already proposed, asked, routed or rejected |
| `item_context` | The item, its lead-in and headings, the engine's basis and alternatives, neighbouring priced lines, and matching specification passages with page numbers |
| `search_rates` | Rate-book search with unit compatibility |
| `spec_search` | Search the tender text (specification, preambles, drawing notes) |
| `evaluate` | Compute a rate from `[{code, qty, note}]` plus allowances, and return any errors or warnings |
| `propose` | Re-evaluate, then store the proposal (needs a rationale and a confidence) |
| `ask_qs` | Store one specific question for the QS, with options |
| `route` | Send the line to `sourcing`, `provisional` or `qs`, with a reason |

## Running it

There are two ways:

1. **Built-in runner, with OpenAI as the main path.** On the qs-boq service, set:
   - `AGENT_PROVIDER=openai`
   - `OPENAI_API_KEY`
   - `AGENT_MODEL` (a current GPT-5.x model with function calling)

   It uses the OpenAI **Responses API** with function tools; set `OPENAI_API_STYLE=chat` to use Chat Completions instead. It retries automatically on 429/5xx (honouring Retry-After) and counts tokens per run, stopping at `AGENT_MAX_TOKENS_PER_RUN`. Copy `.env.example` to get started, then check with `scripts/agent_smoke.py`. Anthropic also works (`AGENT_PROVIDER=anthropic`). Once configured, call: Then call:

   ```
   POST /v1/boq/{job}/agent/run   {"max_lines": 40, "statuses": "none,closest", "bill": null}
   GET  /v1/boq/{job}/agent       → run status, proposals, questions, routed, rejected
   ```

   It works one line at a time, using at most 10 tool calls per line. Each line ends in `propose`, `ask_qs` or `route`.
2. **External agent.** Studio's own assistant, or any tool-calling model, loads `/v1/agent/tools` and calls the same endpoints. The guardrails are identical, because they live in the service.

## QS workflow

```
POST /v1/boq/{job}/agent/apply   {}  or {"item_ids": [...]}   → new job: proposals on the bill as 'agent' lines
POST /v1/boq/{job}/agent/accept  {"item_ids": [...]}          → new job: accepted lines become QS decisions and are learned
POST /v1/boq/{job}/agent/reject  {"item_ids": [...], "reason"} → kept with the reason; not proposed again
```

**What gets learned on acceptance:**

- A single like-for-like rate-book item is remembered as that code × factor, so it re-prices from the rate book next time.
- A build-up is remembered as its rate, with the recipe in the note.
- Questions are answered through the normal `/reprice`, using the QS's rate or rate-book code.

**In the workbook:**

- Agent lines have their own colour and their own row of the total ("QS agent proposals – QS to confirm").
- Their components appear in **Build-ups**.
- Their rationale appears in **QS review**.

## First run: Kajiado

See `Kajiado_QS_agent_run.md`. 47 of the highest-value open lines were worked:

- **33 rate proposals:** unpriced lines fell from 173 to 157, and weak "closest" lines from 178 to 161;
- **6 questions for the QS;**
- **8 lines routed to sourcing.**

**Corrections the rules engine could not make:**

- A142 mesh laid in two layers, where the engine priced one;
- render the engine had priced as formwork;
- windows missing their burglar bars;
- balustrades the engine had priced as plumbing pipe;
- structural steel priced together with its paint system;
- a door rate in the rate book that is implausibly low, which the agent queried rather than used.
