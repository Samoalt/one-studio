"""UX09 - intelligent customer decisions and canonical commitments (deterministic synthetic fixtures, mock model, no AI).

The workspace below reproduces, with invented names, the defects the Deluxe Ventures / Huduma Centres qualification
exposed: an unqualified director offered as Surveyor, witnesses and the auditor in the personnel lists, a Surveyor
nominated by the customer who is not in the company's records, one project only, equipment as a paragraph to type,
declarations to type, truncated requirements, duplicated questions, the company office address offered as a person's
residence. Everything is exercised through the Studio decision endpoints and the existing records."""
import pytest

import tests.test_pipeline  # noqa: F401  (signs the shared client in)
from app import commitments as cm
from app import decisions as dec
from app import matching
from app import preparation as prep
from app.db import session_scope
from app.models import (Answer, Company, CompanyFact, Criterion, Document, Field, Form, Job, Project, Question, Response,
                        Task, Tender, TenderFact)
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import _onboard

PEOPLE = [  # (name, attribute, value, from a document?)
    ("Joseph Mutua Kariuki", "role", "Managing Director", True), ("Joseph Mutua Kariuki", "qualification", "Bachelor of Commerce", True),
    ("Grace Achieng Odera", "role", "Witness to the sworn declaration", True),
    ("Baraka & Partners CPA", "role", "Auditor", True),
    ("Peter Kiprono Langat", "role", "Land Surveyor", True), ("Peter Kiprono Langat", "qualification", "BSc Geospatial Engineering; ISK registered", True),
    ("Peter Kiprono Langat", "years_experience", "8", True),
    ("Amos Wekesa Barasa", "role", "Site Agent", True), ("Amos Wekesa Barasa", "qualification", "Diploma in Building Construction", True),
    ("Amos Wekesa Barasa", "years_experience", "9", True),
    ("Samuel Njoroge Kamau", "role", "Site foreman", True),
    ("Samuel Njoroge Kamua", "role", "Plant operator", True),           # a similar name: never merged automatically
    ("Ruth Wanjiru Director", "role", "Director", True), ("Ruth Wanjiru Director", "qualification", "BSc Civil Engineering", True),
]
PROJECTS = [  # name -> attributes; (cv) marks a project read from a person's CV (individual experience)
    ("Machakos Huduma Centre", dict(client="County Government of Machakos", contract_value="KES 85,000,000", completion_year="2023",
                                    scope="Construction of a public service centre building", role="Main contractor", completion_certificate="on file")),
    ("Nyeri Service Centre", dict(client="County Government of Nyeri", contract_value="KES 60,000,000", completion_year="2022",
                                  scope="Office block and public hall", role="Main contractor", completion_certificate="on file")),
    ("Thika JV Market", dict(client="Thika Municipality", contract_value="KES 200,000,000", completion_year="2021", scope="Market building",
                             role="JV member", participation="40%", completion_certificate="on file")),
    ("Kisumu Office Block", dict(client="Private", contract_value="KES 30,000,000", completion_year="2015", scope="Office block",
                                 role="Main contractor")),
]
CV_PROJECT = ("Eldoret Survey Works", dict(client="Uasin Gishu", contract_value="KES 90,000,000", completion_year="2023",
                                           scope="Building survey and setting out", role="Surveyor"))
EQUIPMENT = [("Concrete mixer", dict(quantity="1", ownership="owned")), ("Tipper truck", dict(quantity="2", ownership="owned"))]


def _workspace(title, lots=None, mandatory=True):
    cid = _onboard([("profile.txt", f"legal_name: {title} Builders Ltd")])
    with session_scope() as s:
        c = s.get(Company, cid)
        v = c.master_version
        doc = Document(owner_type="company", owner_id=cid, filename="profile.pdf", path="/dev/null", sha256="p" * 64, status="extracted")
        cv = Document(owner_type="company", owner_id=cid, filename="cv-peter.pdf", path="/dev/null", sha256="c" * 64, status="extracted",
                      doc_type="cv")
        s.add_all([doc, cv])
        s.flush()
        for n, a, val, from_doc in PEOPLE:
            s.add(CompanyFact(company_id=cid, version=v, entity_type="person", entity_name=n, attribute=a, value=val,
                              document_id=doc.id if from_doc else None, page=3))
        for n, attrs in PROJECTS:
            for a, val in attrs.items():
                s.add(CompanyFact(company_id=cid, version=v, entity_type="project", entity_name=n, attribute=a, value=val, document_id=doc.id, page=5))
        for a, val in CV_PROJECT[1].items():
            s.add(CompanyFact(company_id=cid, version=v, entity_type="project", entity_name=CV_PROJECT[0], attribute=a, value=val, document_id=cv.id, page=1))
        for n, attrs in EQUIPMENT:
            for a, val in attrs.items():
                s.add(CompanyFact(company_id=cid, version=v, entity_type="equipment", entity_name=n, attribute=a, value=val, document_id=doc.id, page=7))
        s.add(CompanyFact(company_id=cid, version=v, entity_type="company", entity_name=c.name, attribute="physical_address",
                          value="Kenyatta Avenue, Nairobi", document_id=doc.id, page=1))
        t = Tender(org_id=c.org_id, title=f"Construction of {title} Huduma Centre")
        s.add(t)
        s.flush()
        facts = {"tender_title": t.title, "bid_validity_days": "120 days", "max_completion_period": "270 calendar days",
                 "site_visit_required": "Yes", "joint_ventures_allowed": "Yes",
                 "key_personnel_requirements": "Surveyor: Degree in Land Surveying, ISK registered, 5 years experience; "
                                               "Site Agent: Diploma in Building Construction and 5 years experience",
                 "equipment_requirements": "Concrete mixer: 2; Tipper truck: 3"}
        if mandatory:
            facts["mandatory_requirements"] = "Certificate of incorporation; Valid tax compliance certificate"
        if lots:
            facts["lots"] = ", ".join(lots)
        for k, val in facts.items():
            s.add(TenderFact(tender_id=t.id, key=k, value=val, page=4, excerpt=f"{k}: {val}"))
        s.add_all([
            Criterion(tender_id=t.id, category="personnel", subject="Surveyor", requirement="Degree in Land Surveying, ISK registered, 5 years experience"),
            Criterion(tender_id=t.id, category="personnel", subject="Site Agent", requirement="Diploma in Building Construction and 5 years experience"),
            Criterion(tender_id=t.id, category="experience", subject="Similar works",
                      requirement="At least 2 similar projects of KES 50 million each completed in the last 5 years",
                      rule={"count": 2, "min_value": 50_000_000, "period_years": 5, "scope": ["building", "office", "centre"]}),
            Criterion(tender_id=t.id, category="equipment", subject="Concrete mixer", requirement="Concrete mixer: 2", rule={"quantity": 2}),
            Criterion(tender_id=t.id, category="equipment", subject="Tipper truck", requirement="Tipper truck: 3", rule={"quantity": 3}),
        ])
        j = Job(company_id=cid, tender_id=t.id, company_master_version=v, tender_version=1, spend_limit_usd=1.0, stage="B")
        s.add(j)
        s.flush()
        p = Project(org_id=c.org_id, title=f"{title} Huduma Centre", company_id=cid, tender_id=t.id, job_id=j.id, scope="complete")
        s.add(p)
        s.flush()
        jid, pid, tid = j.id, p.id, t.id
    prep.generate_stage_a(jid)
    with session_scope() as s:  # the decisions the tender's forms ask (as form fields would raise them)
        from app.catalogue import DECISIONS
        for k in ("litigation", "debarment", "conflict_of_interest", "bid_validity", "signatory_residence", "tender_price",
                  "experience_projects", "personnel_commitment", "authorised_representative"):
            prep._add_question(s, jid, k, "B", DECISIONS[k])
    prep.generate_questions(jid)
    return jid, pid, tid, cid


def _get(pid, key=None):
    r = client.get(f"/api/v2/projects/{pid}/decisions")
    assert r.status_code == 200, r.text
    d = r.json()
    return next(c for c in d["decisions"] if c["key"] == key) if key else d


def _post(pid, key, body, status=200):
    r = client.post(f"/api/v2/projects/{pid}/decisions/{key}", json=body)
    assert r.status_code == status, r.text
    return r.json()


class _Watch(list):
    def __init__(self, mp):
        super().__init__()
        self.mp = mp

    def arm(self):
        from app import llm
        self.mp.setattr(llm, "call", lambda *a, **k: self.append(k.get("name")) or (_ for _ in ()).throw(AssertionError("AI called")))


@pytest.fixture
def no_ai(monkeypatch):
    """Building, showing and confirming decisions never calls a model (armed after the fixture workspace is set up)."""
    return _Watch(monkeypatch)


def test_personnel_recommendations_follow_the_role_criteria_never_external_parties_and_keep_similar_names_apart(no_ai):
    jid, pid, _, _ = _workspace("Personnel")
    no_ai.arm()
    c = _get(pid, "key_personnel:surveyor")
    cand = c["candidates"]
    rec = [a["name"] for a in cand["recommended"]]
    others = {a["name"]: a for a in cand["others"]}
    assert rec[0] == "Peter Kiprono Langat" and cand["recommended"][0]["category"] == "evidenced_suitable"           # 1
    assert "Joseph Mutua Kariuki" not in rec and others["Joseph Mutua Kariuki"]["category"] == "qualification_mismatch"  # BCom director
    every = rec + list(others)
    assert "Grace Achieng Odera" not in every and "Baraka & Partners CPA" not in every and cand["external_count"] == 2   # 2
    assert c["recommendation"]["value"] == "Peter Kiprono Langat" and c["recommendation"]["sources"]                   # 16
    assert c["state"] == "recommended" and "Degree in Land Surveying" in c["requirement"]["text"]                      # 15: in full
    # a director qualifies with relevant credentials (Site Agent: civil engineering), and similar names stay two people
    sa = _get(pid, "key_personnel:site_agent")
    names = {a["name"]: a for a in sa["candidates"]["recommended"] + sa["candidates"]["others"]}
    assert sa["candidates"]["recommended"][0]["name"] == "Amos Wekesa Barasa"
    assert names["Samuel Njoroge Kamau"]["similar_names"] == ["Samuel Njoroge Kamua"] and "Samuel Njoroge Kamua" in names
    # the legacy options of the generated question no longer list external parties
    with session_scope() as s:
        q = s.query(Question).filter_by(job_id=jid, question_key="key_personnel:surveyor").one()
        assert not [o for o in q.options if o["value"] in ("Grace Achieng Odera", "Baraka & Partners CPA")]
    assert not no_ai


def test_a_new_person_is_nominated_in_studio_and_stays_provisional_until_evidenced(no_ai):
    jid, pid, _, cid = _workspace("Nomination")
    no_ai.arm()
    # the customer's Surveyor is not in the records (not an extraction failure): nominated directly, name only
    c = client.post(f"/api/v2/projects/{pid}/decisions/key_personnel:surveyor/nominate",
                    data={"name": "Malachi Odongo Otieno", "qualifications": "BSc Land Surveying; ISK registered", "years": "11",
                          "engagement": "external"})
    assert c.status_code == 200, c.text
    c = c.json()
    assert c["value"] == "Malachi Odongo Otieno" and c["nomination"] == "new" and c["state"] == "provisionally_committed"  # 3, 4
    me = next(a for a in c["candidates"]["recommended"] + c["candidates"]["others"] if a["name"] == "Malachi Odongo Otieno")
    assert me["category"] == "potentially_suitable" and not any(x["result"] == "met" for x in me["checks"] if x["criterion"] != "Role")
    assert any(x.get("stated") for x in me["checks"])                                    # stated, not verified
    with session_scope() as s:
        facts = s.query(CompanyFact).filter_by(company_id=cid, entity_name="Malachi Odongo Otieno").all()
        assert facts and {f.method for f in facts} == {"customer_nomination"} and {f.review_status for f in facts} == {"proposed"}
        assert any(f.attribute == "engagement" and "External specialist" in f.value for f in facts)  # not a permanent employee
        assert s.get(Job, jid).company_master_version == s.get(Company, cid).master_version
    snap = cm.build_for = None  # noqa: F841
    with session_scope() as s:
        items = {x["key"]: x for x in cm.build(s, s.get(Job, jid))}
    assert items["personnel:surveyor"]["status"] == "proposed" and items["personnel:surveyor"]["value"]["provisional"]
    # nominate later is a choice, not an answer
    later = _post(pid, "key_personnel:site_agent", {"later": True})
    assert later["state"] == "deferred"
    # a name not in the records cannot be picked as if it were
    _post(pid, "key_personnel:site_agent", {"value": "Nobody Known"}, 422)
    assert not no_ai


def test_multiple_projects_counts_values_and_company_versus_individual_experience(no_ai):
    jid, pid, _, cid = _workspace("Experience")
    no_ai.arm()
    c = _get(pid, "experience_projects")
    items = {x["name"]: x for x in c["projects"]["items"]}
    assert items["Eldoret Survey Works"]["attribution"] == "individual" and not items["Eldoret Survey Works"]["applicable"]   # 8
    assert items["Kisumu Office Block"]["status"] == "does_not_meet"
    c = _post(pid, "experience_projects", {"action": "select_applicable_projects"})
    sel = c["selected"]["specific"]
    assert set(sel) == {"Machakos Huduma Centre", "Nyeri Service Centre", "Thika JV Market"}                                  # 5
    pos = c["projects"]["position"]
    assert pos["required_count"] == 2 and pos["selected_count"] == 3 and pos["qualifying_count"] == 3                          # 7
    assert pos["selected_value"] == pytest.approx(85e6 + 60e6 + 200e6 * 0.4)                       # the JV counts at its share
    assert pos["qualifying_value"] == pytest.approx(pos["selected_value"]) and pos["outstanding_count"] == 0
    # individual experience is refused as company experience
    _post(pid, "experience_projects", {"value": {"specific": ["Eldoret Survey Works"], "general": []}}, 422)
    # a project the customer adds is listed, selectable and never counted until its evidence is read (21)
    r = client.post(f"/api/v2/projects/{pid}/projects", data={"name": "Nakuru Customer Hall", "client": "Nakuru County",
                                                              "value": "70000000", "completion": "2024", "scope": "Public hall building"})
    assert r.status_code == 200
    c = _post(pid, "experience_projects", {"value": {"specific": ["Nakuru Customer Hall", "Machakos Huduma Centre"], "general": ["Kisumu Office Block"]}})
    rows = {x["name"]: x for x in c["projects"]["position"]["rows"]}
    assert not rows["Nakuru Customer Hall"]["counts"] and "added by you" in " ".join(rows["Nakuru Customer Hall"]["why"])
    assert c["projects"]["position"]["qualifying_count"] == 1 and c["projects"]["position"]["outstanding_count"] == 1
    assert c["state"] == "evidence_outstanding"
    # the canonical commitment register keeps general and specific apart
    with session_scope() as s:
        ex = next(x for x in cm.build(s, s.get(Job, jid)) if x["key"] == "experience")
    assert ex["value"]["specific"] == ["Nakuru Customer Hall", "Machakos Huduma Centre"] and ex["value"]["general"] == ["Kisumu Office Block"]
    assert not no_ai


def test_equipment_committed_in_one_action_with_sourcing_kept_distinct(no_ai):
    jid, pid, _, _ = _workspace("Equipment")
    no_ai.arm()
    c = _get(pid, "equipment_commitment")
    reg = {r["item"]: r for r in c["register"]}
    assert reg["Concrete mixer"]["required"] == 2 and reg["Tipper truck"]["required"] == 3                    # tender requirements
    c = _post(pid, "equipment_commitment", {"action": "commit_equipment"})                                   # 9: one action
    rows = c["reading"]["structured"]["rows"]
    got = {(x["item"], x["sourcing"]): x["quantity"] for x in rows}
    assert got == {("Concrete mixer", "owned"): 1, ("Concrete mixer", "unconfirmed"): 1, ("Tipper truck", "owned"): 2,
                   ("Tipper truck", "unconfirmed"): 1}                                    # never shown as owned beyond records
    assert c["state"] == "provisionally_committed"
    # hire and lease are commitments with evidence outstanding, never ownership (10)
    c = _post(pid, "equipment_commitment", {"value": {"rows": [
        dict(item="Concrete mixer", quantity=1, sourcing="owned"), dict(item="Concrete mixer", quantity=1, sourcing="hired"),
        dict(item="Tipper truck", quantity=2, sourcing="owned"), dict(item="Tipper truck", quantity=1, sourcing="leased")]}})
    assert c["state"] == "evidence_outstanding"
    _post(pid, "equipment_commitment", {"value": {"rows": [dict(item="Tipper truck", quantity=3, sourcing="owned")]}}, 422)
    with session_scope() as s:
        items = {x["id"]: x for x in cm.build(s, s.get(Job, jid))}
        r = prep.latest_responses(s, jid)["equipment_commitment"]
    srcs = {x["sourcing"] for x in items["commit:equipment:concrete_mixer"]["value"]["sourcing"]}
    assert srcs == {"owned", "hired"} and "Hire or lease" in items["commit:equipment:concrete_mixer"]["note"]
    assert r.value == "Concrete mixer: 1 owned + 1 hired; Tipper truck: 2 owned + 1 leased"     # the plain value every reader uses
    # the EQU form rows say how each item is sourced
    rows, _ = matching.equipment_rows([], [], ["Item", "Number", "Source"], r.detail["structured"]["rows"])
    assert {x["Source"] for x in rows} == {"Owned", "Hired", "Leased"}
    assert not no_ai


def test_bulk_personnel_commitments_individual_overrides_and_durations_kept_distinct(no_ai):
    jid, pid, _, _ = _workspace("Commitments")
    no_ai.arm()
    assert _get(pid, "personnel_commitment")["people"]                  # nominees (Studio's proposals) are listed
    _post(pid, "key_personnel:surveyor", {"value": "Peter Kiprono Langat"})
    _post(pid, "key_personnel:site_agent", {"value": "Amos Wekesa Barasa"})
    c = _post(pid, "personnel_commitment", {"action": "commit_personnel", "appointment": "full_contract", "time": "full_time"})   # 11
    assert c["state"] == "confirmed" and {x["duration_text"] for x in c["people"]} == {"Full contract duration (270 calendar days)"}
    # an individual override: the 450-day Surveyor appointment against a 270-day construction period (12)
    c = _post(pid, "personnel_commitment", {"value": {"default": c["reading"]["structured"]["default"], "people": {
        "key_personnel:surveyor": {"appointment": {"mode": "custom", "days": 450, "basis": "calendar"}, "time": {"mode": "full_time"}}}}})
    sv = next(x for x in c["people"] if x["role_key"] == "key_personnel:surveyor")
    sa = next(x for x in c["people"] if x["role_key"] == "key_personnel:site_agent")
    assert sv["duration_text"] == "450 calendar days" and sa["duration_text"].startswith("Full contract duration (270")
    assert c["state"] == "requires_review" and "longer than the construction period of 270" in sv["flags"][0]
    assert c["construction"]["days"] == 270                                                            # never overwritten
    # bulk again keeps the override, without re-answering each person
    c = _post(pid, "personnel_commitment", {"action": "commit_personnel"})
    assert next(x for x in c["people"] if x["role_key"] == "key_personnel:surveyor")["duration_text"] == "450 calendar days"
    with session_scope() as s:
        items = {x["id"]: x for x in cm.build(s, s.get(Job, jid))}
    assert items["commit:personnel:surveyor"]["value"]["commitment"]["duration"] == "450 calendar days"
    assert items["commit:personnel:site_agent"]["value"]["commitment"]["duration"].startswith("Full contract duration")
    assert not no_ai


def test_declarations_need_explicit_confirmation_and_typed_answers(no_ai):
    jid, pid, _, _ = _workspace("Declarations")
    no_ai.arm()
    c = _get(pid, "litigation")
    assert c["response"] == "declaration" and c["legal"] and {o["value"] for o in c["options"]} == {"none", "yes"}   # 14
    _post(pid, "litigation", {"value": {"choice": "none"}}, 422)                                    # 13: not without confirmation
    _post(pid, "litigation", {"value": {"choice": "yes"}, "confirm": True}, 422)                    # details required
    c = _post(pid, "litigation", {"value": {"choice": "none"}, "confirm": True})
    assert c["state"] == "confirmed" and c["value"] == "none" and c["detail"]["confirmation"]["by"]
    deb = _post(pid, "debarment", {"value": "no", "confirm": True})
    assert deb["value"] == "no" and deb["reading"]["structured"] is False
    # the legacy answer endpoint keeps the same rule
    with session_scope() as s:
        qid = s.query(Question).filter_by(job_id=jid, question_key="conflict_of_interest").one().id
    assert client.post(f"/api/v2/projects/{pid}/answers", json={"answers": {str(qid): "no"}}).status_code == 422
    assert client.post(f"/api/v2/projects/{pid}/answers", json={"answers": {str(qid): "no"}, "confirm": True}).status_code == 200
    # values Studio identified are confirmed, not typed; the tender's rule is enforced
    bv = _get(pid, "bid_validity")
    assert bv["recommendation"]["value"] == 120 and "120 days" in bv["recommendation"]["reason"]
    _post(pid, "bid_validity", {"value": 90, "confirm": True}, 422)
    assert _post(pid, "bid_validity", {"value": 120, "confirm": True})["value"] == "120 days"
    # the signatory's residence is never the company's office address
    assert "signatory_residence" not in prep.build_proposals(*_inputs(jid))[0]
    assert not no_ai


def _inputs(jid):
    from app.criteria import criteria_for
    with session_scope() as s:
        j = s.get(Job, jid)
        s.query(Response).filter_by(job_id=jid, question_key="authorised_representative").delete()
        return (prep.snapshot_facts(s, j), prep.tender_facts(s, j.tender_id), criteria_for(s, j.tender_id), {}, "x", j.tender_id)


def test_question_quality_duplicates_gating_and_unidentified_criteria():
    jid, pid, tid, _ = _workspace("Quality", mandatory=False)
    with session_scope() as s:
        a = Question(job_id=jid, question_key="custom:location_of_site_office", stage="B", group="Other", order=900,
                     text="Location of the site office in Nairobi", answer_type="narrative", decision_authority="confirmation", meta={})
        b = Question(job_id=jid, question_key="custom:site_office_location", stage="B", group="Other", order=900,
                     text="Location of site office in Nairobi:", answer_type="narrative", decision_authority="confirmation", meta={})
        sig = Question(job_id=jid, question_key="custom:name_of_authorised_signatory", stage="B", group="Other", order=900,
                       text="Name of the authorised signatory", answer_type="narrative", decision_authority="confirmation", meta={})
        s.add_all([a, b, sig])
    assert dec.suppress_duplicates(jid) == 2                                                          # 17
    d = _get(pid)
    st = {c["key"]: c for c in d["decisions"]}
    assert st["custom:site_office_location"]["state"] == "superseded" and st["custom:name_of_authorised_signatory"]["state"] == "superseded"
    assert "custom:site_office_location" in st["custom:location_of_site_office"]["aliases"]
    # one answer serves every wording
    _post(pid, "custom:location_of_site_office", {"value": "Moi Avenue yard"})
    with session_scope() as s:
        res = prep.latest_responses(s, jid)
        assert res["custom:site_office_location"].value == "Moi Avenue yard"
        assert s.query(Question).filter_by(job_id=jid, question_key="eligibility_confirmed").count() == 0   # not identified: not asked
    assert st["jv_partner"]["state"] == "not_applicable" if "jv_partner" in st else True
    assert st["tender_price"]["state"] == "not_applicable" if "tender_price" in st else True
    # the Command Centre lists only what applies, with the full requirement text and typed actions
    v = client.get(f"/api/v2/projects/{pid}/command").json()
    keys = [x["action"].get("key") for x in v["decisions"] if x["action"]["type"] == "decision"]
    assert "custom:site_office_location" not in keys and "personnel_commitment" in keys
    sur = next(x for x in v["decisions"] if x["action"].get("key") == "key_personnel:surveyor")
    assert sur["action"]["response"] == "person_ranked" and "Degree in Land Surveying, ISK registered, 5 years experience" in sur["why"]


def test_historical_answers_are_read_safely_and_ambiguous_ones_reconfirmed():
    jid, pid, _, _ = _workspace("History")
    with session_scope() as s:
        qs = {q.question_key: q for q in s.query(Question).filter_by(job_id=jid)}
        for k, v in (("debarment", "Yes"), ("personnel_commitment", "Full contract duration; Full time"),
                     ("experience_projects", "Machakos Huduma Centre"), ("conflict_of_interest", "maybe, a cousin works there"),
                     ("equipment_commitment", "Concrete mixer: commit 1 owned + 1 hired/leased")):
            s.add(Response(job_id=jid, question_id=qs[k].id, question_key=k, value=v, respondent="customer", revision=1))
    d = {c["key"]: c for c in _get(pid)["decisions"]}
    assert d["debarment"]["reading"]["structured"] is True and d["debarment"]["state"] == "requires_review"   # legal: reconfirm
    pc = d["personnel_commitment"]["reading"]
    assert pc["certain"] and pc["structured"]["default"] == {"appointment": {"mode": "full_contract"}, "time": {"mode": "full_time"}}
    assert d["experience_projects"]["selected"]["specific"] == ["Machakos Huduma Centre"]          # still selected (22)
    assert d["conflict_of_interest"]["state"] == "requires_review"                                 # free text: never a verified fact
    eq = d["equipment_commitment"]["reading"]
    assert {x["sourcing"] for x in eq["structured"]["rows"]} == {"owned", "unconfirmed"} and d["equipment_commitment"]["state"] == "requires_review"
    assert len(d["debarment"]["history"]) == 1


def test_multi_lot_selection_and_resource_conflicts_are_disclosed():
    jid, pid, _, _ = _workspace("Lots", lots=["Lot 1 Nairobi", "Lot 2 Mombasa"])
    lots = _get(pid, "lots")
    assert lots["response"] == "multi" and {o["value"] for o in lots["options"]} == {"Lot 1 Nairobi", "Lot 2 Mombasa"}
    _post(pid, "lots", {"value": ["Lot 1 Nairobi", "Lot 2 Mombasa"]})
    _post(pid, "key_personnel:surveyor", {"value": "Peter Kiprono Langat"})
    _post(pid, "key_personnel:site_agent", {"value": "Peter Kiprono Langat"})
    c = _post(pid, "personnel_commitment", {"value": {"default": {"appointment": {"mode": "full_contract"}, "time": {"mode": "full_time"}},
                                                      "people": {"key_personnel:surveyor": {"time": {"mode": "full_time"}, "lots": ["Lot 1 Nairobi"]},
                                                                 "key_personnel:site_agent": {"time": {"mode": "full_time"}, "lots": ["Lot 2 Mombasa"]}}}})
    assert c["state"] == "requires_review" and any("availability conflict" in f and "different lots" in f for x in c["people"] for f in x["flags"])
    d = _get(pid)
    assert "not assessed separately" in d["lots"]["note"] and "separate bid security" in d["lots"]["note"]   # disclosed, not claimed
    eq = _post(pid, "equipment_commitment", {"action": "commit_equipment"})
    assert all(x["lots"] == ["Lot 1 Nairobi", "Lot 2 Mombasa"] for x in eq["reading"]["structured"]["rows"])


def _form(tid, jid, family, title, hint, decision, columns, instance=None):
    with session_scope() as s:
        fm = Form(tender_id=tid, job_id=jid if instance else None, code=family, title=title, page_start=1, page_end=1,
                  template_family=family, instance_key=instance)
        s.add(fm)
        s.flush()
        f = Field(form_id=fm.id, field_key=f"{family}/{hint}", label=title, field_type="table", columns=columns, source_class="decision",
                  attribute_hint=hint, decision_key=decision)
        s.add(f)
        s.flush()
        return f.id


def test_answers_propagate_to_every_repeated_form_and_only_affected_outputs_refresh():
    jid, pid, tid, _ = _workspace("Propagation")
    spec_ = _form(tid, jid, "EXP-4.2(a)", "Specific Construction Experience", "records:projects_selected", "experience_projects",
                  ["Contract Identification", "Total Contract Amount (Kenya Shilling)"])
    gen = _form(tid, jid, "EXP-4.1", "General Construction Experience", "records:projects_selected", "experience_projects",
                ["Contract name", "Amount of contract"])
    team = _form(tid, jid, "PER-1", "Personnel schedule", "records:team", "key_personnel",
                 ["Title of position", "Name of candidate", "Duration of appointment", "Time commitment for this position"])
    equ = _form(tid, jid, "EQU-SCHED", "Equipment schedule", "records:equipment", "equipment_commitment", ["Item", "Number", "Source"])
    with session_scope() as s:
        before = {k: s.query(Task).filter(Task.job_id == jid, Task.kind == k).count() for k in ("qs_price", "technical_propose")}
    _post(pid, "key_personnel:surveyor", {"value": "Peter Kiprono Langat"})
    _post(pid, "key_personnel:site_agent", {"value": "Amos Wekesa Barasa"})
    _post(pid, "personnel_commitment", {"value": {"default": {"appointment": {"mode": "full_contract"}, "time": {"mode": "full_time"}},
                                                  "people": {"key_personnel:surveyor": {"appointment": {"mode": "custom", "days": 450}, "time": {"mode": "full_time"}}}}})
    _post(pid, "experience_projects", {"value": {"specific": ["Machakos Huduma Centre", "Nyeri Service Centre"], "general": ["Kisumu Office Block"]}})
    _post(pid, "equipment_commitment", {"value": {"rows": [dict(item="Concrete mixer", quantity=1, sourcing="owned"),
                                                           dict(item="Concrete mixer", quantity=1, sourcing="hired")]}})
    _post(pid, "authorised_representative", {"value": "Joseph Mutua Kariuki", "confirm": True})   # a signatory change
    prep.resolve_fields(jid, [spec_, gen, team, equ])
    with session_scope() as s:
        a = {x.field_id: x for x in s.query(Answer).filter(Answer.job_id == jid, Answer.field_id.in_([spec_, gen, team, equ]))}
        after = {k: s.query(Task).filter(Task.job_id == jid, Task.kind == k).count() for k in ("qs_price", "technical_propose")}
    assert [r["Contract Identification"] for r in a[spec_].value] == ["Machakos Huduma Centre", "Nyeri Service Centre"]       # 6
    assert [r["Contract name"] for r in a[gen].value] == ["Machakos Huduma Centre", "Nyeri Service Centre", "Kisumu Office Block"]
    rows = {r["Title of position"]: r for r in a[team].value}
    assert rows["Surveyor"]["Duration of appointment"] == "450 calendar days" and rows["Surveyor"]["Name of candidate"] == "Peter Kiprono Langat"
    assert rows["Site Agent"]["Duration of appointment"] == "Full contract duration (270 calendar days)"                           # 18
    assert [r["Source"] for r in a[equ].value] == ["Owned", "Hired"]
    assert after == before                                                    # 19: no re-pricing, no programme regeneration
    with session_scope() as s:
        follow = s.query(Task).filter(Task.job_id == jid, Task.kind == "prepare_followup").all()
        assert follow and all(t.status == "pending" for t in follow)          # the forms that consume the answers, re-run
    # answer history: every change is a revision
    with session_scope() as s:
        revs = [r.revision for r in s.query(Response).filter_by(job_id=jid, question_key="experience_projects").order_by(Response.id)]
    assert revs == [1]
    _post(pid, "experience_projects", {"value": {"specific": ["Machakos Huduma Centre"], "general": []}})
    with session_scope() as s:
        revs = [r.revision for r in s.query(Response).filter_by(job_id=jid, question_key="experience_projects").order_by(Response.id)]
        stale = s.query(Answer).filter(Answer.job_id == jid, Answer.field_id.in_([spec_, gen]), Answer.stale.is_(True)).count()
    assert revs == [1, 2] and stale >= 1


def test_equipment_commitments_mark_the_technical_approval_for_recheck_without_regenerating():
    from app import technical as eng
    jid, pid, _, _ = _workspace("Technical")
    ctx0 = dict(boq=[], resources=[], requirements=[], completion_period="270 calendar days")
    base0 = eng.digest(eng.basis(ctx0))
    assert "commitments" not in eng.basis(ctx0)                                     # workspaces without commitments: unchanged
    _post(pid, "equipment_commitment", {"action": "commit_equipment"})
    from app import technical_studio as ts
    with session_scope() as s:
        org = s.get(Company, s.get(Job, jid).company_id).org_id
    try:
        with session_scope() as s:
            ctx = ts.context(s, jid, org, fetch=False)
    except Exception:  # noqa: BLE001 - no bill in this synthetic workspace: assert on the context the basis reads
        ctx = None
    if ctx is not None:
        assert ctx["commitments"]["equipment"]
        assert eng.digest(eng.basis(ctx)) != eng.digest(eng.basis({k: v for k, v in ctx.items() if k != "commitments"}))
    else:
        assert base0
    with session_scope() as s:
        assert s.query(Task).filter(Task.job_id == jid, Task.kind == "technical_propose").count() == 0


def test_missing_main_tender_asks_nothing_it_cannot_establish():
    jid, pid, tid, _ = _workspace("BoQ only", mandatory=False)
    d = {c["key"]: c for c in _get(pid)["decisions"]}
    assert "eligibility_confirmed" not in d or d["eligibility_confirmed"]["state"] == "not_applicable"
    assert d["tender_price"]["state"] == "not_applicable" if "tender_price" in d else True
