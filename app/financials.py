"""Financial intelligence (specialist C03): the canonical financial matrix of a company, its accounting checks,
ratios, the tender's financial qualification and the data contracts of the FIN schedules.

    matrix(s, company_id)                           -> studio.financial-matrix.v1
    assess(s, job)                                  -> studio.financial-assessment.v1 (matrix + tender requirements)
    schedule(assessment, family)                    -> rows for FIN-3.1 / FIN-3.2 / FIN-3.3 / FIN-3.4 (data, not rendering)
    diagnose(job_id)                                -> why the financial answers of a workspace look as they do

Built on the Company Master's financial-period facts through binding.periods (every document's figures for a year
merged; two sources that disagree are a conflict with no value - never the first figure). Each value keeps its
company, period, currency, scale, statement and line, source fact / document / page and verification state.
Inconsistent figures are reported, never corrected. Revenue is never presented as construction turnover.

Why the existing Financial Examiner (quality.financial_examiner) did not protect the baseline Nyamache draft
(docs/draft-factory/SPECIALIST_C03_FINANCIAL.md): its rules fire on the draft's figures when run (reproduced in
tests), but (1) it works on form answers, after binding, and skips any answer a person edited or approved, with no
other signal; (2) it has no rule for equity above total assets when liabilities are missing, for a figure repeated
across years or across metrics, for unbound year labels, for revenue used as construction turnover or for an average
over fewer years than required; (3) its findings live on the answers, so another form or the Section III table can
show the same figures unchecked. The matrix below is checked once, before any form, with these rules added.
"""
import hashlib
import json
import re
from statistics import mean

from . import binding
from .models import Answer, Company, CompanyFact, Document, Field, Form, Job, Tender

SCHEMA = "studio.financial-matrix.v1"
STATEMENT = {"total_assets": "statement of financial position", "total_liabilities": "statement of financial position",
             "net_worth": "statement of financial position", "current_assets": "statement of financial position",
             "current_liabilities": "statement of financial position", "working_capital": "statement of financial position",
             "revenue": "income statement", "construction_turnover": "income statement / certified payments",
             "profit_before_tax": "income statement", "operating_cash_flow": "statement of cash flows"}
METRICS = list(STATEMENT)
SCALE = re.compile(r"(kshs?|kes|shs)?\s*['’]?\s*(000|thousands?|millions?|mn|m\b)", re.I)


def _digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()


def _scale(fact) -> int:
    t = f"{fact.unit or ''} {fact.excerpt or ''}"
    m = re.search(r"['’]000\b|in\s+thousands|kshs?\s*000|kes\s*000", t, re.I)
    if m:
        return 1000
    if re.search(r"in\s+millions|kshs?\s*m(illion)?s?\b|\bmn\b", t, re.I):
        return 1_000_000
    return 1


def _currency(c):
    t = (c or "").strip().upper()
    if not t:
        return None
    if re.search(r"KES|KSH|KENYA|SHILLING", t):
        return "KES"
    m = re.search(r"\b(USD|EUR|GBP|UGX|TZS|RWF|ZAR|CNY|INR)\b|US\s*DOLLAR|DOLLAR|EURO|POUND", t)
    return {"US DOLLAR": "USD", "DOLLAR": "USD", "EURO": "EUR", "POUND": "GBP"}.get(m.group(0), m.group(0)) if m else t[:8]


def _v(r, k):
    return (r["metrics"].get(k) or {}).get("value")


def _checks(out: list) -> list:
    """Accounting consistency of every period (the examiner's rules + the six it lacked). Pure: reports, never edits."""
    findings = []

    def find(code, severity, year, detail, metrics=()):
        findings.append(dict(code=code, severity=severity, year=year, metrics=list(metrics), detail=detail))
    v = _v
    for r in out:
        y = r["year"]
        ta, tl, nw, ca, cl, wc = (v(r, k) for k in ("total_assets", "total_liabilities", "net_worth", "current_assets", "current_liabilities", "working_capital"))
        if ta is not None and ca is not None and ca > ta * 1.005:
            find("ca_exceeds_ta", "blocking", y, f"{y}: current assets {binding.fmt(ca)} exceed total assets {binding.fmt(ta)}", ["current_assets", "total_assets"])
        if ta is not None and ca is not None and ta == ca:
            find("ta_equals_ca", "review", y, f"{y}: total assets equal current assets exactly ({binding.fmt(ta)}): one may have been read as the other",
                 ["total_assets", "current_assets"])
        if tl is not None and tl < 0:
            find("negative_liabilities", "blocking", y, f"{y}: total liabilities are negative ({binding.fmt(tl)})", ["total_liabilities"])
        if ta is not None and tl is not None and nw is not None and abs(ta - tl - nw) > 0.01 * abs(ta):
            find("balance_sheet_does_not_balance", "blocking", y, f"{y}: total assets {binding.fmt(ta)} ≠ liabilities {binding.fmt(tl)} + equity {binding.fmt(nw)}",
                 ["total_assets", "total_liabilities", "net_worth"])
        if ta is not None and nw is not None and nw > ta * 1.005 and (tl is None or tl >= 0):
            find("equity_exceeds_assets", "blocking", y, f"{y}: equity {binding.fmt(nw)} exceeds total assets {binding.fmt(ta)}"
                 + (" with no liabilities on file" if tl is None else ""), ["net_worth", "total_assets"])
        if cl is not None and tl is not None and cl > tl * 1.005:
            find("cl_exceeds_tl", "blocking", y, f"{y}: current liabilities {binding.fmt(cl)} exceed total liabilities {binding.fmt(tl)}",
                 ["current_liabilities", "total_liabilities"])
        if wc is not None and ca is not None and cl is not None and abs(wc - (ca - cl)) > 0.005 * max(abs(ca), 1):
            find("working_capital_mismatch", "blocking", y, f"{y}: working capital {binding.fmt(wc)} ≠ current assets − current liabilities",
                 ["working_capital"])
        # the same figure for two different measures in one year (other than liabilities that are all current)
        seen = {}
        for k, m in r["metrics"].items():
            if m["value"] is None:
                continue
            seen.setdefault(m["value"], []).append(k)
        for val, ks in seen.items():
            ks = [k for k in ks if k != "working_capital"]
            if len(ks) > 1 and set(ks) != {"total_liabilities", "current_liabilities"} and set(ks) != {"total_assets", "current_assets"}:
                find("same_figure_two_measures", "blocking", y, f"{y}: {binding.fmt(val)} is given for {' and '.join(k.replace('_', ' ') for k in ks)}", ks)
        missing = [k for k in ("total_assets", "total_liabilities", "net_worth", "revenue", "profit_before_tax") if v(r, k) is None
                   and k not in r["metrics"]]
        if missing:
            find("incomplete_year", "review", y, f"{y}: no figure on file for {', '.join(k.replace('_', ' ') for k in missing)}", missing)
    for k in ("profit_before_tax", "revenue", "total_assets", "net_worth", "operating_cash_flow"):
        vals = [(r["year"], v(r, k)) for r in out if v(r, k) is not None]
        for i, (y1, a) in enumerate(vals):
            for y2, b in vals[i + 1:]:
                if a == b and a:
                    find("same_figure_two_years", "review", y1, f"{k.replace('_', ' ')} is {binding.fmt(a)} in both {y2} and {y1}: possible, "
                         "but often a copied figure - verify against both years' statements", [k])
    for r in out:
        cur = _currency(r.get("currency"))
        r["currency"] = cur
        if cur not in (None, "KES"):
            find("foreign_currency", "review", r["year"], f"{r['year']}: figures in {cur}: the Kenya Shilling equivalent needs the exchange "
                 "rate the tender prescribes (ITT)", list(r["metrics"]))
    if len({_currency(r.get("currency")) for r in out} - {None}) > 1:
        find("mixed_currencies", "review", None, "Statements on file are in different currencies: years are not comparable without conversion")
    years = [r["year"] for r in out]
    gaps = [y for y in range(min(years), max(years)) if y not in years] if years else []
    if gaps:
        find("missing_years", "review", None, f"No financial statements on file for {', '.join(map(str, gaps))}")

    return findings


# ------------------------------------------------------------------ source recovery (before withholding)
STATEMENT_PAGE = re.compile(r"statement\s*of\s*(?:financial\s*position|comprehensive\s*income|profit\s*(?:or|and)\s*loss|cash\s*flows?)|"
                            r"balance\s*sheet|income\s*statement|profit\s*and\s*loss\s*account", re.I)
LABEL = {
    "total_assets": r"^\s*total\s*assets\b", "current_assets": r"^\s*(?:total\s*)?current\s*assets\b",
    "total_liabilities": r"^\s*total\s*liabilities\b(?!\s*and)", "current_liabilities": r"^\s*(?:total\s*)?current\s*liabilities\b",
    "net_worth": r"^\s*(?:total\s*equity|total\s*shareholders.?\s*funds|shareholders.?\s*funds|net\s*worth)\b",
    "revenue": r"^\s*(?:revenue|turnover|sales|total\s*revenue)\b", "profit_before_tax": r"^\s*profit\s*before\s*tax(?:ation)?\b",
    "operating_cash_flow": r"^\s*(?:net\s*cash\s*(?:generated\s*)?(?:from|by)\s*operating\s*activities|cash\s*generated\s*from\s*operations)\b",
}
NUMBER = re.compile(r"\(?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?")


def _statement_value(pages, filename, doc_id, year, metric):
    """The figure for `metric` in `year`'s column of a statement page of the company's own documents, with its quote."""
    rx = re.compile(LABEL[metric], re.I)
    for n, text in enumerate(pages or [], 1):
        if not text or not STATEMENT_PAGE.search(text) or str(year) not in text:
            continue
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        head = max(lines, key=lambda l: len(set(re.findall(r"\b(?:19|20)\d{2}\b", l))), default="")
        cols = list(dict.fromkeys(re.findall(r"\b(?:19|20)\d{2}\b", head)))
        if len(cols) < 1 or str(year) not in cols:
            continue
        scale = 1000 if re.search(r"['’]000|in\s+thousands|kshs?\s*000|kes\s*000", text, re.I) else 1
        for i, l in enumerate(lines):
            if not rx.search(l):
                continue
            nums = NUMBER.findall(l) or (NUMBER.findall(lines[i + 1]) if i + 1 < len(lines) and not re.search(r"[a-z]{4,}", lines[i + 1], re.I) else [])
            if len(nums) < len(cols):
                continue
            nums = nums[-len(cols):]
            raw = nums[cols.index(str(year))]
            val = float(raw.strip("()").replace(",", "")) * (-1 if raw.startswith("(") else 1) * scale
            return dict(value=val, document_id=doc_id, filename=filename, page=n, quote=l[:160])
    return None


# ------------------------------------------------------------------ statement reading (A3: real-world integrity)
SECTIONS = [("ncl", r"non.?\s*current\s*liab|long.?\s*term\s*(?:liab|borrow)|^\s*borrowings?\s*$"),
            ("cl", r"current\s*liab"), ("nca", r"non.?\s*current\s*ass|fixed\s*assets"), ("ca", r"current\s*ass"),
            ("eq", r"capital\s*employed|^\s*equity|capital\s*and\s*reserves|equity\s*and\s*liabilities")]
TOTALS = {"total_assets": r"^\s*total\s*assets\b", "total_liabilities": r"^\s*total\s*liabilities\b(?!\s*and)",
          "net_worth": r"^\s*(?:total\s*equity|total\s*shareholders.?\s*fu\w*|net\s*worth)\b",
          "current_assets": r"^\s*total\s*current\s*assets\b", "current_liabilities": r"^\s*total\s*current\s*liab"}
NUM_TOKEN = re.compile(r"^\(?-?\d{1,3}(?:\s?,\s?\d{3})+(?:\.\d+)?\)?$")


def _layout_rows(path: str, page_no: int):
    """The page as rows of (label, [(x, value)]) read from word positions: statements printed in columns lose their
    row structure in plain text (labels first, then each year's figures), so the rows are rebuilt geometrically."""
    import pymupdf as fitz
    with fitz.open(path) as doc:
        if page_no < 1 or page_no > doc.page_count:
            return [], []
        words = doc[page_no - 1].get_text("words")
    rows: list[list] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - yc) <= 3.5:
            rows[-1][1].append(w)
        else:
            rows.append([yc, [w]])
    years_x, out, title_year = [], [], None
    for _, ws in rows:
        ws.sort(key=lambda w: w[0])
        toks, i = [], 0
        while i < len(ws):  # OCR splits '143,161 ,896' into two words: join digit groups that touch
            w = list(ws[i])
            while i + 1 < len(ws) and re.match(r"^[\d,().]+$", w[4]) and re.match(r"^,?[\d,().]+$", ws[i + 1][4]) and ws[i + 1][0] - w[2] < 6:
                w[4] += ws[i + 1][4]
                w[2] = ws[i + 1][2]
                i += 1
            toks.append(w)
            i += 1
        yrs = [(t[0] + t[2]) / 2 for t in toks if re.fullmatch(r"(?:19|20)\d{2}", t[4])]
        if not title_year and re.search(r"year\s*ended", " ".join(t[4] for t in toks), re.I):
            ty = re.findall(r"(?:19|20)\d{2}", " ".join(t[4] for t in toks))
            title_year = int(ty[-1]) if ty else None
        if len(yrs) >= 1 and not years_x and all(re.fullmatch(r"(?:19|20)\d{2}|notes?|shs?|kshs?|kes", t[4], re.I) for t in toks):
            years_x = [(int(t[4]), (t[0] + t[2]) / 2) for t in toks if re.fullmatch(r"(?:19|20)\d{2}", t[4])]
            continue
        label = " ".join(t[4] for t in toks if not NUM_TOKEN.match(t[4].replace(" ", ""))).strip()
        nums = []
        for t in toks:
            v = t[4].replace(" ", "")
            if NUM_TOKEN.match(v):
                n = float(v.strip("()").replace(",", ""))
                nums.append(((t[0] + t[2]) / 2, -n if v.startswith("(") else n))
        out.append((label, nums))
    ys = [y for y, _ in years_x]
    if len(set(ys)) < len(ys) and title_year:  # a column header misprinted ('2023 2023'): the statement's title year leads
        years_x = [(title_year - i, x) for i, (_, x) in enumerate(sorted(years_x, key=lambda t: t[1]))]
    return years_x, out


def _balance_sheet(years_x, rows) -> dict:
    """{year: {metric: (value, quote)}} from one statement of financial position. Section subtotals are found by
    summation (or an unlabelled figure line), so 'capital employed / represented by' layouts - no 'Total assets' line,
    liabilities split between current liabilities and borrowings - are read as printed. Total assets, liabilities and
    equity are kept only when they balance; nothing is estimated."""
    out = {}
    for year, x in years_x:
        sec, items, subs, labelled = None, [], {}, {}
        for label, nums in rows:
            hit = [v for nx, v in nums if abs(nx - x) <= 45]
            hdr = next((k for k, rx in SECTIONS if re.search(rx, label, re.I)), None)
            tot = next((k for k, rx in TOTALS.items() if re.search(rx, label, re.I)), None)
            if tot and hit:
                labelled[tot] = (hit[-1], f"{label} {binding.fmt(hit[-1])}")
                continue
            if hdr and not hit:
                sec, items = hdr, []
                continue
            if not hit or sec is None:
                continue
            v = hit[-1]
            unlabelled = not re.search(r"[a-z]{3,}", label, re.I)
            summed = len(items) >= 2 and abs(sum(items) - v) <= max(2, 1e-5 * abs(v))
            if (unlabelled and items) or summed:
                subs.setdefault(sec, (v, f"{label or '(subtotal)'} {binding.fmt(v)}"))
                items = []
                continue
            if hdr:  # a heading printed with its figure (e.g. 'Borrowings 45,958,988'): the section's only line
                sec, items = hdr, []
            items.append(v)
        got = {}
        for k, src in (("current_assets", "ca"), ("current_liabilities", "cl")):
            if k in labelled or src in subs:
                got[k] = labelled.get(k) or subs[src]
        ta = labelled.get("total_assets") or (
            (subs["nca"][0] + subs["ca"][0], f"non-current assets {binding.fmt(subs['nca'][0])} + current assets {binding.fmt(subs['ca'][0])}")
            if "nca" in subs and "ca" in subs else None)
        tl = labelled.get("total_liabilities") or (
            (subs["cl"][0] + (subs.get("ncl") or (0, ""))[0], f"current liabilities {binding.fmt(subs['cl'][0])} + non-current liabilities "
             f"{binding.fmt((subs.get('ncl') or (0, ''))[0])}") if "cl" in subs else None)
        nw = labelled.get("net_worth") or subs.get("eq")
        if ta and tl and nw and abs(ta[0] - tl[0] - nw[0]) <= 0.005 * abs(ta[0]):
            got.update(total_assets=ta, total_liabilities=tl, net_worth=nw)
        else:
            got.update({k: v for k, v in labelled.items() if k in ("total_assets", "total_liabilities", "net_worth")})
        if got:
            out[year] = got
    return out


INCOME_PAGE = re.compile(r"statement\s*\w{0,3}\s*(?:compre\w*\s*income|profit\s*\w{0,3}\s*loss)|income\s*statement|profit\s*and\s*loss\s*account", re.I)
BALANCE_PAGE = re.compile(r"statement\s*\w{0,3}\s*financial\s*pos\w*|balance\s*sheet", re.I)
CASHFLOW_PAGE = re.compile(r"cash\s*flows?\s*statement|statement\s*\w{0,3}\s*cash\s*flows?", re.I)


def _cash_flow(years_x, rows) -> dict:
    out = {}
    for year, x in years_x:
        for label, nums in rows:
            hit = [v for nx, v in nums if abs(nx - x) <= 45]
            if hit and re.search(r"^\s*net\s*cash\b.{0,30}operat|cash\s*generated\s*from\s*operations", label, re.I):
                out[year] = {"operating_cash_flow": (hit[-1], f"{label} {binding.fmt(hit[-1])}")}
                break
    return out


TAX_LINE = re.compile(r"^\s*(?:income\s*)?tax(?:ation)?\s*(?:charge|expense|credit)?\b|^\s*taxation\b", re.I)


def _income_statement(years_x, rows) -> dict:
    """{year: {metric: (value, quote)}} from the face of an income statement: revenue as labelled, and profit before tax
    as the profit line printed immediately before the tax charge (statements label it 'profit before tax', 'net
    operating profit' ...); a note's reconciliation never outranks the face of the statement."""
    out = {}
    for year, x in years_x:
        got, last_profit = {}, None
        for label, nums in rows:
            hit = [v for nx, v in nums if abs(nx - x) <= 45]
            if re.match(r"^\s*(?:total\s*)?(?:revenue|turnover|sales)\b", label, re.I) and hit and "revenue" not in got:
                got["revenue"] = (hit[-1], f"{label} {binding.fmt(hit[-1])}")
            elif re.search(r"profit|loss", label, re.I) and hit and not TAX_LINE.search(label):
                last_profit = (hit[-1], f"{label} {binding.fmt(hit[-1])}")
                if re.search(r"before\s*tax", label, re.I):
                    got["profit_before_tax"] = last_profit
            elif TAX_LINE.search(label) and last_profit and "profit_before_tax" not in got:
                got["profit_before_tax"] = last_profit
        if got:
            out[year] = got
    return out


def _statement_index(s, company_id: int) -> dict:
    """{year: {metric: dict(value, document_id, filename, page, quote)}} read from the company's own statement pages.
    A metric two pages state differently is left out (the statements disagree: nothing is chosen)."""
    import os
    idx, clash = {}, set()
    for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id).order_by(Document.id):
        if not d.pages or not d.path or not os.path.exists(d.path):
            continue
        for n, text in enumerate(d.pages, 1):
            kind = ("balance" if BALANCE_PAGE.search(text) else "income" if INCOME_PAGE.search(text) else
                    "cash" if CASHFLOW_PAGE.search(text) else None) if text else None
            if not kind or re.search(r"\bform\s*fin|historical\s*financial\s*performance|notes\s*\(?continued", text, re.I):
                continue  # a previously completed tender form, or the notes: not the face of a statement
            try:
                yx, rows = _layout_rows(d.path, d.page_from + n - 1 if d.page_from and d.parent_id else n)
            except Exception:  # noqa: BLE001  (an unreadable page is simply not used)
                continue
            for year, ms in {"balance": _balance_sheet, "income": _income_statement, "cash": _cash_flow}[kind](yx, rows).items():
                for k, (v, q) in ms.items():
                    cur = idx.setdefault(year, {}).get(k)
                    if cur and abs(cur["value"] - v) > 0.5:
                        clash.add((year, k))
                    elif not cur:
                        idx[year][k] = dict(value=v, document_id=d.id, filename=d.filename, page=n, quote=q[:160])
    for y, k in clash:
        idx[y].pop(k, None)
    return idx


def _apply_statements(s, company_id: int, out: list, findings_cb) -> list:
    """A3: the audited statement is the authority for its own figures. A figure read from elsewhere (a previously
    completed tender form, a profile summary) or misread from the statement (capital employed taken as total assets,
    current liabilities as total liabilities) is replaced by the statement's figure, and the replacement is reported.
    Years and metrics the statements hold but the Company Master lacks are added from the statement."""
    try:
        idx = _statement_index(s, company_id)
    except Exception:  # noqa: BLE001
        return []
    done = []
    rows = {r["year"]: r for r in out}
    for year, ms in idx.items():
        r = rows.get(year)
        if r is None and not {"total_assets", "net_worth"} <= set(ms):
            continue  # a year the Company Master lacks is added only from a complete statement of financial position
        if r is None:
            r = rows[year] = dict(year=year, label=str(year), currency="KES", metrics={})
            out.append(r)
        for k, hit in ms.items():
            cur = r["metrics"].get(k) or {}
            prev = cur.get("value")
            if prev is not None and abs(prev - hit["value"]) <= max(0.5, 0.0005 * abs(hit["value"])):
                if not any(x.get("page") == hit["page"] and x.get("document_id") == hit["document_id"] for x in cur.get("sources") or []):
                    cur.setdefault("sources", []).append(dict(fact_id=None, value=hit["value"], document_id=hit["document_id"],
                                                              filename=hit["filename"], page=hit["page"], quote=hit["quote"],
                                                              method="statement_confirmation", review=None, verified_quote=True, scale=1))
                continue
            if cur.get("state") == "conflicting" or prev is not None or not cur:
                r["metrics"][k] = dict(value=hit["value"], state="recovered", statement=STATEMENT[k],
                                       sources=list(cur.get("sources") or []) + [dict(
                                           fact_id=None, value=hit["value"], document_id=hit["document_id"], filename=hit["filename"],
                                           page=hit["page"], quote=hit["quote"], method="statement_recovery", review=None,
                                           verified_quote=True, scale=1)])
                done.append(dict(year=year, metric=k, previous=prev, value=hit["value"], filename=hit["filename"], page=hit["page"],
                                 quote=hit["quote"], previous_pages=sorted({x.get("page") for x in cur.get("sources") or [] if x.get("page")})))
                if prev is not None:
                    findings_cb("superseded_by_statement", "review", year,
                                f"{year} {k.replace('_', ' ')}: {binding.fmt(prev)} on file (p"
                                + ", p".join(str(x) for x in done[-1]["previous_pages"] or ["?"]) +
                                f") differs from the audited statement {binding.fmt(hit['value'])} ({hit['filename']} p{hit['page']}): "
                                "the statement's figure is used", [k])
    out.sort(key=lambda r: -r["year"])
    return done


def _recover(s, company_id: int, out: list, findings: list) -> list:
    """Before a figure is withheld, try to recover the correct one from the audited statements themselves: the
    statement page of the company's own documents, the line, the column for that year. A recovered figure is kept
    only when it removes the year's blocking findings without creating new ones; nothing is recovered from memory."""
    targets = {}
    for f in findings:
        if f["severity"] == "blocking" and f["year"] is not None:
            for m in f["metrics"]:
                if m in LABEL:
                    targets.setdefault(f["year"], set()).add(m)
    if not targets:
        return []
    docs = [(d.pages, d.filename, d.id) for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id).order_by(Document.id)
            if d.pages]
    if not docs:
        return []
    done = []
    for r in out:
        y = r["year"]
        if y not in targets:
            continue
        before = [f for f in _checks([r]) if f["severity"] == "blocking"]
        trial = []
        for m in sorted(targets[y]):
            hit = next((h for h in (_statement_value(p, fn, did, y, m) for p, fn, did in docs) if h), None)
            cur = (r["metrics"].get(m) or {}).get("value")
            if hit and (cur is None or abs(hit["value"] - cur) > 0.5):
                trial.append((m, cur, hit))
        if not trial:
            continue
        saved = {m: dict(r["metrics"].get(m) or {}) for m, _, _ in trial}
        for m, cur, hit in trial:
            mm = r["metrics"].setdefault(m, dict(statement=STATEMENT[m], sources=[]))
            mm.update(value=hit["value"], state="recovered", sources=list(mm.get("sources") or []) + [dict(
                fact_id=None, value=hit["value"], document_id=hit["document_id"], filename=hit["filename"], page=hit["page"], quote=hit["quote"],
                method="statement_recovery", review=None, verified_quote=True, scale=1)])
        after = [f for f in _checks([r]) if f["severity"] == "blocking"]
        if len(after) < len(before) and not ({f["code"] for f in after} - {f["code"] for f in before}):
            done += [dict(year=y, metric=m, previous=cur, value=hit["value"], filename=hit["filename"], page=hit["page"], quote=hit["quote"])
                     for m, cur, hit in trial]
        else:  # the statement does not settle it: keep the figures as they were, withheld
            for m, prev in saved.items():
                if prev:
                    r["metrics"][m] = prev
                else:
                    r["metrics"].pop(m, None)
    return done


def matrix(s, company_id: int) -> dict:
    """Every financial period on file with every metric, its sources, state, checks and ratios. Latest year first."""
    facts = s.query(CompanyFact).filter(CompanyFact.company_id == company_id, CompanyFact.superseded_in.is_(None)).all()
    by_id = {f.id: f for f in facts}
    periods = binding.periods(facts)
    docs = {d.id: d for d in s.query(Document).filter(Document.id.in_({f.document_id for f in facts if f.document_id})).all()}
    out, findings = [], []

    def find(code, severity, year, detail, metrics=()):
        findings.append(dict(code=code, severity=severity, year=year, metrics=list(metrics), detail=detail))
    for p in periods:
        row = dict(year=p["year"], label=p["label"], currency=p.get("currency") or None, metrics={})
        for metric in METRICS:
            cands = p["candidates"].get(metric) or []
            if not cands:
                continue
            srcs = []
            for num_, fid, ent in cands:
                f = by_id.get(fid)
                d = docs.get(f.document_id) if f else None
                srcs.append(dict(fact_id=fid, value=num_, entity=ent, attribute=f.attribute if f else None,
                                 document_id=f.document_id if f else None, filename=d.filename if d else None,
                                 page=f.page if f else None, quote=(f.excerpt or "")[:160] if f else None,
                                 method=f.method if f else None, review=f.review_status if f else None,
                                 verified_quote=bool(f and f.verified_quote), scale=_scale(f) if f else 1))
            conflict = metric in p["conflicts"]
            scales = {x["scale"] for x in srcs}
            value = None if conflict or len(scales) > 1 else (p["values"].get(metric) or (None, None))[0]
            state = ("conflicting" if conflict else "scale_unclear" if len(scales) > 1 else
                     "verified" if any(x["review"] == "verified" for x in srcs) else
                     "quote_checked" if any(x["verified_quote"] for x in srcs) else "extracted")
            row["metrics"][metric] = dict(value=value * next(iter(scales)) if value is not None else None, state=state,
                                          statement=STATEMENT[metric], sources=srcs)
            if conflict:
                find("conflicting_sources", "blocking", p["year"], f"{p['year']} {metric.replace('_', ' ')}: the documents disagree ("
                     + "; ".join(f"{binding.fmt(x['value'])} in {x['filename'] or 'fact ' + str(x['fact_id'])}"
                                 + (f" p{x['page']}" if x['page'] else "") for x in srcs) + ")", [metric])
            if len(scales) > 1:
                find("scale_unclear", "blocking", p["year"], f"{p['year']} {metric.replace('_', ' ')}: figures in different scales", [metric])
        out.append(row)
    out.sort(key=lambda r: -r["year"])
    from_statements = _apply_statements(s, company_id, out, find)

    base = list(findings)
    findings = base + _checks(out)
    recovered = _recover(s, company_id, out, findings)
    if recovered:
        done = {(x["year"], x["metric"]) for x in recovered}
        base = [f for f in base if not ({(f["year"], m) for m in f["metrics"]} <= done)]
        findings = base + _checks(out)

    def v(r, k):
        return _v(r, k)
    # ---------------------------------------------------------------- ratios (from consistent figures only)
    bad = {(f["year"], m) for f in findings if f["severity"] == "blocking" for m in f["metrics"]}
    for r in out:
        def ok(k):
            return v(r, k) if (r["year"], k) not in bad else None
        ca, cl, ta, tl, nw, rev, pbt = (ok(k) for k in ("current_assets", "current_liabilities", "total_assets", "total_liabilities",
                                                         "net_worth", "revenue", "profit_before_tax"))
        r["ratios"] = dict(current_ratio=round(ca / cl, 2) if ca is not None and cl else None,
                           working_capital=round(ca - cl, 2) if ca is not None and cl is not None else None,
                           debt_ratio=round(tl / ta, 3) if tl is not None and ta else None,
                           net_worth_calculated=round(ta - tl, 2) if ta is not None and tl is not None else None,
                           pbt_margin=round(pbt / rev, 3) if pbt is not None and rev else None)
    return dict(schema=SCHEMA, company_id=company_id, periods=out, findings=findings, recovered=from_statements + recovered,
                sha256=_digest([(r["year"], {k: m["value"] for k, m in r["metrics"].items()}) for r in out]))


# ------------------------------------------------------------------ the tender's financial requirements
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _num(t):
    t = (t or "").strip().lower()
    return WORDNUM.get(t) or (int(t) if t.isdigit() else None)


def requirements(s, tender: Tender) -> dict:
    """Years of statements, minimum average annual (construction) turnover over how many years, and liquid financial
    resources, as the tender states them (deterministic; a blank '[insert amount]' is reported as not stated)."""
    from .preparation import tender_facts
    tf = tender_facts(s, tender.id)
    text = " ".join(re.sub(r"\s+", " ", p or "") for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender.id)
                    for p in (d.pages or []))
    out = dict(years=None, years_source=None, min_average_turnover=None, turnover_years=None, turnover_source=None,
               financial_resources=None, resources_source=None, notes=[])
    if "financial_years_required" in tf and _num(re.sub(r"\D*(\d+).*", r"\1", tf["financial_years_required"].value)):
        out["years"] = _num(re.sub(r"\D*(\d+).*", r"\1", tf["financial_years_required"].value))
        out["years_source"] = f"Tender Master (p{tf['financial_years_required'].page})"
    m = re.search(r"audited\s*(?:financial\s*)?(?:reports?|statements?|accounts?|balance\s*sheets?)[^.]{0,60}?(?:for|of)\s*(?:the\s*)?(?:last|past)?\s*"
                  r"\(?(\w+)\)?\s*(?:\[\s*\d\s*\]\s*)?(?:financial\s*)?years", text, re.I)
    if not out["years"] and m and _num(m.group(1)):
        out["years"], out["years_source"] = _num(m.group(1)), "tender text: " + m.group(0)[:120]
    m = re.search(r"minimum\s*average\s*annual\s*(?:construction\s*)?turnover\s*of\s*(?:kenya\s*shillings|kes|kshs?\.?)\s*([\d,]{4,}|\[[^\]]*\])", text, re.I)
    if m:
        if m.group(1).startswith("["):
            out["notes"].append("Minimum average annual turnover is left blank in the tender ('" + m.group(1)[:30] + "')")
        else:
            out["min_average_turnover"] = float(m.group(1).replace(",", ""))
        out["turnover_source"] = "tender text: " + m.group(0)[:140]
        y = re.search(r"(?:last|past)\s*\[?\s*(\w+)\s*\]?\s*(?:\(\d+\)\s*)?years", text[m.end():m.end() + 300], re.I)
        out["turnover_years"] = _num(y.group(1)) if y and _num(y.group(1)) else None
    m = re.search(r"financial\s*resources\s*(?:equal\s*(?:to\s*)?or\s*above|of\s*at\s*least|not\s*less\s*than|of)\s*(?:kenya\s*shillings|kes|kshs?\.?)\s*([\d,]{4,})", text, re.I)
    if m:
        out["financial_resources"], out["resources_source"] = float(m.group(1).replace(",", "")), "tender text: " + m.group(0)[:140]
    return out


def assess(s, job: Job) -> dict:
    """The matrix for the bidding company with the tender's requirements applied: the periods the tender asks for,
    construction turnover (never revenue unless confirmed), the average over the required years, and pass / fail /
    undetermined per requirement with the reason."""
    c, t = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
    mx = matrix(s, c.id)
    rq = requirements(s, t)
    n = rq["years"] or 3
    periods = mx["periods"][:n]
    blocking = [f for f in mx["findings"] if f["severity"] == "blocking" and (f["year"] is None or f["year"] in {p["year"] for p in periods})]
    turnover = []
    stop = {(f["year"], m): f["detail"] for f in mx["findings"] if f["severity"] == "blocking" for m in f["metrics"]}
    for p in mx["periods"][:max(n, rq["turnover_years"] or n)]:
        ct = p["metrics"].get("construction_turnover")
        rev = p["metrics"].get("revenue")
        why = stop.get((p["year"], "construction_turnover")) or stop.get((p["year"], "revenue"))
        if why and (ct or rev):
            turnover.append(dict(year=p["year"], value=None, basis="withheld", state="withheld",
                                 note=f"Not established: {why}"))
        elif ct and ct["value"] is not None:
            turnover.append(dict(year=p["year"], value=ct["value"], basis="construction turnover", state=ct["state"]))
        elif rev and rev["value"] is not None:
            turnover.append(dict(year=p["year"], value=None, proxy=rev["value"], basis="revenue only",
                                 state="unconfirmed", note="Reported revenue, not evidenced as construction turnover: confirm the "
                                                           "construction share (certified payments) before it is used"))
        else:
            turnover.append(dict(year=p["year"], value=None, basis=None, state="missing"))
    ty = rq["turnover_years"] or n
    cur = {p["year"]: p.get("currency") for p in mx["periods"]}
    for x in turnover:
        if x["value"] is not None and cur.get(x["year"]) not in (None, "KES"):
            x.update(kes=None, currency=cur[x["year"]], note=f"In {cur[x['year']]}: needs the tender's exchange rate for the KES equivalent")
    usable = [x for x in turnover[:ty] if x["value"] is not None and cur.get(x["year"]) in (None, "KES")]
    avg = round(mean(x["value"] for x in usable), 2) if len(usable) == ty and ty else None
    checks = []
    from .preparation import latest_responses
    res = latest_responses(s, job.id)
    if res.get("bidder_structure") is not None and str(res["bidder_structure"].value) == "joint_venture":
        checks.append(dict(key="joint_venture", result="undetermined",
                           detail="Joint venture: the tender's Section III applies to each member and to the JV combined; only "
                                  f"{c.name}'s statements are on this workspace - each partner's statements are needed"
                                  + (f" ({res['jv_partner'].value})" if res.get("jv_partner") is not None else "")))
    if len(mx["periods"]) < n:
        checks.append(dict(key="years", result="fail", detail=f"{len(mx['periods'])} year(s) of statements on file; the tender asks for {n}"))
    else:
        checks.append(dict(key="years", result="pass" if not blocking else "undetermined",
                           detail=f"{n} year(s) on file" + (f"; {len(blocking)} accounting finding(s) to resolve" if blocking else "")))
    if rq["min_average_turnover"]:
        checks.append(dict(key="average_turnover", result=("pass" if avg >= rq["min_average_turnover"] else "fail") if avg is not None else "undetermined",
                           detail=f"Average construction turnover over {ty} year(s): {binding.fmt(avg) if avg is not None else 'not established'}; "
                                  f"required {binding.fmt(rq['min_average_turnover'])}"))
    else:
        checks.append(dict(key="average_turnover", result="not_stated", detail="; ".join(rq["notes"]) or "No minimum turnover stated"))
    return dict(schema="studio.financial-assessment.v1", job_id=job.id, company=c.name, matrix=mx, requirements=rq, periods_used=[p["year"] for p in periods],
                turnover=turnover, average_turnover=avg, average_years=ty, average_basis=(f"construction turnover, {ty} years" if avg is not None else None),
                blocking=blocking, checks=checks, ready=not blocking and avg is not None if rq["min_average_turnover"] else not blocking)


# ------------------------------------------------------------------ FIN schedule data contracts (ChatGPT binds and renders)
def schedule(assessment: dict, family: str) -> dict:
    """Structured rows a FIN form consumes. Each cell: {value, state, sources, withheld_reason}. A figure with a
    blocking finding is withheld (value None) with the reason, never printed as if verified."""
    mx = assessment["matrix"]
    bad = {(f["year"], m): f["detail"] for f in assessment["blocking"] for m in f["metrics"]}
    fam = family.upper().replace(" ", "")

    def cell(p, k):
        m = p["metrics"].get(k)
        if not m:
            return dict(value=None, state="missing", sources=[], withheld_reason="No figure on file")
        if (p["year"], k) in bad:
            return dict(value=None, state="withheld", sources=m["sources"], withheld_reason=bad[(p["year"], k)])
        return dict(value=m["value"], state=m["state"], sources=m["sources"], withheld_reason=None)
    if fam.startswith("FIN-3.1"):
        # exactly the periods the tender asks for (latest first); a required year with no statements is an empty column
        n = assessment["requirements"].get("years") or 3
        latest = mx["periods"][0]["year"] if mx["periods"] else None
        by_year = {p["year"]: p for p in mx["periods"]}
        want = [latest - i for i in range(n)] if latest else []
        periods = [by_year.get(y) or dict(year=y, currency=None, metrics={}, ratios=dict(working_capital=None)) for y in want]
        cols = [dict(n=i + 1, year=p["year"], currency=p.get("currency"), on_file=p["year"] in by_year) for i, p in enumerate(periods)]
        rows = {k: [cell(p, k) for p in periods] for k in METRICS if k not in ("construction_turnover",)}
        for i, p in enumerate(periods):
            rows["working_capital"][i] = dict(value=p["ratios"]["working_capital"], state="calculated", sources=[],
                                              withheld_reason=None if p["ratios"]["working_capital"] is not None else "Needs consistent current assets and liabilities") \
                if not p["metrics"].get("working_capital") else rows["working_capital"][i]
        review = {(f["year"], m): f["detail"] for f in mx["findings"] if f["severity"] == "review" for m in f["metrics"]}
        for k, cells in rows.items():
            for p, c in zip(periods, cells):
                if (p["year"], k) in review and c.get("value") is not None:
                    c["verify"] = review[(p["year"], k)]
        return dict(family="FIN-3.1", columns=cols, rows=rows, labels="actual financial years (never 'Year 1')", periods_required=n,
                    recovered=[x for x in mx.get("recovered") or [] if x["year"] in want])
    if fam.startswith("FIN-3.2"):
        return dict(family="FIN-3.2", rows=assessment["turnover"], average=assessment["average_turnover"],
                    average_years=assessment["average_years"], basis=assessment["average_basis"],
                    withheld_reason=None if assessment["average_turnover"] is not None else
                    "Construction turnover is not established for every year the tender asks for")
    if fam.startswith("FIN-3.3"):
        rq = assessment["requirements"]
        return dict(family="FIN-3.3", required=rq["financial_resources"], required_source=rq["resources_source"], rows=[],
                    note="Sources of finance come from bank letters / lines of credit in the evidence register (core evidence engine); "
                         "this contract supplies the requirement and the working capital of the latest consistent year",
                    working_capital=next((p["ratios"]["working_capital"] for p in mx["periods"] if p["ratios"]["working_capital"] is not None), None))
    if fam.startswith("FIN-3.4"):
        return dict(family="FIN-3.4", rows=[], note="Current contract commitments come from the Company Master's ongoing projects (core "
                                                   "records binder); no financial-matrix figure is used")
    raise ValueError(f"No financial schedule contract for {family}")


# ------------------------------------------------------------------ diagnosis on a live workspace (C03 investigation)
def diagnose(job_id: int) -> dict:
    """For each financial answer of a workspace: the figure, its state, whether a person edited it (the examiner then
    leaves it alone), the examiner's last trace step, and whether it agrees with the canonical matrix."""
    from .db import session_scope
    with session_scope() as s:
        job = s.get(Job, job_id)
        mx = matrix(s, job.company_id)
        latest = mx["periods"]
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id, Field.attribute_hint.like("fin:%")).all())
        out = []
        for a, f, fm in rows:
            m = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint or "")
            metric, n = (m.group(1), int(m.group(2))) if m else (f.attribute_hint, None)
            p = latest[n - 1] if n and n <= len(latest) else None
            mv = ((p or {}).get("metrics") or {}).get(metric, {}).get("value") if p else None
            ex = [t for t in (a.trace or []) if t.get("step") == "financial_examiner"]
            out.append(dict(form=fm.code, field=f.label[:60], hint=f.attribute_hint, value=a.value, status=a.status,
                            customer_edited=bool(a.customer_edited), examiner=ex[-1] if ex else None, matrix_year=p["year"] if p else None,
                            matrix_value=mv, agrees=(binding.num(a.value) == mv) if mv is not None and binding.num(a.value) is not None else None))
        return dict(job_id=job_id, answers=out, matrix_findings=mx["findings"],
                    summary=dict(answers=len(out), customer_edited=sum(1 for x in out if x["customer_edited"]),
                                 examiner_flagged=sum(1 for x in out if x["status"] == "conflicting_evidence"),
                                 disagree_with_matrix=sum(1 for x in out if x["agrees"] is False)))


if __name__ == "__main__":  # on the production machine: python -m app.financials <workspace id>
    import sys
    print(json.dumps(diagnose(int(sys.argv[1])), indent=2, default=str))
