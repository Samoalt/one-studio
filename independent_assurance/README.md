# Independent assurance 0.1

Standalone package: Python 3.10+, PyMuPDF for PDF audit; utilisation uses standard library. No database or application imports. Run from repository root.

    python -m unittest discover -s independent_assurance/tests -v
    python -m independent_assurance audit --manifest review/manifest.json --pdf draft/volume-01.pdf --expectations expectations.json
    python -m independent_assurance utilisation --input utilisation.json

PDFs must be supplied in physical volume order. The audit consumes draft_pages, draft_volumes and production_manifest from the existing Composer manifest. Expectations are independently supplied JSON array records: id, artifact_key, mode (text, amount, absent_text), value. Amount matching is exact decimal token presence inside an artifact, not field-level semantic verification. Do not label these checks submission certification.

Utilisation input has fields, facts, candidates (field ID -> list of fact_id/relevant links), answers (field ID -> value/state/fact_ids). Fields and facts require explicit company_id, with entity_id for person/equipment-specific fields. Facts need verified state and source. Upstream must independently adjudicate candidate relevance; this module does not extract or infer facts.

Integration: run as a read-only post-composition step. Keep reports in review/. Never mutate answers or fail draft generation on audit findings. Execution policy remains an application responsibility. Internal/non-document records are not counted as missing PDFs. Review unknown producer contracts before extending classifications.

Limitations: first increment only. No original-source byte comparison, semantic extraction, visual assurance, template library or complete benchmark corpus yet. Synthetic tests are not real-tender acceptance. Claude should independently run these tests and inspect the schema before integrating.
