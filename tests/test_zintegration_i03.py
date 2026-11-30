"""Integration I03: qualification packages - a CV per person named for a required role, from that company's own
records, placed with the role; two companies bidding the same tender never share people."""
from app import submission as sub
from app.db import session_scope
from app.models import Company, CompanyFact, Entity, EntityAlias, Job, Question, Response, Tender
from tests.test_znyamache_forms import _own_org


def _bidder(org, tid, company, person, named):
    with session_scope() as s:
        c = Company(org_id=org, name=company)
        s.add(c)
        s.flush()
        e = Entity(company_id=c.id, kind="person", key=person.lower(), name=person)
        s.add(e)
        s.flush()
        s.add(EntityAlias(entity_id=e.id, name=person, norm=person.lower()))
        s.add(CompanyFact(company_id=c.id, version=1, entity_type="person", entity_name=person, attribute="position",
                          value="Site Agent", review_status="verified"))
        j = Job(company_id=c.id, tender_id=tid, company_master_version=1, tender_version=1, spend_limit_usd=5.0, office={})
        s.add(j)
        s.flush()
        q = Question(job_id=j.id, question_key="key_personnel:site_agent", stage="B", group="test", text="Site agent",
                     answer_type="text", decision_authority="customer")
        s.add(q)
        s.flush()
        s.add(Response(job_id=j.id, question_id=q.id, question_key="key_personnel:site_agent", value=named))
        return j.id


def test_i03_cv_per_named_person_without_cross_company_contamination():
    org = _own_org("i03@bidders.example")
    with session_scope() as s:
        t = Tender(org_id=org, title="Shared tender", reference="I03", version=1, status="analysed")
        s.add(t)
        s.flush()
        tid = t.id
    a = _bidder(org, tid, "Alpha Builders Ltd", "Wanjiru Mumbi Kariuki", "Wanjiru Mumbi Kariuki")
    # Beta names Alpha's person: Beta's records do not hold her, so no CV is produced (never borrowed)
    b = _bidder(org, tid, "Beta Contractors Ltd", "Otieno Ochieng Odhiambo", "Wanjiru Mumbi Kariuki")
    data = {"requirements": [{"key": "req-pm", "category": "personnel", "subject": "Site Agent", "label": "Personnel · Site Agent"}]}
    cv_a = sub.cv_inputs(a, org, data)
    assert len(cv_a) == 1 and cv_a[0]["key"] == "cv-site_agent" and cv_a[0]["pdf"][:5] == b"%PDF-"
    assert cv_a[0]["source"]["requirement_keys"] == ["req-pm"] and "Wanjiru" in cv_a[0]["title"]
    assert sub.cv_inputs(b, org, data) == []


def test_i03_roles_reconcile_without_merging_distinct_roles():
    from app.preparation import same_role
    assert same_role("Site Agent", "Site agent (civil works)") and same_role("Quantity Surveyor", "QS")
    assert not same_role("Site Agent", "Site Engineer") and not same_role("Electrical Engineer", "Mechanical Engineer")


def test_form_codes_route_even_when_the_family_is_a_bare_word():
    # PAVICON acceptance: forms coded 'FORMFIN-3.1' with family 'FIN' were keyed 'formfin31', so FIN-3.x, EXP-4.x and
    # ELI-1.1 were never routed to the requirements that call for them (left in the general forms section)
    from app.form_register import canonical
    assert canonical("FORMFIN-3.1", "Financial Situation", "FIN") == "FIN-3.1"
    assert canonical("FORMEXP-4.2(a)", "Specific Construction Experience", "experience") == "EXP-4.2(a)"
    assert canonical("FORMELI-1.1", "Tenderer Information Form", "ELI") == "ELI-1.1"
    assert canonical("PER-2#site_agent", "Resume", "PER") == "PER-2"
