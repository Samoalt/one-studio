# C04 — Technical Proposal Factory (specialist), first increment

This extends the existing engine (`technical.py`, `technical_studio.py`: work packages, durations, dependencies, critical path, resources, documents, workbook). `app/technical_scope.py` adds the deterministic pieces the engine lacked. It is exposed as `studio.technical-scope.v1` through `GET /jobs/{jid}/technical/scope.json` and `GET /jobs/{jid}/technical/gantt.pdf`, and as the specialist outputs `job{id}:technical:scope` and `job{id}:technical:gantt` (artifact key `technical-gantt`).

## What each piece does

| Piece | What it does |
|---|---|
| Applicability | A works contract (measured bill items) gets the full proposal. A supply, services or consultancy tender gets the documents its own requirements ask for: delivery schedule, work plan, staffing. Its programme, mobilisation, handover and procurement are listed as not applicable rather than imposed |
| Specialist trades | Read from the bill's own descriptions and bill names: medical gases, HVAC, theatres and critical care, fire, electrical, plumbing, ICT, lifts, structure. Each comes with its lines and the inspection, testing and commissioning points a method statement must cover. Standards are named as "commonly applied, confirm against the specification" |
| Long-lead items | Generators, transformers, switchgear, lifts, air handling units, medical gas plant, pumps, theatre equipment, tanks, aluminium glazing, solar, UPS and fire panels. Each gets the work package that installs it, its start day, and whether it is critical. **The lead time is the supplier's to confirm: none is invented** |
| Resource register | Company plant: `verified` (evidence at least the claim), `partly verified`, or `claimed, no evidence`. People: available or selected. Additions the programme needs: `to be acquired (hire)` |
| Gantt chart | The engine's own schedule on A4 landscape: bars from the start day for the duration, critical path in dark green, float shown, working-day scale |

## Measured on the full Nyamache tender (structural bill, no pricing)

- **Applicability:** works.
- **Specialist trades:**

  | Trade | Lines |
  |---|---|
  | Electrical | 204 |
  | Plumbing | 69 |
  | Fire | 39 |
  | Theatres and critical care | 38 |
  | Medical gases | 29 |
  | Structure | 27 |
  | HVAC | 22 |
  | ICT | 10 |
  | Lifts | 4 |

  The scope is read as a hospital, not a generic building.
- **Long-lead items:** the generator, booster and hose-reel pump sets, and the theatre pendants.

## Tests (executed)

| Test | Covers |
|---|---|
| `test_c04_nyamache_reads_as_a_hospital` | The QS engine's own read of the 13 Nyamache pages. Long-lead installation start day and criticality are taken from the programme, with no lead time invented |
| `test_c04_supply_tender_gets_no_construction_programme` | A supply tender is not given a construction programme |
| `test_c04_programme_chart_and_resources_from_a_real_proposal` | The road proposal drafted before pricing: the Gantt PDF, the scope JSON, and the Motor Grader shown as "claimed, no evidence" |

Main app: 127 passed on SQLite and on PostgreSQL. QS service: 58 passed.

## Still open in C04

- **Trades in the agent's text.** The method points and trades are structured inputs. They are not yet passed into the Technical Agent's prompts, so its method statements still don't cite them. That is the next increment: `technical_studio.propose_task`.
- **Cash flow.** The cash-flow forecast exists in the engine (phased cost, once priced) and is unchanged.
- **Gantt in the draft.** Placing the Gantt PDF in the draft needs the Composer to take `technical-gantt`; this is a coordination item for ChatGPT. `submission.technical_inputs` produces Word documents only.
- **Equipment deployment periods per item.** These come from the engine's allocations; they are not yet exported as a schedule.
