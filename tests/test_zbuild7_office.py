"""Build 7 — Your Office and the Universal Document Viewer.

  * every office module renders from real records (no demonstration data);
  * the viewer opens internal documents in place (PDF, Word-like text, spreadsheets), searches and highlights,
    and enforces access exactly where the document's own route does (other organisations, scoped members);
  * corrections are new fact versions (history kept); declarations never turn 'not sure' into No;
  * scoped members and external reviewers reach only their assigned companies and tenders;
  * an addendum is a new tender version, the earlier one kept.
"""
import io
import os

import pymupdf as fitz
from fastapi.testclient import TestClient

from app import auth
from app.db import session_scope
from app.main import app
from app.models import Company, CompanyFact, Declaration, Document, Job, Membership, Tender
from app.worker import run_pending
from tests.test_pipeline import FIX, client


def _pdf(*pages):
    with fitz.open() as d:
        for t in pages:
            d.new_page().insert_text((40, 60), t, fontsize=11)
        return d.tobytes()


def _company(name="Viewer Test Builders Limited"):
    r = client.post("/companies", data={"name": name, "registration": "PVT-VIEW-001"}, follow_redirects=False)
    cid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/companies/{cid}/documents", files=[("files", ("cert.pdf", _pdf("CERTIFICATE OF INCORPORATION No. PVT-VIEW-001", "Second page: NCA 2"), "application/pdf"))])
    with open(os.path.join(FIX, "cr12.txt"), "rb") as f:
        client.post(f"/companies/{cid}/documents", files=[("files", ("cr12.txt", f.read(), "text/plain"))])
    run_pending()
    return cid


def test_office_modules_render_from_records():
    cid = _company()
    for url in ["/office", "/tenders", "/tenders?f=preparing", "/opportunities", "/opportunities?tab=awards", "/opportunities?tab=entities",
                "/opportunities?tab=market", "/actions", "/actions?kind=document", "/companies", f"/companies/{cid}", f"/companies/{cid}/c/corporate",
                f"/companies/{cid}/c/licences", f"/companies/{cid}/documents", f"/companies/{cid}/declarations", f"/companies/{cid}/master",
                f"/companies/{cid}/master?tab=facts", f"/companies/{cid}/people", "/rate-books", "/price-library", "/price-library?tab=add",
                "/price-index", "/templates", "/organisation", "/organisation?tab=access", "/organisation?tab=audit"]:
        r = client.get(url)
        assert r.status_code == 200, url
        assert "Illustrative" not in r.text and "Sample data" not in r.text, url
    page = client.get("/office").text
    for nav in ("Overview", "Opportunities", "My tenders", "My companies", "Action centre", "Rate books", "Price library", "Price index",
                "Document templates", "Organisation &amp; team", "Back to Studio"):
        assert nav in page
    # the overview never shows raw workspace ids, stage letters or AI spend
    assert "Stage B" not in page and "AI spend" not in page


def test_viewer_opens_searches_and_guards_documents():
    cid = _company("Viewer Guard Limited")
    with session_scope() as s:
        d = s.query(Document).filter_by(owner_type="company", owner_id=cid).filter(Document.filename == "cert.pdf").first()
        t = s.query(Document).filter_by(owner_type="company", owner_id=cid).filter(Document.filename == "cr12.txt").first()
        did, tid = d.id, t.id
    m = client.get("/view/open", params={"u": f"/documents/{did}/source"}).json()
    assert m["kind"] == "pdf" and m["pages"] == 2 and m["can_download"] and m["filename"] == "cert.pdf"
    png = client.get(f"/view/k/{m['key']}/page/2.png?z=1")
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    hits = client.get(f"/view/k/{m['key']}/search", params={"q": "NCA 2"}).json()["hits"]
    assert hits and hits[0]["page"] == 2 and 0 <= hits[0]["rect"][0] < hits[0]["rect"][2] <= 1
    assert client.get("/view/thumb", params={"u": f"/documents/{did}/source"}).headers["content-type"] == "image/png"
    # text documents are rendered for viewing too (the original stays as uploaded)
    tm = client.get("/view/open", params={"u": f"/documents/{tid}/source"}).json()
    assert tm["kind"] == "pdf" and tm["pages"] >= 1
    # spreadsheets: sheets and rows
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.append(["Description", "Unit", "Rate"])
    wb.active.append(["Concrete class 25", "m3", 18500])
    buf = io.BytesIO()
    wb.save(buf)
    client.post("/rate-books", data={"name": "Viewer book"}, files={"file": ("book.xlsx", buf.getvalue())})
    from app.models import RateBook
    with session_scope() as s:
        rb = s.query(RateBook).filter_by(name="Viewer book").first().id
    sm = client.get("/view/open", params={"u": f"/rate-books/{rb}/file"}).json()
    assert sm["kind"] == "sheet" and sm["sheets"]
    rows = client.get(f"/view/k/{sm['key']}/sheet", params={"name": sm["sheets"][0]}).json()
    assert rows["total"] == 2 and "Concrete class 25" in rows["rows"][1]
    assert "Concrete class 25" in client.get(f"/rate-books/{rb}?q=concrete").text
    # only internal documents; a page is not a document
    assert client.get("/view/open", params={"u": "https://example.com/x.pdf"}).status_code == 400
    assert client.get("/view/open", params={"u": "/office"}).status_code == 422
    # another organisation can neither open the document nor reuse the cached key
    auth.create_owner("other7@test.example", "another-password-7", "Other", "Other Org 7")
    other = TestClient(app)
    other.post("/login", data={"email": "other7@test.example", "password": "another-password-7"})
    assert other.get("/view/open", params={"u": f"/documents/{did}/source"}).status_code in (403, 404)
    assert other.get(f"/view/k/{m['key']}/page/1.png").status_code == 404


def test_fact_correction_keeps_history_and_declarations_never_default():
    cid = _company("Correction Builders Limited")
    with session_scope() as s:
        f = s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None, attribute="registration_number").first()
        fid, before = f.id, s.get(Company, cid).master_version
    r = client.post(f"/facts/{fid}/correct", data={"value": "PVT-VIEW-002", "note": "as on the certificate"})
    assert r.status_code == 200 and r.json()["ok"]
    with session_scope() as s:
        old = s.get(CompanyFact, fid)
        assert old.superseded_in is not None and old.value == "PVT-VIEW-001"
        new = s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None, attribute="registration_number").one()
        assert new.value == "PVT-VIEW-002" and new.method == "manual_correction" and s.get(Company, cid).master_version > before
    assert "PVT-VIEW-001" in client.get(f"/view/context/fact/{new.id}").text  # history visible beside the document
    # declarations: 'not sure' is stored as unsure, a Yes needs details, a change supersedes (kept for audit)
    assert client.post(f"/companies/{cid}/declarations/litigation", data={"answer": "unsure"}, follow_redirects=False).status_code == 303
    assert client.post(f"/companies/{cid}/declarations/litigation", data={"answer": "yes"}).status_code == 422
    client.post(f"/companies/{cid}/declarations/litigation", data={"answer": "no"}, follow_redirects=False)
    with session_scope() as s:
        rows = s.query(Declaration).filter_by(company_id=cid, key="litigation").order_by(Declaration.id).all()
        assert [r.answer for r in rows] == ["unsure", "no"] and rows[0].superseded_at and rows[1].version == 2


def test_scoped_members_and_external_reviewers():
    a = _company("Scope Alpha Limited")
    b = _company("Scope Beta Limited")
    r = client.post("/organisation/invite", data={"email": "reviewer7@ext.example", "title": "External reviewer", "companies": [str(a)]},
                    follow_redirects=False)
    link = r.headers["location"].split("link=")[1]
    token = link.rsplit("/", 1)[1]
    ext = TestClient(app)
    assert "Join" in ext.get(f"/invite/{token}").text
    assert ext.post(f"/invite/{token}", data={"name": "Ext Reviewer", "password": "reviewer-password-7"}, follow_redirects=False).status_code == 303
    assert ext.get(f"/invite/{token}").text.count("not valid")  # single use
    with session_scope() as s:
        m = s.query(Membership).join(auth.User, Membership.user_id == auth.User.id).filter(auth.User.email == "reviewer7@ext.example").one()
        assert m.role == "viewer" and m.scope == {"companies": [a], "jobs": []}
        bdoc = s.query(Document).filter_by(owner_type="company", owner_id=b).first().id
        adoc = s.query(Document).filter_by(owner_type="company", owner_id=a).first().id
    assert ext.get(f"/companies/{a}").status_code == 200
    assert ext.get(f"/companies/{b}").status_code == 404
    assert ext.get(f"/documents/{bdoc}/source").status_code == 404
    assert ext.get("/view/open", params={"u": f"/documents/{bdoc}/source"}).status_code in (403, 404)
    assert ext.get("/view/open", params={"u": f"/documents/{adoc}/source"}).status_code == 200
    assert "Scope Beta Limited" not in ext.get("/companies").text
    assert ext.post(f"/companies/{a}/facts", data={"entity_type": "company", "attribute": "x", "value": "y"}).status_code == 403  # read only
    # an external reviewer must be limited to something
    assert client.post("/organisation/invite", data={"email": "x@ext.example", "title": "External reviewer"}).status_code == 422
    audit = client.get("/organisation?tab=audit").text
    assert "invitation accepted" in audit and "invitation created" in audit


def test_actions_assignment_and_addendum_versions():
    r = client.post("/tenders", data={"title": "Addendum test tender"}, follow_redirects=False)
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        client.post(f"/tenders/{tid}/documents", files=[("files", ("tender.txt", f.read(), "text/plain"))])
    r = client.post(f"/tenders/{tid}/addendum", files=[("files", ("addendum1.txt", b"ADDENDUM No. 1: closing date extended to 30/12/2026", "text/plain"))],
                    follow_redirects=False)
    new = int(r.headers["location"].rsplit("/", 1)[1])
    run_pending()
    with session_scope() as s:
        assert s.get(Tender, tid).version == 1 and s.get(Tender, new).version == 2
        names = [d.filename for d in s.query(Document).filter_by(owner_type="tender", owner_id=new)]
        assert any(n.startswith("ADDENDUM") for n in names) and "tender.txt" in names
        assert s.query(Document).filter_by(owner_type="tender", owner_id=tid).count() == 1  # the earlier version untouched
    assert "version 1" in client.get(f"/tenders/{new}").text.lower() or "addendum" in client.get(f"/tenders/{new}").text.lower()
    # an action's assignment is kept with a history; it must go to a member of the organisation
    key = "0123456789abcdef01234567"
    assert client.post(f"/actions/{key}", data={"assignee": "nobody@nowhere.example"}).status_code == 422
    assert client.post(f"/actions/{key}", data={"assignee": "owner@test.example", "due": "2026-12-01", "status": "in_progress"},
                       follow_redirects=False).status_code == 303
    from app.models import ActionState
    with session_scope() as s:
        st = s.query(ActionState).filter_by(key=key).one()
        assert st.assignee == "owner@test.example" and st.history and st.status == "in_progress"


def test_names_alone_never_merge_companies():
    from app import office
    _company("Twin Name Limited")
    r = client.post("/companies", data={"name": "Twin Name Ltd"}, follow_redirects=False)
    with session_scope() as s:
        org = s.query(Company).filter_by(name="Twin Name Ltd").first().org_id
        cands = [c for c in office.duplicate_candidates(s, org) if c["kind"] == "company" and any("Twin Name" in l for _, l in c["links"])]
        assert cands and all("not evidence" in c["basis"] or "registration number" in c["basis"] for c in cands)
        assert s.query(Company).filter(Company.name.like("Twin Name%")).count() == 2  # nothing merged


def test_templates_and_cv_exports():
    cid = _company("Template Builders Limited")
    for k in ("cover", "letter", "glance", "divider", "profile", "projects", "technical"):
        r = client.get(f"/templates/preview/{k}.pdf", params={"company": cid, "long": 1})
        assert r.status_code == 200 and r.content[:5] == b"%PDF-", k
    from app import cv, kgraph
    with session_scope() as s:
        people = [e for e in kgraph.entities(s, cid, "person") if cv.is_person_name(e.name)]
    if people:
        r = client.get(f"/companies/{cid}/people/{people[0].id}/cv.docx")
        assert r.status_code == 200 and r.content[:2] == b"PK"
        assert client.get(f"/companies/{cid}/people/{people[0].id}").status_code == 200


def test_action_centre_groups_by_who_resolves_and_root_cause():
    """Real-world qualification D2: the same actions grouped by the party who resolves them and by root cause; Studio's
    own problems are never grouped under the contractor."""
    from app import office
    assert office.action_party(dict(kind="problem", url="/jobs/1/advanced")) == "studio"
    assert office.action_party(dict(kind="approval", url="/jobs/1/qs", reason="Pricing run 6")) == "qs"
    assert office.action_party(dict(kind="approval", url="/jobs/1/technical")) == "technical"
    assert office.action_party(dict(kind="approval", url="/jobs/1/submission/3/execution", title="Sign the execution copy")) == "signatory"
    assert office.action_party(dict(kind="document", url="/jobs/1/evidence")) == "contractor"
    assert office.action_cause(dict(kind="document", title="Renew your tax compliance")) == "document_expired"
    assert office.action_cause(dict(kind="mandatory", url="/jobs/1/forms?form=3")) == "form_details"
    for g in ("party", "cause", ""):
        r = client.get(f"/actions?group={g}")
        assert r.status_code == 200 and "Group by root cause" in r.text
