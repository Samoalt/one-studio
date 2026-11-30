import hashlib
import fitz
from app import production_manifest as pm, pdf_audit

def pdf(text):
    with fitz.open() as d:
        d.new_page().insert_text((72,72),text)
        return d.tobytes()

def test_shared_form_identity_and_explicit_binding():
    out = dict(kind="form", title="PER-1", state="proposed", source={"form_id": 42})
    p = pm.build({"job_id": 1, "items": [{"key": "r1", "outputs": [out]}, {"key": "r2", "outputs": [out]}]})
    assert len(p["outputs"]) == 1
    inputs = [{"kind": "forms", "source": {"id": 42}}]
    pm.bind_forms(p, inputs)
    assert inputs[0]["source"]["requirement_keys"] == ["r1", "r2"]

def test_rendered_audit_detects_replaced_content():
    raw, bad = pdf("Required original content"), pdf("Different content")
    part = {"key": "a", "title": "A", "pdf": raw, "source": {}}
    sections = {"forms": [part]}
    prod = pm.capture({"outputs": {}, "requirements": {}}, sections)
    mapping = [{"key": "a", "volume": 1, "page_from": 1, "page_to": 1, "sha256": hashlib.sha256(raw).hexdigest()}]
    def volume(data):
        return [{"name": "volume-01.pdf", "pdf": data, "pages": 1, "sha256": hashlib.sha256(data).hexdigest()}]
    assert not pdf_audit.inspect(volume(raw), mapping, sections, prod)["findings"]
    assert any(x["code"] == "text_loss" for x in pdf_audit.inspect(volume(bad), mapping, sections, prod)["findings"])
    assert any(x["code"] == "missing_artifact" for x in pdf_audit.inspect(volume(raw), [], sections, prod)["findings"])

def test_split_evidence_requires_entire_range():
    out = dict(kind="original", title="Accounts", state="ready", source={"document_id": 9, "pages": [1, 2]})
    plan = pm.build({"job_id": 1, "items": [{"key": "r1", "outputs": [out]}]})
    oid = next(iter(plan["outputs"]))
    parts = []
    for p in (1, 2):
        parts.append(dict(key=f"e-{p}", title="Accounts", pdf=pdf(f"Account page {p}"),
                          source={"document_id": 9, "pages": [p], "requirement_keys": ["r1"], "page_requirements": {str(p): ["r1"]}}))
    sections = {"evidence": parts}
    pm.bind_artifacts(plan, sections)
    assert all(x["source"]["output_ids"] == [oid] for x in parts)
    with fitz.open() as d:
        for part in parts:
            with fitz.open(stream=part["pdf"], filetype="pdf") as src:
                d.insert_pdf(src)
        raw = d.tobytes()
    vols = [dict(name="volume-01.pdf", pdf=raw, pages=2, sha256=hashlib.sha256(raw).hexdigest())]
    rows = [dict(key=x["key"], volume=1, page_from=i, page_to=i, sha256=hashlib.sha256(x["pdf"]).hexdigest()) for i,x in enumerate(parts,1)]
    prod = pm.capture(plan, sections)
    assert pdf_audit.inspect(vols, rows, sections, prod)["text_verified_output_ids"] == [oid]
    assert pdf_audit.inspect(vols, rows[:1], sections, prod)["text_verified_output_ids"] == []

def test_specialist_artifact_binding():
    plan = {"outputs": {}, "requirements": {"r": []}}
    pm.extend_specialists(plan, [dict(output_id="job1:technical:programme", artifact_key="technical-programme", state="proposed", requirement_keys=["r"])])
    sections = {"technical": [dict(key="technical-programme", title="Programme", pdf=pdf("Work programme"), source={})]}
    pm.bind_artifacts(plan, sections)
    assert sections["technical"][0]["source"]["output_ids"] == ["job1:technical:programme"]
    assert sections["technical"][0]["source"]["requirement_keys"] == ["r"]
