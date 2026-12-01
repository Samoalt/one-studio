"""Read a tender's Bills of Quantities the way a QS reads them.

Output: a list of bills/sections and, for every priceable line, an item with
  ref, own text, lead-in (the shared paragraph above it), headings (bill / element / section),
  unit, quantity, kind (measured | sum | prelim | fixed | percent), page, row position and the
  page's rate/amount column boxes, so prices can be written back onto the original page.

Layout-driven, not tender-specific: columns come from each page's header row
(ITEM / DESCRIPTION / UNIT / QTY / RATE / AMOUNT), text is grouped into blocks by vertical
spacing, and blocks are classified as heading, lead-in or item.
"""
import re
import statistics
import pymupdf as fitz

UNITS = {
    "sm": "m2", "m2": "m2", "m²": "m2", "sqm": "m2", "sq.m": "m2", "m^2": "m2",
    "cm": "m3", "m3": "m3", "m³": "m3", "cu.m": "m3",
    "lm": "m", "m": "m", "rm": "m", "lin.m": "m", "mtr": "m", "mtrs": "m",
    "kg": "kg", "kgs": "kg", "tonne": "t", "tonnes": "t", "t": "t", "ton": "t",
    "no": "nr", "no.": "nr", "nr": "nr", "nos": "nr", "nos.": "nr", "pcs": "nr", "pc": "nr", "each": "nr", "ea": "nr",
    "item": "item", "items": "item", "sum": "sum", "lump": "sum", "lump sum": "sum", "ls": "sum", "l.s": "sum", "lot": "lot", "lump": "sum",
    "pair": "pair", "pairs": "pair", "prs": "pair", "litre": "l", "set": "set", "sets": "set", "pr": "pair",
    "ltr": "l", "ltrs": "l", "litres": "l", "l": "l", "hr": "hr", "hrs": "hr", "day": "day", "days": "day",
    "%": "pct", "percent": "pct", "pct": "pct", "week": "week", "weeks": "week", "month": "month", "months": "month", "mth": "month", "pts": "point", "point": "point",
}
NUM = re.compile(r"^\(?-?[\d,]*\d(\.\d+)?\)?$")
TOTAL_LINE = re.compile(r"\b(carried|brought|b/f|c/f|collection|sub[- ]?total|total\b|summary|to main|to grand)", re.I)
HEAD_COLS = {
    "item": re.compile(r"^item$", re.I), "desc": re.compile(r"^description$", re.I),
    "unit": re.compile(r"^units?$", re.I), "qty": re.compile(r"^(qty\.?|quantity|quant\.?)$", re.I),
    "rate": re.compile(r"^rate(\s*\(kes\))?$", re.I),
    "amount": re.compile(r"^(amount|kshs\.?|kes|ksh\.?|total)$", re.I),
}


def _f(s):
    s = (s or "").strip("()").replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def header(page):
    """Find the column header row. Returns dict col -> x-centre and the header's bottom y."""
    words = page.get_text("words")
    rows = {}
    for w in words:
        rows.setdefault(round(w[3] / 4), []).append(w)
    best = None
    for k, ws in rows.items():
        # allow the header to span two close baselines (e.g. ITEM sits 3pt above DESCRIPTION)
        near = [w for kk in (k - 1, k, k + 1) for w in rows.get(kk, [])]
        found = {}
        for w in near:
            t = w[4].strip(":")
            for col, rx in HEAD_COLS.items():
                if rx.match(t) and col not in found:
                    found[col] = w
        if "desc" not in found and "item" in found and "unit" in found and ("rate" in found or "amount" in found):
            it_, un = found["item"], found["unit"]
            found["desc"] = (it_[2] + 6, it_[1], un[0] - 6, it_[3], "DESCRIPTION")   # implied column
        if "desc" in found and ("amount" in found or "rate" in found) and len(found) >= 3:
            if best is None or len(found) > len(best[0]) or (len(found) == len(best[0]) and min(w[1] for w in found.values()) < best[1]):
                best = (found, min(w[1] for w in found.values()), max(w[3] for w in found.values()))
    if not best:
        return None
    found, y0, y1 = best
    cols = {c: ((w[0] + w[2]) / 2, w[0], w[2]) for c, w in found.items()}
    return {"cols": cols, "y0": y0, "y1": y1}


def bands(page, hdr):
    """x-ranges for each column, from header word positions."""
    c = hdr["cols"]
    W = page.rect.width
    order = sorted(c.items(), key=lambda kv: kv[1][0])
    out = {}
    for n, (col, (xc, x0, x1)) in enumerate(order):
        left = 0 if n == 0 else (order[n - 1][1][2] + x0) / 2
        right = W if n == len(order) - 1 else (x1 + order[n + 1][1][1]) / 2
        out[col] = [left, right]
    if "desc" in out and "item" in out:
        # item refs sit under the ITEM header; descriptions start right after it
        out["item"][1] = min(out["item"][1], c["item"][2] + 3)
        out["desc"][0] = out["item"][1]
    # right edge of the table: rightmost long vertical rule, else just past the last header word
    vx = [max(it[1].x, it[2].x) for dr in page.get_drawings() for it in dr["items"]
          if it[0] == "l" and abs(it[1].x - it[2].x) < 1 and abs(it[1].y - it[2].y) > 80]
    vx += [it[1].x1 for dr in page.get_drawings() for it in dr["items"] if it[0] == "re" and it[1].width < 2 and it[1].height > 80]
    last_col = order[-1][0]
    edge = max(vx) if vx and max(vx) > c[last_col][2] else min(W - 24, c[last_col][2] + 40)
    out[last_col][1] = edge
    if "desc" in out:
        # description text runs up to whatever column header comes next (UNIT, or QTY in some bills)
        nxt = [k for k, _ in order if c[k][0] > c["desc"][0]]
        if nxt:
            k = nxt[0]
            out["desc"][1] = c[k][1] - 3
            out[k][0] = c[k][1] - 3
    return out


def lines_of(page, hdr, bnd):
    """Group words into visual lines below the header, split into columns."""
    words = [w for w in page.get_text("words") if w[1] > hdr["y1"] + 1]
    words.sort(key=lambda w: (w[3], w[0]))
    raw = []
    for w in words:
        if raw and abs(raw[-1]["y"] - w[3]) < 2.6:
            raw[-1]["w"].append(w)
            raw[-1]["y"] = max(raw[-1]["y"], w[3])
        else:
            raw.append({"y": w[3], "w": [w]})
    foot = page.rect.height - 60
    spans = [(fitz.Rect(sp["bbox"]), bool(sp["flags"] & 16) or "Bold" in sp["font"])
             for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"] if sp["text"].strip()]
    out = []
    for L in raw:
        if L["y"] > foot and re.search(r"page|\d+\s*of\s*\d+|\bbill\b|SDHUD|^\d+$", " ".join(w[4] for w in L["w"]), re.I):
            continue
        cols = {k: [] for k in bnd}
        for w in sorted(L["w"], key=lambda w: w[0]):
            xc = (w[0] + w[2]) / 2
            for k, (a, b) in bnd.items():
                if a <= xc < b:
                    cols[k].append(w)
                    break
        txt = {k: " ".join(w[4] for w in v) for k, v in cols.items()}
        # a header printed QTY | UNIT over data laid out unit | quantity (or the reverse): the cells say which is which
        if unit_of(txt.get("qty", "").strip()) and NUM.match(txt.get("unit", "").strip() or "x") and not unit_of(txt.get("unit", "").strip()):
            txt["qty"], txt["unit"] = txt["unit"], txt["qty"]
        if txt.get("unit") and not txt.get("qty", "").strip() and NUM.match(txt.get("rate", "").strip() or "x") \
                and not txt.get("amount", "").strip():
            txt["qty"], txt["rate"] = txt["rate"], ""
        dx0, dx1 = bnd.get("desc", (0, 0))
        ls = [bd for r, bd in spans if abs(r.y1 - L["y"]) < 3 and dx0 <= (r.x0 + r.x1) / 2 < dx1]
        out.append({"y": L["y"], "y0": min(w[1] for w in L["w"]), "cols": txt, "bold": bool(ls) and all(ls),
                    "x0": min(w[0] for w in L["w"]), "words": L["w"]})
    return out


def is_heading(text):
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 3:
        return False
    up = sum(c.isupper() for c in letters) / len(letters)
    return up > 0.8 and len(text) < 80


def unit_of(s):
    s = (s or "").strip().lower().rstrip(":")
    return UNITS.get(s) or UNITS.get(s.rstrip("."))


def page_kind(page):
    t = page.get_text().upper()
    if not re.search(r"\bITEM\b", t):
        return None
    if "DESCRIPTION" not in t and not (re.search(r"\bUNIT\b", t) and re.search(r"\bRATE\b", t)):
        return None
    if re.search(r"\bUNIT\b", t) and re.search(r"\bQTY\.?\b|QUANTITY", t):
        return "measured"
    if "AMOUNT" in t or "KSHS" in t:
        return "prelim"
    return None


def extract(doc, pages=None):
    pages = range(len(doc)) if pages is None else pages
    items, totals, page_cols = [], [], {}
    ctx = {"bill": None, "element": None, "headings": [], "building": None, "sub": None}
    leadin, leadin_items = [], 0
    for i in pages:
        page = doc[i]
        kind = page_kind(page)
        if not kind:
            continue
        hdr = header(page)
        if not hdr:
            continue
        bnd = bands(page, hdr)
        if "amount" not in bnd and "rate" not in bnd:
            continue
        page_cols[i] = {k: v for k, v in bnd.items()}
        # running page header above the column header (building / bill names)
        top = " / ".join(" ".join(w[4] for w in sorted(ws, key=lambda w: w[0]))
                         for ws in _rows([w for w in page.get_text("words") if w[3] < hdr["y0"] - 2]))
        ctx["_has_top"] = bool(top.strip())
        if top.strip() and top.strip()[:120] != ctx["building"]:
            ctx["building"] = top.strip()[:120]
            ctx["bill"], ctx["element"], ctx["headings"] = None, None, []
            leadin, leadin_items = [], 0
        L = lines_of(page, hdr, bnd)
        if not L:
            continue
        gaps = [b["y"] - a["y"] for a, b in zip(L, L[1:]) if 0 < b["y"] - a["y"] < 30]
        lh = statistics.median(gaps) if gaps else 11
        thr = max(1.45 * min(lh, 14), 12.5)
        # blocks of consecutive lines
        blocks, cur = [], []
        for ln in L:
            if cur and ln["y"] - cur[-1]["y"] > thr:
                blocks.append(cur)
                cur = []
            cur.append(ln)
        if cur:
            blocks.append(cur)
        for blk in blocks:
            # running totals ("Carried to collection", "Total B/F") are never part of an item
            tl = [l for l in blk if TOTAL_LINE.search(" ".join(l["cols"].values())) and not unit_of(l["cols"].get("unit"))]
            for l in tl:
                totals.append({"page": i + 1, "y": l["y"], "text": " ".join(l["cols"].values()).strip()[:120],
                               "amount_box": _box(page, bnd, l, "amount")})
            blk = [l for l in blk if l not in tl]
            if not blk:
                continue
            text = " ".join(l["cols"].get("desc", "") for l in blk).strip()
            all_text = " ".join(" ".join(l["cols"].values()) for l in blk)
            refl = [(l["y"], l["cols"].get("item", "").strip()) for l in blk if l["cols"].get("item", "").strip()]
            refs = [r for _, r in refl]

            def ref_near(y):
                if not refl:
                    return ""
                return min(refl, key=lambda t: abs(t[0] - y))[1]
            anchors = [l for l in blk if unit_of(l["cols"].get("unit")) and (
                NUM.match((l["cols"].get("qty") or "").strip() or "x")
                or unit_of(l["cols"].get("unit")) in ("item", "sum", "lot", "pct"))]
            amt_lines = [l for l in blk if NUM.match((l["cols"].get("amount") or "").replace(" ", "") or "x")]
            # "Lump" / "Sum" written on two lines is one unit, not two items
            if len(anchors) > 1:
                bare = lambda l: not (l["cols"].get("desc") or "").strip() and not (l["cols"].get("qty") or "").strip()  # noqa: E731
                keep = []
                for a in anchors:
                    if keep and bare(a) and a["y"] - keep[-1]["y"] < 15 and unit_of(a["cols"]["unit"]) in ("sum", "item", "lot"):
                        continue
                    keep.append(a)
                anchors = keep
            listed = [l for l in blk if not unit_of(l["cols"].get("unit")) and l["cols"].get("desc", "").strip()
                      and NUM.match((l["cols"].get("amount") or "x").replace(" ", "")) and kind == "measured"
                      and not TOTAL_LINE.search(" ".join(l["cols"].values()))]
            if listed and not anchors:
                for l in listed:
                    items.append(_item(ctx, leadin, ref_near(l["y"]), l["cols"]["desc"], "sum", 1.0, "measured", i, [l], page, bnd,
                                       _f(l["cols"]["amount"]), anchor=l))
                    items[-1]["kind"] = "fixed"
                leadin_items += len(listed)
                continue
            if TOTAL_LINE.search(all_text) and not anchors:
                totals.append({"page": i + 1, "y": blk[-1]["y"], "text": all_text.strip()[:120],
                               "amount_box": _box(page, bnd, blk[-1], "amount")})
                continue
            if not text and not anchors:
                continue
            if not anchors and kind == "measured":
                if len(blk) == 1 and is_heading(text) and not refs:
                    _set_heading(ctx, text)
                    leadin, leadin_items = [], 0
                elif refs and not re.search(r"[a-z]{3}", text) and is_heading(text):
                    _set_heading(ctx, text)
                    leadin, leadin_items = [], 0
                else:
                    if leadin_items and len(blk) <= 1 and len(text) < 45 and not refs and not text.rstrip().endswith((":", ";", "-")):
                        ctx["sub"] = text          # short line between items: a sub-heading (e.g. "Reducers")
                        continue
                    if leadin_items:
                        leadin, leadin_items = [], 0
                    ctx["sub"] = None
                    leadin.append((refs[0] + " " if refs else "") + text)
                continue
            if kind == "prelim" and not anchors:
                # preliminaries: each referenced clause is a row; structure.classify decides whether it is payable
                if len(blk) == 1 and is_heading(text) and not refs:
                    _set_heading(ctx, text)
                    continue
                if not refs:
                    continue
                last = blk[-1]
                given = _f(last["cols"].get("amount", "")) if amt_lines else None
                items.append(_item(ctx, [], refs[0], text, "item", 1, "prelim", i, blk, page, bnd, given))
                continue
            # measured items: one block may hold several anchors (sub-items i), ii) ...)
            if len(anchors) > 1:
                starts = []
                for a in anchors:
                    above = [y for y, r in refl if a["y"] - 14 <= y <= a["y"] + 0.5 and (not starts or y > starts[-1] + 0.5)]
                    st = max(above) if above else a["y0"]
                    # the item's own text may start a line or two above its ref/qty line
                    prev_lim = (starts[-1] if starts else -1e9)
                    starts.append(max(min(st, a["y0"]), prev_lim + 0.6) if not above else st)
                pre = [l for l in blk if l["y"] < starts[0] - 0.5]
                if pre:
                    leadin = leadin + [" ".join(((l["cols"].get("item") or "") + " " + (l["cols"].get("desc") or "")).strip() for l in pre)]
                for n, a in enumerate(anchors):
                    lo = starts[n] - 0.5
                    hi = starts[n + 1] - 0.5 if n + 1 < len(anchors) else 1e9
                    seg = [l for l in blk if lo <= l["y"] < hi]
                    kept = _trim_tail(seg, a, bnd)
                    dropped = [l for l in seg if l not in kept and l["y"] > a["y"]]
                    seg = kept
                    ref = (a["cols"].get("item") or "").strip() or ref_near(a["y"])
                    seg_text = " ".join(l["cols"].get("desc", "") for l in seg).strip()
                    items.append(_item(ctx, leadin, ref, seg_text, unit_of(a["cols"]["unit"]),
                                       (_q(a)), "measured", i, [a], page, bnd,
                                       _f(a["cols"].get("amount", "")) if a["cols"].get("amount") else None))
                    if dropped:
                        ctx["sub"] = " ".join(l["cols"].get("desc", "") for l in dropped).strip()
                leadin_items += len(anchors)
                continue
            a = anchors[0]
            ref = ref_near(a["y"])
            # when the ref sits on a line with text, the item starts there; lines above it are a new lead-in
            ref_line = next((l for l in blk if (l["cols"].get("item") or "").strip() == ref and ref
                             and (l["cols"].get("desc") or "").strip()), None)
            if ref_line is not None:
                above = [l for l in blk if l["y"] < ref_line["y"] - 1]
                # only a bold/underlined paragraph above is a lead-in; plain lines are the item wrapping above a centred ref
                if not (above and all(l["bold"] for l in above) and not ref_line["bold"]):
                    above = []
                if above:
                    if leadin_items:
                        leadin, leadin_items = [], 0
                        ctx["sub"] = None
                    leadin = leadin + [" ".join(l["cols"].get("desc", "") for l in above).strip()]
                    blk = [l for l in blk if l not in above]
            if _level(ref) == "letter" and leadin and _level(_lead_ref(leadin[-1])) == "letter":
                leadin, leadin_items = [], 0      # a new lettered item closes the previous lettered lead-in
            kept = _trim_tail(blk, a, bnd)
            dropped = [l for l in blk if l not in kept and l["y"] > a["y"]]
            text = " ".join(l["cols"].get("desc", "") for l in kept).strip()
            given = _f(a["cols"].get("amount")) if NUM.match((a["cols"].get("amount") or "x").replace(" ", "")) else None
            if given is None and len(amt_lines) == 1 and unit_of(a["cols"]["unit"]) in ("sum", "item", "lot"):
                given = _f(amt_lines[0]["cols"]["amount"])
            items.append(_item(ctx, leadin, ref, text, unit_of(a["cols"]["unit"]), _q(a), "measured",
                               i, blk, page, bnd, given, anchor=amt_lines[0] if given is not None and amt_lines else a))
            leadin_items += 1
            if dropped:
                ctx["sub"] = " ".join(l["cols"].get("desc", "") for l in dropped).strip()
    _fill_blank_descriptions(doc, items, page_cols)
    # summary / collection pages list bills, not work: drop anything extracted from them
    summ_pages = {it["page"] for it in items
                  if re.search(r"\bsummary\b", it["text"] + " " + " ".join(it["headings"][-2:]), re.I)}
    items = [it for it in items if it["page"] not in summ_pages and (it["text"] or it["leadin"])
             and not re.search(r"-\s*\d+\s*/\s*\d+\s*-?\s*$", it["text"])]          # page footers like "Preliminaries -1/2-"
    for it in items:
        it["group"] = _group(it)
    _classify_sums(items)
    resolve_ditto(items)
    for n, it in enumerate(items, 1):
        it["id"] = f"I{n:04d}"
    from .structure import classify
    return classify({"items": items, "totals": totals, "columns": page_cols})


def _q(a):
    if unit_of(a["cols"].get("unit")) == "pct":
        return None
    q = _f(a["cols"].get("qty"))
    return 1.0 if q is None else q


def _trim_tail(lines, anchor, bnd):
    """Keep lines after the anchor only while the text above them wraps to the column edge;
    a short line after a finished item is the next heading, not part of the item."""
    right = bnd["desc"][1] if "desc" in bnd else 1e9
    out = []
    for l in lines:
        if l["y"] <= anchor["y"] + 1:
            out.append(l)
            continue
        prev = out[-1] if out else None
        dws = [w for w in prev["words"] if bnd["desc"][0] <= (w[0] + w[2]) / 2 < right] if prev and "desc" in bnd else []
        wraps = bool(dws) and max(w[2] for w in dws) >= right - 70
        starts_lower = bool(re.match(r"^[a-z(&,]", (l["cols"].get("desc") or "").strip()))
        if wraps or starts_lower:
            out.append(l)
        else:
            break
    return out


def _group(it):
    """Building (from the running page header) and bill, e.g. 'GARBAGE RECEPTACLE ELECTRICAL INSTALLATIONS - BILL NO. 4'."""
    bill = next((h for h in it["headings"] if re.match(r"bill\s*no", h, re.I)), None)
    building = it.get("building")
    if bill:
        bill = re.sub(r"(?i)bill\s*no\.?\s*", "BILL NO. ", re.sub(r"\s+", " ", bill)).strip()
        bill = re.match(r"BILL NO\. [\w.\-]+", bill).group(0).rstrip(".-") if re.match(r"BILL NO\. [\w.\-]+", bill) else bill
    if building:
        b = " / ".join(building.split(" / ")[:3])
        return f"{b} - {bill}" if bill else b
    return bill or "General"


def _level(ref):
    r = (ref or "").strip("().")
    if re.fullmatch(r"[A-Z]{1,2}", r):
        return "letter"
    if re.fullmatch(r"[ivx]+|[a-z]", r):
        return "sub"
    if re.fullmatch(r"\d+(\.\d+)*", r):
        return "number"
    return None


def _lead_ref(text):
    m = re.match(r"^([A-Z]{1,2})\s", text or "")
    return m.group(1) if m else ""


def _rows(words):
    rows = {}
    for w in words:
        rows.setdefault(round(w[3] / 3), []).append(w)
    return [rows[k] for k in sorted(rows)]


def _set_heading(ctx, text):
    t = re.sub(r"\s+", " ", text).strip()
    m = re.search(r"bill\s*no\.?\s*[\w.\-]+[^a-z]*", t, re.I)
    if m:
        ctx["bill"] = m.group(0).strip(" -:")[:80]
        if not ctx.get("_has_top"):
            ctx["building"] = None
        ctx["element"] = None
        ctx["headings"] = []
        return
    m = re.search(r"element\s*no\.?\s*\d+\s*[-–:]?\s*[A-Z &]*", t, re.I)
    if m:
        ctx["element"] = m.group(0).strip(" -:")[:80]
        ctx["headings"] = []
        return
    ctx["headings"] = (ctx["headings"] + [t[:80]])[-3:]
    ctx["sub"] = None


def _box(page, bnd, line, col):
    if col not in bnd:
        return None
    a, b = bnd[col]
    return [round(a, 1), round(line["y0"] - 1, 1), round(min(b - 1, page.rect.width - 20), 1), round(line["y"] + 1, 1)]


def _fill_blank_descriptions(doc, items, page_cols):
    """An item row read with no description of its own (the description cell is centred on the row, wrapping above
    and below the ref / unit / quantity line): its description is the run of plain (not bold) description-column lines
    around its own row - a bold line is a heading and ends the run, as does a paragraph gap - less any line a neighbour
    already reads as its own. A row on a summary page is marked as such and dropped; a row whose cell holds no text
    is left blank (reported as an extraction failure downstream)."""
    by_page = {}
    for it in items:
        by_page.setdefault(it["page"], []).append(it)
    for pno, its in by_page.items():
        blank = [it for it in its if not it["text"]]
        bnd = page_cols.get(pno - 1) or {}
        if not blank or "desc" not in bnd:
            continue
        x0, x1 = bnd["desc"]
        line = []
        for blk in doc[pno - 1].get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                sp = [x for x in ln["spans"] if x["text"].strip() and x0 - 1 <= (x["bbox"][0] + x["bbox"][2]) / 2 <= x1]
                if sp:
                    line.append(((ln["bbox"][1] + ln["bbox"][3]) / 2, " ".join(x["text"].strip() for x in sp),
                                 all(x["flags"] & 16 or "bold" in x["font"].lower() for x in sp)))
        line.sort()
        gaps = sorted(b2[0] - a2[0] for a2, b2 in zip(line, line[1:]) if 0 < b2[0] - a2[0] < 30)
        pitch = gaps[len(gaps) // 2] if gaps else 12
        ys = sorted(it["y"] for it in its)
        for it in blank:
            k = ys.index(it["y"])
            lo = ys[k - 1] if k else it["y"] - 60
            hi = ys[k + 1] if k + 1 < len(ys) else it["y"] + 60
            others = " ".join(o["text"] for o in its if o is not it).lower()
            cell = [(y, t, bold) for y, t, bold in line if lo < y < hi]
            if re.search(r"\bsummary\b|carried\s+to|brought\s+forward", " ".join(t for _, t, _ in cell), re.I):
                it["text"] = "Summary line: " + " ".join(t for _, t, _ in cell)[:120]  # a summary page row: dropped below, never priced
                continue
            run = [(it["y"], "", False)] + [c for c in cell if not c[2]]
            run.sort()
            n = next(i for i, c in enumerate(run) if c[1] == "" and c[0] == it["y"])
            a2 = b2 = n
            heads = sorted(y for y, _, bold in cell if bold)
            while a2 > 0 and run[a2][0] - run[a2 - 1][0] <= pitch * 1.35 and not any(run[a2 - 1][0] < h < run[a2][0] for h in heads):
                a2 -= 1
            while b2 + 1 < len(run) and run[b2 + 1][0] - run[b2][0] <= pitch * 1.35 and not any(run[b2][0] < h < run[b2 + 1][0] for h in heads):
                b2 += 1
            down = [c for c in run[n + 1:b2 + 1]]
            below = [c for c in cell if c[0] > it["y"]]
            if down and any(re.search(r":\s*-?\s*$", c[1]) for c in below):
                # the lines below end in ':' / ':-': a lead-in for the next items, not this item's text - keep only the lines
                # before the widest gap below the item's row
                g = max(range(len(down)), key=lambda i: down[i][0] - (down[i - 1][0] if i else it["y"]))
                b2 = n + g
            mine = [t for _, t, _ in run[a2:b2 + 1] if t and t.lower() not in others]
            if not mine:
                # the quantity row sits well below its description (a titled cell: bold name, then the paragraph):
                # the nearest paragraph above the row, with the bold title directly above it
                above = [c for c in cell if c[0] < it["y"]]
                para = []
                for c in reversed(above):
                    if c[2] or (para and para[0][0] - c[0] > pitch * 1.35):
                        if c[2] and para and para[0][0] - c[0] <= pitch * 1.35:
                            para.insert(0, c)
                        break
                    para.insert(0, c)
                mine = [t for _, t, _ in para if t.lower() not in others]
            if mine:
                it["text"] = re.sub(r"\s+", " ", " ".join(mine)).strip()
                it["text_from_cell"] = True


def _item(ctx, leadin, ref, text, unit, qty, kind, i, blk, page, bnd, given, anchor=None):
    a = anchor or blk[-1]
    m = re.match(r"^\s*(\(?[ivx]{1,4}\)|\(?[a-z]\)|\d{1,2}\.\d{1,2})\s+(.*)$", text or "")
    if m:
        ref = (ref + " " if ref else "") + m.group(1)
        text = m.group(2)
    return {
        "page": i + 1, "ref": ref, "text": re.sub(r"\s+", " ", text).strip(),
        "leadin": " | ".join(x.strip() for x in leadin if x.strip()),
        "sub": ctx.get("sub"),
        "headings": [h for h in [ctx.get("building"), ctx.get("bill"), ctx.get("element")] + ctx["headings"] if h],
        "building": ctx.get("building"),
        "unit": unit, "qty": qty, "kind": kind, "given_amount": given,
        "y": round(a["y"], 1),
        "rate_box": _box(page, bnd, a, "rate"), "amount_box": _box(page, bnd, a, "amount"),
    }


_NW = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
       "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
       "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
       "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SCALE = {"hundred": 100, "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000}


def words_to_number(s):
    total, cur, seen = 0, 0, False
    for w in re.findall(r"[a-z]+", s.lower()):
        if w in _NW:
            cur += _NW[w]; seen = True
        elif w == "hundred":
            cur = (cur or 1) * 100; seen = True
        elif w in _SCALE:
            total += (cur or 1) * _SCALE[w]; cur = 0; seen = True
        elif w in ("and", "shillings", "kenya", "only", "kshs", "ksh"):
            continue
        elif seen:
            break
    return total + cur if seen else None


def sum_in_text(t):
    """Amount stated in a PC / provisional sum description: figures first, then words."""
    m = re.search(r"\(?\s*(?:kshs?\.?|kes)?\s*([\d]{1,3}(?:,\d{3})+(?:\.\d{2})?)\s*\)?", t, re.I)
    if m:
        return float(m.group(1).replace(",", ""))
    t2 = re.sub(r"\b(kshs?|kes)\b\.?", " ", t, flags=re.I)
    for m in re.finditer(r"(?:sum of|amount of)\s+([a-z ,\-]+?)(?:\(|only|for\b|\.|$)", t2, re.I):
        n = words_to_number(m.group(1))
        if n:
            return float(n)
    return None


def _classify_sums(items):
    for it in items:
        if it.get("given_amount") is not None and it["given_amount"] < 1000:
            it["given_amount"] = None          # stray figures (page refs, "1"), not employer's sums
        t = (it["leadin"] + " " + it["text"]).lower()
        if it["kind"] == "fixed" and it.get("given_amount"):
            continue
        if it["kind"] == "fixed":
            it["kind"] = "sum"
        if it.get("given_amount") and it["kind"] != "prelim":
            it["kind"] = "fixed"             # an amount printed by the employer is not the tenderer's to change
            continue
        if re.search(r"prime[- ]?cost|p\.c\.? sum|provisional sum|contingenc", t) and not it.get("given_amount"):
            amt = sum_in_text(it["text"]) or sum_in_text(it["leadin"])
            if amt:
                it["given_amount"] = amt
        if re.search(r"overheads? and profits?|profit and attendance|attendance on\b|general attendance|special attendance", t) and it["unit"] in (None, "item", "sum", "lot") \
                and not it.get("given_amount"):
            it["kind"] = "percent"
            continue
        if it["unit"] == "pct":
            it["kind"] = "percent"
            continue
        if re.search(r"prime[- ]?cost|p\.c\.? sum|provisional sum|contingenc", t) and it.get("given_amount"):
            it["kind"] = "fixed"
        elif it["unit"] in ("item", "sum", "lot") and it["kind"] == "measured":
            it["kind"] = "sum"


DITTO = re.compile(r"-?\bditto\b-?", re.I)
DIM = re.compile(r"^\s*(\d+(\.\d+)?\s*(x\s*\d+(\.\d+)?\s*)*(mm|m|cm)?\s*(dia(meter)?\.?|Ø)?)\s*", re.I)


def resolve_ditto(items):
    """'50mm ditto' -> '50mm diameter full way gate valve ...' using the previous item under the same lead-in."""
    prev = None
    for it in items:
        t = it["text"]
        if DITTO.search(t) and prev is not None:
            base = DIM.sub("", DITTO.sub("", prev["resolved"]).strip(), count=1)
            it["resolved"] = re.sub(r"\s+", " ", DITTO.sub(" " + base + " ", t)).strip()
        else:
            it["resolved"] = t
        if prev is not None and (it["leadin"], it.get("sub")) != (prev["leadin"], prev.get("sub")) and DITTO.search(t):
            it["resolved"] = re.sub(r"\s+", " ", DITTO.sub(" " + (it.get("sub") or "") + " ", t)).strip()
        if prev is None or it["leadin"] != prev["leadin"] or not DITTO.search(t):
            prev = it
        else:
            prev = it


def full_description(it):
    parts = it["headings"][-2:] + ([it["leadin"]] if it["leadin"] else []) + ([it["sub"]] if it.get("sub") else []) + [it.get("resolved") or it["text"]]
    return " > ".join(p for p in parts if p)
