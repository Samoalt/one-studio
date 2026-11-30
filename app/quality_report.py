"""2.0 WS7: one quality report per compiled draft - the six measures kept separate, and every open item turned into an
action for the party who can resolve it (contractor, QS, technical lead, signatory, procuring entity, Studio). Studio's
own production defects are never presented as customer tasks. Built from the examiner, the production plan, the
rendered audit and the independent assurance report of the same package; it certifies nothing."""
import re
from collections import OrderedDict

PARTIES = OrderedDict([("studio", "Studio (production defect - Studio fixes it)"), ("contractor", "Contractor"),
                       ("qs", "Quantity surveyor"), ("technical", "Technical lead"), ("signatory", "Authorised signatory"),
                       ("procuring_entity", "Procuring entity (clarification)")])
PRIORITY = {"blocking": 0, "studio": 0, "exception": 1, "action": 2, "review": 3}


def measures(data: dict, manifest: dict, answers: list[tuple[str, object]] | None = None) -> dict:
    """The six measures, separately. answers: [(status, value)] for every field answer of the job."""
    prod = manifest.get("production_manifest") or {}
    audit = manifest.get("rendered_audit") or {}
    reqs = data.get("requirements") or []
    planned = prod.get("requirements") or {}
    outs = prod.get("outputs") or {}
    produced = {o for a in prod.get("artifacts") or [] if not a.get("placeholder") for o in a.get("output_ids") or []}
    answers = answers or []
    applicable = [a for a in answers if a[0] not in ("not_applicable", "out_of_scope")]
    filled = [a for a in applicable if a[0] in ("populated", "approved") and a[1] not in (None, "", [], {})]
    blocking = [f for f in data.get("findings") or [] if f.get("severity") == "blocking"]
    return {
        "requirement_discovery": {"requirements": len(reqs),
                                  "by_stage": {st: sum(r.get("stage") == st for r in reqs) for st in sorted({r.get("stage") or "" for r in reqs})}},
        "production_planning": {"requirements_planned": sum(1 for r in reqs if planned.get(r["key"])), "requirements": len(reqs),
                                "planned_outputs": len(outs)},
        "document_production": {"produced_outputs": len(produced & set(outs)), "planned_outputs": len(outs),
                                "studio_gaps": sum(u.get("reason") == "studio_gap" for u in audit.get("unverified") or [])},
        "information_utilisation": {"applicable_fields": len(applicable), "filled": len(filled),
                                    "rate": round(len(filled) / len(applicable), 3) if applicable else None},
        "rendered_verification": {"text_verified_outputs": len(audit.get("text_verified_output_ids") or []),
                                  "assembly_findings": len(audit.get("findings") or []),
                                  "unverified_by_reason": audit.get("unverified_by_reason") or {},
                                  "independent": (manifest.get("independent_assurance") or {})},
        "submission_readiness": {"execution_preparable": bool(data.get("can_prepare_execution")), "blocking_findings": len(blocking),
                                 "note": "A separate decision: mandatory compliance, approvals, execution and accepted risks. "
                                         "No automated result here certifies a submission."},
    }


def _party(f: dict) -> str:
    d, m = f.get("domain"), (f.get("message") or "")
    if d == "pricing":
        return "qs"
    if d == "technical":
        return "technical"
    if d == "execution":
        return "signatory"
    if d == "clarifications":
        return "procuring_entity"
    if d in ("workspace", "masters") and re.search(r"snapshot|refresh|running", m, re.I):
        return "studio"
    if re.search(r"source (file )?unavailable|not a readable pdf|internal identifier|could not (render|read)", m, re.I):
        return "studio"  # Studio could not read or render something it holds: never the contractor's task
    return "contractor"


def actions(data: dict, manifest: dict, independent: dict | None = None) -> list[dict]:
    """Open items grouped into actions: one action per party, kind and form (not one line per field)."""
    from .external_text import form_title
    groups: "OrderedDict[tuple, dict]" = OrderedDict()
    names = {f["code"]: form_title(f["code"], f["title"]) for f in data.get("forms") or [] if f.get("code")}

    def form_name(code):
        if code in names:
            return names[code]
        base, _, inst = code.partition("#")
        n = names.get(base) or form_title(base, "")
        return f"{n} ({inst.replace('_', ' ').title()})" if inst else n

    def add(party, kind, title, detail, severity, link=None):
        g = groups.setdefault((party, kind, title), dict(party=party, party_label=PARTIES[party], kind=kind, title=title,
                                                         severity=severity, count=0, examples=[], link=link))
        g["count"] += 1
        if PRIORITY.get(severity, 9) < PRIORITY.get(g["severity"], 9):
            g["severity"] = severity
        if detail and len(g["examples"]) < 5 and detail not in g["examples"]:
            g["examples"].append(detail)
    audit = manifest.get("rendered_audit") or {}
    for u in audit.get("unverified") or []:
        if u.get("reason") in ("studio_gap", "not_produced_yet"):
            add("studio", "production_gap", "Produce the planned documents Studio has not produced", u.get("title"), "studio")
    for f in (audit.get("findings") or []) + (audit.get("completeness_findings") or []):
        if f.get("code") != "planned_not_produced":
            add("studio", f.get("code"), "Correct the rendered document: " + (f.get("code") or "").replace("_", " "),
                f.get("detail"), "studio")
    # the independent discovery check: information Studio holds but did not use is Studio's defect, not missing evidence
    util = (((independent or {}).get("stages") or {}).get("utilisation") or {}).get("result") or {}
    for r in util.get("rows") or []:
        if r.get("status") == "available_not_used":
            add("studio", "available_not_used", "Use company information Studio already holds", r.get("attribute"), "studio")
        elif r.get("status") == "conflicting_candidates":
            add("contractor", "conflicting_candidates", "Choose between conflicting company records", r.get("attribute"), "exception")
        elif r.get("status") == "answer_value_mismatch":
            add("studio", "answer_value_mismatch", "Correct answers that differ from the company's records", r.get("attribute"), "studio")
    jid = data.get("job_id")
    for f in data.get("findings") or []:
        party, m = _party(f), f.get("message") or ""
        mm = re.match(r"(?P<form>[^:]{2,80}):\s*(?P<field>.+?):\s*(?P<status>[a-z_ ]+)$", m)
        if f.get("domain") == "forms" and mm:
            form, status = mm.group("form"), mm.group("status").strip()
            verb = {"awaiting_decision": "Answer the open decisions on", "missing_evidence": "Provide the evidence for",
                    "conflicting_evidence": "Resolve conflicting information on", "proposed": "Confirm Studio's proposals on"}.get(status, "Review")
            add(party, f"forms:{status}", f"{verb} {form_name(form.strip())}", mm.group("field"), f.get("severity"), f"/jobs/{jid}/forms")
        elif f.get("domain") == "execution":
            add(party, "execution", "Sign, stamp and date the execution copy", m.split(":")[0], f.get("severity"), f"/jobs/{jid}/submission")
        else:
            add(party, f.get("domain") or "other", m if len(m) < 110 else m[:107] + "...", None, f.get("severity"), None)
    out = list(groups.values())
    out.sort(key=lambda a: (PRIORITY.get(a["severity"], 9), list(PARTIES).index(a["party"]), -a["count"]))
    return out


def report(data: dict, manifest: dict, answers=None, independent: dict | None = None) -> dict:
    acts = actions(data, manifest, independent)
    by_party = OrderedDict((p, sum(a["count"] for a in acts if a["party"] == p)) for p in PARTIES)
    return {"schema": "studio.quality-report.v1", "measures": measures(data, manifest, answers), "actions": acts,
            "open_items_by_party": by_party,
            "limitations": ["Measures and actions describe this compiled revision only.",
                            "No automated finding, and no absence of findings, certifies a submission."]}
