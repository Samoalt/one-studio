"""Specialist C07: applicability and generalisation - tenders without security or a bill, supply tenders, joint
ventures."""
import pytest

import tests.test_pipeline  # noqa: F401
from app import commitments as cm
from app import financials as fin
from app import specialist_outputs as so
from app.catalogue import DECISIONS
from app.db import session_scope
from app.models import Company, Document, Job, Response, Tender, TenderFact
from app.preparation import _add_question
from tests.test_vault_evidence import _onboard


def _job(title, facts=(), docs=()):
    cid = _onboard([("profile.txt", "legal_name: Generalisation Ltd")])
    with session_scope() as s:
        c = s.get(Company, cid)
        t = Tender(org_id=c.org_id, title=title)
        s.add(t)
        s.flush()
        for k, v in facts:
            s.add(TenderFact(tender_id=t.id, key=k, value=v, page=2))
        for p in docs:
            s.add(Document(owner_type="tender", owner_id=t.id, filename="t.pdf", path="/dev/null", sha256="g" * 64, status="extracted", pages=p))
        j = Job(company_id=cid, tender_id=t.id, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(j)
        s.flush()
        return j.id, c.org_id


def _answer(jid, key, value):
    with session_scope() as s:
        q = _add_question(s, jid, key, DECISIONS[key]["stage"], DECISIONS[key])
        s.flush()
        s.add(Response(job_id=jid, question_id=q.id, question_key=key, value=value, respondent="customer"))


def test_c07_supply_tender_without_security_or_bill():
    jid, org = _job("Supply and delivery of laboratory reagents", facts=[("tender_security_required", "No")],
                    docs=[["Section V. Schedule of requirements: reagents, quantities and delivery period 60 days."]])
    snap = cm.snapshot(jid, org)
    by = {x["key"]: x for x in snap["commitments"]}
    assert by["security_amount"]["status"] == "not_applicable" and "does not require" in by["security_amount"]["note"]
    assert by["security_validity"]["status"] == "not_applicable"
    assert by["defects_liability_period"]["status"] == "not_applicable"
    assert by["tender_sum"]["status"] == "unresolved" and "price schedule" in by["tender_sum"]["note"]
    assert snap["applicable"] < len(snap["commitments"])
    outs = {o["output_id"].split(":", 1)[1] for o in so.outputs(jid, org)["outputs"]}
    assert "technical:mobilisation" not in outs and "technical:handover" not in outs and "technical:method-statements" not in outs


def test_c07_joint_venture_needs_every_member():
    jid, org = _job("Construction of a dispensary (JV benchmark)")
    _answer(jid, "bidder_structure", "joint_venture")
    by = {x["key"]: x for x in cm.snapshot(jid, org)["commitments"]}
    assert by["bidder_structure"]["status"] == "unresolved" and "partner" in by["bidder_structure"]["note"]
    _answer(jid, "jv_partner", "Lead: Generalisation Ltd; partner: Mjenzi Ltd")
    bs = cm.get(jid, org, "bidder_structure")
    assert bs["status"] == "confirmed" and "every member" in bs["note"] and "Mjenzi" in bs["value"]["partners"]
    with session_scope() as s:
        a = fin.assess(s, s.get(Job, jid))
    jv = next(c for c in a["checks"] if c["key"] == "joint_venture")
    assert jv["result"] == "undetermined" and "Mjenzi" in jv["detail"]


def test_c05_market_agent_runs_on_the_diagnosed_supplied_products(qs_engine, monkeypatch):
    import os
    from app import pricelib
    from tests.test_vault_technical import FX, _price, _rate_book
    jid, org = _job("Kajiado market works (market agent benchmark)")
    with session_scope() as s:
        tid = s.get(Job, jid).tender_id
    rb = _rate_book("Sample (C05)", "SAMPLE_rate_library.xlsx", open(os.path.join(FX, "SAMPLE_rate_library.xlsx"), "rb").read())
    _price(jid, tid, rb, "kajiado_boq_sample.pdf", open(os.path.join(FX, "kajiado_boq_sample.pdf"), "rb").read())
    acts = pricelib.pricing_actions(jid, org)
    assert acts["pricing"]["payable"] and set(acts["by_reason"]) <= {"rate_book_gap", "too_far", "market_candidate", "qs_decision",
                                                                         "allowance_no_base", "percent_no_base"}
    assert acts["supplied"]["total"] == acts["by_reason"].get("market_candidate", 0)
    asked = {}
    monkeypatch.setattr(pricelib, "research", lambda j, o, u, ids, max_lines=20: asked.update(ids=ids, cap=max_lines) or 99)
    if acts["supplied"]["to_research"]:
        r = pricelib.research_supplied(jid, org, "qs@test.example")
        assert r["search_id"] == 99 and asked["ids"] == acts["supplied"]["to_research"] and asked["cap"] == pricelib.MAX_RESEARCH
    else:
        with pytest.raises(ValueError, match="No supplied-product line"):
            pricelib.research_supplied(jid, org, "qs@test.example")
    with pytest.raises(LookupError):
        pricelib.pricing_actions(jid, org + 10_000)
