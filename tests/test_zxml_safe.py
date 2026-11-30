"""2.0 P0 regression: tender and company text carrying XML-forbidden characters (form feed, vertical tab, NUL, other
control characters) must never stop a Word rendering or a composition; valid Unicode, tabs and line breaks are kept,
and stored records are not changed."""
import io
import shutil

import pytest
from docx import Document as Docx

from app import xml_safe
from app.db import session_scope
from app.models import Answer, Field, Form, Job

BAD = "Head\x0cing\x00 \x01one\x0btwo ∑≤√ — Ü\tTab\nLine \ud800x"
needs_office = pytest.mark.skipif(not shutil.which("soffice") and not shutil.which("libreoffice"), reason="LibreOffice required")


def _text(raw):
    d = Docx(io.BytesIO(raw))
    return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])


def test_clean_keeps_unicode_tabs_and_breaks_and_drops_only_forbidden():
    out = xml_safe.clean(BAD)
    assert out == "Head\ning one\ntwo ∑≤√ — Ü\tTab\nLine x"
    assert xml_safe.clean(None) is None and xml_safe.clean(42) == 42


def test_every_python_docx_text_path_is_safe():
    d = Docx()
    d.add_heading(BAD, 1)
    d.add_paragraph(BAD)
    d.paragraphs[-1].add_run(BAD)
    t = d.add_table(rows=1, cols=1)
    t.rows[0].cells[0].text = BAD
    d.sections[0].header.paragraphs[0].text = BAD
    b = io.BytesIO()
    d.save(b)
    assert "∑≤√" in _text(b.getvalue()) and "\x00" not in _text(b.getvalue())


def test_studio_renderers_with_forbidden_characters():
    from app import exports
    from app.submission import _organisation_doc
    from app.external_text import clean_docx
    r = exports.Renderer("clean")
    form = Form(code="FIN-3.1\x0c", title=BAD, page_start=1, page_end=1)
    r.heading(form)
    raw = r.bytes()
    assert "∑≤√" in _text(raw)
    d = _organisation_doc(lambda title: Docx(), {"requirements": [{"label": "Personnel · Site\x0bAgent\x00"}],
                                                "resources": [{"kind": "person", "name": "Ann\x01 Ochieng", "selected": "chosen as site agent"}]})
    b = io.BytesIO()
    d.save(b)
    assert "Ann Ochieng" in _text(b.getvalue())
    assert "∑" in _text(clean_docx(raw, {}, {}))


@needs_office
def test_composition_survives_forbidden_characters_without_changing_records():
    from app import preparation as prep, submission as sub
    from tests.test_zconvergence_forms import _legacy_job
    org, tid, jid = _legacy_job()
    prep.deterministic_refresh(jid)
    with session_scope() as s:
        job = s.get(Job, jid)
        fm = next(f for f in prep.job_forms(s, job).all() if f.template_family == "FIN-3.1")
        fm.title = "Financial Situation\x0cand Performance\x07"  # PostgreSQL itself refuses NUL in text; other controls are stored
        fld = next(x for x in fm.fields if x.label == "ITT No. and title")
        a = s.query(Answer).filter_by(job_id=jid, field_id=fld.id).one()
        a.value, a.customer_edited, a.status = "TENDER\x01 2682756\x0b2026", True, "approved"
        fid = fld.id
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    assert manifest["draft_volumes"]
    with session_scope() as s:
        assert s.query(Answer).filter_by(job_id=jid, field_id=fid).one().value == "TENDER\x01 2682756\x0b2026"  # record unchanged
