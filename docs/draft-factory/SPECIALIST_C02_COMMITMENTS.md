# C02 — Canonical Tender Commitments Engine (specialist)

`app/commitments.py` produces `studio.tender-commitments.v1`: one job-scoped, versioned record of what the tenderer commits to. Each value is read from the authority that already holds it. No document recalculates a commitment.

## Interface (for the forms engine, Composer, technical engine and auditor)

| Call | Returns |
|---|---|
| `commitments.snapshot(job_id, org_id, persist=True, actor=None, assessment=None)` | `{schema, job_id, revision, sha256, commitments[], counts, settled, history[]}`. A new `CommitmentRevision` is stored only when the content changes. `history` lists every revision with the commitment IDs it changed |
| `commitments.get(job_id, org_id, key)` | One commitment (not persisted) |
| `commitments.build(session, job, assessment)` | The list, inside a caller's session. Used by `specialist_outputs` as `job{id}:commitments:tender-commitments` |
| `GET /jobs/{jid}/commitments.json` | The snapshot, organisation-checked |

The organisation is checked by the same rule as the submission service: `LookupError` otherwise.

## Each commitment

| Field | Content |
|---|---|
| `id` | Stable: `commit:{key}`, `commit:personnel:{role}`, `commit:equipment:{item}` |
| `value` | Typed: money `{amount, currency}`, periods `{days|weeks|months}`, VAT `{treatment, rate_pct, amount}`, text |
| `status` | `proposed`, `confirmed`, `approved`, `unresolved`, `conflicting`, or `external` |
| `sources` | Provenance: tender fact with page and quote, response with respondent and revision, QS run, clarification, technical revision, tender text with page |
| `derivation` | How a derived value was obtained |
| `dependencies` | Other commitments and records it rests on |
| `contradiction` | The tender's own statements, with pages; `open` until a person resolves them |
| `requirements` | Requirement keys it answers |
| `consumers` | The documents and engines that read it |
| `note` | What is needed to settle it |

## Commitments and their authorities

| Commitment | Authority | Rule |
|---|---|---|
| Tender sum | The reconciled grand summary of the current pricing run (`qs.grand_summary`) | `approved` only for the approved current revision. `proposed` when priced but not approved, or when the approval was superseded by a re-price. `unresolved` while the bill does not reconcile. `conflicting` if a recorded price differs from the approved total |
| Amount in words | Derived from the tender sum; never typed | Follows the tender sum |
| Subtotal, VAT | Grand summary: treatment inclusive or added, rate, amount | VAT is `unresolved` when the tender does not state it |
| Discount | The bidder's response (amount and method) | `unresolved` until answered; "none" is a valid answer |
| Tender validity | The bidder's response checked against the Tender Master's required days | An offer shorter than the tender requires is `conflicting` |
| Security amount and validity | Tender Master facts plus the Clarifications Register | An open clarification is `conflicting`: value `None`, every statement with its page, and the safe course in the note. Once resolved by a person, `external` (issued by the bank, insurer or AutoBonds), with the resolution |
| Completion period | The bidder's response, else the tender's maximum; checked against the technical programme | A programme longer than the time for completion is `conflicting` |
| Defects liability period | Tender Master fact, else the tender's own text | `unresolved` when the tender never gives a figure (Nyamache) |
| Retention, liquidated damages, advance payment | Tender Master facts, when read | — |
| Authorised signatory | The bidder's response | — |
| Personnel | The tender's role register plus the bidder's selections | One commitment per role; `unresolved` while no person is selected |
| Equipment | The bidder's equipment commitments plus additional hire proposed by the technical programme | The technical programme's hire is `proposed`, "to be hired: confirm" |

## Tests (executed)

| Test | Covers |
|---|---|
| `test_c02_commitments_record_and_revisions` | Statuses and sources. No new revision when nothing changes. Approval gives revision 2, with the tender sum changed. A re-price gives revision 3: the tender sum returns to `proposed` ("superseded") and its words change with it (C01.7). A shorter offered validity is `conflicting`. Isolation, the JSON route and the adapter state |
| `test_c02_nyamache_commitments_keep_the_tenders_contradictions` | On the real tender text: the security amount is `conflicting` with KES 2,500,000 and 4,000,000, each with its page, and no value. The validity is `conflicting` with 150 against 180 days. The defects period is `unresolved`. After a recorded clarification, the security amount is `external` with the resolution |

Full suites: 121 passed on SQLite and on PostgreSQL. QS service: 56 passed.

## Coordination and limitations

- **New table.** `commitment_revisions` is a new additive table, created by `create_all`. I am flagging it to the core stream as a shared model.
- **Form binding.** Binding commitments into the Form of Tender and other documents is ChatGPT's (forms and Composer). Today `preparation` still fills the price fields from the `tender_price` response, which `qs.approve` writes from the same reconciled total. The integration step should make the forms read `commit:tender_sum` and `commit:amount_in_words`.
- **Personnel names.** Role names come from the requirement register's wording; the matching of personnel slugs to preparation's role slugs should be confirmed at integration.
