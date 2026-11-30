"""ONE STUDIO 1.11 integration acceptance: compile the Kajiado and Nyamache benchmark packages, write the actual draft
PDFs, and report the six metrics separately. Optionally runs ChatGPT's independent assurance package (read-only).

    python scripts/benchmark_1_11.py OUT_DIR [--assurance PATH_TO_BRANCH_CHECKOUT]

Uses the test database configuration (tests set up the jobs exactly as the suites do). Nothing here certifies a
submission: rendered verification is assembly and extractable text only.
"""
import io
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def metrics(jid, data, manifest):
    from app.db import session_scope
    from app.models import Answer, Field
    prod = manifest["production_manifest"]
    audit = manifest["rendered_audit"]
    reqs = data["requirements"]
    planned = {k: v for k, v in prod["requirements"].items()}
    with session_scope() as s:
        rows = s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == jid).all()
    applicable = [(a, f) for a, f in rows if a.status != "not_applicable"]
    filled = [(a, f) for a, f in applicable if a.status in ("populated", "approved") and a.value not in (None, "", [], {})]
    sourced = [(a, f) for a, f in filled if a.source_refs or a.customer_edited or (f.source_class == "derived" and a.derivation)]
    outs = prod["outputs"]
    produced = {o for a in prod["artifacts"] if not a["placeholder"] for o in a["output_ids"]}
    verified = set(audit["text_verified_output_ids"])
    blocking = [f for f in data["findings"] if f.get("severity") == "blocking"]
    return {
        "requirement_discovery": {"requirements": len(reqs),
                                  "by_stage": {st: sum(r.get("stage") == st for r in reqs) for st in sorted({r.get("stage") for r in reqs if r.get("stage")})},
                                  "from_tender_text": sum(bool(r.get("from_tender_text")) for r in reqs),
                                  "register_check": data.get("register_check")},
        "planning_coverage": {"requirements_with_planned_output": sum(1 for r in reqs if planned.get(r["key"])),
                              "requirements": len(reqs), "planned_outputs": len(outs),
                              "specialist_equivalences": len(prod.get("equivalences") or {})},
        "information_utilisation": {"applicable_fields": len(applicable), "filled": len(filled), "filled_with_traceable_source": len(sourced),
                                    "rate": round(len(filled) / len(applicable), 3) if applicable else None},
        "artifact_production": {"planned_outputs": len(outs), "produced_outputs": len(produced & set(outs)),
                                "placed_parts": len(manifest["draft_pages"]),
                                "placeholders": sum(a["placeholder"] for a in prod["artifacts"])},
        "rendered_verification": {"text_verified_outputs": len(verified), "assembly_findings": len(audit["findings"]),
                                  "unverified_by_reason": audit["unverified_by_reason"],
                                  "studio_gaps": len(audit["completeness_findings"])},
        "submission_readiness": {"can_prepare_execution": bool(data["can_prepare_execution"]),
                                 "blocking_findings": len(blocking),
                                 "execution_volumes": len(manifest["execution_volumes"]),
                                 "execution_withheld": bool((manifest.get("execution_audit") or {}).get("withheld"))},
    }


def write(out, name, jid, data, manifest, artifacts, assurance=None):
    d = os.path.join(out, name)
    os.makedirs(d, exist_ok=True)
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    vols = []
    for n in z.namelist():
        if n.startswith("draft/") and n.endswith(".pdf"):
            open(os.path.join(d, os.path.basename(n)), "wb").write(z.read(n))
            vols.append(z.read(n))
    m = metrics(jid, data, manifest)
    if assurance:
        sys.path.insert(0, assurance)
        from independent_assurance import audit as ia_audit, visual as ia_visual
        ia = ia_audit.audit(vols, manifest)
        vis = ia_visual.inspect(vols)
        m["independent_assurance"] = {
            "audit_findings": _count(ia.get("findings", [])),
            "visual_findings": _count(vis.get("findings", [])),
            "note": "ChatGPT engineering/independent-assurance, read-only; heuristic, not certification"}
    json.dump(m, open(os.path.join(d, "metrics.json"), "w"), indent=2, default=str)
    json.dump({"unverified": manifest["rendered_audit"]["unverified"], "completeness": manifest["rendered_audit"]["completeness_findings"],
               "findings": data["findings"]}, open(os.path.join(d, "diagnostics.json"), "w"), indent=2, default=str)
    return m


def _count(findings):
    c = {}
    for f in findings:
        c[f["code"]] = c.get(f["code"], 0) + 1
    return c


def kajiado():
    import pytest
    pytest.main(["-q", "-p", "no:cacheprovider", "tests/test_pipeline.py::test_full_flow"])
    from app import submission as sub
    from app.db import session_scope
    from app.models import Company, Job
    with session_scope() as s:
        j = s.query(Job).order_by(Job.id.desc()).first()
        jid, org = j.id, s.get(Company, j.company_id).org_id
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    return jid, data, manifest, artifacts


def nyamache():
    from app import form_register as fr, instances, submission as sub, template_engine as te
    from app.db import session_scope
    from app.models import Company, Document, Job, Tender
    from tests.test_znyamache_forms import PAGES, _own_org
    org = _own_org("benchmark@nyamache.example")
    with session_scope() as s:
        co = Company(org_id=org, name="Nyamache Benchmark Builders Ltd")
        s.add(co)
        t = Tender(org_id=org, title="Proposed Nyamache Sub-County Hospital (benchmark)", reference="2682756-2026/2027", version=1, status="analysed")
        s.add(t)
        s.flush()
        s.add(Document(owner_type="tender", owner_id=t.id, filename="nyamache.pdf", path="/none", sha256="6" * 64, pages=PAGES,
                       page_count=len(PAGES), status="extracted"))
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        tid, jid = t.id, j.id
    te.apply_templates(tid)
    fr.apply(tid)
    instances.compile_instances(jid)
    from app import preparation as prep
    prep.resolve_fields(jid)   # the deterministic field pass: what Studio fills from the records before the customer answers
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    return jid, data, manifest, artifacts


if __name__ == "__main__":
    out = sys.argv[1]
    assurance = sys.argv[sys.argv.index("--assurance") + 1] if "--assurance" in sys.argv else None
    report = {}
    for name, fn in [x for x in (("kajiado", kajiado), ("nyamache", nyamache)) if not os.getenv("ONLY") or x[0] == os.getenv("ONLY")]:
        jid, data, manifest, artifacts = fn()
        report[name] = write(out, name, jid, data, manifest, artifacts, assurance)
    json.dump(report, open(os.path.join(out, "metrics.json"), "w"), indent=2, default=str)
    print(json.dumps(report, indent=1, default=str))
