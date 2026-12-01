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
        body = it.get("text") or ""
        if it.get("unit") in (None, "item", "sum") and len(body) > 150 and re.search(r"\bshall\b|\bwill\b", body, re.I):
            # a preliminaries clause that mentions attendance or profit is a clause, not a percentage line
            c = prelim_class(dict(it, kind="prelim"))
            return c if c in NEVER_PRICED else "prelim_included"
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
    lone = [r for r in out if re.fullmatch(r"\(?(?:[0-9]{1,2}(?:\.0{1,2})?|[IVX]{1,5})[).]?", r[1].strip())]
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


NUMBERED = re.compile(r"^\(?([0-9]{1,2}|[IVX]{1,5}|[A-H])(?:\.0{1,2})?[).:]?\s+([A-Z][A-Z0-9 ,&'’()/\-]{3,90})$")  # '4.00 BUILDERS WORK' too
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
        flat_ = re.sub(r"\s+", " ", text)
        # a grand summary is often titled on a page of its own ('GRAND SUMMARY', then the table on the next page), and its
        # table need not repeat the word: the total carried to the Form of Tender marks it
        titled = p > 1 and len(doc[p - 2].get_text().strip()) < 80 and re.search(r"grand\s+summary|main\s+summary", doc[p - 2].get_text(), re.I)
        to_tender_ = re.search(r"carried\s+to\s+(?:the\s+)?form\s+of\s+tender|grand\s+total", flat_, re.I)
        if p in item_pages or not (re.search(r"\b(summary|collection)\b", text, re.I) or titled or to_tender_):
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
        grand = bool(re.search(r"grand\s+summary|main\s+summary|general\s+summary|summary\s+of\s+bills", text, re.I) or titled)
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
        # percentage additions printed on the summary itself ('ADD CONTINGENCY (7.5%)'): part of the tender sum, applied to
        # the subtotal of the bills above them (VAT is read separately)
        adds = [dict(text=m.group(0).strip()[:80], name=m.group(1).strip(), rate=float(m.group(2)))
                for m in re.finditer(r"add\s+((?!v\.?a\.?t|value)[a-z][a-z &'’/\-]{2,40}?)\s*\(?\s*@?\s*(\d{1,2}(?:\.\d+)?)\s*%", flat, re.I)]
        out.append(dict(page=p, kind="grand_summary" if grand or to_tender else "summary", bills=lines, tax=tax, to_form_of_tender=to_tender,
                        additions=adds))
    return out


# ------------------------------------------------------------------ parent bills: sections -> grand summary lines
CLOSES = re.compile(r"carried\s+(?:forward\s+)?to\s+(?:the\s+)?(?:main\s+)?grand\s+summary|to\s+(?:the\s+)?grand\s+summary|"
                    r"carried\s+to\s+grand|grand\s+summary\s+page\s+of\s+the\s+main", re.I)
# 'Total for General Preliminaries Carried to Summary of Bill No. 1': a bill's own summary - top level in some tenders (Kajiado's
# grand summary lists each preliminaries bill), an element closing in others (Nyamache): used only when it fits the summary
BILL_SUMMARY_CLOSE = re.compile(r"carried\s+to\s+(?:the\s+)?summary\s+of\s+bill", re.I)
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


def _stems(text):
    return {re.sub(r"(IES|ES|S)$", "", w) for w in _tokens(text)}


def _score(seg_text, line_text, close_text=""):
    """How well a section matches a grand-summary line: shared trades and words, and above all the words of the line that
    closes the section ('TOTAL FOR GARBAGE RECEPTACLES CARRIED TO GRAND SUMMARY' names its bill)."""
    tl, ts = _trades(line_text), _trades(seg_text)
    return 3 * len(tl & ts) + len(_tokens(line_text) & _tokens(seg_text)) + 4 * len(_stems(line_text) & _stems(close_text))


def _assign(segs, lines):
    """One-to-one by name: each section to the line its own words (above all its closing line) match best, greedily by
    score. None unless every section gets a different line with a positive score and no tie."""
    cand = sorted(((_score(sg["text"], ln["text"], _close_words(sg["close_text"])), i, j) for i, sg in enumerate(segs)
                   for j, ln in enumerate(lines)), reverse=True)
    used_s, used_l, pairs = set(), set(), {}
    for sc, i, j in cand:
        if sc <= 0 or i in used_s or j in used_l:
            continue
        rivals = [x for x, ii, jj in cand if ii == i and jj not in used_l and jj != j]
        if rivals and rivals[0] == sc:
            return None  # ambiguous: keep the tender's order and report
        used_s.add(i)
        used_l.add(j)
        pairs[i] = j
    if len(pairs) != len(segs):
        return None
    return [(segs[i], lines[pairs[i]]) for i in range(len(segs))]


def _close_words(text):
    """The bill's own name in its closing line: the words just before 'carried to ... summary'."""
    t = text or ""
    ms = list(re.finditer(r"total\s+(?:amount\s+)?(?:for|of)?\s*([A-Za-z0-9 .&'’()/\-]{3,80}?)\s+(?:carried|to\s+(?:the\s+)?grand)", t, re.I))
    if ms:
        return ms[-1].group(1)
    cut = [m.start() for m in re.finditer(r"carried\s+(?:forward\s+)?to|to\s+(?:the\s+)?grand", t, re.I)]
    return t[max(0, cut[-1] - 60):cut[-1]] if cut else t[-80:]


def _named_trade(text):
    """The specialist trade a section names itself by (mechanical / electrical installations), if any."""
    t = (text or "").upper()
    hits = [k for k in ("MECHANICAL", "ELECTRICAL") if re.search(k[:8], t)]
    return hits[0] if len(hits) == 1 else None


def _summary_of_summaries(flat):
    """A trade's own summary page: it lists the summaries of several buildings ('SUMMARY FOR MECHANICAL SERVICES FOR
    MARKET ...', '... FOR COLDROOMS ...') or is titled as the trade's grand summary page. Returns the trade."""
    many = len(re.findall(r"\bsummary\s+for\b", flat, re.I)) >= 2
    titled = re.search(r"grand\s+summary\s+page\s+(?:for\s+)?(?:the\s+)?(electrical|mechanical)", flat, re.I)
    if not (many or titled):
        return None
    t = _named_trade(titled.group(1) if titled else flat)
    return t


def parents(doc, boq, final_page, lines):
    """The tender's own hierarchy: every page of the bill belongs to the parent bill closed by the next
    'carried to grand summary' line; each parent maps to one grand-summary line (in order when the counts
    agree, by name otherwise). Sets it['summary_bill'] on every item; returns the parents and any findings."""
    items = boq["items"]
    if not items or doc is None:
        return [], []
    if not lines:
        return [], [dict(code="no_grand_summary", severity="review", items=[],
                         detail="No grand summary carried to the Form of Tender was found: the bills reconcile to their own total")]
    lo = min(it["page"] for it in items)
    hi = final_page or max(it["page"] for it in items)
    base = _segments(doc, items, lo, hi, False)
    if len(base) != len(lines) or _assign(base, lines) is None:
        alt = _segments(doc, items, lo, hi, True)
        if len(alt) == len(lines) and _assign(alt, lines) is not None:
            base = alt
    return _pair(items, base, lines)


def _segments(doc, items, lo, hi, bill_summaries):
    closes, trade_pages = [], {}
    for p in range(lo, hi):
        flat = re.sub(r"\s+", " ", doc[p - 1].get_text())
        m = CLOSES.search(flat) or (BILL_SUMMARY_CLOSE.search(flat) if bill_summaries else None)
        trade = _summary_of_summaries(flat)
        if m or trade:
            closes.append((p, flat[max(0, m.start() - 120):m.end()] if m else f"TOTAL FOR {trade} INSTALLATIONS CARRIED TO GRAND SUMMARY"))
            if trade:
                trade_pages[p] = trade
    item_pages = {it["page"] for it in items}
    segs, start = [], lo
    for p, text in closes + [(hi, "")]:
        pages = list(range(start, p + 1))
        merged = p in trade_pages and segs and _named_trade(segs[-1]["text"]) == trade_pages[p]
        if any(x in item_pages for x in pages) or merged:
            titles = [re.sub(r"\s+", " ", doc[x - 1].get_text()).strip()[:80] for x in pages
                      if x not in item_pages and len(doc[x - 1].get_text().strip()) < 160]
            heads = [h for it in items if it["page"] in pages for h in (it.get("headings") or [])[:2]] + \
                    [it.get("building") or "" for it in items if it["page"] in pages]
            seg = dict(pages=[pages[0], pages[-1]], close_text=text, text=" ".join([text] + titles + heads[:40]))
            if p in trade_pages:
                # a trade's own summary page (mechanical services for each building, then their total): the sections it
                # summarises - those before it of the same trade - are one bill of the grand summary, not several
                trade = trade_pages[p]
                while segs and _named_trade(segs[-1]["text"]) == trade:
                    prev = segs.pop()
                    seg = dict(pages=[prev["pages"][0], seg["pages"][1]], close_text=text, text=prev["text"] + " " + seg["text"])
            segs.append(seg)
        start = p + 1
    return segs


def _pair(items, segs, lines):
    findings, out = [], []
    by_name = _assign(segs, lines) if len(segs) == len(lines) else None
    if by_name is not None:
        pairs = by_name  # every section names exactly one line: the tender's page order need not follow the summary's
    elif len(segs) == len(lines):
        pairs = list(zip(segs, lines))
        for sg, ln in pairs:
            best = max(lines, key=lambda l: _score(sg["text"], l["text"]))
            if _score(sg["text"], best["text"]) > _score(sg["text"], ln["text"]):
                findings.append(dict(code="summary_name_mismatch", severity="blocking",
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
            findings.append(dict(code="summary_line_without_bill", severity="blocking", detail=f"'{ln['text']}' has no priced pages", items=[]))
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
            "tax": tax, "additions": (final or {}).get("additions") or [], "total_lines": len(totals)}


# ------------------------------------------------------------------ reconciliation of a priced bill
def authority(summary, rec):
    """One commercial total: the reconciled figure replaces the pricing summary's sum everywhere it is read
    (workbook, QS run total, approval, Form of Tender). The raw sum of amounts is kept for comparison."""
    summary = dict(summary)
    summary["line_sum"] = summary.get("total")
    summary.update(total=rec["total"], subtotal=rec["subtotal"], tax=rec["tax"], tax_rate=rec["tax_rate"], tax_treatment=rec["tax_treatment"],
                   additions=rec.get("additions") or [],
                   reconciliation=dict(complete=rec["complete"], pricing=rec.get("pricing"),
                                       findings=[{k: f[k] for k in ("code", "severity", "detail")} for f in rec["findings"]],
                                       summary_bills=[{k: b[k] for k in ("bill", "text", "amount")} for b in rec.get("summary_bills") or []]))
    return summary


RESOLVABLE = {"summary_name_mismatch", "summary_line_without_bill", "section_not_in_summary", "no_grand_summary", "tax_not_stated",
              "qs_reclassified"}   # a QS may resolve these explicitly (recorded); never a priced descriptive row, a changed
                                   # employer's sum, VAT counted twice or a hierarchy that does not add up


def reconcile(items, struct=None, tax_rate=None, rates_include_vat=None, resolutions=None):
    """Items -> bills -> grand total, deterministically, with the defects a QS would reject.
    Never prices anything; reports. tax_rate: the tender's stated rate (percent), or struct['tax']."""
    findings = []

    def find(code, severity, detail, ids=()):
        findings.append(dict(code=code, severity=severity, detail=detail, items=list(ids)[:50]))
    if struct is None:
        struct = structure({"items": items, "totals": []})
    by_id = {it["id"]: it for it in items}
    bad = [it["id"] for it in items if it.get("row_class") in NEVER_PRICED and (it.get("amount") or 0)]
    if bad:  # a price on a never-priced row without the recorded reclassification: never counted, never approved
        find("priced_non_payable", "critical", f"{len(bad)} descriptive or instruction row(s) carry an amount", bad)
    moved = [it["id"] for it in items if it.get("reclassified")]
    if moved:
        find("qs_reclassified", "review", f"{len(moved)} row(s) the reader did not treat as payable were priced by the QS and "
             "reclassified as payable: confirm", moved)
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
        # commercial review: a bill carrying a large share of the payable work but a tiny share of the value
        pay = {pb["bill"]: [by_id[i] for sec in pb["sections"] for i in sec["items"] if i in by_id and by_id[i].get("row_class") in PAYABLE]
               for pb in struct["summary_bills"]}
        n_all = sum(len(v) for v in pay.values()) or 1
        v_all = sum(x["amount"] for x in parents_out) or 0
        for pb in parents_out:
            rows_ = pay.get(pb["bill"]) or []
            r_share, v_share = len(rows_) / n_all, (pb["amount"] / v_all if v_all else 0)
            if v_all and r_share >= 0.10 and v_share < r_share / 10:
                open_ = sum(1 for x in rows_ if x.get("amount") is None)
                find("bill_underpriced", "review", f"{pb['text']}: {r_share:.0%} of the payable rows but {v_share:.1%} of the value"
                     + (f" ({open_} row(s) unpriced)" if open_ else "") + ": commercial review before approval", [x["id"] for x in rows_[:50]])
        orphans = [it["id"] for it in items if it["id"] not in counted and it.get("row_class") not in NEVER_PRICED]
        if orphans:
            find("orphan_rows", "blocking", f"{len(orphans)} row(s) carry to no grand-summary bill", orphans)
        top = round(sum(x["amount"] for x in parents_out), 2)
        if abs(top - grand) > 0.5 and not orphans:
            find("hierarchy_mismatch", "critical", f"Grand-summary bills total {top:,.2f} but the rows total {grand:,.2f}")
    findings.extend(f for f in struct.get("hierarchy_findings") or [] if f not in findings)
    for f in findings:
        if f["code"] in RESOLVABLE and f["code"] in (resolutions or {}):
            f.update(severity="resolved", resolution=resolutions[f["code"]])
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
    # the grand summary's own percentage additions (contingency...), on the subtotal of the bills, before tax
    additions = [dict(a, amount=round(grand * a["rate"] / 100, 2)) for a in struct.get("additions") or []]
    taxable = round(grand + sum(a["amount"] for a in additions), 2)
    tax = round(taxable * rate / 100, 2) if rate else None
    order = [x["bill"] for x in struct.get("grand_summary_order") or []]
    unp = unpriced_rows(items)
    return {"schema": "studio.boq-reconciliation.v1", "pricing": {k: v for k, v in unp.items() if k != "rows"}, "unpriced": unp["rows"],
            "summary_bills": parents_out, "bills": bills, "subtotal": grand, "additions": additions, "tax_treatment": treatment,
            "tax_rate": rate, "tax": tax, "total": round(taxable + (tax or 0), 2), "grand_summary_order": order,
            "complete": not any(f["severity"] in ("critical", "blocking") for f in findings), "findings": findings}


# ------------------------------------------------------------------ totals written on the original pages
AMOUNT_LINE = re.compile(r"total|carried|c\s*/\s*f|b\s*/\s*[fd]|brought|sub-?\s*total|collection\s*page", re.I)
SEGMENT_CLOSE = re.compile(r"carried\s*(?:forward\s*)?to\s*(?:the\s*)?summary|c\s*/\s*f\s*to\s*(?:the\s*)?summary", re.I)
COLLECT_CLOSE = re.compile(r"carried\s*(?:forward\s*)?to\s*(?:the\s*)?collection", re.I)


def total_writes(doc, items, totals, struct, rec):
    """Every total line of the original bill with the amount it must carry, from the reconciled hierarchy, so the
    priced tender pages, the workbook and the reconciliation agree:
      carried to collection / summary  -> that page's rows
      c/f to next page                 -> running total of the section to that page; b/f from previous page likewise
      brought forward from page N      -> on a collection page, the section's pages in order
      a parent bill's closing line     -> the parent's reconciled amount; a sub-bill total ("Total for Bill No. 3")
                                          -> that bill's sections within the parent
      the grand summary page           -> each grand-summary bill and the total carried to the Form of Tender
    Returns [{page, box, amount, line, basis}]; lines it cannot establish are left blank and listed (basis None)."""
    counted = [it for it in items if it.get("row_class") not in NEVER_PRICED]
    page_sum, group_pages = {it["page"]: 0.0 for it in items}, OrderedDict()
    for it in counted:
        page_sum[it["page"]] += it.get("amount") or 0
    for it in items:
        pages = group_pages.setdefault(it.get("group") or "General", [])
        if it["page"] not in pages:
            pages.append(it["page"])
    page_group = {}
    for g, ps in group_pages.items():
        for p in ps:
            page_group.setdefault(p, g)
    parents = {b["bill"]: b for b in (rec or {}).get("summary_bills") or []}
    hier = {b["bill"]: b for b in (struct or {}).get("summary_bills") or []}
    close_of = {b["pages"][1]: b["bill"] for b in hier.values()}
    item_pages = sorted(page_sum)
    writes, last_collection, closings = [], 0, []

    def running(group, upto):
        return sum(page_sum.get(p, 0) for p in group_pages.get(group, []) if p <= upto)
    by_page = OrderedDict()
    for t in sorted(totals or [], key=lambda x: (x["page"], x.get("y") or 0)):
        by_page.setdefault(t["page"], []).append(t)
    for page, lines in by_page.items():
        bf = [t for t in lines if re.search(r"brought\s+forward\s+from\s+page", t["text"], re.I)]
        if bf:
            parent = next((b for b in hier.values() if b["pages"][0] <= page <= b["pages"][1]), None)
            lo = max(last_collection, parent["pages"][0] - 1 if parent else 0)
            src = [p for p in item_pages if lo < p < page]
            for n, t in enumerate(bf):
                writes.append(dict(page=page, box=t.get("amount_box"), line=t["text"],
                                   amount=round(page_sum[src[n]], 2) if n < len(src) else None,
                                   basis=f"page {src[n]}" if n < len(src) else None))
            last_collection = page
        for t in lines:
            if t in bf:
                continue
            text = t["text"]
            amt, basis = None, None
            if not AMOUNT_LINE.search(text):
                continue          # a heading ("GRAND SUMMARY", "BILL NO. 1 - SUMMARY"), not a line that carries an amount
            if page in close_of and (CLOSES.search(text) or (re.search(r"\btotal\b", text, re.I) and re.search(r"carried\s+to\s*$", text, re.I))):
                b = parents.get(close_of[page])
                amt, basis = (b["amount"], f"grand-summary bill {b['bill']}") if b else (None, None)
            elif re.search(r"(?:to|from)\s*(?:the\s*)?(?:next|previous)\s*page|\bc\s*/\s*f\s*to\s*next|\bb\s*/\s*[fd]\b|brought\s*down", text, re.I):
                g = page_group.get(page) or page_group.get(max([p for p in item_pages if p < page] or [0]), None)
                upto = page if re.search(r"next|c\s*/\s*f", text, re.I) else max([p for p in group_pages.get(g, []) if p < page] or [0])
                amt, basis = round(running(g, upto), 2), f"running total of {g} to page {upto}"
            elif page in page_sum and SEGMENT_CLOSE.search(text):
                # "carried to summary" closes a section (an element): every row since the previous closing line
                parent = next((b for b in hier.values() if b["pages"][0] <= page <= b["pages"][1]), None)
                lo = max([c["page"] for c in closings if parent and parent["pages"][0] <= c["page"] < page] or
                         [(parent["pages"][0] - 1) if parent else page - 1])
                pages_ = [p for p in item_pages if lo < p <= page]
                amt, basis = round(sum(page_sum[p] for p in pages_), 2), f"pages {pages_[0]}-{pages_[-1]} since the previous closing line"
            elif t.get("row_class") == "carry_forward" and page in page_sum:
                amt, basis = round(page_sum[page], 2), f"page {page}"
            elif t.get("row_class") == "bill_total" and re.search(r"bill\s*no\.?\s*(\d+)", text, re.I):
                k = re.search(r"bill\s*no\.?\s*(\d+)", text, re.I).group(1)
                parent = next((b for b in hier.values() if b["pages"][0] <= page <= b["pages"][1]), None)
                secs = [s for s in (parent or {}).get("sections") or [] if re.search(rf"bill\s*no\.?\s*{k}\b", s["name"], re.I)]
                if secs:
                    ids = {i for s in secs for i in s["items"]}
                    amt = round(sum(it.get("amount") or 0 for it in counted if it["id"] in ids), 2)
                    basis = f"bill {k} of grand-summary bill {parent['bill']}"
            elif t.get("row_class") in ("collection", "bill_total") and bf and re.search(r"\btotal\b", text, re.I):
                amt, basis = round(sum(w["amount"] or 0 for w in writes if w["page"] == page), 2), "sum of the collection"
            elif page not in page_sum and (SEGMENT_CLOSE.search(text) or COLLECT_CLOSE.search(text)):
                # a closing line on a page with no rows of its own ("TOTAL CARRIED TO SUMMARY OF BILL"): the rows since
                # the previous such closing line within the same parent bill
                parent = next((b for b in hier.values() if b["pages"][0] <= page <= b["pages"][1]), None)
                lo = max([c["page"] for c in closings if parent and parent["pages"][0] <= c["page"] < page] or
                         [(parent["pages"][0] - 1) if parent else 0])
                pages_ = [p for p in item_pages if lo < p < page]
                if pages_ and parent:
                    amt, basis = round(sum(page_sum[p] for p in pages_), 2), f"pages {pages_[0]}-{pages_[-1]} since the previous closing line"
            if amt is not None and SEGMENT_CLOSE.search(text):
                closings.append(dict(page=page, amount=amt, line=text))
            if amt is None and page not in page_sum and re.search(r"carried\s*(?:forward\s*)?to\s*(?:the\s*)?(?:summary|form\s*of\s*tender|grand)|"
                                                                  r"c\s*/\s*f\s*to\s*summary", text, re.I):
                above = [w for w in writes if w["page"] == page and w["amount"] is not None]
                if above and all(w.get("y", 0) <= (t.get("y") or 0) for w in above):
                    amt, basis = round(sum(w["amount"] for w in above), 2), f"sum of the {len(above)} line(s) above on this page"
            if basis or t.get("row_class") != "collection":
                writes.append(dict(page=page, box=t.get("amount_box"), line=text, amount=amt, basis=basis, y=t.get("y")))
    # lines citing the tender's own page labels ("from pg M-13"): the labels are not printed in the page text and do not
    # map to PDF pages at a fixed distance, so no amount is written; the QS is shown the candidate closing lines
    for w in writes:
        if w["amount"] is not None or not re.search(r"\b(?:pg|page)\s*\.?\s*[A-Z]{1,5}\s*[-–]\s*\d*", w["line"], re.I):
            continue
        parent = next((b for b in hier.values() if b["pages"][0] <= w["page"] <= b["pages"][1]), None)
        toks = {t for t in re.findall(r"[A-Z]{4,}", w["line"].upper()) if t not in STOP | {"FROM", "CARRIED", "FORWARD", "PAGE"}}
        cands = [x for x in writes if x is not w and x["amount"] is not None and parent and parent["pages"][0] <= x["page"] < w["page"]
                 and re.search(r"collection|summary|c\s*/\s*f\s*to\s*summary", x["line"], re.I)]
        cands.sort(key=lambda x: (-len(toks & set(re.findall(r"[A-Z]{4,}", x["line"].upper()))), -x["page"]))
        w["why"] = "cites a page label the tender's text does not carry: QS to confirm which closing line it carries"
        w["candidates"] = [dict(page=x["page"], line=x["line"][:80], amount=x["amount"]) for x in cands[:3]]
    # element summaries ("1.0 SUBSTRUCTURES", "2.0 REINFORCED CONCRETE FRAME"): rows the reader keeps as descriptive on a
    # page of only such rows; each carries the payable rows of its parent bill filed under that element heading
    for page in sorted({it["page"] for it in items}):
        rows = [it for it in items if it["page"] == page]
        if not rows or any(it.get("row_class") not in NEVER_PRICED for it in rows) or len(rows) < 2:
            continue
        if not all(re.fullmatch(r"\d+(?:\.\d+)?", (it.get("ref") or "").strip()) for it in rows):
            continue
        parent = next((b for b in hier.values() if b["pages"][0] <= page <= b["pages"][1]), None)
        if parent is None:
            continue
        ids = {i for s in parent["sections"] for i in s["items"]}
        mine = [it for it in counted if it["id"] in ids and it["page"] < page]
        els = []
        for el in rows:
            words = [w.upper() for w in re.findall(r"[A-Za-z']{4,}", el.get("text") or "")][:2]
            if not words:
                continue
            under = [it for it in mine if all(w in " ".join(it.get("headings") or []).upper() + " " + (it.get("leadin") or "").upper()
                                              for w in words)]
            els.append((el, under))
        filed = {it["id"] for _, under in els for it in under}
        whole = round(sum(it.get("amount") or 0 for it in mine), 2)
        part = round(sum(it.get("amount") or 0 for it in mine if it["id"] in filed), 2)
        ok = abs(whole - part) <= 0.5 and len(filed) == sum(len(u) for _, u in els)   # every row in exactly one element
        segs = [c for c in closings if parent["pages"][0] <= c["page"] < page]
        if not ok and len(segs) == len(els) and abs(round(sum(c["amount"] for c in segs), 2) - whole) <= 0.5:
            # the tender's own element closings ("Total carried to summary of bill"), in order, one per element
            for (el, _), c in zip(els, segs):
                writes.append(dict(page=page, box=el.get("amount_box"), line=el["text"], amount=c["amount"],
                                   basis=f"element {el.get('ref')}: closing line on page {c['page']}"))
            continue
        for el, under in els:
            writes.append(dict(page=page, box=el.get("amount_box"), line=el["text"],
                               amount=round(sum(it.get("amount") or 0 for it in under), 2) if ok else None,
                               basis=f"element {el.get('ref')}: {len(under)} row(s)" if ok else None,
                               why=None if ok else f"element rows total {part:,.2f}; the bill's rows total {whole:,.2f}: left blank"))
    # the grand summary page: amounts beside the tender's own bill lines, then the total carried to the Form of Tender
    gp = (struct or {}).get("grand_summary_page")
    if doc is not None and gp and parents:
        page = doc[gp - 1]
        # the amount column: its header ('FOR TENDERER USE', 'AMOUNT'), the highest such word on the page - never the
        # signature block's "TENDERER'S NAME" further down
        col = page.search_for("TENDERER USE") or page.search_for("AMOUNT") or page.search_for("TENDERER")
        col = sorted(col, key=lambda r: r.y0)[:1]
        x0 = col[0].x0 if col else page.rect.width - 170
        # the column's right edge: the nearest vertical rule to the right of its header (never across the next column)
        rules = sorted(x for x in ([it[1].x for dr in page.get_drawings() for it in dr["items"]
                                     if it[0] == "l" and abs(it[1].x - it[2].x) < 1 and abs(it[1].y - it[2].y) > 40] +
                                    [it[1].x1 for dr in page.get_drawings() for it in dr["items"] if it[0] == "re" and it[1].width < 2 and it[1].height > 40])
                       if x > x0 + 40)
        x1 = (rules[0] - 4) if rules else x0 + 110
        for b in parents.values():
            words = [w for w in re.findall(r"[A-Za-z']{4,}", b["text"])][:2]
            hits = page.search_for(" ".join(words)) if words else []
            if hits:
                r = hits[0]
                writes.append(dict(page=gp, box=[x0, r.y0 - 2, x1, r.y1 + 2], line=b["text"], amount=b["amount"], basis=f"grand-summary bill {b['bill']}"))
        sub = page.search_for("SUB-TOTAL") or page.search_for("SUB TOTAL") or page.search_for("SUBTOTAL")
        if sub and rec.get("additions"):
            r = sub[0]
            writes.append(dict(page=gp, box=[x0, r.y0 - 2, x1, r.y1 + 2], line="Sub-total", amount=rec["subtotal"], basis="sum of the grand-summary bills"))
        for a in rec.get("additions") or []:
            hit = page.search_for(a["text"][:24])
            if hit:
                r = hit[0]
                writes.append(dict(page=gp, box=[x0, r.y0 - 2, x1, r.y1 + 2], line=a["text"], amount=a["amount"],
                                   basis=f"{a['rate']:g}% of the sub-total, as the grand summary states"))
        tot = page.search_for("CARRIED TO FORM OF TENDER") or page.search_for("FORM OF TENDER")
        if tot:
            r = tot[0]
            writes.append(dict(page=gp, box=[x0, r.y0 - 2, x1, r.y1 + 10], line="Total carried to Form of Tender", amount=rec["total"],
                               basis="reconciled total"))
    return writes


def note_writes(rec, writes):
    """Total lines of the original bill that could not be established are reported, never filled with a guess."""
    blank = [w for w in writes if w.get("amount") is None]
    if blank:
        rec["unestablished_lines"] = [dict(page=w["page"], line=w["line"][:90], why=w.get("why"), candidates=w.get("candidates") or [])
                                      for w in blank]
        rec["findings"].append(dict(code="total_lines_unestablished", severity="review", items=[],
                                    detail=f"{len(blank)} total line(s) on the tender's pages left blank (e.g. p{blank[0]['page']}: "
                                           f"{blank[0]['line'][:60]}){': ' + blank[0]['why'] if blank[0].get('why') else ''}"))
    rec["total_lines"] = dict(written=sum(1 for w in writes if w.get("amount") is not None), blank=len(blank))
    return rec


# ------------------------------------------------------------------ unpriced rows: what each needs (C05 diagnostics)
SUPPLY = re.compile(r"\b(supply|supplied|deliver|furnish|provide)\b.{0,80}\b(install|fix|mount|commission|connect)|\b(model|make|brand|"
                    r"approved\s+equivalent|or\s+similar|manufacturer)\b", re.I)


def unpriced_rows(items):
    """Every payable row without an amount, with the reason the engine stopped and what would settle it:
      rate_book_gap      no rate in a compatible unit  -> add the rate (or a QS rate)
      too_far            the nearest rate is too far    -> the QS chooses among the listed candidates
      market_candidate   a supplied product (make/model, supply and install) -> Market Agent research, then QS confirmation
      qs_decision        a preliminaries obligation named only in passing     -> payable, or included in the rates
      allowance_no_base  an allowance with no measured value to apply to
      percent_no_base    a percentage with no sums above it
    Nothing here prices a row."""
    rows = []
    for it in items:
        if it.get("row_class") not in PAYABLE or it.get("amount") is not None:
            continue
        basis = " ".join(it.get("basis") or [])
        text = it.get("resolved") or it.get("text") or ""
        if it.get("row_class") == "prelim_uncertain":
            reason, action = "qs_decision", "Decide whether this obligation is priced separately or included in the rates"
        elif it.get("kind") == "percent" or "Percentage line" in basis:
            reason, action = "percent_no_base", "No prime-cost or provisional sums above this percentage: check the bill or enter the rate"
        elif it.get("allowance"):
            reason, action = "allowance_no_base", "An allowance item with no measured value in its section: give an amount"
        elif SUPPLY.search(text):
            reason, action = "market_candidate", "A supplied product: run the Market Agent for supplier prices, then confirm the rate"
        elif "too far" in basis:
            reason, action = "too_far", "The nearest rate-book item is too different: choose a rate (candidates listed) or add one to the rate book"
        else:
            reason, action = "rate_book_gap", f"No rate in the rate book in '{it.get('unit') or 'no unit'}' for this work: add one or price it"
        rows.append(dict(id=it["id"], page=it.get("page"), ref=it.get("ref"), bill=it.get("summary_bill"), group=it.get("group"),
                         unit=it.get("unit"), qty=it.get("qty"), text=text[:160], reason=reason, action=action,
                         candidates=[dict(code=a.get("code"), description=(a.get("description") or "")[:80], unit=a.get("unit"),
                                          rate=a.get("rate"), score=a.get("score")) for a in (it.get("alternatives") or [])[:3]]))
    by_reason = Counter(r["reason"] for r in rows)
    by_bill = Counter(r["bill"] or "unassigned" for r in rows)
    payable = sum(1 for it in items if it.get("row_class") in PAYABLE)
    priced = sum(1 for it in items if it.get("row_class") in PAYABLE and it.get("amount") is not None)
    firm = sum(1 for it in items if it.get("row_class") in PAYABLE and it.get("status") in
               ("matched", "learned", "converted", "built_up", "scaled", "derived", "user", "fixed"))
    return dict(payable=payable, priced=priced, firm=firm, coverage_pct=round(100 * priced / payable, 1) if payable else None,
                firm_pct=round(100 * firm / payable, 1) if payable else None,
                by_reason=dict(by_reason), by_bill=dict(by_bill), rows=rows)


ROOT_CAUSE = {"extraction": "Studio did not read the item's description from the bill (extraction)",
              "unit": "The rate book prices this work, but in another unit (a conversion is needed)",
              "matching": "The rate book holds comparable items in this unit, but none close enough to use automatically",
              "rate_book_gap": "The rate book has no comparable work",
              "market": "A supplied product: supplier prices are needed (Market Agent)",
              "decision": "A QS decision (an obligation or an allowance)"}


GENERIC_WORDS = {"internal", "external", "double", "single", "surface", "surfaces", "finish", "finishes", "floor", "floors", "wall",
                 "walls", "type", "size", "sizes", "members", "unit", "units", "point", "points", "high", "long", "deep"}


def _keywords(text):
    from .match import tokens
    return {w for w in tokens(text) if len(w) > 3 and w not in GENERIC_WORDS and not re.fullmatch(r"[\d.x/\-\"]+(mm|m|cm)?", w)}


def diagnose_unpriced(rows, items, rates):
    """B2: the root cause of every unpriced row, so rate-book gaps are not confused with Studio's own extraction, unit
    and matching failures. Searches the rate book for items that share the row's work words (its own description and
    its lead-in); prices nothing and never proposes a rate. Adds root_cause / root_cause_label / evidence to each row."""
    from .match import COMPAT
    by_id = {it["id"]: it for it in items}
    idx = [(r, _keywords(r.get("description") or "")) for r in rates or []]
    for row in rows:
        it = by_id.get(row["id"]) or {}
        own = (it.get("resolved") or it.get("text") or "").strip()
        lead = it.get("leadin") or ""
        if row["reason"] in ("qs_decision", "allowance_no_base", "percent_no_base"):
            cause, ev = "decision", None
        elif row["reason"] == "market_candidate":
            cause, ev = "market", None
        elif not re.search(r"[A-Za-z]{3,}", re.sub(r"\b(ditto|dto|do|mm|nr|no|dia|diameter|thick|wide|high|long)\b", "", own, flags=re.I)) and not lead:
            cause, ev = "extraction", f"description read as '{own or '(blank)'}' with no lead-in"
        elif not own:
            cause, ev = "extraction", f"item line not read; only its lead-in: '{lead[:80]}'"
        else:
            mine, ctx = _keywords(own), _keywords(lead) | _keywords(" ".join((it.get("headings") or [])[-1:]))
            want = mine | ctx
            unit = it.get("unit") or row.get("unit")
            ok_units = COMPAT.get(unit, {unit})
            best_same = best_other = None
            for r, kw in idx:
                # comparable: shares the row's own work words (with its lead-in), and covers most of the rate's words
                n = len(want & kw)
                if not mine & kw or n < 2 or not kw or n / len(kw) < 0.4 or len(mine & kw) / len(mine) < 0.34:
                    continue
                tgt = "same" if r.get("unit") in ok_units else "other"
                cur = best_same if tgt == "same" else best_other
                if cur is None or n > cur[0]:
                    if tgt == "same":
                        best_same = (n, r)
                    else:
                        best_other = (n, r)
            if best_same:
                cause, ev = "matching", f"{best_same[1]['code']} '{best_same[1]['description'][:70]}' ({best_same[1]['unit']})"
            elif best_other:
                cause, ev = "unit", f"{best_other[1]['code']} '{best_other[1]['description'][:70]}' is priced per {best_other[1]['unit']}, the bill measures {unit or 'no unit'}"
            else:
                cause, ev = "rate_book_gap", None
        row.update(root_cause=cause, root_cause_label=ROOT_CAUSE[cause], evidence=ev)
    return dict(Counter(r["root_cause"] for r in rows))


def rate_book_gaps(rows):
    """The unpriced rows grouped as rate-book work: by trade (the row's bill) and unit, with how many rows and the
    best candidate, so the rates to add are known. From unpriced_rows(...)["rows"]."""
    g = OrderedDict()
    for r in rows:
        if r["reason"] not in ("rate_book_gap", "too_far", "market_candidate"):
            continue
        trade = re.sub(r"\s+", " ", (r.get("group") or "General")).split(" / ")[-1][:70]
        k = (trade, r.get("unit") or "-", r["reason"])
        x = g.setdefault(k, dict(trade=trade, unit=k[1], reason=r["reason"], rows=0, examples=[], best=None))
        x["rows"] += 1
        if len(x["examples"]) < 3:
            x["examples"].append(r["text"][:90])
        c = (r.get("candidates") or [None])[0]
        if c and (x["best"] is None or (c.get("score") or 0) > (x["best"].get("score") or 0)):
            x["best"] = c
    return sorted(g.values(), key=lambda x: -x["rows"])
