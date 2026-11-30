# PAVICON Nyamache draft on 1.11: first read (Claude)

The draft PDF came from the product owner's 1.11 install: 134 pages, PAVICON (K) LIMITED, County Government of Kisii. The job itself was prepared under 1.8.3 and **had not been refreshed** before this draft was generated.

## Correct in the draft

- Cover, covering letter, tender-at-a-glance and signatory come from the records.
- Original evidence pages are placed under MR01–MR07 (incorporation, tax, NCA, permits, power of attorney).
- The tender-security page is cited (MR03, p.134).
- The grand summary is marked PROVISIONAL, with unpriced lines counted per bill.

## Product defects, fixed in this commit

| # | Defect | Fix |
|---|---|---|
| P1 | Forms coded `FORMFIN-3.1` / `FORMEXP-4.2(a)` / `FORMELI-1.1` with a word family were keyed by the squashed code. FIN-3.x, EXP-4.x, FIN-3.4 and ELI-1.1 were therefore never routed to Technical 4, 5 and 7 or MR15: they sat in "Tender forms", and the index showed "To review" / "-" | `form_register.canonical` reads the family, then the code. Test added |
| P2 | MR13 (fill the BoQ) showed "Prepared in Studio – to be placed / -" although the priced BoQ is on pp.49–132 | The priced BoQ and grand summary carry the pricing requirements; the index cites them |
| P3 | MR16 and Technical 1 (presentation, serial numbering) showed "to be placed" | Presentation rules are shown as applied to the whole volume, pages 1–N |

## Caused by the job not yet being refreshed under 1.11 (re-check after "Refresh intelligence")

- Only one PER-2 (Architect); no PER-1 role list; no EQU instances. Instances are compiled on refresh.
- FIN-3.1 shows older values: total assets Y3 equals current assets Y3 (619,453,511); PBT Y1 equals Y2; equity Y3 (715.9 M) is above total assets Y3; a "Shs" prefix appears on some cells. The canonical matrix is bound on refresh. If any of these remain afterwards, I01 is not effective on PAVICON data, and that is a defect.
- The Form of Tender's tender validity is blank, although the glance page shows 120 days.
- The Form of Tender amount is blank. This is correct while the BoQ is unapproved: 88,187,333.96 provisional, with many unpriced lines and several bills at 0.00 (HVAC, theatre, structured cabling).
- No technical section: programme, methodology, Gantt, procurement and equipment deployment all need an approved technical proposal.
