"""Build 6 — the standard company CV, generated from the Company Master.

One person, one source-linked record (the knowledge-graph person entity and the facts pointed at it). The standard CV
and the tender's own personnel forms (PER-1, PER-2) both read that record; nothing here keeps a copy. Update the
person's facts once and every output follows.

Recovered from the legacy Personnel 4.2/4.3 builder (alternative-studio), keeping its rules and not its storage:
  * nothing is invented — a missing qualification, employer or project stays missing and is listed as evidence to add;
  * a director or shareholder is not a technical nominee because a CR12 names them;
  * the CV is a working document until reviewed; it never carries a signature.
"""
from __future__ import annotations

import re

import fitz

from . import kgraph
from .binding import person_projects, same_person_facts
from .db import session_scope
from .models import Company, CompanyFact, Document, ExecutionAsset

ROLE = ("position", "designation", "role", "title", "proposed_position")
QUAL = ("qualification", "qualifications", "academic_qualifications", "professional_qualifications", "education", "degree", "certification",
        "certificate", "certificates", "training", "courses", "course")
PROJ = ("project", "projects", "project_experience", "key_projects", "assignments")
# a "person" whose name is an employer and a role ("Adrian Kenya Ltd BTS Rollout Project Manager") is an employment entry
# read off someone's CV, not a person
ORG = re.compile(r"\b(ltd|limited|plc|llc|inc|group|centre|center|company|services|enterprises?|corporation|authority|ministry|county|"
                 r"consultants?|contractors?|holdings|agency|bank|university|college)\b", re.I)
REG = ("registration", "registration_number", "professional_registration", "registration_body", "registration_authority", "membership",
       "professional_body", "licence", "license")
YEARS = ("years_experience", "years_of_experience", "experience_years", "years")
EMPLOY = ("employment", "employment_history", "employer", "previous_employer", "experience", "work_experience", "years_with_employer")
NAT = ("nationality", "citizenship")
PRIVATE = re.compile(r"(^|_)(id|id_number|national_id|passport|pin|kra|phone|telephone|mobile|email|e_mail|address|date_of_birth|dob|shares?|shareholding|percentage)($|_)", re.I)
CORPORATE = re.compile(r"\b(director|shareholder|secretary|chair(man|person)?)\b", re.I)


def record(s, company_id: int, entity_id: int) -> dict:
    """The person as the Company Master holds them, grouped for a CV, every value with its source page."""
    from .models import Entity
    e = s.get(Entity, int(entity_id))
    if not e or e.company_id != int(company_id) or e.kind != "person":
        raise LookupError("Person not found in this company's records")
    facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None) if f.review_status not in ("quarantined",)]
    mine = kgraph.facts_by_entity(s, company_id, facts).get(e.id) or same_person_facts(facts, e.name)
    docs = {d.id: d for d in s.query(Document).filter_by(owner_type="company", owner_id=company_id)}

    def src(f):
        d = docs.get(f.document_id)
        return f"{d.filename}{f' p.{f.page}' if f.page else ''}" if d else "entered in Studio"

    groups = {k: [] for k in ("role", "qual", "reg", "years", "employ", "nat", "proj", "other")}
    seen = set()
    for f in sorted(mine, key=lambda f: (f.attribute, f.id)):
        v = re.sub(r"\s+", " ", str(f.value or "")).strip()
        if not v or (f.attribute, v.lower()) in seen:
            continue
        seen.add((f.attribute, v.lower()))
        a = f.attribute.lower()
        g = ("role" if a in ROLE else "qual" if a in QUAL else "reg" if a in REG else "years" if a in YEARS else
             "employ" if a in EMPLOY else "nat" if a in NAT else "proj" if a in PROJ else None)
        if g is None:
            if PRIVATE.search(a):
                continue
            g = "other"
        groups[g].append(dict(attribute=a.replace("_", " "), value=v, source=src(f), verified=f.review_status == "verified", fact=f.id))
    # academic qualifications first, then professional certificates and training
    rank = lambda x: 0 if re.search(r"\b(bachelor|b\.?\s?sc|master|m\.?\s?sc|phd|doctor|degree|diploma|higher national)\b", x["value"], re.I) else 1  # noqa: E731
    groups["qual"].sort(key=rank)
    projects, _ = person_projects(facts, e.name)
    # employment entries read from this person's CV pages (see employment_entries)
    jobs = []
    for org_id in [k for k, v in employment_entries(s, company_id).items() if v == e.id]:
        oe = s.get(Entity, org_id)
        fs = kgraph.facts_by_entity(s, company_id, facts).get(org_id) or []
        role = next((f.value for f in fs if f.attribute.lower() in ROLE), "")
        when = next((f.value for f in fs if re.search(r"date|period|year|from|duration", f.attribute, re.I)), "")
        jobs.append(dict(name=oe.name, role=role, when=when, source=src(fs[0]) if fs else "",
                         projects=[" ".join(str(f.value).split()) for f in fs if f.attribute.lower() in PROJ][:12]))
    cv_projects = cv_listed_projects(s, company_id, e, facts, src)
    roles = " ".join(x["value"] for x in groups["role"])
    technical = bool(groups["qual"] or groups["reg"] or projects or jobs or groups["proj"] or cv_projects)
    officer = bool(CORPORATE.search(roles))
    corporate_only = officer and not technical
    # 1.8.1: completeness depends on the role. A director, shareholder or secretary is complete with their office on
    # record; the technical evidence list applies to technical personnel (or an officer also nominated technically).
    missing = []
    if not corporate_only:
        if not groups["qual"]:
            missing.append("Academic and professional qualifications (attach certificates)")
        if not groups["reg"]:
            missing.append("Professional registration, where the role requires it")
        if not groups["employ"] and not jobs:
            missing.append("Employment history")
        if not projects and not groups["proj"] and not cv_projects and not any(j["projects"] for j in jobs):
            missing.append("Project experience naming this person")
    n_proj = len(projects) + len(groups["proj"]) + len(cv_projects) + sum(len(j["projects"]) for j in jobs)
    return dict(entity=e, name=e.name, groups=groups, projects=projects, cv_projects=cv_projects, jobs=jobs, missing=missing,
                corporate_only=corporate_only, officer=officer, technical=technical, n_projects=n_proj,
                kind="Corporate officer" if corporate_only else ("Officer and technical" if officer else "Technical personnel"),
                facts=len(mine), position=(groups["role"][0]["value"] if groups["role"] else ""))


def cv_listed_projects(s, company_id: int, person, facts: list, src) -> list[dict]:
    """Projects listed on this person's own CV pages (never inferred from a company profile): a project fact read from
    a CV document whose nearest earlier person on the same document is this person, within 12 pages."""
    from .models import Entity
    cv_docs = {d.id for d in s.query(Document).filter(Document.owner_type == "company", Document.owner_id == company_id, Document.doc_type == "cv").all()}
    sec = [(d.parent_id, d.page_from, d.page_to or d.page_from) for d in s.query(Document).filter(
        Document.owner_type == "company_section", Document.owner_id == company_id, Document.doc_type == "cv").all()]

    def on_cv(doc_id, page):
        return doc_id in cv_docs or any(p == doc_id and a <= (page or 0) <= b for p, a, b in sec)
    by = kgraph.facts_by_entity(s, company_id, facts)
    people = [x for x in kgraph.entities(s, company_id, "person") if is_person_name(x.name)]
    first = {}
    for p in people:
        for f in by.get(p.id, []):
            if f.document_id and f.page and on_cv(f.document_id, f.page):
                first.setdefault((f.document_id, p.id), set()).add(f.page)
    out = {}
    for f in facts:
        if f.entity_type != "project" or not f.document_id or not f.page or not on_cv(f.document_id, f.page):
            continue
        best = None
        for (d, pid), pages in first.items():
            if d != f.document_id:
                continue
            for pg in pages:
                if pg <= f.page and f.page - pg <= 12 and (best is None or pg > best[0]):
                    best = (pg, pid)
        if best and best[1] == person.id:
            pr = out.setdefault(f.entity_name.strip(), {"Project": f.entity_name.strip(), "source": src(f)})
            key = {"client": "Client", "contract_value": "Value", "completion_year": "Year", "role": "Role", "year": "Year"}.get(f.attribute)
            if key and key not in pr:
                pr[key] = f.value.strip()
    return list(out.values())


def is_person_name(name: str) -> bool:
    words = re.findall(r"[A-Za-z][A-Za-z'.-]+", name or "")
    return len(words) >= 2 and not ORG.search(name or "") and len(words) <= 6


def employment_entries(s, company_id: int) -> dict:
    """{employment-entry entity id: person entity id}. An entry belongs to the person whose own facts sit on the nearest
    earlier page of the same document (a CV runs over a few pages), within 12 pages; otherwise to nobody."""
    from .models import Entity
    ents = kgraph.entities(s, company_id, "person")
    facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None) if f.review_status != "quarantined"]
    by = kgraph.facts_by_entity(s, company_id, facts)
    pages = {e.id: {(f.document_id, f.page) for f in by.get(e.id, []) if f.document_id and f.page} for e in ents}
    people = [e for e in ents if is_person_name(e.name)]
    out = {}
    for e in ents:
        if is_person_name(e.name) or not pages.get(e.id):
            continue
        best = None
        for d, pg in pages[e.id]:
            for p in people:
                for d2, pg2 in pages.get(p.id, ()):
                    if d2 == d and pg2 <= pg and pg - pg2 <= 12 and (best is None or pg2 > best[0]):
                        best = (pg2, p.id)
        if best:
            out[e.id] = best[1]
    return out


def branding(s, company: Company) -> dict:
    b = dict(company.branding or {})
    logo = None
    if b.get("logo_asset"):
        a = s.get(ExecutionAsset, int(b["logo_asset"]))
        if a and a.status == "active" and a.company_id == company.id:
            from .execution import _load
            try:
                logo = _load(a)
            except Exception:  # noqa: BLE001
                logo = None
    return dict(primary=b.get("primary") or "#153D32", accent=b.get("accent") or "#75AB83", logo=logo,
                letterhead=b.get("letterhead") or "", name=company.name)


def _rgb(h):
    h = (h or "#153D32").lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


_FOLD = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2026": "...", "\u00a0": " "})


def fold(v):
    """Base-14 fonts carry Latin-1 only: dashes and curly quotes become their plain forms rather than vanish."""
    return str(v or "").translate(_FOLD)


INK, MUTED, LINE = (.09, .14, .12), (.36, .41, .39), (.86, .89, .87)


class Writer:
    """A4 page flow with a margin, a running header and footer, and text that wraps and breaks across pages."""

    def __init__(self, brand, title, review=True):
        self.doc, self.brand, self.title, self.review = fitz.open(), brand, title, review
        self.new()

    def new(self):
        self.page = self.doc.new_page(width=595, height=842)
        p, b = self.page, self.brand
        p.draw_rect(fitz.Rect(0, 0, 595, 6), color=None, fill=_rgb(b["primary"]))
        if b["logo"]:
            try:
                p.insert_image(fitz.Rect(48, 22, 160, 52), stream=b["logo"], keep_proportion=True)
            except Exception:  # noqa: BLE001
                pass
        p.insert_textbox(fitz.Rect(300, 26, 547, 52), fold(b["name"]).upper(), fontsize=8, fontname="hebo", color=MUTED, align=2)
        p.draw_line((48, 60), (547, 60), color=LINE, width=.8)
        n = len(self.doc)
        p.insert_text((48, 818), fold(f"{self.title} · generated from the Company Master · internal review copy with sources" if self.review else self.title), fontsize=7, color=MUTED)
        p.insert_text((520, 818), f"{n}", fontsize=7, color=MUTED)
        self.y = 82

    def need(self, h):
        if self.y + h > 790:
            self.new()

    def text(self, value, size=10, bold=False, color=INK, x=48, w=499, gap=4):
        font = "hebo" if bold else "helv"
        value = fold(value)
        lines = []
        for para in str(value).split("\n"):
            cur = ""
            for word in para.split():
                nxt = (cur + " " + word).strip()
                if fitz.get_text_length(nxt, fontname=font, fontsize=size) > w and cur:
                    lines.append(cur)
                    cur = word
                else:
                    cur = nxt
            lines.append(cur)
        for ln in lines:
            self.need(size + 4)
            self.page.insert_text((x, self.y + size), ln, fontsize=size, fontname=font, color=color)
            self.y += size + 4
        self.y += gap

    def heading(self, label):
        self.need(40)
        self.y += 8
        self.page.insert_text((48, self.y + 10), label.upper(), fontsize=9, fontname="hebo", color=_rgb(self.brand["primary"]))
        self.page.draw_line((48, self.y + 15), (547, self.y + 15), color=_rgb(self.brand["accent"]), width=1.2)
        self.y += 24

    def item(self, value, note=""):
        self.need(30)
        self.page.draw_circle((53, self.y + 6), 1.8, color=None, fill=_rgb(self.brand["accent"]))
        self.text(value, 10, x=62, w=485, gap=0)
        if note and self.review:
            self.text(note, 7.5, color=MUTED, x=62, w=485, gap=2)
        self.y += 3

    def bytes(self):
        out = self.doc.tobytes(garbage=3, deflate=True)
        self.doc.close()
        return out


def render(company_id: int, entity_id: int, org: int, review: bool = False) -> tuple[bytes, str]:
    """The standard CV. Default: the professional CV a tender receives (no source notes, no internal review notes).
    review=True: the internal review copy — every line with its source, the evidence still to add."""
    with session_scope() as s:
        c = s.get(Company, int(company_id))
        if not c or c.org_id != org:
            raise LookupError("Company not found")
        r = record(s, company_id, entity_id)
        b = branding(s, c)
    w = Writer(b, f"Curriculum vitae — {r['name']}", review=review)
    p = w.page
    p.insert_text((48, 110), fold(r["name"]), fontsize=24, fontname="hebo", color=INK)
    w.y = 120
    if r["position"]:
        w.text(r["position"], 12, color=_rgb(b["primary"]))
    keyline = []
    if r["groups"]["years"]:
        keyline.append(f"{r['groups']['years'][0]['value']} years' experience" if re.fullmatch(r"\d+(\.\d+)?", r["groups"]["years"][0]["value"]) else r["groups"]["years"][0]["value"])
    if r["groups"]["nat"]:
        keyline.append(r["groups"]["nat"][0]["value"])
    if r["groups"]["reg"] and r["groups"]["reg"][0]["value"].lower() != (r["position"] or "").lower():
        keyline.append(r["groups"]["reg"][0]["value"])
    if keyline:
        w.text("  ·  ".join(keyline), 9.5, color=MUTED)
    if r["corporate_only"] and review:
        w.need(46)
        box = fitz.Rect(48, w.y, 547, w.y + 38)
        w.page.draw_rect(box, color=(.85, .6, .04), fill=(1, .95, .82), width=.8)
        w.page.insert_textbox(box + (8, 6, -8, -4), "Corporate officer on record (director, shareholder or secretary). Not a technical nominee "
                              "unless qualifications and experience are evidenced.", fontsize=8.5, color=(.48, .31, 0))
        w.y += 46
    for key, label in (("qual", "Qualifications"), ("reg", "Professional registration")):
        if r["groups"][key]:
            w.heading(label)
            for x in r["groups"][key]:
                w.item(x["value"] if key != "employ" or x["attribute"] in ("employment", "employment history", "experience", "work experience")
                       else f"{x['attribute'].capitalize()}: {x['value']}", f"Source: {x['source']}" + (" · verified" if x["verified"] else ""))
    if r["groups"]["employ"] or r["jobs"]:
        w.heading("Employment history")
        for x in r["groups"]["employ"]:
            w.item(x["value"] if x["attribute"] in ("employment", "employment history", "experience", "work experience")
                   else f"{x['attribute'].capitalize()}: {x['value']}", f"Source: {x['source']}" + (" · verified" if x["verified"] else ""))
        for j in r["jobs"]:
            w.need(40)
            w.text(j["name"], 10.5, bold=True, gap=1)
            meta = " · ".join(x for x in (j["role"], j["when"]) if x)
            if meta:
                w.text(meta, 9, color=_rgb(b["primary"]), gap=1)
            for pr in j["projects"]:
                w.item(pr)
            if j["source"] and review:
                w.text(f"Source: {j['source']}", 7.5, color=MUTED, x=62, w=485, gap=6)
    if r["groups"]["proj"]:
        w.heading("Projects")
        for x in r["groups"]["proj"]:
            w.item(x["value"], f"Source: {x['source']}")
    if r["projects"]:
        w.heading("Project experience")
        for pr in r["projects"]:
            w.need(48)
            w.text(pr["Project"], 10.5, bold=True, gap=1)
            meta = " · ".join(x for x in (pr.get("Role"), pr.get("Duration of involvement")) if x)
            if meta:
                w.text(meta, 9, color=_rgb(b["primary"]), gap=1)
            if pr.get("Relevant experience"):
                w.text(pr["Relevant experience"], 9, color=MUTED, gap=6)
    if r["cv_projects"]:
        w.heading("Projects")
        for pr in r["cv_projects"]:
            meta = " · ".join(x for x in (pr.get("Client"), pr.get("Role"), pr.get("Year"), pr.get("Value")) if x)
            w.item(pr["Project"] + (f" — {meta}" if meta else ""), f"Source: {pr['source']}")
    if r["groups"]["other"] and review:
        w.heading("Other recorded details")
        for x in r["groups"]["other"][:20]:
            w.item(f"{x['attribute'].capitalize()}: {x['value']}", f"Source: {x['source']}")
    if r["missing"] and review:
        w.heading("Evidence to add before this CV is relied on")
        for m in r["missing"]:
            w.item(m)
    slug = re.sub(r"[^a-z0-9]+", "-", r["name"].lower()).strip("-")
    return w.bytes(), f"cv-{slug}.pdf"


def people(s, company_id: int) -> list[dict]:
    """The company's people (employment entries read off CVs are folded into their person), with possible duplicates
    named so the customer can confirm them once in the Company Master."""
    from .binding import _name_tokens
    from .company_master import _edit1
    out = []
    ents = [e for e in kgraph.entities(s, company_id, "person") if is_person_name(e.name)]
    maybe = {}
    for i, a in enumerate(ents):
        for b in ents[i + 1:]:
            ta, tb = _name_tokens(a.name), _name_tokens(b.name)
            shared, rest = ta & tb, (ta | tb) - (ta & tb)
            if (ta and ta == tb) or (len(shared) >= 2 and (not rest or (len(rest) == 2 and _edit1(*sorted(rest))))) or \
                    (len(shared) >= 1 and len(rest) == 2 and _edit1(*sorted(rest)) and len(ta) == len(tb)):
                maybe.setdefault(a.id, []).append(b.name)
                maybe.setdefault(b.id, []).append(a.name)
    for e in ents:
        try:
            r = record(s, company_id, e.id)
        except LookupError:
            continue
        out.append(dict(id=e.id, name=e.name, position=r["position"], facts=r["facts"], missing=r["missing"], kind=r["kind"],
                        corporate_only=r["corporate_only"], officer=r["officer"], technical=r["technical"], projects=r["n_projects"],
                        possibly_same=maybe.get(e.id, [])))
    return out


def render_docx(company_id: int, entity_id: int, org: int, review: bool = False) -> tuple[bytes, str]:
    """The same standard CV as an editable Word document (same record, same sections, same rules)."""
    import io as _io

    from docx import Document as Docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor
    with session_scope() as s:
        c = s.get(Company, int(company_id))
        if not c or c.org_id != org:
            raise LookupError("Company not found")
        r = record(s, company_id, entity_id)
        b = branding(s, c)
        company_name = c.name
    primary = RGBColor.from_string(b["primary"].lstrip("#").upper()) if re.fullmatch(r"#[0-9A-Fa-f]{6}", b.get("primary") or "") else RGBColor(0x15, 0x3D, 0x32)
    d = Docx()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Cm(2.2))
    sec.top_margin, sec.bottom_margin = Cm(2), Cm(2)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Arial", Pt(10.5)
    st.paragraph_format.space_after = Pt(3)
    hp = sec.header.paragraphs[0]
    hp.text = f"{company_name} · Curriculum vitae"
    hp.runs[0].font.size, hp.runs[0].font.color.rgb = Pt(8.5), RGBColor(0x5B, 0x67, 0x62)
    fp = sec.footer.paragraphs[0]
    fp.text = "Prepared from the company's records in AutoBonds Studio. Review before use; this CV carries no signature."
    fp.runs[0].font.size, fp.runs[0].font.color.rgb = Pt(7.5), RGBColor(0x5B, 0x67, 0x62)

    def para(text, size=10.5, bold=False, color=None, after=3, italic=False):
        p = d.add_paragraph()
        run = p.add_run(fold(text))
        run.font.size, run.bold, run.italic = Pt(size), bold, italic
        if color is not None:
            run.font.color.rgb = color
        p.paragraph_format.space_after = Pt(after)
        return p

    def heading(text):
        p = para(text.upper(), 9.5, True, primary, 4)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.keep_with_next = True
        pPr = p._p.get_or_add_pPr()
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        bdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", b["primary"].lstrip("#") if b.get("primary") else "153D32")):
            bottom.set(qn(k), v)
        bdr.append(bottom)
        pPr.append(bdr)

    def item(text, src=None):
        p = d.add_paragraph(style="List Bullet")
        run = p.add_run(fold(text))
        run.font.size = Pt(10.5)
        if src and review:
            s2 = p.add_run("  " + fold(src))
            s2.font.size, s2.font.color.rgb = Pt(8), RGBColor(0x5B, 0x67, 0x62)
        p.paragraph_format.space_after = Pt(2)

    para(r["name"], 22, True, RGBColor(0x0F, 0x1F, 0x1A), 2)
    if r["position"]:
        para(r["position"], 12, False, primary, 2)
    if r["corporate_only"] and review:
        para("Corporate officer on record (director, shareholder or secretary). Not a technical nominee unless qualifications and experience are evidenced.",
             9, False, RGBColor(0x7A, 0x50, 0x00), 6, italic=True)
    for key, label in (("qual", "Qualifications"), ("reg", "Professional registration")):
        if r["groups"][key]:
            heading(label)
            for x in r["groups"][key]:
                item(x["value"], f"Source: {x['source']}")
    if r["groups"]["employ"] or r["jobs"]:
        heading("Employment history")
        for x in r["groups"]["employ"]:
            item(x["value"], f"Source: {x['source']}")
        for j in r["jobs"]:
            para(j["name"], 10.5, True, None, 1)
            meta = " · ".join(x for x in (j["role"], j["when"]) if x)
            if meta:
                para(meta, 9.5, False, primary, 1)
            for pr in j["projects"]:
                item(pr)
    if r["groups"]["proj"] or r["projects"]:
        heading("Project experience")
        for x in r["groups"]["proj"]:
            item(x["value"], f"Source: {x['source']}")
        for pr in r["projects"]:
            para(pr["Project"], 10.5, True, None, 1)
            meta = " · ".join(x for x in (pr.get("Role"), pr.get("Duration of involvement")) if x)
            if meta:
                para(meta, 9.5, False, primary, 1)
            if pr.get("Relevant experience"):
                para(pr["Relevant experience"], 9.5, False, RGBColor(0x3F, 0x4B, 0x45), 4)
    if r["cv_projects"]:
        heading("Projects")
        for pr in r["cv_projects"]:
            meta = " · ".join(x for x in (pr.get("Client"), pr.get("Role"), pr.get("Year"), pr.get("Value")) if x)
            item(pr["Project"] + (f" — {meta}" if meta else ""), f"Source: {pr['source']}")
    if r["groups"]["other"] and review:
        heading("Other recorded details")
        for x in r["groups"]["other"][:20]:
            item(f"{x['attribute'].capitalize()}: {x['value']}", f"Source: {x['source']}")
    if r["missing"] and review:
        heading("Evidence to add before this CV is relied on")
        for m in r["missing"]:
            item(m)
    buf = _io.BytesIO()
    d.save(buf)
    slug = re.sub(r"[^a-z0-9]+", "-", r["name"].lower()).strip("-")
    return buf.getvalue(), f"cv-{slug}.docx"
