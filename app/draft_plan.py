"""Draft engineering — Mission 03: the requirements-to-output plan.

Before anything is composed, Studio states what the draft will contain and why. For every requirement in the tender's
register it plans one or more outputs:

    form          a completed tender form (or one instance of it: PER-2 for the Structural Engineer, EQU for tower cranes)
    original      an original company document attached as evidence (certificate, CR12, accounts, CV certificates …)
    generated     a document Studio prepares for this tender (works programme, methodology, priced BoQ, CV …)
    commitment    a value the bid commits to (tender sum, validity, completion period)
    instrument    issued by a third party (tender security from a bank or insurer)
    rule          how the volume itself must be made (serialised pages, letterhead, handwritten BoQ)

Each output has a state that separates the customer's work from Studio's own failures:

    ready         in hand and passing its checks
    proposed      Studio prepared it; a person confirms or approves
    customer      needs a document, an answer or a decision from the customer
    external      waits on a third party (bank guarantee)
    system        Studio should have produced it and has not (an engineering gap, never the customer's)
    blocked       a tender contradiction must be resolved first

The three completeness measures of the draft mission are computed here: tender requirement coverage, available
information planned for use, and submission readiness. Deterministic; it reads what the engines produced.
"""
import re

from . import clarifications as clar
from . import evidence as ev
from . import evidence_intel as ei
from .db import session_scope
from .form_register import canonical
from .models import Company, Form, Job, Tender

FORM_KEYS = [  # requirement wording -> canonical form (an explicit code wins over a description)
    ("SD1", r"\bSD\s*\(?\s*1\b"), ("SD2", r"\bSD\s*\(?\s*2\b"), ("FORM OF TENDER", r"form\s*of\s*tender(?!\s*-?\s*securing)"),
    ("CITD", r"independent\s*tender\s*determination"), ("CBQ", r"business\s*questionnaire"), ("ELI-1.1", r"tenderer\s*information\s*form"),
    ("CODE OF ETHICS", r"code\s*of\s*ethics"), ("SD2", r"corrupt|fraudulent"), ("SD1", r"not\s*debarred"), ("CON-2", r"litigation"),
]
STATE_ORDER = ["system", "blocked", "customer", "external", "proposed", "ready"]
TITLE_EQUIV = {  # the tender's own form that does the job of a PPRA family, by its title
    "PER-1": r"key\s*personnel\s*schedule|proposed\s*key\s*personnel|schedule\s*of\s*key\s*(?:personnel|staff)",
    "PER-2": r"curriculum\s*vitae|resume\s*and\s*declaration",
    "EQU": r"^\s*(?:contractor'?s\s*|schedule\s*of\s*)?(?:key\s*)?(?:equipment|plant)\b",
}


def _forms_for(text: str, forms: dict) -> list:
    t = text or ""
    explicit = [k for k, rx in FORM_KEYS[:2] if re.search(rx, t, re.I)]
    keys = explicit or list(dict.fromkeys(k for k, rx in FORM_KEYS if re.search(rx, t, re.I)))
    return [(k, forms.get(k)) for k in keys]


def _form_state(f: Form | None, answers: dict) -> tuple[str, str]:
    if f is None:
        return "system", "the tender's form was not found among Studio's forms"
    flds = list(f.fields or [])
    if not flds:
        return "proposed", "the form is placed as printed in the tender"
    done = sum(1 for x in flds if (answers.get(x.id) or {}).get("status") in ("populated", "approved", "not_applicable", "out_of_scope"))
    sig = sum(1 for x in flds if (answers.get(x.id) or {}).get("status") == "reserved_for_signature")
    open_ = len(flds) - done - sig
    if open_ == 0:
        return ("ready" if not sig else "proposed"), f"{done} of {len(flds)} fields completed" + (f"; {sig} to sign" if sig else "")
    return "customer", f"{done} of {len(flds)} fields completed; {open_} need information or a decision"


def experience_outputs(r: dict, by_key: dict, out, form_out, job_id) -> list:
    """Outputs for an experience criterion. Three different things, never confused: the company's age (years in
    business - the certificate of incorporation, with EXP-4.1), general experience (EXP-4.1) and specific completed
    projects (EXP-4.2(a), each project's completion certificate or recommendation letter). A completion certificate is
    never marked ready on the strength of an incorporation date (real-world finding, Kajiado)."""
    res = []
    comps = r.get("components") or []
    # three different things, never confused: the company's age (years in business: the certificate of
    # incorporation, EXP-4.1), general experience (EXP-4.1) and specific completed projects (EXP-4.2(a) with
    # each project's completion certificate or recommendation letter)
    age_only = bool(comps) and all(set(c.get("types") or []) <= {"certificate_of_incorporation"} for c in comps)
    if age_only:
        if by_key.get("EXP-4.1") is not None:
            res.append(form_out("EXP-4.1", by_key.get("EXP-4.1"), "EXP-4.1 — general construction experience (years in business)"))
    else:
        res.append(form_out("EXP-4.2(a)", by_key.get("EXP-4.2(a)"), "EXP-4.2(a) — one per selected similar project"))
        if by_key.get("EXP-4.1") is not None:
            res.append(form_out("EXP-4.1", by_key.get("EXP-4.1")))
        proj = any(re.search(r"completion|recommend|award|reference", str(t), re.I) for c in comps for t in c.get("types") or [])
        if not proj:  # project certificates planned below with their own pages when the components name them
            res.append(out("original", "Completion certificates or recommendation letters for the selected projects",
                            "ready" if r["status"] in ei.SATISFIED and not comps else "customer",
                            (r.get("note") or "")[:200], f"/jobs/{job_id}/evidence"))
    return res


def plan(job_id: int, org_id: int) -> dict:
    from . import preparation as prep, qs, technical_studio as ts
    a = ei.assess(job_id, org_id)
    with session_scope() as s:
        j = s.get(Job, job_id)
        t, c = s.get(Tender, j.tender_id), s.get(Company, j.company_id)
        responses = prep.latest_responses(s, job_id)
        forms_all = [f for f in prep.job_forms(s, j).order_by(Form.id).all()
                     if prep.form_applicable(f, responses) is not False]
        by_key, instances = {}, {}
        for f in forms_all:
            k = canonical(f.code or "", f.title or "", f.template_family or f.family)
            if f.instance_key:
                instances[f.instance_key] = f
            if f.instance_of:  # a repeat instance is reached through its key, never as the tender's own form
                continue
            by_key.setdefault(k, f)
            if f.template_family:
                by_key[f.template_family] = f
        # 2.0 WS3: a tender with its own personnel or equipment forms (KP-1 'Proposed Key Personnel Schedule', a CV form,
        # an 'Equipment' schedule) answers with them - the PPRA family is not invented, and its absence is not a gap
        for fam, rx in TITLE_EQUIV.items():
            if by_key.get(fam) is None:
                hit = next((f for f in forms_all if not f.instance_of and re.search(rx, f.title or "", re.I)), None)
                if hit is not None:
                    by_key[fam] = hit
        answers = {x.field_id: dict(status=x.status) for x in s.query(prep.Answer).filter_by(job_id=job_id).all()}
        cl = clar.for_tender(s, t.id)
        open_crit = [x for x in cl if x["open"] and x["severity"] == "critical"]
        tech = ts.latest(s, job_id)
        run, approved = qs.latest_run(s, job_id, completed=True), qs.approved_run(s, job_id)
        tf = prep.tender_facts(s, t.id)
        items, used_forms = [], set()

        def out(kind, title, state, why, link=None, source=None):
            return dict(kind=kind, title=title, state=state, why=why, link=link, source=source)

        def form_out(key, f, title=None):
            st, why = _form_state(f, answers)
            if f is not None:
                used_forms.add(f.id)
            from .external_text import form_title
            return out("form", title or (form_title(f.code, f.title, f.instance_label) if f else key), st, why,
                       f"/jobs/{job_id}/forms" + (f"?form={f.id}" if f else ""),
                       source={"form_id": f.id, "document_id": f.document_id, "pages": [f.page_start, f.page_end]} if f else {"form_family": key})

        for r in a["rows"]:
            wf = (r.get("clause") or {}).get("workflow")
            label, text, cat = r["label"], r.get("text") or "", r.get("category")
            outs = []
            if wf == "forms":
                for k, f in _forms_for(text, by_key):
                    outs.append(form_out(k, f))
            elif wf == "security":
                amt = next((x for x in cl if x["kind"] == "security_amount"), None)
                st = "blocked" if any(x["kind"] in ("security_amount", "security_validity") and x["open"] for x in cl) else "external"
                outs.append(out("instrument", "Tender security (bank guarantee in the tender's format)", st,
                                "amount or validity contradicts itself in the tender — resolve the clarification first" if st == "blocked"
                                else "issued by the bank or insurer; the issued guarantee replaces the placeholder page",
                                f"/tenders/{t.id}#clarifications" if amt else f"/jobs/{job_id}/submission"))
                f = by_key.get("FORMOFTENDERSECURITY") or next((f for f in forms_all if re.search(r"tender\s*security", f.title or "", re.I)
                                                                  and not re.search(r"securing", f.title or "", re.I)), None)
                if f is not None:
                    used_forms.add(f.id)
            elif wf == "pricing":
                st = "ready" if approved and run and approved.id == run.id else ("proposed" if run else "customer")
                outs.append(out("generated", "Priced bills of quantities", st,
                                "approved by the QS" if st == "ready" else ("priced by Studio, awaiting the QS's approval" if run else "pricing not started: choose a rate book"),
                                f"/jobs/{job_id}/qs"))
                outs.append(out("commitment", "Tender sum in the Form of Tender (figures and words)", "ready" if st == "ready" else "customer",
                                "carried from the approved BoQ total" if st == "ready" else "set once the BoQ is approved", f"/jobs/{job_id}/qs"))
                if any(x["kind"] == "boq_format" and x["open"] for x in cl):
                    outs.append(out("rule", "BoQ to be filled in by hand (indelible ink)", "blocked", "the tender requires a handwritten BoQ; resolve how it is submitted", f"/tenders/{t.id}#clarifications"))
            elif wf == "technical":
                st = "ready" if tech and tech.state == "approved" else ("proposed" if tech else "system")
                why = ("approved" if st == "ready" else "drafted by the Technical Agent, awaiting approval" if st == "proposed"
                       else "not drafted: Studio prepares it from the BoQ and the tender's duration")
                for doc in ("Works programme (Gantt, critical path)", "Works methodology", "Quality, risk mitigation and management plan",
                            "Environmental and site safety plan"):
                    outs.append(out("generated", doc, st, why, f"/jobs/{job_id}/technical"))
            elif wf == "submission":
                outs.append(out("rule", r["text"][:120], "ready", "applied by the Submission Composer", f"/jobs/{job_id}/submission"))
            elif cat == "personnel":
                role = r.get("subject") or (r["text"].split(":", 1)[0].strip() if ":" in (r.get("text") or "") and "·" not in label
                                            else label.split("·")[-1].strip())  # 'Project Manager: degree and 10 years'
                key = f"key_personnel:{prep._role_slug(role)}"
                f = instances.get(key)
                if f is None and by_key.get("PER-2") is not None and key == "key_personnel:" + prep.first_role_slug(s, j, tf, responses):
                    f = by_key["PER-2"]  # the tender's own PER-2 is the first role (Form Instance Compiler)
                outs.append(form_out("PER-2", f, f"PER-2 — {role}"))
                outs.append(form_out("PER-1", by_key.get("PER-1"), f"PER-1 — entry for {role}"))
                st = r["status"]
                cv_out = out("generated", f"CV — {role}", "proposed" if st in ei.SATISFIED else "customer",
                             "from the person's record" if st in ei.SATISFIED else "name the person for this role, or add their CV", f"/jobs/{job_id}/evidence")
                cv_out["artifact_key"] = f"cv-{prep._role_slug(role)}"  # I03: produced by the CV engine for the named person
                outs.append(cv_out)
                outs.append(out("original", f"Academic and professional certificates — {role}", "ready" if st in ei.SATISFIED else "customer",
                                r.get("note") or "certificates of the person proposed", f"/jobs/{job_id}/evidence"))
            elif cat == "equipment" and re.match(r"^\s*(?:the\s+)?(?:contractor'?s?\s+|key\s+|major\s+)?(?:equipment|plant|machinery)\b(?:\s+(?:and|&)\s+\w+)?\s*$",
                                                 r.get("subject") or "", re.I) and any(k.startswith("equipment:") for k in instances):
                # a generic equipment criterion names no item: it is answered by the EQU of every item the tender lists
                for k, x in instances.items():
                    if k.startswith("equipment:"):
                        outs.append(form_out("EQU", x, f"EQU — {x.instance_label or k.split(':', 1)[1]}"))
            elif cat == "equipment":
                item = r.get("subject") or label.split("·")[-1].strip()
                f = next((x for k, x in instances.items() if k == f"equipment:{re.sub(r'[^a-z0-9]+', '_', item.lower()).strip('_')[:50]}"), None)
                if f is None and by_key.get("EQU") is not None and ((by_key["EQU"].instance_label or "") == item
                                                                     or by_key["EQU"].template_family != "EQU"):
                    f = by_key["EQU"]  # the tender's own equipment schedule lists every item
                outs.append(form_out("EQU", f, f"EQU — {item}"))
                st = r["status"]
                if not r.get("components"):  # with components, each is planned below with its exact source pages (no unbound twin)
                    outs.append(out("original", f"Ownership or hire evidence — {item}", "ready" if st in ei.SATISFIED else "customer",
                                    r.get("note") or "logbook, invoice or hire agreement", f"/jobs/{job_id}/evidence"))
            jv_only = (r.get("clause") or {}).get("condition") == "joint_venture"
            if not outs and jv_only and getattr(responses.get("bidder_structure"), "value", None) == "sole":
                outs.append(out("rule", "Asked of joint ventures only: not applicable to this sole bid", "ready",
                                "the bidder structure is sole (Stage A)", f"/jobs/{job_id}"))
            if not outs:  # nothing planned yet (a scored parameter, an 'other' criterion): the forms its category answers with
                from .requirements import category_of
                pc = category_of(text) if cat in (None, "other") else cat
                if pc is None and re.search(r"non-?\s*perform", text, re.I):
                    pc = "litigation"  # history of non-performing contracts: answered on CON-2 with the litigation history
                if pc == "personnel":
                    outs.append(form_out("PER-1", by_key.get("PER-1"), "PER-1 — key personnel schedule (one row per role)"))
                elif pc == "experience" and re.search(r"on-?\s*going", text, re.I):
                    outs.append(form_out("FIN-3.4", by_key.get("FIN-3.4"), "FIN-3.4 — current contract commitments / on-going projects"))
                elif pc == "experience":
                    outs += experience_outputs(r, by_key, out, form_out, job_id)
                elif pc == "financial":
                    for k in ("FIN-3.1", "FIN-3.2", "FIN-3.3"):
                        if by_key.get(k) is not None:
                            outs.append(form_out(k, by_key.get(k)))
                elif pc == "litigation":
                    outs.append(form_out("CON-2", by_key.get("CON-2")))
                    outs.append(out("original", "Signed, stamped and dated litigation affidavit", "customer",
                                    "the tender asks for an affidavit; Studio does not sworn-declare on your behalf", f"/jobs/{job_id}/evidence"))
            for comp in r.get("components") or []:
                types = comp.get("types") or []
                name = " or ".join(ev.TYPES.get(x, (x,))[0] for x in types) or "Supporting document"
                best = comp.get("best") or {}
                st = comp.get("status")
                state = "ready" if st in ei.SATISFIED else "customer"
                why = ("pages " + "–".join(str(x) for x in (best.get("page_from"), best.get("page_to")) if x) + " of " + (best.get("filename") or "the document")) \
                    if state == "ready" and best else (comp.get("note") or st or "").replace("_", " ")
                outs.append(out("original", name, state, why, f"/jobs/{job_id}/evidence",
                                source={"document_id": best.get("document_id"), "pages": [best.get("page_from"), best.get("page_to")], "unit_key": best.get("unit_key")}))
            if not outs:  # an unresolved production route; keep visible, never count as specific planning
                st = r["status"]
                outs.append(out("unresolved", text[:110],
                                "ready" if st in ei.SATISFIED else ("customer" if st in ("missing", "review", "decision_needed", "not_established") else "proposed"),
                                (r.get("note") or st or "").replace("_", " ")[:200], f"/jobs/{job_id}/evidence"))
            items.append(dict(key=r["key"], label=label, stage=r.get("stage"), text=text, page=r.get("page"), status=r["status"], outputs=outs,
                              state=min((o["state"] for o in outs), key=STATE_ORDER.index)))
        # bidder forms the tender prints that no requirement named: still part of the response
        extra = [f for f in forms_all if f.id not in used_forms and f.status == "active" and not re.search(r"tender\s*security", f.title or "", re.I)]
        if extra:
            outs = [form_out(f.code, f) for f in extra]
            items.append(dict(key="forms:section", label="Tender forms", stage="forms", text="Bidder forms printed in the tender's forms section",
                              page=None, status="routed", outputs=outs, state=min((o["state"] for o in outs), key=STATE_ORDER.index)))
    outputs = [o for i in items for o in i["outputs"]]
    reqs = [i for i in items if i["key"] != "forms:section"]
    counts = {k: sum(1 for o in outputs if o["state"] == k) for k in STATE_ORDER}
    usable = [o for o in outputs if o["kind"] in ("original", "form") and o["state"] in ("ready", "proposed")]
    return dict(job_id=job_id, company=c.name, tender=t.title, items=items, counts=counts, clarifications=cl, open_critical=len(open_crit),
                measures=dict(coverage=round(100 * sum(1 for i in reqs if any(o["kind"] != "unresolved" for o in i["outputs"])) / len(reqs), 1) if reqs else 0.0,
                              readiness=round(100 * counts["ready"] / len(outputs), 1) if outputs else 0.0,
                              outputs=len(outputs), requirements=len(reqs), system_gaps=counts["system"], customer_actions=counts["customer"],
                              usable_in_hand=len(usable)))
