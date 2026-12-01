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
