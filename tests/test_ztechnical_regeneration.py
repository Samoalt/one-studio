"""2.0 (verification of 15ff299): regenerating the technical documents rebuilt the work packages and discarded the
corrected programme (30 days with backfilling after concrete -> 23 days without it). Documents and programme are now
regenerated separately: a document regeneration carries the canonical activities, quantities, durations and dependencies
unchanged; a deliberate programme recalculation passes the coherence checks before any document is written from it.
Real QS engine, mock Technical Agent - no paid call."""
import json
import os

from app import technical as eng
from app import technical_studio as ts
from app.db import session_scope
from app.models import Company, Job, TechnicalRevision
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import DOCS, _onboard, _tender_job
from tests.test_vault_technical import FX, _price, _rate_book, engine_url  # noqa: F401


def _shape(a):
    return [(x["id"], x.get("duration_days"), sorted(x.get("boq_ids") or []),
             sorted((p["id"], p.get("type"), p.get("lag")) for p in x.get("predecessors") or [])) for x in a]


def test_document_regeneration_never_discards_a_corrected_dependency_or_activity(engine_url):
    cid = _onboard(list(DOCS.items()))
    jid = _tender_job(cid)
    with session_scope() as s:
        tid, org = s.get(Job, jid).tender_id, s.get(Company, cid).org_id
    rb = _rate_book("Lab rates", "rates.csv", open(os.path.join(FX, "lab_construction_rates.csv"), "rb").read())
    _price(jid, tid, rb, "tender.pdf", open(os.path.join(FX, "lab_construction_tender.pdf"), "rb").read())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    st = ts.state(jid, org)
    assert st["revision"] == 1
    # the canonical programme as a consistency revision makes it: stated line outputs, backfilling after the concrete
    model = json.loads(json.dumps(st["model"]))
    works = [a for a in model["activities"] if not a.get("spans")]
    earth = next(a for a in works if "EARTHWORKS" in (a.get("element") or a["title"]).upper())
    conc = next(a for a in works if "CONCRETE" in (a.get("element") or a["title"]).upper())
    earth.update(source="ai", duration_days=10, methodology="Oversite, then trenches, then backfilling after concrete works.",
                 basis="Oversite: 400 m2 at 80 m2/day (1 gang); Trenches: 100 m3 at 15 m3/day (1 gang); Backfill: 40 m3 at 10 m3/day.")
    conc.update(source="ai", duration_days=8, predecessors=[dict(id=earth["id"], type="FS", lag=0)],
                basis="Blinding: 120 m2 at 40 m2/day; Strip foundation: 25 m3 at 5 m3/day; Reinforcement: 1,800 kg at 300 kg/day.")
    notes = eng.cohere(model, st["context"])
    assert {n["code"] for n in notes} >= {"sequence_split", "duration_compression"}
    ts.save(jid, org, model, "Technical consistency check", 1, origin="consistency")
    canonical = _shape(ts.state(jid, org)["model"]["activities"])
    split = next(x for x in canonical if x[0].startswith(earth["id"] + "-"))
    assert split[3] == [(conc["id"], "FS", 0)]                                      # backfilling after the concrete

    # 1. rewrite the documents (the default): the programme is carried unchanged, the documents are written against it
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": "2"})
    run_pending()
    st = ts.state(jid, org)
    assert st["revision"] == 3 and _shape(st["model"]["activities"]) == canonical
    assert set(st["model"]["documents_basis"].values()) == {eng.programme_digest(st["model"])}
    assert not [f for f in st["result"]["findings"] if f["code"] == "document_stale"]
    assert any(f["code"] == "curing_unstated" for f in st["result"]["findings"])      # still an explicit review item
    with session_scope() as s:
        assert s.query(TechnicalRevision).filter_by(job_id=jid, revision=3).one().origin == "agent-documents"

    # 2. a deliberate recalculation: re-planned, then made coherent before any document is written from it
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": "3", "mode": "programme"})
    run_pending()
    st = ts.state(jid, org)
    assert st["revision"] == 4
    m = json.loads(json.dumps(st["model"]))
    assert eng.cohere(m, st["context"]) == [] and _shape(m["activities"]) == _shape(st["model"]["activities"])
    assert set(st["model"]["documents_basis"].values()) == {eng.programme_digest(st["model"])}


def test_a_programme_change_during_document_regeneration_is_refused(engine_url, monkeypatch):
    """The guard itself: if anything in a documents-only regeneration touched the programme, nothing is saved."""
    calls = []
    real = eng.programme_digest

    def drifting(model):
        calls.append(1)
        return real(model) + str(len(calls))  # every reading differs: as if something moved the programme (retries included)
    cid = _onboard(list(DOCS.items()))
    jid = _tender_job(cid)
    with session_scope() as s:
        tid, org = s.get(Job, jid).tender_id, s.get(Company, cid).org_id
    rb = _rate_book("Lab rates 2", "rates.csv", open(os.path.join(FX, "lab_construction_rates.csv"), "rb").read())
    _price(jid, tid, rb, "tender.pdf", open(os.path.join(FX, "lab_construction_tender.pdf"), "rb").read())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    monkeypatch.setattr(eng, "programme_digest", drifting)
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": "1"})
    run_pending()
    monkeypatch.setattr(eng, "programme_digest", real)
    assert ts.state(jid, org)["revision"] == 1                                        # the canonical revision stands
