"""2.0 WS8: the eleven synthetic tenders of the independent laboratory (independent_assurance.laboratory, A10) through
actual, isolated Studio workspaces, judged by the independent oracle (independent_assurance.benchmark, A06).

    python scripts/lab_runner.py OUT --mode mocked|live [--case construction ...]
    python scripts/lab_runner.py OUT --mode live --resume [--case construction]   # compose again from the stored
                                     # workspace: no upload, no analysis, no AI call - only the deterministic refresh,
                                     # the composition and the observation

OUT must be a new folder: it receives its own database and storage (never the customer database) and, per case,
cases/<id>/ with the actual draft.zip, the observation, the provenance, the setup taken and the oracle result.

Discipline (qualification, not development):
  * Studio is driven only by upload.json - the files, their ownership and the setup actions a contractor would take.
    expected.json is read only after Studio has produced the draft, to know which keys to look up in what Studio
    produced and to judge. Nothing from it ever reaches Studio.
  * Observations are read from the actual rendered PDF: an artifact is 'rendered' only when all its pages exist in the
    volume and carry its own content; a field is 'verified' only when Studio's answer is printed inside that form's
    pages; a withheld value is 'blank_verified' only when Studio's answer is empty and no candidate value from the
    company's records is printed on that form's pages.
  * Modes are never mixed. mocked: the AI steps are Studio's test doubles (a floor, not the product). live: the
    configured model; the run refuses to start without OPENAI_API_KEY and never inherits a mock provider.
"""
import argparse
import io
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ap = argparse.ArgumentParser(description="ONE STUDIO laboratory runner (A10 corpus, A06 oracle)")
ap.add_argument("out")
ap.add_argument("--mode", required=True, choices=["mocked", "live"])
ap.add_argument("--case", action="append")
ap.add_argument("--resume", action="store_true", help="re-compose the cases already prepared in OUT's own laboratory database")
ap.add_argument("--initiate-technical", action="store_true",
                help="with --resume: also start the workflows (BoQ reading, pricing with a supplied rate book, the Technical Agent - a paid AI step in live mode); fresh runs always start them")
ARGS = ap.parse_args()
OUT = os.path.abspath(ARGS.out)
if ARGS.resume and not os.path.exists(os.path.join(OUT, "lab.db")):
    sys.exit(f"{OUT} holds no laboratory database to resume")
if not ARGS.resume and os.path.exists(os.path.join(OUT, "lab.db")):
    sys.exit(f"{OUT} already holds a laboratory database: use a new output folder (runs never share a database), or --resume")
if ARGS.mode == "live":
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("live mode needs OPENAI_API_KEY (it is the product measure; a mocked run is never reported as live)")
    os.environ["LLM_PROVIDER"] = "openai"  # never inherit a mock provider from the environment
else:
    os.environ["LLM_PROVIDER"] = "mock"
os.makedirs(OUT, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{OUT}/lab.db"
os.environ["STORAGE_DIR"] = f"{OUT}/storage"
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import fitz  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, preparation as prep, submission as sub  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Answer, Company, CompanyFact, Field, Form, Question, Response  # noqa: E402
from app.worker import run_pending  # noqa: E402
from independent_assurance import benchmark, laboratory
from independent_assurance.qualification_fixes import own_content, security_conflict, artifact_content, representation_keys, technical_coherence  # noqa: E402

assert settings.llm_provider == ("mock" if ARGS.mode == "mocked" else "openai"), "mode and provider disagree"
assert settings.database_url.endswith(f"{OUT}/lab.db"), "the laboratory must never use another database"
init_db()

STOP = {"form", "the", "and", "for", "with", "tender", "tenderer", "schedule", "details", "section", "contractor"}


def slug(t):
    return re.sub(r"[^a-z0-9]+", "_", (t or "").lower()).strip("_")


def norm(t):
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


# ------------------------------------------------------------------ driving Studio from upload.json only

def _client(case_id):
    c = TestClient(app)
    email = f"lab-{case_id}@lab.example"
    if not auth.authenticate(email, "lab-password-123"):
        auth.create_owner(email, "lab-password-123", "Lab", f"Lab {case_id}")
    assert c.post("/login", data={"email": email, "password": "lab-password-123"}, follow_redirects=False).status_code == 303
    return c


def _id(r):
    return int(r.headers["location"].rstrip("/").rsplit("/", 1)[1].split("?")[0])


def _respond(jid, key, value, text=None):
    with session_scope() as s:
        q = s.query(Question).filter_by(job_id=jid, question_key=key).first()
        if q is None:  # the same question Studio itself asks (a person choice for a role)
            q = Question(job_id=jid, question_key=key, stage="B", group="Laboratory setup", text=text or key,
                         answer_type="person" if key.startswith(("key_personnel:", "authorised_representative")) else "text",
                         decision_authority="customer")
            s.add(q)
            s.flush()
        s.add(Response(job_id=jid, question_id=q.id, question_key=key, value=value))


def setup_from_actions(actions, companies, bidder):
    """What the setup actions ask a contractor to do, in Studio's terms (structure, partner, people, sequence)."""
    text = " ".join(actions)
    plan = {"bidder_structure": "sole", "jv_partner": None, "roles": [], "inspect": bidder, "addendum_after_preparation": False}
    if re.search(r"\bJV\b|joint venture", text, re.I) and re.search(r"\bselect|\bchoose|create both", text, re.I):
        plan["bidder_structure"] = "joint_venture"
        plan["jv_partner"] = next((n for n in companies if n != bidder), None)
    for a in actions:
        for name, role in re.findall(r"\b([A-Z]\.\s*[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*)\s+as\s+([A-Za-z][A-Za-z ]+?)(?=\s+and\s|[.,;]|$)", a):
            plan["roles"].append((name.strip(), role.strip().title()))
    m = re.search(r"Inspect\s+([A-Z]\w*)'s\s+draft", text)
    if m:
        plan["inspect"] = next((n for n in companies if re.search(rf"\b{re.escape(m.group(1))}\b", n)), bidder)
    plan["addendum_after_preparation"] = bool(re.search(r"before uploading the addendum", text, re.I))
    return plan


def _answer_stage_a(c, jid, structure):
    with session_scope() as s:
        qa = {q.question_key: q for q in s.query(Question).filter_by(job_id=jid, stage="A")}
    # every Stage A question a contractor answers: completing Stage A is what starts the product's own preparation pass
    want = {"preparation_mandate": "complete", "price_boq": "studio", "bidder_structure": structure, "eligibility_confirmed": "yes",
            "site_visit": "no"}
    c.post(f"/jobs/{jid}/answers", data={f"q_{qa[k].id}": v for k, v in want.items() if k in qa})
    run_pending()
    with session_scope() as s:  # the structure is recorded even when Stage A asked nothing about it
        have = {r.question_key: r.value for r in s.query(Response).filter_by(job_id=jid)}
    if have.get("bidder_structure") != structure:
        _respond(jid, "bidder_structure", structure, text="Bidder structure")


def _usage(s):
    from app.models import Usage as UsageRecord
    return s.query(UsageRecord).count(), round(sum(u.cost_usd or 0 for u in s.query(UsageRecord)), 6)


def _spent(before, after):
    return dict(ai_calls=after[0] - before[0], cost_usd=round(after[1] - before[1], 6))


def initiate_workflows(c, jid):
    """What a contractor starts in Studio after preparation, in the engines' dependency order, each recorded as initiated
    or not, its outcome and its actual AI cost: (1) the QS engine reads the tender's bill (structural, no pricing);
    (2) pricing with the contractor's rate book when the corpus supplies one (never approved - the case's actions say so);
    (3) the Technical Agent drafts methodology and programme from the bill's work packages (AI in live mode)."""
    from app import qs, technical_studio as ts
    from app.models import Job, RateBook, Task
    out = {}
    with session_scope() as s:
        job = s.get(Job, jid)
        doc = qs.boq_document(s, job)
        t0 = _usage(s)
        try:
            st = qs.structural_boq(s, job, fetch=True)
            payable = [x for x in (st or {}).get("items", []) if x.get("row_class") not in qs.NEVER_WORK]
            out["boq_extraction"] = dict(initiated=True, document=doc.filename if doc else None, items=len((st or {}).get("items", [])),
                                         payable=len(payable), bills=[b.get("name") for b in ((st or {}).get("structure") or {}).get("bills", [])],
                                         findings=[f.get("code") for f in ((st or {}).get("structure") or {}).get("hierarchy_findings", [])],
                                         **_spent(t0, _usage(s)))
        except Exception as e:  # noqa: BLE001 - an engine that cannot be reached or refuses is a result
            out["boq_extraction"] = dict(initiated=True, document=doc.filename if doc else None, error=f"{type(e).__name__}: {e}"[:300])
        book = s.query(RateBook).filter_by(org_id=s.get(Company, job.company_id).org_id).order_by(RateBook.id.desc()).first()
        book_id, doc_id = (book.id if book else None), (doc.id if doc else None)
    if book_id and doc_id:
        with session_scope() as s:
            t0 = _usage(s)
        r = c.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": book_id, "region": "", "document_id": doc_id}, follow_redirects=False)
        run_pending()
        with session_scope() as s:
            run = qs.latest_run(s, jid)
            out["pricing"] = dict(initiated=r.status_code in (200, 303), rate_book=s.get(RateBook, book_id).filename,
                                  status=run.status if run else None, error=run.error if run else None, total=run.total if run else None,
                                  needs_qs=run.needs_qs if run else None, approved=bool(qs.approved_run(s, jid)),
                                  coverage=((run.summary or {}).get("reconciliation") or {}).get("pricing") if run else None,
                                  **_spent(t0, _usage(s)))
    else:
        out["pricing"] = dict(initiated=False, reason="No rate book supplied with this case" if not book_id else "No bill of quantities document")
    with session_scope() as s:
        t0 = _usage(s)
        seen = ts.latest(s, jid)  # the revision the contractor's page shows: the product's revision control is honoured, not bypassed
    r = c.post(f"/jobs/{jid}/technical/generate", data={"revision": str(seen.revision) if seen else ""}, follow_redirects=False)
    err = re.search(r"err=([^&]+)", r.headers.get("location", ""))
    run_pending()
    with session_scope() as s:
        t = s.query(Task).filter_by(job_id=jid, kind="technical_propose").order_by(Task.id.desc()).first()
        latest = ts.latest(s, jid)
        m = latest.model if latest else {}
        out["technical"] = {"initiated": not err, "task_status": t.status if t else None, "error": (t.error if t else None) or
                            (__import__("urllib.parse").parse.unquote(err.group(1)) if err else None),
                            "revision": latest.revision if latest else None,
                            "work_packages": len((m or {}).get("activities") or []),
                            "documents": sorted(((m or {}).get("documents") or {}).keys()) if isinstance((m or {}).get("documents"), dict) else
                                         [d.get("key") or d.get("title") for d in (m or {}).get("documents") or []],
                            **_spent(t0, _usage(s))}
    return out


def resume_case(case_id, folder, dest):
    """The case's workspace as the earlier run left it (tender analysed, documents read, job prepared): find it in this
    laboratory database, apply the setup actions again (idempotent responses), and compose. No upload, no analysis and
    no AI call are repeated."""
    from app.models import Job, Membership, User
    up = json.load(open(os.path.join(folder, "upload.json")))
    with session_scope() as s:
        org = s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == f"lab-{case_id}@lab.example").one().org_id
        companies = {c.name: c.id for c in s.query(Company).filter_by(org_id=org)}
        jobs = {}
        for j in s.query(Job).filter(Job.company_id.in_(list(companies.values()))).order_by(Job.id):
            jobs[next(n for n, i in companies.items() if i == j.company_id)] = (j.id, j.tender_id)
    if not jobs:
        raise RuntimeError("No prepared job for this case in the laboratory database: run it without --resume")
    plan = setup_from_actions(up.get("actions") or [], list(companies), up["company"])
    for name, (jid, _t) in jobs.items():
        with session_scope() as s:
            have = {r.question_key: r.value for r in s.query(Response).filter_by(job_id=jid)}
        if have.get("bidder_structure") != plan["bidder_structure"]:
            _respond(jid, "bidder_structure", plan["bidder_structure"], text="Bidder structure")
        if plan["jv_partner"] and have.get("jv_partner") != plan["jv_partner"]:
            _respond(jid, "jv_partner", plan["jv_partner"], text="Joint venture partner")
        for person, role in plan["roles"]:
            key = f"key_personnel:{prep._role_slug(role)}"
            if have.get(key) != person:
                _respond(jid, key, person, text=f"Who is the proposed {role}")
        prep.deterministic_refresh(jid)
    jid, tid = jobs.get(plan["inspect"]) or next(iter(jobs.values()))
    workflows = None
    if ARGS.initiate_technical:
        workflows = initiate_workflows(_client(case_id), jid)
    with session_scope() as s:
        org = s.get(Company, companies[plan["inspect"]]).org_id
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    return _keep(dest, artifacts, dict(plan=plan, companies=companies, jobs={n: j for n, (j, _) in jobs.items()}, tender_id=tid,
                                       mode=ARGS.mode, provider=settings.llm_provider, resumed=True,
                                       workflows=workflows or {"technical": {"initiated": False, "reason": "resumed without --initiate-technical (no AI step repeated)"}}),
                 dict(jid=jid, company_id=companies[plan["inspect"]], companies=companies, data=data, manifest=manifest,
                      package=artifacts["draft.zip"], plan=plan))


def _keep(dest, artifacts, setup, run):
    os.makedirs(dest, exist_ok=True)
    open(os.path.join(dest, "draft.zip"), "wb").write(artifacts["draft.zip"])
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    if "review/provenance.json" in z.namelist():
        open(os.path.join(dest, "provenance.json"), "wb").write(z.read("review/provenance.json"))
    json.dump(setup, open(os.path.join(dest, "setup.json"), "w"), indent=2)
    return run


def run_case(case_id, folder, dest):
    up = json.load(open(os.path.join(folder, "upload.json")))
    c = _client(case_id)
    companies = {}
    for f in up["files"]:
        if f["role"] == "company_evidence" and f["company"] not in companies:
            companies[f["company"]] = _id(c.post("/companies", data={"name": f["company"]}, follow_redirects=False))
    if up["company"] not in companies:
        companies[up["company"]] = _id(c.post("/companies", data={"name": up["company"]}, follow_redirects=False))
    for name, cid in companies.items():
        files = [("files", (os.path.basename(f["path"]), open(os.path.join(folder, f["path"]), "rb").read(), "application/pdf"))
                 for f in up["files"] if f["role"] == "company_evidence" and f["company"] == name]
        if files:
            c.post(f"/companies/{cid}/documents", files=files)
    for f in up["files"]:  # the contractor's own rate book, uploaded as a contractor does (Rate books)
        if f["role"] == "rate_book":
            c.post("/rate-books", data={"name": f"{up['company']} rate book"},
                   files={"file": (os.path.basename(f["path"]), open(os.path.join(folder, f["path"]), "rb").read(), "text/csv")})
    run_pending()
    plan = setup_from_actions(up.get("actions") or [], list(companies), up["company"])
    tid = _id(c.post("/tenders", data={"title": ""}, follow_redirects=False))

    def upload_tender(roles):
        fs = [("files", (os.path.basename(f["path"]), open(os.path.join(folder, f["path"]), "rb").read(), "application/pdf"))
              for f in up["files"] if f["role"] in roles]
        if fs:
            c.post(f"/tenders/{tid}/documents", files=fs)
            c.post(f"/tenders/{tid}/analyse")
            run_pending()
    upload_tender(("tender",) if plan["addendum_after_preparation"] else ("tender", "tender_addendum"))
    # one job per company that bids (two companies on one tender: both bid; the inspected one is judged)
    bidders = [plan["inspect"]] + ([n for n in companies if n != plan["inspect"]] if plan["bidder_structure"] == "sole" and len(companies) > 1 else [])
    jobs = {}
    for name in bidders:
        jid = _id(c.post("/jobs", data={"company_id": companies[name], "tender_id": tid}, follow_redirects=False))
        run_pending()
        _answer_stage_a(c, jid, plan["bidder_structure"])
        if plan["jv_partner"]:
            _respond(jid, "jv_partner", plan["jv_partner"], text="Joint venture partner")
        for person, role in plan["roles"]:
            _respond(jid, f"key_personnel:{prep._role_slug(role)}", person, text=f"Who is the proposed {role}")
        jobs[name] = jid
    if plan["addendum_after_preparation"]:
        for j in jobs.values():
            prep.deterministic_refresh(j)
        upload_tender(("tender_addendum",))
    for j in jobs.values():
        prep.deterministic_refresh(j)
    jid = jobs[plan["inspect"]]
    workflows = initiate_workflows(c, jid)
    with session_scope() as s:
        org = s.get(Company, companies[plan["inspect"]]).org_id
    data, manifest, artifacts = sub.compile_package(jid, org, sub.default_options())
    os.makedirs(dest, exist_ok=True)
    open(os.path.join(dest, "draft.zip"), "wb").write(artifacts["draft.zip"])
    z = zipfile.ZipFile(io.BytesIO(artifacts["draft.zip"]))
    if "review/provenance.json" in z.namelist():
        open(os.path.join(dest, "provenance.json"), "wb").write(z.read("review/provenance.json"))
    with session_scope() as s:
        from app.models import Usage as UsageRecord
        ledger = {}
        for u in s.query(UsageRecord).all():
            e = ledger.setdefault(u.prompt_name, dict(calls=0, cost_usd=0.0, model=u.model))
            e["calls"] += 1
            e["cost_usd"] = round(e["cost_usd"] + (u.cost_usd or 0), 6)
        usage = dict(by_prompt=ledger, calls=sum(e["calls"] for e in ledger.values()), cost_usd=round(sum(e["cost_usd"] for e in ledger.values()), 6))
    json.dump(dict(plan=plan, companies=companies, jobs=jobs, tender_id=tid, mode=ARGS.mode, provider=settings.llm_provider, workflows=workflows,
                   usage=usage),
              open(os.path.join(dest, "setup.json"), "w"), indent=2)
    return dict(jid=jid, company_id=companies[plan["inspect"]], companies=companies, data=data, manifest=manifest,
                package=artifacts["draft.zip"], plan=plan)


# ------------------------------------------------------------------ observing the actual PDF

FORM_KEYS = {"form_of_tender", "per_1", "fin_3_1", "fin_3_2"}  # observed only on a rendered form, never on evidence titled after a requirement
ORACLE_KEYS = [
    (r"form of tender(?!\s*secur)", "form_of_tender"), (r"\bPER-1\b|personnel schedule", "per_1"),
    (r"\bFIN-3\.1\b|financial situation", "fin_3_1"), (r"\bFIN-3\.2\b|average annual construction turnover", "fin_3_2"),
    (r"methodology", "methodology"), (r"work programme|programme bar chart", "programme"),
    (r"priced bill|bills? of quantities|grand summary", "boq"), (r"evaluation scorecard|evaluator", "evaluator_scorecard"),
    (r"contract agreement", "unsigned_contract"), (r"price schedule|schedule of prices", "price_schedule"),
    (r"delivery schedule", "delivery_schedule"), (r"technical specification", "technical_specification"),
    (r"technical proposal", "technical_proposal"), (r"financial proposal", "financial_proposal"),
    (r"\bexperience\b", "experience"), (r"joint venture agreement|jv agreement", "jv_agreement"),
    (r"tenderer information|company information|\bELI-1\.1\b", "company_information"),
    (r"addend", "addendum_acknowledgement"), (r"revised price", "revised_price_schedule"),
    (r"incorporation", "incorporation"), (r"tax compliance|tax certificate|\btcc\b", "tax_certificate"),
]


def _volumes(manifest, package):
    """Every rendered page of the draft: {volume index: [(text, image count)]}."""
    z = zipfile.ZipFile(io.BytesIO(package))
    out = {}
    for i, v in enumerate(manifest["draft_volumes"], 1):
        with fitz.open(stream=z.read(f"draft/{v['name']}"), filetype="pdf") as d:
            out[i] = [(p.get_text(), len(p.get_images())) for p in d]
    return out


def _pages(m, vols):
    pages = vols.get(m["volume"]) or []
    return [(i, pages[i - 1]) for i in range(m["page_from"], m["page_to"] + 1) if 1 <= i <= len(pages)]


def _own_content(title, pages):
    return own_content(title, pages)

def observe(case_id, run, expected):
    """Read what Studio produced. `expected` only names which oracle keys to look up; every value comes from Studio's
    records and the rendered PDF."""
    data, manifest, package = run["data"], run["manifest"], run["package"]
    vols = _volumes(manifest, package)
    with session_scope() as s:
        rows = s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id) \
            .filter(Answer.job_id == run["jid"]).all()
        facts = [(f.attribute or "", f.entity_name or "", str(f.value or "")) for f in
                 s.query(CompanyFact).filter_by(company_id=run["company_id"], superseded_in=None)]
    form_role = {}  # the role a personnel form is for: its instance label, else the position it actually prints, else its bound role
    for a, f, fm in rows:
        if fm.instance_label:
            form_role[fm.id] = fm.instance_label
        elif re.search(r"position|role", f.label or "", re.I) and isinstance(a.value, str) and a.value.strip() and \
                a.status in ("populated", "approved"):
            form_role.setdefault(fm.id, a.value.strip())
    for a, f, fm in rows:
        if ":" in (f.decision_key or "") and _base(f.decision_key) == "key_personnel":
            form_role.setdefault(fm.id, f.decision_key.split(":", 1)[1].replace("_", " "))
    arts = []
    technical_parts = {}
    for m in manifest["draft_pages"]:
        t, src = m["title"], m.get("source") or {}
        pages = _pages(m, vols)
        placeholder = bool(src.get("placeholder")) or any("to be inserted" in p[1][0].lower() for p in pages)
        keys = [k for rx, k in ORACLE_KEYS if re.search(rx, t, re.I)
                and (k not in FORM_KEYS or re.fullmatch(r"form-\d+", m["key"]))]  # a CV titled '... submit PER-1 ...' is not PER-1
        mm = re.search(r"PER-2\b.*?—\s*([A-Z][\w ]+)$", t) or re.search(r"Personnel\s*·\s*([A-Z][\w ]+?):", t)
        if mm and "PER-2" in t:
            keys.append("per_2:" + slug(mm.group(1)))
        elif "PER-2" in t and re.fullmatch(r"form-\d+", m["key"]) and form_role.get(int(m["key"].split("-")[1])):
            keys.append("per_2:" + slug(form_role[int(m["key"].split("-")[1])]))
        me = re.search(r"\bEQU\b.*?—\s*(.+)$", t)
        if me:
            keys.append("equ:" + slug(me.group(1)))
        mc = re.search(r"curriculum vitae.*\(([A-Za-z][\w ]+)\)", t, re.I)
        if mc:
            keys.append("cv:" + slug(mc.group(1)))
        complete = len(pages) == m["page_to"] - m["page_from"] + 1
        rendered = bool(pages) and complete and artifact_content(m, pages)
        if rendered and not placeholder and m['key'].startswith('technical-'):
            technical_parts[m['key']] = pages
        keys = representation_keys(m, keys)
        for k in dict.fromkeys(keys):
            arts.append(dict(key=k, rendered=rendered, placeholder=placeholder, physical_pages=[p for p, _ in pages] if rendered else [],
                             volume=m["volume"], title=t, artifact_key=m["key"]))
    # aliases: an oracle key the observation names more fully (per_2:engineer -> per_2:structural_engineer) matches only
    # when exactly one observed key of that kind carries the oracle's word as a whole word; ambiguity matches nothing
    aliases, ambiguous = {}, []
    have = {a["key"] for a in arts}
    for k in list(expected.get("required", [])) + list(expected.get("forbidden", [])):
        if k in have or ":" not in k:
            continue
        kind, tok = k.split(":", 1)
        cands = sorted({h for h in have if h.startswith(kind + ":") and set(tok.split("_")) <= set(h.split(":", 1)[1].split("_"))})
        if len(cands) == 1:
            aliases[k] = cands[0]
        elif len(cands) > 1:
            ambiguous.append(dict(key=k, candidates=cands))
    for k, h in aliases.items():
        arts += [dict(a, key=k, alias_of=h) for a in arts if a["key"] == h]
    by_form = {int(m["key"].split("-")[1]): m for m in manifest["draft_pages"] if re.fullmatch(r"form-\d+", m["key"])}

    def form_pages(form_id):
        m = by_form.get(form_id)
        return _pages(m, vols) if m else []

    def located(form_id, value):
        if value in (None, "", [], {}):
            return None
        if isinstance(value, list):
            value = " ".join(str(x) for r in value for x in (r.values() if isinstance(r, dict) else [r]))
        v = norm(value)
        return next((p for p, (t, _) in form_pages(form_id) if v and v[:60] in norm(t)), None)

    def candidates(key):
        """Studio's answers for an oracle field key (from Studio's own field bindings, never from the expected value)."""
        if key in ("company.legal_name", "lead.legal_name"):
            return [x for x in rows if (x[1].attribute_hint or "").split(",")[0].strip() == "company.legal_name"]
        if key == "partner.legal_name":
            return [x for x in rows if _base(x[1].decision_key) == "jv_partner"]
        if key.startswith("company."):
            return [x for x in rows if (x[1].attribute_hint or "").split(",")[0].strip() == key]
        if key.startswith("person:"):
            role, attr = key[7:].split(".", 1)
            return [x for x in rows if form_role.get(x[2].id) and set(role.split("_")) <= set(slug(form_role[x[2].id]).split("_"))
                    and attr.split("_")[0] in x[1].label.lower()]
        if key.startswith("equ:"):
            item, attr = key[4:].split(".", 1)
            return [x for x in rows if x[2].instance_label and item in slug(x[2].instance_label).split("_") and attr in x[1].label.lower()]
        mf = re.match(r"fin(?:_3_\d)?:(\d{4}):(\w+)", key)
        if mf:
            metric = {"assets": "total_assets"}.get(mf.group(2), mf.group(2))
            return [x for x in rows if (x[1].attribute_hint or "").startswith(f"fin:{metric}@") and mf.group(1) in f"{x[1].label} {x[0].derivation or ''} {x[0].reason or ''}"]
        word = key.split(".")[-1].split(":")[-1].replace("_", " ")
        return [x for x in rows if word in x[1].label.lower()]

    same_form = {}
    for a, f, fm in rows:
        if isinstance(a.value, str) and len(a.value.strip()) >= 3:
            same_form.setdefault((fm.id, norm(a.value)), []).append(f.label)

    def semantic(a, f, fm):
        """Separate from presence: a value printed in a field of another kind on the same form (a person's name in the
        qualification and position fields) is suspect, whatever its presence."""
        if not isinstance(a.value, str) or len(a.value.strip()) < 3:
            return "unknown"
        kinds = {("name" if re.search(r"\bname\b|candidate", lab, re.I) else "position" if re.search(r"position|role", lab, re.I) else
                  "qualification" if re.search(r"qualif|degree|academic", lab, re.I) else lab.lower()[:30])
                 for lab in same_form.get((fm.id, norm(a.value)), [])}
        return "suspect" if len(kinds) > 1 else "consistent"

    fields = {}
    for key in expected.get("fields", {}):
        best = None
        for a, f, fm in candidates(key):
            where = located(fm.id, a.value)
            sem = semantic(a, f, fm)
            printed = bool(where) and a.status in ("populated", "approved")
            cand = dict(value=a.value, status=a.status, form=fm.code, field=f.label, presence="printed" if printed else "absent",
                        semantic=sem, state="verified" if printed and sem != "suspect" else ("semantic_suspect" if printed else (a.status or "unknown")),
                        location=dict(form=fm.code, page=where) if where else None)
            if best is None or (cand["state"] == "verified" and best["state"] != "verified"):
                best = cand
        fields[key] = best or dict(value=None, state="not_found", location=None)
    for key in expected.get("withheld", []):
        rec = dict(value=None, state="not_found", blank_verified=False)
        word = key.split(".")[-1].split(":")[-1]
        for a, f, fm in candidates(key):
            pages = form_pages(fm.id)
            cands = [v for attr, _, v in facts if len(v) >= 3 and word.replace("assets", "total_assets") in attr]
            printed = [v for v in cands if any(norm(v) and norm(v) in norm(t) for _, (t, _) in pages)]
            empty = a.value in (None, "", [], {})
            rec = dict(value=a.value, status=a.status, form=fm.code, state="withheld" if empty else a.status,
                       blank_verified=empty and bool(pages) and not printed, printed_candidates=printed[:3])
            break
        fields[key] = rec
    deps, raw = set(), []
    for a in (manifest.get("quality") or {}).get("actions") or []:
        if a["party"] != "studio":
            raw.append(f"{a['party']}: {a['title']}")
    for f in data["findings"]:
        msg = (f.get("message") or "").lower()
        if f.get("domain") == "pricing" and "approv" in msg:
            deps.update({"approved_price", "price_approval"})
        if f.get("domain") in ("clarifications", "security") and re.search(r"security|guarantee", msg) and re.search(r"conflict|contradict|differ", msg):
            deps.add("security_conflict")
        if "key_personnel" in msg or re.search(r"name the person|personnel.*awaiting", msg):
            deps.add("manager_assignment")
        if f.get("domain") == "evidence" and re.search(r"image|scan|visual", msg):
            deps.add("manual_visual_verification")
        if re.search(r"conflict", msg) and re.search(r"financ|statement|assets|turnover", msg):
            deps.add("financial_conflict")
        if re.search(r"addend", msg) and re.search(r"price", msg):
            deps.add("reprice_after_addendum")
    if security_conflict(data["findings"], (manifest.get("quality") or {}).get("actions") or []):
        deps.add("security_conflict")
    evidence = {}
    image_only = set((manifest.get("rendered_audit") or {}).get("unverified_image_artifacts") or [])
    for m in manifest["draft_pages"]:
        src = m.get("source") or {}
        if src.get("document_id") and src.get("filename") and not src.get("placeholder"):
            stem = re.sub(r"\.pdf$", "", os.path.basename(src["filename"]), flags=re.I)
            e = evidence.setdefault(stem, {"mapped_source_pages": [], "state": "text_verified"})
            e["mapped_source_pages"] += list(src.get("pages") or [])
            if m["key"] in image_only:
                e["state"] = "unverified"
    return dict(schema="studio.benchmark-observation.v1", case_id=case_id, mode=ARGS.mode, provider=settings.llm_provider,
                artifacts=arts, aliases=aliases, ambiguous_aliases=ambiguous, fields=fields, dependencies=sorted(deps),
                reported_open_items=raw[:200], evidence=evidence, technical_coherence=technical_coherence(technical_parts),
                execution="prepared" if manifest["execution_volumes"] else "withheld", draft_available=bool(manifest["draft_volumes"]))


def _base(k):
    return (k or "").split(":")[0]


def isolation(run):
    """Explicit cross-company check of the judged draft (app.assurance_adapter.cross_company_check)."""
    from app.assurance_adapter import cross_company_check
    text = " ".join(t for v in _volumes(run["manifest"], run["package"]).values() for t, _ in v)
    with session_scope() as s:
        return cross_company_check(s, run["jid"], run["company_id"], run["manifest"], text, run["companies"], run["plan"].get("jv_partner"))


def main():
    corpus = os.path.join(OUT, "corpus")
    if ARGS.resume and os.path.exists(os.path.join(corpus, "index.json")):  # the corpus the workspace was built from
        index = json.load(open(os.path.join(corpus, "index.json")))
        if ARGS.case:
            index["cases"] = [c for c in index["cases"] if c["case_id"] in ARGS.case]
    else:
        index = laboratory.generate(corpus, ARGS.case)
    results = []
    for case in index["cases"]:
        cid = case["case_id"]
        dest = os.path.join(OUT, "cases", cid)
        try:
            run = (resume_case if ARGS.resume else run_case)(cid, os.path.join(corpus, cid), dest)
            expected = json.load(open(os.path.join(corpus, case["expected"])))  # read only now: the draft exists
            obs = observe(cid, run, expected)
            obs["isolation"] = isolation(run)
            ev = benchmark.evaluate(expected, obs)
            json.dump(obs, open(os.path.join(dest, "observation.json"), "w"), indent=2, default=str)
            json.dump(ev, open(os.path.join(dest, "oracle-result.json"), "w"), indent=2, default=str)
            results.append(dict(case_id=cid, passed=ev["passed"], isolation=obs["isolation"]["passed"], counts=ev["counts"],
                                failed=[f"{c['category']}:{c['key']}" for c in ev["checks"] if not c["passed"]],
                                pages=sum(v["pages"] for v in run["manifest"]["draft_volumes"]), folder=dest))
        except Exception as e:  # noqa: BLE001 - a scenario that breaks Studio is a result, not a crash of the runner
            import traceback
            os.makedirs(dest, exist_ok=True)
            open(os.path.join(dest, "error.txt"), "w").write(traceback.format_exc())
            results.append(dict(case_id=cid, passed=False, error=f"{type(e).__name__}: {e}"[:300], folder=dest))
    report = dict(schema="studio.lab-run.v1", mode=ARGS.mode, resumed=ARGS.resume, provider=settings.llm_provider, cases=results,
                  passed=sum(r.get("passed") is True for r in results), isolation_passed=sum(r.get("isolation") is True for r in results),
                  total=len(results), note="mocked: the AI steps are Studio's test doubles - a floor, not a product measure; live: the configured model.")
    json.dump(report, open(os.path.join(OUT, "lab-report-resumed.json" if ARGS.resume else "lab-report.json"), "w"), indent=2, default=str)
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=1))
    for r in results:
        print(r["case_id"], "PASS" if r.get("passed") else "FAIL", "isolation:" + str(r.get("isolation")), r.get("counts") or r.get("error"),
              (r.get("failed") or [])[:8])


if __name__ == "__main__":
    main()
