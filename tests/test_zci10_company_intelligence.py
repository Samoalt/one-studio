"""CI10 - company intelligence integrity, equipment and organograms (deterministic synthetic fixtures, mock model).

Every company, person, plate and invoice below is invented. The defects reproduced are the ones the live Deluxe
Ventures qualification showed (documents read, yet the equipment inventory and the tender assessment did not update or
fell back to zero); no private document or customer record is used or committed."""
import re

import pymupdf
import pytest

import tests.test_pipeline  # noqa: F401  (signs the shared client in)
from app import contribution
from app import decisions as dec
from app import equipment as eqp
from app import evidence_intel as ei
from app import extraction, llm
from app import organogram as og
from app import preparation as prep
from app import technical_studio as ts
from app.db import session_scope
from app.models import Answer, Company, CompanyFact, Criterion, Document, Job, Response, Task, Tender
from app.worker import run_pending
from tests.test_pipeline import client
from tests.test_vault_evidence import _onboard
from tests.test_zux09_decisions import _form, _get, _post, _workspace

PROFILE = """legal_name: Kilima Works Ltd
EQUIPMENT: TATA LPK 1613 Tipper | quantity=2 | ownership=owned
EQUIPMENT: Generator 45 kVA | quantity=4 | ownership=owned
EQUIPMENT: Concrete mixer 0.3 m3 | quantity=2 | ownership=owned
PERSON: Hellen Wambui Kamau | role=Project Manager | qualification=BSc Civil Engineering | years_experience=14
PERSON: Brian Otieno Ouma | role=Site Agent | qualification=Diploma in Building Construction | years_experience=9 | reports_to=Hellen Wambui Kamau
PERSON: Mercy Atieno Were | role=Witness to the declaration
"""
INVOICE = "TAX INVOICE INV-77 from Mjengo Plant Supplies\nEQUIPMENT: Concrete mixer 0.3 m3 | quantity=1 | invoice_number=INV-77 | supplier=Mjengo Plant Supplies\n"


def _org(cid):
    with session_scope() as s:
        return s.get(Company, cid).org_id


def _job(cid, criteria):
    with session_scope() as s:
        c = s.get(Company, cid)
        t = Tender(org_id=c.org_id, title="Construction of a synthetic market (CI10)")
        s.add(t)
        s.flush()
        for subj, req, q in criteria:
            s.add(Criterion(tender_id=t.id, category="equipment", subject=subj, requirement=req, rule={"quantity": q}, page=9))
        j = Job(company_id=cid, tender_id=t.id, company_master_version=c.master_version, tender_version=1, spend_limit_usd=1.0)
        s.add(j)
        s.flush()
        return j.id


def _equipment(jid, org):
    return {r["subject"]: r for r in ei.assess(jid, org)["rows"] if r.get("category") == "equipment"}


def _upload(cid, name, text):
    client.post(f"/companies/{cid}/documents", files=[("files", (name, text.encode(), "text/plain"))])
    run_pending()


def _facts(cid, **kw):
    with session_scope() as s:
        return s.query(CompanyFact).filter_by(company_id=cid, superseded_in=None, **kw).count()


def _doc(cid, name):
    with session_scope() as s:
        d = s.query(Document).filter_by(owner_type="company", owner_id=cid, filename=name).one()
        s.expunge(d)
        return d


class _Calls(list):
    """Counts the company-fact extraction calls; can fail chosen batches the way a cut-off answer fails."""

    def __init__(self, mp, fail=None):
        super().__init__()
        real = llm.call

        def call(**kw):
            if kw.get("name") == "company_facts":
                self.append(kw["user"])
                if fail and fail(kw["user"], len(self)):
                    raise fail.exc if hasattr(fail, "exc") else llm.LLMError("company_facts failed after retries: Unterminated string")
            return real(**kw)
        mp.setattr(llm, "call", call)


def _register_doc(n, start=0):
    return "\f".join(f"ASSET REGISTER page {k + 1}\nEQUIPMENT: Water pump WP-{start + k} | quantity=1 | serial_number=WPSN{start + k:04d}\n"
                     + "Inventory notes. " * 560 for k in range(n))


# ------------------------------------------------------------------ persistence: enrich, never reset (AC 1-3)
def test_new_documents_enrich_and_a_failing_batch_never_loses_or_repeats_the_others(monkeypatch):
    cid = _onboard([("profile.txt", PROFILE)])
    before = _facts(cid)
    eq_before = _facts(cid, entity_type="equipment")
    # a dense register: one of its batches comes back cut off (deterministic - the same on every retry)
    calls = _Calls(monkeypatch, fail=lambda user, n: user.count("=== DOCUMENT") > 1 and "WP-2" in user)
    _upload(cid, "asset-register.txt", _register_doc(6))
    pumps = [u for u in calls if "WP-" in u]
    assert _facts(cid, entity_type="equipment") == eq_before + 12                     # every pump, two facts each
    assert _facts(cid) >= before + 12                                                 # 1: enriched, nothing replaced
    with session_scope() as s:
        assert all(f.superseded_in is None for f in s.query(CompanyFact).filter_by(company_id=cid).all())
        t = s.query(Task).filter_by(kind="ingest_company").order_by(Task.id.desc()).first()
        assert t.status == "completed" and t.attempts == 1                             # no whole-task retry
    # the first batch was read once: a later failure never repeats completed batches (3)
    assert sum(1 for u in pumps if "WP-0" in u) == 1
    d = _doc(cid, "asset-register.txt")
    assert d.status == "facts_extracted" and len(d.ingest["done_pages"]) == 6


def test_a_page_that_cannot_be_read_is_recorded_and_the_inventory_is_never_reset(monkeypatch):
    cid = _onboard([("profile.txt", PROFILE)])
    jid = _job(cid, [("Generator", "Generator: 2No", 2), ("Concrete mixer", "Concrete mixer: 2No", 2)])
    org = _org(cid)
    eq0 = {k: v["quantities"]["inventory"] for k, v in _equipment(jid, org).items()}
    assert eq0 == {"Generator": 4, "Concrete mixer": 2}
    _Calls(monkeypatch, fail=lambda user, n: "WP-1" in user)                           # page 2 fails however it is cut
    _upload(cid, "register-2.txt", _register_doc(3))
    d = _doc(cid, "register-2.txt")
    assert d.status == "facts_partial" and list(d.ingest["failed_pages"]) == ["2"] and "could not be read" in d.error
    assert {k: v["quantities"]["inventory"] for k, v in _equipment(jid, org).items()} == eq0   # 2: never reset
    assert _facts(cid, entity_type="equipment", entity_name="Water pump WP-0") == 2
    assert _facts(cid, entity_type="equipment", entity_name="Water pump WP-2") == 2


def test_a_stopped_provider_keeps_the_read_pages_and_the_next_run_reads_only_the_rest(monkeypatch):
    cid = _onboard([("profile.txt", PROFILE)])

    class Stop:
        exc = llm.ProviderUnavailable("funding", "credit exhausted")

        def __call__(self, user, n):
            return "WP-2" in user
    calls = _Calls(monkeypatch, fail=Stop())
    _upload(cid, "register-3.txt", _register_doc(4))
    d = _doc(cid, "register-3.txt")
    assert d.status not in ("facts_extracted", "facts_partial") and d.ingest["done_pages"] == [1, 2]
    assert _facts(cid, entity_name="Water pump WP-0") == 2                             # kept after the stop
    monkeypatch.undo()
    calls = _Calls(monkeypatch)
    from app import extraction as ex
    ex.ingest_company(cid)
    assert calls and not any("WP-0" in u or "WP-1" in u for u in calls)               # only the unread pages
    assert _doc(cid, "register-3.txt").status == "facts_extracted"
    assert _facts(cid, entity_name="Water pump WP-3") == 2 and _facts(cid, entity_name="Water pump WP-0") == 2


def test_an_answer_that_may_have_been_cut_short_is_read_again_in_parts(monkeypatch):
    cid = _onboard([("profile.txt", PROFILE)])
    monkeypatch.setattr(extraction, "FACT_SATURATION", 3)
    calls = _Calls(monkeypatch)
    _upload(cid, "register-4.txt", _register_doc(2, start=50))
    assert len([u for u in calls if "WP-5" in u]) == 3                                 # the pair, then each page
    assert _facts(cid, entity_type="equipment", entity_name="Water pump WP-50") == 2   # never stored twice


# ------------------------------------------------------------------ equipment identity (AC 4-8)
def test_repeated_invoices_distinct_assets_conflicts_and_multi_item_invoices():
    cid = _onboard([("profile.txt", PROFILE)])
    jid = _job(cid, [("Concrete mixer", "Concrete mixer: 3No", 3), ("Tipper truck", "Tipper truck: 3No", 3),
                     ("Pump", "Water pump: 1No", 1), ("Compressor", "Air compressor: 1No", 1), ("Poker vibrator", "Poker vibrator: 2No", 2)])
    org = _org(cid)
    _upload(cid, "invoice-INV-77-copy1.txt", INVOICE)
    _upload(cid, "invoice-INV-77-copy2-highlighted.txt", INVOICE.replace("TAX INVOICE", "TAX INVOICE (highlighted)"))
    _upload(cid, "invoice-INV-77-scan.txt", INVOICE.replace("Concrete mixer 0.3 m3", "Lister concrete mixer 0.3 m3"))
    mixer = _equipment(jid, org)["Concrete mixer"]["quantities"]
    assert mixer["inventory"] == 2 and mixer["purchased"] == 1                         # 4: copies are one purchase
    # 7: a multi-item invoice gives every item
    _upload(cid, "invoice-INV-90.txt", "TAX INVOICE INV-90\n" + "".join(
        f"EQUIPMENT: {n} | quantity={q} | invoice_number=INV-90\n" for n, q in
        (("Submersible water pump 3 inch", 1), ("Air compressor 185 cfm", 1), ("Poker vibrator 38 mm", 2))))
    rows = _equipment(jid, org)
    assert rows["Pump"]["quantities"]["inventory"] == 1 and rows["Compressor"]["quantities"]["inventory"] == 1
    assert rows["Poker vibrator"]["quantities"]["inventory"] == 2
    # 5, 6: logbooks identify two tippers; the same plate in another document is the same asset, a different engine
    # number for it is a conflict to review
    _upload(cid, "logbook-KBX123A.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: TATA LPK 1613 Tipper KBX 123A | registration_number=KBX 123A | engine_number=EN111 | registered_owner=Kilima Works Ltd\n")
    _upload(cid, "logbook-KBY456B.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: TATA LPK 1613 Tipper KBY 456B | registration_number=KBY 456B | engine_number=EN222 | registered_owner=Kilima Works Ltd\n")
    _upload(cid, "insurance-KBX123A.txt", "MOTOR INSURANCE SCHEDULE\nEQUIPMENT: Tipper truck KBX123A | registration_number=KBX123A | engine_number=EN999\n")
    tip = _equipment(jid, org)["Tipper truck"]
    assert tip["quantities"]["inventory"] == 2 and tip["quantities"]["compatible"] == 2   # 2 plates (the list's 2 are them)
    assert tip["quantities"]["evidenced"] == 2                                          # registered ownership
    assert any("2 different engine numbers" in c["note"] and "EN111" in c["note"] for c in tip["equipment_match"]["conflicts"])
    assert "engine numbers" in tip["note"]
    with session_scope() as s:
        reg = eqp.register(s, cid)
    kbx = next(a for a in reg["assets"] if a["ids"]["registration"] == "KBX123A")
    assert set(kbx["evidence"]) >= {"registered_ownership"} and len({x["filename"] for x in kbx["sources"]}) == 2


def test_certified_markings_and_evidence_classes_are_kept_on_the_sources():
    cid = _onboard([("profile.txt", PROFILE)])
    _upload(cid, "hire-agreement-roller.txt", "PLANT HIRE AGREEMENT\nCERTIFIED TRUE COPY OF THE ORIGINAL\n"
                                              "EQUIPMENT: BOMAG roller 10 tonnes | quantity=1 | ownership=hired | supplier=Uplands Plant Hire\n")
    with session_scope() as s:
        reg = eqp.register(s, cid)
    roller = next(r for r in reg["aggregates"] if "roller" in r["name"].lower())
    assert roller["evidence"] == ["hire"] and roller["sources"][0]["certified"] is True
    assert roller["capacity"][0][:2] == ("mass", 10.0)


def test_a_scanned_page_nothing_could_be_read_from_is_marked_unreadable_never_a_success():
    cid = _onboard([("profile.txt", PROFILE)])
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 72), "EQUIPMENT: Hoist 500 kg | quantity=1 | ownership=owned")
    p2 = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 60), 0)
    pix.clear_with(200)
    p2.insert_image(pymupdf.Rect(72, 72, 400, 400), pixmap=pix)
    client.post(f"/companies/{cid}/documents", files=[("files", ("logbook-scan.pdf", doc.tobytes(), "application/pdf"))])
    run_pending()
    d = _doc(cid, "logbook-scan.pdf")
    assert d.ingest["unreadable_pages"] == {"2": "scanned image: visual reading is not available here"}
    c = d.ingest["contribution"]
    assert c["unreadable_pages"] and c["new_facts"] >= 1                               # page 1 read, page 2 reported
    assert "[unreadable" not in " ".join(d.pages)                                      # no marker passed on as text
    # a document that is only scans: nothing recovered is said plainly
    only = pymupdf.open()
    only.new_page().insert_image(pymupdf.Rect(72, 72, 400, 400), pixmap=pix)
    client.post(f"/companies/{cid}/documents", files=[("files", ("receipt-scan.pdf", only.tobytes(), "application/pdf"))])
    run_pending()
    c = _doc(cid, "receipt-scan.pdf").ingest["contribution"]
    assert c["nothing_recovered"] is True and c["new_facts"] == 0
    page = client.get(f"/companies/{cid}").text
    assert "Nothing could be read from this document" in page


# ------------------------------------------------------------------ specification-aware matching (AC 9-10)
def test_inventory_and_qualifying_quantities_stay_distinct_and_specifications_decide():
    cid = _onboard([("profile.txt", PROFILE + "EQUIPMENT: Isuzu FVZ tipper | tare_weight=8 tonnes | quantity=1\n")])
    jid = _job(cid, [("Generator 100 kVA", "Generator (minimum 100 kVA): 1No", 1), ("Generator", "Generator: 2No", 2),
                     ("Concrete mixer 5 m3", "Concrete mixer 5 m3: 1No", 1), ("Tipper truck 10 tonnes", "Tipper truck 10 tonnes: 2No", 2)])
    rows = _equipment(jid, _org(cid))
    g = rows["Generator 100 kVA"]
    assert g["quantities"]["inventory"] == 4 and g["quantities"]["compatible"] == 0 and g["status"] not in ei.SATISFIED  # 10
    assert "45 kVA does not meet 100 kVA" in g["note"] and "4 of this type on record" in g["note"]                      # 9
    assert rows["Generator"]["quantities"]["compatible"] == 4                         # the same inventory qualifies here
    mx = rows["Concrete mixer 5 m3"]["quantities"]
    assert mx["inventory"] == 2 and mx["compatible"] == 0 and mx["incompatible"] == 2
    tp = rows["Tipper truck 10 tonnes"]
    assert tp["quantities"]["inventory"] == 3 and tp["quantities"]["compatible"] == 0 and tp["quantities"]["unknown"] == 3
    assert "tare weight is not payload" in tp["note"]                                  # tare weight is not payload
    assert "1613" not in str([c for r in eqp.capacities("TATA LPK 1613 Tipper") for c in r])  # a model number is not a size
    assert eqp.capacities("0.3 m³ drum") == [("volume", 0.3, "0.3 m³")]
    assert eqp.spec_check(eqp.requirement("Generator 45 kVA"), dict(capacity=eqp.capacities("Gen-set 60kVA")))[0] == "compatible"


# ------------------------------------------------------------------ assessment, commitments, forms (AC 11-13)
def test_new_evidence_updates_the_assessment_and_commitments_survive_uploads_and_fill_the_forms():
    jid, pid, tid, cid = _workspace("Evidence Flow")
    org = _org(cid)
    _post(pid, "equipment_commitment", {"value": {"rows": [dict(item="Tipper truck", quantity=2, sourcing="owned"),
                                                           dict(item="Tipper truck", quantity=1, sourcing="hired"),
                                                           dict(item="Concrete mixer", quantity=1, sourcing="owned"),
                                                           dict(item="Concrete mixer", quantity=1, sourcing="leased")]}})
    with session_scope() as s:
        committed = prep.latest_responses(s, jid)["equipment_commitment"].id
    tip0 = _equipment(jid, org)["Tipper truck"]["quantities"]
    _upload(cid, "logbook-KCA111A.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: Tipper truck KCA 111A | registration_number=KCA 111A | registered_owner=Evidence Flow Builders Ltd\n")
    _upload(cid, "logbook-KCB222B.txt", "MOTOR VEHICLE LOGBOOK\nEQUIPMENT: Tipper truck KCB 222B | registration_number=KCB 222B | registered_owner=Evidence Flow Builders Ltd\n")
    tip1 = _equipment(jid, org)["Tipper truck"]["quantities"]
    assert tip1["evidenced"] == 2 and tip0["evidenced"] == 0                           # 11: the assessment moved
    with session_scope() as s:
        r = prep.latest_responses(s, jid)["equipment_commitment"]
        assert r.id == committed and len(r.detail["structured"]["rows"]) == 4          # 12: the commitment survived
    c = _get(pid, "equipment_commitment")
    reg = {x["item"]: x for x in c["register"]}
    assert reg["Tipper truck"]["evidenced"] == 2 and reg["Tipper truck"]["committed_quantity"] == 3
    equ = _form(tid, jid, "EQU-SCHED", "Equipment schedule", "records:equipment", "equipment_commitment", ["Item", "Number", "Source"])
    prep.resolve_fields(jid, [equ])
    with session_scope() as s:
        a = s.query(Answer).filter_by(job_id=jid, field_id=equ).one()
    assert [r_["Source"] for r_ in a.value] == ["Owned", "Hired", "Owned", "Leased"]  # 13: the forms carry the commitments
    # the contribution of the logbook shows the coverage change for this workspace
    d = _doc(cid, "logbook-KCB222B.txt")
    j = next(x for x in d.ingest["contribution"]["jobs"] if x["job_id"] == jid)
    assert j["equipment"]["Tipper truck"]["after"]["evidenced"] == 2 and j["equipment"]["Tipper truck"]["before"]["evidenced"] == 1


# ------------------------------------------------------------------ the Technical Agent consumes the sourcing (AC 14)
def test_technical_hire_proposals_consume_structured_sourcing():
    rows = [dict(subject="Concrete mixer", quantities=dict(required=2, claimed=2, evidenced=2), detail=dict(required=2, compatible=2, evidenced=2)),
            dict(subject="Tipper truck", quantities=dict(required=3, claimed=1, evidenced=1), detail=dict(required=3, compatible=1, evidenced=1)),
            dict(subject="Roller", quantities=dict(required=1, claimed=0, evidenced=0), detail=dict(required=1, compatible=0, evidenced=0)),
            dict(subject="Generator", quantities=dict(required=2, claimed=0, evidenced=0), detail=dict(required=2, compatible=0, evidenced=0))]
    ctx = dict(equipment_rows=rows, resources=[], commitments=dict(equipment=[
        dict(item="Concrete mixer", quantity=2, sourcing="owned"),
        dict(item="Tipper truck", quantity=1, sourcing="owned"), dict(item="Tipper truck", quantity=2, sourcing="hired", lots=["Lot 1"]),
        dict(item="Roller", quantity=1, sourcing="unconfirmed")]))
    out = {x["id"]: x for x in ts.hire_resources(ctx)}
    assert not any("concrete" in k for k in out)                                       # owned, evidenced, committed: no hire
    hire = out["proposed:hire-tipper-truck"]
    assert hire["committed"] and hire["quantity"] == 2 and "not yet confirmed availability" in hire["basis"]
    assert "proposed:hire-tipper-truck-more" not in out                                 # 1 owned + 2 committed hire = 3
    assert out["proposed:hire-roller"]["quantity"] == 1 and not out["proposed:hire-roller"].get("committed")
    assert out["proposed:hire-generator"]["quantity"] == 2                             # no commitment: the evidence decides
    # cross-lot: the same owned units committed to two lots at once is flagged
    flags = dec.equipment_lot_conflicts([dict(item="Concrete mixer", inventory=2, compatible=2, committed=[
        dict(item="Concrete mixer", quantity=2, sourcing="owned", lots=["Lot 1"]), dict(item="Concrete mixer", quantity=2, sourcing="owned", lots=["Lot 2"])])])
    assert flags and "cannot serve two lots at once" in flags[0]


def test_commit_all_equipment_counts_only_units_that_meet_the_specification():
    rows = dec.commit_all_equipment([dict(item="Generator 100 kVA", required=1, inventory=4, compatible=0)])
    assert rows == [dict(item="Generator 100 kVA", quantity=1, sourcing="unconfirmed", availability="to be confirmed", lots=[])]


# ------------------------------------------------------------------ contributions (AC 15)
def test_each_document_shows_what_it_actually_added():
    cid = _onboard([("profile.txt", PROFILE)])
    _job(cid, [("Concrete mixer", "Concrete mixer: 3No", 3)])
    _upload(cid, "invoice-INV-77.txt", INVOICE)
    _upload(cid, "profile-again.txt", "EQUIPMENT: Concrete mixer 0.3 m3 | quantity=2 | ownership=owned\n"
                                      "PERSON: Grace Njeri Mwangi | role=Quantity Surveyor | reports_to=Hellen Wambui Kamau\n")
    inv = _doc(cid, "invoice-INV-77.txt").ingest["contribution"]
    assert inv["new_facts"] == 3 and "equipment" in inv["enriched_records"] and inv["duplicates"] == 0
    again = _doc(cid, "profile-again.txt").ingest["contribution"]
    assert again["duplicates"] == 2 and again["new_records"]["person"][0]["name"] == "Grace Njeri Mwangi"
    assert again["personnel_records"] == 1
    assert contribution.text(again) == "2 new fact(s), 1 new record(s), 2 already known"
    page = client.get(f"/companies/{cid}").text
    assert "What your latest documents added" in page and "Grace Njeri Mwangi" in page and "already known" in page
    assert 'data-view data-page="1"' in page                                           # inline evidence inspection


# ------------------------------------------------------------------ organograms (AC 16-19)
def _xml_ok(svg):
    import xml.etree.ElementTree as ET
    ET.fromstring(svg)
    return True


def test_the_company_organogram_proposes_read_lines_is_editable_and_excludes_non_staff():
    cid = _onboard([("profile.txt", PROFILE), ("organogram.txt", "ORGANISATION CHART\nPERSON: Grace Njeri Mwangi | role=Quantity Surveyor | "
                                                                  "department=Commercial | reports_to=Hellen Wambui Kamau\n")])
    with session_scope() as s:
        tree = og.company(s, cid)
    names = {p["name"] for p in tree["people"]}
    assert "Mercy Atieno Were" not in names                                            # a witness is not staff
    assert {x["child"] for x in tree["proposed"]} == {p["id"] for p in tree["people"] if p["name"] in ("Brian Otieno Ouma", "Grace Njeri Mwangi")}
    page = client.get(f"/companies/{cid}/organogram")
    assert page.status_code == 200 and "Reporting lines to confirm" in page.text and "Your original organogram" in page.text
    brian = next(p for p in tree["people"] if p["name"] == "Brian Otieno Ouma")
    client.post(f"/companies/{cid}/organogram/confirm", data={"fact_id": brian["reports_to_fact"]})
    client.post(f"/companies/{cid}/organogram/line", data={"person": "Grace Njeri Mwangi", "reports_to": "Brian Otieno Ouma", "role": "", "department": ""})
    client.post(f"/companies/{cid}/organogram/vacancy", data={"role": "Safety Officer", "department": "Site", "reports_to": "Brian Otieno Ouma"})
    with session_scope() as s:
        tree = og.company(s, cid)
        hist = s.query(CompanyFact).filter_by(company_id=cid, entity_name="Grace Njeri Mwangi", attribute="reports_to").count()
    lines = {next(p["name"] for p in tree["people"] if p["id"] == x["child"]): x for x in tree["lines"]}
    assert lines["Brian Otieno Ouma"]["state"] == "confirmed" and lines["Grace Njeri Mwangi"]["state"] == "confirmed"
    assert next(p for p in tree["people"] if p["name"] == "Grace Njeri Mwangi")["reports_to_name"] == "Brian Otieno Ouma"
    assert hist == 2                                                                   # the read line kept in the history
    assert any(p["kind"] == "vacancy" and p["role"] == "Safety Officer" for p in tree["people"])
    svg = client.get(f"/companies/{cid}/organogram.svg").text
    assert _xml_ok(svg) and "Vacant position" in svg and 'fill="#FFFFFF"' in svg
    assert og.layout_report(tree)["overlaps"] == 0
    assert client.get(f"/companies/{cid}/organogram.pdf").content[:4] == b"%PDF"


def test_the_project_organogram_follows_requirements_and_commitments_and_is_compiled():
    from app import submission
    jid, pid, tid, cid = _workspace("Organogram")
    with session_scope() as s:
        t0 = og.project(s, s.get(Job, jid))
    assert t0["positions"] == 2 and t0["vacant"] == 2                                  # required positions, role-only
    assert {n["title"] for n in t0["root"]["children"]} | {c["title"] for n in t0["root"]["children"] for c in n["children"]} >= {"Surveyor", "Site Agent"}
    f0 = og.fingerprint(t0)
    _post(pid, "key_personnel:site_agent", {"value": "Amos Wekesa Barasa"})
    client.post(f"/api/v2/projects/{pid}/decisions/key_personnel:surveyor/nominate",
                data={"name": "Malachi Odongo Otieno", "qualifications": "BSc Land Surveying; ISK registered", "years": "11", "engagement": "external"})
    with session_scope() as s:
        t1 = og.project(s, s.get(Job, jid))
    assert og.fingerprint(t1) != f0                                                    # 18: personnel changes redraw it
    boxes = {}

    def walk(n):
        boxes[n["title"]] = n
        for k in n["children"]:
            walk(k)
    walk(t1["root"])
    assert boxes["Site Agent"]["style"] == "confirmed" and "Amos Wekesa Barasa" in boxes["Site Agent"]["subtitle"]
    assert boxes["Surveyor"]["style"] == "provisional" and "Malachi Odongo Otieno" in boxes["Surveyor"]["subtitle"]  # 17
    assert boxes["Surveyor"]["edge"] == "role"                                          # never an invented named line
    assert not re.search(r"\b\d+\s+(workers|labourers|staff)\b", og.render(t1))         # no invented workforce numbers
    # 16: kept separate from the company organogram
    with session_scope() as s:
        comp = og.company(s, cid)
    assert comp["kind"] == "company" and t1["kind"] == "project" and comp["root"]["id"] != t1["root"]["id"]
    svg = client.get(f"/jobs/{jid}/organogram.svg").text
    assert _xml_ok(svg) and "Provisional nomination" in svg and "Role structure (to confirm)" in svg
    rep = og.layout_report(t1)
    assert rep["overlaps"] == 0 and rep["outside"] == 0 and rep["connectors"] == rep["boxes"] - 1
    pdf = client.get(f"/jobs/{jid}/organogram.pdf").content
    d = pymupdf.open(stream=pdf, filetype="pdf")
    assert d.page_count == 1 and d[0].rect.width > d[0].rect.height and "Malachi Odongo Otieno" in d[0].get_text()
    # 19: placed in the compiled tender's technical section (with the editable drawing beside it)
    place, files = submission.specialist_inputs(jid, _org(cid), {})
    item = next(x for x in place if x["key"] == "technical-organogram")
    assert item["kind"] == "technical" and item["pdf"][:4] == b"%PDF" and item["source"]["provisional"] == 1
    assert "editable/project-organogram.svg" in files
    assert "Project organogram" in client.get(f"/jobs/{jid}/technical?tab=organogram").text


def test_a_wide_organisation_is_stacked_legibly_without_overlaps():
    kids = [dict(id=f"p{i}", title=f"Foreman {i}", subtitle="To be named", style="vacant", edge="role", children=[]) for i in range(14)]
    mid = [dict(id="sa", title="Site Agent", subtitle="A very long name that has to wrap across the box — Full contract duration (450 calendar days)",
                style="confirmed", edge="role", children=kids)] + [
        dict(id=f"e{i}", title=f"Engineer {i}", subtitle="Named", style="confirmed", edge="role", children=[]) for i in range(5)]
    tree = dict(title="Wide test", root=dict(id="r", title="Company", subtitle="Contractor", style="root", children=mid))
    rep = og.layout_report(tree)
    assert rep["overlaps"] == 0 and rep["outside"] == 0 and rep["boxes"] == 21
    assert og.render(tree) == og.render(tree)                                          # deterministic
    assert _xml_ok(og.render(tree))


# ------------------------------------------------------------------ no unnecessary AI (AC 20)
def test_assessment_register_contribution_and_organograms_never_call_a_model(monkeypatch):
    cid = _onboard([("profile.txt", PROFILE)])
    jid = _job(cid, [("Generator", "Generator: 2No", 2)])
    called = []
    monkeypatch.setattr(llm, "call", lambda **k: called.append(k.get("name")) or (_ for _ in ()).throw(AssertionError("AI called")))
    org = _org(cid)
    ei.assess(jid, org)
    with session_scope() as s:
        eqp.register(s, cid)
        og.render(og.company(s, cid))
        og.render(og.project(s, s.get(Job, jid)))
    contribution.record(cid, [], contribution.before(cid))
    assert called == []
