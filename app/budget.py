"""Budget control for the QS (ONE STUDIO build 2).

Many tenders state what the Procuring Entity expects to pay: an engineer's estimate, an approved project budget, or a
cost cap per square metre of plinth area (Kajiado: "The estimate for the project is Kshs 405,551,500 with a plinth area
of 11,111 Sqm ... shall be up to Ksh. 40,000 per square metre"). The QS prices against that control.

Found deterministically in the tender text (no AI), each figure with its page and the sentence it came from, so the
QS can check it. Nothing is found → nothing is shown; nothing is guessed.
"""
import re

AMT = r"(?:kshs?\.?|ksh\.?|kes\.?|shs?\.?|kenya shillings)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
_WS = re.compile(r"\s+")
PATTERNS = [
    ("estimate", re.compile(r"(?:the\s+)?(?:estimate\s+for\s+the\s+(?:project|works|contract)|engineer'?s\s+(?:cost\s+)?estimate|"
                            r"official\s+estimate|estimated\s+(?:cost|contract\s+(?:sum|value|price))\s+(?:of|for)\s+the\s+(?:project|works|contract))"
                            r"\s*(?:is|of|:|=|amounts?\s+to|stands\s+at)?\s*" + AMT, re.I)),
    ("budget", re.compile(r"(?:approved\s+(?:project\s+)?budget|project\s+budget|budget(?:ary)?\s+(?:allocation|ceiling|provision)|"
                          r"available\s+budget|total\s+budget)\s*(?:for\s+the\s+(?:project|works))?\s*(?:is|of|:|=|amounts?\s+to)?\s*" + AMT, re.I)),
]
RATE_CAP = re.compile(r"up\s+to\s+" + AMT + r"\s*(?:/-)?\s*per\s*(?:square\s+met(?:re|er)|sq\.?\s*m|sqm|m2|m²)", re.I)
PLINTH = re.compile(r"plinth\s+area\s+(?:of|is|:)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:sq\.?\s*m|sqm|square\s+met(?:re|er)s?|m2|m²)", re.I)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _quote(text: str, m) -> str:
    a = text.rfind(".", 0, m.start()) + 1
    b = text.find(". ", m.end())
    return text[a: b + 1 if b != -1 else m.end() + 160].strip()[:400]


def find_controls(pages: list[str]) -> dict:
    """{'estimate': {amount, page, quote}, 'budget': {...}, 'rate_cap': {rate, area, ceiling, page, quote}}"""
    out: dict = {}
    for i, raw in enumerate(pages or []):
        if not raw:
            continue
        text = _WS.sub(" ", raw)
        for kind, rx in PATTERNS:
            if kind in out:
                continue
            m = rx.search(text)
            if m and _num(m.group(1)) >= 100_000:  # a real contract figure, not a fee or a form blank
                out[kind] = dict(amount=_num(m.group(1)), page=i + 1, quote=_quote(text, m))
        if "rate_cap" not in out:
            m = RATE_CAP.search(text)
            if m:
                area = PLINTH.search(text)
                cap = dict(rate=_num(m.group(1)), page=i + 1, quote=_quote(text, m), area=None, ceiling=None)
                if area:
                    cap["area"] = _num(area.group(1))
                    cap["ceiling"] = round(cap["rate"] * cap["area"], 2)
                out["rate_cap"] = cap
    return out


def assess(total: float | None, controls: dict, unpriced: int = 0) -> list[dict]:
    """How the BoQ total stands against each control. level: ok | review | over | provisional. While payable lines are
    still unpriced the total is incomplete: being under a control is then provisional, never verified compliance (being
    over it already is over)."""
    rows = []
    if total is None:
        return rows
    rows_ = _assess(total, controls)
    for r in rows_:
        if unpriced and r["level"] != "over":
            r.update(level="provisional", note=f"Provisional: {unpriced} payable line(s) still unpriced - the total is incomplete, "
                                               "so this is not verified budget compliance")
    return rows_


def _assess(total: float, controls: dict) -> list[dict]:
    rows = []
    for kind, label in (("estimate", "Procuring Entity's estimate"), ("budget", "Approved budget")):
        c = controls.get(kind)
        if not c:
            continue
        pct = 100 * total / c["amount"]
        level = "over" if pct > 100 else ("review" if pct < 80 else "ok")
        note = ("Above the stated amount: the tender may be rejected or not awarded on budget grounds" if level == "over" else
                "Well below the stated amount: check unpriced and 'closest' lines; a price far below the estimate can be "
                "questioned as abnormally low" if level == "review" else "Within the stated amount")
        rows.append(dict(kind=kind, label=label, amount=c["amount"], page=c["page"], quote=c["quote"], pct=round(pct, 1),
                         level=level, note=note))
    c = controls.get("rate_cap")
    if c and c.get("ceiling"):
        pct = 100 * total / c["ceiling"]
        rows.append(dict(kind="rate_cap", label=f"Cost cap ({c['area']:,.0f} m² × KES {c['rate']:,.0f}/m²)", amount=c["ceiling"],
                         page=c["page"], quote=c["quote"], pct=round(pct, 1), level="over" if pct > 100 else "ok",
                         note="Above the cap set in the tender" if pct > 100 else
                         f"KES {total / c['area']:,.0f} per m² against the cap of KES {c['rate']:,.0f}"))
    return rows
