"""D1 (UX acceptance rework) and the pricing lifecycle: the agent panel reports Studio's real operations - stages from
the step's own progress, elapsed time and last sign of life from the backend, stalled / retrying / failed / completed
states with recovery and review actions - and no pricing run can stay 'processing' after its task stopped."""
from datetime import datetime, timedelta, timezone

from tests.test_pipeline import client
from app.db import session_scope
from app.models import Company, Job, Membership, QsRun, Task, Tender, User


def _job(name):
    with session_scope() as s:
        org = s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == "owner@test.example").one().org_id
        co = Company(org_id=org, name=name)
        t = Tender(org_id=org, title=f"{name} tender", reference="X-1", version=1, status="analysed")
        s.add_all([co, t])
        s.flush()
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=1.0, office={})
        s.add(j)
        s.flush()
        return org, j.id


def test_operations_report_real_states_stages_times_and_previous_results():
    from app import activity
    org, jid = _job("Agent Panel Builders Ltd")
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        old = QsRun(job_id=jid, rate_book_id=1, document_id=1, status="completed", summary={}, total=1000.0)
        cur = QsRun(job_id=jid, rate_book_id=1, document_id=1, status="running")
        s.add_all([old, cur])
        s.flush()
        s.add_all([Task(job_id=jid, kind="qs_price", status="running", payload={"run_id": cur.id}, attempts=1,
                        progress="QS engine: reading the bills, matching each line to the rate book and reconciling the totals",
                        started_at=now - timedelta(minutes=7), heartbeat_at=now - timedelta(seconds=15)),
                   Task(job_id=jid, kind="technical_propose", status="running", progress="Drafting methods", attempts=1,
                        started_at=now - timedelta(minutes=40), heartbeat_at=now - timedelta(minutes=9)),
                   Task(job_id=jid, kind="prepare_followup", status="pending", attempts=1, error="timeout\ntrace"),
                   Task(job_id=jid, kind="recompile", status="pending"),
                   Task(job_id=jid, kind="submission_compile", status="failed", attempts=2, error="disk full", payload={"revision_id": 1},
                        finished_at=now - timedelta(minutes=2)),
                   Task(job_id=jid, kind="ingest_tender", status="failed", error="old", payload={}),
                   Task(job_id=jid, kind="ingest_tender", status="completed", payload={}, started_at=now - timedelta(minutes=5),
                        finished_at=now - timedelta(minutes=4))])
    with session_scope() as s:
        ops = {o["kind"]: o for o in activity.operations(s, org, None, jid)}
    q = ops["qs_price"]
    assert q["state"] == "running" and q["started_at"] and q["last_activity_at"]
    assert [st for _, st in q["stages"]] == ["done", "done", "current", "todo", "todo"]          # from the step's own report
    assert "Previous pricing: run" in q["previous"] and "1,000.00" in q["previous"]
    assert ops["technical_propose"]["state"] == "stalled" and ops["technical_propose"]["recover"]
    assert ops["prepare_followup"]["state"] == "retrying" and "Attempt 1" in ops["prepare_followup"]["note"]
    assert ops["recompile"]["state"] == "queued"
    assert ops["submission_compile"]["state"] == "failed" and "not missing information from you" in ops["submission_compile"]["note"]
    assert ops["ingest_tender"]["state"] == "completed" and ops["ingest_tender"]["review"]          # the older failure is superseded
    r = client.get(f"/api/activity?job={jid}")
    assert r.status_code == 200 and "Studio is working on this tender" in r.json()["panel"] and "Previous pricing" in r.json()["panel"]
    assert r.json()["dock"] and r.json()["summary"]["active"] >= 4
    page = client.get(f"/jobs/{jid}/forms").text
    assert 'id="agent-panel"' in page and 'id="agent-dock"' in page and "Running for" in page   # first paint: never blank


def test_a_pricing_run_never_stays_processing_after_its_task_stopped_and_is_never_duplicated():
    from app import activity, qs
    org, jid = _job("Lifecycle Builders Ltd")
    with session_scope() as s:
        run = QsRun(job_id=jid, rate_book_id=1, document_id=1, status="running")
        s.add(run)
        s.flush()
        t = Task(job_id=jid, kind="qs_price", status="failed", attempts=3, payload={"run_id": run.id},
                 error="The QS engine is not reachable at http://qs-boq:8091 (ReadTimeout)\ntrace")
        lost = QsRun(job_id=jid, rate_book_id=1, document_id=1, status="pending")
        s.add_all([t, lost])
        s.flush()
        rid, tid, lid = run.id, t.id, lost.id
    with session_scope() as s:
        assert qs.reconcile_runs(s, jid) == 2
    with session_scope() as s:
        assert s.get(QsRun, rid).status == "failed" and "ReadTimeout" in s.get(QsRun, rid).error
        assert s.get(QsRun, lid).status == "failed" and "lost" in s.get(QsRun, lid).error
    with session_scope() as s:   # recovery: one retry, never two
        activity.retry(s, org, tid, "owner@test.example")
    with session_scope() as s:
        assert s.get(Task, tid).status == "pending" and s.get(QsRun, rid).status == "pending"
    try:
        qs.start_pricing(jid, 1, None, 1, "owner@test.example")
        raise AssertionError("a second pricing must not start while one is queued")
    except qs.AlreadyPricing:
        pass


def test_the_worker_reclaims_a_task_without_a_heartbeat_but_never_a_live_long_one():
    from app import worker
    _, jid = _job("Heartbeat Builders Ltd")
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        dead = Task(job_id=jid, kind="no_such_kind_dead", status="running", started_at=now - timedelta(minutes=10), heartbeat_at=now - timedelta(minutes=5))
        live = Task(job_id=jid, kind="no_such_kind_live", status="running", started_at=now - timedelta(minutes=90), heartbeat_at=now - timedelta(seconds=10))
        s.add_all([dead, live])
        s.flush()
        d, l_ = dead.id, live.id
    t = worker.claim_next()
    while t is not None and t.id != d:   # other tests' queued tasks may come first
        worker.run_task(t)
        t = worker.claim_next()
    with session_scope() as s:
        assert t is not None and t.id == d                          # reclaimed: its worker stopped responding
        assert s.get(Task, l_).status == "running"                  # 90 minutes, but alive: never reclaimed
        s.get(Task, d).status = "failed"
        s.get(Task, l_).status = "failed"


def test_ux05_finished_work_folds_to_a_strip_and_problems_stay_open():
    """UX05: nothing running -> a closed one-line strip with the review action; finished operations folded to one line
    each, older ones in the activity history; a stalled or failed operation keeps the panel open."""
    _, idle = _job("Folded Builders Ltd")
    now = datetime.now(timezone.utc)
    with session_scope() as s:
        for k, m in (("submission_compile", 4), ("recompile", 12), ("prepare_followup", 20), ("ingest_tender", 35)):
            s.add(Task(job_id=idle, kind=k, status="completed", payload={"revision_id": 1}, started_at=now - timedelta(minutes=m + 2),
                       finished_at=now - timedelta(minutes=m)))
    panel = client.get(f"/api/activity?job={idle}").json()["panel"]
    head = panel.split(">", 1)[0]
    assert 'data-default="closed"' in head and " open " not in head + " "
    assert "Nothing running" in panel and panel.count("agent-done-row") == 4 and "Activity history" in panel and "2 earlier operations" in panel
    with session_scope() as s:
        s.add(Task(job_id=idle, kind="technical_propose", status="failed", attempts=2, error="boom", finished_at=now))
    panel = client.get(f"/api/activity?job={idle}").json()["panel"]
    assert 'data-default="open"' in panel.split(">", 1)[0] and "needs attention" in panel and "Try again" in panel
