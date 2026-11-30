# M1 independent audit of specialist stream
Reviewer ChatGPT; reviewed 2d923cb579e6c63edca4f070bbe8722fdcaea71b and corrective 4f458819c5ce131cf77d436a718d0bf703f4f76b. Code inspection of commit diffs, qs.py, specialist_outputs.py, technical_studio.py, structure.py, service.py, price.py, resolve.py, workbook.py and test additions. No test execution by reviewer. Claude reports 117 app tests both databases and 54 QS tests.
Initial B01 dual totals; B02 approval gate; B03 hierarchy; B04 isolation; B05 synchronous extraction; B06 obligation classification all confirmed by Claude.
Re-audit:
- B01 P1 partial: authority now updates summary before workbook and persists reconciled total. Original PDF overlay still writes page-local sum to every carried line; grand summary and collection totals not reconciled in original PDF. Manually priced descriptive rows included in workbook/PDF but excluded from reconciliation. Require explicit reclassification or reject.
- B02 P1 partial: new approvals enforce stored findings but legacy runs without reconciliation bypass; stale approval compares totals, not revision identity. Require new reconciliation and current revision.
- B03 P1 partial: parent hierarchy implemented, reported Nyamache five-bill benchmark. Missing summary line and contradictory order/name assignments are only review, and hierarchy findings are ignored if summary_bills empty. Block unless established not applicable or independently confirmed.
- B04 code-level resolved: ownership check company and tender, rejection tests added.
- B05 code-level resolved for initial extraction: queue no longer fetches structural bill, worker does; local scanning up to 400 pages still synchronous and priced context may make QS call.
- B06 code-level accepted for M1: three treatments and uncertain withheld, subject to broader tender review.
Additional P1: specialist adapter fetch=False ignores stored reconciliation and fetch=True checks only critical not blocking; use stored summary findings and explicit state, do not mark blocked run ready.
Recommendation conditional acceptance foundation; no release; integrated and live acceptance pending.
