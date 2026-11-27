"""Quality assurance (2.5): coverage measures, consolidated evidence requests, the benchmark accuracy worksheet, the
Financial Examiner and run-to-run comparison.

Coverage is measured on attributes, not fields: a table is as complete as its cells, and every form instance counts.

    form coverage          required forms and instances generated, and how many carry content
    evidence coverage      prepared attributes backed by evidence (facts, quotes, decisions, calculations)
    preparation            applicable attributes prepared (populated or proposed)
    decision readiness     customer decisions and declarations resolved, proposals confirmed
    verified accuracy      answers independently confirmed correct
"""
import hashlib
import io
import re

from . import binding
from .db import session_scope
from .models import Answer, CompanyFact, Field, Form, Job, Question, RunSnapshot
from .version import BUILD as VERSION

PREPARED = ("populated", "approved", "proposed")
SKIP = ("not_applicable", "out_of_scope", "reserved_for_signature")


def _cells(a: Answer, f: Field) -> tuple[int, int]:
    """(prepared attributes, applicable attributes) for one answer."""
    if a.status in SKIP:
        return 0, 0
    if f.field_type == "table" and isinstance(a.value, list) and a.status in PREPARED:
        rows = [r for r in a.value if isinstance(r, dict)]
        if rows and all(set(r) == {"_none"} for r in rows):
            return 1, 1
        cols = f.columns or sorted({k for r in rows for k in r})
        total = len(rows) * len(cols)
        filled = sum(1 for r in rows for c in cols if str(r.get(c, "") or "").strip())
        return filled, total
    return (1 if a.status in PREPARED else 0), 1


def _evidenced(a: Answer) -> bool:
    refs = [str(r) for r in a.source_refs or []]
    return any(r.startswith(("fact:", "doc:", "tender_fact:", "response:")) for r in refs) or \
        bool(re.search(r"calculated|Years required|Currency of|Accounting period|no conversion|Form Instance Compiler", a.derivation or ""))


def coverage(job_id: int) -> dict:
    from .instances import required_instances
    from .preparation import job_forms, latest_responses, tender_facts

    with session_scope() as s:
        job = s.get(Job, job_id)
        forms = job_forms(s, job).all()
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id, Form.status == "active").all())
        need = required_instances(s, job, tender_facts(s, job.tender_id))
        responses = latest_responses(s, job_id)
        qs = [q for q in s.query(Question).filter_by(job_id=job_id).all() if q.status != "invalidated"]
        prep = total = ev = 0
        by_form: dict = {}
        for a, f, fm in rows:
            p, t = _cells(a, f)
            prep, total = prep + p, total + t
            if p and _evidenced(a):
                ev += p
            d = by_form.setdefault(fm.id, [0, 0])
            d[0], d[1] = d[0] + p, d[1] + t
        fams = {fm.template_family for fm in forms if fm.template_family}
        required = sum(1 for fm in forms if fm.instance_of is None)
        for fam, items in need.items():
            if fam in fams and items:
                required += max(len(items) - 1, 0)
        generated = len(forms)
        with_content = sum(1 for fm in forms if by_form.get(fm.id, [0, 0])[1] and by_form[fm.id][0] / by_form[fm.id][1] >= 0.5)
        decisions = [q for q in qs if q.decision_authority in ("explicit_authorisation", "confirmation")]
        resolved = [q for q in decisions if q.question_key in responses]
        proposed = sum(1 for a, f, fm in rows if a.status == "proposed")
        reviewed = [a for a, f, fm in rows if a.verdict in ("correct", "incorrect")]
        correct = [a for a in reviewed if a.verdict == "correct"]
        pct = lambda x, y: round(100 * x / y, 1) if y else 100.0  # noqa: E731
        return {
            "form_coverage": {"generated": generated, "required": required, "with_content": with_content,
                              "pct": pct(min(generated, required), required)},
            "evidence_coverage": {"evidenced": ev, "prepared": prep, "pct": pct(ev, prep)},
            "preparation": {"prepared": prep, "applicable": total, "pct": pct(prep, total)},
            "decision_readiness": {"resolved": len(resolved), "decisions": len(decisions), "proposals_pending": proposed,
                                   "pct": pct(len(resolved), len(decisions))},
            "verified_accuracy": {"correct": len(correct), "reviewed": len(reviewed),
                                  "pct": round(100 * len(correct) / len(reviewed), 1) if reviewed else None},
        }


# ------------------------------------------------------------------ consolidated evidence requests

def _doc_for(a: Answer, f: Field, fm: Form, person: str | None) -> tuple[str, str] | None:
    """(document to request, why) for one unresolved attribute, or None when it is a decision, not a document."""
    hint = f.attribute_hint or ""
    code = (fm.template_family or fm.code or "").upper()
    lab = f.label or ""
    if a.status == "awaiting_decision":
        return None
    if code.startswith("FIN") or hint.startswith(("fin:", "calc:")):
        return ("Audited financial statements for the years the tender requires",
                "statement of financial position, income statement and cash flow for each year")
    if code == "EQU" or hint.startswith("equipment."):
        return ("Equipment register with logbooks, or hire / lease agreements", "manufacturer, model, capacity, year, location, ownership")
    if code.startswith("PER") and f.source_class == "decision" and person:
        return (f"{person} — CV with academic and professional certificates", "personal particulars, qualifications, employment, project experience")
    if code.startswith("EXP"):
        return ("Completion certificates or client reference letters for the projects presented",
                "client address, telephone and e-mail, key activities and the similarity of each project")
    if re.search(r"licen[cs]e|permit", lab, re.I) or hint.endswith("trade_licence"):
        return ("Current trade licence / single business permit", "licence number and expiry date")
    if re.search(r"capital|registering body|shares|director", lab, re.I) or hint.endswith(("nominal_capital", "issued_capital", "registering_body")):
        return ("Current CR12 and certificate of incorporation", "registering body, nominal and issued capital, shareholding")
    if re.search(r"nature of business|business description", lab, re.I):
        return ("Company profile describing the company's construction business", "nature of business")
    if f.source_class in ("decision", "authorisation") and re.search(r"address|e-?mail|telephone", lab, re.I):
        return ("Authorised representative's contact details (ID and contact sheet)", "address, telephone, e-mail")
    if f.source_class == "company":
        return ("Company profile and registration documents", lab[:60])
    return None


def evidence_requests(job_id: int) -> list[dict]:
    """One request per document, listing every form attribute it would resolve (after the Company Master and the
    original documents have been searched). Uploading it enriches the permanent Company Master."""
    from .preparation import _base_key, effective_key, latest_responses

    with session_scope() as s:
        responses = latest_responses(s, job_id)
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id, Form.status == "active").all())
        out: dict = {}
        for a, f, fm in rows:
            unresolved = a.status in ("missing_evidence", "conflicting_evidence")
            empty_cells = []
            if not unresolved and f.field_type == "table" and isinstance(a.value, list) and a.status in PREPARED:
                cols = f.columns or []
                empty_cells = sorted({c for r in a.value if isinstance(r, dict) and set(r) != {"_none"} for c in cols
                                      if not str(r.get(c, "") or "").strip()})
            if not unresolved and not empty_cells:
                continue
            person = None
            k = effective_key(f) if f.decision_key else None
            if k and _base_key(k) == "key_personnel" and k in responses:
                person = str(responses[k].value)
            doc = _doc_for(a, f, fm, person)
            if not doc:
                continue
            d = out.setdefault(doc[0], {"document": doc[0], "covers": doc[1], "resolves": [], "forms": set()})
            what = f"{fm.code}: {f.label[:70]}" + (f" ({', '.join(c[:30] for c in empty_cells[:4])})" if empty_cells else "")
            d["resolves"].append(what)
            d["forms"].add(fm.code)
        res = sorted(out.values(), key=lambda d: -len(d["resolves"]))
        for d in res:
            d["forms"] = sorted(d["forms"])
            d["count"] = len(d["resolves"])
        return res


# ------------------------------------------------------------------ Financial Examiner

def financial_examiner(job_id: int) -> list[str]:
    """Accounting consistency of the financial matrix (per year). Inconsistent figures are flagged as conflicts with
    the reason — never silently corrected. Returns the findings."""
    findings = []
    with session_scope() as s:
        rows = (s.query(Answer, Field).join(Field, Answer.field_id == Field.id)
                .filter(Answer.job_id == job_id, Field.attribute_hint.like("fin:%@%")).all())
        years: dict = {}
        labels: dict = {}
        for a, f in rows:
            m = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint or "")
            if not m:
                continue
            metric, n = m.group(1), int(m.group(2))
            if metric == "year" and isinstance(a.value, str):
                labels[(f.form_id, n)] = a.value
            if metric == "turnover" and re.search("revenue", f.label or "", re.I):
                metric = "revenue"
            if a.status not in PREPARED or binding.num(a.value) is None or metric in ("fx", "year", "currency", "turnover_kes"):
                continue
            years.setdefault((f.form_id, n), {})[metric] = (binding.num(a.value), a)

        quarantine, implausible = [], []

        def flag(ans_list, why):
            for a in ans_list:
                if a.customer_edited:
                    continue
                tr = list(a.trace or [])
                tr.append({"step": "financial_examiner", "status": "conflicting_evidence", "reason": why})
                a.trace, a.status, a.reason = tr, "conflicting_evidence", why

        for key, v in years.items():
            yr = labels.get(key, f"year {key[1]}")
            big = max((abs(x[0]) for x in v.values()), default=0)
            for metric, (num_, ans) in list(v.items()):
                looks_year = 1990 <= abs(num_) <= 2100 and float(num_).is_integer()
                if (looks_year or (big >= 1e6 and abs(num_) < big * 1e-5)) and abs(num_) != big:
                    why = (f"{yr}: {metric.replace('_', ' ')} of {binding.fmt(num_)} is implausible beside the other figures "
                           f"(it looks like a year or a page number) — confirm against the statements")
                    flag([ans], why)
                    quarantine.append(ans)
                    implausible.append(ans)
                    findings.append(why)
                    v.pop(metric)
            g = lambda k: v.get(k, (None, None))  # noqa: E731
            ta, tl, nw, ca, cl, wc = (g(k) for k in ("total_assets", "total_liabilities", "net_worth", "current_assets",
                                                     "current_liabilities", "working_capital"))
            if ta[0] is not None and ca[0] is not None and ta[0] == ca[0] and ta[1].status != "conflicting_evidence":
                why = (f"{yr}: total assets equal current assets exactly ({binding.fmt(ta[0])}) — the current assets figure may "
                       "have been read as total assets; confirm against the statement of financial position")
                flag([ta[1]], why)
                quarantine.append(ta[1])
                findings.append(why)
            if tl[0] is not None and tl[0] < 0:
                why = f"{yr}: total liabilities are negative ({binding.fmt(tl[0])}) — an input to this figure is wrong"
                flag([tl[1]], why)
                findings.append(why)
            if ta[0] is not None and ca[0] is not None and ca[0] > ta[0] * 1.005:
                why = (f"{yr}: current assets ({binding.fmt(ca[0])}) exceed total assets ({binding.fmt(ta[0])}) — both cannot be "
                       "right on the same accounting basis; confirm against the audited statement of financial position")
                flag([ta[1], ca[1]], why)
                findings.append(why)
            if ta[0] is not None and tl[0] is not None and nw[0] is not None and abs(ta[0] - tl[0] - nw[0]) > 0.01 * abs(ta[0]):
                why = (f"{yr}: total assets ({binding.fmt(ta[0])}) do not equal liabilities + equity "
                       f"({binding.fmt(tl[0] + nw[0])}) — confirm the figures come from the same statements")
                flag([ta[1], tl[1], nw[1]], why)
                findings.append(why)
            if wc[0] is not None and ca[0] is not None and cl[0] is not None and abs(wc[0] - (ca[0] - cl[0])) > 0.005 * max(abs(ca[0]), 1):
                why = f"{yr}: working capital ({binding.fmt(wc[0])}) is not current assets − current liabilities ({binding.fmt(ca[0] - cl[0])})"
                flag([wc[1]], why)
                findings.append(why)
            if tl[0] is not None and cl[0] is not None and cl[0] > tl[0] * 1.005:
                why = f"{yr}: current liabilities ({binding.fmt(cl[0])}) exceed total liabilities ({binding.fmt(tl[0])})"
                flag([tl[1], cl[1]], why)
                findings.append(why)
            if tl[0] is not None and cl[0] is not None and tl[0] == cl[0] and tl[1].status in PREPARED:
                note = (f"{yr}: total liabilities equal current liabilities exactly — correct only if there are no non-current "
                        "liabilities; confirm against the statements")
                tr = list(tl[1].trace or [])
                if not any(t.get("step") == "financial_examiner" and t.get("note") == note for t in tr):
                    tr.append({"step": "financial_examiner", "note": note})
                    tl[1].trace = tr
                findings.append(note)

        # Dependants inherit the validation status of their inputs: a calculation from a figure in conflict is in
        # conflict too (2.6), within the year's matrix and across forms (KES equivalents, the average turnover).
        DEPS = {"working_capital": ("current_assets", "current_liabilities"), "net_worth": ("total_assets", "total_liabilities"),
                "total_liabilities": ("total_assets", "net_worth"), "total_assets": ("total_liabilities", "net_worth"),
                "current_liabilities": ("current_assets", "working_capital")}
        by_n: dict = {}
        for a, f in rows:
            m = re.match(r"fin:(\w+)@(\d+)", f.attribute_hint or "")
            if m:
                metric = "revenue" if m.group(1) == "turnover" and re.search("revenue", f.label or "", re.I) else m.group(1)
                by_n.setdefault(int(m.group(2)), {}).setdefault(metric, []).append(a)
        changed = True
        while changed:
            changed = False
            for n, ms in by_n.items():
                bad = {k for k, lst in ms.items() if any(x.status == "conflicting_evidence" for x in lst)}
                for metric, deps in DEPS.items():
                    for a in ms.get(metric, []):
                        if a.status in PREPARED and "calculated" in (a.derivation or "") and bad & set(deps):
                            flag([a], f"Calculated from {', '.join(sorted(bad & set(deps))).replace('_', ' ')}, which is in conflict — "
                                      "awaiting reconciliation")
                            changed = True
                for a in ms.get("turnover_kes", []):
                    if a.status in PREPARED and "turnover" in bad:
                        flag([a], "Kenya Shilling equivalent of a turnover figure that is in conflict — awaiting reconciliation")
                        changed = True
        if any(x.status == "conflicting_evidence" for ms in by_n.values() for x in ms.get("turnover", [])):
            for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(
                    Answer.job_id == job_id, Field.attribute_hint == "calc:avg_turnover").all():
                if a.status in PREPARED:
                    flag([a], "Average of turnover figures, one of which is in conflict — awaiting reconciliation")
        # Quarantine: a recovered or restored fact behind an implausible or misread figure is set aside in the Company
        # Master (kept with its history, no longer used by bindings), so it cannot spread to other forms or tenders.
        for a in quarantine:
            for r in map(str, a.source_refs or []):
                if r.startswith("fact:") and r[5:].isdigit():
                    fx = s.get(CompanyFact, int(r[5:]))
                    plain = fx is not None and fx.method in ("form_agent_retrieval", "restored_answer")
                    if fx is not None and (plain or a in implausible) and fx.review_status != "quarantined":
                        # 2.6.2: a figure that is plainly a year is set aside whatever extracted it
                        fx.review_status = "quarantined"
                        findings.append(f"Fact {fx.id} ({fx.entity_name} {fx.attribute} = {fx.value}) quarantined in the Company Master")
    return findings


# ------------------------------------------------------------------ run snapshots and comparison

def _digest(v) -> str:
    return hashlib.sha1(repr(v).encode()).hexdigest()[:12]


def take_snapshot(job_id: int, kind: str) -> int:
    with session_scope() as s:
        data = {}
        for a, f in s.query(Answer, Field).join(Field, Answer.field_id == Field.id).filter(Answer.job_id == job_id).all():
            short = a.value if isinstance(a.value, str) else (f"{len(a.value)} row(s)" if isinstance(a.value, list) else None)
            data[f.field_key] = {"status": a.status, "digest": _digest(a.value), "value": (short or "")[:200],
                                 "verdict": a.verdict, "label": f.label[:120]}
        snap = RunSnapshot(job_id=job_id, kind=kind, build=VERSION, data=data)
        s.add(snap)
        s.flush()
        return snap.id


def compare(job_id: int, a_id: int | None = None, b_id: int | None = None) -> dict:
    """Added, retained, changed, withdrawn and unresolved answers between two runs (default: the last two)."""
    with session_scope() as s:
        snaps = s.query(RunSnapshot).filter_by(job_id=job_id).order_by(RunSnapshot.id).all()
        if a_id and b_id:
            sa, sb = s.get(RunSnapshot, a_id), s.get(RunSnapshot, b_id)
        elif len(snaps) >= 2:
            sa, sb = snaps[-2], snaps[-1]
        else:
            return {"runs": [(x.id, x.kind, x.build, str(x.created_at)[:19]) for x in snaps], "rows": [], "summary": {}}
        rows, summary = [], {}
        for k in sorted(set(sa.data) | set(sb.data)):
            x, y = sa.data.get(k), sb.data.get(k)
            px = x and x["status"] in PREPARED
            py = y and y["status"] in PREPARED
            if py and not px:
                kind = "added"
            elif px and not py:
                kind = "withdrawn"
            elif px and py:
                kind = "retained" if x["digest"] == y["digest"] else "changed"
            elif y and y["status"] in SKIP:
                kind = "not applicable"
            else:
                kind = "unresolved"
            if x and x.get("verdict") == "correct" and kind in ("changed", "withdrawn"):
                kind = "VERIFIED ANSWER " + kind
            summary[kind] = summary.get(kind, 0) + 1
            rows.append({"field": k, "label": (y or x)["label"], "change": kind, "before": x["value"] if x else "",
                         "before_status": x["status"] if x else "", "after": y["value"] if y else "",
                         "after_status": y["status"] if y else ""})
        return {"runs": [(x.id, x.kind, x.build, str(x.created_at)[:19]) for x in snaps], "from": (sa.id, sa.kind, sa.build),
                "to": (sb.id, sb.kind, sb.build), "rows": rows, "summary": summary}


def comparison_xlsx(job_id: int) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    c = compare(job_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "Run comparison"
    ws.append(["From run", str(c.get("from", "")), "To run", str(c.get("to", ""))])
    for k, v in sorted((c.get("summary") or {}).items()):
        ws.append([k, v])
    ws.append([])
    ws.append(["Field ID", "Label", "Change", "Before (status)", "Before", "After (status)", "After"])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for r in c["rows"]:
        if r["change"] in ("retained", "not applicable"):
            continue
        ws.append([r["field"], r["label"], r["change"], r["before_status"], r["before"], r["after_status"], r["after"]])
    for col, w in zip("ABCDEFG", (30, 50, 22, 18, 40, 18, 40)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ benchmark accuracy worksheet

def _check(a: Answer, facts_by_id: dict) -> tuple[str, str, str]:
    """(evidence excerpt, source, automated result) — Level 1 structural and Level 2 evidence checks."""
    refs = [str(r) for r in a.source_refs or []]
    val = a.value if isinstance(a.value, str) else ""
    integ = next((t for t in reversed(a.trace or []) if t.get("step") == "integrity"), None)
    if integ and integ.get("status") == "missing_evidence":
        return "", "", "ENTITY MISMATCH withdrawn: " + (integ.get("reason") or "")[:200]
    if a.status not in PREPARED:
        return "", "", "Level 1: not prepared"
    if any(r.startswith("proposal:") for r in refs):
        return "", "Studio proposal", "Level 1: proposed — awaiting customer confirmation"
    if any(r.startswith("response:") for r in refs) and not any(r.startswith("fact:") for r in refs):
        return "", "Customer decision", "Level 2: customer decision (Level 3 confirmation)"
    if re.search(r"calculated|Average of", a.derivation or ""):
        return "", a.derivation[:200], "Level 2: deterministic calculation — check its inputs"
    for r in refs:
        if r.startswith("fact:") and r[5:].isdigit() and int(r[5:]) in facts_by_id:
            fx = facts_by_id[int(r[5:])]
            ex = fx.excerpt or ""
            src = f"document {fx.document_id} p{fx.page}" if fx.page else fx.method
            norm = lambda t: re.sub(r"[\s,]", "", (t or "").lower())  # noqa: E731
            if not ex:
                return "", src, "Level 2: no excerpt on file — check the source page"
            if val and (norm(val) in norm(ex) or norm(fx.value) in norm(ex)):
                return ex[:300], src, "Level 2: matches the evidence excerpt"
            return ex[:300], src, "Level 2: value not found verbatim in the excerpt — check"
    if any(r.startswith("doc:") for r in refs):
        return "", ", ".join(r for r in refs if r.startswith("doc:")), "Level 2: quoted from the document (verified when found)"
    if any(r.startswith("tender_fact:") for r in refs):
        return "", "Tender Master", "Level 2: tender document (quote verified)"
    return "", "", "Level 2: no evidence reference — check"


def benchmark_xlsx(job_id: int) -> bytes:
    """Answers on the seven benchmark forms (and their instances) with evidence and automated checks, plus a column for
    independent confirmation. Upload it back on the Accuracy tab: confirmed verdicts become the regression dataset."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from .form_templates import BENCHMARK_FAMILIES
    from .preparation import snapshot_facts

    with session_scope() as s:
        job = s.get(Job, job_id)
        facts_by_id = {f.id: f for f in snapshot_facts(s, job)}
        rows = (s.query(Answer, Field, Form).join(Field, Answer.field_id == Field.id).join(Form, Field.form_id == Form.id)
                .filter(Answer.job_id == job_id, Form.status == "active", Form.template_family.in_(BENCHMARK_FAMILIES))
                .order_by(Form.page_start, Form.id, Field.order).all())
        wb = Workbook()
        ws = wb.active
        ws.title = "Benchmark accuracy"
        head = ["Form", "Field ID", "Field", "Proposed answer", "Status", "Evidence excerpt", "Source", "Automated check",
                "Verdict (correct / incorrect)", "Reviewer note"]
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="17483F")
        for a, f, fm in rows:
            if a.status in SKIP:
                continue
            val = a.value if isinstance(a.value, str) else ("; ".join(" / ".join(f"{k}: {v}" for k, v in r.items()) for r in a.value)
                                                            if isinstance(a.value, list) else "")
            ex, src, res = _check(a, facts_by_id)
            ws.append([fm.code, f.field_key, f.label[:200], val[:1000], a.status, ex, src, res, a.verdict or "", ""])
        for col, w in zip("ABCDEFGHIJ", (14, 28, 44, 44, 14, 44, 24, 36, 16, 30)):
            ws.column_dimensions[col].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
