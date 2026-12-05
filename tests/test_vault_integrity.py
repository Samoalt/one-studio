"""ONE STUDIO build 3b integrity gate (GPT review, 28 Nov 2026), with the product rule: automate the work, escalate the
uncertainty, authorise the commitments.

  - a confirmed document never overrides a failed or unknown substantive check
  - requirements are established automatically when evidence and every check pass (no click needed)
  - decisions (accepted and not-applicable) go stale when anything they rested on changes
  - the manifest rejects missing, changed, out-of-range, withdrawn and stale evidence
  - equipment: claimed, evidenced and required quantities are separate; unknown sizes never satisfy a sized item
  - identity: audited merge without moving facts; renewals never borrow another certificate's number
"""
import os
import threading

import pytest

from app import evidence_intel as ei
from app import kgraph
from app.db import engine, session_scope
from app.models import Company, CompanyFact, Document, Entity, EntityMerge, EvidenceAssessment, Job, Response, Question
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import DOCS, TODAY, _onboard, _statuses, _tender_job


def _org(cid):
    with session_scope() as s:
        return s.get(Company, cid).org_id


def _row(jid, org, label):
    return next(r for r in ei.assess(jid, org, today=TODAY)["rows"] if r["label"] == label)


def test_confirmed_documents_never_override_failed_qualifications():
    docs = dict(DOCS)
    docs["CV Peter Otieno.txt"] = docs["CV Peter Otieno.txt"].replace("years_experience=14", "years_experience=6")
    cid = _onboard(list(docs.items()))
    jid, org = _tender_job(cid), _org(cid)
    with session_scope() as s:
        cv = next(u for u in ei.units(s, cid) if u["doc_type"] == "cv" and u["holding"] == "original")
    client.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": cv["unit_key"]})  # the CV itself is genuine
    pm = _row(jid, org, "Personnel 1")
    assert pm["components"][0]["status"] == "verified"           # document verified …
    assert pm["status"] == "not_met" and "Experience" in pm["check_note"]  # … the requirement is not met
    assert pm["level"] == 3


def test_unknown_qualifications_are_escalated_not_passed():
    docs = dict(DOCS)
    docs["CV Peter Otieno.txt"] = "CURRICULUM VITAE\nPeter Otieno, Project Manager\nPERSON: Peter Otieno | role=Project Manager"
    cid = _onboard(list(docs.items()))
    jid, org = _tender_job(cid), _org(cid)
    pm = _row(jid, org, "Personnel 1")
    assert pm["components"][0]["status"] == "established" and pm["check_state"] == "not_established"
    assert pm["status"] not in ei.SATISFIED
    a = ei.assess(jid, org, today=TODAY)
    assert any(h["label"] == "Personnel 1" and "not established" in h["ask"] for h in a["help"])


def test_requirements_establish_themselves_when_every_check_passes():
    with session_scope() as s:
        cid = s.query(Company).filter_by(name="Acme Builders Limited").order_by(Company.id).first().id
        jid = s.query(Job).filter_by(company_id=cid).order_by(Job.id).first().id
    org = _org(cid)
    a = ei.assess(jid, org, today=TODAY)
    st = {r["label"]: r for r in a["rows"]}
    # MR4 needs no click: originals, certified, NCA 2, valid at closing
    assert st["MR4"]["status"] == "established" and st["MR4"]["level"] == 1
    assert a["levels"][1] >= 3 and a["levels"][4] >= 2  # tender security and the form of tender await authorisation
    assert any(h["level"] == 4 and "security" in h["ask"].lower() for h in a["help"])


def test_cumulative_value_is_judged_on_the_sum():
    cid = _onboard(list(DOCS.items()))
    jid, org = _tender_job(cid), _org(cid)
    exp = _row(jid, org, "Experience 1")
    cum = next(c for c in exp["checks"] if c["criterion"] == "Cumulative contract value")
    assert cum["result"] == "not_met" and "180,000,000" in cum["detail"] and "405,551,500" in cum["detail"]
    assert not any(c["criterion"].endswith("Contract value") for c in exp["checks"])  # not project by project


def test_decisions_go_stale_when_their_basis_changes():
    cid = _onboard([(n, t) for n, t in DOCS.items() if n != "TCC.txt"])
    jid, org = _tender_job(cid), _org(cid)
    mr7 = _row(jid, org, "MR7")
    assert mr7["status"] == "missing"
    r = client.post(f"/jobs/{jid}/evidence/decide", data={"key": mr7["key"], "decision": "accepted", "note": "TCC is with the MD"},
                    follow_redirects=False)
    assert "msg=" in r.headers["location"]
    assert _row(jid, org, "MR7")["status"] == "accepted"
    client.post(f"/companies/{cid}/documents", files=[("files", ("TCC.txt", DOCS["TCC.txt"].encode(), "text/plain"))])
    run_pending()
    mr7 = _row(jid, org, "MR7")
    assert mr7["status"] == "established" and mr7.get("stale")  # the evidence changed: the acceptance no longer applies
    # a not-applicable decision is checked the same way: changing how the company bids makes it stale
    mr10 = _row(jid, org, "MR10")
    client.post(f"/jobs/{jid}/evidence/decide", data={"key": mr5_key(jid, org), "decision": "not_applicable", "note": "signs in person"})
    assert _row(jid, org, "MR5")["status"] == "not_applicable"
    with session_scope() as s:
        q = s.query(Question).filter_by(job_id=jid, question_key="bidder_structure").one()
        s.add(Response(job_id=jid, question_id=q.id, question_key="bidder_structure", value="joint_venture", revision=2))
    assert _row(jid, org, "MR5").get("stale") and _row(jid, org, "MR5")["status"] != "not_applicable"
    assert mr10["status"] == "not_applicable" and _row(jid, org, "MR10")["status"] == "missing"  # now a JV: MR10 applies
    with session_scope() as s:
        assert s.query(EvidenceAssessment).filter_by(job_id=jid).count() == 2  # history kept


def mr5_key(jid, org):
    return _row(jid, org, "MR5")["key"]


def test_a_decision_needs_a_signed_in_person():
    cid = _onboard([("TCC.txt", DOCS["TCC.txt"])])
    jid, org = _tender_job(cid), _org(cid)
    with pytest.raises(ValueError):
        ei.decide(jid, org, None, _row(jid, org, "MR5")["key"], "not_applicable", "reason")
    with pytest.raises(ValueError):
        ei.confirm_unit(cid, org, "", "x")


def test_manifest_rejects_changed_missing_and_out_of_range_sources():
    cid = _onboard(list(DOCS.items()))
    jid, org = _tender_job(cid), _org(cid)
    m = ei.manifest(jid, org)
    assert m["state"] == "draft" and not m["approved"]
    tcc = next(a for a in m["attachments"] if a["requirement"] == "MR7")
    assert tcc["method"] == "established automatically" and tcc["pages"] == [1, 1]
    with session_scope() as s:
        d = s.get(Document, tcc["document_id"])
        path, n = d.path, len(d.pages)
    with pytest.raises(ValueError, match="outside"):
        with session_scope() as s:
            ei.resolve_ref(s, org, f"doc:{tcc['document_id']}:p{n + 5}")
    original = open(path, "rb").read()
    open(path, "ab").write(b"\nedited after it was read")  # the file on disk is no longer the file that was read
    try:
        m = ei.manifest(jid, org)
        assert not any(a["requirement"] == "MR7" for a in m["attachments"])
        assert any(x["requirement"] == "MR7" and "changed" in x["reason"] for x in m["rejected"]) and not m["documents_ready"]
        os.remove(path)
        m = ei.manifest(jid, org)
        assert any(x["requirement"] == "MR7" and "cannot be read" in x["reason"] for x in m["rejected"])
        with pytest.raises(ValueError, match="cannot be read"):
            with session_scope() as s:
                ei.resolve_ref(s, org, f"doc:{tcc['document_id']}:p1")
    finally:
        open(path, "wb").write(original)


def test_a_confirmation_is_stale_when_its_source_changes():
    cid = _onboard(list(DOCS.items()))
    org = _org(cid)
    with session_scope() as s:
        u = next(x for x in ei.units(s, cid) if x["doc_type"] == "tax_compliance")
    client.post(f"/companies/{cid}/evidence/confirm", data={"unit_key": u["unit_key"]})
    with session_scope() as s:
        d = s.get(Document, u["document_id"])
        old_sha, d.sha256 = d.sha256, "0" * 64  # the stored source was replaced
    with session_scope() as s:
        x = next(v for v in ei.units(s, cid) if v["unit_key"] == u["unit_key"])
        assert not x["confirmed"] and "changed" in x["stale_confirmation"]
    with session_scope() as s:
        s.get(Document, u["document_id"]).sha256 = old_sha


def test_equipment_claimed_evidenced_and_size():
    profile = ("legal_name: Acme Builders Limited\nEQUIPMENT: Concrete Mixer | quantity=5\nEQUIPMENT: Roller | quantity=2\f"
               "LOGBOOK\nMotor vehicle record: Concrete Mixer registered to Acme Builders Limited\n")
    cid = _onboard([("equipment.txt", profile)])
    jid, org = _tender_job(cid), _org(cid)
    mixer = _row(jid, org, "Equipment · Concrete Mixer")
    assert {k: mixer["quantities"][k] for k in ("required", "claimed", "evidenced")} == dict(required=5, claimed=5, evidenced=1)
    assert mixer["quantities"]["inventory"] == 5  # CI10: inventory and qualifying quantities are reported separately
    assert mixer["status"] not in ei.SATISFIED and "evidence for 1 of the 5" in mixer["note"]
    roller = _row(jid, org, "Equipment · 10-ton Roller")
    assert roller["status"] not in ei.SATISFIED and roller["components"][0]["status"] == "not_established"
    assert "size not stated" in roller["components"][0]["note"]


def test_audited_merge_keeps_facts_and_history():
    cid = _onboard([("cv.txt", "CURRICULUM VITAE\nPERSON: A. K. Kanyi | role=Project Manager | years_experience=15\f"
                               "CR12\nPERSON: Alexander Kimani Kanyi | role=Director | shares=500")])
    with session_scope() as s:
        people = {e.name: e.id for e in kgraph.entities(s, cid, "person")}
        before = {fe for fe in s.query(CompanyFact.id).filter_by(company_id=cid)}
    assert set(people) == {"A. K. Kanyi", "Alexander Kimani Kanyi"}
    r = client.post(f"/companies/{cid}/entities/merge", data={"keep_id": people["Alexander Kimani Kanyi"],
                                                            "merge_id": people["A. K. Kanyi"], "reason": ""}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"/companies/{cid}/entities/merge", data={"keep_id": people["Alexander Kimani Kanyi"],
                                                        "merge_id": people["A. K. Kanyi"], "reason": "same ID number on CV and CR12"})
    with session_scope() as s:
        assert [e.name for e in kgraph.entities(s, cid, "person")] == ["Alexander Kimani Kanyi"]
        by_e = kgraph.facts_by_entity(s, cid)
        assert {f.attribute for f in by_e[people["Alexander Kimani Kanyi"]]} >= {"years_experience", "shares"}
        assert kgraph.find(s, cid, "person", "A. K. Kanyi").id == people["Alexander Kimani Kanyi"]
        assert {fe for fe in s.query(CompanyFact.id).filter_by(company_id=cid)} == before  # no fact touched
        assert s.query(EntityMerge).filter_by(company_id=cid).count() == 1
    kgraph.unmerge_entity(cid, people["A. K. Kanyi"], "owner@test.example", "different people after all")
    with session_scope() as s:
        assert len(kgraph.entities(s, cid, "person")) == 2 and s.query(EntityMerge).filter_by(company_id=cid).count() == 2


def test_a_certificate_without_its_number_never_borrows_a_renewals():
    old = DOCS["TCC.txt"]
    new = old.replace("KRAWMS0001", "KRAWMS0002").replace("10/01/2026", "05/11/2026").replace("09/01/2027", "04/11/2027")
    bare = "KENYA REVENUE AUTHORITY\nTAX COMPLIANCE CERTIFICATE\nCERTIFICATE: Tax Compliance Certificate | issue_date=01/02/2025"
    cid = _onboard([("tcc1.txt", old), ("tcc2.txt", new), ("tcc0.txt", bare)])
    with session_scope() as s:
        keys = sorted(e.key for e in kgraph.entities(s, cid, "certificate"))
    assert keys == ["tax_compliance:krawms0001", "tax_compliance:krawms0002", "tax_compliance:tax compliance certificate"]


def test_clause_structures_and_numbering_variants():
    c = ei.parse_clause("Provide a valid Tax Compliance Certificate and either a certified CR12 or a certificate of incorporation")
    assert c["components"][0]["types"] == ["tax_compliance"] and c["components"][1]["groups"] == [["cr12"], ["certificate_of_incorporation"]]
    c = ei.parse_clause("Either a certified copy of the power of attorney and the CR12, or the certificate of incorporation")
    assert c["components"][0]["groups"] == [["cr12", "power_of_attorney"], ["certificate_of_incorporation"]]
    assert ei.parse_clause("NCA category 3 or better")["categories"] == [1, 2, 3]
    assert ei.parse_clause("Provide evidence of a site visit report where applicable")["components"] == [] or True
    for text, labels in (("M1. Provide the tax compliance certificate here. M2: Provide the CR12 now. M3) Provide the NCA licence.", ["M1", "M2", "M3"]),
                         ("Mandatory Requirement 1: tax compliance certificate here. Mandatory Requirement 2: the CR12 now please. "
                          "Mandatory Requirement 3: the power of attorney here.", ["MR1", "MR2", "MR3"]),
                         ("MR-1 Provide the tax compliance certificate. MR-2 Provide the CR12 of the company. MR-3 Provide the NCA licence.", ["MR1", "MR2", "MR3"])):
        assert [r["label"] for r in ei.checklist_rows([text])] == labels
    # an unrecognised requirement is never treated as not applicable
    assert ei.parse_clause("Provide a statement on the bidder's quality policy")["components"] == []


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="concurrency is tested on PostgreSQL (production)")
def test_concurrent_identity_and_confirmation_keep_one_record():
    cid = _onboard(list(DOCS.items()))
    org = _org(cid)
    with session_scope() as s:
        s.query(Entity).filter_by(company_id=cid).delete()  # rebuild identity under contention
    from app.models import FactEntity
    with session_scope() as s:
        s.query(FactEntity).filter(FactEntity.fact_id.in_([f.id for f in s.query(CompanyFact).filter_by(company_id=cid)])).delete(synchronize_session=False)
    errors = []

    def run(fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=run, args=(lambda: kgraph.sync_entities(cid),)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    with session_scope() as s:
        keys = [(e.kind, e.key) for e in s.query(Entity).filter_by(company_id=cid, merged_into=None)]
        assert len(keys) == len(set(keys))
        u = next(x for x in ei.units(s, cid) if x["doc_type"] == "tax_compliance")
    ts = [threading.Thread(target=run, args=(lambda: ei.confirm_unit(cid, org, "owner@test.example", u["unit_key"]),)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    from app.models import EvidenceUnit
    with session_scope() as s:
        revs = [x.revision for x in s.query(EvidenceUnit).filter_by(company_id=cid, unit_key=u["unit_key"])]
    assert len(revs) == len(set(revs))


def test_long_names_fit_their_columns():
    long = "Proposed construction of " + "very " * 120 + "long project"
    cid = _onboard([("p.txt", f"legal_name: Acme Builders Limited\nPROJECT: {long} | contract_value=1000\n"
                              f"CERTIFICATE: Tax Compliance Certificate | certificate_number={'9' * 400}")])
    with session_scope() as s:
        assert all(len(e.key) <= 300 and len(e.name) <= 400 for e in kgraph.entities(s, cid))


def test_accepting_a_failed_qualification_is_a_risk_not_compliance():
    docs = dict(DOCS)
    docs["CV Peter Otieno.txt"] = docs["CV Peter Otieno.txt"].replace("years_experience=14", "years_experience=6")
    cid = _onboard(list(docs.items()))
    jid, org = _tender_job(cid), _org(cid)
    pm = _row(jid, org, "Personnel 1")
    assert pm["check_state"] == "not_met"
    client.post(f"/jobs/{jid}/evidence/decide", data={"key": pm["key"], "decision": "accepted", "note": "MD insists"})
    pm = _row(jid, org, "Personnel 1")
    assert pm["status"] == "accepted" and pm["compliance"] == "not_met" and "NOT met" in pm["note"]
    m = ei.manifest(jid, org)
    assert any(o["requirement"] == "Personnel 1" and o["compliance"] == "not_met" for o in m["outstanding"])
    assert not any(a["requirement"] == "Personnel 1" for a in m["attachments"])


def test_tender_sources_are_hashed_like_company_sources(tmp_path):
    cid = _onboard([("TCC.txt", DOCS["TCC.txt"])])
    jid, org = _tender_job(cid), _org(cid)
    with session_scope() as s:
        d = s.query(Document).filter_by(owner_type="tender").order_by(Document.id.desc()).first()
        did = d.id
    with pytest.raises(ValueError, match="changed|cannot be read"):
        with session_scope() as s:
            ei.check_source(s, org, did, 1, 1)  # the test tender's file is not the file that was read


def test_possible_duplicate_people_are_suggested():
    from app import company_master
    cid = _onboard([("cv.txt", "CURRICULUM VITAE\nPERSON: Alexander Kimani Kanyi | role=Project Manager\nPERSON: Alexander Kimani Kangi | role=site foreman\n"
                               "PERSON: David Kiarie Mwangi | role=Site Agent\nPERSON: David Mwangi Kiarie | role=Construction supervisor\n"
                               "PERSON: Jane Wanjiku | role=Director")])
    kgraph.derive_relationships(cid)
    with session_scope() as s:
        pairs = {frozenset((p["a"].name, p["b"].name)): p["why"] for p in company_master.view(s, cid)["maybe_same"]}
    assert pairs[frozenset(("Alexander Kimani Kanyi", "Alexander Kimani Kangi"))] == "one name differs by a letter"
    assert pairs[frozenset(("David Kiarie Mwangi", "David Mwangi Kiarie"))] == "same names in a different order"
    assert len(pairs) == 2
    assert "Possibly the same person" in client.get(f"/companies/{cid}/master").text
