"""One call for the API: tender PDF + rate library (+ company price list, + learned knowledge) ->
priced workbook, priced PDFs and report. Also the learning loop: QS decisions become mappings."""
import re

import pymupdf as fitz

from .kb import Knowledge, signature
from .library import load
from .price import price_boq, overlay
from .workbook import build


def library_key(library_name, region=None):
    base = re.sub(r"\.(xlsx|xlsm|csv|json|pdf)$", "", (library_name or "library").lower())
    region = (region or "").lower()
    base = re.sub(r"^[0-9a-f]{6,}[-_]", "", base)            # drop upload hash prefixes
    return re.sub(r"[^a-z0-9]+", "-", base + (f"-{region}" if region else "")).strip("-")


def run(pdf_bytes, library_bytes, library_name, tender_name="tender.pdf", overrides=None, region=None,
        company_bytes=None, company_name=None, policy=None, knowledge_dir=None, remember=False):
    kb = Knowledge(knowledge_dir, policy)
    region = region or kb.policy.get("region")
    rates = load(library_bytes, library_name, region)
    if not rates:
        raise ValueError("No rates found in the library: it needs at least Description and Rate columns")
    company = load(company_bytes, company_name) if company_bytes else None
    key = library_key(library_name, region)
    _, boq, summary = price_boq(pdf_bytes, rates, tender_name, overrides, kb=kb, library_key=key, company_rates=company)
    items = boq["items"]
    if not items:  # a document with no readable bill lines is a clear refusal (422), not a crash while writing an empty workbook
        raise ValueError("No bill of quantities lines were found in this document: check that it is the BoQ (item, description, "
                         "quantity and unit columns) and that its text can be read")
    from .structure import authority, reconcile, structure
    struct = structure(boq, fitz.open(stream=pdf_bytes, filetype="pdf"))
    rec = reconcile(items, struct, rates_include_vat=kb.policy.get("rates_include_vat"))
    from .structure import diagnose_unpriced
    rec["pricing"]["by_root_cause"] = diagnose_unpriced(rec["unpriced"], items, rates)
    from .structure import note_writes, total_writes
    writes = total_writes(fitz.open(stream=pdf_bytes, filetype="pdf"), items, boq["totals"], struct, rec)
    note_writes(rec, writes)
    summary = authority(summary, rec)
    learned = []
    if remember and overrides:
        for it in items:
            ov = overrides.get(it["id"])
            if ov is None:
                continue
            if isinstance(ov, dict) and ov.get("source") in ("market", "agent"):
                continue                      # market prices expire: kept per job, never learned as QS decisions
            d = ov if isinstance(ov, dict) else {"rate": float(ov)}
            d = {k: v for k, v in d.items() if k in ("code", "rate", "factor", "note")}
            kb.remember(key, signature(it), dict(d, example=(it.get("resolved") or it["text"])[:120], unit=it["unit"]))
            learned.append(it["id"])
    xlsx = build(items, summary, tender_name, library_name, region, kb.policy.get("rates_include_vat"), struct)
    full = overlay(fitz.open(stream=pdf_bytes, filetype="pdf"), items, boq["totals"], writes=writes)
    review = overlay(fitz.open(stream=pdf_bytes, filetype="pdf"), items, boq["totals"], review=True, writes=writes)
    item_pages = {it["page"] - 1 for it in items}
    pages = sorted(item_pages | {w["page"] - 1 for w in writes if w.get("amount") is not None})
    outs = {}
    for name, d in (("boq_pages.pdf", full), ("boq_review.pdf", review)):
        o = fitz.open()
        for p in pages:
            o.insert_pdf(d, from_page=p, to_page=p)
        outs[name] = o.tobytes(garbage=3, deflate=True)
    outs["tender_priced.pdf"] = full.tobytes(garbage=3, deflate=True)
    outs["priced_boq.xlsx"] = xlsx
    clean = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
    report = {"tender": tender_name, "library": library_name, "library_key": key, "region": region,
              "library_rates": len(rates), "company_rates": len(company or []), "policy": kb.policy,
              "summary": summary, "pages": [p + 1 for p in pages], "items": clean, "learned_now": learned,
              "totals": boq["totals"],
              "needs_qs": [it for it in clean if it["status"] in ("agent", "market", "closest", "none", "policy")]}
    report["structure"], report["reconciliation"], report["total_writes"] = struct, rec, writes
    return outs, report


NEEDS_QS = ("agent", "market", "closest", "none", "policy")


def reprice_fast(report, library_bytes, company_bytes, company_name, overrides, changed, policy=None):
    """Re-price only the lines whose QS decision changed, then redo the policy pass and totals.

    The full engine (extract + match 700 lines + render PDFs) takes ~40 s on a large tender; a spreadsheet edit must
    be instant. Lines not in `changed` keep their previous result. The workbook is rebuilt; the PDFs are rendered on
    first download (render_pdfs). Run the full engine to pick up newly learned mappings on other lines."""
    import copy

    from .price import summarise
    from .resolve import Pricer
    kb = Knowledge(policy_overrides=policy)
    rates = load(library_bytes, report["library"], report.get("region"))
    company = load(company_bytes, company_name) if company_bytes else None
    pricer = Pricer(rates, kb, report["library_key"], company)
    items = copy.deepcopy(report["items"])
    overrides = overrides or {}
    for it in items:
        if it["id"] in changed:
            pricer.price(it, overrides.get(it["id"]))
            it["why"] = it.get("basis", [])
        elif it["id"] not in overrides and (it["kind"] in ("prelim", "percent") or it.get("allowance")) \
                and it["status"] in ("policy", "none", "pending_policy", "included", "descriptive"):
            it.update(status="pending_policy", rate=None, amount=None)
    pricer.policy_pass(items)
    for it in items:
        if it["status"] == "pending_policy":
            it["status"] = "none"
            it["why"] = it.get("basis", [])
    summary = summarise(items)
    rec = None
    if report.get("structure"):
        from .structure import authority, reconcile
        rec = reconcile(items, report["structure"], rates_include_vat=kb.policy.get("rates_include_vat"))
        from .structure import note_writes, total_writes
        note_writes(rec, total_writes(None, items, report.get("totals") or [], report["structure"], rec))
        summary = authority(summary, rec)
    clean = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
    xlsx = build(items, summary, report["tender"], report["library"], report.get("region"), kb.policy.get("rates_include_vat"), report.get("structure"))
    rep = dict(report, items=clean, summary=summary, policy=kb.policy, learned_now=[], pdfs="pending",
               needs_qs=[it for it in clean if it["status"] in NEEDS_QS])
    if rec is not None:
        rep["reconciliation"] = rec
    return {"priced_boq.xlsx": xlsx}, rep


def render_pdfs(pdf_bytes, report):
    """The priced tender PDF and the BoQ page extracts, from a report (used after fast re-prices)."""
    items = report["items"]
    totals = report.get("totals") or []
    writes = None
    if report.get("structure") and report.get("reconciliation"):
        from .structure import total_writes
        writes = total_writes(fitz.open(stream=pdf_bytes, filetype="pdf"), items, totals, report["structure"], report["reconciliation"])
    full = overlay(fitz.open(stream=pdf_bytes, filetype="pdf"), items, totals, writes=writes)
    review = overlay(fitz.open(stream=pdf_bytes, filetype="pdf"), items, totals, review=True, writes=writes)
    # the bill's own pages: items, collections, bill summaries and the grand summary
    pages = sorted({it["page"] - 1 for it in items} | {w["page"] - 1 for w in writes or [] if w.get("amount") is not None})
    outs = {}
    for name, d in (("boq_pages.pdf", full), ("boq_review.pdf", review)):
        o = fitz.open()
        for p in pages:
            o.insert_pdf(d, from_page=p, to_page=p)
        outs[name] = o.tobytes(garbage=3, deflate=True)
    outs["tender_priced.pdf"] = full.tobytes(garbage=3, deflate=True)
    return outs
