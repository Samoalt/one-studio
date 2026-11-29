"""ONE STUDIO build 1: sign-in, organisation boundary, viewer role, Forms Lab import."""
import os
import subprocess
import sys
import tempfile

from fastapi.testclient import TestClient

from app import auth
from app.db import session_scope
from app.main import app
from app.models import Company, Job, Membership, Tender, User
from tests.test_pipeline import TEST_EMAIL, TEST_PASSWORD, _tmp, client


def _client(email, password):
    c = TestClient(app)
    assert c.post("/login", data={"email": email, "password": password}, follow_redirects=False).status_code == 303
    return c


def test_sign_in_required():
    anon = TestClient(app)
    assert anon.get("/", follow_redirects=False).status_code == 200  # Build 6: the public landing page
    assert anon.get("/api/v2/session").json()["signed_in"] is False
    r = anon.get("/office", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert anon.get("/api/v2/projects").status_code == 401
    assert anon.get("/api/jobs/1").status_code == 401
    assert anon.get("/health").status_code == 200
    assert anon.get("/setup", follow_redirects=False).headers["location"] == "/login"  # setup closes once a user exists
    bad = anon.post("/login", data={"email": TEST_EMAIL, "password": "wrong"}, follow_redirects=False)
    assert "error=1" in bad.headers["location"]
    assert auth.read_session("forged.0000") is None
    assert auth.check_password(TEST_PASSWORD, auth.hash_password(TEST_PASSWORD))


def test_organisation_boundary():
    r = client.post("/companies", data={"name": "Org A Co"}, follow_redirects=False)
    a_cid = int(r.headers["location"].rsplit("/", 1)[1])
    r = client.post("/tenders", data={"title": "Org A tender"}, follow_redirects=False)
    a_tid = int(r.headers["location"].rsplit("/", 1)[1])
    with session_scope() as s:
        a_org = s.get(Company, a_cid).org_id
        assert s.get(Tender, a_tid).org_id == a_org
        job = s.query(Job).first()
        a_job = job.id if job else None

    auth.create_owner("b@other.example", "another-long-password", "B Owner", "Org B")
    b = _client("b@other.example", "another-long-password")
    assert "Org A Co" not in b.get("/companies").text and "Org A tender" not in b.get("/tenders").text
    assert b.get(f"/companies/{a_cid}").status_code == 404
    assert b.get(f"/tenders/{a_tid}").status_code == 404
    assert b.post(f"/tenders/{a_tid}/analyse").status_code == 404
    assert b.get("/companies/999999").status_code == 404  # same answer: existence not revealed
    if a_job:
        assert b.get(f"/jobs/{a_job}").status_code == 404
        assert b.get(f"/api/jobs/{a_job}").status_code == 404
        assert b.get(f"/jobs/{a_job}/register.xlsx").status_code == 404
    # B's own company, but A's tender: no cross-organisation job
    r = b.post("/companies", data={"name": "Org B Co"}, follow_redirects=False)
    b_cid = int(r.headers["location"].rsplit("/", 1)[1])
    assert b.post("/jobs", data={"company_id": b_cid, "tender_id": a_tid}).status_code == 404
    assert b.get(f"/companies/{b_cid}").status_code == 200


def test_viewer_cannot_change_data():
    client.post("/organisation/members", data={"email": "viewer@test.example", "name": "V", "role": "viewer",
                                               "password": "viewer-password-1"})
    with session_scope() as s:
        u = s.query(User).filter_by(email="viewer@test.example").one()
        assert s.query(Membership).filter_by(user_id=u.id).one().role == "viewer"
    v = _client("viewer@test.example", "viewer-password-1")
    assert v.get("/companies").status_code == 200
    assert v.post("/companies", data={"name": "nope"}).status_code == 403
    assert v.post("/organisation/members", data={"email": "x@y.z", "password": "0123456789"}).status_code == 403


def test_import_from_forms_lab():
    """Import this test run's own database as if it were Forms Lab: ids kept, files copied, recompile unchanged."""
    source = os.environ["DATABASE_URL"]
    with session_scope() as s:
        n_jobs, n_companies = s.query(Job).count(), s.query(Company).count()
    assert n_jobs >= 1, "needs the pipeline tests to have created a job"
    dest = tempfile.mkdtemp()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{dest}/studio.db", STORAGE_DIR=f"{dest}/storage", LLM_PROVIDER="mock")
    r = subprocess.run([sys.executable, "-m", "app.importer", "--org", "PAVICON", "--source", source,
                        "--source-storage", f"{_tmp}/storage", "--source-prefix", f"{_tmp}/storage"],
                       env=env, capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "recompile changed 0" in r.stdout and "changed 1" not in r.stdout
    assert "not found" not in r.stdout
    from sqlalchemy import create_engine, text
    e = create_engine(f"sqlite:///{dest}/studio.db")
    with e.connect() as c:
        assert c.execute(text("select count(*) from jobs")).scalar() == n_jobs
        assert c.execute(text("select count(*) from companies")).scalar() == n_companies
        assert c.execute(text("select count(distinct org_id) from companies")).scalar() == 1
        assert c.execute(text("select count(*) from users")).scalar() == 0  # people sign up, they are not copied
        paths = [p for (p,) in c.execute(text("select path from documents"))]
    assert paths and all(p.startswith(f"{dest}/storage") and os.path.exists(p) for p in paths)
    # the imported answers are exactly the source's: the check ran on a throwaway copy
    q = text("select job_id, field_id, status, value, source_refs from answers order by id")
    import json

    def norm(rows):  # SQLite returns JSON columns as text, Postgres as values
        return [tuple(json.loads(v) if isinstance(v, str) and v[:1] in '["{' or v == "null" else v for v in r) for r in rows]
    with create_engine(source).connect() as c1, e.connect() as c2:
        assert norm(c1.execute(q)) == norm(c2.execute(q))
    # a second import into the same system is refused rather than duplicating
    again = subprocess.run([sys.executable, "-m", "app.importer", "--org", "PAVICON", "--source", source,
                            "--source-storage", f"{_tmp}/storage"], env=env, capture_output=True, text=True,
                           cwd=os.path.dirname(os.path.dirname(__file__)))
    assert again.returncode != 0 and "already has companies" in (again.stdout + again.stderr)


def test_import_check_never_changes_jobs():
    """A job whose recompile WOULD change (here: forced by editing the source copy) is reported, not altered."""
    import pytest
    from sqlalchemy import create_engine, text
    if not os.environ["DATABASE_URL"].startswith("sqlite"):
        pytest.skip("builds its source by copying the SQLite test database")
    src_dir = tempfile.mkdtemp()
    src = f"sqlite:///{src_dir}/src.db"
    # make a source: this run's database with one answer put into a state today's engine would correct
    import shutil
    shutil.copy(os.environ["DATABASE_URL"].replace("sqlite:///", ""), f"{src_dir}/src.db")
    with create_engine(src).begin() as c:
        c.execute(text("update answers set status='awaiting_decision', reason='old build' where id = (select a.id from answers a join fields f on f.id=a.field_id where f.field_key like '%custom_guarantor' limit 1)"))
    dest = tempfile.mkdtemp()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{dest}/studio.db", STORAGE_DIR=f"{dest}/storage", LLM_PROVIDER="mock")
    r = subprocess.run([sys.executable, "-m", "app.importer", "--org", "PAVICON", "--source", src,
                        "--source-storage", f"{_tmp}/storage"], env=env, capture_output=True, text=True,
                       cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "recompile changed 1" in r.stdout and "Would change if recompiled" in r.stdout
    with create_engine(f"sqlite:///{dest}/studio.db").connect() as c:
        assert c.execute(text("select count(*) from answers where reason='old build'")).scalar() == 1
