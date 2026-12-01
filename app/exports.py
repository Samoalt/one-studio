"""Form Renderer (2.2): clean customer documents and review documents, plus the field coverage register.

clean  — what the bidder prints and signs: no internal codes, markers or reasons; blanks are blank lines;
         wide tables in landscape sections; very wide repeating tables as one record sheet per row;
         company letterhead where the form requires it.
review — the same layout with every unresolved item highlighted and explained.
"""
import io
import re

from docx import Document as Docx
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .db import session_scope
from .models import Answer, Company, CompanyFact, Field, Form, Job, Tender
from .preparation import readiness, scorecard, snapshot_facts
from .version import BUILD as VERSION

BLANK = "______________________________"
OK_STATUSES = ("populated", "approved", "proposed")
DOTS = "……………………………"
REVIEW_LABEL = {
    "missing_evidence": "MISSING", "conflicting_evidence": "CONFLICT", "awaiting_decision": "AWAITING YOUR DECISION",
    "out_of_scope": "NOT PREPARED", "failed_validation": "REJECTED BY EXAMINER", "error": "ERROR", "pending": "PENDING",
}
OFFICIAL_CODE = re.compile(r"^(ELI|FIN|EXP|PER|EQU|CON|SD|TS|FORM)[\s\-]?[\dA-Z.()\-]*$", re.I)
GREY, AMBER, INK = RGBColor(0x5D, 0x6B, 0x67), RGBColor(0xB4, 0x53, 0x09), RGBColor(0x14, 0x21, 0x1E)


def _repeat_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    tr_pr.append(el)


def _keep_together(table):
    """Keep a record on one page where practical: every row stays with the next (2.5)."""
    rows = table.rows
    for i, row in enumerate(rows):
        for cell in row.cells:
            for par in cell.paragraphs:
                par.paragraph_format.keep_together = True
                if i < len(rows) - 1:
                    par.paragraph_format.keep_with_next = True


def _no_split(row):
    tr_pr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:cantSplit")
    el.set(qn("w:val"), "true")
    tr_pr.append(el)


def _shade(cell, hex_fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def _set_widths(table, widths_cm):
    table.autofit = False
    for row in table.rows:
        for i, w in enumerate(widths_cm):
            if i < len(row.cells):
                row.cells[i].width = Cm(w)


def _col_widths(columns, rows, usable_cm):
    weights = []
    for i, c in enumerate(columns):
        lens = [len(str(c))] + [len(str(r[i] if isinstance(r, (list, tuple)) else r.get(c, ""))) for r in rows[:20] if r is not None]
        weights.append(min(max(sum(lens) / len(lens), 6), 60))
    total = sum(weights) or 1
    return [max(usable_cm * w / total, 1.6) for w in weights]


class Renderer:
    def __init__(self, mode: str):
        self.mode = mode
        self.doc = Docx()
        st = self.doc.styles["Normal"]
        st.font.name, st.font.size = "Arial", Pt(10)
        st.paragraph_format.space_after = Pt(3)
        sec = self.doc.sections[0]
        sec.left_margin = sec.right_margin = Cm(2)
        sec.top_margin = sec.bottom_margin = Cm(1.8)
        self.first = True
        self.landscape = False
        self.last_par = None

    # -- page geometry
    def usable_cm(self):
        sec = self.doc.sections[-1]
        return (sec.page_width - sec.left_margin - sec.right_margin) / 360000

    def new_form_page(self, landscape: bool):
        if self.first:
            self.first = False
            if landscape:
                self._orient(self.doc.sections[0], True)
            return
        sec = self.doc.add_section(WD_SECTION.NEW_PAGE)
        self._orient(sec, landscape)

    def _orient(self, sec, landscape):
        w, h = sec.page_width, sec.page_height
        if landscape and w < h or not landscape and w > h:
            sec.page_width, sec.page_height = h, w
        sec.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
        sec.left_margin = sec.right_margin = Cm(2 if not landscape else 1.6)

    # -- answers
    def answer(self, p, a: Answer | None, size=None):
        ok = a is not None and a.status in OK_STATUSES and a.value not in (None, "")
        if a is not None and a.status == "reserved_for_signature":
            r = p.add_run(BLANK)
            if self.mode == "review":
                p.add_run("  (authorised signatory)").font.color.rgb = GREY
            return
        if a is not None and a.status == "not_applicable":
            r = p.add_run("N/A")
            r.font.color.rgb = GREY
            if self.mode == "review" and a.reason:
                p.add_run(f"  ({a.reason[:90]})").font.color.rgb = GREY
            return
        if ok:
            v = a.value if isinstance(a.value, str) else ""
            r = p.add_run("☒" if v == "Selected" else v)
            if size:
                r.font.size = size
            if self.mode == "review" and a.status == "proposed":
                note = p.add_run("  [PROPOSED — confirm]")
                note.font.color.rgb, note.italic, note.font.size = AMBER, True, Pt(8)
            return
        r = p.add_run(BLANK)
        if self.mode == "review" and a is not None:
            lab = REVIEW_LABEL.get(a.status, a.status.upper())
            note = p.add_run(f"  [{lab}{': ' + a.reason[:140] if a.reason else ''}]")
            note.font.color.rgb, note.italic = AMBER, True
            note.font.size = Pt(8)

    # -- blocks
    def letterhead(self, lh: dict):
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(lh.get("name", ""))
        r.bold, r.font.size = True, Pt(14)
        lines = [x for x in (lh.get("address"), " · ".join(x for x in (lh.get("telephone"), lh.get("email")) if x)) if x]
        if lines:
            q = self.doc.add_paragraph("\n".join(lines))
            q.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in q.runs:
                run.font.size = Pt(9)
        border = self.doc.add_paragraph()
        pPr = border._p.get_or_add_pPr()
        bdr = OxmlElement("w:pBdr")
        b = OxmlElement("w:bottom")
        for k, v in (("w:val", "single"), ("w:sz", "8"), ("w:space", "1"), ("w:color", "17483F")):
            b.set(qn(k), v)
        bdr.append(b)
        pPr.append(bdr)

    def heading(self, form: Form):
        title = form.title.strip()
        from .external_text import form_code
        code = form_code(form.code) or ""
        text = f"{code} — {title}" if code and OFFICIAL_CODE.match(code) and code.lower() not in title.lower() else title
        h = self.doc.add_heading(text, level=1)
        for r in h.runs:
            r.font.color.rgb = INK
            r.font.size = Pt(13)
        if self.mode == "review":
            self.doc.add_paragraph(f"Tender document pages {form.page_start}–{form.page_end}").runs[0].italic = True

    def table(self, cols, header=True):
        t = self.doc.add_table(rows=1 if header else 0, cols=len(cols))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        if header:
            for i, c in enumerate(cols):
                cell = t.rows[0].cells[i]
                cell.text = str(c)
                _shade(cell, "E6EEEB")
                for r in cell.paragraphs[0].runs:
                    r.bold, r.font.size = True, Pt(8.5 if len(cols) >= 6 else 9.5)
            _repeat_header(t.rows[0])
        return t

    def render_form(self, form: Form, fields_by_key: dict, answers: dict, letterhead: dict | None):
        blocks = form.blocks or []
        max_cols = max([len(b.get("columns") or []) for b in blocks if b["type"] == "table"] or [0])
        self.new_form_page(landscape=6 <= max_cols < 10)
        if letterhead and any("letterhead" in (b.get("text") or "").lower() for b in blocks if b["type"] == "text"):
            self.letterhead(letterhead)
        self.heading(form)
        ans = lambda fk: answers.get(fields_by_key[fk].id) if fk in fields_by_key else None  # noqa: E731
        small = Pt(8.5) if max_cols >= 6 else None
        since = next((answers.get(f.id) for k, f in fields_by_key.items() if k.endswith("/since_year")), None)
        since_v = since.value if since is not None and since.status in OK_STATUSES and isinstance(since.value, str) else None
        fill = (lambda t: t.replace("[insert year]", since_v)) if since_v else (lambda t: t)  # noqa: E731
        norm = lambda x: re.sub(r"[^a-z0-9]+", "", (x or "").lower())  # noqa: E731
        answered = {norm(b.get("label")) for b in blocks if b["type"] == "field" and b.get("label")}
        for b in blocks:
            if b["type"] == "text":
                t = re.sub(r"=+\s*DOCUMENT \d+ PAGE \d+\s*=+", "", b.get("text", "")).strip()
                # 2.0: a printed blank ('Architect: ______') that the form also carries as a field is shown once, filled
                t = "\n".join(ln for ln in t.split("\n")
                              if not ((m := re.match(r"^\s*(.+?)\s*:?\s*_{3,}\s*$", ln)) and norm(m.group(1)) in answered)).strip()
                tl, title = t.lower().strip(" .:"), form.title.lower().strip(" .:")
                if re.match(r"^section\s+[ivxl\d]+\b", tl) and len(tl) < 60:
                    continue  # running section header of the tender document
                if title and title in tl and len(tl) <= len(title) + 30:
                    continue  # the form's own title line, already the heading
                if t and tl not in (title, form.code.lower()):
                    self.doc.add_paragraph(t)
            elif b["type"] == "inline":
                self.inline(b, ans)
            elif b["type"] == "choice":
                a = ans(b.get("field_key"))
                chosen = a.value if a is not None and a.status in OK_STATUSES else None
                opts = b.get("options") or []
                if b.get("hidden") or len(opts) == 1:
                    # A single statement or a declaration gate: the form's wording is printed as it stands; the gate
                    # records the customer's explicit confirmation and is flagged in review until it is given.
                    if len(opts) == 1 and not b.get("hidden"):
                        self.doc.add_paragraph(((b.get("label") + ": ") if b.get("label") else "") + fill(opts[0]["text"]))
                    if self.mode == "review" and chosen is None and a is not None:
                        note = self.doc.add_paragraph().add_run(
                            f"[{REVIEW_LABEL.get(a.status, a.status.upper())}: {b.get('label') or ''} — {a.reason or ''}]")
                        note.font.color.rgb, note.italic, note.font.size = AMBER, True, Pt(8)
                    continue
                if b.get("label"):
                    self.doc.add_paragraph().add_run(b["label"]).bold = True
                for o in b.get("options") or []:
                    p = self.doc.add_paragraph()
                    p.paragraph_format.left_indent = Cm(0.6)
                    p.add_run(("☒ " if chosen == o["value"] else "☐ ") + fill(o["text"]))
                if self.mode == "review" and chosen is None and a is not None:
                    note = self.doc.add_paragraph().add_run(f"[{REVIEW_LABEL.get(a.status, a.status.upper())}: {a.reason or ''}]")
                    note.font.color.rgb, note.italic, note.font.size = AMBER, True, Pt(8)
            elif b["type"] == "field":
                a = ans(b.get("field_key"))
                if str(b.get("field_key", "")).endswith("/since_year") and self.mode == "clean":
                    continue  # written into the statements instead ('since 1st January 2021')
                p = self.doc.add_paragraph()
                if a is not None and a.status == "reserved_for_signature" and self.last_par is not None:
                    self.last_par.paragraph_format.keep_with_next = True  # a signature block stays together
                self.last_par = p
                p.paragraph_format.keep_together = True
                lab = (b.get("label") or "").strip().rstrip(":")
                p.add_run(lab + ": ").bold = True
                self.answer(p, a)
            elif b["type"] == "table":
                cols = b.get("columns") or ["Details"]
                if b.get("caption"):
                    self.doc.add_paragraph().add_run(b["caption"]).bold = True
                if b.get("repeating"):
                    a = ans(b.get("field_key"))
                    rows = a.value if a and isinstance(a.value, list) and a.status in OK_STATUSES else []
                    if self.mode == "review" and a is not None and a.status == "proposed":
                        note = self.doc.add_paragraph().add_run(f"[PROPOSED — confirm: {(a.derivation or '')[:300]}]")
                        note.font.color.rgb, note.italic, note.font.size = AMBER, True, Pt(8)
                    if len(cols) >= 10 or b.get("sheets"):
                        if rows and all(set(r_) == {"_none"} for r_ in rows):
                            self.doc.add_paragraph("None declared")
                            continue
                        self.record_sheets(cols, rows or [{}])  # one readable record per row (blank template if none)
                        continue
                    t = self.table(cols)
                    if rows and all(set(r_) == {"_none"} for r_ in rows):
                        cells = t.add_row().cells
                        cells[0].merge(cells[-1]).text = "None declared"
                        rows = []
                        continue
                    for r_ in rows:
                        cells = t.add_row().cells
                        _no_split(t.rows[-1])
                        for i, c in enumerate(cols):
                            cells[i].text = str(r_.get(c, "") or "")
                            for run in cells[i].paragraphs[0].runs:
                                run.font.size = small or Pt(9.5)
                    if not rows:
                        for _ in range(3 if self.mode == "clean" else 1):
                            cells = t.add_row().cells
                        if self.mode == "review":
                            self.answer(t.rows[-1].cells[0].paragraphs[0], a)
                    _set_widths(t, _col_widths(cols, [list(r_.values()) for r_ in rows], self.usable_cm()))
                elif len(cols) >= 10:  # very wide fixed table: one record sheet per row, answers in place
                    for r_i, row in enumerate(b.get("rows") or []):
                        self.doc.add_paragraph().add_run(f"Record {r_i + 1}").bold = True
                        t = self.table(["Item", "Details"], header=False)
                        for c_i, c in enumerate(cols):
                            cells = t.add_row().cells
                            _no_split(t.rows[-1])
                            cells[0].text = str(c)
                            _shade(cells[0], "F3F6F5")
                            fk = (b.get("cells") or {}).get(f"{r_i}:{c_i}")
                            if fk:
                                self.answer(cells[1].paragraphs[0], ans(fk))
                            else:
                                cells[1].text = str((row[c_i] if c_i < len(row) else "") or "")
                        _set_widths(t, [self.usable_cm() * 0.35, self.usable_cm() * 0.65])
                else:
                    t = self.table(cols)
                    raw_rows = b.get("rows") or []
                    for r_i, row in enumerate(raw_rows):
                        cells = t.add_row().cells
                        _no_split(t.rows[-1])
                        for c_i in range(len(cols)):
                            fk = (b.get("cells") or {}).get(f"{r_i}:{c_i}")
                            par = cells[c_i].paragraphs[0]
                            if fk:
                                self.answer(par, ans(fk), size=small)
                            else:
                                run = par.add_run(str((row[c_i] if c_i < len(row) else "") or ""))
                                run.font.size = small or Pt(9.5)
                    _set_widths(t, _col_widths(cols, raw_rows, self.usable_cm()))

    def inline(self, b, ans):
        """A sentence of the form with each blank filled in place (dotted line when unanswered)."""
        p = self.doc.add_paragraph()
        notes = []
        for part in re.split(r"(\{[a-z0-9_]+\})", b.get("text") or ""):
            m = re.fullmatch(r"\{([a-z0-9_]+)\}", part)
            if not m:
                p.add_run(part)
                continue
            a = ans((b.get("slots") or {}).get(m.group(1)))
            if a is not None and a.status in OK_STATUSES and isinstance(a.value, str) and a.value:
                v = a.value
                before = "".join(r.text for r in p.runs)[-14:].lower()
                if re.search(r"box\s*$", before):  # 'Post Office Box' already printed: no 'P.O. Box P.O. Box'
                    v = re.sub(r"^\s*(p\.?\s*o\.?\s*box|post office box)\s*", "", v, flags=re.I) or v
                r = p.add_run(v)
                r.bold = True
                if self.mode == "review" and a.status == "proposed":
                    notes.append(f"{a.value}: proposed — confirm")
            else:
                p.add_run(DOTS)
                if self.mode == "review" and a is not None and a.status not in ("reserved_for_signature", "not_applicable"):
                    notes.append(f"{REVIEW_LABEL.get(a.status, a.status.upper())}: {(a.reason or m.group(1))[:110]}")
        if notes:
            q = self.doc.add_paragraph().add_run("[" + " | ".join(notes) + "]")
            q.font.color.rgb, q.italic, q.font.size = AMBER, True, Pt(8)

    def record_sheets(self, cols, rows):
        for i, r_ in enumerate(rows):
            head = self.doc.add_paragraph()
            head.paragraph_format.keep_with_next = True
            head.add_run(f"Record {i + 1}").bold = True
            t = self.table(["Item", "Details"], header=False)
            for c in cols:
                cells = t.add_row().cells
                _no_split(t.rows[-1])
                cells[0].text = str(c)
                _shade(cells[0], "F3F6F5")
                cells[1].text = str(r_.get(c, "") or "")
            _set_widths(t, [self.usable_cm() * 0.35, self.usable_cm() * 0.65])
            _keep_together(t)

    def render_field_list(self, form, fields, answers):
        self.new_form_page(False)
        self.heading(form)
        for f in fields:
            p = self.doc.add_paragraph()
            p.add_run(f.label.rstrip(":") + ": ").bold = True
            self.answer(p, answers.get(f.id))

    def bytes(self):
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def _letterhead(s, job) -> dict:
    facts = [f for f in snapshot_facts(s, job) if f.entity_type == "company"]
    get = lambda *attrs: next((f.value for a in attrs for f in facts if f.attribute == a and f.value), None)  # noqa: E731
    return {"name": get("legal_name") or s.get(Company, job.company_id).name,
            "address": get("physical_address", "postal_address", "address"),
            "telephone": get("telephone", "phone"), "email": get("email")}


def forms_docx(job_id: int, mode: str = "clean", form_id: int | None = None) -> bytes:
    with session_scope() as s:
        job = s.get(Job, job_id)
        tender = s.get(Tender, job.tender_id)
        from .preparation import job_forms
        forms = job_forms(s, job).order_by(Form.document_id, Form.page_start, Form.id).all()
        if form_id:
            forms = [f for f in forms if f.id == form_id]
        answers = {a.field_id: a for a in s.query(Answer).filter_by(job_id=job_id).all()}
        lh = _letterhead(s, job)
        R = Renderer(mode)
        rd = readiness(job_id)
        draft = not rd["eligible"]
        if mode == "review":
            R.doc.add_heading(tender.title, level=0)
            p = R.doc.add_paragraph()
            msg = (f"REVIEW COPY — {lh['name']} — tender {tender.reference or ''}. Highlighted items need action. "
                   + (f"This is a DRAFT: {len(rd['blockers'])} blocking item(s) remain, so neither copy is ready for submission."
                      if draft else "All submission gates pass: the clean copy can be signed and submitted."))
            r = p.add_run(msg)
            r.bold, r.font.color.rgb = True, AMBER
            R.first = False
        for form in forms:
            fields = list(form.fields)
            if fields and all(answers.get(f.id) is not None and answers[f.id].status in ("not_applicable", "out_of_scope") for f in fields):
                continue
            if form.blocks:
                R.render_form(form, {f.field_key: f for f in fields}, answers, lh)
            elif fields:
                R.render_field_list(form, fields, answers)
        if draft:  # a draft is never mistaken for a submission copy (2.6)
            for sec in R.doc.sections:
                hp = sec.header.paragraphs[0] if sec.header.paragraphs else sec.header.add_paragraph()
                hp.text = f"DRAFT — not for submission ({len(rd['blockers'])} item(s) outstanding)"
                hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in hp.runs:
                    run.font.size, run.font.color.rgb = Pt(8), GREY
        return R.bytes()


def register_xlsx(job_id: int) -> bytes:
    rd = readiness(job_id)
    with session_scope() as s:
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id).order_by(Form.page_start, Form.id, Field.order, Field.id).all())
        wb = Workbook()
        ws = wb.active
        ws.title = "Field coverage register"
        from .inspector import diagnose, history_line, provenance
        from .integrity import validation_line

        facts = snapshot_facts(s, s.get(Job, job_id))
        head = ["Form", "Field ID", "Label", "Page", "Cell", "Type", "Answer source", "Decision key", "Status", "Answer",
                "Sources", "Derivation", "Reason", "Reviewer", "Revision", "Origin (Knowledge Inspector)", "Resolution history",
                "Answer provenance", "Validation (2.6)",
                "Verdict (correct / incorrect)"]
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="17483F")
        for a, f, fm in rows:
            val = a.value if isinstance(a.value, str) else ("; ".join(" / ".join(f"{k}: {v}" for k, v in r.items()) for r in a.value) if isinstance(a.value, list) else "")
            ws.append([fm.code, f.field_key, f.label, f.page, f.cell or "", f.field_type, f.source_class, f.decision_key or "",
                       a.status, val, ", ".join(a.source_refs or []), a.derivation or "", a.reason or "", a.reviewer or "", a.revision,
                       diagnose(a, f, facts)["label"], history_line(a), provenance(a) or "", validation_line(a), a.verdict or ""])
        widths = [12, 26, 50, 6, 7, 10, 14, 24, 20, 50, 26, 28, 40, 12, 8, 30, 60, 26, 40, 16]
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
        s2 = wb.create_sheet("Readiness")
        s2.append(["Preparation completeness (%)", rd["completeness"]])
        s2.append(["Prepared fields", rd["prepared"]])
        s2.append(["In-scope fields", rd["in_scope"]])
        s2.append(["Eligible to submit", "Yes" if rd["eligible"] else "No"])
        s2.append(["Questions asked", rd["questions"]])
        s2.append(["Answers rejected by the Examiner", rd["counts"].get("failed_validation", 0)])
        acc = rd.get("accuracy") or {}
        if acc.get("reviewed"):
            s2.append(["Reviewer-validated accuracy (%)", acc["accuracy"]])
        s2.append(["Decision fields", rd["decision_fields"]])
        s2.append(["Proposed by Studio, awaiting confirmation", rd.get("proposed", 0)])
        s2.append(["Build", f"ONE STUDIO {VERSION}"])
        s2.append([])
        s2.append(["Blocking items"])
        for b in rd["blockers"]:
            s2.append([b])
        s2.column_dimensions["A"].width = 100
        s3 = wb.create_sheet("Scorecard")
        s3.append(["Metric", "Target", "This job", "Status", "Detail"])
        for c in s3[1]:
            c.font = Font(bold=True)
        for m in scorecard(job_id):
            s3.append([m["metric"], m["target"], m["value"], "" if m["ok"] is None else ("✓" if m["ok"] else "✗"), m.get("detail", "")])
        for col, w in zip("ABCDE", (52, 16, 14, 8, 60)):
            s3.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
