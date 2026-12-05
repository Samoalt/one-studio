"""Canonical tender commitments (specialist C02): one versioned, job-scoped record of everything the tenderer
commits to, read from the authorities that already hold each value. Nothing here is recalculated by a document.

    snapshot(job_id, org_id, persist=True, actor=None) -> studio.tender-commitments.v1
    get(job_id, org_id, key)                           -> one commitment (or None)

Each commitment:
  id            stable: "commit:{key}" (personnel and equipment: "commit:personnel:{role}", "commit:equipment:{item}")
  key, label    the commitment and its plain name
  value         typed: {"amount", "currency"} for money, {"days"} / {"months"} / {"text"} / {"rate_pct"} ...
  status        proposed | confirmed | approved | unresolved | conflicting | external
  sources       [{kind, ref, page?, quote?}]  provenance (tender fact, response, QS run, clarification, technical revision)
  derivation    how a derived value was obtained (amount in words from the tender sum...)
  dependencies  other commitment ids, and records (qs run, technical revision)
  contradiction {open, items: [...]} the tender's own conflicting statements (never resolved by inventing a value)
  requirements  Tender Master requirement keys it answers
  consumers     the documents and engines that read it
  note          what is needed to settle it, when it is not settled

Statuses:
  approved     a person with authority approved it (the QS approved this pricing revision)
  confirmed    the bidder answered it (a customer response), or the tender fixes it and nothing contradicts it
  proposed     Studio or an agent proposed it; needs confirmation (an unapproved priced total, a programme)
  unresolved   no value yet
  conflicting  the tender contradicts itself (open clarification) or the bidder's answer contradicts the tender
  external     provided by a third party (tender security: bank, insurer or AutoBonds)
  not_applicable  the tender does not call for it (no security required; no defects period for a supply or
               services contract) - with the reason; never counted as an open commitment
"""
import hashlib
import json
import re
from datetime import datetime, timezone

from . import clarifications, qs
from .db import session_scope
from .models import Company, CommitmentRevision, Document, Job, Tender

SCHEMA = "studio.tender-commitments.v1"
STATUSES = ("proposed", "confirmed", "approved", "unresolved", "conflicting", "external", "not_applicable")
CONSUMERS = {
    "tender_sum": ["Form of Tender", "covering letter", "grand summary", "submission metadata", "tender security request"],
    "amount_in_words": ["Form of Tender"],
    "subtotal": ["grand summary"], "vat": ["grand summary", "priced BoQ", "commercial schedules"],
    "discount": ["Form of Tender", "commercial summary"],
    "tender_validity": ["Form of Tender", "tender security request", "covering letter"],
    "security_amount": ["tender security request (AutoBonds / bank)", "compliance index"],
    "security_validity": ["tender security request (AutoBonds / bank)", "compliance index"],
    "completion_period": ["Form of Tender", "work programme", "covering letter"],
    "defects_liability_period": ["technical proposal (handover)", "contract schedules"],
    "retention": ["commercial schedules"], "liquidated_damages": ["commercial schedules", "risk register"],
    "advance_payment": ["commercial schedules"],
    "authorised_signatory": ["Form of Tender", "declarations", "covering letter"],
    "personnel": ["PER-1", "PER-2", "technical proposal (organisation)", "CVs"],
    "equipment": ["EQU forms", "technical proposal (resources)", "evidence requests", "examiner"],
    "personnel_commitment": ["PER-1 schedule", "PER-2 CVs", "technical proposal (organisation)"],
    "experience": ["EXP-4.1 general experience", "EXP-4.2 specific experience", "qualification assessment", "compliance index"],
    "bidder_structure": ["Form of Tender", "ELI-1.1 / ELI-1.2", "FIN forms (per JV member)", "power of attorney"],
}


def _digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def _int(text) -> int | None:
    m = re.search(r"\d+", str(text or "").replace(",", ""))
    return int(m.group()) if m else None


def _money(text) -> float | None:
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _period(text):
    """'18 Months' -> {'months': 18}; '130 weeks' -> {'weeks': 130}; '365 days' -> {'days': 365}."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*\(?\w*\)?\s*(calendar\s+)?(day|week|month|year)s?", str(text or ""), re.I)
    if not m:
        return None
    n = float(m.group(1))
    return {f"{m.group(3).lower()}s": int(n) if n.is_integer() else n}


DLP = re.compile(r"defects?\s*(?:liability|notification)\s*period[^0-9]{0,60}?(\d{1,3})\s*\(?\w*\)?\s*(days?|weeks?|months?|years?)", re.I)


def _tender_text_fact(s, tender_id, rx):
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id):
        for i, page in enumerate(d.pages or []):
            m = rx.search(re.sub(r"\s+", " ", page or ""))
            if m:
                return m, d, i + 1
    return None, None, None


def build(s, job: Job, assessment: dict | None = None) -> list[dict]:
    """The commitments of one workspace, read from their authorities (no persistence)."""
    from .preparation import amount_in_words, latest_responses, tender_facts
    t = s.get(Tender, job.tender_id)
    tf = tender_facts(s, t.id)
    res = latest_responses(s, job.id)
    clar = {c["kind"]: c for c in clarifications.for_tender(s, t.id)}
    req = {}
    for r in (assessment or {}).get("rows") or []:
        wf = (r.get("clause") or {}).get("workflow") or r.get("workflow")
        req.setdefault(wf or r.get("category"), []).append(r["key"])
    out = []

    def add(key, label, value, status, sources, *, derivation=None, deps=(), contradiction=None, requirements=(), note=None, cid=None):
        assert status in STATUSES, status
        out.append(dict(id=cid or f"commit:{key}", key=key, label=label, value=value, status=status, sources=sources,
                        derivation=derivation, dependencies=list(deps), contradiction=contradiction or dict(open=False, items=[]),
                        requirements=list(dict.fromkeys(requirements)), consumers=CONSUMERS.get(key.split(":")[0], []), note=note))

    def fact(k):
        f = tf.get(k)
        return (f, dict(kind="tender_fact", ref=f"tender_fact:{f.id}", page=f.page, quote=(f.excerpt or "")[:200])) if f else (None, None)

    def response(k):
        r = res.get(k)
        return (r, dict(kind="response", ref=f"response:{r.id}", respondent=r.respondent, revision=r.revision)) if r else (None, None)

    def clarification(kind):
        c = clar.get(kind)
        if not c:
            return None
        return dict(open=bool(c.get("open")), key=c["key"], title=c["title"], safe=c.get("safe"),
                    items=[dict(text=x.get("text"), page=x.get("page"), value=x.get("value")) for x in c.get("statements") or []],
                    resolution=c.get("resolution"))

    # ---------------------------------------------------------------- tender sum, words, subtotal, VAT (the QS authority)
    run, approved = qs.latest_run(s, job.id, completed=True), qs.approved_run(s, job.id)
    gs = qs.grand_summary(run, approved)
    price_resp, price_src = response("tender_price")
    if gs is None and price_resp is not None and price_resp.respondent == "customer" and _money(price_resp.value):
        # priced outside Studio: the tenderer's own stated price is the commitment (no Studio bill to reconcile)
        amt = _money(price_resp.value)
        add("tender_sum", "Tender sum", dict(amount=amt, currency="KES"), "confirmed", [price_src], requirements=req.get("pricing", []),
            derivation="Stated by the tenderer (not priced in Studio)", note="Priced outside Studio: the bill is not reconciled here")
        add("amount_in_words", "Tender sum in words", dict(text=amount_in_words(qs.format_kes(amt))), "confirmed", [price_src],
            derivation="The tender sum written in words (calculated, never typed)", deps=["commit:tender_sum"], requirements=req.get("pricing", []))
    elif gs is None:
        add("tender_sum", "Tender sum", None, "unresolved", [], requirements=req.get("pricing", []),
            note="Price the bill of quantities; the reconciled total of the approved pricing revision is the tender sum")
    else:
        src = [dict(kind="qs_run", ref=f"qs_run:{run.id}", approved=gs["approved"], schema="studio.grand-summary.v1")]
        superseded = bool(approved and approved.id != run.id)
        if gs["blockers"]:
            status, note = "unresolved", "The bill does not reconcile yet: " + "; ".join(gs["blockers"])[:300]
        elif gs["approved"]:
            status, note = "approved", None
        else:
            status, note = "proposed", ("The approved pricing revision was superseded by a re-price: approve the current revision"
                                        if superseded else "Priced and reconciled; approve the pricing revision to commit it")
        contradiction = None
        if price_resp is not None and gs["approved"] and _money(price_resp.value) is not None and abs(_money(price_resp.value) - run.total) > 0.5:
            status, contradiction = "conflicting", dict(open=True, items=[dict(text=f"Recorded tender price {price_resp.value}"),
                                                                        dict(text=f"Approved reconciled total KES {run.total:,.2f}")])
        add("tender_sum", "Tender sum", dict(amount=run.total, currency="KES"), status, src + ([price_src] if price_src else []),
            derivation="Reconciled grand summary: priced rows -> the tender's bills -> subtotal -> VAT (QS engine)",
            deps=[f"qs_run:{run.id}"], contradiction=contradiction, requirements=req.get("pricing", []), note=note)
        add("amount_in_words", "Tender sum in words", dict(text=amount_in_words(qs.format_kes(run.total)) if run.total is not None else None),
            status,
            src, derivation="The tender sum written in words (calculated, never typed)", deps=["commit:tender_sum"],
            requirements=req.get("pricing", []))
        add("subtotal", "Subtotal before VAT", dict(amount=gs["subtotal"], currency="KES"), status if status != "conflicting" else "proposed", src,
            derivation="Sum of the grand-summary bills", deps=["commit:tender_sum"])
        treat = gs["tax_treatment"]
        add("vat", "VAT", dict(treatment=treat, rate_pct=gs["tax_rate"], amount=gs["tax"], currency="KES"),
            "confirmed" if treat in ("inclusive", "added") else "unresolved", src,
            derivation="VAT as the tender's grand summary states it (inclusive, or added at a rate)", deps=["commit:tender_sum"],
            note=None if treat in ("inclusive", "added") else "The grand summary does not state how VAT is treated: confirm")

    disc, disc_src = response("discount")
    meth, meth_src = response("discount_method")
    from .models import CommercialConfirmation
    conf = s.query(CommercialConfirmation).filter_by(job_id=job.id, kind="discount").order_by(CommercialConfirmation.id.desc()).first()
    if disc is None:
        add("discount", "Discount", None, "unresolved", [], note="State whether any discount is offered (none is a valid answer)")
    elif re.fullmatch(r"\s*(none|nil|n/?a|no|0\s*%?|no discount\.?)\s*\.?\s*", str(disc.value), re.I):
        add("discount", "Discount", dict(text="None offered", amount=0), "confirmed" if disc.respondent == "customer" else "proposed",
            [disc_src])
    else:
        basis = (conf.basis or {}) if conf else {}
        same = bool(conf and str(basis.get("discount", "")).strip() == str(disc.value).strip())
        add("discount", "Discount", dict(text=str(disc.value), method=str(meth.value) if meth else None, percent=basis.get("percent") if same else None,
                                         evaluated=basis.get("evaluated") if same else None),
            "approved" if same else ("confirmed" if disc.respondent == "customer" else "proposed"),
            [x for x in (disc_src, meth_src) if x] + ([dict(kind="commercial_confirmation", ref=f"confirmation:{conf.id}")] if same else []),
            note=None if same else "A discount is offered: confirm it (Submission Studio) before it is applied to any total")

    # applicability: what kind of contract, and whether security is called for at all
    from .technical_scope import NON_WORKS
    has_bill = qs.boq_document(s, job, require_bill=True) is not None
    works = has_bill or not NON_WORKS.search(t.title or "")
    sreq, sreq_src = fact("tender_security_required")
    no_security = bool(sreq is not None and re.match(r"\s*(no|false|not\s+required|none|n/?a)\b", sreq.value or "", re.I))
    if not has_bill and gs is None:
        for x in out:
            if x["key"] == "tender_sum":
                x["note"] = "No bill of quantities in this tender: the price comes from its price schedule / financial proposal"

    # ---------------------------------------------------------------- validity and security (tender + bidder + register)
    req_days_f, req_days_src = fact("bid_validity_days")
    bv, bv_src = response("bid_validity")
    required = _int(req_days_f.value) if req_days_f else None
    offered = _int(bv.value) if bv else None
    if offered is None and required is None:
        add("tender_validity", "Tender validity", None, "unresolved", [], note="The tender validity period was not read from the tender")
    else:
        conflict = offered is not None and required is not None and offered < required
        add("tender_validity", "Tender validity", dict(days=offered if offered is not None else required),
            "conflicting" if conflict else ("confirmed" if offered is not None and bv.respondent == "customer" else "proposed"),
            [x for x in (bv_src, req_days_src) if x],
            contradiction=dict(open=True, items=[dict(text=f"Offered {offered} days"), dict(text=f"Tender requires {required} days", page=req_days_f.page)])
            if conflict else None,
            note=None if offered is not None else f"The tender requires {required} days: confirm the validity offered")

    sec_f, sec_src = fact("tender_security_amount")
    c = clarification("security_amount")
    if no_security:
        for k, label in (("security_amount", "Tender security amount"), ("security_validity", "Tender security validity")):
            add(k, label, None, "not_applicable", [sreq_src], requirements=req.get("security", []),
                note=f"The tender does not require a tender security ('{sreq.value}', p{sreq.page})")
    elif c and c["open"]:
        add("security_amount", "Tender security amount", None, "conflicting", [sec_src] if sec_src else [],
            contradiction=dict(c, open=True), requirements=req.get("security", []),
            note="The tender states different amounts: " + c["title"].split(":", 1)[-1].strip() + ". " + (c.get("safe") or ""))
    elif sec_f is not None or c:
        val = _money(sec_f.value) if sec_f else None
        if c and c.get("resolution"):
            note = f"Resolved ({c['resolution'].get('how')}): {c['resolution'].get('note')}"
        else:
            note = None
        add("security_amount", "Tender security amount", dict(amount=val, currency="KES", text=sec_f.value if sec_f else None), "external",
            [x for x in (sec_src,) if x] + ([dict(kind="clarification", ref=c["key"])] if c else []),
            contradiction=dict(c, open=False) if c else None, requirements=req.get("security", []),
            note=note or "Issued by the bank, insurer or AutoBonds for this amount")
    else:
        add("security_amount", "Tender security amount", None, "unresolved", [], requirements=req.get("security", []),
            note="No tender security amount read from the tender (confirm whether one is required)")

    sv_f, sv_src = fact("tender_security_validity_days")
    c = clarification("security_validity")
    if no_security:
        pass
    elif c and c["open"]:
        add("security_validity", "Tender security validity", None, "conflicting", [sv_src] if sv_src else [], contradiction=dict(c, open=True),
            requirements=req.get("security", []), note=c.get("safe"))
    elif sv_f is not None:
        add("security_validity", "Tender security validity", dict(days=_int(sv_f.value), text=sv_f.value), "external", [sv_src],
            contradiction=dict(c, open=False) if c else None, requirements=req.get("security", []))
    else:
        add("security_validity", "Tender security validity", None, "unresolved", [], requirements=req.get("security", []))

    # ---------------------------------------------------------------- time
    mx, mx_src = fact("max_completion_period")
    cp, cp_src = response("completion_period")
    from .technical_studio import latest as tech_latest
    tr = tech_latest(s, job.id)
    days = (tr.result or {}).get("working_days") if tr else None
    contract = (tr.result or {}).get("contract") if tr else None
    value = _period(cp.value) if cp else (_period(mx.value) if mx else None)
    srcs = [x for x in (cp_src, mx_src) if x] + ([dict(kind="technical_revision", ref=f"technical:{tr.revision}", state=tr.state,
                                                        working_days=days)] if tr else [])
    over = bool(contract and contract.get("workdays") and days and days > contract["workdays"])
    status = ("conflicting" if over else "confirmed" if cp is not None and cp.respondent == "customer"
              else "proposed" if value else "unresolved")
    add("completion_period", "Time for completion", value, status, srcs,
        deps=[f"technical:{tr.revision}"] if tr else [],
        contradiction=dict(open=True, items=[dict(text=f"Programme {days} working days"), dict(text=f"Time for completion {contract.get('workdays')} working days")])
        if over else None, requirements=req.get("technical", []),
        note="The programme is longer than the time for completion" if over else (None if value else "Not read from the tender"))

    f_dlp, dlp_src = fact("defects_liability_period")
    if not works and f_dlp is None:
        add("defects_liability_period", "Defects liability period", None, "not_applicable", [],
            note="A supply or services contract: no defects liability period unless the tender states one")
    elif f_dlp is not None:
        add("defects_liability_period", "Defects liability period", _period(f_dlp.value) or dict(text=f_dlp.value), "confirmed", [dlp_src])
    else:
        m, d, page = _tender_text_fact(s, t.id, DLP)
        if m:
            add("defects_liability_period", "Defects liability period", _period(m.group(1) + " " + m.group(2)), "confirmed",
                [dict(kind="tender_text", ref=f"document:{d.id}", page=page, quote=m.group(0)[:200])])
        else:
            add("defects_liability_period", "Defects liability period", None, "unresolved", [], note="Not read from the tender")
    for k, label in (("retention", "Retention"), ("liquidated_damages", "Liquidated damages"), ("advance_payment", "Advance payment")):
        f, src = fact(k)
        if f is not None:
            add(k, label, dict(text=f.value), "confirmed", [src])

    # ---------------------------------------------------------------- who bids: sole, or a joint venture with its partners
    bs, bs_src = response("bidder_structure")
    jv, jv_src = response("jv_partner")
    if bs is None:
        add("bidder_structure", "Bidder structure", None, "unresolved", [], note="State whether you bid alone or as a joint venture")
    else:
        is_jv = str(bs.value) == "joint_venture"
        add("bidder_structure", "Bidder structure", dict(text=str(bs.value), partners=str(jv.value) if jv else None),
            ("unresolved" if is_jv and jv is None else "confirmed" if bs.respondent == "customer" else "proposed"),
            [x for x in (bs_src, jv_src) if x],
            note=("Name the joint venture partner(s) and the lead partner" if is_jv and jv is None else
                  "Joint venture: every member's forms, statements and evidence are needed" if is_jv else None))

    # ---------------------------------------------------------------- who signs, who works, what plant
    sig, sig_src = response("authorised_representative")
    add("authorised_signatory", "Authorised signatory", dict(text=str(sig.value)) if sig else None,
        ("confirmed" if sig.respondent == "customer" else "proposed") if sig else "unresolved", [sig_src] if sig_src else [],
        note=None if sig else "Name the person authorised to sign (with the power of attorney)")
    from .requirements import read_tender
    roles = {re.sub(r"\W+", "_", (p.get("role") or "").lower()).strip("_"): p for p in read_tender(s, t.id).get("personnel") or []}
    answered = {k.split(":", 1)[1]: r for k, r in res.items() if k.startswith("key_personnel:")}
    from .decisions import commitment_text, construction_period, interpret
    pc = res.get("personnel_commitment")
    pc_read = interpret("personnel_commitment", pc) if pc is not None else None
    pc_st = (pc_read or {}).get("structured") or {}
    cons = construction_period(tf)
    for slug in list(dict.fromkeys(list(roles) + list(answered))):
        if not slug:
            continue
        p, r = roles.get(slug), answered.get(slug)
        provisional = bool(r and isinstance(r.detail, dict) and (r.detail or {}).get("nomination") == "new")
        cm = (pc_st.get("people") or {}).get(f"key_personnel:{slug}") or pc_st.get("default") if pc is not None else None
        appointment = dict(zip(("duration", "time"), commitment_text(cm, cons))) if cm else None
        add(f"personnel:{slug}", f"Key personnel: {(p or {}).get('role') or slug.replace('_', ' ')}",
            dict(text=str(r.value), level=(p or {}).get("level"), commitment=appointment, provisional=provisional,
                 construction_days=(cons or {}).get("days")) if r else dict(text=None, level=(p or {}).get("level")),
            ("proposed" if provisional else "confirmed" if r.respondent != "studio" else "proposed") if r else "unresolved",
            ([dict(kind="response", ref=f"response:{r.id}", respondent=r.respondent)] if r else []) +
            ([dict(kind="tender_text", ref="requirement_register:personnel", page=p.get("page"))] if p else []),
            cid=f"commit:personnel:{slug}", requirements=req.get("personnel", []),
            note=("A new nomination: provisional until the CV and certificates are read" if provisional else None) if r else
            "Select the person for this role (or record that the position is to be recruited)")
    hires = {re.sub(r"\W+", "_", (x.get("name") or "").lower()).strip("_"): x for x in ((tr.model or {}).get("proposed_resources") or [] if tr else [])
             if not x.get("committed")}  # CI10: a hire the customer already committed is that commitment, not a new proposal
    for k, r in [(k, r) for k, r in res.items() if k.startswith("equipment_commitment")]:
        slug = k.split(":", 1)[1] if ":" in k else "general"
        rows = ((r.detail or {}).get("structured") or {}).get("rows") if isinstance(r.detail, dict) and isinstance((r.detail or {}).get("structured"), dict) else None
        if rows:  # UX09: one commitment per item, with its quantity and sourcing (owned / hired / leased / unconfirmed)
            by: dict = {}
            for x in rows:
                by.setdefault(re.sub(r"\W+", "_", (x.get("item") or "").lower()).strip("_"), []).append(x)
            for islug, xs in by.items():
                unconfirmed = any(x.get("sourcing") == "unconfirmed" for x in xs)
                add(f"equipment:{islug}", f"Equipment: {xs[0].get('item')}",
                    dict(quantity=sum(int(x.get("quantity") or 0) for x in xs), sourcing=[dict(quantity=x.get("quantity"), sourcing=x.get("sourcing"),
                                                                                                 lots=x.get("lots") or []) for x in xs],
                         text="; ".join(f"{x.get('quantity')} {x.get('sourcing')}" for x in xs)),
                    "proposed" if unconfirmed else "confirmed", [dict(kind="response", ref=f"response:{r.id}", respondent=r.respondent)],
                    cid=f"commit:equipment:{islug}", requirements=req.get("equipment", []),
                    note="Sourcing to be confirmed: a commitment to provide is not ownership or confirmed availability" if unconfirmed else
                    ("Hire or lease agreement to be evidenced" if any(x.get("sourcing") in ("hired", "leased") for x in xs) else None))
            continue
        add(f"equipment:{slug}", f"Equipment: {slug.replace('_', ' ')}", dict(text=str(r.value)),
            "confirmed" if r.respondent == "customer" else "proposed", [dict(kind="response", ref=f"response:{r.id}", respondent=r.respondent)],
            cid=f"commit:equipment:{slug}", requirements=req.get("equipment", []))
    for slug, x in hires.items():
        if f"commit:equipment:{slug}" in {o["id"] for o in out}:
            continue
        add(f"equipment:{slug}", f"Equipment to be hired: {x.get('name')}", dict(text=f"{x.get('quantity', '')} {x.get('name')}".strip(), basis=x.get("basis")),
            "proposed", [dict(kind="technical_revision", ref=f"technical:{tr.revision}", state=tr.state)], cid=f"commit:equipment:{slug}",
            deps=[f"technical:{tr.revision}"], requirements=req.get("equipment", []),
            note="Additional equipment the programme needs: a commitment to hire, confirm it")
    ex = res.get("experience_projects")
    if ex is not None:
        st = (ex.detail or {}).get("structured") if isinstance(ex.detail, dict) else None
        sel = st if isinstance(st, dict) else dict(specific=ex.value if isinstance(ex.value, list) else [str(ex.value)], general=[])
        add("experience", "Experience projects presented", dict(specific=sel.get("specific") or [], general=sel.get("general") or []),
            "confirmed" if ex.respondent != "studio" else "proposed", [dict(kind="response", ref=f"response:{ex.id}", respondent=ex.respondent)],
            requirements=req.get("experience", []))
    return out


def snapshot(job_id: int, org_id: int, persist: bool = True, actor: str | None = None, assessment: dict | None = None) -> dict:
    """The current commitments with their revision history. A new revision is stored only when the content changed."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        c = s.get(Company, job.company_id) if job else None
        t = s.get(Tender, job.tender_id) if job else None
        if not c or not t or c.org_id != org_id or t.org_id != org_id:
            raise LookupError("Workspace not found")
        items = build(s, job, assessment)
        sha = _digest(items)
        revs = s.query(CommitmentRevision).filter_by(job_id=job_id).order_by(CommitmentRevision.revision).all()
        last = revs[-1] if revs else None
        if persist and (last is None or last.sha256 != sha):
            before = {x["id"]: _digest(x) for x in (last.snapshot.get("commitments") if last else [])}
            changed = sorted({x["id"] for x in items if before.get(x["id"]) != _digest(x)} | (set(before) - {x["id"] for x in items}))
            last = CommitmentRevision(job_id=job_id, revision=(last.revision + 1) if last else 1, sha256=sha, changed=changed,
                                      created_by=actor, created_at=datetime.now(timezone.utc),
                                      snapshot=dict(commitments=items))
            s.add(last)
            s.flush()
            revs.append(last)
        counts = {k: sum(1 for x in items if x["status"] == k) for k in STATUSES}
        return dict(schema=SCHEMA, job_id=job_id, revision=last.revision if last and last.sha256 == sha else None, sha256=sha,
                    commitments=items, counts=counts, applicable=sum(1 for x in items if x["status"] != "not_applicable"),
                    settled=not any(x["status"] in ("unresolved", "conflicting") for x in items if x["key"] in
                                    ("tender_sum", "amount_in_words", "tender_validity", "security_amount", "security_validity", "completion_period")),
                    history=[dict(revision=r.revision, sha256=r.sha256, changed=r.changed, by=r.created_by,
                                  at=r.created_at.isoformat() if r.created_at else None) for r in revs])


def get(job_id: int, org_id: int, key: str) -> dict | None:
    snap = snapshot(job_id, org_id, persist=False)
    return next((x for x in snap["commitments"] if x["key"] == key or x["id"] == key), None)
