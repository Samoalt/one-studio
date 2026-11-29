# STUDIO_AGENT_CONTRACT

What each AI agent may do, what it may not, and the deterministic control that keeps it honest. Every model call goes
through `app/llm.py` (structured output schema, recorded tokens and cost, per-job spending limit).

## Agents that exist (1.8.4)

| Agent | Code | May | May not | Control |
|---|---|---|---|---|
| **Tender reader** | `extraction.ingest_tender` (`tender_facts`), `tender_intel.segment` | Propose tender particulars with page and excerpt; label page sections | Invent a value without a quote | Fact kept only if the excerpt is found verbatim on the stated page (`verify_excerpt`) |
| **Form discoverer / transcriber** | `tender_intel.discover`, `form_transcription` | Propose bidder forms, their pages and field layout | Admit a form that is not on the tender pages | **Missing today.** To add: grounding check of the title/code on the source pages, evaluation-section classification, canonical deduplication |
| **Criteria reader** | `criteria.py` | Propose machine-testable qualification rules | Replace the tender's own numbered requirements | Deterministic register (`requirements.py`) is now the authority for numbering and coverage |
| **Company reader** | `extraction.py` (company facts) | Propose facts with page and excerpt | Merge identities on names | `kgraph` audited merges; `reconcile` requires a registration number |
| **Form Agent** | `form_agent.py` | Reason over records to answer a field, with sources | Answer outside its entity (another person's degree), invent figures | `binding.py` typed binding, `integrity.py` pass after every run, `inspector.py` explains every answer |
| **Technical Agent** | `technical_studio.py` | Propose methods, sequences, resources per work package | Compute dates, durations or the critical path | `technical.py` scheduling engine computes; a person approves the revision |
| **QS Agent** | `qs-boq/app/agent` | Choose a rate for lines the ladder could not price, with reasons | Compute amounts; price a line twice | Engine recomputes Qty × Rate; overrides recorded; runs immutable |
| **Market Agent** | `qs-boq/app/market/agent.py` | Search supplier prices | Use a URL it did not get from the search; set VAT or units | Code computes unit price and VAT basis, median of usable offers, the QS picks |
| **Orchestrator** | `autocompile.py` | Start the next step when its inputs exist | Decide commitments (price, signatory, declarations) | A state machine over records; customer decisions recorded as Responses |

## Agents in the mission that do not exist yet

Compliance, Evidence (as an agent), Finance, Assurance, Office and Project agents. The deterministic engines that would sit
under them exist in part:
- Compliance → `evidence_intel`;
- Assurance → `submission.examine` (records only).

Each of these agents is built on a deterministic service first, and the agent is added only where language or judgement is needed.

## Rules (permanent)

1. An agent's output is a **Proposal** until a deterministic check accepts it or a person approves it.
2. An agent never writes another module's owned object (see `STUDIO_DATA_CONTRACT.md`).
3. An agent gets only the evidence it is permitted to use, scoped to one entity. It returns the sources it used.
4. Calculations, dates, page numbers, arithmetic and permissions are never done by a model.
5. Every agent run is budgeted, recorded (`usage_records`) and repeatable from its stored inputs.
