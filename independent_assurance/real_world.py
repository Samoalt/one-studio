"""Read-only real-world assurance: preserve raw findings, reconcile exported values.

No customer fixtures in Git. A completed check is not certification.
"""
import csv
import hashlib
import io
import json
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

def dec(value):
    if value is None or value == "" or isinstance(value, bool):
        raise ValueError("Missing numeric value")
    try:
        n = Decimal(str(value).replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("Invalid numeric value") from exc
    if not n.is_finite():
        raise ValueError("Nonfinite numeric value")
    return n

def money(value):
    return str(value.quantize(Decimal("0.01")))

def artifact_kind(row):
    key = row.get("key", "")
    src = row.get("source") or {}
    if key.startswith("evidence-") or (key == "security" and src.get("document_id")):
        return "original_evidence"
    if key.startswith("form-"):
        # Source page references do not prove an original-page copy.
        return "populated_form"
    if key == "priced-boq" or key == "boq-grand-summary":
        return "commercial"
    if key.startswith(("technical-", "specialist-")):
        return "generated_document"
    return "unclassified"

def grouped_findings(manifest, findings):
    """Group geometry reviews by artifact and code; keep every original index."""
    pages = defaultdict(list)
    for row in manifest.get("draft_pages", []):
        for p in range(row["page_from"], row["page_to"] + 1):
            pages[(row["volume"], p)].append(row)
    groups = {}
    for i, f in enumerate(findings):
        hits = pages.get((f.get("volume"), f.get("page")), [])
        row = hits[0] if len(hits) == 1 else {}
        kind = artifact_kind(row)
        if f.get("stage") == "visual" and f.get("code") in ("small_text", "possible_text_overlap") and f.get("severity") == "review":
            key = ("visual", f["code"], kind, row.get("key") or ("unmapped", f.get("volume")))
        else:
            # Never collapse independent blockers or different semantic findings.
            key = ("individual", i)
        g = groups.setdefault(key, dict(stage=f.get("stage"), code=f.get("code"), severity=f.get("severity"),
            artifact=row.get("key"), title=row.get("title"), artifact_kind=kind,
            action=("Review original legibility and fidelity; do not restyle evidence"
                    if kind == "original_evidence" else "Review rendered layout") if key[0]=="visual" else f.get("detail"),
            finding_indices=[], pages=[]))
        g["finding_indices"].append(i)
        if f.get("page") is not None:
            loc = [f.get("volume"), f["page"]]
            if loc not in g["pages"]: g["pages"].append(loc)
    result = list(groups.values())
    for g in result: g["count"] = len(g["finding_indices"])
    return result

def adjustment_rows(rows):
    """Compare explicit additions, not a balancing plug; preserve multiplicity."""
    if not isinstance(rows, list):
        raise ValueError("Invalid commercial additions")
    result = []
    for a in rows:
        label = str(a.get("name") or a.get("text") or "").strip().casefold()
        if not label:
            raise ValueError("Unnamed commercial adjustment")
        rate = dec(a["rate"]) if a.get("rate") is not None else None
        result.append((label, rate, dec(a["amount"])))
    return result

def commercial_adjustments(g, flag):
    rows = adjustment_rows(g.get("additions") or [])
    subtotal = dec(g["subtotal"]) if g.get("subtotal") is not None else None
    for label, rate, amount in rows:
        if rate is not None and subtotal is not None:
            if abs(amount - subtotal * rate / 100) > Decimal("0.005"):
                flag("adjustment_rate_mismatch", "Reported percentage adjustment does not match subtotal", adjustment=label)
    reserves = sum((a[2] for a in rows), Decimal(0))
    tax = dec(g["tax"]) if g.get("tax") is not None else Decimal(0)
    if g.get("tax_treatment") == "inclusive" and tax:
        flag("inclusive_tax_added", "Inclusive tax cannot also be added to subtotal")
    if g.get("tax_treatment") == "added" and g.get("tax") is None:
        flag("missing_added_tax", "Declared added tax has no amount")
    return rows, reserves, tax

def commercial_structure(raw):
    from .bridge import load_package
    from .workbook_adapter import read_rows
    load_package(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        if not {"editable/priced-boq.xlsx","review/commercial-reconciliation.json"}.issubset(names):
            return dict(state="not_run",reason="Priced workbook and commercial report required")
        rows = list(read_rows(z.read("editable/priced-boq.xlsx")))
        report = json.loads(z.read("review/commercial-reconciliation.json"))
    h = dict(next((r for n,r in rows if n==4),{}))
    required = {"F":"Qty","G":"Rate (KES)","H":"Amount (KES)","L":"Line ID","M":"Grand summary bill"}
    if any(h.get(k,("",None))[0]!=v for k,v in required.items()):
        return dict(state="not_run",reason="Workbook lacks supported grand-summary mapping columns")
    g = report.get("grand_summary") or {}
    bills = g.get("bills")
    if not bills:
        return dict(state="not_run",reason="No explicit declared summary bills")
    declared = {}
    for b in bills:
        k = str(b["bill"]).strip()
        if not k or k in declared: raise ValueError("Missing or duplicate summary bill identifier")
        declared[k] = dec(b["amount"])
    total = Decimal(0)
    mapped = defaultdict(Decimal)
    unmapped = []
    seen = set()
    missing = []
    for n,r in rows:
        if n<=4: continue
        def v(k): return r.get(k,("",None))[0]
        if not v("L"): continue
        lid = v("L")
        if lid in seen: raise ValueError("Duplicate workbook line ID")
        seen.add(lid)
        if r.get("F",("",None))[1] or r.get("G",("",None))[1]:
            raise ValueError("Quantity/rate formula not independently evaluated")
        if v("F")=="" or v("G")=="":
            if v("I")!="Not payable (descriptive)": missing.append(lid)
            continue
        amount = dec(v("F"))*dec(v("G"))
        total += amount
        k = str(v("M")).strip()
        if k not in declared:
            if amount: unmapped.append(dict(line_id=lid,page=v("A"),bill=k,amount=money(amount)))
        else: mapped[k]+=amount
    sum_bills = sum(declared.values(),Decimal(0))
    subtotal = dec(g["subtotal"])
    findings = []
    def flag(code,detail,**kw): findings.append(dict(code=code,severity="blocking",detail=detail,**kw))
    if unmapped: flag("unmapped_priced_value","Nonzero priced lines have no declared summary bill",count=len(unmapped))
    if money(sum_bills)!=money(subtotal):
        flag("summary_subtotal_mismatch","Sum of declared bills differs from stated subtotal",difference=money(subtotal-sum_bills))
    if money(total)!=money(subtotal):
        flag("line_subtotal_mismatch","Recomputed line products differ from stated subtotal",difference=money(subtotal-total))
    for k, amount in declared.items():
        if money(mapped[k])!=money(amount):
            flag("summary_bill_mismatch","Mapped line products differ from declared bill",bill=k,difference=money(amount-mapped[k]))
    _, reserves, tax = commercial_adjustments(g, flag)
    tax_state = "checked_export_arithmetic" if g.get("tax") is not None or g.get("tax_treatment")=="inclusive" else "not_run"
    expected = subtotal + reserves + tax
    if money(expected)!=money(dec(g["total"])):
        flag("summary_total_mismatch","Subtotal plus explicit additions and reported tax differs from reported total")
    return dict(state="completed",findings=findings,line_total=money(total),declared_bill_sum=money(sum_bills),
        stated_subtotal=money(subtotal),reserves_total=money(reserves),tax_total=money(tax),recomputed_total=money(expected),summary_difference=money(subtotal-sum_bills),
        unmapped_priced_total=money(sum((dec(x["amount"]) for x in unmapped),Decimal(0))),
        unmapped_priced_lines=unmapped,missing_input_lines=missing,tax_state=tax_state,
        limitations=["Declared mapping is not proof of source scope or tax treatment.",
                     "Form of Tender and collection source regions require independent expectations."],certified=False)

def phased_cost(raw, technical):
    """Separate technical export required; match job, pricing run, revision and amount."""
    from .bridge import load_package, MAX_PACKAGE_BYTES
    m,_ = load_package(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if not {"review/provenance.json","review/commercial-reconciliation.json"}.issubset(z.namelist()):
            return dict(state="not_run",reason="Commercial revision and provenance required")
        p=json.loads(z.read("review/provenance.json"))
        c=json.loads(z.read("review/commercial-reconciliation.json"))
        if technical is None:
            if "review/technical-cost-snapshot.json" not in z.namelist():
                return dict(state="not_run",reason="Matching technical export or revision-bound phased-cost snapshot required")
            snapshot=z.read("review/technical-cost-snapshot.json")
            s=json.loads(snapshot)
            rows=s["phased_cost"]
            examiner = json.loads(z.read("review/examiner.json")) if "review/examiner.json" in z.namelist() else {}
            technical_findings = (examiner.get("technical") or {}).get("findings") or []
            technical_digest=hashlib.sha256(snapshot).hexdigest()
            basis="draft_review_snapshot"
    if technical is not None:
        if len(technical)>MAX_PACKAGE_BYTES: raise ValueError("Technical ZIP exceeds budget")
        with zipfile.ZipFile(io.BytesIO(technical)) as z:
            if sum(x.file_size for x in z.infolist())>MAX_PACKAGE_BYTES or len(z.namelist())!=len(set(z.namelist())):
                raise ValueError("Invalid technical ZIP")
            s=json.loads(z.read("source-register.json"))
            rows=list(csv.DictReader(io.StringIO(z.read("phased-cost.csv").decode("utf-8-sig"))))
            technical_findings=list(csv.DictReader(io.StringIO(z.read("findings.csv").decode("utf-8-sig")))) if "findings.csv" in z.namelist() else []
            s["commercial_adjustments"]=(s.get("context") or {}).get("qs",{}).get("additions") or []
        technical_digest=hashlib.sha256(technical).hexdigest()
        basis="separate_technical_export"
    if not (s.get("context") or {}).get("qs",{}).get("run_id") or not (p.get("pricing") or {}).get("run"):
        return dict(state="not_run",reason="Technical cost snapshot has no priced BoQ run")
    ctx=s["context"]; qs=ctx["qs"]
    if (ctx["job_id"]!=m["production_manifest"]["job_id"] or qs["run_id"]!=p["pricing"]["run"]
        or s["revision"]!=p["technical"]["revision"] or c["run_id"]!=qs["run_id"]):
        raise ValueError("Technical export does not match draft job/pricing/technical revision")
    total=dec(c["grand_summary"]["total"])
    if money(dec(qs["total"]))!=money(total): raise ValueError("Technical source total differs from commercial export")
    findings=[]
    def flag(code,detail,**kw): findings.append(dict(code=code,severity="blocking",detail=detail,**kw))
    g=c["grand_summary"]
    declared, reserves, tax= commercial_adjustments(g,flag)
    if Counter(adjustment_rows(s.get("commercial_adjustments") or [])) != Counter(declared):
        flag("technical_adjustment_mismatch","Technical reserves differ from commercial additions")
    periods=[str(r["period"]).strip() for r in rows]
    if any(not x for x in periods) or len(periods)!=len(set(periods)):
        flag("invalid_phased_periods","Blank or duplicate phased-cost periods")
    if not periods:
        flag("empty_phased_cost","No phased-cost periods delivered")
    actual=sum((dec(r["amount"]) for r in rows),Decimal(0))
    unscheduled=sum((dec(r["amount"]) for r in rows if str(r["period"]).strip()=="unscheduled"),Decimal(0))
    scheduled=actual-unscheduled
    if "unscheduled" in periods or any(f.get("code")=="duration" and f.get("severity")=="blocking" for f in technical_findings):
        flag("programme_incomplete","Work packages lack durations; financial reconciliation is not programme qualification")
    rec=s.get("reconciliation") or {}
    for key, value in (("phased_total",actual),("unscheduled",unscheduled),("reserves_total",reserves),("tax",tax),("qs_total",total)):
        if rec.get(key) is not None and money(dec(rec[key]))!=money(value):
            flag("technical_report_mismatch","Reported reconciliation value differs from independently recomputed value",field=key)
    if g.get("subtotal") is not None and money(actual)!=money(dec(g["subtotal"])):
        flag("phased_subtotal_mismatch","Scheduled plus unscheduled costs differ from commercial subtotal")
    difference=total-(actual+reserves+tax)
    if money(difference)!="0.00":
        flag("phased_cost_mismatch","Phased costs plus explicit reserves and tax do not reconcile to commercial total",difference=money(difference))
    return dict(state="completed",commercial_total=money(total),phased_total=money(actual),
                scheduled_total=money(scheduled),unscheduled_total=money(unscheduled),reserves_total=money(reserves),
                tax_total=money(tax),difference=money(difference),
                technical_sha256=technical_digest,basis=basis,findings=findings,certified=False)

def utilisation_summary(report):
    stage=report.get("stages",{}).get("utilisation",{})
    if stage.get("state")!="completed":
        return dict(state=stage.get("state","not_run"),reason=stage.get("reason","No typed snapshot"))
    rows=stage["result"].get("rows",[])
    categories={"used_supported":"supported_in_snapshot","available_not_used":"available_but_unused",
        "answer_value_mismatch":"incorrect_in_snapshot","answer_provenance_missing_or_wrong":"provenance_unverified",
        "unsupported_answer":"unsupported_answer","no_candidate":"no_eligible_candidate",
        "conflicting_candidates":"conflicting_candidates","not_applicable":"not_applicable"}
    groups=defaultdict(list)
    for row in rows: groups[categories.get(row["status"],"unresolved_or_unexamined")].append(row["field_id"])
    return dict(state="completed",counts={k:len(v) for k,v in groups.items()},fields=dict(groups),
        rendered_semantics_verified=False,limitations=["Snapshot support is not proof of rendered placement.",
          "No candidate is not proof that the contractor lacks evidence; conflicts are not proof of withholding."])

def enrich(report, raw, technical=None):
    from .bridge import load_package
    m,_=load_package(raw)
    # Idempotent: replace only findings owned by these new checks.
    stages=report.setdefault("stages",{})
    findings=[f for f in report.get("findings",[]) if f.get("stage") not in ("commercial_structure","phased_cost")]
    for name, fn in (("commercial_structure",lambda:commercial_structure(raw)),("phased_cost",lambda:phased_cost(raw,technical))):
        try:
            result=fn()
            if result["state"]=="not_run": stages[name]=dict(state="not_run",reason=result["reason"])
            else:
                stages[name]=dict(state="completed",result=result)
                findings.extend(dict(f,stage=name) for f in result["findings"])
        except Exception as exc:
            stages[name]=dict(state="error",error=str(exc))
            findings.append(dict(stage=name,code="stage_error",severity="blocking",detail=str(exc)))
    report["findings"]=findings
    refresh_presentation(report,m)
    return report

def refresh_presentation(report, manifest):
    """Rebuild indices after any caller adds or reorders findings."""
    findings=report.get("findings",[])
    stages=report.get("stages",{})
    groups=grouped_findings(manifest,findings)
    report["presentation"]={"schema":"studio.assurance-presentation.v1","groups":groups,
        "raw_count":len(findings),"grouped_count":len(groups),"utilisation":utilisation_summary(report),
        "unexamined":[dict(stage=k,state=v["state"],reason=v.get("reason") or v.get("error")) for k,v in stages.items() if v["state"]!="completed"],
        "submission_certified":False}
    report.setdefault("summary",{}).update(stages_completed=sum(v["state"]=="completed" for v in stages.values()),
        stages_not_run=[k for k,v in stages.items() if v["state"]=="not_run"],
        stages_failed=[k for k,v in stages.items() if v["state"]=="error"],
        blocking_findings=sum(f.get("severity")=="blocking" for f in findings),
        review_findings=sum(f.get("severity")=="review" for f in findings),submission_certified=False)
    return report

def main():
    import argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("package");p.add_argument("--technical");p.add_argument("--output",required=True)
    a=p.parse_args()
    raw=Path(a.package).read_bytes()
    # Reuse archived findings as historical observations, explicitly labelled.
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        report=json.loads(z.read("review/independent-quality-report.json"))
    report["presentation_basis"]="Archived findings plus newly recomputed export arithmetic; original source checks not rerun."
    enrich(report,raw,Path(a.technical).read_bytes() if a.technical else None)
    Path(a.output).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")

if __name__=="__main__": main()
