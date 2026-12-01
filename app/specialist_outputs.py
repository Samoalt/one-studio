"""Specialist outputs for the Draft Production Manifest (Draft Factory, specialist stream).

The structural bill, the priced bill and its reconciliation, the grand summary and each technical proposal
document, described in the shared producer interface (docs/draft-factory/ENGINEERING_CONTRACT.md):

  output_id        stable and job-scoped ("job12:qs:boq-structure", "job12:technical:programme")
  requirement_keys the Tender Master requirement rows the output answers (many-to-many)
  producer         qs | technical
  source           record ids and revisions the output rests on
  dependencies     other output ids it needs
  state            missing | proposed | blocked | external | unverified | ready
  artifact_key     the key the Submission Composer gives the rendered part (sections[...][n]["key"]), or None
  content_hash     sha256 of the structured content, so a change is detectable without rendering

Structured data is exposed separately from rendering (data=...); nothing here renders, prices or approves.
Read-only: it never calls the QS engine unless fetch=True.
"""
import hashlib
import json
import re

from . import qs
from . import technical as eng
from . import technical_studio as ts
from .db import session_scope
from .models import Company, Criterion, Job, Tender

SCHEMA = "studio.specialist-outputs.v1"
STATES = ("missing", "proposed", "blocked", "external", "unverified", "ready", "not_applicable")


def _hash(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def _requirements(assessment) -> dict:
    """Requirement rows by the workflow that answers them (pricing, technical), with the technical documents a row
    names. assessment: evidence_intel.assess(...) result (passed in so this module adds no second assessment)."""
    rows = {"pricing": [], "technical": {}}
    for r in (assessment or {}).get("rows") or []:
        wf = (r.get("clause") or {}).get("workflow") or r.get("workflow")
        text = f"{r.get('label') or ''} {r.get('text') or ''}"
        if wf == "pricing":
            rows["pricing"].append(r["key"])
        if wf == "technical" or r.get("category") == "technical":
            docs = [k for k, rx in ts.DOC_PATTERNS.items() if re.search(rx, text, re.I)] or ["methodology", "programme"]
            for k in docs:
                rows["technical"].setdefault(k, []).append(r["key"])
    return rows


def outputs(job_id: int, org_id: int, assessment: dict | None = None, fetch: bool = False) -> dict:
    with session_scope() as s:
        job = s.get(Job, job_id)
        company = s.get(Company, job.company_id) if job else None
        tender = s.get(Tender, job.tender_id) if job else None
        # the same isolation rule as the submission and technical services: the company and the tender are the org's
        if not company or not tender or company.org_id != org_id or tender.org_id != org_id:
            raise LookupError("Workspace not found")
        req = _requirements(assessment)
        out = []

        def add(producer, key, title, state, source, deps=(), artifact=None, data=None, requirements=(), why=None):
            assert state in STATES, state
            out.append(dict(output_id=f"job{job_id}:{producer}:{key}", producer=producer, title=title, state=state,
                            requirement_keys=list(dict.fromkeys(requirements)), source=source,
                            dependencies=[f"job{job_id}:{d}" for d in deps], artifact_key=artifact,
                            content_hash=_hash(data) if data is not None else None, why=why, data=data))

        run, approved = qs.latest_run(s, job_id, completed=True), qs.approved_run(s, job_id)
        # ---------------------------------------------------------------- the structural bill
        try:
            st = qs.structural_boq(s, job, fetch=fetch)
        except Exception as e:  # noqa: BLE001  (engine not reachable: reported, never invented)
            st, err = None, str(e)
        else:
            err = None
        doc = qs.boq_document(s, job)
        if not st and run and (run.summary or {}).get("reconciliation"):
            # no structural read cached, but the priced run carries the bill's reconciled structure
            r0 = run.summary["reconciliation"]
            st = dict(document_id=run.document_id, sha256=None, structure=dict(schema="studio.boq-structure.v1", source=f"priced run {run.id}",
                                                                                 summary_bills=r0.get("summary_bills") or []))
        if st:
            struct = st.get("structure") or {}
            add("qs", "boq-structure", "Structural bill of quantities", "ready",
                dict(document_id=st["document_id"], sha256=st["sha256"]), data=struct, requirements=req["pricing"],
                why=f"{struct.get('payable', 0)} payable rows, {struct.get('never_priced', 0)} descriptive rows never priced, "
                    f"{len(struct.get('bills') or [])} bills")
        else:
            add("qs", "boq-structure", "Structural bill of quantities", "missing",
                dict(document_id=doc.id if doc else None), requirements=req["pricing"],
                why=err or ("Not read yet" if doc else "No bill of quantities found in the tender documents"))

        # ---------------------------------------------------------------- the priced bill and its reconciliation
        # the reconciliation stored with the run (fetch-independent): its blocking findings decide the state
        gsum = qs.grand_summary(run, approved)
        rec = (run.summary or {}).get("reconciliation") if run else None
        if fetch and run and run.service_id:
            try:
                rec = qs._call("GET", f"/v1/boq/{run.service_id}", timeout=60).json().get("reconciliation") or rec
            except Exception:  # noqa: BLE001  (the stored record stands)
                pass
        if not run:
            state, why = "missing", "Not priced yet"
        elif gsum["blockers"]:
            state, why = "blocked", "; ".join(gsum["blockers"])[:300]
        elif approved and approved.id == run.id:
            state, why = "ready", f"Approved: KES {run.total:,.2f}" if run.total else "Approved"
        else:
            state, why = "proposed", "Priced and reconciled, not approved" + (f": KES {run.total:,.2f}" if run.total else "")
        priced = dict(run_id=run.id if run else None, service_id=run.service_id if run else None, total=run.total if run else None,
                      approved_run_id=approved.id if approved else None, reconciliation=rec)
        add("qs", "boq-priced", "Priced bill of quantities", state, dict(run_id=priced["run_id"], approved_run_id=priced["approved_run_id"]),
            deps=["qs:boq-structure"], artifact="priced-boq", data=priced if run else None, requirements=req["pricing"], why=why)
        add("qs", "boq-grand-summary", "Grand summary", "missing" if not run else state,
            dict(run_id=priced["run_id"]), deps=["qs:boq-priced"], artifact="boq-grand-summary",
            data=gsum, requirements=req["pricing"], why=why if run else "Follows the priced bill")

        # ---------------------------------------------------------------- technical proposal documents
        row = ts.latest(s, job_id)
        model = (row.model if row else None) or {}
        result = (row.result if row else None) or {}
        docs = dict(model.get("documents") or {})
        have = {"method-statements": bool(model.get("activities")), "programme": bool(result.get("schedule")),
                "resources": bool(model.get("activities"))}
        wanted = set(ts.CORE_DOCUMENTS) | {"programme", "resources"} | set(req["technical"])
        # applicability (C04): a supply or services tender plans only the documents it calls for
        from . import technical_scope as tsc
        try:
            tctx = ts.context(s, job_id, org_id)
        except Exception:  # noqa: BLE001  (engine unreachable: reported, not invented)
            tctx = None
        applic = tsc.applicability(tctx) if tctx is not None else None
        if applic and applic["kind"] != "works":
            wanted = (set(applic["documents"]) | set(req["technical"])) & (set(eng.DOCUMENTS) | {"programme"})
            wanted -= set(applic["not_applicable"])
        for k in ["methodology", "method-statements", "programme", "mobilisation", "organisation", "resources",
                  *[x for x in eng.DOCUMENTS if x not in ("methodology", "programme", "mobilisation", "organisation", "resources")]]:
            if k not in wanted and (k != "method-statements" or (applic and applic["kind"] != "works")):
                continue
            title = "Method statements by work package" if k == "method-statements" else eng.DOCUMENTS.get(k, k)
            present = have.get(k) if k in have else bool(str(docs.get(k) or "").strip())
            if not row or not present:
                state, why = "missing", "Not drafted yet" if not row else "Not in the current proposal"
            elif row.state == "approved":
                state, why = "ready", f"Approved revision {row.revision}"
            else:
                state, why = "proposed", f"Draft revision {row.revision}: review and approve"
            content = (result.get("schedule") if k == "programme" else model.get("activities") if k in ("method-statements", "resources")
                       else docs.get(k))
            add("technical", k, title, state, dict(technical_revision=row.revision if row else None, state=row.state if row else None),
                deps=["qs:boq-structure"], artifact=f"technical-{k}", data=content if present else None,
                requirements=req["technical"].get(k, []), why=why)
        # ---------------------------------------------------------------- technical scope (C04): applicability, trades, long-lead items
        if tctx is not None:
            scope = tsc.package(tctx, model, result)
            add("technical", "scope", "Technical scope (applicability, specialist trades, long-lead items, resources)",
                "proposed" if tctx.get("boq") else "missing", dict(technical_revision=row.revision if row else None),
                deps=["qs:boq-structure"], data=scope, requirements=[k for v in req["technical"].values() for k in v],
                why=f"{scope['applicability']['kind']}: {len(scope['disciplines'])} specialist trade(s), {len(scope['procurement'])} long-lead item(s)")
            add("technical", "gantt", "Programme bar chart", "missing" if not result.get("schedule") else
                ("ready" if row and row.state == "approved" else "proposed"), dict(technical_revision=row.revision if row else None),
                deps=[f"technical:programme"], artifact="technical-gantt", data=scope["programme"],
                requirements=req["technical"].get("programme", []), why=None if result.get("schedule") else "No programme yet")
        # ---------------------------------------------------------------- the canonical tender commitments (C02)
        from . import commitments as cm
        items = cm.build(s, job, assessment)
        settled = [x for x in items if x["key"] in ("tender_sum", "amount_in_words", "tender_validity", "security_amount",
                                                       "security_validity", "completion_period")]
        open_ = [x for x in settled if x["status"] in ("unresolved", "conflicting")]
        add("commitments", "tender-commitments", "Tender commitments", "blocked" if any(x["status"] == "conflicting" for x in settled)
            else "proposed" if open_ or any(x["status"] == "proposed" for x in settled) else "ready",
            dict(schema=cm.SCHEMA), deps=["qs:boq-priced", "technical:programme"], data=dict(schema=cm.SCHEMA, commitments=items),
            requirements=[k for x in items for k in x["requirements"]],
            why="; ".join(f"{x['label']}: {x['status']}" for x in open_)[:300] or None)
        # ---------------------------------------------------------------- the canonical financial matrix (C03)
        from . import financials as fin
        fa = fin.assess(s, job)
        fin_req = [r["key"] for r in (assessment or {}).get("rows") or [] if r.get("category") == "financial"]
        add("financial", "financial-matrix", "Financial matrix", "blocked" if fa["blocking"] else ("ready" if fa["matrix"]["periods"] else "missing"),
            dict(company_id=job.company_id, sha256=fa["matrix"]["sha256"]), data=fa, requirements=fin_req,
            why="; ".join(f["detail"] for f in fa["blocking"])[:300] or (None if fa["matrix"]["periods"] else "No financial statements on file"))
        for fam in ("FIN-3.1", "FIN-3.2", "FIN-3.3", "FIN-3.4"):
            sch = fin.schedule(fa, fam)
            withheld = sum(1 for cells in (sch.get("rows") or {}).values() if isinstance(cells, list) for c in cells if c.get("state") == "withheld") \
                if isinstance(sch.get("rows"), dict) else 0
            add("financial", fam.lower(), f"{fam} data", "blocked" if withheld or (fam == "FIN-3.2" and sch.get("withheld_reason")) else
                "ready" if fa["matrix"]["periods"] else "missing", dict(company_id=job.company_id), deps=["financial:financial-matrix"],
                data=sch, requirements=fin_req, why=(f"{withheld} figure(s) withheld" if withheld else sch.get("withheld_reason")))
        # ---------------------------------------------------------------- specialist documents (C06): editable, placed by the Composer
        from .specialist_docs import TITLES
        ids = {o["output_id"].split(":", 1)[1]: o for o in out}
        docs_src = {"grand-summary": "qs:boq-grand-summary", "fin-3.1": "financial:fin-3.1", "fin-3.2": "financial:fin-3.2",
                    "procurement": "technical:scope", "resources": "technical:scope", "risk-register": "commitments:tender-commitments",
                    "equipment-deployment": "technical:scope"}
        # where each document goes (I04/E1): in the volume, editable beside it, or internal review only
        placement = {"procurement": "volume", "equipment-deployment": "volume", "grand-summary": "editable", "resources": "editable",
                     "fin-3.1": "internal", "fin-3.2": "internal", "risk-register": "internal"}
        for k, dep in docs_src.items():
            base = ids.get(dep)
            if base is None:
                continue
            state_, why_ = base["state"] if base["state"] != "blocked" else "proposed", f"Word document from {dep}; GET /jobs/{job_id}/specialist/{k}.docx"
            scope_ = base.get("data") if isinstance(base.get("data"), dict) else {}
            if k == "procurement" and scope_ and not scope_.get("procurement"):
                state_, why_ = "not_applicable", "No long-lead items in the bill: no procurement schedule is placed"
            if k == "equipment-deployment" and scope_ and not scope_.get("deployment"):
                need = [c.subject for c in s.query(Criterion).filter_by(tender_id=job.tender_id, category="equipment")]
                state_, why_ = ("external", f"The tender requires {', '.join(need)}, but no work package allocates it: allocate it in the "
                                "technical proposal or state why the works do not use it") if need else \
                    ("not_applicable", "No equipment is allocated to the work packages and the tender requires none")
            add("documents", k, TITLES[k], state_, dict(record=f"job{job_id}:{dep}"),
                deps=[dep], artifact=f"specialist-{k}" if placement[k] == "volume" else None, data=None, requirements=base["requirement_keys"],
                why=why_)
            out[-1]["placement"] = placement[k]
        return dict(schema=SCHEMA, job_id=job_id, outputs=out,
                    counts={k: sum(1 for o in out if o["state"] == k) for k in STATES})
