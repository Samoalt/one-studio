"""Costs Handbook for Construction Works (Kenya) workbook as a rate library for one region.
Regional Rates (Part A, 8 regions) + CPU Rates; the handbook's own "Ditto" rows are resolved.
Region for a county: Kajiado/Nakuru/Narok -> "S. Rift" (see the workbook's Regions sheet)."""


import openpyxl
from .extract import unit_of

import re
DIT = re.compile(r"\bditto\b", re.I)
SIZE = re.compile(r"^\s*(\d[\d\s.,x×/&\-]*(?:mm|a|kg|way|m)?\b(?:\s*\([^)]*\))?)", re.I)


def _undito(desc, prev):
    """'25 mm (1") Ditto' after '20 mm (3/4") Dia GI Pipe Union' -> '25 mm (1") Dia GI Pipe Union'."""
    if not prev or not DIT.search(desc):
        return desc
    base = DIT.sub("", prev)
    base = re.sub(r"\b\d[\d.\s]*(?:-\s*\d[\d.]*)?\s*mm(?:\s*girth)?\b", "", base)   # drop the previous size range
    base = re.sub(r"\(\s*[\d\s/]+\"?\s*\)", "", base)                                    # and its inch size
    base = re.sub(r"\b\d+\s*way\b", "", base, flags=re.I)
    m = SIZE.match(base)
    if m:
        base = base[m.end():]
    base = re.sub(r"\s+", " ", base).strip(" -")
    return re.sub(r"\s+", " ", DIT.sub(" " + base + " ", desc)).strip()


def _cols(head):
    """Column positions by heading. Two layouts exist:
    - original:      Code | Trade | Sub | Description | Unit | <regions…> | Handbook page
    - consolidated:  Handbook page | Source PDF | Section | Subsection | Table ID | Description | Unit | <regions…>
    Reading by position mixed them up (page number as code, subsection as description, Table ID as unit)."""
    h = [re.sub(r"\s+", " ", str(x or "")).strip().lower() for x in head]

    def find(*names):
        for n in names:
            if n in h:
                return h.index(n)
        return None
    c = dict(code=find("code", "item code", "ref"), trade=find("trade", "section"), sub=find("sub", "subsection", "sub-section"),
             desc=find("description"), unit=find("unit"), page=find("handbook page", "page"), table=find("table id", "table"),
             rate=find("cpu rate", "rate"), notes=find("notes", "note"))
    if c["desc"] is None or c["unit"] is None:  # no headings we know: the original positions
        c.update(code=0, trade=1, sub=2, desc=3, unit=4)
    return c


def _txt(v):
    return str(v).strip() if v not in (None, "") else ""


def _rows(ws, region=None):
    rows = list(ws.iter_rows(values_only=True))
    c = _cols(rows[0])
    h = [str(x).strip() if x is not None else "" for x in rows[0]]
    seq: dict = {}
    for r in rows[1:]:
        r = list(r) + [None] * (len(h) - len(r))
        desc = _txt(r[c["desc"]])
        if not desc:
            continue
        code = _txt(r[c["code"]]) if c["code"] is not None else ""
        if not code:  # consolidated layout has no item codes: a stable one from page, table and order in the table
            key = (_txt(r[c["page"]]) if c["page"] is not None else "", _txt(r[c["table"]]) if c["table"] is not None else "")
            seq[key] = seq.get(key, 0) + 1
            code = f"HB{key[0] or '0'}-{key[1] or '0'}-{seq[key]:03d}"
        yield c, h, r, code, desc


def load_handbook(src, region="S. Rift"):
    wb = src if hasattr(src, "worksheets") else openpyxl.load_workbook(src, read_only=True, data_only=True)
    rates = []
    prev = {}
    for c, h, r, code, desc in _rows(wb["Regional Rates"]):
        ri = h.index(region) if region in h else None
        ci = h.index("Central") if "Central" in h else None
        trade, sub = _txt(r[c["trade"]]) or None, _txt(r[c["sub"]]) if c["sub"] is not None else ""
        key = (trade, sub)
        desc = _undito(desc, prev.get(key))
        prev[key] = desc
        v, note = (r[ri] if ri is not None else None), None
        if v in (None, "-", ""):
            v, note = (r[ci] if ci is not None else None), f"No {region} rate in the handbook; Central rate used"
        try:
            v = float(str(v).replace(",", ""))
        except (TypeError, ValueError):
            continue
        page = r[c["page"]] if c["page"] is not None else None
        rates.append({"code": code, "description": f"{sub} - {desc}" if sub and sub.lower() not in desc.lower() else desc,
                      "attr_text": desc, "display": desc, "unit": unit_of(_txt(r[c["unit"]])), "raw_unit": r[c["unit"]], "rate": v,
                      "trade": trade, "notes": note, "source": f"Costs Handbook 2025/26 p{page} ({region})"})
    if "CPU Rates" in wb.sheetnames:
        prev = {}
        for c, h, r, code, desc in _rows(wb["CPU Rates"]):
            rc = c["rate"] if c["rate"] is not None else 5
            if r[rc] in (None, "-", ""):
                continue
            trade, sub = _txt(r[c["trade"]]) or None, _txt(r[c["sub"]]) if c["sub"] is not None else ""
            key = (trade, sub)
            desc = _undito(desc, prev.get(key))
            prev[key] = desc
            try:
                v = float(str(r[rc]).replace(",", ""))
            except (TypeError, ValueError):
                continue
            page = r[c["page"]] if c["page"] is not None else (r[6] if len(r) > 6 else None)
            notes = r[c["notes"]] if c["notes"] is not None else (r[8] if len(r) > 8 and c["code"] == 0 else None)
            rates.append({"code": code, "description": f"{sub} - {desc}" if sub and sub.lower() not in desc.lower() else desc,
                          "attr_text": desc, "display": desc, "unit": unit_of(_txt(r[c["unit"]])), "raw_unit": r[c["unit"]], "rate": v,
                          "trade": trade, "notes": notes, "source": f"Costs Handbook 2025/26 p{page} (CPU rate)"})
    return rates
