"""Priced BoQ workbook.

Priced BoQ : the bill as extracted, the rate, Amount = Qty x Rate (live formula) and the total at the bottom,
             followed by how each rate was reached (method, rate-book item, working).
Build-ups  : component lines for built-up / scaled / converted rates.
By bill    : totals per bill / building (formulas).
QS review  : lines a QS must look at, with the three nearest rates and the line's ID to remember a decision.
"""
import io
from collections import OrderedDict

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties

F = "Arial"
N = Font(name=F, size=9)
BLUE = Font(name=F, size=9, color="0000FF")
B = Font(name=F, size=10, bold=True)
H = Font(name=F, size=9, bold=True, color="FFFFFF")
HF = PatternFill("solid", fgColor="0F1F1A")
NUM = '#,##0.00;(#,##0.00);"-"'
THIN = Side(style="thin", color="D0D5D0")

LABEL = OrderedDict([
    ("user", "QS rate"), ("fixed", "Sum stated in tender"), ("learned", "Learned (QS decision)"),
    ("matched", "Matched"), ("converted", "Converted unit"), ("built_up", "Built-up rate"),
    ("scaled", "Scaled (size/class)"), ("derived", "Extra-over (derived)"), ("agent", "Agent proposal - confirm"), ("market", "Market price - confirm"),
    ("closest", "Closest - check"),
    ("policy", "Policy allowance"), ("included", "Included"), ("descriptive", "Not payable (descriptive)"), ("none", "No rate - QS to price"),
])
FILL = {"QS rate": "E3F4E7", "Sum stated in tender": "DDF0F6", "Learned (QS decision)": "E3F4E7", "Matched": "E3F4E7",
        "Converted unit": "E3F4E7", "Built-up rate": "E6EEF8", "Scaled (size/class)": "E6EEF8",
        "Extra-over (derived)": "E6EEF8", "Market price - confirm": "EFE6F8", "Agent proposal - confirm": "E8F4F8", "Closest - check": "FDEFD6", "Policy allowance": "FDEFD6",
        "Included": "F2F2F2", "Not payable (descriptive)": "F7F7F7", "No rate - QS to price": "F9DADA"}
UNIT = {"m2": "m2", "m3": "m3", "m": "m", "nr": "No", "kg": "kg", "item": "Item", "sum": "Sum", "lot": "Lot",
        "pct": "%", "pair": "Pr", "set": "Set", "l": "Ltr", "t": "t", "month": "Month"}


def _hdr(ws, row, cols, widths):
    for c, h in enumerate(cols, 1):
        cell = ws.cell(row, c, h)
        cell.font, cell.fill = H, HF
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w


def build(items, summary, tender_name, library_name, region=None, vat_inclusive=None, structure=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Priced BoQ"
    ws["A1"] = f"PRICED BILLS OF QUANTITIES - {tender_name}"
    ws["A1"].font = Font(name=F, size=11, bold=True)
    note = f"Rates: {library_name}" + (f", {region} region" if region else "")
    if vat_inclusive:
        note += " (rates include VAT per the rate book)"
    ws["A2"] = note + ". Rate column (blue) is editable; Amount = Qty x Rate; totals recalculate."
    ws["A2"].font = Font(name=F, size=9, italic=True)
    cols = ["Page", "Bill / building", "Ref", "Description", "Unit", "Qty", "Rate (KES)", "Amount (KES)",
            "How priced", "Rate-book item", "Working / basis", "Line ID", "Grand summary bill"]
    HR = 4
    _hdr(ws, HR, cols, [6, 24, 7, 66, 6, 11, 14, 16, 18, 10, 60, 8, 10])
    r = HR
    for it in items:
        r += 1
        lead = it["leadin"].split(" | ")[-1] if it.get("leadin") else ""
        desc = " > ".join(x for x in [lead, it.get("sub"), it.get("resolved") or it["text"]] if x)
        ws.cell(r, 1, it["page"])
        ws.cell(r, 2, it.get("group"))
        ws.cell(r, 3, it["ref"])
        ws.cell(r, 4, desc)
        ws.cell(r, 5, UNIT.get(it["unit"], it["unit"]))
        q = ws.cell(r, 6, it["qty"])
        q.number_format = "#,##0.00"
        rc = ws.cell(r, 7, it["rate"])
        rc.font = BLUE
        rc.number_format = "0.00%" if it["kind"] == "percent" and it["rate"] is not None else NUM
        ws.cell(r, 8, f'=IF(OR(F{r}="",G{r}=""),"",F{r}*G{r})').number_format = NUM
        ws.cell(r, 9, LABEL.get(it["status"], it["status"]))
        m = it.get("match") or {}
        ws.cell(r, 10, m.get("code"))
        ws.cell(r, 11, "; ".join(it.get("basis") or [])[:400] or None)
        ws.cell(r, 12, it["id"])
        ws.cell(r, 13, it.get("summary_bill"))
        if it.get("status") == "descriptive":
            ws.cell(r, 8, None)  # descriptive rows carry no amount, not even a formula
        if it["kind"] == "percent" and it.get("pct_base"):
            ws.cell(r, 6).comment = Comment("Qty = the prime cost / provisional sums this percentage applies to", "AutoBonds Studio")
        for c in range(1, len(cols) + 1):
            cell = ws.cell(r, c)
            if c != 7:
                cell.font = N
            cell.border = Border(bottom=THIN)
            cell.alignment = Alignment(vertical="top", wrap_text=c in (2, 4, 11))
    last = r
    ws.freeze_panes = ws.cell(HR + 1, 5)
    ws.auto_filter.ref = f"A{HR}:{get_column_letter(len(cols))}{last}"
    for k, v in FILL.items():
        ws.conditional_formatting.add(f"I{HR + 1}:I{last}", FormulaRule(formula=[f'$I{HR + 1}="{k}"'],
                                      fill=PatternFill("solid", fgColor=v)))
    t = last + 2
    ws.cell(t, 4, "TOTAL PRICE (all priced lines" + (", before VAT)" if summary.get("tax") else ")")).font = B
    ws.cell(t, 8, f"=SUM(H{HR + 1}:H{last})").font = B
    ws.cell(t, 8).number_format = NUM
    ws.cell(t, 8).border = Border(top=Side(style="thin"), bottom=Side(style="double"))
    rng = lambda c: f"{c}{HR + 1}:{c}{last}"  # noqa: E731
    rows = [("  of which: firm (matched, learned, converted, built-up, scaled, extra-over, QS, stated sums)",
             "+".join(f'SUMIFS({rng("H")},{rng("I")},"{LABEL[k]}")' for k in
                      ("matched", "learned", "converted", "built_up", "scaled", "derived", "user", "fixed"))),
            ("  of which: QS agent proposals - QS to confirm", f'SUMIFS({rng("H")},{rng("I")},"{LABEL["agent"]}")'),
            ("  of which: market prices (online sources) - QS to confirm", f'SUMIFS({rng("H")},{rng("I")},"{LABEL["market"]}")'),
            ("  of which: closest rate - QS to check", f'SUMIFS({rng("H")},{rng("I")},"{LABEL["closest"]}")'),
            ("  of which: policy allowances (prelims, allowances, %)", f'SUMIFS({rng("H")},{rng("I")},"{LABEL["policy"]}")'),
            ("Lines with no rate yet (not in the total)", f'COUNTIFS({rng("I")},"{LABEL["none"]}")')]
    for n, (lab, f) in enumerate(rows, 1):
        ws.cell(t + n, 4, lab).font = N
        c = ws.cell(t + n, 8, "=" + f)
        c.font = N
        c.number_format = NUM if n < len(rows) else "0"

    # ---------------- Grand summary in the tender's own structure: parent bills, tax, the one total
    gs = wb.create_sheet("Grand summary", 1)
    _hdr(gs, 1, ["Bill", "Description (as in the tender)", "Amount (KES)"], [8, 70, 20])
    gr = 1
    for b in (structure or {}).get("summary_bills") or []:
        gr += 1
        gs.cell(gr, 1, b["bill"]).font = N
        gs.cell(gr, 2, b["text"]).font = N
        c = gs.cell(gr, 3, f'=SUMIFS(\'Priced BoQ\'!H{HR + 1}:H{last},\'Priced BoQ\'!M{HR + 1}:M{last},"{b["bill"]}")')
        c.number_format, c.font = NUM, N
    first = 2
    gr += 1
    sub = gr
    gs.cell(gr, 2, "Subtotal").font = B
    gs.cell(gr, 3, f"=SUM(C{first}:C{gr - 1})" if gr > first else f"='Priced BoQ'!H{t}").number_format = NUM
    rate = summary.get("tax_rate")
    treatment = summary.get("tax_treatment")
    if rate:
        gr += 1
        gs.cell(gr, 2, f"VAT at {rate:g}%").font = N
        gs.cell(gr, 3, f"=ROUND(C{sub}*{rate}/100,2)").number_format = NUM
    gr += 1
    gs.cell(gr, 2, "TOTAL CARRIED TO FORM OF TENDER" + (" (VAT inclusive)" if treatment == "inclusive" else "")).font = B
    c = gs.cell(gr, 3, f"=C{sub}+C{sub + 1}" if rate else f"=C{sub}")
    c.number_format, c.font = NUM, B
    c.border = Border(top=Side(style="thin"), bottom=Side(style="double"))
    gs.cell(gr + 2, 2, f"Reconciled total (studio): {summary.get('total') or 0:,.2f}").font = N
    for f in ((summary.get("reconciliation") or {}).get("findings") or [])[:20]:
        gr += 1
        gs.cell(gr + 3, 2, f"[{f['severity']}] {f['detail']}").font = N

    # ---------------- Rate-book gaps: the rates to add so more rows price from the company's own book
    from .structure import rate_book_gaps, unpriced_rows
    gaps = rate_book_gaps(unpriced_rows(items)["rows"])
    if gaps:
        gx = wb.create_sheet("Rate book gaps")
        _hdr(gx, 1, ["Trade / section", "Unit", "Why unpriced", "Rows", "Examples", "Nearest rate-book item (score)"], [40, 8, 18, 7, 80, 50])
        why = {"rate_book_gap": "No rate in this unit", "too_far": "Nearest rate too different", "market_candidate": "Supplied product: market price"}
        for n, x in enumerate(gaps, 2):
            b = x.get("best") or {}
            for col, v in enumerate([x["trade"], UNIT.get(x["unit"], x["unit"]), why[x["reason"]], x["rows"], " | ".join(x["examples"]),
                                     f"{b.get('code') or ''} {b.get('description') or ''} ({b.get('score')})" if b else ""], 1):
                c = gx.cell(n, col, v)
                c.font, c.alignment = N, Alignment(vertical="top", wrap_text=col in (1, 5, 6))

    # ---------------- Build-ups
    bu = wb.create_sheet("Build-ups")
    _hdr(bu, 1, ["Line ID", "Page", "Ref", "Bill item", "How", "Component (rate-book item)", "Unit", "Rate",
                 "Factor", "Component amount", "Note"], [8, 6, 6, 48, 16, 56, 6, 12, 9, 14, 40])
    rr = 1
    for it in items:
        comps = it.get("components") or []
        conv = (it.get("match") or {}).get("converted")
        if not comps and not conv:
            continue
        if conv and not comps:
            import re as _re
            m_ = _re.match(r"([\d,\.]+)/(\w+)\s*([x/])\s*([\d\.]+)", conv)
            if m_:
                base, bu_unit, op, f_ = float(m_.group(1).replace(",", "")), m_.group(2), m_.group(3), float(m_.group(4))
                comps = [{"code": it["match"]["code"], "description": it["match"]["description"], "unit": bu_unit,
                          "rate": base, "qty": f_ if op == "x" else round(1 / f_, 6), "note": "converted: " + conv}]
            else:
                comps = [{"code": it["match"]["code"], "description": it["match"]["description"], "unit": it["unit"],
                          "rate": it["rate"], "qty": 1, "note": "converted: " + conv}]
        first = True
        for c in comps:
            rr += 1
            vals = [it["id"] if first else None, it["page"] if first else None, it["ref"] if first else None,
                    (it.get("resolved") or it["text"])[:120] if first else None, LABEL.get(it["status"]) if first else None,
                    f"{c.get('code') or ''} {c.get('description') or ''}".strip(), c.get("unit"), c.get("rate"), c.get("qty"),
                    None, " | ".join(filter(None, [c.get("note"), (c.get("market_evidence") or {}).get("source"), (c.get("market_evidence") or {}).get("supplier")]))]
            for k, v in enumerate(vals, 1):
                cell = bu.cell(rr, k, v)
                cell.font = N
                cell.alignment = Alignment(vertical="top", wrap_text=k in (4, 6, 11))
            bu.cell(rr, 8).number_format = NUM
            bu.cell(rr, 10, f'=IF(OR(H{rr}="",I{rr}=""),"",H{rr}*I{rr})').number_format = NUM
            first = False
        rr += 1
        bu.cell(rr, 6, "Rate used for the bill item").font = Font(name=F, size=9, italic=True)
        bu.cell(rr, 10, it["rate"]).number_format = NUM
        bu.cell(rr, 10).font = Font(name=F, size=9, bold=True)
    bu.freeze_panes = "A2"

    # ---------------- By bill
    sb = wb.create_sheet("By bill")
    sb["A1"] = "TOTAL BY BILL / BUILDING"
    sb["A1"].font = Font(name=F, size=11, bold=True)
    _hdr(sb, 3, ["Bill / building", "Amount (KES)", "Lines", "Firm", "Closest", "Policy", "No rate"], [60, 16, 8, 8, 8, 8, 8])
    groups = list(OrderedDict.fromkeys(it.get("group") for it in items))
    P = lambda c: f"'Priced BoQ'!${c}${HR + 1}:${c}${last}"  # noqa: E731
    rr = 3
    firm = [LABEL[k] for k in ("matched", "learned", "converted", "built_up", "scaled", "derived", "user", "fixed")]
    for g in groups:
        rr += 1
        sb.cell(rr, 1, g)
        sb.cell(rr, 2, f'=SUMIFS({P("H")},{P("B")},A{rr})').number_format = NUM
        sb.cell(rr, 3, f'=COUNTIFS({P("B")},A{rr})')
        sb.cell(rr, 4, "=" + "+".join(f'COUNTIFS({P("B")},A{rr},{P("I")},"{x}")' for x in firm))
        sb.cell(rr, 5, f'=COUNTIFS({P("B")},A{rr},{P("I")},"{LABEL["closest"]}")')
        sb.cell(rr, 6, f'=COUNTIFS({P("B")},A{rr},{P("I")},"{LABEL["policy"]}")')
        sb.cell(rr, 7, f'=COUNTIFS({P("B")},A{rr},{P("I")},"{LABEL["none"]}")')
        for c in range(1, 8):
            sb.cell(rr, c).font = N
    rr += 1
    sb.cell(rr, 1, "TOTAL").font = B
    sb.cell(rr, 2, f"=SUM(B4:B{rr - 1})").font = B
    sb.cell(rr, 2).number_format = NUM

    # ---------------- QS review
    rv = wb.create_sheet("QS review")
    _hdr(rv, 1, ["Line ID", "Page", "Ref", "Description", "Unit", "Qty", "Status", "Rate used", "Option 1", "Option 2",
                 "Option 3", "Why"], [8, 6, 6, 60, 6, 9, 18, 12, 36, 36, 36, 44])
    rr = 1
    for it in items:
        if it["status"] not in ("agent", "market", "closest", "none", "policy"):
            continue
        rr += 1
        lead = it["leadin"].split(" | ")[-1] if it.get("leadin") else ""
        alts = [f"{a.get('code') or ''} {a['description'][:55]} @ {a['rate']:,.2f}/{a['unit']} ({a['score']})"
                for a in it.get("alternatives", [])]
        vals = [it["id"], it["page"], it["ref"], " > ".join(x for x in [lead[:80], it.get("resolved") or it["text"]] if x),
                UNIT.get(it["unit"], it["unit"]), it["qty"], LABEL.get(it["status"]), it["rate"]] + (alts + ["", "", ""])[:3] + \
            ["; ".join(it.get("basis") or [])[:300]]
        for k, v in enumerate(vals, 1):
            cell = rv.cell(rr, k, v)
            cell.font = N
            cell.alignment = Alignment(vertical="top", wrap_text=k in (4, 9, 10, 11, 12))
        rv.cell(rr, 8).number_format = NUM
    rv.freeze_panes = "E2"
    if rr > 1:
        rv.auto_filter.ref = f"A1:L{rr}"

    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
