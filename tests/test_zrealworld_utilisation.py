"""Real-world qualification A2: Studio's information-utilisation register classifies every Company Master record from
Studio's own provenance - used, located awaiting the customer, available but unused (Studio's defect), not chosen, not
asked, excluded - without deciding any answer."""
import tests.test_pipeline  # noqa: F401
from app import auth
from app.db import session_scope
from app.models import Answer, Company, CompanyFact, Field, Form, Job, Membership, Tender, User


def _org():
    email = "utilisation@realworld.example"
    if not auth.authenticate(email, "utilisation-pw"):
        auth.create_owner(email, "utilisation-pw", "Utilisation", "Utilisation Office")
    with session_scope() as s:
        return s.query(Membership).join(User, Membership.user_id == User.id).filter(User.email == email).one().org_id


def test_register_classifies_every_company_record():
    from app import utilisation
    org = _org()
    with session_scope() as s:
        co = Company(org_id=org, name="Utilisation Builders Ltd")
        t = Tender(org_id=org, title="Utilisation tender", reference="U-1", version=1, status="analysed")
        s.add_all([co, t])
        s.flush()
        F = lambda **k: CompanyFact(company_id=co.id, version=1, value_type="text", **k)  # noqa: E731
        name = F(entity_type="company", entity_name="Utilisation Builders Ltd", attribute="legal_name", value="Utilisation Builders Ltd", document_id=7, page=2)
        tel = F(entity_type="company", entity_name="Utilisation Builders Ltd", attribute="telephone", value="+254 700 000 000", document_id=7, page=3)
        miss = F(entity_type="company", entity_name="Utilisation Builders Ltd", attribute="contact_person", value="Name of contact person not found")
        old = F(entity_type="company", entity_name="Utilisation Builders Ltd", attribute="email", value="old@x", superseded_in=2)
        cert = F(entity_type="certificate", entity_name="NCA Building Works", attribute="certificate_number", value="1/B/1", document_id=7, page=44)
        p1 = F(entity_type="person", entity_name="Jane Engineer", attribute="qualification", value="BSc", document_id=7, page=90)
        p2 = F(entity_type="person", entity_name="John Other", attribute="qualification", value="Dip", document_id=7, page=91)
        eq = F(entity_type="equipment", entity_name="Tower crane", attribute="model", value="TC5610")
        s.add_all([name, tel, miss, old, cert, p1, p2, eq])
        fm = Form(tender_id=t.id, code="ELI-1.1", title="Tenderer Information Form", status="active", page_start=1, page_end=1)
        per = Form(tender_id=t.id, code="PER-2", title="Resume", status="active", template_family="PER-2", page_start=2, page_end=2)
        s.add_all([fm, per])
        s.flush()
        f_name = Field(form_id=fm.id, order=0, field_key="eli/name", label="Tenderer's legal name", field_type="text", source_class="company", attribute_hint="company.legal_name")
        f_tel = Field(form_id=fm.id, order=1, field_key="eli/tel", label="Telephone", field_type="text", source_class="company", attribute_hint="company.telephone")
        f_q = Field(form_id=per.id, order=0, field_key="per/q", label="Qualifications", field_type="text", source_class="company", attribute_hint="person.qualification")
        s.add_all([f_name, f_tel, f_q])
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=1.0, office={})
        s.add(j)
        s.flush()
        s.add_all([Answer(job_id=j.id, field_id=f_name.id, value="Utilisation Builders Ltd", status="populated", source_refs=[f"fact:{name.id}"]),
                   Answer(job_id=j.id, field_id=f_tel.id, value=None, status="missing_evidence", source_refs=[]),
                   Answer(job_id=j.id, field_id=f_q.id, value="BSc", status="populated", source_refs=[f"fact:{p1.id}"])])
        s.flush()
        ids = dict(name=name.id, tel=tel.id, miss=miss.id, old=old.id, cert=cert.id, p1=p1.id, p2=p2.id, eq=eq.id)
        plan = {"items": [{"label": "MR4", "outputs": [{"kind": "original", "state": "customer", "title": "NCA certificate",
                                                         "why": "a certified copy is required", "source": {"document_id": 7, "pages": [44, 44]}}]}]}
        r = utilisation.register(s, j.id, plan)
    st = {x["id"]: x["status"] for x in r["facts"]}
    assert st[ids["name"]] == "used" and st[ids["p1"]] == "used"
    assert st[ids["tel"]] == "available_unused"            # held, asked for, left open: Studio's defect
    assert st[ids["miss"]] == st[ids["old"]] == "excluded"  # 'not found' placeholders and superseded records never count
    assert st[ids["cert"]] == "located_awaiting_customer"   # found, but the tender needs a certified copy from the customer
    assert st[ids["p2"]] == "not_selected"                  # another person was proposed
    assert st[ids["eq"]] == "not_requested"                 # this tender asks for no equipment
    assert r["rate"] == round(3 / 4, 3)


def test_agent_activity_says_what_studio_is_doing_and_what_is_ready():
    """D1: on every workspace page the customer sees what Studio is reading, thinking about, processing and checking,
    what is ready for review, and Studio's own failures as Studio's - from Studio's own task records."""
    from datetime import datetime, timezone
    from app import activity
    from app.models import QsRun, Task
    org = _org()
    with session_scope() as s:
        co = Company(org_id=org, name="Activity Builders Ltd")
        t = Tender(org_id=org, title="Activity tender", reference="A-1", version=1, status="analysed")
        s.add_all([co, t])
        s.flush()
        j = Job(company_id=co.id, tender_id=t.id, company_master_version=1, tender_version=1, spend_limit_usd=1.0, office={})
        s.add(j)
        s.flush()
        s.add_all([Task(job_id=j.id, kind="ingest_tender", status="running", progress="Reading page 12 of 330", started_at=datetime.now(timezone.utc)),
                   Task(job_id=j.id, kind="submission_compile", status="running", progress="Checking the rendered pages"),
                   Task(job_id=j.id, kind="technical_propose", status="pending"),
                   Task(job_id=j.id, kind="qs_price", status="failed", error="engine unreachable"),
                   QsRun(job_id=j.id, rate_book_id=1, document_id=1, status="completed", summary={"by_status": {"none": 3}}, total=10.0)])
        s.flush()
        a = activity.job_activity(s, j)
    assert [x["stage"] for x in a["now"]] == ["thinking", "checking", "reading"]
    assert a["problems"] and "not missing information from you" in a["problems"][0]["detail"]
    assert any("3 line(s) still need a rate" in r["detail"] for r in a["ready"]) and a["busy"]
