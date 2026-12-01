"""2.0, third live audit (b295d9a): a fresh analysis returned fewer Tender Master facts (no personnel, equipment or
financial requirement facts) and no criteria. The register, PER-1, EQU, the attachments and the FIN forms must not
depend on what one extraction call returned; and the technical proposal must agree with its own basis and method."""
from app import preparation as prep, technical as eng
from app.db import session_scope
from app.models import Answer, Field, Form, Job, Question, Response, TenderFact
from tests.test_zlab_live_defects import TENDER_P1, _live_shape


def _fresh_shape():
    """The live-shape workspace with only the facts the fresh extraction returned, and the tender's own PER-1."""
    org, tid, jid, docs = _live_shape()
    with session_scope() as s:
        for k in ("key_personnel_requirements", "equipment_requirements", "financial_years_required"):
            s.query(TenderFact).filter_by(tender_id=tid, key=k).delete()
        equ = s.query(Form).filter_by(tender_id=tid, code="EQU").one()
        per1 = Form(tender_id=tid, code="PER-1", title="PER-1 \x07Personnel schedule", family="per_1_key_personnel", document_id=equ.document_id,
                    page_start=1, page_end=1, status="active")
        s.add(per1)
        s.flush()
        for i, role in enumerate(["Architect", "Structural Engineer"]):
            s.add(Field(form_id=per1.id, order=i, field_key=f"PER1/{i}", label=role, field_type="text", source_class="decision",
                        decision_key=f"key_personnel:{prep._role_slug(role)}"))
    return org, tid, jid, docs


def test_the_register_comes_from_the_tenders_own_sentences_when_the_extraction_returns_less():
    from app.criteria import criteria_for
    from app.requirements import stated_requirements
    st = stated_requirements([TENDER_P1])
    assert [p["role"] for p in st["personnel"]] == ["Architect", "Structural Engineer"]
    assert [(e["item"], e["quantity"]) for e in st["equipment"]] == [("tower crane", 1)]
    assert st["financial"][0]["years"] == 3
    org, tid, jid, docs = _fresh_shape()
    prep.deterministic_refresh(jid)
    with session_scope() as s:
        crit = {(c.category, c.subject, c.source) for c in criteria_for(s, tid)}
        assert {("personnel", "Architect", "tender_document"), ("personnel", "Structural Engineer", "tender_document"),
                ("equipment", "tower crane", "tender_document"), ("financial", "audited financial statements", "tender_document")} <= crit
        job = s.get(Job, jid)
        vals = {(fm.code, fl.label): (s.query(Answer).filter_by(job_id=jid, field_id=fl.id).one().value)
                for fm in prep.job_forms(s, job).all() for fl in fm.fields if fm.code in ("PER-1", "EQU")}
    assert vals[("PER-1", "Architect")] == "A. Example" and vals[("PER-1", "Structural Engineer")] == "B. Example"
    assert vals[("EQU", "Quantity:")] == "1" and vals[("EQU", "Ownership:")] == "Owned"
    from app import evidence_intel as ei
    a = ei.assess(jid, org)
    held = {u["document_id"] for r in a["rows"] for c in r.get("components") or [] for u in c.get("units") or [] if u["holding"] == "original"}
    assert {docs["accounts.pdf"], docs["architect_cv.pdf"], docs["engineer_cv.pdf"]} <= held


def test_a_statement_line_read_as_revenue_is_withdrawn_when_its_evidence_names_construction_turnover():
    from types import SimpleNamespace as N
    fact = N(id=1, document_id=9, page=2, entity_type="financial_period", value="1800000", attribute="turnover",
             excerpt="Construction turnover: 1,800,000")
    field = N(attribute_hint="fin:revenue@2")
    assert prep._measure_changed(field, ["doc:9:p2"], {1: fact}, "1,800,000")
    assert not prep._measure_changed(N(attribute_hint="fin:turnover@2"), ["doc:9:p2"], {1: fact}, "1,800,000")


def _ctx():
    lines = [dict(id="I1", qty=400, unit="m2", description="Excavate oversite"), dict(id="I2", qty=100, unit="m3", description="Excavate trenches"),
             dict(id="I3", qty=40, unit="m3", description="Return, fill and ram"), dict(id="I4", qty=120, unit="m2", description="Blinding"),
             dict(id="I5", qty=25, unit="m3", description="Strip footings")]
    return dict(boq=lines, requirements=[], resources=[dict(id="entity:7", name="Tower crane", kind="equipment", capacity=1)])


def _model():
    return dict(weekdays=[0, 1, 2, 3, 4, 5], holidays=[], activities=[
        dict(id="WP1", title="Earthworks", element="ELEMENT 1: EXCAVATION AND EARTHWORKS", boq_ids=["I1", "I2", "I3"], duration_days=10,
             predecessors=[], source="ai", methodology="Sequence: oversite, then trenches, then backfilling after concrete works.",
             basis="Oversite: 400 m2 at 80 m2/day (1 gang); Trenches: 100 m3 at 15 m3/day (1 gang); Backfill: 40 m3 at 10 m3/day. "
                   "Activities overlap where possible."),
        dict(id="WP2", title="Concrete work", element="ELEMENT 2: CONCRETE WORK", boq_ids=["I4", "I5"], duration_days=5, source="ai",
             predecessors=[dict(id="WP1", type="FS", lag=0)], methodology="Tower crane not required for these quantities.",
             basis="Blinding: 120 m2 at 40 m2/day; Strip foundation: 25 m3 at 5 m3/day. Activities overlap where possible.")],
        documents={"mobilisation": "ELEMENT 1: EXCAVATION AND EARTHWORKS (WP1)\n- Duration: 10 working days.",
                   "organisation": "The tower crane will be used for lifting reinforcement."})


def test_durations_follow_the_packages_own_basis_and_a_line_sequenced_after_another_package_is_scheduled_after_it():
    m, ctx = _model(), _ctx()
    notes = eng.cohere(m, ctx)
    by = {a["id"]: a for a in m["activities"]}
    assert by["WP1"]["boq_ids"] == ["I1", "I2"] and by["WP1"]["duration_days"] == 5 + 7          # no unmodelled overlap
    assert by["WP2"]["duration_days"] == 3 + 5
    split = by["WP1-1"]
    assert split["boq_ids"] == ["I3"] and split["predecessors"] == [dict(id="WP2", type="FS", lag=0)] and split["duration_days"] == 4
    assert {n["code"] for n in notes} >= {"sequence_split", "curing_unstated", "duration_compression"}
    again = eng.cohere(m, ctx)                                                                      # idempotent
    assert not again and len(m["activities"]) == 3 and by["WP1"]["duration_days"] == 12
    res = eng.examine(m, ctx)
    assert res["working_days"] == 12 + 8 + 4
    codes = {f["code"] for f in res["findings"]}
    # C4 (real-world qualification): the canonical revision is the programme - the narrative's stated duration is aligned
    # to it and the alignment recorded; the narrative's resource statement still disagrees with the packages
    assert "Duration: 12 working days" in m["documents"]["mobilisation"]
    assert {"document_duration_aligned", "resource_inconsistent"} <= codes and "document_duration" not in codes


def test_an_edited_package_is_reported_never_changed():
    m, ctx = _model(), _ctx()
    m["activities"][0].update(edited=True)
    eng.cohere(m, ctx)
    assert m["activities"][0]["duration_days"] == 10 and len(m["activities"][0]["boq_ids"]) == 3


def test_narrative_written_for_another_programme_is_flagged_and_required_equipment_stays_a_review_item():
    m, ctx = _model(), _ctx()
    m["documents_basis"] = {k: eng.programme_digest(m) for k in m["documents"]}
    ctx["equipment_rows"] = [dict(subject="tower crane", quantities={"required": 1})]
    before = {f["code"] for f in eng.examine(m, ctx)["findings"]}
    assert "document_stale" not in before and "equipment_unallocated" in before
    eng.cohere(m, ctx)                                    # the programme changes: the narrative no longer matches it
    after = [f for f in eng.examine(m, ctx)["findings"] if f["code"] == "document_stale"]
    assert {f["ref"] for f in after} == set(m["documents"])
    m["activities"][1]["allocations"] = [dict(resource_id="entity:7", quantity=1)]
    assert "equipment_unallocated" not in {f["code"] for f in eng.examine(m, ctx)["findings"]}


def test_a_planned_output_found_not_to_apply_is_never_a_production_gap():
    from app import pdf_audit
    production = {"outputs": {"job1:documents:procurement": dict(kind="generated", state="not_applicable", title="Procurement schedule",
                                                                 artifact_key="specialist-procurement"),
                              "job1:documents:other": dict(kind="generated", state="proposed", title="Other", artifact_key="specialist-other")},
                  "artifacts": []}
    out = pdf_audit.inspect([], [], {}, production)
    why = {u["output_id"]: u["reason"] for u in out["unverified"]}
    assert why["job1:documents:procurement"] == "not_applicable" and why["job1:documents:other"] == "studio_gap"
    assert [c["key"] for c in out["completeness_findings"]] == ["job1:documents:other"]
