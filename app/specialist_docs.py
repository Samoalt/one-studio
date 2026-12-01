"""Specialist documents (C06): professional, editable Word documents built from the specialist records, data first.

    data(job_id, org_id)                 -> {key: structured content} for every specialist document of a workspace
    docx(key, content, mode="clean")     -> Word bytes; mode "clean" for the draft, "review" with reasons and sources
    documents(job_id, org_id, mode)      -> [{key, artifact_key, title, docx, content_hash, state}]

Documents (artifact keys for the Composer, which places them; it does not rebuild them):
    specialist-grand-summary     the tender's own bills, subtotal, VAT as the tender treats it, total, amount in words
    specialist-fin-3.1           financial situation in actual years; a contradicted figure is never printed
    specialist-fin-3.2           annual construction turnover and its average (revenue is never shown as turnover)
    specialist-procurement       long-lead items, the work package that installs them, the order-by point
    specialist-resources         people and plant the company can prove, claims without proof, additions to acquire
    specialist-risk-register     the commercial and delivery risks Studio itself has established, each with its source

Clean documents state nothing Studio has not established: no "equals the Form of Tender" unless the tender sum is
approved and reconciled; no figure that a check has withheld; no lead time a supplier has not given.
"""
import hashlib
import io
import json

from docx import Document as Docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

GREEN, GREY, AMBER = RGBColor(0x15, 0x3D, 0x32), RGBColor(0x5D, 0x6B, 0x67), RGBColor(0xB4, 0x53, 0x09)
TITLES = {"grand-summary": "Grand Summary", "fin-3.1": "Form FIN-3.1 — Financial Situation and Performance",
          "fin-3.2": "Form FIN-3.2 — Average Annual Construction Turnover", "procurement": "Procurement Schedule — Long-Lead Items",
          "resources": "Resource Register — Personnel and Equipment", "risk-register": "Commercial and Delivery Risk Register",
          "equipment-deployment": "Equipment Deployment Schedule"}
FIN_ROWS = [("total_assets", "Total Assets (TA)"), ("total_liabilities", "Total Liabilities (TL)"), ("net_worth", "Total Equity / Net Worth (NW)"),
            ("current_assets", "Current Assets (CA)"), ("current_liabilities", "Current Liabilities (CL)"), ("working_capital", "Working Capital (WC)"),
            ("revenue", "Total Revenue (TR)"), ("profit_before_tax", "Profit Before Tax (PBT)"), ("operating_cash_flow", "Cash Flow from Operating Activities")]


def money(v):
    return f"{v:,.2f}" if isinstance(v, (int, float)) else ""


# ------------------------------------------------------------------ data
def data(job_id: int, org_id: int) -> dict:
    """The content of every specialist document, from the specialist records (read-only)."""
    from . import commitments as cm
    from . import financials as fin
    from . import qs
    from . import technical_scope as tsc
    from . import technical_studio as ts
    from .db import session_scope
    from .models import Company, Job, Tender
    with session_scope() as s:
        job = s.get(Job, job_id)
        c = s.get(Company, job.company_id) if job else None
        t = s.get(Tender, job.tender_id) if job else None
        if not c or not t or c.org_id != org_id or t.org_id != org_id:
            raise LookupError("Workspace not found")
        head = dict(company=c.name, tender=t.title, reference=getattr(t, "reference", None))
        commits = {x["key"]: x for x in cm.build(s, job)}
        run, approved = qs.latest_run(s, job_id, completed=True), qs.approved_run(s, job_id)
        gs = qs.grand_summary(run, approved)
        fa = fin.assess(s, job)
        try:
            ctx = ts.context(s, job_id, org_id)
        except Exception:  # noqa: BLE001
            ctx = None
        row = ts.latest(s, job_id)
        scope = tsc.package(ctx, row.model if row else None, row.result if row else None) if ctx else None
    out = {}
    ts_c, words = commits.get("tender_sum") or {}, commits.get("amount_in_words") or {}
    vat = (commits.get("vat") or {}).get("value") or {}
    out["grand-summary"] = dict(head, available=gs is not None, bills=(gs or {}).get("bills") or [], subtotal=(gs or {}).get("subtotal"), additions=(gs or {}).get("additions") or [],
                                tax=(gs or {}).get("tax"), tax_rate=(gs or {}).get("tax_rate"), tax_treatment=(gs or {}).get("tax_treatment"),
                                total=(gs or {}).get("total"), words=(words.get("value") or {}).get("text"),
                                status=ts_c.get("status"), approved=ts_c.get("status") == "approved",
                                reconciled=bool(gs and gs.get("reconciled")), blockers=(gs or {}).get("blockers") or [], note=ts_c.get("note"),
                                vat_status=(commits.get("vat") or {}).get("status"), vat_text=vat.get("treatment"),
                                form_of_tender_verified=False)   # set by the Composer after checking the rendered form
    out["fin-3.1"] = dict(head, **fin.schedule(fa, "FIN-3.1"), findings=fa["blocking"])
    out["fin-3.2"] = dict(head, **fin.schedule(fa, "FIN-3.2"), requirement=fa["requirements"].get("min_average_turnover"),
                          checks=fa["checks"])
    if scope:
        out["procurement"] = dict(head, items=scope["procurement"], programme=scope["programme"], applicable="procurement" in scope["applicability"]["documents"])
        out["resources"] = dict(head, **scope["resources"])
        out["equipment-deployment"] = dict(head, items=scope["deployment"], working_days=scope["programme"]["working_days"])
    out["risk-register"] = dict(head, risks=_risks(commits, fa, gs, scope))
    return out


def _risks(commits, fa, gs, scope):
    """Risks Studio has itself established, each with its source and the action that settles it (not a generic list)."""
    r = []
    for x in commits.values():
        if x["status"] == "conflicting":
            r.append(dict(risk=f"{x['label']}: the tender contradicts itself" if x["contradiction"].get("items") else f"{x['label']}: conflicting",
                          source="Tender Clarifications Register" if x["key"].startswith("security") else "Tender commitments",
                          effect="Non-responsive tender if the wrong value is committed", action=x.get("note") or "Resolve before submission",
                          severity="high"))
    for f in fa["blocking"][:8]:
        r.append(dict(risk=f"Financial statements: {f['detail']}", source="Financial matrix", effect="Financial qualification cannot be shown",
                      action="Confirm the figure against the audited statements", severity="high"))
    if gs:
        for b in gs.get("blockers") or []:
            r.append(dict(risk=f"Bill of quantities: {b}", source="BoQ reconciliation", effect="The tender sum is not established",
                          action="Price or decide the rows, then approve the pricing revision", severity="high"))
    else:
        r.append(dict(risk="The bill of quantities is not priced", source="Pricing", effect="No tender sum", action="Price the bill", severity="high"))
    for p in (scope or {}).get("procurement") or []:
        if p.get("critical"):
            r.append(dict(risk=f"Long-lead item on the critical path: {p['item']}", source="Programme and bill",
                          effect="Late delivery delays completion", action=p["action"], severity="medium"))
    cp = commits.get("completion_period") or {}
    if cp.get("status") == "conflicting":
        r.append(dict(risk="The programme is longer than the time for completion", source="Programme", effect="Liquidated damages or rejection",
                      action="Re-plan or resource the critical path", severity="high"))
    unproven = [e for e in ((scope or {}).get("resources") or {}).get("equipment") or [] if e["state"] != "verified"]
    if unproven:
        r.append(dict(risk=f"{len(unproven)} item(s) of plant claimed without ownership or hire evidence", source="Resource register",
                      effect="Equipment marks lost; claim may be challenged", action="Attach logbooks or hire agreements", severity="medium"))
    return r


# ------------------------------------------------------------------ rendering
def _doc(title, head):
    d = Docx()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Arial", Pt(10)
    st.paragraph_format.space_after = Pt(4)
    for name, size in (("Title", 18), ("Heading 1", 13), ("Heading 2", 11)):
        h = d.styles[name]
        h.font.name, h.font.size, h.font.bold, h.font.color.rgb = "Arial", Pt(size), True, GREEN
    for sec in d.sections:
        sec.left_margin = sec.right_margin = Cm(2)
        sec.top_margin = sec.bottom_margin = Cm(2)
    d.add_heading(title, 0)
    p = d.add_paragraph()
    r = p.add_run(f"Tenderer: {head['company']}\nTender: {head['tender']}" + (f"\nReference: {head['reference']}" if head.get("reference") else ""))
    r.font.size, r.font.color.rgb = Pt(9), GREY
    return d


def _shade(cell, hexcolor):
    tc = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), hexcolor)
    tc.append(sh)


def _table(d, cols, rows, widths=None, right=()):
    t = d.add_table(rows=1, cols=len(cols))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, c in enumerate(cols):
        cell = t.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(c)
        run.bold, run.font.size, run.font.color.rgb = True, Pt(9), RGBColor(0xFF, 0xFF, 0xFF)
        _shade(cell, "153D32")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            par = cells[i].paragraphs[0]
            if isinstance(v, tuple):         # (text, style): "bold" | "note"
                run = par.add_run(v[0])
                run.bold = v[1] == "bold"
                if v[1] == "note":
                    run.italic, run.font.color.rgb = True, AMBER
            else:
                run = par.add_run("" if v is None else str(v))
            run.font.size = Pt(9)
            if i in right:
                par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if widths:
        t.autofit = False
        for col, w in zip(t.columns, widths):
            col.width = Cm(w)
        for row in t.rows:
            for c, w in zip(row.cells, widths):
                c.width = Cm(w)
    return t


def _note(d, text):
    p = d.add_paragraph()
    r = p.add_run(text)
    r.italic, r.font.size, r.font.color.rgb = True, Pt(8.5), AMBER


def _blank(review, reason):
    return (f"[withheld: {reason[:110]}]", "note") if review and reason else "________"


def docx(key: str, c: dict, mode: str = "clean") -> bytes:
    review = mode == "review"
    d = _doc(TITLES[key], c)
    if key == "grand-summary":
        if not c["available"]:
            d.add_paragraph("The bill of quantities has not been priced.")
        else:
            rows = [(b["bill"], b["text"].split(" ", 1)[-1] if b["text"][:1].isdigit() else b["text"], money(b["amount"])) for b in c["bills"]]
            rows.append(("", ("Subtotal", "bold"), (money(c["subtotal"]), "bold")))
            for a in c.get("additions") or []:   # the grand summary's printed additions (contingency ...), each on its own line
                rows.append(("", f"Add {a.get('name') or 'addition'} at {a['rate']:g}% of the subtotal".capitalize() if a.get("rate") is not None
                             else (a.get("text") or "Addition"), money(a["amount"])))
            if c["tax_treatment"] == "added" and c["tax_rate"]:
                rows.append(("", f"Add VAT at {c['tax_rate']:g}%", money(c["tax"])))
            label = "TOTAL CARRIED TO FORM OF TENDER" + (" (VAT inclusive)" if c["tax_treatment"] == "inclusive" else "")
            rows.append(("", (label, "bold"), (money(c["total"]), "bold")))
            _table(d, ["Bill", "Description", "Amount (KES)"], rows, widths=[1.5, 11, 4.5], right=(2,))
            if c["words"] and c["approved"]:
                d.add_paragraph().add_run(f"Amount in words: {c['words']}").bold = True
            elif review:
                _note(d, "Amount in words is written once the tender sum is approved: " + (c.get("note") or c.get("status") or ""))
            if c["tax_treatment"] not in ("inclusive", "added"):
                _note(d, "VAT: the tender does not state its treatment — confirm" if review else "")
            if review:
                _note(d, ("Reconciled: rows → the tender's bills → subtotal → VAT." if c["reconciled"] else "Not reconciled: " + "; ".join(c["blockers"]) + ".")
                      + f" Tender sum: {c['status']}.")
            if c["approved"] and c["reconciled"] and c.get("form_of_tender_verified"):
                # stated only when the Composer has checked the rendered Form of Tender carries this amount
                d.add_paragraph("The total above is the amount entered in the Form of Tender.")
    elif key == "fin-3.1":
        cols = ["Financial information (KES)"] + [str(x["year"]) for x in c["columns"]]
        rows = []
        for k, label in FIN_ROWS:
            cells = (c["rows"].get(k) or [])
            rows.append([label] + [money(x["value"]) if x["value"] is not None else _blank(review, x.get("withheld_reason")) for x in cells])
        if c["columns"]:
            _table(d, cols, rows, widths=[6] + [11 / max(1, len(c["columns"]))] * len(c["columns"]), right=tuple(range(1, len(cols))))
        else:
            d.add_paragraph("No audited financial statements are on file.")
        if review:
            for x in c.get("recovered") or []:
                _note(d, f"• Recovered {x['year']} {x['metric'].replace('_', ' ')}: {money(x['value'])} from {x['filename']} p{x['page']} "
                         f"(\u201c{x['quote']}\u201d), replacing {money(x['previous']) if x['previous'] is not None else 'nothing'}")
            for k, cells in c["rows"].items():
                for col, x in zip(c["columns"], cells):
                    if x.get("verify"):
                        _note(d, f"• Verify {col['year']} {k.replace('_', ' ')}: {x['verify']}")
            for f in c.get("findings") or []:
                _note(d, f"• {f['detail']}")
            srcs = sorted({f"{s['filename'] or 'document'} p{s['page']}" for cells in c["rows"].values() for x in cells for s in x.get("sources") or []
                           if s.get("page")})
            if srcs:
                _note(d, "Sources: " + "; ".join(srcs[:20]))
    elif key == "fin-3.2":
        rows = []
        for x in c["rows"]:
            v = money(x["value"]) if x.get("value") is not None else _blank(review, x.get("note") or ("No figure on file" if x.get("state") == "missing" else None))
            rows.append([str(x["year"]), v, "KES" if x.get("value") is not None else ""])
        _table(d, ["Year", "Annual construction turnover", "Currency"], rows, widths=[3, 9, 3], right=(1,))
        p = d.add_paragraph()
        p.add_run("Average annual construction turnover: ").bold = True
        p.add_run(f"KES {money(c['average'])} ({c['basis']})" if c["average"] is not None else "________")
        if review and c.get("withheld_reason"):
            _note(d, c["withheld_reason"])
        if review:
            for chk in c.get("checks") or []:
                _note(d, f"{chk['key'].replace('_', ' ')}: {chk['result']} — {chk['detail']}")
    elif key == "procurement":
        rows = [[x["item"].title(), "; ".join(f"{l['ref'] or ''} {l['description'][:60]}".strip() for l in x["lines"][:3]),
                 x["installed_by"] or "—", f"day {x['install_start_day']}" if x.get("install_start_day") else "—",
                 "Yes" if x.get("critical") else "", "To be confirmed by the supplier"] for x in c["items"]]
        if rows:
            _table(d, ["Item", "Bill lines", "Installed in", "Installation starts", "Critical", "Lead time"], rows, widths=[2.6, 5.4, 3.4, 2.2, 1.4, 2.4])
            d.add_paragraph("Each order is placed so that delivery precedes the start of the work package that installs it; lead times "
                            "are confirmed with the supplier before the order.")
        else:
            d.add_paragraph("The bill names no long-lead items.")
    elif key == "resources":
        d.add_heading("Key personnel", 1)
        _table(d, ["Name", "Role", "Status"], [[p["name"], p.get("role") or "", (p.get("selected") or "available")] for p in c["people"]] or
               [["—", "", ""]], widths=[5, 7, 5])
        d.add_heading("Equipment", 1)
        _table(d, ["Item", "Units claimed", "Units evidenced", "Status"],
               [[e["name"], e.get("claimed") or "", e.get("evidenced") or 0, e["state"]] for e in c["equipment"]] or [["—", "", "", ""]],
               widths=[6, 3, 3, 5], right=(1, 2))
        if c["to_acquire"]:
            d.add_heading("Additional equipment to be acquired", 1)
            _table(d, ["Item", "Quantity", "Basis"], [[a["name"], a.get("quantity") or "", a.get("basis") or ""] for a in c["to_acquire"]],
                   widths=[6, 2.5, 8.5])
    elif key == "equipment-deployment":
        rows = []
        for x in c["items"]:
            status = ("to be hired (proposed)" if x["proposed_hire"] else "covered by evidenced units" if not x["shortfall"]
                      else f"short by {x['shortfall']:g}: hire to be confirmed")
            rows.append([x["item"], f"{x['peak_units']:g}", str(x["evidenced"] if not x["proposed_hire"] else "—"),
                         f"day {x['first_day']}–{x['last_day']}", "; ".join(f"{p['package']} (d{p['start_day']}–{p['finish_day']})" for p in x["packages"][:6]),
                         status])
        if rows:
            _table(d, ["Equipment", "Peak units", "Units evidenced", "On site", "Work packages", "Status"], rows, widths=[3.6, 1.6, 1.8, 2.4, 5.2, 3.2])
            d.add_paragraph(f"Working days from commencement; programme {c.get('working_days') or '—'} working days. Peak units are the most "
                            "needed at the same time by overlapping work packages.")
        else:
            d.add_paragraph("No equipment is allocated in the programme yet.")
    elif key == "risk-register":
        rows = [[str(i), r["risk"][:200], r["effect"], r["action"][:200], r["severity"].title()] for i, r in enumerate(c["risks"], 1)]
        if rows:
            _table(d, ["No.", "Risk", "Effect", "Mitigation / action", "Rating"], rows, widths=[1, 6, 3.5, 5, 1.5])
        else:
            d.add_paragraph("No open commercial or delivery risk has been established.")
        if review:
            _note(d, "Each risk is one Studio established from the tender, the bill, the commitments, the financial matrix or the programme.")
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def documents(job_id: int, org_id: int, mode: str = "clean") -> list[dict]:
    content = data(job_id, org_id)
    out = []
    for key, c in content.items():
        if key == "procurement" and not c.get("applicable"):
            continue
        out.append(dict(key=key, artifact_key=f"specialist-{key}", title=TITLES[key], mode=mode, docx=docx(key, c, mode),
                        content_hash=hashlib.sha256(json.dumps(c, sort_keys=True, default=str).encode()).hexdigest()))
    return out
