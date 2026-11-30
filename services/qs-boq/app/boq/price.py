"""Price a tender's Bills of Quantities from the company's rate library.

    result = price_boq(tender_pdf_bytes, rates)   # rates from library.load()

Policy (QS practice, as agreed):
  measured / sum items : best library match. score >= MATCH and no spec conflict -> "matched";
                         otherwise the closest unit-compatible rate is used and flagged "closest";
                         no unit-compatible rate at all -> "none" (left blank).
  prelim items         : priced only on a confident match; otherwise left for the QS ("prelim").
  fixed (PC / provisional sums) : the stated amount, never changed.
  percent (profit/attendance on PC sums): library % rate x the sums above it, flagged for review.
"""
import re
from collections import OrderedDict

import pymupdf as fitz

from .extract import extract, full_description
from .match import Library

MATCH = 80.0
CLOSEST_FLOOR = 50.0     # below this there is no meaningful "closest" rate: leave blank
PRELIM_MATCH = 82.0
INK = (0.05, 0.13, 0.36)


def money(x):
    return f"{x:,.2f}"


def price_boq(pdf_bytes, rates, tender_name="tender.pdf", overrides=None, kb=None, library_key="default",
              company_rates=None, policy_overrides=None):
    """Read the bill and price every line through the resolution ladder (resolve.py)."""
    from .kb import Knowledge
    from .resolve import Pricer
    kb = kb or Knowledge(policy_overrides=policy_overrides)
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    boq = extract(doc)
    pricer = Pricer(rates, kb, library_key, company_rates)
    overrides = overrides or {}
    for it in boq["items"]:
        pricer.price(it, overrides.get(it["id"]))
    pricer.policy_pass(boq["items"])
    for it in boq["items"]:
        if it["status"] == "pending_policy":
            it["status"] = "none"
        it["why"] = it.get("basis", [])
    return doc, boq, summarise(boq["items"])


def summarise(items):
    groups = OrderedDict()
    for it in items:
        key = it.get("group") or "General"
        g = groups.setdefault(key, {"name": key, "items": 0, "amount": 0.0, "flagged": 0})
        g["items"] += 1
        g["amount"] += it["amount"] or 0
        g["flagged"] += it["status"] in ("agent", "market", "closest", "none", "policy")
    st = {}
    for it in items:
        st[it["status"]] = st.get(it["status"], 0) + 1
    total = sum(it["amount"] or 0 for it in items)
    priced = [it for it in items if it["kind"] not in ("prelim",)]
    return {"items": len(items), "by_status": st, "total": round(total, 2),
            "firm_value_pct": round(100 * sum(it["amount"] or 0 for it in items if it["status"] in ("matched", "learned", "converted", "built_up", "scaled", "derived", "fixed", "user")) / total, 1) if total else None,
            "lines_priced_pct": round(100 * sum(1 for it in items if it["amount"] is not None) / len(items), 1) if items else None,
            "groups": list(groups.values())}


# ------------------------------------------------------------------ write back onto the PDF
def overlay(doc, items, totals, review=False, writes=None):
    """Rates and amounts on the original pages. review=True adds match colours and notes."""
    green, amber, red, blue = (0.36, 0.74, 0.45), (0.93, 0.62, 0.12), (0.86, 0.2, 0.2), (0.18, 0.66, 0.79)
    col = {"matched": green, "learned": green, "user": green, "converted": green, "built_up": blue, "scaled": blue,
           "derived": blue, "market": (0.45, 0.25, 0.65), "agent": (0.05, 0.5, 0.6), "closest": amber, "policy": amber, "included": (0.6, 0.6, 0.6), "descriptive": (0.75, 0.75, 0.75), "none": red, "fixed": blue}
    page_sum = {}
    for it in items:
        if it["amount"] is not None:
            page_sum[it["page"]] = page_sum.get(it["page"], 0) + it["amount"]
        page = doc[it["page"] - 1]
        rb, ab = it.get("rate_box"), it.get("amount_box")
        if it["kind"] == "fixed" or it["status"] == "descriptive":
            continue                      # the employer's printed sum stays as printed; descriptive rows carry nothing
        if it["amount"] is not None:
            if rb:
                rate_txt = it.get("display_rate") or money(it["rate"])
                _right(page, fitz.Rect(rb), rate_txt)
            if ab:
                _right(page, fitz.Rect(ab), money(it["amount"]))
        if review and (rb or ab):
            box = fitz.Rect(rb or ab) | fitz.Rect(ab or rb)
            c = col.get(it["status"], (0.5, 0.5, 0.5))
            if it["status"] in ("matched", "learned", "user", "converted"):
                page.draw_line(fitz.Point(box.x0, box.y1), fitz.Point(box.x1, box.y1), color=c, width=1.1)
            else:
                page.draw_rect(box, color=c, fill=c, fill_opacity=0.12, width=0.8, overlay=True)
                tag = {"closest": f"CLOSEST {it['score'] or ''}", "none": "NO RATE", "policy": "POLICY",
                       "fixed": "FIXED SUM", "market": "MARKET", "agent": "AGENT", "built_up": "BUILT-UP", "scaled": "SCALED", "derived": "EXTRA-OVER",
                       "included": "INCLUDED"}.get(it["status"], it["status"].upper())
                if it.get("match") and it["status"] == "closest":
                    tag += f" - {it['match'].get('code') or ''} {it['match']['description'][:45]}"
                page.insert_text((box.x0 - 150 if box.x0 > 200 else box.x0, box.y0 - 1.2), tag[:80], fontsize=4.8,
                                 fontname="hebo", color=c)
    if writes is not None:
        # the reconciled hierarchy (structure.total_writes): page, running, collection, bill and grand-summary totals
        for w in writes:
            if w.get("box") and w.get("amount") is not None:
                _right(doc[w["page"] - 1], fitz.Rect(w["box"]), money(w["amount"]), bold=True)
        return doc
    # page totals on "carried to collection" lines
    for t in totals:
        if re.search(r"carried", t["text"], re.I) and t.get("amount_box") and t["page"] in page_sum:
            _right(doc[t["page"] - 1], fitz.Rect(t["amount_box"]), money(page_sum[t["page"]]), bold=True)
    return doc


def _right(page, box, text, bold=False):
    font = "hebo" if bold else "helv"
    s = 7.5
    w = box.width - 4
    while s > 4.5 and fitz.get_text_length(text, font, s) > w:
        s -= 0.5
    x = box.x1 - 2 - fitz.get_text_length(text, font, s)
    page.insert_text((x, box.y1 - 2), text, fontsize=s, fontname=font, color=INK)
