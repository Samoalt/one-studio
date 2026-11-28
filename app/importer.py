"""One-time import of Forms Lab data into a ONE STUDIO organisation.

    python -m app.importer --org "PAVICON" [--source postgresql+psycopg://...] [--source-storage /source/storage]

- Reads the Forms Lab database (SOURCE_DATABASE_URL) and its files (SOURCE_STORAGE_DIR). Never writes to either.
- Copies every Forms Lab table with ids preserved, so job 2 stays job 2 and every reference (fact:12, doc:3:p4,
  response:7) still points at the same record. Requires a ONE STUDIO with no companies or tenders yet.
- Gives every imported company and tender to the organisation named by --org (created if needed).
- Copies document files into this system's storage and rewrites their paths.
- Acceptance check, which changes nothing: a throwaway copy of the same data is made in a temporary database, every
  job is recompiled there (no AI calls), and each field's status, value and references are compared with what Forms Lab
  had. The imported jobs themselves stay exactly as they were in Forms Lab. Jobs prepared on older Forms Lab builds
  are expected to differ (the engine has changed since); they are reported, not altered.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

from sqlalchemy import MetaData, create_engine, func, inspect, select, text

from .config import settings
from .db import Base, engine, init_db, session_scope
from .models import Answer, Company, Field, Job, Organisation, Task, Tender

STUDIO_ONLY = {"organisations", "users", "memberships"}
BATCH = 500


def _register(job_id: int) -> dict:
    with session_scope() as s:
        rows = s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all()
        return {f"{f.form_id}:{f.field_key}": (a.status, a.value, sorted(a.source_refs or [])) for a, f in rows}


def _reset_sequences(tables) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        for t in tables:
            if "id" in t.columns:
                conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                                  f"COALESCE((SELECT MAX(id) FROM {t.name}), 0) + 1, false)"))


def _new_path(old: str, source_storage: str, source_prefix: str | None) -> tuple[str, str | None]:
    """(new path in this system's storage, file to copy from — None if not found)."""
    rel = None
    for prefix in filter(None, [source_prefix, "/data/storage", source_storage]):
        p = prefix.rstrip("/") + "/"
        if old.startswith(p):
            rel = old[len(p):]
            break
    if rel is None:  # unknown layout: keep the owner/id/name tail
        rel = "/".join(old.replace("\\", "/").split("/")[-3:])
    src = os.path.join(source_storage, rel)
    return os.path.join(settings.storage_dir, rel), (src if os.path.exists(src) else None)


def run(org_name: str, source_url: str, source_storage: str, source_prefix: str | None = None,
        verify: bool = True, out=print, copy_files: bool = True, recompile_here: bool = False) -> dict:
    init_db()
    src_engine = create_engine(source_url)
    src_tables = set(inspect(src_engine).get_table_names())
    if "companies" not in src_tables:
        raise SystemExit("The source database has no Forms Lab tables")
    with session_scope() as s:
        if s.query(Company).count() or s.query(Tender).count():
            raise SystemExit("This ONE STUDIO already has companies or tenders. The import keeps Forms Lab ids, so it "
                             "needs a fresh system (or reset this system's database first).")
        org = s.query(Organisation).filter_by(name=org_name).first() or Organisation(name=org_name)
        s.add(org)
        s.flush()
        org_id = org.id

    src_meta = MetaData()
    src_meta.reflect(src_engine)
    copied, missing_files, files = {}, [], 0
    order = [t for t in Base.metadata.sorted_tables if t.name not in STUDIO_ONLY and t.name in src_tables]
    with src_engine.connect() as sconn, engine.begin() as tconn:
        for t in order:
            st = src_meta.tables[t.name]
            cols = [c.name for c in t.columns if c.name in st.columns]
            n = 0
            result = sconn.execute(select(*[st.c[c] for c in cols]).order_by(st.c.id if "id" in st.c else None))
            while True:
                chunk = result.fetchmany(BATCH)
                if not chunk:
                    break
                rows = [dict(zip(cols, r)) for r in chunk]
                for r in rows:
                    if t.name in ("companies", "tenders"):
                        r["org_id"] = org_id
                    if t.name == "documents" and r.get("path") and copy_files:
                        new, src = _new_path(r["path"], source_storage, source_prefix)
                        if src and not os.path.exists(new):
                            os.makedirs(os.path.dirname(new), exist_ok=True)
                            shutil.copy2(src, new)
                            files += 1
                        elif not src:
                            missing_files.append(r["path"])
                        r["path"] = new
                tconn.execute(t.insert(), rows)
                n += len(rows)
            copied[t.name] = n
            out(f"  {t.name}: {n}")
    _reset_sequences(order)
    out(f"  files copied: {files}" + (f" · not found: {len(missing_files)}" if missing_files else ""))

    report = {"org_id": org_id, "tables": copied, "files": files, "missing_files": missing_files, "jobs": {}}
    if recompile_here:  # only ever inside the throwaway check database
        from .preparation import recompile
        with session_scope() as s:
            job_ids = [j.id for j in s.query(Job).order_by(Job.id).all()]
        for jid in job_ids:
            before = _register(jid)
            recompile(jid)
            after = _register(jid)
            diffs = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
            report["jobs"][jid] = {"fields": len(before), "changed": diffs}
            out(f"  job {jid}: {len(before)} fields, recompile changed {len(diffs)}" + (" (e.g. " + ", ".join(diffs[:5]) + ")" if diffs else ""))
        return report
    with session_scope() as s:  # tasks queued or running in Forms Lab are not resumed here
        s.query(Task).filter(Task.status.in_(["pending", "running"])).update(
            {"status": "failed", "error": "Imported from Forms Lab; not resumed"}, synchronize_session=False)
    if verify:
        out("Checking (on a throwaway copy — your imported jobs are not changed):")
        tmp = tempfile.mkdtemp()
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp}/check.db", STORAGE_DIR=f"{tmp}/storage")
        r = subprocess.run([sys.executable, "-m", "app.importer", "--org", org_name, "--source", source_url,
                            "--source-storage", source_storage, "--_check"], env=env, capture_output=True, text=True)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("job ")]
        for ln in lines:
            out(ln)
            jid = int(ln.split()[1].rstrip(":"))
            report["jobs"][jid] = {"changed": [] if "changed 0" in ln else ["see line"]}
        if r.returncode != 0:
            out("  check could not run: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1])
        shutil.rmtree(tmp, ignore_errors=True)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--org", required=True, help="Organisation that will own the imported companies and tenders")
    ap.add_argument("--source", default=os.getenv("SOURCE_DATABASE_URL"), help="Forms Lab database URL")
    ap.add_argument("--source-storage", default=os.getenv("SOURCE_STORAGE_DIR", "/source/storage"))
    ap.add_argument("--source-prefix", default=os.getenv("SOURCE_PATH_PREFIX"), help="Path prefix Forms Lab stored (default /data/storage)")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--_check", action="store_true", help=argparse.SUPPRESS)  # internal: the throwaway check copy
    a = ap.parse_args(argv)
    if not a.source:
        ap.error("--source or SOURCE_DATABASE_URL is required")
    if a._check:
        run(a.org, a.source, a.source_storage, verify=False, copy_files=False, recompile_here=True, out=print)
        return 0
    print(f"Importing Forms Lab into organisation '{a.org}'")
    rep = run(a.org, a.source, a.source_storage, a.source_prefix, verify=not a.no_verify)
    same = sorted(j for j, r in rep["jobs"].items() if not r["changed"])
    diff = sorted(j for j, r in rep["jobs"].items() if r["changed"])
    print("Import complete. Every job is exactly as it was in Forms Lab.")
    if same:
        print(f"  Recompiles unchanged on today's engine: jobs {same}.")
    if diff:
        print(f"  Would change if recompiled on today's engine: jobs {diff} (usually prepared on an older Forms Lab build). "
              "They are left as they were; recompile them in ONE STUDIO only if you want today's rules applied.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
