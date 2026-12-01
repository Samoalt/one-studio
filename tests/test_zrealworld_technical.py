"""2.0 real-world qualification (Nyamache WP012 'ELEMENT NO. 8 - General' at 780 days; Kajiado phased cost KES 1,846,500
short of the QS total): a works bill's lines are classified one by one, and commercial-only value stays in the cost
schedule."""
from decimal import Decimal

from app import technical as eng


def _line(i, desc, unit="sum", qty=1, amount=None, bill="BILL NO. 3 - BUILDER'S WORK", element="ELEMENT NO. 8", kind="measured"):
    return dict(id=i, description=desc, unit=unit, qty=qty, amount=amount, bill=bill, element=element, kind=kind)


def test_a_mixed_general_element_is_split_by_the_nature_of_each_line():
    boq = [_line("I1", "Excavate foundation trenches not exceeding 1.5m deep", "m3", 100, 68000, element="ELEMENT NO. 1"),
           _line("I2", "Inspect all drawings and Bills of Quantities for Electrical Installations and allow for all Builder's work "
                       "associated", amount=450000),
           _line("I3", "Provide a provisional sum of Kshs 200,000 for unforeseen works", amount=200000),
           _line("I4", "Allow for testing and commissioning of the installations and hand over", amount=150000)]
    pk = {p["boq_ids"][0]: p for p in eng.packages(boq)}
    assert pk["I1"]["nature"] == "works" and not pk["I1"]["spans"]
    assert pk["I2"]["nature"] == "continuous" and pk["I2"]["spans"] and pk["I2"]["title"].startswith("Attendance")
    assert pk["I3"]["nature"] == "commercial" and pk["I3"]["spans"]
    assert pk["I4"]["nature"] == "testing" and not pk["I4"]["spans"]
    m = dict(weekdays=[0, 1, 2, 3, 4], holidays=[], activities=[eng._activity(p) for p in eng.packages(boq)])
    for a in m["activities"]:
        if not a["spans"]:
            a.update(duration_days=10, methodology="m", source="person")
    r = eng.examine(m, dict(boq=boq, requirements=[], resources=[]))
    assert r["working_days"] == 10                 # attendance and provisional sums never extend the critical path


def test_commercial_only_value_stays_in_the_phased_cost():
    boq = [_line("I1", "Excavate trenches", "m3", 100, 68000, element="ELEMENT NO. 1"),
           _line("I2", "Concrete", "m3", 25, 455000, element="ELEMENT NO. 2"),
           _line("P1", "Add contingency 5%", "", None, 26150, kind="percent")]
    m = dict(weekdays=[0, 1, 2, 3, 4], holidays=[], activities=[eng._activity(p) for p in eng.packages(boq)])
    for a in m["activities"]:
        a.update(duration_days=5, methodology="m", source="person")
    r = eng.examine(m, dict(boq=boq, requirements=[], resources=[]))
    rec = r["cost_reconciliation"]
    assert Decimal(rec["commercial_only"]) == Decimal("26150") and rec["commercial_only_lines"] == 1
    assert Decimal(rec["phased_total"]) == Decimal(rec["boq_priced_total"]) == Decimal("549150")
    assert sum(Decimal(v) for v in r["phased_cost"].values()) == Decimal("549150")


def test_a_printed_blank_the_form_also_carries_as_a_field_is_shown_once_filled():
    import io
    from docx import Document as Docx
    from types import SimpleNamespace as N
    from app import exports
    from app.models import Form
    r = exports.Renderer("clean")
    form = Form(code="PER-1", title="PER-1 Personnel schedule", page_start=1, page_end=1,
                blocks=[{"type": "text", "text": "PER-1 · Personnel schedule\nArchitect: ______\nStructural Engineer: ______\nAttach CVs."},
                        {"type": "field", "field_key": "PER-1/a", "label": "Architect"},
                        {"type": "field", "field_key": "PER-1/b", "label": "Structural Engineer"}])
    fields = {"PER-1/a": N(id=1), "PER-1/b": N(id=2)}
    answers = {1: N(value="A. Example", status="populated", reason=None, derivation=None),
               2: N(value="B. Example", status="populated", reason=None, derivation=None)}
    r.render_form(form, fields, answers, None)
    text = "\n".join(p.text for p in Docx(io.BytesIO(r.bytes())).paragraphs)
    assert "______" not in text and text.count("Architect") == 1 and "Architect: A. Example" in text and "Attach CVs." in text


def test_a_document_stating_another_duration_is_aligned_to_the_programme():
    """C4: a mobilisation narrative said 10 working days, the programme 5. The canonical revision
    is the programme: the stated figure is corrected and recorded; a person's edited document is only reported."""
    from app import technical as eng
    model = {"activities": [{"id": "WP002", "title": "Mobilisation and setting out", "duration_days": 5, "spans": False},
                            {"id": "WP005", "title": "ELEMENT NO 1 - SUBSTRUCTURES", "duration_days": 60, "spans": False}],
             "documents": {"mobilisation": "Mobilisation and setting out of the site\nDuration: 10 working days\nAll plant on site.\n",
                           "methodology": "Element No 1 - Substructures\nDuration: 45 working days\n"},
             "documents_edited": ["methodology"]}
    notes = eng.align_documents(model)
    assert "Duration: 5 working days" in model["documents"]["mobilisation"]
    assert "Duration: 45 working days" in model["documents"]["methodology"]          # a person's edit is never rewritten
    assert {n["code"] for n in notes} == {"document_duration_aligned", "document_duration"}


def test_required_equipment_is_allocated_to_the_packages_that_do_its_work():
    """C2: hoists, excavators and rollers were required and proposed for hire, but no package used them. The packages whose lines are that equipment's work get one unit; edited packages are never changed."""
    from app import technical as eng
    ctx = {"boq": [dict(id="I1", description="Excavate oversite to remove top soil"), dict(id="I2", description="Hardcore filling, compacted"),
                   dict(id="I3", description="Suspended slab concrete class 25"), dict(id="I4", description="Excavate trenches")],
           "resources": [dict(id="entity:9", kind="equipment", name="Concrete Mixer", capacity=5)],
           "equipment_rows": [dict(subject="Excavator"), dict(subject="10-ton Roller"), dict(subject="Hoists"), dict(subject="Concrete Mixer")]}
    model = {"activities": [dict(id="WP5", title="Substructures", boq_ids=["I1", "I2"], spans=False, allocations=[]),
                            dict(id="WP6", title="Superstructure", boq_ids=["I3"], spans=False, allocations=[dict(resource_id="entity:9", quantity=1)]),
                            dict(id="WP7", title="External works", boq_ids=["I4"], spans=False, edited=True, allocations=[])],
             "proposed_resources": [dict(id="proposed:hire-excavator", name="Excavator (hire)"), dict(id="proposed:hire-10-ton-roller", name="10-ton Roller (hire)"),
                                    dict(id="proposed:hire-hoists", name="Hoists (hire)")]}
    notes = eng.allocate_required(model, ctx)
    alloc = {a["id"]: {x["resource_id"] for x in a["allocations"]} for a in model["activities"]}
    assert alloc["WP5"] == {"proposed:hire-excavator", "proposed:hire-10-ton-roller"}
    assert alloc["WP6"] == {"entity:9", "proposed:hire-hoists"}       # the mixer was already planned: unchanged
    assert alloc["WP7"] == set()                                        # edited by a person: never changed
    assert len(notes) == 3 and all(n["code"] == "equipment_allocated" for n in notes)


def test_a_package_of_only_provisional_sums_and_builders_work_spans_the_contract():
    """C1 on an existing revision: a 'General' element of provisional sums and builder's work held as a 780-day activity
    after the finishes pushed the programme past the time for completion. It spans the contract instead."""
    from app import technical as eng
    ctx = {"boq": [dict(id="P1", unit="item", description="Allow a provisional sum of KSh 5,500,000 for lifts"),
                   dict(id="P2", unit="item", description="Inspect all drawings and allow for all builder's work in connection with services"),
                   dict(id="W1", unit="m2", description="Plaster to walls")]}
    model = {"activities": [dict(id="WP11", title="Finishes", boq_ids=["W1"], duration_days=60, spans=False, predecessors=[]),
                            dict(id="WP12", title="ELEMENT NO. 8 — General", boq_ids=["P1", "P2"], duration_days=780, spans=False,
                                 predecessors=[dict(id="WP11", type="FS", lag=0)], source="ai"),
                            dict(id="WP13", title="Handover", boq_ids=[], duration_days=5, spans=False, predecessors=[dict(id="WP12", type="FS", lag=0)])]}
    notes = eng.reclassify_packages(model, ctx)
    by = {a["id"]: a for a in model["activities"]}
    assert by["WP12"]["spans"] and by["WP12"]["duration_days"] is None and by["WP12"]["nature"] == "continuous"
    assert by["WP13"]["predecessors"] == [] and not by["WP11"].get("spans")
    assert [n["code"] for n in notes] == ["package_reclassified"]
