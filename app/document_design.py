"""Build 6: the designed submission document (the agreed page map).

Front matter an evaluator reads first — cover, covering letter on the company's letterhead, tender at a glance,
contents grouped by section with the tender's requirement codes, a compliance index — then every section on one page
system: section dividers listing what is inside, and every content page (original evidence, prescribed forms,
technical documents, the priced bills) placed whole inside a frame that carries the running header (company · tender
number), the requirement it answers, and the running footer (section · draft status · Page N of TOTAL).

Rules kept from the compositor: nothing is drawn over a source page's content (pages are placed into the frame, never
written on); the tender's form wording is never changed; the price is stated once, in the Form of Tender; a draft says
so on every page and an execution copy carries no draft marks.
"""
from __future__ import annotations

import io
import re

import fitz

W, H = 595.28, 841.89
INK, MUTED, LINE, WHITE = (0.09, 0.13, 0.11), (0.36, 0.40, 0.38), (0.85, 0.87, 0.85), (1, 1, 1)
DRAFT_RED = (0.64, 0.19, 0.11)
_FOLD = str.maketrans({"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...",
                       " ": " ", "→": "->", "≥": ">=", "≤": "<="})


def fold(v):
    return str(v if v is not None else "").translate(_FOLD)


def rgb(h):
    h = (h or "#153D32").lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


FONT = {"sans": ("helv", "hebo"), "serif": ("tiro", "tibo")}


def tl(s, size, bold=False, family="sans"):
    return fitz.get_text_length(fold(s), fontname=FONT[family][bool(bold)], fontsize=size)


_FONTS = {}


def _font(name):
    if name not in _FONTS:
        _FONTS[name] = fitz.Font(name)
    return _FONTS[name]


def put(p, x, y, s, size=10, color=INK, bold=False, family="sans"):
    """Text through a TextWriter: it brings its own font resource, so a placed page's fonts can never be borrowed."""
    tw = fitz.TextWriter(p.rect)
    tw.append((x, y), fold(s), font=_font(FONT[family][bool(bold)]), fontsize=size)
    tw.write_text(p, color=color)


def wrap(s, width, size, bold=False, family="sans"):
    out = []
    for para in fold(s).split("\n"):
        line = ""
        for w in para.split():
            nxt = (line + " " + w).strip()
            if line and tl(nxt, size, bold, family) > width:
                out.append(line)
                line = w
            else:
                line = nxt
        out.append(line)
    return out


def para(p, x, y, s, width, size=10.5, color=INK, bold=False, family="sans", lead=1.45):
    for ln in wrap(s, width, size, bold, family):
        put(p, x, y, ln, size, color, bold, family)
        y += size * lead
    return y


def short(t, n=90):
    t = re.sub(r"\s+", " ", fold(t)).strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "..."


def clean_title(t):
    """A part's title as a reader wants it: no compositor notes ('source pages 44-45', '[to resolve]')."""
    t = fold(t)
    t = re.sub(r"\s*-\s*(\[to resolve\]\s*)?source pages\s*\d+\s*-\s*\d+\s*$", "", t)
    t = re.sub(r"\s*\[to resolve\]\s*", " ", t)
    t = re.sub(r"\s*\(required:\s*\d+\)", "", t)
    return re.sub(r"\s+", " ", t).strip(" -")


def code_of(title):
    m = re.match(r"\s*([A-Z][A-Za-z]{0,12}\s?\d+(\.\d+)?)\s*:", fold(title))
    return m.group(1) if m else ""


# ------------------------------------------------------------------ brand
def brand_from(opt_theme, themes, branding=None):
    b = branding or {}
    dark = rgb(b.get("primary")) if b.get("primary") else rgb(themes[opt_theme][0])
    accent = rgb(b.get("accent")) if b.get("accent") else rgb(themes[opt_theme][1])
    return dict(dark=dark, accent=accent, logo=b.get("logo"))


def _logo(p, rect, br, light=False):
    if br.get("logo"):
        try:
            p.insert_image(rect, stream=br["logo"], keep_proportion=True)
            return True
        except Exception:  # noqa: BLE001
            return False
    return False


# ------------------------------------------------------------------ front matter
def cover(pdf, data, fm, br, vol, nvol, stage, total_pages=None):
    p = pdf.new_page(width=W, height=H)
    top = 445
    p.draw_rect(fitz.Rect(0, 0, W, top), color=None, fill=br["dark"])
    if not _logo(p, fitz.Rect(48, 40, 170, 80), br):
        put(p, 48, 64, data["company"], 11, WHITE, True)
    label = f"TENDER SUBMISSION  -  VOLUME {vol} OF {nvol}"
    put(p, W - 48 - tl(label, 8, True), 62, label, 8, br["accent"], True)
    p.draw_rect(fitz.Rect(48, 268, 90, 271), color=None, fill=br["accent"])
    put(p, 48, 290, "TECHNICAL AND FINANCIAL TENDER" if not fm.get("lot") else fm["lot"], 9, br["accent"], True)
    size, title = 25, fold(data["tender"]).strip()
    title = title if not title.isupper() else title.title()
    lines = wrap(title, W - 96, size, True)
    while len(lines) > 4 and size > 15:
        size -= 1
        lines = wrap(title, W - 96, size, True)
    y = 316
    for ln in lines[:6]:
        put(p, 48, y + size * 0.8, ln, size, WHITE, True)
        y += size * 1.2
    cols = [("SUBMITTED TO", fm.get("entity_lines") or ["The Procuring Entity"]),
            ("SUBMITTED BY", [data["company"]] + (fm.get("company_address") or [])[:3]),
            ("TENDER NUMBER", [data.get("reference") or "-"]),
            ("CLOSING AND OPENING", [fm.get("closing") or data.get("closing") or "-"])]
    for i, (lab, vals) in enumerate(cols):
        x, y0 = 48 + (i % 2) * 262, 490 + (i // 2) * 118
        put(p, x, y0, lab, 7.5, br["dark"], True)
        yy = y0 + 17
        for v in vals:
            for ln in wrap(v, 236, 10.5, i >= 2):
                put(p, x, yy, ln, 10.5, INK, i >= 2)
                yy += 14.5
    p.draw_line((48, H - 66), (W - 48, H - 66), color=LINE, width=0.8)
    left = "WORKING DRAFT - NOT FOR SUBMISSION" if stage == "draft" else (fm.get("packaging") or "Original")
    put(p, 48, H - 48, short(left, 70), 8.5, DRAFT_RED if stage == "draft" else MUTED, stage == "draft")
    if total_pages:
        r = f"Pages serially numbered 1 to {total_pages}"
        put(p, W - 48 - tl(r, 8.5), H - 48, r, 8.5, MUTED)
    return p


def letterhead(p, data, fm, br):
    if not _logo(p, fitz.Rect(48, 34, 108, 84), br):
        p.draw_rect(fitz.Rect(48, 36, 52, 82), color=None, fill=br["dark"])
    put(p, 120 if br.get("logo") else 62, 56, data["company"], 15, br["dark"], True)
    if fm.get("company_tagline"):
        put(p, 120 if br.get("logo") else 62, 72, short(fm["company_tagline"], 60), 8, MUTED)
    y = 46
    for ln in (fm.get("company_address") or [])[:2] + (fm.get("company_contacts") or [])[:2]:
        put(p, W - 48 - tl(ln, 7.8), y, ln, 7.8, MUTED)
        y += 11
    p.draw_rect(fitz.Rect(48, 96, W - 48, 98.2), color=None, fill=br["dark"])


def covering_letter(pdf, data, fm, br, stage, fot_page=None, has_boq=True, has_security=None):
    p = pdf.new_page(width=W, height=H)
    letterhead(p, data, fm, br)
    x, wd = 56, W - 112
    put(p, x, 128, f"Our ref: {fm.get('our_ref') or '..............................'}", 9.5, INK)
    d = "Date: ..............................."
    put(p, W - 56 - tl(d, 9.5), 128, d, 9.5)
    y = 158
    for ln in fm.get("entity_lines") or ["The Procuring Entity"]:
        put(p, x, y, ln, 10.5, family="serif")
        y += 14
    for ln in fm.get("entity_address") or []:
        put(p, x, y, ln, 10.5, family="serif")
        y += 14
    y += 12
    put(p, x, y, "Dear Sir/Madam,", 10.5, family="serif")
    y += 22
    y = para(p, x, y, f"RE: TENDER NO. {data.get('reference') or '-'} - {fold(data['tender']).upper()}", wd, 9.8, INK, True) + 8
    where = f" on page {fot_page}" if fot_page else ""
    body = [
        f"We are pleased to submit our tender for the above works, prepared in accordance with the Instructions to Tenderers "
        f"and all addenda issued by the Procuring Entity.",
        # 2.0: the letter states only what the volume contains
        (f"Our tender price is as stated in the Form of Tender{where} and the priced Bills of Quantities that follow it."
         if has_boq else f"Our tender price is as stated in the Form of Tender{where}.")
        + (f" Our tender remains valid for {fm['validity']}." if fm.get("validity") else ""),
    ]
    enclosed = has_security if has_security is not None else bool((data.get("security") or {}).get("document"))
    if enclosed and fm.get("security_line"):
        body.append(f"We enclose a tender security of {fm['security_line']}.")
    elif enclosed:
        body.append("We enclose the tender security issued by our bank or insurer.")
    # not enclosed: the letter claims nothing about a security it does not carry (the draft shows the placeholder)
    body.append("The tender is arranged in the order the tender document requires. The contents and the compliance index that "
                "follow give the page of every document requested.")
    who = fm.get("signatory")
    if who:
        body.append(f"{who['name']}, {who['position']}, is authorised to sign this tender and to correspond on our behalf."
                    + (f" Our contact person for this tender is {fm['contact']}." if fm.get("contact") else ""))
    for b in body:
        y = para(p, x, y, b, wd, 10.5, family="serif", lead=1.5) + 8
    put(p, x, y + 6, "Yours faithfully,", 10.5, family="serif")
    y += 74
    p.draw_line((x, y), (x + 200, y), color=INK, width=0.7)
    put(p, x, y + 13, "Signature", 8, MUTED)
    put(p, x, y + 28, (who or {}).get("name") or "Name of authorised signatory", 10, INK, True)
    put(p, x, y + 41, f"{(who or {}).get('position') or 'Position'}, for and on behalf of {data['company']}", 8.5, MUTED)
    p.draw_oval(fitz.Rect(x + 300, y - 66, x + 400, y + 10), color=br["accent"], width=1, dashes="[3 2] 0")
    put(p, x + 323, y - 24, "Company stamp", 8, br["dark"], True)
    return p


def glance(pdf, data, fm, br, rows):
    p = pdf.new_page(width=W, height=H)
    x, wd = 56, W - 112
    put(p, x, 104, "FRONT MATTER", 8, br["dark"], True)
    put(p, x, 132, "Tender at a glance", 22, INK, True)
    y = para(p, x, 156, "The commitments this tender makes, in one place. Each is taken from the document it appears in, never retyped.",
             wd, 10, MUTED) + 10
    for k, v in rows:
        lines = wrap(v, wd - 200, 10, True)
        put(p, x, y + 11, k, 9.5, MUTED)
        for i, ln in enumerate(lines):
            put(p, x + 200, y + 11 + i * 13.5, ln, 10, INK, True)
        y += max(1, len(lines)) * 13.5 + 14
        p.draw_line((x, y), (x + wd, y), color=LINE, width=0.7)
    y += 26
    for i, (lab, val) in enumerate(fm.get("tiles") or []):
        r = fitz.Rect(x + i * (wd / 3), y, x + (i + 1) * (wd / 3) - 10, y + 62)
        p.draw_rect(r, color=LINE, width=0.8)
        put(p, r.x0 + 12, r.y0 + 20, lab.upper(), 7.5, MUTED, True)
        put(p, r.x0 + 12, r.y0 + 46, str(val), 18, br["dark"], True)
    return p


def toc_rows(entries):
    """Contents rows: a section, then its parts with the requirement code, one row per requirement (first page)."""
    rows, seen = [], set()
    for e in entries:
        if e["level"] == 1:
            rows.append(dict(level=1, no=e.get("no"), title=e["title"], page=e["page"]))
            seen = set()
            continue
        t = clean_title(e["title"])
        code = code_of(t)
        label = t.split(":", 1)[1].strip() if code else t
        key = code or label
        if key in seen:
            continue
        seen.add(key)
        rows.append(dict(level=2, code=code, title=label, page=e["page"]))
    return rows


def toc_chunks(rows, first=True):
    chunks, cur, y = [], [], 170 if first else 120
    for r in rows:
        h = 26 if r["level"] == 1 else 15 * len(wrap(r["title"], W - 210, 9)) + 3
        if y + h > H - 80 and cur:
            chunks.append(cur)
            cur, y = [], 120
        cur.append(r)
        y += h
    chunks.append(cur)
    return chunks


def contents(pdf, chunk, first, br, front_refs):
    p = pdf.new_page(width=W, height=H)
    x, wd = 56, W - 112
    cw = min(96, max([tl(r.get("code") or "", 8.5, True) for r in chunk if r["level"] == 2] + [24]) + 10)
    y = 104
    if first:
        put(p, x, y, "FRONT MATTER", 8, br["dark"], True)
        put(p, x, y + 28, "Contents", 22, INK, True)
        put(p, x, y + 52, front_refs, 8.5, MUTED)
        put(p, W - 56 - tl("Page", 8.5), y + 52, "Page", 8.5, MUTED)
        y = 170
    else:
        put(p, x, y, "CONTENTS (CONTINUED)", 8, br["dark"], True)
        y = 120
    for r in chunk:
        if r["level"] == 1:
            y += 8
            put(p, x, y + 10, f"{r.get('no') or ''}", 10.5, br["dark"], True)
            put(p, x + 22, y + 10, r["title"], 10.5, br["dark"], True)
            _leader(p, x + 26 + tl(r["title"], 10.5, True), W - 70, y + 10)
            put(p, W - 56 - tl(str(r["page"]), 10, True), y + 10, str(r["page"]), 10, INK, True)
            y += 18
        else:
            lines = wrap(r["title"], W - 170 - cw, 9)
            put(p, x + 22, y + 10, r.get("code") or "", 8.5, MUTED, True)
            for i, ln in enumerate(lines):
                put(p, x + 22 + cw, y + 10 + i * 13, ln, 9, INK)
            _leader(p, x + 26 + cw + tl(lines[-1], 9), W - 70, y + 10 + (len(lines) - 1) * 13)
            put(p, W - 56 - tl(str(r["page"]), 9), y + 10 + (len(lines) - 1) * 13, str(r["page"]), 9, INK)
            y += 13 * len(lines) + 2
    return p


def _leader(p, x0, x1, y):
    if x1 - x0 > 12:
        p.draw_line((x0, y - 2), (x1, y - 2), color=(0.7, 0.73, 0.71), width=0.6, dashes="[1 2] 0")


def index_chunks(rows):
    chunks, cur, y = [], [], 196
    for r in rows:
        h = 13 * max(len(wrap(r["requirement"], 180, 8.5)), len(wrap(r["evidence"], 160, 8.5)), len(wrap(r["ref"], 62, 8.2, True))) + 10
        if y + h > H - 80 and cur:
            chunks.append(cur)
            cur, y = [], 140
        cur.append(r)
        y += h
    chunks.append(cur)
    return chunks


def compliance_index(pdf, chunk, first, br):
    p = pdf.new_page(width=W, height=H)
    x, wd = 56, W - 112
    if first:
        put(p, x, 104, "FRONT MATTER", 8, br["dark"], True)
        put(p, x, 132, "Compliance index", 22, INK, True)
        para(p, x, 154, "Every requirement in the tender's evaluation criteria, in the tender's own numbering, with the page that answers it.",
             wd, 9.5, MUTED)
        y = 182
    else:
        put(p, x, 104, "COMPLIANCE INDEX (CONTINUED)", 8, br["dark"], True)
        y = 126
    p.draw_rect(fitz.Rect(x, y, x + wd, y + 20), color=None, fill=br["dark"])
    for lab, cx in (("REF", x + 6), ("REQUIREMENT", x + 76), ("EVIDENCE PROVIDED", x + 266)):
        put(p, cx, y + 13.5, lab, 7.5, WHITE, True)
    put(p, x + wd - 6 - tl("PAGE", 7.5, True), y + 13.5, "PAGE", 7.5, WHITE, True)
    y += 20
    for r in chunk:
        a, b, c = wrap(r["requirement"], 180, 8.5), wrap(r["evidence"], 160, 8.5), wrap(r["ref"], 62, 8.2, True)
        h = 13 * max(len(a), len(b), len(c)) + 10
        for i, ln in enumerate(c):
            put(p, x + 6, y + 14 + i * 12, ln, 8.2, br["dark"], True)
        for i, ln in enumerate(a):
            put(p, x + 76, y + 14 + i * 13, ln, 8.5)
        for i, ln in enumerate(b):
            put(p, x + 266, y + 14 + i * 13, ln, 8.5, MUTED if r["page"] == "-" else INK)
        put(p, x + wd - 6 - tl(str(r["page"]), 8.5, True), y + 14, str(r["page"]), 8.5, INK if r["page"] != "-" else DRAFT_RED, True)
        y += h
        p.draw_line((x, y), (x + wd, y), color=LINE, width=0.6)
    return p


def divider(pdf, no, title, items, br, note=""):
    p = pdf.new_page(width=W, height=H)
    p.draw_rect(fitz.Rect(0, 0, 196, H), color=None, fill=br["dark"])
    put(p, 32, 120, f"{no:02d}", 64, br["accent"], True)
    x, wd = 236, W - 236 - 48
    put(p, x, 150, f"SECTION {no}", 8, br["dark"], True)
    y = 150
    for ln in wrap(title, wd, 26, True):
        put(p, x, y + 34, ln, 26, INK, True)
        y += 32
    y += 30
    if note:
        y = para(p, x, y, note, wd, 10, MUTED) + 10
    cw = min(90, max([tl(c, 9, True) for c, _, _ in items] + [20]) + 10)
    for code, t, pg in items[:28]:
        lines = wrap(t, wd - 40 - cw, 9.5)
        put(p, x, y + 12, code, 9, br["dark"], True)
        for i, ln in enumerate(lines[:2]):
            put(p, x + cw, y + 12 + i * 12.5, ln, 9.5)
        put(p, x + wd - tl(str(pg), 9.5, True), y + 12, str(pg), 9.5, INK, True)
        y += 12.5 * min(2, len(lines)) + 12
        p.draw_line((x, y), (x + wd, y), color=LINE, width=0.6)
        if y > H - 90:
            break
    return p


# ------------------------------------------------------------------ the page frame
FRAME = fitz.Rect(40, 66, W - 40, H - 58)


def content_box(sp, pad=14):
    """The area of a page that carries anything (text, drawings, images), padded; None for an empty page."""
    r = fitz.Rect()
    for b in sp.get_text("blocks"):
        r |= fitz.Rect(b[:4])
    for d in sp.get_drawings():
        r |= d["rect"]
    for img in sp.get_image_info():
        r |= fitz.Rect(img["bbox"])
    if r.is_empty or r.is_infinite:
        return None
    return fitz.Rect(r.x0 - pad, r.y0 - pad, r.x1 + pad, r.y1 + pad) & sp.rect


def place(pdf, src, i, label=None, trim=False):
    """A source page placed whole, at its proportions, inside the frame of a new page of the same orientation.
    trim (Studio-prepared pages only, never original evidence): the page's own blank margins are dropped first, so a
    prescribed form is not shrunk below readable size by the margins of its rendering; never enlarged."""
    sp = src[i]
    if sp.first_annot is not None:  # stamps, signatures and notes added with a PDF editor are annotations, which a placed
        src.bake(annots=True, widgets=True)  # page does not carry: they become page content first (A4: source preserved)
        sp = src[i]
    land = sp.rect.width > sp.rect.height
    pw, ph = (H, W) if land else (W, H)
    p = pdf.new_page(width=pw, height=ph)
    top = FRAME.y0 + (16 if label else 0)
    box = fitz.Rect(FRAME.x0, top, pw - (W - FRAME.x1), ph - (H - FRAME.y1))
    clip = content_box(sp) if trim else None
    if clip is not None and clip.width > 50 and clip.height > 50:
        scale = min(box.width / clip.width, box.height / clip.height, 1.0)
        full = min(box.width / sp.rect.width, box.height / sp.rect.height)
        if scale > full * 1.03:   # only when it reads larger than the whole page would
            w, h = clip.width * scale, clip.height * scale
            x0 = box.x0 + (box.width - w) / 2
            p.show_pdf_page(fitz.Rect(x0, box.y0, x0 + w, box.y0 + h), src, i, clip=clip)
            return p
    p.show_pdf_page(box, src, i, keep_proportion=True)
    return p


def stamp(page, br, company, reference, section, n, total, stage, label=None, header=True):
    """Running header and footer on a content page; the requirement label under the header."""
    pw, ph = page.rect.width, page.rect.height
    if header:
        put(page, 40, 36, fold(company).upper(), 7.2, br["dark"], True)
        r = f"TENDER NO. {fold(reference or '-')}"
        put(page, pw - 40 - tl(r, 7.2, True), 36, r, 7.2, MUTED, True)
        page.draw_line((40, 44), (pw - 40, 44), color=LINE, width=0.7)
    if label:
        put(page, 40, 60, short(label, 120), 8, br["dark"], True)
    page.draw_line((40, ph - 44), (pw - 40, ph - 44), color=LINE, width=0.7)
    put(page, 40, ph - 30, short(section, 70), 7.5, MUTED)
    if stage == "draft":
        d = "WORKING DRAFT - NOT FOR SUBMISSION"
        put(page, (pw - tl(d, 7.2, True)) / 2, ph - 30, d, 7.2, DRAFT_RED, True)
    pg = f"Page {n} of {total}"
    put(page, pw - 40 - tl(pg, 8, True), ph - 30, pg, 8, INK, True)


# ------------------------------------------------------------------ BoQ grand summary
def boq_summary_pdf(data, fm, br, by_bill, discount=None):
    """Render recorded reconciliation; legacy or unresolved totals remain provisional."""
    from decimal import Decimal
    pricing=data.get("pricing") or {}
    summary=pricing.get("summary") or {}
    rec=summary.get("reconciliation") or {}
    rows=rec.get("summary_bills") or []
    entries=[(r["text"],r["amount"],0) for r in rows] if rows else list(by_bill)
    money=lambda x: Decimal(str(x)).quantize(Decimal(".01"))
    line_sum=sum((money(a) for _,a,_ in entries),Decimal(0))
    subtotal=money(summary["subtotal"]) if summary.get("subtotal") is not None else line_sum
    total=money(pricing["total"]) if pricing.get("total") not in (None,"","None") else None
    tax=money(summary["tax"]) if summary.get("tax") is not None else None
    # the grand summary's own percentage additions (a printed contingency ...): their line, between sub-total and total
    additions=[(a.get("text") or a.get("name") or "Addition",a.get("rate"),money(a["amount"])) for a in summary.get("additions") or []
               if a.get("amount") is not None]
    added=sum((a for _,_,a in additions),Decimal(0))
    agrees=abs(line_sum-subtotal)<=Decimal(".01") and total is not None and abs(subtotal+added+(tax or 0)-total)<=Decimal(".01")
    approved=bool(rec.get("complete") and pricing.get("approved") and agrees)
    with fitz.open() as pdf:
        x,wd=56,W-112
        def heading():
            page=pdf.new_page(width=W,height=H)
            put(page,x,40,"PRICED BILLS OF QUANTITIES",8,br["dark"],True)
            put(page,x,68,"Grand summary" if len(pdf)==1 else "Grand summary (continued)",22,INK,True)
            msg="Approved QS reconciliation. Form of Tender checked separately." if approved else "PROVISIONAL: reconciliation or approval outstanding. Not a final tender commitment."
            y=para(page,x,90,msg,wd,9.5,MUTED)+10
            put(page,x,y,"BILL",7.5,MUTED,True)
            put(page,x+wd-tl("AMOUNT (KES)",7.5,True),y,"AMOUNT (KES)",7.5,MUTED,True)
            page.draw_line((x,y+5),(x+wd,y+5),color=INK,width=1.1)
            return page,y+8
        p,y=heading()
        for name,amount,open_ in entries:
            lines=wrap(name,wd-170,9)
            h=12*len(lines)+8
            if y+h>H-180: p,y=heading()
            for i,ln in enumerate(lines): put(p,x,y+13+i*12,ln,9)
            v=f"{money(amount):,.2f}"
            put(p,x+wd-tl(v,9),y+13,v,9)
            if open_: put(p,x+wd-150,y+13,f"{open_} unpriced",7.5,DRAFT_RED)
            y+=h
            p.draw_line((x,y),(x+wd,y),color=LINE,width=.5)
        if y>H-245: p,y=heading()
        def amount_row(label,value):
            nonlocal y
            y+=18
            put(p,x,y,label,10,INK,True)
            v=f"{value:,.2f}" if value is not None else "Unresolved"
            put(p,x+wd-tl(v,10,True),y,v,10,INK,True)
        amount_row("Sub-total",subtotal)
        for text,rate,amount in additions:
            label=re.sub(r"\s+"," ",text).strip().rstrip("(").strip()
            if rate is not None and f"{rate:g}%" not in label: label+=f" ({rate:g}%)"
            elif "(" in label and ")" not in label: label+=")"
            amount_row(label[:70],amount)
        if tax is not None: amount_row(f"VAT ({summary.get('tax_rate') or ''}%)",tax)
        elif summary.get("tax_treatment")=="inclusive":
            y+=18; put(p,x,y,"VAT inclusive",9,MUTED)
        if not agrees:
            y+=18; put(p,x,y,"Bill amounts and recorded total require reconciliation.",9,DRAFT_RED)
        amount_row("Recorded QS tender total",total)
        if discount and total is not None:
            amount_row("Confirmed discount (separate commitment)",-money(discount["amount"]))
            amount_row("Evaluated amount after discount",total-money(discount["amount"]))
        return pdf.tobytes(garbage=3,deflate=True)


def bills_from_workbook(xlsx: bytes):
    """(bill, amount, lines with no rate) from the priced workbook, in the order the bills appear."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=False)
    ws = wb.worksheets[0]
    order, amt, open_ = [], {}, {}
    for r in ws.iter_rows(min_row=5, values_only=True):
        if not r or r[0] in (None, "") or not isinstance(r[0], (int, float)):
            continue
        bill = str(r[1] or "General")
        if bill not in amt:
            order.append(bill)
            amt[bill], open_[bill] = 0.0, 0
        q, rate = r[5], r[6]
        if isinstance(q, (int, float)) and isinstance(rate, (int, float)):
            amt[bill] += q * rate
        elif str(r[8] or "").lower().startswith("no rate"):
            open_[bill] += 1
    return [(b, amt[b], open_[b]) for b in order]


def bills_from_items(items):
    """(bill, amount, lines with no rate) from the QS engine's own priced lines: the same amounts its total is made of."""
    order, amt, open_ = [], {}, {}
    for b in items or []:
        bill = str(b.get("group") or "General")
        if bill not in amt:
            order.append(bill)
            amt[bill], open_[bill] = 0.0, 0
        if b.get("amount") is not None:
            try:
                amt[bill] += float(b["amount"])
            except (TypeError, ValueError):
                pass
        elif b.get("status") == "none" or b.get("rate") is None and b.get("kind") not in ("heading", "note", "included"):
            open_[bill] += 1
    return [(x, amt[x], open_[x]) for x in order]
