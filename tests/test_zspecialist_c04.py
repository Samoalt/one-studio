"""Specialist C04: technical scope from the tender's own bill - applicability, specialist trades, long-lead items,
resource register and the programme chart. Nyamache's bill (13 real pages) must read as a hospital, not a generic
building; a supply tender must not be given a construction programme."""
import os
import sys

import pymupdf as fitz
import pytest

from app import technical_scope as tsc
from tests.test_zspecialist_m1 import _road_job, engine_url  # noqa: F401
from tests.test_vault_technical import _road_pdf
from tests.test_pipeline import client
from app.documents import store_upload
from app.worker import run_pending

QS = os.path.join(os.path.dirname(__file__), "..", "services", "qs-boq")


def _nyamache_ctx(url):
    """The bill read by the QS engine itself (POST /v1/boq/extract), exactly as the app reads it."""
    import httpx
    with open(os.path.join(QS, "tests", "fixtures", "nyamache_boq_hierarchy.pdf"), "rb") as f:
        items = httpx.post(url + "/v1/boq/extract", files={"tender_pdf": ("nyamache.pdf", f, "application/pdf")}, timeout=120).json()["items"]
    boq = [dict(id=i["id"], ref=i["ref"], bill=i["group"], element=" ".join(i.get("headings") or [])[:120],
                description=(i.get("resolved") or i["text"]), qty=i["qty"], unit=i["unit"], kind=i["kind"], row_class=i["row_class"])
           for i in items]
    return dict(tender="Proposed construction of new in-patient block at Nyamache Level 4 Hospital", boq=boq, requirements=[],
                required_documents=["methodology", "programme"], resources=[])


def test_c04_nyamache_reads_as_a_hospital(engine_url):  # noqa: F811
    ctx = _nyamache_ctx(engine_url)
    a = tsc.applicability(ctx)
    assert a["kind"] == "works" and {"methodology", "programme", "quality", "safety", "procurement"} <= set(a["documents"])
    d = {x["key"]: x for x in tsc.disciplines(ctx)}
    assert {"electrical", "plumbing"} <= set(d)
    assert all(x["method_points"] and x["boq_ids"] for x in d.values())
    assert any("BS 7671" in p for p in d["electrical"]["method_points"])
    gen = dict(ctx, boq=ctx["boq"] + [dict(id="G1", description="Supply, install and commission 500 kVA standby diesel generator set",
                                         qty=1, unit="nr", kind="measured", row_class="measured", bill="ELECTRICAL")])
    pl = tsc.procurement(gen, {"schedule": [dict(id="A9", title="Electrical installations", early_start=120, early_finish=200, critical=True)]},
                         {"activities": [dict(id="A9", boq_ids=["G1"])]})
    g = next(x for x in pl if x["item"] == "generator")
    assert g["lead_time"] == "to be confirmed by the supplier" and g["install_start_day"] == 121 and g["critical"]   # never invented


def test_c04_supply_tender_gets_no_construction_programme():
    ctx = dict(tender="Supply and delivery of laboratory reagents to county hospitals", boq=[
        dict(id="I1", description="Reagent kit, haematology", qty=40, unit="nr", kind="sum", row_class="lump_sum")],
        requirements=[dict(text="Provide a delivery schedule")], required_documents=[], resources=[])
    a = tsc.applicability(ctx)
    assert a["kind"] == "supply" and "programme" in a["not_applicable"] and "delivery schedule" in a["documents"]
    assert "mobilisation" not in a["documents"] and "handover" not in a["documents"]


def test_c04_programme_chart_and_resources_from_a_real_proposal(engine_url):  # noqa: F811
    jid, tid = _road_job()
    store_upload("tender", tid, "road_bill.pdf", _road_pdf())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    r = client.get(f"/jobs/{jid}/technical/gantt.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    with fitz.open(stream=r.content, filetype="pdf") as d:
        text = "".join(p.get_text() for p in d)
        assert "working days" in text and "critical path" in text
    sc = client.get(f"/jobs/{jid}/technical/scope.json").json()
    assert sc["schema"] == "studio.technical-scope.v1" and sc["applicability"]["kind"] == "works"
    assert sc["programme"]["activities"] and sc["gantt_available"]
    assert {"verified", "unproven", "to_acquire"} <= set(sc["resources"]["counts"])
    grader = [e for e in sc["resources"]["equipment"] if e["name"] == "Motor Grader"]
    assert grader and grader[0]["state"] == "claimed, no evidence"                 # claimed in the profile, no logbook


def test_c04_the_agent_is_given_the_trades_and_long_lead_items(engine_url, monkeypatch):  # noqa: F811
    import json
    from app import llm
    seen = []
    real = llm.call

    def spy(**kw):
        if kw.get("name") in ("technical_packages", "technical_document"):
            seen.append((kw["name"], json.loads(kw["user"])))
        return real(**kw)
    monkeypatch.setattr(llm, "call", spy)
    jid, tid = _road_job()
    store_upload("tender", tid, "road_bill.pdf", _road_pdf())
    client.post(f"/jobs/{jid}/technical/generate", data={"revision": ""})
    run_pending()
    packs = [p for n, u in seen if n == "technical_packages" for p in u["packages"]]
    docs = [u for n, u in seen if n == "technical_document"]
    assert packs and all("specialist_trades" in p for p in packs)
    assert docs and all("specialist_trades" in d and "long_lead_items" in d for d in docs)


def test_c04_equipment_deployment_peak_and_shortfall():
    ctx = dict(resources=[dict(id="entity:1", kind="equipment", name="Excavator", evidenced=1, claimed=2)])
    model = dict(activities=[dict(id="A1", allocations=[dict(resource_id="entity:1", quantity=1)]),
                             dict(id="A2", allocations=[dict(resource_id="entity:1", quantity=1), dict(resource_id="proposed:hire-roller", quantity=2)])],
                 proposed_resources=[dict(id="proposed:hire-roller", name="Roller (hire)", quantity=2)])
    result = dict(schedule=[dict(id="A1", title="Earthworks", early_start=0, early_finish=20, critical=True),
                            dict(id="A2", title="Sub-base", early_start=10, early_finish=30, critical=False)])
    dep = {x["item"]: x for x in tsc.deployment(ctx, model, result)}
    ex = dep["Excavator"]
    assert ex["peak_units"] == 2 and ex["shortfall"] == 1 and (ex["first_day"], ex["last_day"]) == (1, 30)
    assert dep["Roller (hire)"]["proposed_hire"] and dep["Roller (hire)"]["peak_units"] == 2
