"""ONE STUDIO build 4: Technical Proposal Studio, end to end with the real QS engine and the (mock) Technical Agent.

Two materially different projects:
  1. Kajiado-type building works: the real Kajiado BoQ sample priced with the sample rate library, the Kajiado tender
     text, the Acme company (personnel, equipment with evidence) — work packages, programme, documents, approval,
     staleness, edits kept, export, organisation isolation.
  2. A rural road: a generated road bill (site clearance, earthworks, pavement, drainage, road furniture) priced with a
     road rate library, an 18-month contract period and road-specific technical clauses (traffic management, asphalt QC).
"""
import io
import json
import os
import zipfile
from datetime import datetime, timezone

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app import auth, qs
from app import technical as eng
from app import technical_studio as ts
from app.db import session_scope
from app.documents import store_upload
from app.main import app
from app.models import Company, Document, Job, QsRun, RateBook, Task, TechnicalRevision, Tender, TenderFact
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import DOCS, KAJIADO, _onboard, _tender_job

ROOT = os.path.dirname(os.path.dirname(__file__))
FX = os.path.join(ROOT, "services", "qs-boq", "tests", "fixtures")


@pytest.fixture(scope="module")
def engine_url(qs_engine):
    return qs_engine["url"]


def _rate_book(name, filename, data) -> int:
    r = client.post("/rate-books", data={"name": name}, files={"file": (filename, data)}, follow_redirects=False)
    assert r.status_code == 303, r.text
    with session_scope() as s:
        return s.query(RateBook).order_by(RateBook.id.desc()).first().id


def _price(jid, tid, rb_id, filename, pdf) -> QsRun:
    doc_id = store_upload("tender", tid, filename, pdf)
    client.post(f"/jobs/{jid}/qs/price", data={"rate_book_id": rb_id, "region": "", "document_id": doc_id})
    run_pending()
    with session_scope() as s:
        run = qs.latest_run(s, jid)
        assert run.status == "completed", run.error
        return run.id


def _approve_qs(jid):
    with session_scope() as s:
        run = qs.latest_run(s, jid, completed=True)
        run.approved_at, run.approved_by = datetime.now(timezone.utc), "owner@test.example"


def _state(jid):
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
    return ts.state(jid, org), org


def test_engine_scheduling_contract():
    ctx = {"boq": [{"id": "1", "bill": "B1", "element": "E1", "qty": 100, "unit": "M3", "amount": 1000},
                   {"id": "2", "bill": "B1", "element": "E2", "qty": 60, "unit": "M", "amount": 600},
                   {"id": "3", "bill": "B1", "element": "E2", "qty": 6, "unit": "NO", "amount": 60},
                   {"id": "4", "bill": "B1", "element": "E2", "qty": None, "unit": "%", "amount": None, "kind": "percent"}],
           "approved_qs": True, "resources": [{"id": "entity:1", "name": "Excavator", "capacity": 1}],
           "requirements": [{"id": "r", "text": "work programme"}], "required_documents": [], "completion_period": "2 weeks"}
    m = eng.seed(ctx)
    assert [a["boq_ids"] for a in m["activities"]] == [["1"], ["2", "3"]]  # grouped by element; the percentage line is not work
    assert m["deadline_workdays"] is None  # the contractor's own planning target, optional
    a, b = m["activities"]
    a.update(methodology="Excavate", productivity=25, allocations=[{"resource_id": "entity:1", "quantity": 1}], requirement_ids=["r"])
    b.update(methodology="Lay pipes", duration_days=3, predecessors=[{"id": a["id"], "type": "SS", "lag": 2}],
             allocations=[{"resource_id": "entity:1", "quantity": 1}])
    m.update(start_date="2026-11-30", calendar_confirmed=True)
    r = eng.examine(m, ctx)
    assert r["contract"]["workdays"] == 12  # two weeks of six working days, from the tender
    assert r["working_days"] == 5 and "resource_conflict" in {f["code"] for f in r["findings"]}  # SS+2 overlaps the excavator
    b["predecessors"] = [{"id": a["id"], "type": "FS", "lag": 0}]
    r = eng.examine(m, ctx)
    assert r["working_days"] == 7 and all(x["critical"] for x in r["schedule"]) and eng.approvable(r)
    assert r["schedule"][1]["finish"] == "2026-12-07"  # Monday-to-Saturday: Sunday 6 Dec is not worked
    assert sum(float(v) for v in r["phased_cost"].values()) == 1660
    b["predecessors"] = [{"id": a["id"]}]
    a["predecessors"] = [{"id": b["id"]}]
    with pytest.raises(ValueError, match="Circular"):
        eng.examine(m, ctx)
    assert eng.period_workdays("18 months", 6) == 468 and eng.period_workdays("52 weeks", 5) == 260
    assert [eng.nature_of({"element": e, "kind": "prelim"}) for e in ("VALUE ADDED TAX (V.A.T.)", "PERFORMANCE BOND", "SETTING OUT",
                                                                       "PROJECT SUPERVISION", "TRAINING LEVY")] == \
        ["commercial", "milestone", "mobilisation", "continuous", "commercial"]
    # exact on the calendar once commencement is known: 18 months from 11 Jan 2027, Monday to Saturday, two holidays
    n, how = eng.contract_workdays("18 Months", "2027-01-11", [0, 1, 2, 3, 4, 5], ["2027-05-01", "2027-06-01"])
    assert n == 467 and "2028-07-11" in how
    # the contract binds independently of the planning target
    ctx2 = dict(ctx, completion_period="1 week")
    a["predecessors"] = []
    m.update(deadline_workdays=20)
    codes = {f["code"] for f in eng.examine(m, ctx2)["findings"]}
    assert {"contract_period", "planning_target"} <= codes
    # preliminaries are one time-related package spanning the works, not steps in it
    pre = eng.packages([{"id": "p1", "bill": "BILL NO. 1", "element": "CONTRACT PARTICULARS", "kind": "prelim"},
                        {"id": "p2", "bill": "BILL NO. 1", "element": "VALUE ADDED TAX (V.A.T.)"},
                        {"id": "p3", "bill": "BILL NO. 1", "element": "SITE OFFICE", "kind": "prelim"},
                        {"id": "w1", "bill": "BILL NO. 4", "element": "ELEMENT NO 1 - SUBSTRUCTURES", "qty": 10, "unit": "M3"}])
    assert [(p["nature"], p["boq_ids"]) for p in pre] == [("commercial", ["p1", "p2"]), ("continuous", ["p3"]), ("works", ["w1"])]
    # the bill changes: lines join their package, removed lines leave, edits stay
    m2 = eng.seed(ctx)
    m2["activities"][1]["edited"], m2["activities"][1]["methodology"] = True, "ours"
    ctx3 = dict(ctx, boq=[b for b in ctx["boq"] if b["id"] != "3"] + [{"id": "5", "bill": "B1", "element": "E2", "qty": 2, "unit": "NO", "amount": 20},
                                                                       {"id": "6", "bill": "B2", "element": "E9", "qty": 1, "unit": "NO", "amount": 5}])
    m3, ch = eng.reconcile(m2, ctx3)
    assert ch == {"added": 2, "removed": 1} and m3["activities"][1]["boq_ids"] == ["2", "5"] and m3["activities"][1]["methodology"] == "ours"
    assert m3["activities"][2]["boq_ids"] == ["6"]


def test_kajiado_building_proposal(engine_url):
    cid = _onboard(list(DOCS.items()))
    jid = _tender_job(cid)
    with session_scope() as s:
        job = s.get(Job, jid)
        tid = job.tender_id
        s.add(TenderFact(tender_id=tid, key="max_completion_period", value="52 weeks", page=3))
    # before pricing: the page explains what is needed
    page = client.get(f"/jobs/{jid}/technical").text
    assert "No bill of quantities read from the tender yet" in page  # this tender's documents hold no bill
    assert "err=" in client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""}, follow_redirects=False).headers["location"]
    rb = _rate_book("Sample rate library", "SAMPLE_rate_library.xlsx", open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read())
    _price(jid, tid, rb, "kajiado_boq_sample.pdf", open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read())
    st, org = _state(jid)
    lines = len([b for b in st["context"]["boq"] if b.get("kind") != "percent"])
    assert 0 < len(st["model"]["activities"]) < lines  # work packages, not one activity per line
    assert st["result"]["contract"]["workdays"] == 312  # 52 weeks x 6 days
    people = {r["name"]: r for r in st["context"]["resources"] if r["kind"] == "person"}
    assert people["Peter Otieno"]["selected"] == "chosen as project manager"  # the Prepare selection, bound canonically
    exc = next(r for r in st["context"]["resources"] if r["name"] == "Excavator CAT 320")
    assert exc["claimed"] == 1 and exc["evidenced"] == 1 and exc["capacity"] == 1  # logbook evidence
    reqs = st["context"]["requirements"]
    assert any(r["label"] == "Personnel 1" for r in reqs) and any("methodology" in r["documents"] for r in reqs)

    # the Technical Agent drafts (budgeted model calls through the worker)
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    assert "Technical Agent" in client.get(f"/jobs/{jid}/technical").text
    run_pending()
    st, _ = _state(jid)
    r = st["result"]
    assert st["revision"] == 1 and r["working_days"] and r["coverage"]["mapped"] == r["coverage"]["total"] == lines
    assert all(a["source"] == "ai" and a["methodology"].startswith("MOCK") for a in st["model"]["activities"] if not a.get("spans"))
    assert all(not x["resource_id"].startswith("entity:") or x["resource_id"] not in
               {r["id"] for r in st["context"]["resources"] if r["kind"] == "person"}
               for a in st["model"]["activities"] for x in a.get("allocations") or [])  # people: the project, not a package
    hire = {p["id"]: p for p in st["model"]["proposed_resources"]}
    assert hire["proposed:hire-excavator"]["quantity"] == 2 and "3, 1 evidenced" in hire["proposed:hire-excavator"]["basis"]
    assert any(f["code"] == "commitment" and "Excavator (hire)" in f["message"] for f in r["findings"])
    natures = {a.get("nature") for a in st["model"]["activities"]}
    assert "works" in natures and natures & {"continuous", "commercial", "milestone"}
    assert st["model"]["agent_coverage"]["packages_complete"] == st["model"]["agent_coverage"]["packages_needing_method"]
    cov = st["model"]["agent_coverage"]
    assert cov["lines_sent"] == sum(len(a["boq_ids"]) for a in st["model"]["activities"] if not a.get("spans"))  # nothing silently dropped
    sched = {x["id"]: x for x in r["schedule"]}
    assert all(x["duration_basis"] for x in r["schedule"])
    assert {"methodology", "safety", "quality", "organisation"} <= set(st["model"]["documents"])
    codes = {f["code"] for f in r["findings"]}
    assert "assumption" in codes and "qs_approval" in codes  # agent assumptions to authorise; bill not approved yet
    with session_scope() as s:
        from app.models import Usage
        assert s.query(Usage).filter(Usage.prompt_name.in_(["technical_packages", "technical_document"])).count() >= 2

    # a person's edit is theirs: the agent will not redraft it
    first = st["model"]["activities"][0]["id"]
    r = client.post(f"/jobs/{jid}/technical/save", data={"revision": "1", "tab": "packages", f"d_{first}": "15",
                                                         f"m_{first}": "Our own method: excavate in bays, test each layer."},
                    follow_redirects=False)
    assert "msg=Saved" in r.headers["location"]
    stale_save = client.post(f"/jobs/{jid}/technical/save", data={"revision": "1", "tab": "packages", f"d_{first}": "9"}, follow_redirects=False)
    assert "changed+since" in stale_save.headers["location"] or "changed%20since" in stale_save.headers["location"]
    bad = client.post(f"/jobs/{jid}/technical/save", data={"revision": "2", f"pred_{first}": "WP999"}, follow_redirects=False)
    assert "err=" in bad.headers["location"]
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": "2"})
    run_pending()
    st, _ = _state(jid)
    a0 = st["model"]["activities"][0]
    assert st["revision"] == 3 and a0["duration_days"] == 15 and a0["methodology"].startswith("Our own method") and a0["source"] == "person"

    # approval: owner, with a note, authorises the assumptions; it goes stale when the bill changes
    _approve_qs(jid)
    st, _ = _state(jid)
    assert st["stale"]  # the bill's approval is part of what the proposal rests on
    client.post(f"/jobs/{jid}/technical/save", data={"revision": "3", "tab": "settings", "start_date": "2027-01-11"})
    st, _ = _state(jid)
    blocking = [f for f in st["result"]["findings"] if f["severity"] == "blocking"]
    assert not blocking, blocking
    assert "err=" in client.post(f"/jobs/{jid}/technical/approve", data={"revision": "4", "note": ""}, follow_redirects=False).headers["location"]
    r = client.post(f"/jobs/{jid}/technical/approve", data={"revision": "4", "note": "Reviewed programme and method statements"},
                    follow_redirects=False)
    assert "Approved" in r.headers["location"], r.headers["location"]
    st, _ = _state(jid)
    assert st["approval"] == "approved" and st["authorised"] and st["result"]["schedule"][0]["start"] == "2027-01-11"
    with session_scope() as s:
        assert s.query(TechnicalRevision).filter_by(job_id=jid, state="approved").count() == 1

    # approval of the proposal is not the same as the tender's technical requirements being complete
    from app import evidence_intel as ei
    t8 = next(x for x in ei.assess(jid, org)["rows"] if x["label"] == "Technical 8")
    gaps = [f for f in st["result"]["findings"] if f["code"] in ("requirement_gap", "document_gap")]
    assert "revision 5 approved" in t8["note"] and t8["technical_complete"] == (not gaps)

    # the proposal document and the pack
    doc = client.get(f"/jobs/{jid}/technical/proposal").text
    assert "TECHNICAL PROPOSAL" in doc and "DRAFT" not in doc and "Work programme" in doc and "Requirement cross-reference" in doc
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/jobs/{jid}/technical/export").content))
    assert {"technical-proposal.html", "programme.csv", "work-packages.csv", "phased-cost.csv", "source-register.json"} <= set(z.namelist())

    # the bill is re-priced: the approval no longer applies
    with session_scope() as s:
        run = qs.latest_run(s, jid, completed=True)
        s.add(QsRun(job_id=jid, rate_book_id=run.rate_book_id, document_id=run.document_id, service_id=run.service_id,
                    summary=run.summary, total=(run.total or 0) + 1000, status="completed", action="reprice"))
    st, _ = _state(jid)
    assert st["approval"] == "stale" and "DRAFT" in client.get(f"/jobs/{jid}/technical/proposal").text

    # another organisation sees none of it
    if not auth.authenticate("tech@other.example", "technical-long-password"):
        auth.create_owner("tech@other.example", "technical-long-password", "T", "Org Technical")
    o = TestClient(app)
    o.post("/login", data={"email": "tech@other.example", "password": "technical-long-password"})
    for path in (f"/jobs/{jid}/technical", f"/jobs/{jid}/technical/export", f"/api/jobs/{jid}/technical", f"/jobs/{jid}/technical/proposal"):
        assert o.get(path).status_code == 404
    assert o.post(f"/jobs/{jid}/technical/generate", data={"revision": ""}).status_code == 404


ROAD_BILL = [
    ("ELEMENT 1: SITE CLEARANCE AND TOPSOIL", [("A", "Clear site of bush and grass including grubbing of roots", 24000, "SM"),
                                              ("B", "Remove topsoil average 150mm thick and stockpile", 3600, "CM")]),
    ("ELEMENT 2: EARTHWORKS", [("C", "Excavation in soft material to spoil", 5200, "CM"),
                               ("D", "Fill from borrow pits compacted to 95% MDD in layers", 4100, "CM")]),
    ("ELEMENT 3: PAVEMENT LAYERS", [("E", "Natural gravel sub-base 150mm thick compacted to 95% MDD", 21000, "SM"),
                                    ("F", "Crushed stone base 150mm thick compacted to 98% MDD", 20500, "SM"),
                                    ("G", "Asphalt concrete wearing course 50mm thick", 20000, "SM")]),
    ("ELEMENT 4: DRAINAGE", [("H", "600mm diameter concrete pipe culvert including bedding", 180, "LM"),
                             ("J", "Stone pitched side drains", 6000, "LM")]),
    ("ELEMENT 5: ROAD FURNITURE", [("K", "Road signs complete with posts", 40, "No"), ("L", "Road marking paint 100mm wide", 8000, "LM")]),
]
ROAD_RATES = ("Code,Section,Description,Unit,Rate\nR1,Roads,Clear site of bush and grass including grubbing,SM,25\n"
              "R2,Roads,Remove topsoil and stockpile,CM,180\nR3,Roads,Excavation in soft material to spoil,CM,350\n"
              "R4,Roads,Fill from borrow pits compacted in layers,CM,650\nR5,Roads,Natural gravel sub-base 150mm thick,SM,520\n"
              "R6,Roads,Crushed stone base 150mm thick,SM,950\nR7,Roads,Asphalt concrete wearing course 50mm thick,SM,1850\n"
              "R8,Roads,600mm diameter concrete pipe culvert,LM,14500\nR9,Roads,Stone pitched side drains,LM,1600\n"
              "R10,Roads,Road signs complete with posts,No,18000\nR11,Roads,Road marking paint 100mm wide,LM,120\n")


def _road_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for x, h in ((40, "ITEM"), (120, "DESCRIPTION"), (380, "QTY"), (420, "UNIT"), (465, "RATE"), (520, "AMOUNT")):
        page.insert_text((x, 48), h, fontsize=9, fontname="helv")
    y = 78
    for element, items in ROAD_BILL:
        page.insert_text((80, y), element, fontsize=9, fontname="hebo")
        y += 20
        for ref, text, qty, unit in items:
            page.insert_text((45, y), ref, fontsize=9, fontname="helv")
            page.insert_text((80, y), text[:52], fontsize=9, fontname="helv")
            page.insert_text((380, y), str(qty), fontsize=9, fontname="helv")
            page.insert_text((420, y), unit, fontsize=9, fontname="helv")
            y += 18
        y += 8
    page.insert_text((80, y + 10), "Carried to collection", fontsize=9, fontname="helv")
    return doc.tobytes()


def test_rural_road_proposal(engine_url, capsys):
    cid = _onboard([("profile.txt", "legal_name: Barabara Works Limited\nPERSON: Grace Achieng | role=Resident Engineer | "
                                    "qualification=BSc Civil Engineering | years_experience=12\nEQUIPMENT: Motor Grader | quantity=2\n"
                                    "EQUIPMENT: Vibratory Roller 12 ton | quantity=1")])
    with session_scope() as s:
        c = s.get(Company, cid)
        t = Tender(org_id=c.org_id, title="Upgrading of Kamuthi–Ndalani rural road to bitumen standard (test)")
        s.add(t)
        s.flush()
        tid = t.id
        s.add(Document(owner_type="tender", owner_id=tid, filename="road tender.pdf", path="/dev/null", sha256="r" * 64, status="extracted",
                       pages=["SECTION VII TECHNICAL REQUIREMENTS. The bidder shall submit a detailed work programme in the form of a "
                              "bar chart showing the critical path. The bidder shall provide a traffic management plan and a health and "
                              "safety plan for works on a live road. The bidder must submit a quality control plan including inspection "
                              "and testing of asphalt and compaction. An environmental and social management plan (ESMP) shall be "
                              "submitted in line with NEMA requirements."], page_count=1))
        s.add(TenderFact(tender_id=tid, key="closing_date", value="15/12/2026", page=1))
        s.add(Document(owner_type="tender", owner_id=tid, filename="special conditions.pdf", path="/dev/null", sha256="s" * 64,
                       status="extracted", page_count=1,
                       pages=["SECTION VIII SPECIAL CONDITIONS OF CONTRACT. Time for Completion 1.1. 18 Months. Defects Liability Period 12 Months."]))
        job = Job(company_id=cid, tender_id=tid, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(job)
        s.flush()
        jid = job.id
    rb = _rate_book("Road rates", "road_rates.csv", ROAD_RATES.encode())
    _price(jid, tid, rb, "road_bill.pdf", _road_pdf())
    _approve_qs(jid)
    st, org = _state(jid)
    titles = [a["title"] for a in st["model"]["activities"]]
    assert len(titles) == 5 and any("PAVEMENT" in x for x in titles) and any("DRAINAGE" in x for x in titles), titles
    assert st["result"]["contract"]["workdays"] == 468  # 18 months, six-day week (exact once commencement is set)
    assert {"programme", "safety", "quality", "environment"} <= set(st["context"]["required_documents"])
    assert st["context"]["completion_period"] == "18 Months" and st["context"]["completion_source"] == "special conditions.pdf p1"
    assert any("traffic management" in r["text"].lower() for r in st["context"]["requirements"])
    grader = next(r for r in st["context"]["resources"] if r["name"] == "Motor Grader")
    assert grader["claimed"] == 2 and grader["evidenced"] == 0 and grader["capacity"] is None  # claimed, no logbook
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    st, _ = _state(jid)
    r = st["result"]
    assert r["working_days"] and r["coverage"]["mapped"] == r["coverage"]["total"] == 11
    assert float(r["mapped_cost"]) > 0 and r["phased_cost"]
    assert any(f["code"] == "capacity" and "Motor Grader" in f["message"] and "claimed" in f["message"] for f in r["findings"])
    assert "environment" in st["model"]["documents"] and r["requirements"]["addressed"] >= 1
    with session_scope() as s:
        assert s.query(Task).filter_by(job_id=jid, kind="technical_propose", status="completed").count() == 1

    # the acceptance command used on the production machine (here without --generate: the report on the saved revision)
    from app import acceptance
    assert acceptance.technical(jid, False, None) == 0
    out = capsys.readouterr().out
    assert "programme:" in out and "--- work packages ---" in out and "proposal pack written" in out and "Motor Grader" in out


def test_concurrent_overload_becomes_a_hire_commitment():
    """Two packages need the one evidenced tipper at once: not a blocking dead end — the additional unit is proposed as a
    hire commitment (supplementing the original), the overload clears, and it is listed to authorise."""
    from app import technical as eng
    ctx = dict(boq=[dict(id="a", bill="B1", element="E1", description="Excavate", amount="100"),
                    dict(id="b", bill="B1", element="E2", description="Fill", amount="100")],
               resources=[dict(id="entity:9", name="Tipper", kind="equipment", capacity=1)], requirements=[])
    model = eng.seed(ctx)
    for a in model["activities"]:
        a.update(duration_days=5, methodology="By hand.", allocations=[dict(resource_id="entity:9", quantity=1)], predecessors=[])
    r = eng.examine(model, ctx)
    assert r["overloads"]["entity:9"]["peak"] == 2 and any(f["code"] == "resource_conflict" for f in r["findings"])
    model["proposed_resources"] = [dict(id="proposed:extra-tipper", name="Tipper — 1 additional (hire)", quantity=1, supplements="entity:9",
                                        basis="hire 1 more")]
    r = eng.examine(model, ctx)
    assert not r["overloads"] and eng.approvable(r)
    assert not any(f["code"] == "resource_conflict" for f in r["findings"])


def test_tender_hire_and_programme_peak_do_not_double_count():
    """The tender requires 5 tippers (1 evidenced: hire 4, supplementing the one on record); the programme needs 6 at once:
    only 1 more is proposed on top, not 5."""
    from app import technical as eng
    ctx = dict(boq=[dict(id=str(i), bill="B1", element=f"E{i}", description="Excavate", amount="100") for i in range(6)],
               resources=[dict(id="entity:9", name="Tipper", kind="equipment", capacity=1)], requirements=[])
    model = eng.seed(ctx)
    for a in model["activities"]:
        a.update(duration_days=5, methodology="By hand.", allocations=[dict(resource_id="entity:9", quantity=1)], predecessors=[])
    model["proposed_resources"] = [dict(id="proposed:hire-tipper", name="Tipper (hire)", quantity=4, supplements="entity:9")]
    o = eng.examine(model, ctx)["overloads"]["entity:9"]
    assert o["peak"] == 6 and o["capacity"] == 5


def test_fast_track_meets_the_time_for_completion():
    """A serial chain of 3 x 40 days against 90 available: the engine overlaps critical finish-to-start links until it fits,
    records each overlap, and lists it to authorise; an edited link is never touched."""
    from app import technical as eng
    ctx = dict(boq=[dict(id=str(i), bill="B1", element=f"E{i}", description="Work", amount="100") for i in range(3)],
               resources=[], requirements=[])
    model = eng.seed(ctx)
    acts = model["activities"]
    for i, a in enumerate(acts):
        a.update(duration_days=40, methodology="Work.", predecessors=[dict(id=acts[i - 1]["id"], type="FS", lag=0)] if i else [])
    assert eng.examine(model, ctx)["working_days"] == 120
    notes = eng.fast_track(model, ctx, 90)
    r = eng.examine(model, ctx)
    assert r["working_days"] <= 90 and notes and eng.approvable(r)
    assert any(f["code"] == "fast_track" and f["severity"] == "authorise" for f in r["findings"])
    # an edited package keeps its logic: no overlap possible, the overrun stays blocking
    m2 = eng.seed(ctx)
    for i, a in enumerate(m2["activities"]):
        a.update(duration_days=40, methodology="Work.", edited=True,
                 predecessors=[dict(id=m2["activities"][i - 1]["id"], type="FS", lag=0)] if i else [])
    ctx["completion_period"] = "15 weeks"  # 90 working days on a six-day week
    assert not eng.fast_track(m2, ctx, 90) and not eng.approvable(eng.examine(m2, ctx))


def test_fast_track_respects_hard_dependencies():
    """Testing and commissioning, inspections and curing are protected: the engine overlaps only soft and conditional
    links, and says which class each overlap is."""
    from app import technical as eng
    ctx = dict(boq=[dict(id="0", bill="B1", element="Internal finishes", description="Work", amount="100"),
                    dict(id="1", bill="B1", element="Testing and commissioning", description="Work", amount="100")],
               resources=[], requirements=[])
    m = eng.seed(ctx)
    a, b = m["activities"]
    a.update(duration_days=40, methodology="x", predecessors=[])
    b.update(duration_days=40, methodology="x", predecessors=[dict(id=a["id"], type="FS", lag=0)])
    assert eng.link_class(a, b, b["predecessors"][0]) == "hard" and not eng.fast_track(m, ctx, 60)
    assert eng.link_class(dict(title="Walling", bill="B4"), dict(title="Internal plumbing", bill="B4"), {}) == "conditional"
    assert eng.link_class(dict(title="Walling", bill="B4"), dict(title="Doors", bill="B4"), {}) == "soft"
