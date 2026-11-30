"""Integration I01: the prescribed FIN forms read the canonical financial matrix through the existing form engine."""
from types import SimpleNamespace

from app import financials as fin
from app import preparation as prep
from app.db import session_scope
from app.models import Job
from tests.test_zspecialist_c03 import BASE, SOFP, _company, _with_statement


def cell(hint, label="x"):
    return SimpleNamespace(id=1, attribute_hint=hint, label=label, source_class="derived", field_type="text")


def resolve(jid, hint, label="x"):
    with session_scope() as s:
        a = fin.assess(s, s.get(Job, jid))
        facts = prep.snapshot_facts(s, s.get(Job, jid))
        tf = prep.tender_facts(s, s.get(Job, jid).tender_id)
    return prep._resolve_derived(cell(hint, label), tf, {}, facts, a)


def test_i01_baseline_figures_in_the_prescribed_fin_form():
    _, jid, _, _ = _company("I01 Baseline Ltd", BASE)
    assert resolve(jid, "fin:year@1")["value"] == "2024" and resolve(jid, "fin:year@3")["value"] == "2022"
    ta22 = resolve(jid, "fin:total_assets@3")
    assert ta22["status"] == "conflicting_evidence" and ta22["value"] is None and "current assets" in ta22["reason"]   # withheld
    rev = resolve(jid, "fin:turnover@1", "Total Revenue (TR)")
    assert rev["status"] == "populated" and rev["value"] == "1,271,200,683.00"                                     # revenue as revenue
    t32 = resolve(jid, "fin:turnover@1", "Amount")
    assert t32["value"] is None and "not evidenced as construction turnover" in t32["reason"]                       # never as turnover
    pbt = resolve(jid, "fin:profit_before_tax@2")
    assert pbt["status"] == "proposed" and "verify" in pbt["derivation"]                                            # repeated: verify
    assert resolve(jid, "fin:total_assets@4")["status"] == "not_applicable"                                         # tender's periods


def test_i01_recovered_figure_carries_its_statement_page():
    misread = {2022: dict(total_assets=330067569, total_liabilities=101766705, current_assets=337309077, revenue=748014777),
               2023: dict(total_assets=556676289, total_liabilities=53248924, net_worth=503427365, current_assets=402096748, revenue=1151532854)}
    cid, jid, _, _ = _company("I01 Recovery Ltd", misread)
    _with_statement(cid, SOFP)
    got = resolve(jid, "fin:total_assets@2")
    assert got["status"] == "populated" and got["value"] == "360,067,569.00"
    assert "Recovered from audited statements 2022.pdf p2" in got["derivation"] and "Total assets 360,067,569" in got["derivation"]
