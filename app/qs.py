"""ONE STUDIO build 2: the QS engine (services/qs-boq) inside the preparation workspace.

ONE STUDIO owns rate books, workspaces, people and files; the QS engine prices. The browser never calls the engine:
every call goes through here, with the shared BOQ_API_KEY.

- Pricing runs on the worker (a large tender takes minutes); a reprice of changed lines is fast and runs inline.
- Runs are immutable in the engine; every reprice is a new QsRun linked by previous_id, so history is kept.
- Approving a run makes its total the workspace's tender price: one value, stored once as the Tender Response
  Master's "tender_price" answer (respondent "qs"), which the Form of Tender's figures and words fields read.
"""
import hashlib
import os
import re
from datetime import datetime, timezone

import httpx

from .config import settings
from .db import session_scope
from .models import Task, Document, Job, QsRun, Question, RateBook

REVIEW_STATUSES = "market,closest,none,policy"
STATUS_GROUP = {  # INTEGRATION.md colours
    "matched": "ok", "learned": "ok", "converted": "ok", "user": "ok", "fixed": "ok",
    "built_up": "derived", "scaled": "derived", "derived": "derived", "market": "market",
    "closest": "review", "policy": "review", "included": "muted", "descriptive": "muted", "none": "missing",
}
FILES = ("priced_boq.xlsx", "tender_priced.pdf", "boq_pages.pdf", "boq_review.pdf")


class QsUnavailable(RuntimeError):
    pass


def _url(path: str) -> str:
    return settings.boq_service_url.rstrip("/") + path


def _key() -> dict:
    return {"x_api_key": settings.boq_api_key} if settings.boq_api_key else {}


def _call(method: str, path: str, timeout: float = 30, **kw):
    try:
        r = httpx.request(method, _url(path), timeout=timeout, headers={"X-API-Key": settings.boq_api_key or ""}, **kw)
    except httpx.HTTPError as e:
        raise QsUnavailable(f"The QS engine is not reachable at {settings.boq_service_url} ({e.__class__.__name__})") from e
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except Exception:
            detail = r.text[:300]
        raise ValueError(f"QS engine: {detail}")
    return r


def available() -> bool:
    try:
        return _call("GET", "/health", timeout=3).json().get("ok", False)
    except Exception:
        return False


# ------------------------------------------------------------------ rate books

def regions_of(path: str) -> list[str]:
    """Region columns of a Costs Handbook workbook ('Regional Rates' sheet); [] for a single-rate library."""
    if not path.lower().endswith(".xlsx"):
        return []
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        if "Regional Rates" not in wb.sheetnames:
            return []
        head = next(wb["Regional Rates"].iter_rows(max_row=1, values_only=True))
    except Exception:
        return []
    names = [str(h).strip() if h is not None else "" for h in head]
    low = [n.lower() for n in names]
    start = low.index("unit") + 1 if "unit" in low else 5  # region columns follow the Unit column (both layouts)
    skip = re.compile(r"^(handbook page|page|notes?|cpu rate|rate|source pdf|table id)$", re.I)
    return [n for n in names[start:] if n and not skip.match(n)]


def _regions_table(path: str, regions: list[str]) -> list[tuple[str, str]]:
    """[(region column label, town)] from a Costs Handbook's 'Regions' sheet; [] when the book has none."""
    if not path or not path.lower().endswith(".xlsx") or not regions:
        return []
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        if "Regions" not in wb.sheetnames:
            return []
        table = [r for r in wb["Regions"].iter_rows(values_only=True) if r and len(r) >= 3 and r[1] and r[2]]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for _, name, towns in table:
        label = next((c for c in regions if c.lower() == str(name).lower() or f"({c.lower()})" in str(name).lower()), None)
        if label:
            out += [(label, t.strip()) for t in str(towns).split(",") if t.strip()]
    return out


def resolve_region(path: str, regions: list[str], sources: list[tuple[str, str]]) -> dict | None:
    """UX04: the rate-book region for a tender from the handbook's own Regions sheet. sources are (authority, text) in
    order of authority - the project or delivery location first (site, project location, the tender's title), the
    procuring entity's name and address as the fallback. The first authority that names a listed place decides; two
    different regions named by the same authority, or no listed place at all, is not resolved confidently and the
    customer is asked. {region, place, source, basis, confident} or None when the book has no Regions sheet."""
    table = _regions_table(path, regions)
    if not table:
        return None
    for authority, text in sources:
        hits = {}
        for label, town in table:
            m = re.search(rf"\b{re.escape(town)}\b", text or "", re.I)
            if m:
                hits.setdefault(label, (m.start(), town))
        if len(hits) == 1:
            label, (_, town) = next(iter(hits.items()))
            return dict(region=label, place=town, source=authority, confident=True,
                        basis=f"{authority} names {town}; the rate book's Regions sheet lists {town} under {label}")
        if len(hits) > 1:
            return dict(region=None, place=None, source=authority, confident=False, candidates=sorted(hits),
                        basis=f"{authority} names places in more than one rate-book region ({', '.join(f'{t} ({r})' for r, (_, t) in sorted(hits.items()))}): confirm the region")
    return dict(region=None, place=None, source=None, confident=False,
                basis="Neither the project location nor the procuring entity names a place in the rate book's Regions sheet: confirm the region")


def suggest_region(path: str, regions: list[str], texts: list[str]) -> dict | None:
    """Compatibility: texts in order of authority (the first is the project / tender title)."""
    r = resolve_region(path, regions, [(f"source {i + 1}", t) for i, t in enumerate(texts)])
    return r if r and r.get("confident") else None


def region_sources(s, job) -> list[tuple[str, str]]:
    """The tender's location statements in order of authority: project / delivery location, then the procuring entity."""
    from .models import Tender, TenderFact
    t = s.get(Tender, job.tender_id)
    f = {x.key: str(x.value or "") for x in s.query(TenderFact).filter_by(tender_id=job.tender_id)}
    project = " ".join(f.get(k, "") for k in ("site_location", "project_location", "location", "delivery_location"))
    return [("The project location", project), ("The tender's title", " ".join([t.title if t else "", f.get("tender_title", "")])),
            ("The procuring entity", " ".join([f.get("procuring_entity", ""), f.get("procuring_entity_address", "")]))]


def region_for_job(s, job, book) -> dict | None:
    return resolve_region(book.path, book.regions or [], region_sources(s, job)) if book else None


def refresh_regions(books) -> None:
    """Rate books uploaded before 1.1.2 kept a region list read by position; re-read it by heading."""
    for b in books:
        if b.path and os.path.exists(b.path):
            r = regions_of(b.path)
            if r != (b.regions or []):
                b.regions = r


def store_rate_book(org_id: int, name: str, filename: str, data: bytes) -> int:
    digest = hashlib.sha256(data).hexdigest()
    folder = os.path.join(settings.storage_dir, "rate-books", str(org_id))
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename))[:150] or "rate-book.xlsx"
    path = os.path.join(folder, f"{digest[:12]}_{safe}")
    with open(path, "wb") as f:
        f.write(data)
    with session_scope() as s:
        rb = RateBook(org_id=org_id, name=name.strip() or filename, filename=filename, path=path, sha256=digest,
                      regions=regions_of(path))
        s.add(rb)
        s.flush()
        return rb.id


# ------------------------------------------------------------------ runs

def latest_run(s, job_id: int, completed: bool = False) -> QsRun | None:
    q = s.query(QsRun).filter_by(job_id=job_id)
    if completed:
        q = q.filter_by(status="completed")
    return q.order_by(QsRun.id.desc()).first()


def approved_run(s, job_id: int) -> QsRun | None:
    return s.query(QsRun).filter(QsRun.job_id == job_id, QsRun.approved_at.isnot(None)).order_by(QsRun.approved_at.desc()).first()


class AlreadyPricing(ValueError):
    pass


def reconcile_runs(s, job_id: int | None = None) -> int:
    """A pricing run is 'pending' or 'running' only while its task is: when the task failed, was lost or finished
    without saving, the run says so (failed, with the reason) instead of showing 'pricing' for ever. Returns the number
    of runs corrected."""
    q = s.query(QsRun).filter(QsRun.status.in_(["pending", "running"]))
    if job_id:
        q = q.filter(QsRun.job_id == job_id)
    fixed = 0
    for run in q.all():
        tasks = [t for t in s.query(Task).filter(Task.job_id == run.job_id, Task.kind == "qs_price").order_by(Task.id.desc()).limit(50)
                 if (t.payload or {}).get("run_id") == run.id]
        t = tasks[0] if tasks else None
        if t is not None and t.status in ("pending", "running"):
            if t.status == "pending" and t.attempts and run.status == "running":
                run.status = "pending"  # waiting to be retried
            continue
        if t is not None and t.status == "completed" and run.status != "completed":
            run.status, run.error = "failed", "The pricing step finished without saving a result: price again"
        elif t is None:
            run.status, run.error = "failed", "No pricing step exists for this run (it was lost): price again"
        elif t.status in ("failed", "blocked_budget"):
            last = (t.error or "").strip().splitlines()[0] if t.error else ""
            run.status, run.error = "failed", f"Pricing stopped after {t.attempts} attempt(s): {last[:240] or 'see the task log'}"
        else:
            continue
        fixed += 1
    return fixed


def start_pricing(job_id: int, rate_book_id: int, region: str | None, document_id: int, user: str | None,
                  policy: dict | None = None) -> int:
    from .preparation import enqueue
    with session_scope() as s:
        reconcile_runs(s, job_id)
        busy = s.query(QsRun).filter(QsRun.job_id == job_id, QsRun.status.in_(["pending", "running"])).order_by(QsRun.id.desc()).first()
        if busy:  # one pricing at a time per tender: a second request never starts a duplicate
            raise AlreadyPricing(f"Pricing run {busy.id} is already in progress for this tender")
    with session_scope() as s:
        run = QsRun(job_id=job_id, rate_book_id=rate_book_id, region=region or None, document_id=document_id,
                    created_by=user, action="price")
        s.add(run)
        s.flush()
        enqueue(s, "qs_price", job_id, {"run_id": run.id, "policy": policy or {}})
        return run.id


def _apply(run: QsRun, answer: dict) -> None:
    summ = answer.get("summary") or {}
    run.service_id, run.summary, run.total = answer["id"], summ, summ.get("total")
    run.needs_qs, run.status, run.error = answer.get("needs_qs", 0), "completed", None


def price_task(task, progress=None) -> dict:
    """Worker: send the tender document and the rate book to the QS engine."""
    run_id = task.payload["run_id"]
    with session_scope() as s:
        run = s.get(QsRun, run_id)
        doc, rb = s.get(Document, run.document_id), s.get(RateBook, run.rate_book_id)
        run.status = "running"
        doc_path, doc_name, rb_path, rb_name, region = doc.path, doc.filename, rb.path, rb.filename, run.region
    if progress:
        size = os.path.getsize(doc_path) if os.path.exists(doc_path) else 0
        progress(f"Sending the tender ({size // 1024:,} KB) and the rate book{f' ({region} rates)' if region else ''} to the QS engine")
    import json as _json
    data = {"region": region} if region else {}
    if task.payload.get("policy"):
        data["policy"] = _json.dumps(task.payload["policy"])
    try:
        if progress:
            progress("QS engine: reading the bills, matching each line to the rate book and reconciling the totals")
        with open(doc_path, "rb") as d, open(rb_path, "rb") as r:
            ans = _call("POST", "/v1/boq/price", timeout=1800, data={**data, **_key()},
                        files={"tender_pdf": (doc_name, d, "application/pdf"), "rate_library": (rb_name, r)}).json()
    except ValueError as e:  # the engine refused (not a PDF, no BoQ, bad rate book): no point retrying
        with session_scope() as s:
            run = s.get(QsRun, run_id)
            run.status, run.error = "failed", str(e)
        return {"failed": str(e)}
    except QsUnavailable as e:
        with session_scope() as s:
            s.get(QsRun, run_id).error = str(e)
        raise  # the worker retries
    if progress:
        progress("Saving the priced bill")
    with session_scope() as s:
        run = s.get(QsRun, run_id)
        _apply(run, ans)
        # COM09: the Commercial Agent takes over the unresolved lines (existing intelligence first; research only when the
        # workspace authorises it) - in Studio and Your Office alike, on the worker, without a browser
        from .preparation import enqueue
        enqueue(s, "commercial_intel", run.job_id, {})
    return {"total": ans["summary"].get("total")}


def reprice(job_id: int, overrides: dict, user: str | None) -> int:
    """QS decisions on the latest completed run: a new run (fast: only changed lines are re-priced)."""
    with session_scope() as s:
        prev = latest_run(s, job_id, completed=True)
        if not prev:
            raise ValueError("Price the BoQ first")
        base = dict(prev_id=prev.id, service_id=prev.service_id, rb=prev.rate_book_id, region=prev.region, doc=prev.document_id)
    import json
    ans = _call("POST", f"/v1/boq/{base['service_id']}/reprice", timeout=600,
                data={"rate_overrides": json.dumps(overrides), "remember": "true", **_key()}).json()
    with session_scope() as s:
        run = QsRun(job_id=job_id, previous_id=base["prev_id"], rate_book_id=base["rb"], region=base["region"],
                    document_id=base["doc"], action="reprice", overrides=overrides, created_by=user)
        _apply(run, ans)
        s.add(run)
        s.flush()
        return run.id


def items(service_id: str, status: str | None = None) -> list[dict]:
    params = {"status": status} if status else {}
    return _call("GET", f"/v1/boq/{service_id}/items", params=params, timeout=60).json()["items"]


def at_stake(it: dict) -> float:
    """Money riding on a line's QS decision: its amount, or for an unpriced line, quantity x the nearest rate-book
    alternative (an order of magnitude, shown as an estimate)."""
    if it.get("amount"):
        return float(it["amount"])
    alts = it.get("alternatives") or []
    try:
        return float(it.get("qty") or 0) * float(alts[0]["rate"]) if alts else 0.0
    except (TypeError, ValueError, KeyError):
        return 0.0


def sort_lines(lines: list[dict], order: str) -> list[dict]:
    for it in lines:
        it["_stake"] = at_stake(it)
        it["_stake_est"] = not it.get("amount") and it["_stake"] > 0
    if order == "stake":
        return sorted(lines, key=lambda i: -i["_stake"])
    return lines


def file_stream(service_id: str, name: str):
    if name not in FILES:
        raise ValueError("Unknown file")
    r = _call("GET", f"/v1/boq/{service_id}/files/{name}", timeout=600)
    return r.content, r.headers.get("content-type", "application/octet-stream")


# ------------------------------------------------------------------ approval → tender price

def format_kes(total: float) -> str:
    return f"KES {total:,.2f}"


def approve(job_id: int, run_id: int, user: str | None, resolutions: dict | None = None) -> str:
    """Make this run's total the workspace's tender price. Only the latest completed run, only with every line
    priced (no 'none' lines) and only when the engine's reconciliation has no critical or blocking finding left.
    resolutions: {finding code: note} - the QS's explicit, recorded resolution of a resolvable hierarchy finding
    (a grand-summary line with no pages, a name disagreement...). Returns the price as recorded."""
    from .catalogue import DECISIONS
    from .preparation import _add_question, submit_responses
    with session_scope() as s:
        run = s.get(QsRun, run_id)
        latest = latest_run(s, job_id, completed=True)
        if not run or run.job_id != job_id or run.status != "completed":
            raise ValueError("Only a completed pricing run can be approved")
        if latest.id != run.id:
            raise ValueError("A newer pricing run exists — approve the latest run")
        unpriced = (run.summary.get("by_status") or {}).get("none", 0)
        if unpriced:
            raise ValueError(f"{unpriced} BoQ line(s) have no rate yet. Give each a rate before approving the total.")
        if run.total is None:
            raise ValueError("This run has no total")
        resolutions = {k: str(v).strip() for k, v in (resolutions or {}).items() if k in RESOLVABLE and str(v or "").strip()}
        stop = approval_blockers(run, resolutions)
        if stop:
            raise ValueError("The bill does not reconcile: " + "; ".join(stop[:4]) + (f" (+{len(stop) - 4} more)" if len(stop) > 4 else ""))
        value = format_kes(run.total)
        q = s.query(Question).filter_by(job_id=job_id, question_key="tender_price").first()
        if q is None:
            q = _add_question(s, job_id, "tender_price", DECISIONS["tender_price"]["stage"], DECISIONS["tender_price"])
        qid = q.id
        run.approved_at, run.approved_by = datetime.now(timezone.utc), user
        if resolutions:
            run.summary = dict(run.summary or {}, resolutions={k: dict(note=v, by=user, at=run.approved_at.isoformat()) for k, v in resolutions.items()})
    submit_responses(job_id, {qid: value}, respondent="qs")
    return value


# hierarchy findings a QS may resolve explicitly at approval (mirrors services/qs-boq structure.RESOLVABLE); never a
# priced descriptive row, a changed employer's sum, VAT counted twice, rows carried to no bill or bills not adding up
RESOLVABLE = {"summary_name_mismatch", "summary_line_without_bill", "section_not_in_summary", "no_grand_summary", "tax_not_stated",
              "qs_reclassified"}


def approval_blockers(run: QsRun, resolutions: dict | None = None) -> list[str]:
    """Critical and blocking findings of the engine's reconciliation (studio.boq-reconciliation.v1) for this run:
    descriptive rows priced, employer's sums changed, VAT treatment contradicting the tender, rows carried to no
    grand-summary bill, bills not adding up to the grand summary, grand-summary lines without pages. A run priced
    before reconciliation existed cannot be approved: it is re-priced first. The run's total is the reconciled total."""
    summ = run.summary or {}
    rec = summ.get("reconciliation")
    if not rec:
        return ["this run was priced before the bill was reconciled: re-price it (Pricing tab) so its totals are checked"]
    done = set(resolutions or {}) | set(summ.get("resolutions") or {})
    return [f["detail"] for f in rec.get("findings") or [] if f.get("severity") in ("critical", "blocking")
            and f.get("code") != "unpriced_payable"  # unpriced lines: reported above, with the count
            and not (f.get("code") in RESOLVABLE and f.get("code") in done)]


def grand_summary(run: QsRun | None, approved: QsRun | None = None) -> dict | None:
    """The structured grand summary of a priced run, in the tender's own structure, for the Composer and the
    commitments record: bills (number, text as printed, amount), subtotal, VAT treatment and amount, the total carried
    to the Form of Tender, reconciliation state and the run it rests on. None before pricing."""
    if run is None:
        return None
    summ = run.summary or {}
    rec = summ.get("reconciliation") or {}
    blockers = approval_blockers(run)
    unpriced = (summ.get("by_status") or {}).get("none", 0)
    return dict(schema="studio.grand-summary.v1", run_id=run.id, approved=bool(approved and approved.id == run.id),
                bills=rec.get("summary_bills") or [], subtotal=summ.get("subtotal", run.total), additions=summ.get("additions") or [],
                tax=summ.get("tax"),
                tax_rate=summ.get("tax_rate"), tax_treatment=summ.get("tax_treatment") or "not_stated", total=run.total,
                line_sum=summ.get("line_sum"), reconciled=bool(rec) and not blockers and not unpriced,
                blockers=blockers + ([f"{unpriced} line(s) have no rate"] if unpriced else []),
                findings=rec.get("findings") or [], resolutions=summ.get("resolutions") or {})


def stale_approval(s, job_id: int) -> bool:
    """True when the approved price is not the latest pricing run's total (the QS repriced since approving)."""
    a, latest = approved_run(s, job_id), latest_run(s, job_id, completed=True)
    return bool(a and latest and latest.id != a.id)   # bound to the revision, not to an equal total


def tender_pdfs(s, job: Job) -> list[Document]:
    docs = s.query(Document).filter_by(owner_type="tender", owner_id=job.tender_id).all()
    pdfs = [d for d in docs if d.filename.lower().endswith(".pdf")]
    return sorted(pdfs, key=lambda d: -(d.page_count or 0))  # the full tender (largest) first


# ------------------------------------------------------------------ the structural bill (no pricing)
NEVER_WORK = ("descriptive", "instruction")


def boq_document(s, job: Job, require_bill: bool = False) -> Document | None:
    """The tender document that holds the bills: the Tender Master's BoQ section, else the tender PDF whose text
    reads most like a bill. require_bill: only a document that the Tender Master or its text marks as a bill."""
    from .models import Tender
    t = s.get(Tender, job.tender_id)
    for x in (t.sections or []) if t else []:
        if x.get("section_type") == "boq" and x.get("document_id"):
            d = s.get(Document, x["document_id"])
            if d is not None and d.owner_type == "tender" and d.owner_id == job.tender_id:
                return d
    def billness(d):
        pages = d.pages or []
        if not pages and d.path and os.path.isfile(d.path):
            try:  # not extracted yet: the file's own text (local and fast; no engine call)
                import pymupdf as fitz
                with fitz.open(d.path) as pdf:
                    pages = [pdf[i].get_text() for i in range(min(len(pdf), 400))]
            except Exception:  # noqa: BLE001
                pages = []
        text = " ".join(pages[:400])
        return len(re.findall(r"bills?\s+of\s+quantities|\bbill\s+no\b|carried\s+to\s+(?:collection|summary)|"
                              r"\bqty\b.{0,40}\brate\b|grand\s+summary", text, re.I))
    pdfs = [d for d in tender_pdfs(s, job) if d.path and os.path.isfile(d.path) and os.path.getsize(d.path) > 0]
    pdfs.sort(key=lambda d: (-billness(d), -(d.page_count or 0)))
    if require_bill:
        pdfs = [d for d in pdfs if billness(d)]
    return pdfs[0] if pdfs else None


def _structure_cache(sha: str) -> str:
    d = os.path.join(settings.storage_dir, "qs-structure")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{sha}.json")


def structural_boq(s, job: Job, fetch: bool = True) -> dict | None:
    """The tender's bill read by the QS engine without pricing: every row with its class (payable, employer's sum,
    descriptive...), the bills in the tender's order, the grand summary and its VAT treatment.
    The same reader as pricing, so item ids match a later priced run. Cached by the document's hash.
    fetch=False reads the cache only (never calls the engine)."""
    import json as _json
    doc = boq_document(s, job)
    if doc is None:
        return None
    path = _structure_cache(doc.sha256)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
    elif not fetch:
        return None
    else:
        with open(doc.path, "rb") as f:
            data = _call("POST", "/v1/boq/extract", timeout=900, data=_key(),
                         files={"tender_pdf": (doc.filename, f, "application/pdf")}).json()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    return dict(data, document_id=doc.id, sha256=doc.sha256, filename=doc.filename)

