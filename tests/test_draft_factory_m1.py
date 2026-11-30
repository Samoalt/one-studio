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
