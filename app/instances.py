"""Form Instance Compiler (2.5): how many copies of each form this tender response needs, and for what.

The Template Library knows what PER-2 or the Equipment form looks like; the compiler decides how many are required:

    PER-2   one per personnel assignment (every required role, every role the customer has named)
    EQU     one per required equipment item (tender criteria + Tender Master requirements)

The tender's own form is instance 1 (PER-2: the first confirmed person; EQU: the first item). Further instances are
job-scoped clones with stable keys (`PER-2#site_agent`, `EQU#concrete_mixer`), each resolved independently: an
unresolved Project Manager never blocks the Site Agent's CV. Instances whose purpose disappears are withdrawn
(status excluded, with the reason), never silently deleted. Deterministic; no AI.
"""
import copy
import re

from .db import session_scope
from .models import Criterion, Field, Form, Job, Response


def _slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (t or "").lower()).strip("_")[:50] or "item"


def _remap_blocks(blocks, mapping: dict):
    out = copy.deepcopy(blocks or [])
    for b in out:
        if b.get("field_key") in mapping:
            b["field_key"] = mapping[b["field_key"]]
        if isinstance(b.get("slots"), dict):
            b["slots"] = {k: mapping.get(v, v) for k, v in b["slots"].items()}
        if isinstance(b.get("cells"), dict):
            b["cells"] = {k: mapping.get(v, v) for k, v in b["cells"].items()}
    return out


def _clone(s, parent: Form, job_id: int, key: str, label: str, code_suffix: str, decision_rewrite=None) -> Form:
    fm = Form(tender_id=parent.tender_id, code=f"{parent.code.split('#')[0]}#{code_suffix}",
              title=f"{parent.title} — {label}", document_id=parent.document_id, page_start=parent.page_start,
              page_end=parent.page_end, applicability=parent.applicability, status="active",
              status_reason=f"Instance of {parent.code} for {label} (Form Instance Compiler)", family=parent.family,
              section_type=parent.section_type, responsible_party=parent.responsible_party,
              procurement_stage=parent.procurement_stage, response_method=parent.response_method,
              template_family=parent.template_family, template_rev=parent.template_rev, schema_note=parent.schema_note,
              discovery_status="instance", job_id=job_id, instance_of=parent.id, instance_key=key, instance_label=label)
    s.add(fm)
    s.flush()
    mapping = {}
    for f in parent.fields:
        new_key = f"{fm.code}/{f.field_key.split('/', 1)[1]}"
        mapping[f.field_key] = new_key
        dk = decision_rewrite(f.decision_key) if decision_rewrite else f.decision_key
        s.add(Field(form_id=fm.id, order=f.order, field_key=new_key, label=f.label, page=f.page, field_type=f.field_type,
                    columns=list(f.columns or []), source_class=f.source_class, attribute_hint=f.attribute_hint,
                    decision_key=dk, required=f.required, block_index=f.block_index, cell=f.cell, na_reason=f.na_reason,
                    context=f.context))
    fm.blocks = _remap_blocks(parent.blocks, mapping)
    return fm


def required_instances(s, job: Job, tf: dict) -> dict[str, list[tuple[str, str]]]:
    """{template family: [(instance_key, label)]} required by this tender for this job, parent first."""
    from .preparation import _role_slug, latest_responses, required_roles

    crits = s.query(Criterion).filter_by(tender_id=job.tender_id).order_by(Criterion.id).all()
    responses = latest_responses(s, job.id)
    roles: list = []
    for role, _req, _rule in required_roles(tf, crits, job.tender_id):
        roles.append((f"key_personnel:{_role_slug(role)}", role.strip()))
    for k, r in responses.items():
        if k.startswith("key_personnel:") and k not in [x[0] for x in roles]:
            roles.append((k, k.split(":", 1)[1].replace("_", " ").title()))
    items = []
    for c in crits:
        if c.category == "equipment":
            q = (c.rule or {}).get("quantity")
            items.append((f"equipment:{_slug(c.subject)}", c.subject.strip() + (f" (required: {q})" if q else "")))
    # 1.9 / 2.0: the equipment the tender's own technical scoring lists (one EQU per item). A generic criterion ("Contractor's
    # equipment") names no item: the scoring's items replace it; specific criteria are kept and the scoring adds the rest
    from . import requirements as treq
    from .binding import same_equipment
    scored = treq.read_tender(s, job.tender_id)["equipment"]
    generic = re.compile(r"^\s*(?:the\s+)?(?:contractor'?s?\s+|key\s+|major\s+)?(?:equipment|plant|machinery)(?:\s+(?:and|&)\s+\w+)?\s*(?:\(required.*\))?$", re.I)
    if scored:
        items = [it for it in items if not generic.match(it[1])]
        for e in scored:
            if not any(same_equipment(lab, e["item"]) for _k, lab in items):
                items.append((f"equipment:{_slug(e['item'])}", e["item"]))
    dedupe = lambda xs: list({k: (k, lab) for k, lab in reversed(xs)}.values())[::-1]  # noqa: E731
    return {"PER-2": dedupe(roles), "EQU": dedupe(items)}


def compile_instances(job_id: int) -> dict:
    """Create the missing instances for this job, withdraw the ones no longer needed. Returns new field ids."""
    from .preparation import first_role_slug, latest_responses, tender_facts

    report = {"created": [], "withdrawn": [], "new_field_ids": []}
    with session_scope() as s:
        job = s.get(Job, job_id)
        tf = tender_facts(s, job.tender_id)
        need = required_instances(s, job, tf)
        responses = latest_responses(s, job_id)
        first = first_role_slug(s, job, tf, responses)
        for fam, wanted in need.items():
            parent = (s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=job.tender_id, status="active",
                                                                           template_family=fam).first())
            if parent is None:  # 2.0: the tender's own per-person / per-item form, read without a validated template
                from .form_register import canonical
                parent = next((f for f in s.query(Form).filter(Form.job_id.is_(None)).filter_by(tender_id=job.tender_id, status="active")
                               .order_by(Form.page_start, Form.id) if not f.instance_of and f.fields
                               and canonical(f.code or "", f.title or "", f.template_family or f.family) == fam), None)
            if parent is None:
                continue
            if fam == "PER-2":
                wanted = [w for w in wanted if w[0] != f"key_personnel:{first}"]  # the tender's own PER-2 is the first person
            elif fam == "EQU":
                if parent.template_rev and parent.template_rev < 2:
                    continue
                if wanted:  # the tender's own Equipment form is the first item (tender-level: items are tender-level)
                    parent.instance_key, parent.instance_label = wanted[0]
                    wanted = wanted[1:]
                else:
                    parent.instance_key, parent.instance_label = None, None
            seen, uniq = set(), []
            for k, lab in wanted:  # the tender may state the same role or item twice
                if k not in seen:
                    seen.add(k)
                    uniq.append((k, lab))
            wanted = uniq
            existing = {}
            for f in s.query(Form).filter_by(job_id=job_id, instance_of=parent.id).order_by(Form.id).all():
                if f.instance_key in existing and f.status == "active":
                    f.status, f.status_reason = "duplicate", "Duplicate instance (same assignment) — withdrawn"
                    report["withdrawn"].append(f.code)
                    continue
                existing.setdefault(f.instance_key, f)
            keys = {k for k, _ in wanted}
            for key, label in wanted:
                fm = existing.get(key)
                if fm is not None:
                    if fm.status != "active":
                        fm.status, fm.status_reason = "active", f"Instance of {parent.code} for {label} (Form Instance Compiler)"
                        report["new_field_ids"] += [f.id for f in fm.fields]
                    continue
                rewrite = (lambda dk, k=key: k if (dk or "").split(":")[0] == "key_personnel" else dk) if fam == "PER-2" else None
                fm = _clone(s, parent, job_id, key, label, key.split(":", 1)[1], rewrite)
                s.flush()
                existing[key] = fm
                report["created"].append(fm.code)
                report["new_field_ids"] += [f.id for f in s.query(Field).filter_by(form_id=fm.id).all()]
            for key, fm in existing.items():
                if key not in keys and fm.status == "active":
                    fm.status = "excluded"
                    fm.status_reason = "Withdrawn: no longer required by the tender or the confirmed team"
                    report["withdrawn"].append(fm.code)
    return report
