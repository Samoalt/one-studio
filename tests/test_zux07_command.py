"""UX07 — the Agent Command Centre over the real records (mock model, synthetic fixtures, no paid AI).

Journeys: a full Studio project from tender to working draft (agents, real timings, narrative, decisions, deliverables);
the Bomet defect (a bill of quantities alone never gives positive eligibility - Studio, Your Office and the examiner
agree); source recovery (the main tender added to the same project later: a new tender version, answers carried over,
the same bill never priced twice); provider credit exhaustion (no automatic retry, customer wording, completed batches
kept, recovery once the service is back without repeating finished work); instructions (only explicit supported
operations run, everything else is said plainly); approvals through the existing safeguards."""
import os

from tests.test_pipeline import FIX, client
from app.db import session_scope
from app.models import CompanyFact, Document, Job, Project, QsRun, Task, Tender
from app.worker import run_pending

BOQ_ONLY = ("BILLS OF QUANTITIES\nBILL NO. 1 PRELIMINARIES\n1.01 Allow for site establishment  Item 1\n\f"
            "BILLS OF QUANTITIES\nBILL NO. 2 SUBSTRUCTURE\n2.01 Excavate to reduced levels  m3 450\n2.02 Concrete class 25 in foundations  m3 120\n")


def _project(title, company, files, scope="qualify"):
    r = client.post("/api/v2/projects", data={"title": title, "new_company": company, "scope": scope}, files=files)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _settle(pid, n=10, until=None):
    v = None
    for _ in range(n):
        run_pending()
        v = client.get(f"/api/v2/projects/{pid}/command").json()
        if until and until(v):
            break
    return v


def test_command_centre_agents_narrative_decisions_and_deliverables_follow_the_real_records():
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        pid = _project("Command centre journey", "Command Centre Builders Ltd", [("tender_files", ("tender.txt", f.read(), "text/plain"))])
    first = client.get(f"/api/v2/projects/{pid}/command").json()
    names = [a["name"] for a in first["agents"]]
    assert names == ["Tender Intelligence", "Company Intelligence", "Commercial", "Market Rate", "Technical", "Examiner", "Compiler"]  # COM09.1
    tender = first["agents"][0]
    assert tender["state"] in ("queued", "processing") and tender["timing"]["queued_at"]          # a real task, a real time
    v = _settle(pid, until=lambda v: v["agents"][0]["state"] == "completed")
    assert v["agents"][0]["state"] == "completed" and v["agents"][0]["outcome"]
    assert any(e["title"].startswith("I'm reading your tender") for e in v["narrative"])          # backed by the step's own phases
    assert any(e["title"] == "I've read your tender" for e in v["narrative"])
    with session_scope() as s:
        t = s.query(Task).filter(Task.kind == "ingest_tender").order_by(Task.id.desc()).first()
        assert (t.payload or {}).get("_log") and (t.payload or {}).get("_attempts")[-1]["outcome"] == "completed"
    # the price is not part of 'qualify': the Commercial and Technical agents are not shown as pending work
    com = next(a for a in v["agents"] if a["key"] == "commercial")
    assert com["state"] == "not_applicable", com
    # a customer decision rises as an inline question and leaves the list once answered
    qs = [d for d in v["decisions"] if d["action"]["type"] in ("answer", "decision")]  # UX09: typed decisions
    assert qs and qs[0]["kind"] == "decision"
    ans = {str(d["action"]["question"]): (d["action"]["options"][0]["value"] if d["action"]["options"] and isinstance(d["action"]["options"][0], dict)
                                          else d["action"]["options"][0][0] if d["action"]["options"] else "No") for d in qs}
    # a legal declaration among them is refused without the customer's explicit confirmation (UX09), then recorded with it
    legal = [d for d in qs if d["action"].get("legal")]
    if legal:
        assert client.post(f"/api/v2/projects/{pid}/answers", json={"answers": ans}).status_code == 422
    assert client.post(f"/api/v2/projects/{pid}/answers", json={"answers": ans, "confirm": True}).status_code == 200
    v = _settle(pid, 14, until=lambda v: v["draft"]["state"] == "available")
    assert not [d for d in v["decisions"] if d["action"].get("question") in map(int, ans)]
    assert any(e["agent"] == "You" and e["title"].startswith("You answered") for e in v["narrative"])  # history preserved
    # outcome: a working draft - available, never presented as submission-ready
    assert v["draft"]["state"] == "available" and "not a submission-ready" in v["draft"]["note"]
    assert v["release"]["state"] == "blocked"
    comp = next(a for a in v["agents"] if a["key"] == "compiler")
    assert comp["state"] in ("completed", "needs_customer", "needs_review") and comp["metric"].endswith("pages")
    sub = next(d for d in v["deliverables"] if d["key"] == "submission")
    assert sub["preview"]["u"].startswith("/jobs/") and sub["status"] in ("review", "blocking", "outdated")
    assert client.get(sub["preview"]["u"]).status_code == 200                                     # the actual document
    exm = next(a for a in v["agents"] if a["key"] == "examiner")
    assert exm["metric"].endswith("blocking") and "certified" not in exm["outcome"].replace("not certified", "")
    # the Office shows the same records: the same draft revision
    sub_api = client.get(f"/api/v2/projects/{pid}/submission").json()
    assert sub_api["revision"] == sub["revision"]


def test_bill_of_quantities_alone_never_gives_positive_eligibility_and_the_main_tender_recovers_the_same_project():
    pid = _project("Market works - BoQ only", "Bill Only Builders Ltd", [("tender_files", ("boq.txt", BOQ_ONLY.encode(), "text/plain"))])
    v = _settle(pid, 10, until=lambda v: v["project"]["tender_status"] == "analysed" and v["project"]["job_id"])
    assert v["project"]["tender_status"] == "analysed"
    tender = v["agents"][0]
    assert "main tender instructions are missing" in tender["outcome"]
    assert any(e["title"] == "I need the main tender instructions" for e in v["narrative"])
    assert any(d["key"] == "main_tender" and d["action"] == {"type": "upload", "target": "main_tender"} for d in v["decisions"])
    for _ in range(8):
        run_pending()
        a = client.get(f"/api/v2/projects/{pid}/readiness").json()
        if a["state"] == "assessed" and not a.get("partial"):
            break
        if a.get("partial"):
            client.post(f"/api/v2/projects/{pid}/answers", json={"answers": {str(x["id"]): (x["options"][0]["value"] if x["options"] and isinstance(x["options"][0], dict) else "No") for x in a["decisions"]}})
    assert a["state"] == "assessed", a
    assert a["eligibility"]["met"] is False and a["eligibility"]["state"] == "needs_tender_info", a["eligibility"]     # never 'all met'
    jid = v["project"]["job_id"]
    from app import preparation
    rd = preparation.readiness(jid)
    assert rd["eligible"] is False and "Eligibility not assessed" in rd["blockers"][0]                                 # Your Office agrees
    # pricing that the bill allows is not blocked by the missing instructions: simulate a completed run of this bill
    with session_scope() as s:
        doc = s.query(Document).filter_by(owner_type="tender", owner_id=s.get(Project, pid).tender_id).first()
        s.add(QsRun(job_id=jid, rate_book_id=1, document_id=doc.id, status="completed", service_id="svc-synthetic", total=1000.0,
                    summary={"subtotal": 1000.0, "total": 1000.0, "by_status": {"matched": 3}, "reconciliation": {"complete": True, "findings": []}}))
    # the main tender is added to the same project: a new tender version; the bill is not priced twice
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        r = client.post(f"/api/v2/projects/{pid}/documents", data={"kind": "main_tender"}, files=[("files", ("tender.txt", f.read(), "text/plain"))])
    assert r.status_code == 200 and r.json()["routed"] == "tender_version", r.text
    r2 = client.post(f"/api/v2/projects/{pid}/documents", data={"kind": "blank_boq"}, files=[("files", ("boq.txt", BOQ_ONLY.encode(), "text/plain"))])
    assert r2.status_code == 409                                                                   # the same bill is never added twice
    v = _settle(pid, 12, until=lambda v: v["project"]["job_id"] and v["project"]["job_id"] != jid and v["project"]["tender_status"] == "analysed")
    new_jid = v["project"]["job_id"]
    assert new_jid and new_jid != jid
    with session_scope() as s:
        p = s.get(Project, pid)
        assert jid in (p.intake or {}).get("_previous_jobs", [])
        t = s.get(Tender, p.tender_id)
        assert t.version == 2 and t.office["previous_version"]
        runs = s.query(QsRun).filter_by(job_id=new_jid).all()
        assert len(runs) == 1 and runs[0].service_id == "svc-synthetic" and runs[0].previous_id   # carried over, not re-priced
        assert not s.query(Task).filter(Task.kind == "qs_price", Task.job_id == new_jid).count()
        assert s.get(Job, jid) is not None                                                        # the earlier workspace is kept
    for _ in range(10):
        run_pending()
        a = client.get(f"/api/v2/projects/{pid}/readiness").json()
        if a["state"] == "assessed" and not a.get("partial"):
            break
        if a.get("partial"):
            client.post(f"/api/v2/projects/{pid}/answers", json={"answers": {str(x["id"]): (x["options"][0]["value"] if x["options"] and isinstance(x["options"][0], dict) else "No") for x in a["decisions"]}})
    assert a["state"] == "assessed" and a["eligibility"]["state"] != "needs_tender_info" and a["requirements"] > 3, a


def test_provider_credit_exhaustion_is_not_retried_keeps_completed_batches_and_recovers_without_repeating_work(monkeypatch):
    from app import llm
    from app import extraction
    with open(os.path.join(FIX, "tender.txt"), "rb") as f, open(os.path.join(FIX, "company_profile.txt"), "rb") as g, open(os.path.join(FIX, "cr12.txt"), "rb") as h:
        pid = _project("Credit exhaustion", "Unfunded Builders Ltd", [("tender_files", ("tender.txt", f.read(), "text/plain")),
                                                                      ("company_files", ("profile.txt", g.read(), "text/plain")),
                                                                      ("company_files", ("cr12.txt", h.read(), "text/plain"))])
    real, calls = llm.call, {"n": 0}
    batches = []

    def fake_batches(pages):
        # one document per batch, so the first finishes before the service stops
        by = {}
        for p in pages:
            by.setdefault(p[0], []).append(p)
        out = list(by.values())
        batches.append(len(out))
        return out

    def exhausted(**kw):
        if kw.get("name") == "company_facts":
            calls["n"] += 1
            if calls["n"] >= 2:
                raise llm.ProviderUnavailable("funding", "Error code: 429 - insufficient_quota: You exceeded your current quota")
        return real(**kw)
    monkeypatch.setattr(extraction, "page_batches", fake_batches)
    monkeypatch.setattr(llm, "call", exhausted)
    for _ in range(4):
        run_pending()
        client.get(f"/api/v2/projects/{pid}/command")
    with session_scope() as s:
        cid = s.get(Project, pid).company_id
        t = [x for x in s.query(Task).filter(Task.kind == "ingest_company") if (x.payload or {}).get("company_id") == cid][-1]
        assert t.status == "failed" and t.attempts == 1                                         # never retried automatically
        assert t.error.startswith("[provider:funding]")
        docs = s.query(Document).filter_by(owner_type="company", owner_id=cid).all()
        kept = s.query(CompanyFact).filter_by(company_id=cid).count()
        assert sum(d.status == "facts_extracted" for d in docs) == 1 and kept > 0               # the finished batch is kept
        tid = t.id
    assert calls["n"] == 2
    v = client.get(f"/api/v2/projects/{pid}/command").json()
    ca = next(a for a in v["agents"] if a["key"] == "company")
    assert ca["state"] == "failed" and ca["provider"] and "temporarily unavailable" in ca["operation"] and "insufficient" not in str(v)
    assert "completed" not in ca["outcome"].lower()
    d = next(d for d in v["decisions"] if d["action"]["type"] == "retry")
    assert d["kind"] == "system" and d["action"]["task"] == tid and "restored" in d["action"]["label"]
    ops = client.get("/api/activity").json()
    op = next(o for o in ops["ops"] if o["id"] == tid) if isinstance(ops, dict) and "ops" in ops else None
    if op:
        assert op["error"] == "processing service unavailable"
    # the service is restored: recovery reads only the unfinished document (no paid repeat of the finished one)
    monkeypatch.setattr(llm, "call", lambda **kw: (calls.__setitem__("n", calls["n"] + 1) if kw.get("name") == "company_facts" else None) or real(**kw))
    assert client.post(f"/tasks/{tid}/retry", follow_redirects=False).status_code in (200, 303)
    before = calls["n"]
    run_pending()
    with session_scope() as s:
        t = s.get(Task, tid)
        assert t.status == "completed"
        assert [a["outcome"] for a in t.payload["_attempts"]] == ["provider_unavailable", "completed"]
        assert all(d.status == "facts_extracted" for d in s.query(Document).filter_by(owner_type="company", owner_id=cid))
    assert calls["n"] - before == 1                                                              # one document, one batch
    v = client.get(f"/api/v2/projects/{pid}/command").json()
    ca = next(a for a in v["agents"] if a["key"] == "company")
    assert ca["state"] != "failed"
    # UX09: the recovered evidence refreshes this workspace's snapshot - the company agent's next operation re-checks only
    # the unresolved company fields (the recovered ingestion's attempts are recorded on its task, asserted above)
    with session_scope() as s:
        jid = s.get(Project, pid).job_id
        assert s.query(Task).filter(Task.job_id == jid, Task.kind == "prepare_followup").count() >= 1


def test_instructions_act_only_when_explicit_and_supported():
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        pid = _project("Instruction handling", "Instruction Builders Ltd", [("tender_files", ("tender.txt", f.read(), "text/plain"))])
    r = client.post(f"/api/v2/projects/{pid}/message", data={"text": "Please make the methodology sound more confident"}).json()
    assert r["action"] is None and "don't act on free-text" in r["outcome"]
    r = client.post(f"/api/v2/projects/{pid}/message", data={"text": "pause"}).json()
    assert r["action"] == "pause"
    assert client.get(f"/api/v2/projects/{pid}").json()["status"] == "paused"
    r = client.post(f"/api/v2/projects/{pid}/message", data={"text": "Resume"}).json()
    assert r["action"] == "resume"
    v = client.get(f"/api/v2/projects/{pid}/command").json()
    you = [e for e in v["narrative"] if e["agent"] == "You" and e["title"] == "Your instruction"]
    assert len(you) == 3 and any("paused" in e["title"] for e in v["narrative"] if e["agent"] == "Studio")


def test_inline_approval_keeps_every_existing_safeguard():
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        pid = _project("Approval integrity", "Approval Builders Ltd", [("tender_files", ("tender.txt", f.read(), "text/plain"))], scope="complete")
    v = _settle(pid, 8, until=lambda v: v["project"]["job_id"])
    jid = v["project"]["job_id"]
    with session_scope() as s:
        doc = s.query(Document).filter_by(owner_type="tender", owner_id=s.get(Project, pid).tender_id).first()
        run = QsRun(job_id=jid, rate_book_id=1, document_id=doc.id, status="completed", service_id="svc-x", total=5.0,
                    summary={"subtotal": 5.0, "total": 5.0, "by_status": {"matched": 2, "none": 3},
                             "reconciliation": {"complete": False, "findings": [{"code": "unpriced_payable", "severity": "blocking"}]}})
        s.add(run)
        s.flush()
        rid = run.id
    r = client.post(f"/api/v2/projects/{pid}/approve/commercial", data={"run_id": rid})
    assert r.status_code == 409                                                                  # unpriced lines: the QS safeguard holds
    with session_scope() as s:
        assert s.get(QsRun, rid).approved_at is None
    r = client.post(f"/api/v2/projects/{pid}/approve/technical", data={"revision": 1, "note": ""})
    assert r.status_code == 409                                                                  # no proposal / no note: refused


def test_a_failed_technical_agent_is_never_restarted_in_a_loop(monkeypatch):
    """Defect found in the UX07 synthetic journey: with the QS engine unreachable, the Technical Agent's step failed and
    AutoCompile queued it again on every pass (thousands of failed tasks). A stopped step is now reported once, with its
    reason, and waits for the customer's (or the worker's bounded) retry."""
    from app import technical_studio as tstudio
    def unreachable(*a, **k):
        raise RuntimeError("The QS engine is not reachable: the saved proposal is kept; try again shortly")
    monkeypatch.setattr(tstudio, "propose_task", unreachable)
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        pid = _project("Technical loop", "Loop Builders Ltd", [("tender_files", ("tender.txt", f.read(), "text/plain"))], scope="complete")
    v = _settle(pid, 8, until=lambda v: v["project"]["job_id"])
    for _ in range(3):
        v = client.get(f"/api/v2/projects/{pid}/command").json()
        qs = [d for d in v["decisions"] if d["action"]["type"] in ("answer", "decision")]
        if qs:
            client.post(f"/api/v2/projects/{pid}/answers", json={"confirm": True, "answers": {str(d["action"]["question"]): (d["action"]["options"][0]["value"] if d["action"]["options"] and isinstance(d["action"]["options"][0], dict) else "No") for d in qs}})
        _settle(pid, 6)
    jid = v["project"]["job_id"]
    with session_scope() as s:
        n = s.query(Task).filter(Task.job_id == jid, Task.kind == "technical_propose").count()
    _settle(pid, 6)
    with session_scope() as s:
        assert s.query(Task).filter(Task.job_id == jid, Task.kind == "technical_propose").count() == n <= 1
    tech = next(a for a in client.get(f"/api/v2/projects/{pid}/command").json()["agents"] if a["key"] == "technical")
    assert tech["state"] == "failed" and tech["recover"]
