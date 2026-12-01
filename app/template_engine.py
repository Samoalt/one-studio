"""Template locator (2.3): apply validated templates to an analysed tender, by content, not discovery order.

For each template the locator finds the page whose top carries the form's heading and whose body carries its
content anchors (searching the Tendering Forms section first). The template then replaces whatever discovery
produced there: overlapping AI forms are superseded, and forms that carried the template's code at the wrong pages
are marked mislabelled. The tender's own wording is compared with the template and any difference is recorded as
a variation for engineering review (Gate 1). Idempotent: a template already applied is never re-applied.
"""
import re

from .db import session_scope
from .extraction import _store_transcription
from .form_templates import TEMPLATES, VERSION, compile_template
from .models import Document, Field, Form, Tender

REFERENCE_SECTIONS = {"front_matter", "instructions", "data_sheet", "qualification"}
NOT_ANCHORS = {"FORM OF TENDER": [r"securing declaration"], "CBQ": [], "ELI-1.1": [r"ELI\s*[-–]?\s*1\.2"],
               "FIN-3.3": [r"\A\s*[^\n]{0,40}FIN\s*[-–]?\s*3\.4", r"\A\s*[^\n]{0,60}Current Contract Commitments"],  # a page headed by FIN-3.4
               "CODE OF ETHICS": [r"FORM OF TENDER"]}


def _spaced(rx: str) -> str:
    """An anchor tolerant of tenders printed with lost or broken spaces ("KeyPersonnel", "Key\nPersonnel")."""
    return re.sub(r"(?<!\\) ", r"\\s*", rx).replace(r"\s+", r"\s*")


def _norm_code(c: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (c or "").lower())


def _tokens(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (t or "").lower())}


def _section_of(runs, d, p):
    for r in runs or []:
        if r["document_id"] == d and r["page_start"] <= p <= r["page_end"]:
            return r["section_type"]
    return None


def locate(t: dict, pages: list[tuple[int, int, str]], runs) -> tuple[int, int] | None:
    """Return (document_id, page) of the form's first page, or None."""
    head_rx = re.compile(_spaced(t["anchors"][0]), re.I)
    rest = [re.compile(_spaced(a), re.I) for a in t["anchors"][1:]]
    nots = [re.compile(_spaced(a), re.I) for a in NOT_ANCHORS.get(t["family"], [])]
    by_doc: dict = {}
    for d, p, txt in pages:
        by_doc.setdefault(d, {})[p] = txt or ""
    hits = []
    for d, pm in by_doc.items():
        for p, txt in pm.items():
            top = txt[:700]
            hm = head_rx.search(top)
            if not hm:
                continue
            window = txt + "\n" + pm.get(p + 1, "")
            if not all(r.search(window) for r in rest):
                continue
            if any(n.search(top) for n in nots):
                continue
            hits.append((d, p, _section_of(runs, d, p), hm.start() > 200))  # a heading sits at the top of its page
    if not hits:
        return None
    hits.sort(key=lambda h: (h[2] != "tender_forms", h[2] in REFERENCE_SECTIONS, h[3], h[0], h[1]))
    return hits[0][0], hits[0][1]


def _sync_fields(s, fm: Form, t: dict) -> int:
    """Template field sync (2.5): bindings of an applied template follow the current library without re-applying it
    (same field keys, same answers). Structure changes use a template revision instead."""
    from .extraction import _store_transcription  # noqa: F401

    compiled = {}
    for b in compile_template(t):
        items = b.get("slots") if b["type"] == "inline" else [b]
        for it in items or []:
            if it.get("key"):
                compiled[it["key"]] = it
    n = 0
    for f in s.query(Field).filter_by(form_id=fm.id).all():
        it = compiled.get(f.field_key.split("/", 1)[1])
        if not it or f.field_type == "choice":
            continue
        hint, dk = it.get("attribute_hint"), it.get("decision_key")
        if f.source_class == (it.get("source_class") or f.source_class) and (hint != f.attribute_hint or (dk and dk != f.decision_key)):
            f.attribute_hint = hint
            if dk:
                f.decision_key = dk
            n += 1
    return n


def apply_templates(tender_id: int) -> dict:
    report = {"applied": [], "not_found": [], "superseded": [], "mislabelled": [], "revised": [], "synced": 0}
    with session_scope() as s:
        tender = s.get(Tender, tender_id)
        docs = s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).all()
        pages = [(d.id, n + 1, t) for d in docs for n, t in enumerate(d.pages or [])]
        runs = tender.sections or []
        # a template form the form register set aside as 'another copy' is still applied (the register decides which copy is
        # kept); it is never applied a second time
        applied = {f.template_family: f for f in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id).all()
                   if f.template_family and (f.status == "active" or (f.status == "duplicate" and
                                                                       (f.status_reason or "").startswith("Form register: another copy")))}
        existing = set(applied)
        located = []
        for t in TEMPLATES:
            if t["family"] in existing:
                fm = applied[t["family"]]
                if t.get("rev", 1) > (fm.template_rev or 1):
                    # Template revision: the new structure replaces the old form; its instances follow. The form is located
                    # again (a revision can correct where it belongs), and forms the old one wrongly superseded come back.
                    fm.status, fm.status_reason = "duplicate", f"Superseded by template {t['family']} revision {t.get('rev', 1)}"
                    for inst in s.query(Form).filter_by(instance_of=fm.id).all():
                        inst.status, inst.status_reason = "duplicate", "Parent template revised"
                    for old in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id, status="duplicate").all():
                        if (old.status_reason or "").startswith(f"Superseded by validated template {t['family']} "):
                            old.status, old.status_reason = "active", f"Restored: template {t['family']} was re-located"
                    loc = locate(t, pages, runs)
                    if loc:
                        located.append((t, loc, fm.page_end if loc == (fm.document_id, fm.page_start) else None))
                    else:
                        report["not_found"].append(t["family"])
                    report["revised"].append(t["family"])
                else:
                    report["synced"] += _sync_fields(s, fm, t)
                continue
            loc = locate(t, pages, runs)
            if loc:
                located.append((t, loc, None))
            else:
                report["not_found"].append(t["family"])
        located.sort(key=lambda x: x[1])
        starts = [(loc[0], loc[1]) for _, loc, _ in located]
        others = [(f.document_id, f.page_start, f) for f in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id, status="active").all()]
        for t, (d, p), fixed_end in located:
            fam = _norm_code(t["family"])
            other_starts = [sp for sd, sp, f in others if sd == d and sp > p and _norm_code(f.code.split("#")[0]) != fam
                            and not re.search(re.escape(t["title"][:20]), f.title or "", re.I)]
            nxt = min([sp for sd, sp in starts if sd == d and sp > p] + other_starts, default=None)
            end = p + t.get("pages", 1) - 1
            if nxt is not None:
                end = min(end, nxt - 1)
            end = max(end, p) if fixed_end is None else fixed_end
            ai_labels = []
            for f in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=tender_id).all():
                if f.template_family or f.status not in ("active", "duplicate", "routed"):
                    continue
                overlaps = f.document_id == d and f.page_start <= end and f.page_end >= p
                same_code = _norm_code(f.code.split("#")[0]) == _norm_code(t["family"]) or \
                    _norm_code(f.title) == _norm_code(t["title"])
                from .form_register import canonical
                theirs = canonical(f.code or "", f.title or "", f.family)
                other_family = theirs and _norm_code(theirs) != fam and any(_norm_code(x["family"]) == _norm_code(theirs) for x in TEMPLATES)
                if overlaps and f.status == "active" and not other_family:
                    # 2.0: a form of ANOTHER prescribed family sharing the page (PER-1 ends where PER-2 starts) is never
                    # superseded by this template: page overlap is not identity
                    ai_labels += [fl.label for fl in f.fields]
                    f.status, f.status_reason = "duplicate", f"Superseded by validated template {t['family']} ({VERSION})"
                    report["superseded"].append(f.code)
                elif same_code and f.status == "active":
                    f.status = "excluded"
                    f.status_reason = f"Mislabelled at discovery: the real {t['family']} form is at pp {p}–{end}"
                    report["mislabelled"].append(f.code)
            fm = Form(tender_id=tender_id, code=t["family"], title=t["title"], document_id=d, page_start=p, page_end=end,
                      applicability="always", status="active", status_reason=f"Validated template ({VERSION})",
                      family=t["family"], section_type=_section_of(runs, d, p), responsible_party="contractor",
                      procurement_stage="pre_submission", response_method="complete_form", template_family=t["family"],
                      template_rev=t.get("rev", 1))
            s.add(fm)
            s.flush()
            _store_transcription(s, fm.id, t["family"], compile_template(t), status="template")
            # Gate 1 input: wording in the tender's own copy that the template does not cover
            tpl_labels = [x.label for x in s.query(Field).filter_by(form_id=fm.id).all()]
            tpl_tokens = [_tokens(l) for l in tpl_labels]
            extra = []
            for l in ai_labels:
                tk = _tokens(l)
                if tk and not any(len(tk & tt) / max(len(tk | tt), 1) >= 0.5 for tt in tpl_tokens):
                    extra.append(l[:80])
            fm.schema_note = ("Tender variations to check against the template: " + "; ".join(sorted(set(extra))[:12])) \
                if extra else "No variations detected against the tender's own copy."
            report["applied"].append(f"{t['family']} pp {p}–{end}")
    return report
