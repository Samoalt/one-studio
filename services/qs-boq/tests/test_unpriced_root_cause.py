"""Real-world qualification B2: every unpriced row carries its root cause, so a rate-book gap is never confused with
Studio's own extraction, unit or matching failure. Diagnostic only: no rate is proposed or applied."""
from app.boq.structure import diagnose_unpriced

RATES = [dict(code="F1", description="Form Work - Formwork to edges of concrete 0-75mm", unit="m", rate=300.0),
         dict(code="M1", description="Cement Sand Mortar - 1:3 mortar waterproofed backings", unit="m3", rate=9000.0),
         dict(code="D1", description="Doors - timber flush door leaf", unit="nr", rate=12000.0)]


def _row(i, reason="too_far", unit="m"):
    return dict(id=i, reason=reason, unit=unit, text="")


def test_root_causes():
    items = [dict(id="a", resolved="Edges of slab over 75mm but not exceeding 150mm girth", leadin="Sawn formwork to", unit="m"),
             dict(id="b", resolved="15mm waterproofed cement and sand (1:3) backings", leadin="", unit="m2"),
             dict(id="c", resolved="High pressure gauge", leadin="", unit="nr"),
             dict(id="d", resolved="", leadin="Internal Wall Finishes | Cement and sand (1:4) backings", unit="m2"),
             dict(id="e", resolved="Supply and install approved make split unit", leadin="", unit="nr"),
             dict(id="f", resolved="100mm", leadin="", unit="nr")]
    rows = [_row("a"), _row("b", "rate_book_gap", "m2"), _row("c", unit="nr"), _row("d", unit="m2"),
            _row("e", "market_candidate", "nr"), _row("f", unit="nr")]
    counts = diagnose_unpriced(rows, items, RATES)
    got = {r["id"]: r["root_cause"] for r in rows}
    assert got == {"a": "matching", "b": "unit", "c": "rate_book_gap", "d": "extraction", "e": "market", "f": "extraction"}
    assert counts["extraction"] == 2
    assert all("rate" not in r or r.get("rate") is None for r in rows)   # nothing priced
    assert "F1" in rows[0]["evidence"] and "per m3" in rows[1]["evidence"]
