# How the QS agent fits into AutoBonds Studio

This brief is for the engineer or coding assistant wiring the agent into ONE STUDIO. Read it together with INTEGRATION.md and AGENT.md.

## 1. Where it runs

```
Browser (Studio UI, :3100)
   │  only talks to Studio
   ▼
Studio server routes  ── holds BOQ_API_KEY; never sees the OpenAI key
   │
   ▼
qs-boq service (:8091, internal) ── holds OPENAI_API_KEY
   ├─ rules engine: reads the BoQ, prices ~75% of lines, workbook/PDF
   ├─ agent tools: context, rate search, spec search, evaluate, propose, ask, route
   └─ agent runner ── OpenAI Responses API (function calling) ── the model only ever calls the tools
```

- **The OpenAI key lives only in the qs-boq container**, through `.env`. Studio and the browser never hold it.
- **Every call to OpenAI goes out from the service**, and every token is counted per run (`run.tokens`) and capped by `AGENT_MAX_TOKENS_PER_RUN`.
- **Studio stores no pricing logic.** It stores job ids and shows what the service returns.

## 2. Setup

1. Copy `services/qs-boq/.env.example` to `.env` next to the compose file and set:
   - `QS_AGENT_PROVIDER=openai`
   - `OPENAI_API_KEY`
   - `QS_AGENT_MODEL` (the current GPT-5.x model your account has)
   - `BOQ_API_KEY`
2. Start the stack:

   ```
   docker compose -f docker-compose.yml -f docker-compose.boq.yml up -d --build
   ```

3. Check the agent works with a real tender before touching the UI:

   ```
   python services/qs-boq/scripts/agent_smoke.py --tender kajiado.pdf --library Costs_Handbook.xlsx --region "S. Rift" --lines 10
   ```

   Expect proposals, questions and routed lines, and the workbook link. Ten lines cost a few hundred thousand tokens at most; the cap stops the run cleanly if it is exceeded.

## 3. What the QS sees in Studio

All of this lives inside the existing tender workspace, on its BoQ tab.

1. **Price BoQ.** Same as today. The summary card shows the total, % firm, and the open lines.
2. **"Run QS agent"** appears on the summary card while open lines remain.
   - Options: number of lines (default 40, largest value first), a bill filter, and which statuses to work (no rate, closest).
   - Studio calls `POST /v1/boq/{job}/agent/run`, then polls `GET /v1/boq/{job}/agent` every 5 seconds.
   - A progress bar shows `done/total`, with tokens used.
3. **Agent tab (the review screen).** There are three lists:
   - **Proposals:** item, engine rate → agent rate, value change, confidence, components (code × qty and allowances), rationale, and spec page links (open the tender PDF at that page).
     - **Accept** calls `POST /agent/accept`; the line is learned for future tenders.
     - **Reject** calls `POST /agent/reject` with a reason.
     - **Edit** opens the normal rate editor and sends `reprice`.
     - Add bulk "accept all ≥ 0.8 confidence" only when your QS lead allows it.
   - **Questions:** the question with its option buttons, or free entry. The answer goes to `reprice` as a QS decision.
   - **Routed:** lines sent to sourcing, shown in the supplier-quote queue (and fed to the search module when it exists).
4. **Show on bill.** `POST /agent/apply` puts all open proposals on the bill as **Agent proposal – confirm** lines. They have their own colour and their own total row, so the tender sum is visible with and without them.
5. **Sign-off rule.** The BoQ can't be marked final, or its total pushed to the Form of Tender, while any agent line is still unaccepted, just as for "closest" and "none" lines.

## 4. Job ids and state

- **Every apply, accept, reject or reprice returns a new job id.** Studio saves it as the tender's current BoQ version and keeps the history (`previous`).
- **The agent's working files travel with the job.** That covers proposals, questions, routed lines and the rejected list (with reasons), so nothing is lost between versions.
- **Store per tender:** `boq_job_id` (current), `boq_job_history[]`, `agent_last_run` (state, done/total, tokens, model), and counts of proposals, questions and routed lines.

## 5. Studio's chat assistant (optional, later)

If Studio has a GPT chat panel, give it the agent tools from `GET /v1/agent/tools`, proxied through Studio to `POST /v1/boq/{job}/agent/tools/{name}`. The QS can then ask things like:

- "why is I0122 989?";
- "what does the spec say about the terrazzo?";
- "find a rate for 150mm interlocking blocks";
- "re-price the windows including burglar bars".

The assistant answers from `item_context`, `spec_search` and `search_rates`. If it suggests a change, it must go through `propose`, which turns it into an Agent proposal the QS accepts. The assistant must never call `reprice` with a number of its own.

## 6. Permissions

| Role | Can |
|---|---|
| Estimator / QS | Run the agent, accept, reject, edit, answer questions |
| Bid manager | Everything above, plus bulk accept and sign-off |
| Viewer | See proposals and reasoning |

Every accept records the Studio user in the note sent with the decision. Pass `note: "accepted by <user>"`; it is already stored with the learned mapping.

## 7. Cost and speed

- **Only open lines go to the model.** Lines the engine priced firmly never do.
- **A typical line uses 4–8 tool calls.** Tokens per line depend on the model and on how much specification text comes back. Watch `run.tokens` on the first runs and set the cap to suit.
- **Runs happen in the background on the service.** Studio only polls. One run per job at a time; a second call returns "already in progress".

## 8. Acceptance before rollout

1. **Kajiado: 40 lines with your key.** Compare its proposals with the ones in `Kajiado_QS_agent_run.md` and have your QS score each one: accept as is, accept with edits, or reject.
2. **Go/no-go:** if at least about 70% of proposals are accepted unchanged, plus questions that make sense, enable the Agent tab for one live tender.
3. **Track acceptance rates over three tenders** before allowing bulk accept for any category.
