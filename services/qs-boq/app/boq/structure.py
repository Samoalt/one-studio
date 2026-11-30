"""Structural Bills of Quantities: what every row of the tender's bill *is*, independent of pricing.

The extractor (extract.py) finds the rows a tenderer can write against; this module says which of them
are payable and keeps the bill's own structure (bills, pages, carried/brought forward lines, collections,
bill summaries, the grand summary and its tax line) so that

  * pricing touches eligible rows only (descriptive preliminary clauses - the parties, the site, the
    definitions, the method of measurement - are never priced),
  * the technical engine can read the scope (items, quantities, units, work breakdown) before any rate
    exists, and
  * totals are reconciled deterministically from items -> pages -> bills -> grand summary.

Schema names: studio.boq-structure.v1, studio.boq-reconciliation.v1. No tender-specific rules.
"""
import re
from collections import Counter, OrderedDict

# ------------------------------------------------------------------ row classes
PAYABLE = ("measured", "lump_sum", "prelim_obligation", "prelim_uncertain", "percentage")   # the tenderer prices these
INCLUDED = ("prelim_included",)                                             # an obligation whose cost sits in the rates
EMPLOYER_SUMS = ("provisional_sum", "pc_sum", "fixed_sum")                  # printed by the employer, kept as printed
NEVER_PRICED = ("descriptive", "instruction")
TOTAL_CLASSES = ("carry_forward", "brought_forward", "collection", "bill_total", "grand_summary", "tax")

# a preliminary clause that commits the contractor to something that costs money (or may: the QS decides)
OBLIGATION = re.compile(
    r"\b(shall|will|is to|are to|must)\s+(?:also\s+|\w+ly\s+|at\s+his\s+own\s+\w+\s+)?(provide|allow|supply|furnish|erect|maintain|keep|pay|insure|find|obtain|procure|perform|execute|comply|observe|conform|ensure|"
    r"effect|take\s+out|make\s+good|clear|remove|protect|deposit|submit|employ|engage|bear|meet|afford|arrange|construct|"
    r"install|carry\s+out|be\s+(?:entirely\s+|fully\s+|solely\s+)?responsible\s+for|be\s+deemed\s+to\s+have\s+allowed)|"
    r"\ballow\s+for\b|\bat\s+(?:his|its|the\s+contractor.?s)\s+own\s+(?:risk|cost|expense)|\bcost\s+of\b|\bcharges?\b|\bfees?\b|"
    r"\binsurances?\b|\bpremiums?\b|\blev(?:y|ies)\b|"
    r"(?:^|[.:]\s|\s)(?-i:Provide|Allow|Remove|Removal|Clean|Protect|Maintain|Keep)\s+(?:all|the|for|and|any|protection|site)\b", re.I)
# the clause only names or defines something (no cost of its own)
DESCRIPTIVE_HEAD = re.compile(
    r"^\W*(?:the\s+)?[\"“”']?(employer|client|architect|quantity\s+surveyor|structural\s+engineer|engineer|electrical|mechanical|"
    r"civil\s+engineer|project\s+man\w*|consultant|department(?:al)?\s+representative|employer.?s\s+representative|"
    r"site\s+is\s+located|location|general\s+description|description\s+of\s+(?:the\s+)?works|the\s+works\s+comprise|drawings|"
    r"form\s+of\s+contract|conditions\s+of\s+contract|definitions?|abbreviations?|interpretation|figured\s+dimensions|"
    r"method\s+of\s+measurement|principle\s+of\s+measurement|preambles?|specifications?|working\s+space|extent\s+of|"
    r"visiting\s+the\s+site|materials\s+excavated|firm\s+price|fluctuations?|operation\s+of)\b", re.I)
INSTRUCTION = re.compile(r"\b(?:is|are)\s+(?:hereby\s+)?advised\s+to\b|\btenderers?\s+(?:shall|should|are|must)\b|"
                         r"\bspecial\s+attention\s+is\s+directed\b|\bit\s+is\s+to\s+be\s+understood\b|\bshall\s+be\s+deemed\s+to\s+have\s+satisfied\b", re.I)
# people named in a clause are parties, not costs ("approved by the Quantity Surveyor")
PARTY = re.compile(r"\b(quantity\s+surveyors?|(?:structural|electrical|mechanical|civil|electrical\s*/\s*mechanical|resident)\s+engineers?|"
                   r"engineers?|architects?|project\s+managers?|employer.?s?\s+representatives?|clerk\s+of\s+works?)\b", re.I)


def prelim_class(it):
    """descriptive | instruction | prelim_obligation for one preliminaries clause."""
    text = re.sub(r"\s+", " ", f"{it.get('text') or ''}").strip()
    head = text[:60]
    obliges = OBLIGATION.search(text)
    if DESCRIPTIVE_HEAD.match(head) and not (obliges and re.search(r"\bcontractor\b", text, re.I)):
        return "descriptive"
    if not obliges:
        return "instruction" if INSTRUCTION.search(text) else "descriptive"
    if INSTRUCTION.search(text) and not re.search(r"\b(provide|allow|pay|insure|supply|maintain|erect)\b", text, re.I):
        return "instruction"
    return "prelim_obligation"


def clause_title(it):
    """The clause's own title ("Lighting and Power", "Security of Works"): the words before the clause body."""
    t = re.sub(r"\s+", " ", it.get("text") or "").strip()
    m = re.search(r"\b(the|a|all|any|no|unless|where|if|prior|before|during|upon|on)\s+(contractor|works?|materials?|tenderer|employer)\b|"
                  r"\b(the|this)\s+\w+\s+shall\b|\ballow\s+for\b", t, re.I)
    return t[:m.start()].strip(" :.-") if m and m.start() > 2 else ""


def cost_text(it):
    """Text the preliminaries policy weights are matched against: the clause title when it has one,
    otherwise the clause with the parties it names removed (so 'Quantity Surveyor' never reads as 'survey')."""
    title = clause_title(it)
    body = PARTY.sub(" ", (it.get("text") or "") + " " + (it.get("leadin") or ""))
    return title, body


EXPLICIT_COST = re.compile(r"\ballow\s+for\b|\bat\s+(?:his|its|the\s+contractor.?s)\s+own\s+(?:risk\s+and\s+)?(?:cost|expense)|"
                           r"\bshall\s+(?:\w+\s+)?(?:provide|supply|erect|maintain|insure|pay)\b|\bcost\s+of\b|\bcharges?\b|\blev(?:y|ies)\b", re.I)
_DEFAULT_PRICEABLE = None


def default_priceable():
    global _DEFAULT_PRICEABLE
    if _DEFAULT_PRICEABLE is None:
        import json
        import os
        with open(os.path.join(os.path.dirname(__file__), "knowledge", "policy.json"), encoding="utf-8") as f:
            _DEFAULT_PRICEABLE = (json.load(f).get("preliminaries") or {}).get("priceable") or {}
    return _DEFAULT_PRICEABLE


def prelim_treatment(it, priceable=None):
    """For an obligation clause: (class, weight).
      prelim_obligation  separately payable: the clause title names a cost head of the preliminaries policy, or the
                         clause names one and says plainly that it costs (allow for, at his own cost, shall provide...)
      prelim_included    an obligation with no cost head: its cost sits in the rates ('Included')
      prelim_uncertain   a cost head appears only in passing, without cost language: the QS decides (never auto-priced)"""
    priceable = default_priceable() if priceable is None else priceable
    title, body = cost_text(it)
    tw = max([float(w) for rx, w in priceable.items() if title and re.search(rx, title.lower())] or [0])
    bw = max([float(w) for rx, w in priceable.items() if re.search(rx, body.lower())] or [0])
    if tw:
        return "prelim_obligation", tw
    if bw and EXPLICIT_COST.search(body):
        return "prelim_obligation", bw
    if bw:
        return "prelim_uncertain", 0.0
    return "prelim_included", 0.0


def row_class(it):
    k = it.get("kind")
    t = ((it.get("leadin") or "") + " " + (it.get("text") or "")).lower()
    if k == "prelim":
        c = prelim_class(it)
        return prelim_treatment(it)[0] if c == "prelim_obligation" else c
    if k == "fixed":
        if re.search(r"provisional\s+sum|contingenc", t):
            return "provisional_sum"
        if re.search(r"prime[- ]?cost|p\.?\s?c\.?\s+sum", t):
            return "pc_sum"
        return "fixed_sum"
    if k == "percent":
        return "percentage"
    if k == "sum":
        return "lump_sum"
    return "measured"


def total_class(text):
    t = (text or "").lower()
    if re.search(r"\bv\.?\s?a\.?\s?t\b|value\s+added\s+tax", t):
        return "tax"
    if re.search(r"grand\s+(?:total|summary)|main\s+summary|to\s+grand", t):
        return "grand_summary"
    if re.search(r"brought|b\s*/\s*f\b", t):
        return "brought_forward"
    if re.search(r"carried|c\s*/\s*f\b|to\s+collection", t):
        return "carry_forward"
    if re.search(r"collection", t):
        return "collection"
    return "bill_total"


def classify(boq):
    """Set row_class on every item and total line (in place); returns the boq."""
    for it in boq["items"]:
        it["row_class"] = row_class(it)
        it["payable"] = it["row_class"] in PAYABLE
    for t in boq.get("totals") or []:
        t["row_class"] = total_class(t.get("text"))
    return boq


# ------------------------------------------------------------------ the bill's own structure
BILL_LINE = re.compile(r"\bbill\s*(?:no\.?|number)?\s*([0-9]{1,3}[a-z]?|[ivxlc]{1,6}|[a-z])\b[\s.:\-–]*([^\n]{0,90})", re.I)
VAT = re.compile(r"(?:v\.?\s?a\.?\s?t\.?|value\s+added\s+tax)[^\n%]{0,40}?(\d{1,2}(?:\.\d+)?)\s*%|(\d{1,2}(?:\.\d+)?)\s*%\s*(?:v\.?\s?a\.?\s?t|value\s+added\s+tax)", re.I)


def _rows(page):
    """Text rows by position; a lone bill number on its own baseline is joined to the nearest unnumbered
    upper-case row beside it (grand summaries often set the number and the bill name on different baselines)."""
    rows = {}
    for w in page.get_text("words"):
        rows.setdefault(round((w[1] + w[3]) / 8), []).append(w)
    out = [[(sum(x[1] + x[3] for x in rows[k]) / (2 * len(rows[k]))), " ".join(x[4] for x in sorted(rows[k], key=lambda w: w[0]))]
           for k in sorted(rows)]
    lone = [r for r in out if re.fullmatch(r"\(?(?:[0-9]{1,2}|[IVX]{1,5})[).]?", r[1].strip())]
    used = set()
    for r in lone:
        cands = [o for o in out if o is not r and id(o) not in used and abs(o[0] - r[0]) < 16 and not re.match(r"^\(?[0-9IVX]{1,5}\b", o[1].strip())
                 and re.fullmatch(r"[A-Z][A-Z0-9 ,&'’()/\-.…_]{3,}", o[1].strip())]
        if cands:
            o = min(cands, key=lambda o: abs(o[0] - r[0]))
            used.add(id(o))
            o[1] = r[1].strip() + " " + o[1]
            r[1] = ""
    return [t for _, t in out if t.strip()]


NUMBERED = re.compile(r"^\(?([0-9]{1,2}|[IVX]{1,5}|[A-H])[).:]?\s+([A-Z][A-Z0-9 ,&'’()/\-]{3,90})$")
TAX_INCL = re.compile(r"(?:vat|v\.a\.t\.?|value\s+added\s+tax)\s*\)?\s*inclusive|inclusive\s+of\s+(?:vat|v\.a\.t|value\s+added\s+tax)|"
                      r"\((?:vat|v\.a\.t\.?)\s+incl", re.I)


def summary_pages(doc, boq):
    """Pages of the bill that list bills rather than work (collections, bill summaries, the grand summary),
    each with the bill lines in the tender's own order and any tax line."""
    item_pages = {it["page"] for it in boq["items"]}
    bill_pages = item_pages | {t["page"] for t in boq.get("totals") or []}
    if not bill_pages:
        return []
    lo, hi = min(bill_pages), max(bill_pages)
    out = []
    for p in range(max(1, lo), min(len(doc), hi + 3) + 1):
        text = doc[p - 1].get_text()
        if p in item_pages or not re.search(r"\b(summary|collection)\b", text, re.I):
            continue
        lines, seen = [], set()
        for ln in _rows(doc[p - 1]):
            ln = re.sub(r"\s+", " ", re.sub(r"[.…_]{3,}.*$", "", ln)).strip()
            m = BILL_LINE.search(ln) if re.search(r"\bbill\b", ln, re.I) else None
            n = NUMBERED.match(ln)
            if m and not re.search(r"bills?\s+of\s+quantities", ln, re.I):
                key = m.group(1).upper()
            elif n and not re.search(r"total|carried|brought|signature|name|address|date|witness", ln, re.I):
                key = n.group(1).upper()
            else:
                continue
            if key not in seen:
                seen.add(key)
                lines.append(dict(bill=key, text=ln[:120]))
        grand = bool(re.search(r"grand\s+summary|main\s+summary|general\s+summary|summary\s+of\s+bills", text, re.I))
        vat = VAT.search(text)
        flat = re.sub(r"\s+", " ", text)
        if vat:
            tax = dict(treatment="added", rate=float(vat.group(1) or vat.group(2)), text=vat.group(0)[:80])
        elif TAX_INCL.search(flat):
            tax = dict(treatment="inclusive", rate=None, text=TAX_INCL.search(flat).group(0)[:80])
        elif re.search(r"\bv\.?\s?a\.?\s?t\b|value\s+added\s+tax", flat, re.I):
            tax = dict(treatment="unclear", rate=None, text="VAT named without a rate or treatment")
        else:
            tax = None
        to_tender = bool(re.search(r"carried\s+to\s+(?:the\s+)?form\s+of\s+tender", flat, re.I))
        out.append(dict(page=p, kind="grand_summary" if grand or to_tender else "summary", bills=lines, tax=tax, to_form_of_tender=to_tender))
    return out


# ------------------------------------------------------------------ parent bills: sections -> grand summary lines
CLOSES = re.compile(r"carried\s+(?:forward\s+)?to\s+(?:the\s+)?(?:main\s+)?grand\s+summary|to\s+(?:the\s+)?grand\s+summary|"
                    r"carried\s+to\s+grand|grand\s+summary\s+page\s+of\s+the\s+main", re.I)
STOP = {"TOTAL", "BILL", "BILLS", "CARRIED", "GRAND", "SUMMARY", "WORKS", "WORK", "INSTALLATION", "INSTALLATIONS", "PAGE", "MAIN",
        "CONTRACT", "DOCUMENT", "COST", "AMOUNT", "FORWARD", "THE", "AND", "FROM", "KSHS", "SCHEDULE", "COLLECTION", "PROPOSED"}
# trade vocabulary: a section's words point to the summary line of its trade (generic building/civil practice)
TRADES = {
    "PRELIMINARIES": ("PRELIMINAR", "GENERAL ITEMS", "PRELIMS"),
    "PROVISIONAL": ("PROVISIONAL", "PRIME COST", "P.C.", "CONTINGENC", "DAYWORK"),
    "ELECTRICAL": ("ELECTRIC", "LIGHTING", "POWER", "CABLING", "LIGHTNING", "EARTHING", "RETICULATION", "PAVA", "CCTV", "DATA"),
    "MECHANICAL": ("MECHANICAL", "PLUMBING", "DRAINAGE", "SANITARY", "HVAC", "VENTILATION", "AIR CONDITION", "MEDICAL GAS", "FIRE",
                   "HOSEREEL", "BOOSTER", "PUMP", "MGPS"),
    "BUILDER": ("BUILDER", "BUILDING", "SUBSTRUCTURE", "SUPERSTRUCTURE", "CONCRETE", "WALLING", "ROOFING", "FINISHES", "DOORS", "WINDOWS"),
    "ROADS": ("ROAD", "PAVEMENT", "EARTHWORK", "CULVERT", "GRAVEL", "BITUMEN"),
}


def _trades(text):
    t = (text or "").upper()
    return {k for k, words in TRADES.items() if any(w in t for w in words)}


def _tokens(text):
    return {w for w in re.findall(r"[A-Z]{4,}", (text or "").upper()) if w not in STOP}


def _score(seg_text, line_text):
    tl, ts = _trades(line_text), _trades(seg_text)
    return 3 * len(tl & ts) + len(_tokens(line_text) & _tokens(seg_text))


def parents(doc, boq, final_page, lines):
    """The tender's own hierarchy: every page of the bill belongs to the parent bill closed by the next
    'carried to grand summary' line; each parent maps to one grand-summary line (in order when the counts
    agree, by name otherwise). Sets it['summary_bill'] on every item; returns the parents and any findings."""
    items = boq["items"]
    if not items or not lines or doc is None:
        return [], []
    lo = min(it["page"] for it in items)
    hi = final_page or max(it["page"] for it in items)
    closes = []
    for p in range(lo, hi):
        flat = re.sub(r"\s+", " ", doc[p - 1].get_text())
        m = CLOSES.search(flat)
        if m:
            closes.append((p, flat[max(0, m.start() - 120):m.end()]))
    item_pages = {it["page"] for it in items}
    segs, start = [], lo
    for p, text in closes + [(hi, "")]:
        pages = list(range(start, p + 1))
        if any(x in item_pages for x in pages):
            titles = [re.sub(r"\s+", " ", doc[x - 1].get_text()).strip()[:80] for x in pages
                      if x not in item_pages and len(doc[x - 1].get_text().strip()) < 160]
            heads = [h for it in items if it["page"] in pages for h in (it.get("headings") or [])[:2]] + \
                    [it.get("building") or "" for it in items if it["page"] in pages]
            segs.append(dict(pages=[pages[0], pages[-1]], close_text=text, text=" ".join([text] + titles + heads[:40])))
        start = p + 1
    findings, out = [], []
    if len(segs) == len(lines):
        pairs = list(zip(segs, lines))
        for sg, ln in pairs:
            best = max(lines, key=lambda l: _score(sg["text"], l["text"]))
            if _score(sg["text"], best["text"]) > _score(sg["text"], ln["text"]):
                findings.append(dict(code="summary_name_mismatch", severity="review",
                                     detail=f"Pages {sg['pages'][0]}-{sg['pages'][1]} read as '{best['text']}' but fall in the place of '{ln['text']}'", items=[]))
    else:
        pairs, free = [], list(lines)
        for sg in segs:
            best = max(free, key=lambda l: _score(sg["text"], l["text"])) if free else None
            if best is not None and _score(sg["text"], best["text"]) > 0:
                pairs.append((sg, best))
                free.remove(best)
            else:
                findings.append(dict(code="section_not_in_summary", severity="blocking",
                                     detail=f"Pages {sg['pages'][0]}-{sg['pages'][1]} carry to no grand-summary line", items=[]))
        for ln in free:
            findings.append(dict(code="summary_line_without_bill", severity="review", detail=f"'{ln['text']}' has no priced pages", items=[]))
    for sg, ln in pairs:
        a, b = sg["pages"]
        mine = [it for it in items if a <= it["page"] <= b]
        for it in mine:
            it["summary_bill"] = ln["bill"]
        sections = OrderedDict()
        for it in mine:
            g = it.get("group") or "General"
            sections.setdefault(ln["text"] if g == "General" else g, []).append(it["id"])
        out.append(dict(bill=ln["bill"], text=ln["text"], pages=sg["pages"], closed_by=sg["close_text"][-120:].strip(),
                        sections=[dict(name=k, items=v) for k, v in sections.items()], items=len(mine)))
    return out, findings


def structure(boq, doc=None):
    """The unpriced, structural bill: bills in the tender's order, their pages, row classes, the employer's
    sums and the total lines. Usable before any rate exists (technical programme, work breakdown)."""
    if not any("row_class" in it for it in boq["items"]):
        classify(boq)
    bills = OrderedDict()
    for it in boq["items"]:
        b = bills.setdefault(it.get("group") or "General", dict(name=it.get("group") or "General", pages=[], items=[], classes=Counter(),
                                                                  employer_sums=0.0, quantities=0))
        if it["page"] not in b["pages"]:
            b["pages"].append(it["page"])
        b["items"].append(it["id"])
        b["classes"][it["row_class"]] += 1
        if it["row_class"] in EMPLOYER_SUMS:
            b["employer_sums"] += it.get("given_amount") or 0
        if it["row_class"] == "measured" and it.get("qty"):
            b["quantities"] += 1
    page_bill = {p: name for name, b in bills.items() for p in b["pages"]}
    totals = []
    for t in boq.get("totals") or []:
        totals.append(dict(page=t["page"], text=t["text"], row_class=t.get("row_class") or total_class(t["text"]),
                           bill=page_bill.get(t["page"])))
    for b in bills.values():
        b["classes"] = dict(b["classes"])
        b["employer_sums"] = round(b["employer_sums"], 2)
        b["total_lines"] = [x for x in totals if x["bill"] == b["name"]]
    summ = summary_pages(doc, boq) if doc is not None else []
    # the grand summary that carries to the Form of Tender is the tender's own final structure
    final = next((s for s in reversed(summ) if s.get("to_form_of_tender")), None) or \
        next((s for s in reversed(summ) if s["kind"] == "grand_summary" and len(s["bills"]) > 1), None)
    tax = (final or {}).get("tax") or next((s["tax"] for s in summ if s.get("tax") and s["tax"]["treatment"] != "unclear"), None) or \
        next((s["tax"] for s in summ if s.get("tax")), None)
    hierarchy, h_findings = parents(doc, boq, (final or {}).get("page"), (final or {}).get("bills") or [])
    classes = Counter(it["row_class"] for it in boq["items"])
    return {"schema": "studio.boq-structure.v1", "bills": list(bills.values()), "row_classes": dict(classes),
            "payable": sum(classes[c] for c in PAYABLE), "never_priced": sum(classes[c] for c in NEVER_PRICED),
            "employer_sums": round(sum(b["employer_sums"] for b in bills.values()), 2),
            "summary_pages": summ, "grand_summary_page": (final or {}).get("page"), "grand_summary_order": (final or {}).get("bills") or [],
            "summary_bills": hierarchy, "hierarchy_findings": h_findings,
            "tax": tax, "total_lines": len(totals)}


# ------------------------------------------------------------------ reconciliation of a priced bill
def authority(summary, rec):
    """One commercial total: the reconciled figure replaces the pricing summary's sum everywhere it is read
    (workbook, QS run total, approval, Form of Tender). The raw sum of amounts is kept for comparison."""
    summary = dict(summary)
    summary["line_sum"] = summary.get("total")
    summary.update(total=rec["total"], subtotal=rec["subtotal"], tax=rec["tax"], tax_rate=rec["tax_rate"], tax_treatment=rec["tax_treatment"],
                   reconciliation=dict(complete=rec["complete"], findings=[{k: f[k] for k in ("code", "severity", "detail")} for f in rec["findings"]],
                                       summary_bills=[{k: b[k] for k in ("bill", "text", "amount")} for b in rec.get("summary_bills") or []]))
    return summary


def reconcile(items, struct=None, tax_rate=None, rates_include_vat=None):
    """Items -> bills -> grand total, deterministically, with the defects a QS would reject.
    Never prices anything; reports. tax_rate: the tender's stated rate (percent), or struct['tax']."""
    findings = []

    def find(code, severity, detail, ids=()):
        findings.append(dict(code=code, severity=severity, detail=detail, items=list(ids)[:50]))
    if struct is None:
        struct = structure({"items": items, "totals": []})
    by_id = {it["id"]: it for it in items}
    bad = [it["id"] for it in items if it.get("row_class") in NEVER_PRICED and (it.get("amount") or 0) and it.get("status") != "user"]
    if bad:
        find("priced_non_payable", "critical", f"{len(bad)} descriptive or instruction row(s) carry an amount", bad)
    kept = [it["id"] for it in items if it.get("row_class") in NEVER_PRICED and (it.get("amount") or 0) and it.get("status") == "user"]
    if kept:
        find("user_priced_descriptive", "review", f"{len(kept)} descriptive row(s) priced by the QS: confirm they are payable", kept)
    changed = [it["id"] for it in items if it.get("row_class") in EMPLOYER_SUMS and it.get("given_amount") is not None
               and it.get("amount") is not None and abs((it["amount"] or 0) - it["given_amount"]) > 0.5]
    if changed:
        find("employer_sum_changed", "critical", f"{len(changed)} provisional / PC sum(s) differ from the printed amount", changed)
    unpriced = [it["id"] for it in items if it.get("row_class") in PAYABLE and it.get("amount") is None]
    if unpriced:
        find("unpriced_payable", "blocking", f"{len(unpriced)} payable row(s) have no amount", unpriced)
    bills, grand = [], 0.0
    for b in struct["bills"]:
        rows = [by_id[i] for i in b["items"] if i in by_id]
        amt = round(sum(r.get("amount") or 0 for r in rows if r.get("row_class") not in NEVER_PRICED), 2)
        payable = [r for r in rows if r.get("row_class") in PAYABLE]
        bills.append(dict(name=b["name"], amount=amt, payable=len(payable), unpriced=sum(1 for r in payable if r.get("amount") is None),
                          employer_sums=b["employer_sums"]))
        if not amt and payable:
            find("bill_zero", "blocking", f"{b['name']}: the bill totals zero")
        grand += amt
    grand = round(grand, 2)
    parents_out = []
    if struct.get("summary_bills"):
        counted = set()
        for pb in struct["summary_bills"]:
            secs = []
            for sec in pb["sections"]:
                counted.update(sec["items"])
                secs.append(dict(name=sec["name"], amount=round(sum(by_id[i].get("amount") or 0 for i in sec["items"] if i in by_id
                                                                    and by_id[i].get("row_class") not in NEVER_PRICED), 2)))
            parents_out.append(dict(bill=pb["bill"], text=pb["text"], pages=pb["pages"], sections=secs,
                                    amount=round(sum(x["amount"] for x in secs), 2)))
        orphans = [it["id"] for it in items if it["id"] not in counted and it.get("row_class") not in NEVER_PRICED]
        if orphans:
            find("orphan_rows", "blocking", f"{len(orphans)} row(s) carry to no grand-summary bill", orphans)
        top = round(sum(x["amount"] for x in parents_out), 2)
        if abs(top - grand) > 0.5 and not orphans:
            find("hierarchy_mismatch", "critical", f"Grand-summary bills total {top:,.2f} but the rows total {grand:,.2f}")
        findings.extend(struct.get("hierarchy_findings") or [])
    t = struct.get("tax") or {}
    rate = tax_rate if tax_rate is not None else (t.get("rate") if t.get("treatment") == "added" else None)
    treatment = "added" if rate else (t.get("treatment") or "not_stated")
    if treatment in ("not_stated", "unclear") and tax_rate is None:
        find("tax_not_stated", "review", "The grand summary does not state how VAT is treated: confirm whether the rates include VAT")
    if treatment == "inclusive" and rates_include_vat is False:
        find("rates_exclude_vat", "blocking", "The tender's total is VAT inclusive but the pricing policy's rates exclude VAT: "
             "adjust the rates or the policy before the total is carried to the Form of Tender")
    if treatment == "added" and rates_include_vat:
        find("vat_twice", "blocking", "The grand summary adds VAT but the pricing policy's rates already include it: VAT would be counted twice")
    tax = round(grand * rate / 100, 2) if rate else None
    order = [x["bill"] for x in struct.get("grand_summary_order") or []]
    return {"schema": "studio.boq-reconciliation.v1", "summary_bills": parents_out, "bills": bills, "subtotal": grand, "tax_treatment": treatment, "tax_rate": rate, "tax": tax,
            "total": round(grand + (tax or 0), 2), "grand_summary_order": order,
            "complete": not any(f["severity"] in ("critical", "blocking") for f in findings), "findings": findings}
