"""Integration I02: the Form of Tender's price fields read the canonical commitment - nothing before approval,
the approved reconciled total and its words after; one discount authority."""
from types import SimpleNamespace

from app import commitments as cm
from app import preparation as prep
from app import qs
from app.db import session_scope
from app.models import Job
from tests.test_zspecialist_m1 import CLEAN, _road_job, _run, engine_url  # noqa: F401


def _fields():
    mk = lambda i, label: SimpleNamespace(id=i, field_type="text", attribute_hint="", decision_key="tender_price", label=label,  # noqa: E731
                                          columns=[], source_class="decision", field_key=f"FOT/{i}")
    return [mk(1, "Total tender price (figures)"), mk(2, "Total tender price in words")]


def _resolve(jid, org):
    with session_scope() as s:
        job = s.get(Job, jid)
        commits = {x["key"]: x for x in cm.build(s, job)}
        res = {"tender_price": SimpleNamespace(id=7, value=qs.format_kes(commits["tender_sum"]["value"]["amount"]) if commits["tender_sum"]["value"] else "x",
                                               respondent="qs", question_key="tender_price")}
        return prep._resolve_decision_fields(job, SimpleNamespace(id=1, code="FOT"), _fields(), res, {}, [], None,
                                             {"commitments": commits, "roles": []}, use_ai=False)


def test_i02_form_of_tender_price_waits_for_the_approved_commitment(engine_url):  # noqa: F811
    jid, _ = _road_job()
    rid, org = _run(jid, CLEAN, total=1234567.5)
    out = _resolve(jid, org)
    assert out[1]["status"] == out[2]["status"] == "awaiting_decision" and "not approved" in out[1]["reason"]
    qs.approve(jid, rid, "qs@test.example")
    out = _resolve(jid, org)
    assert out[1] == dict(status="populated", value="KES 1,234,567.50", refs=out[1]["refs"],
                          derivation="Tender commitment: approved reconciled tender sum (commit:tender_sum)", reason=None)
    assert f"qs_run:{rid}" in out[1]["refs"]
    assert "million" in out[2]["value"].lower() and "commit:amount_in_words" in out[2]["derivation"]
    _run(jid, CLEAN, total=1300000.0)                                   # re-priced: the approval is superseded
    assert _resolve(jid, org)[1]["status"] == "awaiting_decision"
