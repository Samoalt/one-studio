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


def load_handbook(src, region="S. Rift"):
    wb = src if hasattr(src, "worksheets") else openpyxl.load_workbook(src, read_only=True, data_only=True)
    rates = []
    ws = wb["Regional Rates"]
    rows = list(ws.iter_rows(values_only=True))
    h = list(rows[0]); ri = h.index(region); ci = h.index("Central"); pg = h.index("Handbook page")
    prev = {}
    for r in rows[1:]:
        if not r[0] or not r[3]:
            continue
        r = list(r)
        key = (r[1], r[2])
        r[3] = _undito(str(r[3]), prev.get(key))
        prev[key] = r[3]
        v, note = r[ri], None
        if v in (None, "-", ""):
            v, note = r[ci], f"No {region} rate in the handbook; Central rate used"
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        sub = str(r[2] or "").strip()
        rates.append({"code": r[0], "description": f"{sub} - {r[3]}" if sub and sub.lower() not in r[3].lower() else r[3],
                      "attr_text": r[3], "display": r[3], "unit": unit_of(str(r[4] or "")), "raw_unit": r[4], "rate": v,
                      "trade": str(r[1]) if r[1] is not None else None, "notes": note, "source": f"Costs Handbook 2025/26 p{r[pg]} ({region})"})
    ws = wb["CPU Rates"]
    prev = {}
    for r in list(ws.iter_rows(values_only=True))[1:]:
        if not r[0] or not r[3] or r[5] in (None, "-", ""):
            continue
        r = list(r)
        key = (r[1], r[2])
        r[3] = _undito(str(r[3]), prev.get(key))
        prev[key] = r[3]
        try:
            v = float(r[5])
        except (TypeError, ValueError):
            continue
        sub = str(r[2] or "").strip()
        rates.append({"code": r[0], "description": f"{sub} - {r[3]}" if sub and sub.lower() not in r[3].lower() else r[3],
                      "attr_text": r[3], "display": r[3], "unit": unit_of(str(r[4] or "")), "raw_unit": r[4], "rate": v,
                      "trade": str(r[1]) if r[1] is not None else None, "notes": r[8], "source": f"Costs Handbook 2025/26 p{r[6]} (CPU rate)"})
    return rates
