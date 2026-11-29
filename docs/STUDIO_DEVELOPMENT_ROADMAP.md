# STUDIO_DEVELOPMENT_ROADMAP

The mission's six programmes (`STUDIO_PRODUCT_MISSION.md`, Part IX), sequenced from the capability audit
(`STUDIO_CAPABILITY_REGISTER.md`). Principle: integrate and correct what exists before building what does not.

## Next major release: "Complete Tender Lifecycle" (Programmes 1–5 as one journey)

Built in slices. Each slice ends with the Nyamache and Kajiado benchmarks passing on SQLite and Postgres.

| Slice | Programme | Content | Exit test |
|---|---|---|---|
| **1.8.4** (done) | 2 Tender Intelligence | Deterministic requirement register; Clarifications Register; release block on critical items | AC01–AC04 on Nyamache; 0 false contradictions on Kajiado |
| **1.9.0** | 3 Preparation | Form register (grounding, evaluation tables, deduplication, security route); compiler fed from the register (PER-1, PER-2 × 11, EQU × 8); technical proposal ungated; financial integrity checks | AC05–AC10, AC14–AC16 |
| **1.9.1** | 4 Commercial | QS row classification (descriptive never priced); bill summaries; tender-structure grand summary with VAT; one tender sum everywhere; implied-minimum price check; handwritten-BoQ output | AC17–AC20 |
| **1.9.2** | 5 Assurance | PDF auditor over the composed document; execution gate on critical findings; audit of a submission made outside Studio | AC22, AC24–AC26 |
| **1.9.3** | 2 Qualification | Persisted Requirement and Decision objects; outcome classes (has evidence / needs evidence / fixable by hiring, finance or subcontracting / does not qualify / ambiguous); technical scoring simulator | Scorecard simulation on Nyamache; decisions auditable |
| **1.9.4** | 1 Foundation | Typed Company Master fields (identity, nature of business, addresses by purpose), fact confidence and owner, asset register, rename `projects` → bid sessions | Data contract gaps closed |
| **2.0** | 1–5 | End-to-end acceptance across Kajiado, Nyamache and one different tender (supply or roads), each from original company documents to a draft and an assurance report; repeated twice | Release checklist (mission Part X) |

## After 2.0 (Programme 6 and the commercial expansion)
- Opportunity match score (explainable) and bid/no-bid recommendation.
- Procurement: quotation requests and supplier comparison, built on the market-price agent.
- AutoBonds API integration:
  - bid bond request from the tender security requirement;
  - financing-need detection from the QS cash flow.
- Project Studio: convert an awarded tender to a project, with obligations, programme and budget.
- Business intelligence: win/loss, estimate versus actual.

## Standing rules for every build
- Reuse before rebuild: Forms Lab core (already integrated), `qs-boq`, the market agent, `technical.py`. Legacy patch builds in `alternative-studio` are ported only after their logic is verified.
- No Nyamache- or PAVICON-specific code. Benchmarks are fixtures; the code is general.
- Update `STUDIO_BUILD_STATE.md` and the capability register with every build.
