"""Rate library: load the company's own rates from Excel / CSV / JSON into one shape.

Every rate: {code, description, unit (normalised), rate, trade, source, date, notes}
Column names are detected from the header row, so most existing rate sheets load as they are:
  description | item | particulars ...      -> description
  unit | uom                                -> unit
  rate | unit rate | price | kes | amount   -> rate
  code | ref | item no                      -> code
  trade | section | category | element      -> trade
A sheet may also carry section header rows (a description with no unit/rate); they become the
trade for the rows under them.
"""
import csv
import io
import json
import re

from .extract import unit_of

HEAD = {
    "description": r"^(description|item description|particulars|work item|details|item)$",
    "unit": r"^(unit|units|uom|unit of measure)$",
    "rate": r"^(rate|unit rate|rates|price|unit price|rate \(kes\)|rate kes|kes|kshs|amount|cost)$",
    "code": r"^(code|ref|ref\.|reference|item no\.?|item code|no\.?)$",
    "trade": r"^(trade|section|category|element|work section|group)$",
    "notes": r"^(notes?|remarks?|comments?|basis)$",
    "date": r"^(date|updated|as at|valid from)$",
}


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return float(s) if s not in ("", ".", "-") else None
    except ValueError:
        return None


def _map_header(row):
    m = {}
    for i, c in enumerate(row):
        t = re.sub(r"\s+", " ", str(c or "")).strip().lower()
        for k, rx in HEAD.items():
            if k not in m and re.match(rx, t):
                m[k] = i
    return m if "description" in m and "rate" in m else None


def from_rows(rows, source="library"):
    out, hmap, trade = [], None, None
    for r in rows:
        r = list(r)
        if hmap is None:
            hmap = _map_header(r)
            continue
        get = lambda k: r[hmap[k]] if k in hmap and hmap[k] < len(r) else None  # noqa: E731
        desc = str(get("description") or "").strip()
        rate = _num(get("rate"))
        unit = unit_of(str(get("unit") or ""))
        if not desc:
            continue
        if rate is None and not unit:
            trade = desc[:80]          # section header row
            continue
        if rate is None:
            continue
        out.append({"code": str(get("code") or "").strip() or None, "description": desc, "unit": unit,
                    "raw_unit": str(get("unit") or "").strip(), "rate": rate,
                    "trade": str(get("trade") or "").strip() or trade, "notes": get("notes"),
                    "date": str(get("date")) if get("date") else None, "source": source})
    return out


def load(data: bytes, filename: str, region: str | None = None):
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        if "Regional Rates" in wb.sheetnames and "CPU Rates" in wb.sheetnames:
            from .handbook import load_handbook        # Costs Handbook layout: one column per region
            return load_handbook(wb, region or "Central")
        out = []
        for ws in wb.worksheets:
            out += from_rows(ws.iter_rows(values_only=True), source=f"{filename}:{ws.title}")
        return out
    if name.endswith(".csv"):
        return from_rows(csv.reader(io.StringIO(data.decode("utf-8-sig"))), source=filename)
    if name.endswith(".json"):
        j = json.loads(data)
        rows = j.get("rates", j) if isinstance(j, dict) else j
        return [{"code": r.get("code"), "description": r["description"], "unit": unit_of(r.get("unit", "")),
                 "raw_unit": r.get("unit"), "rate": float(r["rate"]), "trade": r.get("trade"),
                 "notes": r.get("notes"), "date": r.get("date"), "source": filename} for r in rows]
    if name.endswith(".pdf"):
        import pymupdf as fitz
        doc = fitz.open(stream=data, filetype="pdf")
        rows = []
        for p in doc:
            for t in p.find_tables().tables:
                rows += t.extract()
        return from_rows(rows, source=filename)
    raise ValueError("Rate library must be .xlsx, .csv, .json or .pdf")
