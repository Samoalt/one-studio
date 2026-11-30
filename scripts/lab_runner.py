"""2.0 WS8: the eleven synthetic tenders of the independent laboratory (independent_assurance.laboratory, A10) through
actual, isolated Studio workspaces, judged by the independent oracle (independent_assurance.benchmark, A06).

    python scripts/lab_runner.py OUT [--case construction ...] [--mode mocked|live]

Isolation: its own database and storage under OUT (never the customer database), one organisation per scenario (two
companies where the scenario has two). The expected results are never read before Studio has produced its draft: only
upload.json (files, ownership, and the setup actions a contractor would take) is used to drive Studio.

Modes are reported, never mixed: 'mocked' uses the test doubles of the AI steps (they read only Studio's own fixture
syntax, so the AI-dependent discovery is effectively absent - a floor, not a measure of the product); 'live' uses the
configured model (OPENAI_API_KEY) and is the product measure. Nothing here certifies anything.
"""
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else tempfile.mkdtemp()
MODE = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "mocked"
os.makedirs(OUT, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{OUT}/lab.db"
os.environ["STORAGE_DIR"] = f"{OUT}/storage"
if MODE == "mocked":
    os.environ["LLM_PROVIDER"] = "mock"
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, preparation as prep, submission as sub  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Answer, Field, Job, Question  # noqa: E402
from app.worker import run_pending  # noqa: E402
from independent_assurance import benchmark, laboratory  # noqa: E402

init_db()


def _client(case_id):
    c = TestClient(app)
    email = f"lab-{case_id}@lab.example"
    if not auth.authenticate(email, "lab-password-123"):
        auth.create_owner(email, "lab-password-123", "Lab", f"Lab {case_id}")
    assert c.post("/login", data={"email": email, "password": "lab-password-123"}, follow_redirects=False).status_code == 303
    return c


def _id(r):
    return int(r.headers["location"].rstrip("/").rsplit("/", 1)[1].split("?")[0])


def _answer_stage_a(c, jid):
    with session_scope() as s:
        qa = {q.question_key: q for q in s.query(Question).filter_by(job_id=jid, stage="A")}
    want = {"preparation_mandate": "complete", "bidder_structure": "sole", "eligibility_confirmed": "yes", "site_visit": "no"}
    c.post(f"/jobs/{jid}/answers", data={f"q_{qa[k].id}": v for k, v in want.items() if k in qa})
    run_pending()


def _actions(jid, actions):
    """Setup actions a contractor takes, from upload.json: 'Select A. Example as Architect and B. Example as ...'."""
    from app.models import Question as Q, Response
    done = []
    for a in actions:
        for name, role in re.findall(r"([A-Z]\.?\s*[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*)\s+as\s+([A-Z][\w ]+?)(?=\s+and\s|[.,;]|$)", a):
            key = f"key_personnel:{prep._role_slug(role)}"
            with session_scope() as s:
                q = s.query(Q).filter_by(job_id=jid, question_key=key).first()
                if q is None:
                    q = Q(job_id=jid, question_key=key, stage="B", group="Personnel", text=f"Who is the {role}?", answer_type="text",
                          decision_authority="customer")
                    s.add(q)
                    s.flush()
                s.add(Response(job_id=jid, question_id=q.id, question_key=key, value=name.strip()))
            done.append(f"{name.strip()} -> {role}")
    return done


ORACLE_KEYS = [  # Studio's placed artifact (title) -> the oracle's artifact key
    (r"form of tender(?!\s*secur)", "form_of_tender"), (r"\bPER-1\b|personnel schedule", "per_1"),
    (r"\bFIN-3\.1\b|financial situation", "fin_3_1"), (r"\bFIN-3\.2\b|average annual construction turnover", "fin_3_2"),
    (r"methodology", "methodology"), (r"work programme|programme bar chart", "programme"),
    (r"priced bill|bill of quantities|grand summary", "boq"), (r"evaluation scorecard|evaluator", "evaluator_scorecard"),
    (r"contract agreement", "unsigned_contract"), (r"price schedule|schedule of prices", "price_schedule"),
    (r"delivery schedule", "delivery_schedule"), (r"technical specification", "technical_specification"),
    (r"technical proposal", "technical_proposal"), (r"financial proposal", "financial_proposal"),
    (r"\bexperience\b", "experience"), (r"joint venture agreement|jv agreement", "jv_agreement"),
    (r"tenderer information|company information|\bELI-1\.1\b", "company_information"),
    (r"addend", "addendum_acknowledgement"), (r"revised price", "revised_price_schedule"),
]
EVIDENCE_KEYS = [(r"incorporation", "incorporation"), (r"tax compliance|tax certificate|\btcc\b", "tax_certificate")]


def observe(case_id, data, manifest, artifacts):
    import io
    import zipfile
    import fitz
    pages = manifest["draft_pages"]
    arts = []
    for m in pages:
        t = m["title"]
        keys = [k for rx, k in ORACLE_KEYS if re.search(rx, t, re.I)]
        keys += [k for rx, k in EVIDENCE_KEYS if re.search(rx, t, re.I) and not (m.get("source") or {}).get("placeholder")]
        mc = re.search(r"curriculum vitae.*\(([A-Z][\w ]+)\)", t, re.I)
        if mc:
            keys.append("cv:" + prep._role_slug(mc.group(1)))
        mm = re.search(r"PER-2\b.*?—\s*([A-Z][\w ]+)$", t) or re.search(r"Personnel\s*·\s*([A-Z][\w ]+?):", t)
        if mm and "PER-2" in t:
            keys.append("per_2:" + mm.group(1).strip().split()[0].lower())
        me = re.search(r"\bEQU\b.*?—\s*(.+)$", t)
        if me:
            keys.append("equ:" + re.sub(r"[^a-z]", "", me.group(1).lower().split()[-1]))
        for k in dict.fromkeys(keys):
            arts.append(dict(key=k, rendered=True, placeholder=bool((m.get("source") or {}).get("placeholder")),
                             physical_pages=list(range(m["page_from"], m["page_to"] + 1)), title=t))
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    text = {}
    for v in manifest["draft_volumes"]:
        with fitz.open(stream=z.read(f"draft/{v['name']}"), filetype="pdf") as d:
            text[v["name"]] = [p.get_text() for p in d]
    allpages = [t for v in manifest["draft_volumes"] for t in text[v["name"]]]
    fields = {}
    with session_scope() as s:
        rows = s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == data["job_id"]).all()
    for a, f in rows:
        hint = (f.attribute_hint or "").split(",")[0].strip()
        if hint == "company.legal_name" and a.value:
            where = [i + 1 for i, t in enumerate(allpages) if str(a.value) in t]
            fields["company.legal_name"] = dict(value=a.value, state="verified" if where and a.status in ("populated", "approved") else a.status,
                                                location=where[:1] or None)
    deps = set()
    for f in data["findings"]:
        msg = (f.get("message") or "").lower()
        if f.get("domain") == "pricing" and ("approved" in msg or "approve" in msg):
            deps.add("approved_price")
        if f.get("domain") in ("clarifications", "security") and re.search(r"security|guarantee", msg) and re.search(r"conflict|contradict|differ", msg):
            deps.add("security_conflict")
        if f.get("domain") == "evidence" and "missing" in msg:
            deps.add("missing_evidence")
    evidence = {}
    for m in pages:
        src = m.get("source") or {}
        if src.get("document_id") and src.get("filename") and not src.get("placeholder"):
            stem = re.sub(r"\.pdf$", "", os.path.basename(src["filename"]), flags=re.I)
            evidence.setdefault(stem, {"mapped_source_pages": []})["mapped_source_pages"] += list(src.get("pages") or [])
    return dict(schema="studio.benchmark-observation.v1", case_id=case_id, artifacts=arts, fields=fields, dependencies=sorted(deps),
                evidence=evidence, execution="prepared" if manifest["execution_volumes"] else "withheld",
                draft_available=bool(manifest["draft_volumes"]), mode=MODE)


def run_case(case_id, folder):
    up = json.load(open(os.path.join(folder, "upload.json")))
    c = _client(case_id)
    companies = {}
    for f in up["files"]:
        if f["role"] == "company_evidence" and f["company"] not in companies:
            r = c.post("/companies", data={"name": f["company"]}, follow_redirects=False)
            companies[f["company"]] = _id(r)
    for name, cid in companies.items():
        files = [("files", (os.path.basename(f["path"]), open(os.path.join(folder, f["path"]), "rb").read(), "application/pdf"))
                 for f in up["files"] if f["role"] == "company_evidence" and f["company"] == name]
        c.post(f"/companies/{cid}/documents", files=files)
    run_pending()
    r = c.post("/tenders", data={"title": ""}, follow_redirects=False)
    tid = _id(r)
    tfiles = [("files", (os.path.basename(f["path"]), open(os.path.join(folder, f["path"]), "rb").read(), "application/pdf"))
              for f in up["files"] if f["role"] in ("tender", "tender_addendum")]
    c.post(f"/tenders/{tid}/documents", files=tfiles)
    c.post(f"/tenders/{tid}/analyse")
    run_pending()
    cid = companies.get(up["company"]) or next(iter(companies.values()))
    r = c.post("/jobs", data={"company_id": cid, "tender_id": tid}, follow_redirects=False)
    jid = _id(r)
    run_pending()
    _answer_stage_a(c, jid)
    actions = _actions(jid, up.get("actions") or [])
    prep.deterministic_refresh(jid)
    with session_scope() as s:
        org = s.get(Job, jid).company.org_id if hasattr(s.get(Job, jid), "company") else None
    from app.models import Company
    with session_scope() as s:
        org = s.get(Company, cid).org_id
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    obs = observe(case_id, data, manifest, artifacts)
    obs["setup_actions"] = actions
    return obs, manifest


def main():
    corpus = os.path.join(OUT, "corpus")
    sel = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--case"] or None
    index = laboratory.generate(corpus, sel)
    results = []
    for case in index["cases"]:
        cid = case["case_id"]
        try:
            obs, manifest = run_case(cid, os.path.join(corpus, cid))
            json.dump(obs, open(os.path.join(OUT, f"{cid}.observation.json"), "w"), indent=2, default=str)
            expected = json.load(open(os.path.join(corpus, case["expected"])))  # read only after Studio produced the draft
            ev = benchmark.evaluate(expected, obs)
            results.append(dict(case_id=cid, passed=ev["passed"], counts=ev["counts"],
                                failed=[f"{c['category']}:{c['key']}" for c in ev["checks"] if not c["passed"]],
                                pages=sum(v["pages"] for v in manifest["draft_volumes"])))
        except Exception as e:  # noqa: BLE001 - a scenario that breaks Studio is a result, not a crash of the runner
            import traceback
            results.append(dict(case_id=cid, passed=False, error=f"{type(e).__name__}: {e}"[:300], trace=traceback.format_exc()[-1500:]))
    report = dict(schema="studio.lab-run.v1", mode=MODE, cases=results,
                  passed=sum(r.get("passed") is True for r in results), total=len(results),
                  note="mocked: the AI steps are test doubles - a floor, not a product measure; live: the configured model.")
    json.dump(report, open(os.path.join(OUT, "lab-report.json"), "w"), indent=2, default=str)
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=1))
    for r in results:
        print(r["case_id"], "PASS" if r.get("passed") else "FAIL", r.get("counts") or r.get("error"), (r.get("failed") or [])[:8])


if __name__ == "__main__":
    main()
