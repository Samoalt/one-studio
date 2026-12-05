"""UX09 - intelligent customer decisions: the typed decision contract over the existing Question / Response records.

Not a second questionnaire: every decision is a Question of the workspace (or the decision catalogue's entry for it),
every answer a Response revision written through preparation.submit_responses, every commitment read back by the
canonical commitment register (commitments.py), the forms (preparation resolvers), the Technical Agent's context and
the evidence register. This module adds what a customer needs to answer well and what Studio needs to answer once:

    contract(s)      the typed decision - stable id, requirement and source references, responsible agent, the options
                     the tender actually permits, an evidence-backed recommendation with its sources (and the competing
                     values when evidence conflicts), validation, dependencies, blocking class, answer history,
                     downstream consumers and the decision state
    answer()         validates a typed answer, keeps the plain backwards-compatible value, stores the structure in
                     Response.detail and requires explicit confirmation for legally significant declarations
    bulk actions     commit all nominated personnel, commit all required equipment, select the recommended or all
                     applicable projects - one confirmation, individual overrides kept
    nominate()       a new person for a role: linked to the Company Master as a provisional nomination (a name alone is
                     never a verified qualification), with an optional CV read by the existing company ingestion
    add_project()    a project the records do not hold yet: unverified until its evidence is read

Deterministic: building, showing and confirming decisions never calls a model.
"""
import re
from datetime import datetime, timezone

from . import binding, matching
from .catalogue import DECISIONS, FINANCING, SOURCING, TIME_COMMITMENT, TYPED
from .db import session_scope
from .models import Company, CompanyFact, Document, Job, Project, Question, QuestionDependency, Response, Tender

STATES = {
    "outstanding": "Outstanding", "recommended": "Recommended — confirm or change", "answered": "Answered",
    "provisionally_committed": "Provisionally committed", "evidence_outstanding": "Answered — evidence outstanding",
    "confirmed": "Confirmed", "requires_review": "Requires professional review", "superseded": "Superseded",
    "not_applicable": "Not applicable", "deferred": "Deferred — nominate later",
}
OPEN = ("outstanding", "recommended", "requires_review", "deferred")
NONE_RX = re.compile(r"^\s*(no|none|nil|n/?a|not applicable|none declared|no\.?)\s*\.?\s*$", re.I)
YES_RX = re.compile(r"^\s*(yes|y|true|attended)\s*\.?\s*$", re.I)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base(key: str) -> str:
    return (key or "").split(":")[0]


def spec(key: str) -> dict:
    base = _base(key)
    t = dict(TYPED.get(base) or {})
    cat = DECISIONS.get(base) or {}
    if not t:  # a tender-specific question: free text is genuinely necessary (the tender asks it in its own words)
        t = dict(response="text", agent="Company Intelligence", consumers=["the forms that ask it"], blocking="release")
    t.setdefault("legal", False)
    t["authority"] = cat.get("authority", "confirmation")
    return t


# ------------------------------------------------------------------ durations
def construction_period(tf: dict) -> dict | None:
    """The contractual construction period from the tender: {'days', 'basis', 'text', 'page'} (months as 30 days, weeks as
    7, the basis as the tender states it)."""
    f = tf.get("max_completion_period")
    if not f:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*\(?[a-z\s]*\)?\s*(calendar\s+|working\s+)?(days?|weeks?|months?|years?)", f.value or "", re.I)
    if not m:
        return dict(days=None, basis=None, text=f.value, page=f.page, fact=f.id)
    n, unit = float(m.group(1)), m.group(3).lower()
    days = n * {"d": 1, "w": 7, "m": 30, "y": 365}[unit[0]]
    basis = "working" if (m.group(2) or "").lower().startswith("working") else "calendar"
    return dict(days=int(days), basis=basis, text=f.value, page=f.page, fact=f.id)


def parse_commitment(text: str, construction: dict | None) -> tuple[dict, bool]:
    """A historical free-text commitment ('Full contract duration; Full time') as a structured one. Returns
    (commitment, certain): anything it cannot read with certainty stays unverified for targeted reconfirmation."""
    t = str(text or "")
    dur, _, tim = t.partition(";")
    out, certain = dict(appointment=dict(mode="full_contract"), time=dict(mode="full_time")), True
    if re.search(r"full\s*(contract|duration|period)|contract\s+(duration|period)|entire|whole", dur, re.I):
        out["appointment"] = dict(mode="full_contract")
    elif (m := re.search(r"(\d+)\s*(calendar|working)?\s*(days?|weeks?|months?)", dur, re.I)):
        n = int(m.group(1)) * {"d": 1, "w": 7, "m": 30}[m.group(3)[0].lower()]
        out["appointment"] = dict(mode="custom", days=n, basis=(m.group(2) or "calendar").lower())
    else:
        certain = False
    if re.search(r"full[\s-]*time", tim or t, re.I):
        out["time"] = dict(mode="full_time")
    elif (m := re.search(r"part[\s-]*time(?:[^0-9]{0,20}(\d{1,3})\s*%)?", tim or t, re.I)):
        out["time"] = dict(mode="part_time", pct=int(m.group(1)) if m.group(1) else None)
    else:
        certain = False
    return out, certain


def commitment_text(c: dict, construction: dict | None) -> tuple[str, str]:
    """(duration of appointment, time commitment) in the words the forms print."""
    a, t = c.get("appointment") or {}, c.get("time") or {}
    if a.get("mode") == "custom" and a.get("days"):
        dur = f"{a['days']} {a.get('basis') or 'calendar'} days"
    elif construction and construction.get("days"):
        dur = f"Full contract duration ({construction['days']} {construction.get('basis') or 'calendar'} days)"
    else:
        dur = "Full contract duration"
    if t.get("mode") == "part_time":
        tim = "Part time" + (f" ({t['pct']}%)" if t.get("pct") else "")
    elif t.get("mode") == "custom":
        tim = t.get("schedule") or "As scheduled"
    else:
        tim = "Full time"
    return dur, tim


# ------------------------------------------------------------------ the context one view is built from
class Ctx:
    """Everything the contracts of one workspace are built from, read once."""

    def __init__(self, s, job: Job):
        from . import preparation as prep
        from .criteria import criteria_for
        self.s, self.job = s, job
        self.company = s.get(Company, job.company_id)
        self.tender = s.get(Tender, job.tender_id)
        self.facts = prep.snapshot_facts(s, job)
        self.tf = prep.tender_facts(s, job.tender_id)
        self.crits = criteria_for(s, job.tender_id)
        self.responses = prep.latest_responses(s, job.id)
        self.questions = {q.question_key: q for q in s.query(Question).filter_by(job_id=job.id).order_by(Question.id)}
        self.history: dict = {}
        for r in s.query(Response).filter_by(job_id=job.id).order_by(Response.revision, Response.id):
            self.history.setdefault(r.question_key, []).append(r)
        title = self.tf["tender_title"].value if "tender_title" in self.tf else (self.tender.title if self.tender else "")
        self.props, self.assess = prep.build_proposals(self.facts, self.tf, self.crits, self.responses, title, job.tender_id)
        self.roles = prep.required_roles(self.tf, self.crits, job.tender_id)
        self.construction = construction_period(self.tf)
        self.cv_docs = {d.id for d in s.query(Document).filter(Document.owner_type.in_(["company", "company_section"]),
                                                               Document.owner_id == job.company_id, Document.doc_type == "cv")}
        self.lots = [x for x in prep.split_list(self.tf["lots"].value)] if "lots" in self.tf else []
        lr = self.responses.get("lots")
        self.lots_selected = list(lr.value if lr and isinstance(lr.value, list) else [])
        try:
            from . import clarifications
            self.clarifications = clarifications.for_tender(s, job.tender_id)
        except Exception:  # noqa: BLE001
            self.clarifications = []
        self._evidence = None

    def evidence(self) -> dict:
        """The evidence register (Examiner's view), read once and only when a decision needs it."""
        if self._evidence is None:
            try:
                from . import evidence_intel as ei
                self._evidence = ei.assess(self.job.id, self.company.org_id)
            except Exception:  # noqa: BLE001 - a register that cannot be read leaves evidence 'not assessed', never 'met'
                self._evidence = {"rows": []}
        return self._evidence

    def answer(self, key):
        return self.responses.get(key)

    def nominated(self) -> dict:
        """role key -> (name, provisional?) for every role with a person: confirmed answers first, Studio proposals after."""
        out = {}
        for k, r in self.responses.items():
            if k.startswith("key_personnel:") and str(r.value or "").strip():
                out[k] = dict(name=str(r.value), confirmed=True, provisional=bool((r.detail or {}).get("nomination") == "new"))
        for k, p in self.props.items():
            if k.startswith("key_personnel:") and k not in out:
                out[k] = dict(name=str(p.value), confirmed=False, provisional=False)
        return out


# ------------------------------------------------------------------ interpretation of historical answers
def interpret(key: str, r: Response | None, ctx: Ctx | None = None) -> dict | None:
    """The structured reading of an answer. New answers carry their structure (Response.detail); historical ones are
    read safely: 'Yes' becomes a boolean, 'Full time' a structured commitment, one selected project a selection of one.
    Anything uncertain stays unverified and asks for targeted reconfirmation - free text never becomes a verified fact."""
    if r is None:
        return None
    d = dict(r.detail) if isinstance(getattr(r, "detail", None), dict) else {}
    if d.get("structured") is not None:
        return dict(structured=d["structured"], certain=True, historical=False)
    t = spec(key)["response"]
    v = r.value
    if t == "boolean":
        if isinstance(v, str) and (NONE_RX.match(v) or YES_RX.match(v)):
            return dict(structured=bool(YES_RX.match(v)), certain=True, historical=True)
        return dict(structured=None, certain=False, historical=True, why=f"'{str(v)[:80]}' is not a clear yes or no")
    if t == "declaration":
        if isinstance(v, str) and NONE_RX.match(v):
            return dict(structured=dict(choice="none", details=None), certain=True, historical=True)
        if isinstance(v, str) and v.strip().lower() in ("unsure", "maybe", "not sure"):
            return dict(structured=None, certain=False, historical=True, why="answered 'unsure': the declaration must be made")
        if isinstance(v, str) and v.strip():
            return dict(structured=dict(choice="yes", details=v.strip()), certain=False, historical=True,
                        why="a historical free-text declaration: confirm it is the declaration you make")
        return dict(structured=None, certain=False, historical=True)
    if t == "projects":
        names = v if isinstance(v, list) else [str(v)] if v else []
        return dict(structured=dict(specific=names, general=[]), certain=True, historical=True)
    if t == "personnel_commitments":
        c, certain = parse_commitment(str(v or ""), ctx.construction if ctx else None)
        return dict(structured=dict(default=c, people={}), certain=certain, historical=True,
                    why=None if certain else f"'{str(v)[:80]}' could not be read as a duration and a time commitment")
    if t == "equipment_commitments":
        rows = []
        for part in [x.strip() for x in re.split(r";|\n", str(v or "")) if x.strip()]:
            item, _, rest = part.partition(":")
            own = re.search(r"commit\s+(\d+)\s+owned", rest, re.I)
            hire = re.search(r"(\d+)\s+hired?\s*/?\s*(leased?)?", rest, re.I)
            if own or hire:
                if own and int(own.group(1)):
                    rows.append(dict(item=item.strip(), quantity=int(own.group(1)), sourcing="owned"))
                if hire and int(hire.group(1)):
                    # 'hired/leased' does not say which: kept unconfirmed until the customer says
                    rows.append(dict(item=item.strip(), quantity=int(hire.group(1)), sourcing="unconfirmed"))
        return dict(structured=dict(rows=rows), certain=False, historical=True,
                    why="a historical equipment answer: confirm the quantities and how each item is sourced")
    if t == "multi":
        return dict(structured=v if isinstance(v, list) else [v], certain=True, historical=True)
    if t in ("number", "confirm_value", "money"):
        m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
        return dict(structured=float(m.group().replace(",", "")) if m else None, certain=bool(m), historical=True)
    return dict(structured=v, certain=True, historical=True)


# ------------------------------------------------------------------ options the tender permits
def _options(key: str, ctx: Ctx) -> list[dict]:
    base = _base(key)
    cat = DECISIONS.get(base, {})
    opts = [dict(value=v, label=lab) for v, lab in cat.get("options", [])]
    if base == "bidder_structure":
        jv = ctx.tf.get("joint_ventures_allowed")
        if jv is not None and re.match(r"\s*(no|not\s+allowed|not\s+permitted|false)\b", jv.value or "", re.I):
            opts = [o for o in opts if o["value"] != "joint_venture"]
            for o in opts:
                o["note"] = f"The tender does not permit joint ventures (p{jv.page})"
    elif base == "lots":
        opts = [dict(value=x, label=x) for x in ctx.lots]
    elif base == "addenda_acknowledged":
        from .preparation import split_list
        opts = [dict(value=x, label=x) for x in split_list(ctx.tf["addenda"].value)] if "addenda" in ctx.tf else []
        opts.append(dict(value="none_received", label="None received", exclusive=True))
    elif base == "preparation_mandate" or base == "price_boq" or not opts:
        q = ctx.questions.get(key)
        opts = [dict(value=o["value"], label=o["label"]) for o in (q.options or [])] if q and q.options else opts
    return opts


# ------------------------------------------------------------------ personnel
def _role_of(key: str, ctx: Ctx) -> tuple[str, str, dict]:
    from .preparation import _role_slug
    slug = key.split(":", 1)[1] if ":" in key else ""
    for role, req, rule in ctx.roles:
        if _role_slug(role) == slug:
            return role, req, rule
    q = ctx.questions.get(key)
    return (q.text.replace("Who is your proposed ", "").rstrip("?") if q else slug.replace("_", " ").title()), "", {}


def person_candidates(key: str, ctx: Ctx) -> dict:
    """Ranked candidates for one role (or the signatory), grouped: recommended, other personnel, and the external parties
    named in the company's documents (witnesses, auditors...) - counted, never offered as personnel."""
    if key == "authorised_representative":
        out = []
        for name, p in matching._people(ctx.facts).items():
            cls = matching.person_class(p)
            role = " ".join(str(p.get(k, "")) for k in ("role", "designation", "position")).strip()
            authority = bool(re.search(r"director|managing|ceo|chief executive|chair|proprietor|partner|authori[sz]ed|attorney", role, re.I))
            cat = "external_party" if cls == "external" else "evidenced_suitable" if authority else "insufficient_information"
            out.append(dict(name=name, role=role, class_=cls, category=cat, category_label=matching.CATEGORY[cat],
                            recommendable=authority and cls != "external", checks=[dict(criterion="Authority to sign", result="met" if authority else "unknown",
                                                                                         detail=role or "Role not on file")],
                            similar_names=[], stated=sorted(p.get("_stated") or []), score=(10 if authority else 0)))
        out.sort(key=lambda a: (-a["score"], a["name"]))
        role, req = "Authorised representative", "A person with authority to sign for the bidder (director, or under a power of attorney)"
    else:
        role, req, rule = _role_of(key, ctx)
        taken = {v["name"]: k.split(":", 1)[1].replace("_", " ") for k, v in ctx.nominated().items() if k != key and v["confirmed"]}
        out = matching.assess_people(role, req, rule, ctx.facts, taken=taken)
    recommended = [a for a in out if a.get("recommendable")]
    others = [a for a in out if not a.get("recommendable") and a.get("category") != "external_party"]
    external = [a for a in out if a.get("category") == "external_party"]
    return dict(role=role, requirement=req, criteria=matching.role_criteria(role, req, {}) if key != "authorised_representative" else None,
                recommended=recommended, others=others, external_count=len(external),
                external_note=("Named in your documents as " + ", ".join(sorted({a.get('role') or 'external party' for a in external}))[:200] +
                               " - not offered as personnel") if external else None)


# ------------------------------------------------------------------ projects
def project_options(ctx: Ctx, selected: list[str]) -> dict:
    ranked = ctx.assess.get("projects") or []
    attribution = matching.project_attribution(ctx.facts, ctx.cv_docs)
    rec = [a["name"] for a in ranked if a["not_met"] == 0][:matching.project_count(ctx.crits)]
    items = []
    for a in ranked:
        p = binding.projects(ctx.facts).get(a["name"], {})
        at = attribution.get(a["name"], {})
        evidence = next((c for c in a["checks"] if c["criterion"] == "Supporting evidence"), {})
        status = ("individual" if at.get("attribution") == "individual" else "unverified" if at.get("added_by_customer") else
                  "does_not_meet" if a["not_met"] else "evidence_outstanding" if evidence.get("result") != "met" else
                  "qualifies" if all(c["result"] in ("met", "info") for c in a["checks"] if c["criterion"] != "Contractor's role") else "partly_established")
        items.append(dict(name=a["name"], client=p.get("client") or p.get("procuring_entity") or p.get("employer"), value=a["value"],
                          completion=a.get("completion_year"), scope=str(p.get("scope") or p.get("description") or "")[:600],
                          role=a.get("role"), attribution=at.get("attribution", "company"), person=at.get("person"),
                          share_pct=at.get("share_pct"), evidence=evidence.get("detail"), similarity=matching.similarity(a),
                          checks=a["checks"], status=status, recommended=a["name"] in rec,
                          applicable=at.get("attribution", "company") == "company" and a["not_met"] == 0))
    position = matching.experience_position(ranked, ctx.crits, selected, attribution)
    return dict(items=items, recommended=rec, position=position)


# ------------------------------------------------------------------ equipment
def equipment_register(ctx: Ctx, rows_committed: list[dict] | None = None) -> list[dict]:
    """Every equipment requirement of the tender with the company's inventory, the evidence and the commitment."""
    from .binding import same_equipment
    reqs = []
    for r in ctx.evidence().get("rows") or []:
        if r.get("category") == "equipment" and r.get("subject"):
            q = r.get("quantities") or {}
            em = r.get("equipment_match") or {}
            # CI10: inventory (everything of the type) and specification-compatible units are separate numbers
            reqs.append(dict(item=r["subject"], spec=" ".join(str(r.get("text") or "").split()), required=q.get("required"),
                             inventory=q.get("inventory", q.get("claimed")), compatible=q.get("compatible", q.get("claimed")),
                             evidenced=q.get("evidenced"), purchased=q.get("purchased"), unknown=q.get("unknown"),
                             incompatible=q.get("incompatible"), summary=em.get("summary"),
                             mismatch=[f"{x['units']} × {x['name']}: {x['why']}" for x in (em.get("incompatible") or []) + (em.get("unknown") or [])],
                             conflicts=[c["note"] for c in em.get("conflicts") or []],
                             page=r.get("page"), key=r.get("key"), matched=r.get("selected") or [], status=r.get("status")))
    try:
        from .instances import required_instances
        for k, label in required_instances(ctx.s, ctx.job, ctx.tf).get("EQU", []):
            item = re.sub(r"\s*\(required:.*\)$", "", label).strip()
            if not any(same_equipment(item, x["item"]) for x in reqs):
                m = re.search(r"required:\s*(\d+)", label)
                rec = binding.equipment_record(ctx.facts, item)
                inv = None
                if rec:
                    qv = (rec[1].get("quantity") or rec[1].get("number") or (None,))[0]
                    inv = int(re.search(r"\d+", str(qv)).group()) if qv and re.search(r"\d+", str(qv)) else 1
                reqs.append(dict(item=item, spec=label, required=int(m.group(1)) if m else 1, inventory=inv, evidenced=0, page=None,
                                 key=k, matched=[rec[0]] if rec else [], status=None))
    except Exception:  # noqa: BLE001
        pass
    if not reqs and "equipment_requirements" in ctx.tf:
        from .preparation import split_list
        for part in split_list(ctx.tf["equipment_requirements"].value):
            item, _, qty = part.partition(":")
            m = re.search(r"\d+", qty or "")
            reqs.append(dict(item=item.strip(), spec=part, required=int(m.group()) if m else 1, inventory=None, evidenced=0,
                             page=ctx.tf["equipment_requirements"].page, key=None, matched=[], status=None))
    committed = {re.sub(r"\W+", " ", (x.get("item") or "").lower()).strip(): [] for x in rows_committed or []}
    for x in rows_committed or []:
        committed[re.sub(r"\W+", " ", (x.get("item") or "").lower()).strip()].append(x)
    for r in reqs:
        k = re.sub(r"\W+", " ", r["item"].lower()).strip()
        mine = committed.pop(k, None) or next((v for kk, v in list(committed.items()) if same_equipment(kk, r["item"]) and committed.pop(kk)), [])
        r["committed"] = mine
        r["committed_quantity"] = sum(int(x.get("quantity") or 0) for x in mine)
        r["evidence_needed"] = [x["sourcing"] for x in mine if x.get("sourcing") in ("hired", "leased") or
                                (x.get("sourcing") == "owned" and (r.get("evidenced") or 0) < int(x.get("quantity") or 0))]
    for k, v in committed.items():  # equipment the customer added beyond the tender's list
        reqs.append(dict(item=v[0].get("item"), spec="Added by you", required=None, inventory=None, evidenced=0, page=None, key=None,
                         matched=[], status=None, committed=v, committed_quantity=sum(int(x.get("quantity") or 0) for x in v),
                         evidence_needed=[x["sourcing"] for x in v if x.get("sourcing") != "unconfirmed"], extra=True))
    return reqs


def commit_all_equipment(register: list[dict], lots: list | None = None) -> list[dict]:
    """'Commit all required equipment': every applicable requirement at its required quantity - owned up to the
    inventory on record, the remainder 'sourcing unconfirmed' (a commitment to provide is never shown as ownership)."""
    rows = []
    for r in register:
        if r.get("extra"):
            rows += r.get("committed") or []
            continue
        need = int(r.get("required") or 1)
        own = min(need, int(r.get("compatible", r.get("inventory")) or 0))  # only units that meet the specification
        if own:
            rows.append(dict(item=r["item"], quantity=own, sourcing="owned", availability="available", lots=list(lots or [])))
        if need - own > 0:
            rows.append(dict(item=r["item"], quantity=need - own, sourcing="unconfirmed", availability="to be confirmed", lots=list(lots or [])))
    return rows


def equipment_lot_conflicts(register: list[dict]) -> list[str]:
    """CI10: the same owned units committed to more than one lot at once - more owned units committed across the lots
    than the company has that meet the specification. Lots may run at different times: flagged for review, not refused."""
    out = []
    for r in register:
        rows = [x for x in r.get("committed") or [] if x.get("sourcing") == "owned"]
        lots = {tuple(sorted(x.get("lots") or [])) for x in rows}
        if len(lots) < 2:
            continue
        owned = sum(int(x.get("quantity") or 0) for x in rows)
        have = int(r.get("compatible", r.get("inventory")) or 0)
        if owned > have:
            out.append(f"{r['item']}: {owned} owned units committed across lots "
                       f"({'; '.join(', '.join(l) or 'all lots' for l in sorted(lots))}) but {have} on record meet the specification - "
                       "the same units cannot serve two lots at once; confirm the lots run at different times or source the rest")
    return out


def equipment_text(rows: list[dict]) -> str:
    """The plain value the forms and every existing reader use."""
    by: dict = {}
    for x in rows:
        by.setdefault(x["item"], []).append(x)
    lab = dict(SOURCING)
    return "; ".join(f"{item}: " + " + ".join(f"{int(x.get('quantity') or 0)} {lab.get(x.get('sourcing'), x.get('sourcing')).lower()}" for x in xs)
                     for item, xs in by.items())


# ------------------------------------------------------------------ the contract
def _recommendation(key: str, ctx: Ctx) -> dict | None:
    base = _base(key)
    p = ctx.props.get(key)
    if p is not None:
        return dict(value=p.value, reason=p.reason, sources=[dict(kind="company_master", ref=f"fact:{i}") for i in
                                                             (p.detail if isinstance(p.detail, list) else []) if isinstance(i, int)])
    if base == "bid_validity" and "bid_validity_days" in ctx.tf:
        f = ctx.tf["bid_validity_days"]
        m = re.search(r"\d+", f.value or "")
        return dict(value=int(m.group()) if m else f.value, reason=f"Studio identified a tender validity of {f.value} in the tender. Confirm.",
                    sources=[dict(kind="tender_fact", ref=f"tender_fact:{f.id}", page=f.page, quote=(f.excerpt or "")[:200])])
    if base == "completion_period" and ctx.construction:
        c = ctx.construction
        return dict(value=c["text"], reason=f"The tender prescribes {c['text']} (p{c['page']}). Confirm.",
                    sources=[dict(kind="tender_fact", ref=f"tender_fact:{c['fact']}", page=c["page"])])
    if base == "financial_resources":
        wc = binding.fin_value(binding.periods(ctx.facts), "working_capital", 1, None)
        if wc and wc.get("value"):
            return dict(value=[dict(source="own_funds", amount=wc["value"])], reason="Working capital from your latest financial statements; "
                        "add any facility you will rely on", sources=[dict(kind="company_master", ref=f"fact:{x}") for x in wc.get("ids") or []][:3])
    if base == "tender_price":
        from . import qs
        appr = qs.approved_run(ctx.s, ctx.job.id)
        if appr and appr.total is not None:
            return dict(value=appr.total, reason=f"The approved commercial value (pricing run {appr.id})",
                        sources=[dict(kind="qs_run", ref=f"qs_run:{appr.id}")])
    return None


def gate(key: str, q: Question | None, responses: dict, tf: dict, nominated: bool) -> tuple[bool, str | None]:
    """Whether a question applies to this tender and scope and can be answered meaningfully now (cheap: the Command
    Centre's decision list uses it on every refresh). Duplicates, conditions, unidentified criteria, JV evidence when
    bidding independently, the tender amount while pricing is Studio's, commitments before anyone is nominated."""
    from .preparation import condition_met, split_list
    base = _base(key)
    if q is not None and q.status == "invalidated":
        dup = (q.meta or {}).get("duplicate_of")
        return False, (f"The same question as '{dup}': answered once" if dup else "Superseded")
    if q is not None and not condition_met(q.condition, responses):
        return False, "Does not apply to your answers so far"
    if base == "eligibility_confirmed" and "mandatory_requirements" not in tf:
        return False, "The tender's mandatory criteria were not identified: Studio does not ask you to confirm criteria it has not identified"
    if base == "jv_partner" and str(getattr(responses.get("bidder_structure"), "value", "")) != "joint_venture":
        return False, "Bidding independently: no joint venture partner or JV evidence is needed"
    if base == "tender_price" and getattr(responses.get("price_boq"), "value", None) != "own":
        return False, "The tender amount is retrieved from the approved commercial value (never typed) - see the pricing review"
    if base == "personnel_commitment" and not nominated:
        return False, "Asked once personnel are nominated"
    if base == "lots" and len(split_list(tf["lots"].value) if "lots" in tf else []) < 2:
        return False, "The tender is not divided into lots"
    return True, None


def _applicable(key: str, q: Question | None, ctx: Ctx) -> tuple[bool, str | None]:
    return gate(key, q, ctx.responses, ctx.tf, bool(ctx.nominated()))


def contract(key: str, ctx: Ctx) -> dict:
    """The typed decision for one question key (see the module docstring)."""
    from .preparation import _display
    q = ctx.questions.get(key)
    sp = spec(key)
    t = sp["response"]
    r = ctx.answer(key)
    hist = ctx.history.get(key) or []
    applies, why_na = _applicable(key, q, ctx)
    rec = _recommendation(key, ctx)
    reading = interpret(key, r, ctx)
    text = q.text if q else DECISIONS.get(_base(key), {}).get("text", key)
    c = dict(id=f"decision:{ctx.job.id}:{key}", key=key, question_id=q.id if q else None, text=text,
             group=q.group if q else DECISIONS.get(_base(key), {}).get("group", "Other"), stage=q.stage if q else "B",
             agent=sp.get("agent"), response=t, legal=bool(sp.get("legal")), authority=sp["authority"],
             blocking=sp.get("blocking", "release"), consumers=sp.get("consumers") or [],
             requirement=dict(text=(q.help_text if q else None), refs=list(q.requirement_refs or []) if q else []),
             dependencies=[q.condition["key"]] if q and q.condition else [], options=_options(key, ctx),
             recommendation=rec, value=r.value if r else None, display=_display(q, r.value) if r else None,
             detail=(r.detail or {}) if r else {}, reading=reading,
             history=[dict(revision=x.revision, value=x.value, structured=(x.detail or {}).get("structured"), by=x.respondent,
                           at=x.created_at.isoformat() if x.created_at else None,
                           confirmed=bool((x.detail or {}).get("confirmation"))) for x in hist],
             validation=_validation(key, t, ctx), aliases=list((q.meta or {}).get("aliases") or []) if q else [])
    if t == "person_ranked":
        c["candidates"] = person_candidates(key, ctx)
        if r is not None:
            c["nomination"] = (r.detail or {}).get("nomination") or "existing"
        if rec:  # the recommendation's evidence: the person's own records
            best = next((a for a in c["candidates"]["recommended"] if a["name"] == str(rec["value"])), None)
            rec["sources"] = [dict(kind="company_master", ref=f"fact:{i}") for i in (best or {}).get("fact_ids", [])[:12]]
            if best is None:  # Studio's earlier proposal no longer meets the role's criteria: not recommended
                c["recommendation"] = rec = None
    elif t == "projects":
        sel = (reading or {}).get("structured") or {}
        selected = list(dict.fromkeys((sel.get("specific") or []) + (sel.get("general") or []))) if isinstance(sel, dict) else []
        if not selected and rec:
            selected = list(rec["value"] or [])
        c["projects"] = project_options(ctx, selected)
        c["selected"] = sel if r is not None else dict(specific=list(rec["value"] or []) if rec else [], general=[])
    elif t == "equipment_commitments":
        rows = ((reading or {}).get("structured") or {}).get("rows") if r is not None else None
        c["register"] = equipment_register(ctx, rows)
        c["proposal"] = commit_all_equipment(c["register"], ctx.lots_selected)
        c["lot_conflicts"] = equipment_lot_conflicts(c["register"])
        if not c["register"] and applies:
            applies, why_na = False, "No equipment requirement was identified in the tender"
    elif t == "personnel_commitments":
        c["people"] = _commitment_rows(ctx, reading)
        c["construction"] = ctx.construction
    elif t == "financing":
        c["sources"] = [dict(value=v, label=lab) for v, lab in FINANCING]
    c["time_options"] = [dict(value=v, label=lab) for v, lab in TIME_COMMITMENT] if t == "personnel_commitments" else None
    c["sourcing_options"] = [dict(value=v, label=lab) for v, lab in SOURCING] if t == "equipment_commitments" else None
    c["lots"] = ctx.lots
    c["lots_selected"] = ctx.lots_selected
    conflict_map = {"experience_period": "experience_projects", "blank_contracts": "experience_projects", "personnel_": "key_personnel",
                    "security_": "tender_security_route"}
    c["conflicts"] = [dict(title=x["title"], severity=x.get("severity"), open=bool(x.get("open")),
                           statements=[dict(text=st.get("text"), page=st.get("page"), value=st.get("value")) for st in x.get("statements") or []])
                      for x in ctx.clarifications if any(str(x.get("kind", "")).startswith(k) and _base(key) == v for k, v in conflict_map.items())]
    c["state"], c["state_note"] = _state(c, q, r, reading, applies, why_na, ctx)
    c["state_label"] = STATES[c["state"]]
    c["next"] = _what_next(c)
    return c


def _validation(key: str, t: str, ctx: Ctx) -> dict:
    base = _base(key)
    v = dict(required=True)
    if t == "confirm_value" and base == "bid_validity" and "bid_validity_days" in ctx.tf:
        m = re.search(r"\d+", ctx.tf["bid_validity_days"].value or "")
        v.update(min=int(m.group()) if m else None, unit="days", rule="at least the validity the tender requires")
    if t == "confirm_value" and base == "completion_period" and ctx.construction and ctx.construction.get("days"):
        v.update(max_days=ctx.construction["days"], rule="no longer than the tender's time for completion")
    if t == "declaration":
        v.update(details_required_when="yes")
    if t == "projects":
        v.update(min_items=1)
    if t == "multi" and base == "lots":
        v.update(min_items=1)
    return v


def _commitment_rows(ctx: Ctx, reading) -> list[dict]:
    st = (reading or {}).get("structured") or {}
    default = st.get("default") or dict(appointment=dict(mode="full_contract"), time=dict(mode="full_time"))
    people = st.get("people") or {}
    rows = []
    for k, n in ctx.nominated().items():
        role = _role_of(k, ctx)[0]
        own = people.get(k)
        cm = own or default
        dur, tim = commitment_text(cm, ctx.construction)
        flags = []
        a = cm.get("appointment") or {}
        if a.get("mode") == "custom" and a.get("days") and ctx.construction and ctx.construction.get("days"):
            cd = ctx.construction["days"]
            if a.get("basis") == ctx.construction.get("basis") and a["days"] > cd:
                flags.append(f"Appointment of {a['days']} days is longer than the construction period of {cd} {ctx.construction['basis']} days: "
                             "confirm it is intended (e.g. cover through the defects period) - the two are kept distinct")
            elif a.get("basis") != ctx.construction.get("basis"):
                flags.append(f"Appointment stated in {a.get('basis')} days, the construction period in {ctx.construction['basis']} days: confirm")
        lots = cm.get("lots") or []
        rows.append(dict(role_key=k, role=role, name=n["name"], confirmed_person=n["confirmed"], provisional=n["provisional"],
                         commitment=cm, individual=bool(own), duration_text=dur, time_text=tim, lots=lots, flags=flags,
                         availability=cm.get("availability")))
    # one person, two full-time roles at once (or in two lots at once): an availability conflict
    by: dict = {}
    for x in rows:
        by.setdefault(x["name"], []).append(x)
    for name, xs in by.items():
        full = [x for x in xs if (x["commitment"].get("time") or {}).get("mode", "full_time") == "full_time"]
        if len(full) > 1:
            for x in xs:
                x["flags"].append(f"{name} is committed full-time to {len(full)} positions" +
                                  (" in different lots" if len({tuple(y['lots']) for y in full}) > 1 else "") + ": an availability conflict")
    return rows


def _state(c, q, r, reading, applies, why_na, ctx) -> tuple[str, str | None]:
    """Answered is not evidenced; a provisional commitment is not approval; a completed form is not eligibility."""
    if not applies:
        return ("superseded" if q is not None and q.status == "invalidated" else "not_applicable"), why_na
    if r is None:
        if q is not None and (q.meta or {}).get("later"):
            return "deferred", "You chose to nominate later: the forms show the role with the name blank"
        if c["recommendation"] is not None:
            return "recommended", c["recommendation"].get("reason")
        return "outstanding", None
    if reading and not reading.get("certain"):
        return "requires_review", reading.get("why") or "A historical answer that needs reconfirmation"
    if c["legal"] and not (r.detail or {}).get("confirmation"):
        if reading and reading.get("historical"):
            return "requires_review", "Recorded before explicit confirmation was required: confirm the declaration"
    t = c["response"]
    if t == "person_ranked":
        nom = (r.detail or {}).get("nomination")
        if nom == "new":
            return "provisionally_committed", "A new nomination: provisional until the CV and certificates are read"
        cand = next((a for a in (c.get("candidates") or {}).get("recommended", []) + (c.get("candidates") or {}).get("others", [])
                     if a["name"] == str(r.value)), None)
        if cand and cand["category"] == "qualification_mismatch":
            return "requires_review", f"{r.value}: " + matching.summary(cand)
        if cand and cand["category"] != "evidenced_suitable":
            return "evidence_outstanding", matching.summary(cand)
        if not cand:
            return "evidence_outstanding", f"{r.value} is not in the Company Master's personnel records: upload the CV"
        return "confirmed", None
    if t == "personnel_commitments":
        flags = [f for x in c.get("people") or [] for f in x["flags"]]
        if flags:
            return "requires_review", flags[0]
        if any(x["provisional"] for x in c.get("people") or []):
            return "provisionally_committed", "Includes provisional nominations"
        return "confirmed", None
    if t == "equipment_commitments":
        rows = ((reading or {}).get("structured") or {}).get("rows") or []
        if any(x.get("sourcing") == "unconfirmed" for x in rows):
            return "provisionally_committed", "Sourcing unconfirmed for some items: say whether they are owned, hired or leased"
        need = [x for x in c.get("register") or [] if x.get("evidence_needed")]
        if need:
            return "evidence_outstanding", f"Ownership or hire/lease evidence outstanding for {len(need)} item(s)"
        short = [x for x in c.get("register") or [] if x.get("required") and x["committed_quantity"] < int(x["required"])]
        if short:
            return "requires_review", f"{len(short)} item(s) committed below the required quantity"
        return "confirmed", None
    if t == "projects":
        pos = (c.get("projects") or {}).get("position") or {}
        if pos.get("outstanding_count"):
            return "evidence_outstanding", (f"{pos['qualifying_count']} of {pos['required_count']} required project(s) established from evidence; "
                                            "unverified or individual experience does not count")
        if any(not x["counts"] for x in pos.get("rows") or []):
            return "evidence_outstanding", "Evidence outstanding for some selected projects"
        return "confirmed", None
    return "confirmed" if (not c["legal"] or (r.detail or {}).get("confirmation")) else "answered", None


def _what_next(c: dict) -> str:
    cons = c["consumers"]
    base = "Studio updates " + (", ".join(cons[:4]) if cons else "the forms that use it")
    if c["response"] == "person_ranked":
        return base + " - only those outputs; pricing is not repeated"
    if c["response"] == "equipment_commitments":
        return base + "; the technical resource plan is marked for re-check (no AI is run to show or confirm this)"
    if c["response"] == "projects":
        return base + "; the programme is not regenerated"
    return base + "."


# ------------------------------------------------------------------ the decisions of a workspace
def build(job_id: int, keys: list[str] | None = None) -> dict:
    """Every decision of the workspace as a typed contract, grouped and prioritised."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        ctx = Ctx(s, job)
        all_keys = list(ctx.questions)
        for k in ctx.props:  # proposals without a generated question yet (e.g. a role found after the last refresh)
            if k not in all_keys:
                all_keys.append(k)
        out = [contract(k, ctx) for k in (keys or all_keys) if k not in ("preparation_mandate",) or keys]
        order = {"processing": 0, "release": 1}
        prio = {"requires_review": 0, "outstanding": 1, "recommended": 2, "deferred": 3, "evidence_outstanding": 4,
                "provisionally_committed": 5, "answered": 6, "confirmed": 7, "not_applicable": 8, "superseded": 9}
        out.sort(key=lambda c: (prio.get(c["state"], 9), order.get(c["blocking"], 2), (ctx.questions.get(c["key"]).order
                                                                                       if ctx.questions.get(c["key"]) else 999)))
        lots = dict(selected=list((ctx.answer("lots").value if ctx.answer("lots") else []) or []), available=ctx.lots,
                    note=("Lot identifiers are kept on every commitment and resource conflicts across lots are shown. Pricing and "
                          "the working draft are produced for this workspace as one response: qualification per lot is not "
                          "assessed separately, and a separate bid security is needed for each lot.") if len(ctx.lots) > 1 else None)
        return dict(job_id=job_id, decisions=out, lots=lots,
                    counts={k: sum(1 for c in out if c["state"] == k) for k in STATES},
                    open=sum(1 for c in out if c["state"] in OPEN))


def one(job_id: int, key: str) -> dict:
    with session_scope() as s:
        return contract(key, Ctx(s, s.get(Job, job_id)))


# ------------------------------------------------------------------ answering
class Invalid(ValueError):
    pass


def _ensure_question(s, job_id: int, key: str) -> Question:
    q = s.query(Question).filter_by(job_id=job_id, question_key=key).first()
    if q:
        return q
    base = _base(key)
    cat = DECISIONS.get(base) or dict(group="Other", order=900, text=key, answer_type="text", authority="confirmation")
    text = cat["text"].replace("{role}", key.split(":", 1)[1].replace("_", " ").title()) if ":" in key else cat["text"]
    q = Question(job_id=job_id, question_key=key, stage="B", group=cat["group"], order=cat["order"], text=text,
                 answer_type=cat["answer_type"], options=[{"value": v, "label": lab} for v, lab in cat.get("options", [])],
                 decision_authority=cat["authority"], status="unanswered", meta={})
    s.add(q)
    s.flush()
    return q


def validate(c: dict, payload: dict) -> tuple[object, dict]:
    """(plain value, structured) for a typed answer, or Invalid with the reason in the customer's words."""
    t, v = c["response"], payload.get("value")
    opts = {o["value"] for o in c["options"]}
    if t in ("single",):
        if v not in opts:
            raise Invalid("Choose one of the options the tender permits")
        return v, v
    if t == "boolean":
        if v not in (True, False, "yes", "no"):
            raise Invalid("Answer yes or no")
        b = v is True or v == "yes"
        return ("yes" if b else "no"), b
    if t == "declaration":
        choice = v.get("choice") if isinstance(v, dict) else v
        details = (v.get("details") if isinstance(v, dict) else None) or payload.get("details")
        if choice not in opts and choice not in ("none", "no", "yes"):
            raise Invalid("Choose an option")
        if choice in ("none", "no"):
            return choice if choice in opts else ("none" if "none" in opts else "no"), dict(choice="none", details=None)
        if not str(details or "").strip():
            raise Invalid("Declare the details: they are printed in the declaration")
        return str(details).strip(), dict(choice=choice, details=str(details).strip())
    if t == "multi":
        vals = v if isinstance(v, list) else [v] if v else []
        bad = [x for x in vals if opts and x not in opts]
        if bad or not vals:
            raise Invalid("Select at least one of the listed options")
        excl = [o["value"] for o in c["options"] if o.get("exclusive")]
        if len(vals) > 1 and any(x in excl for x in vals):
            raise Invalid("'None received' cannot be combined with addenda")
        return vals, vals
    if t == "person_ranked":
        name = str(v or "").strip()
        known = {a["name"] for a in (c.get("candidates") or {}).get("recommended", []) + (c.get("candidates") or {}).get("others", [])}
        if not name:
            raise Invalid("Select a person, add a new person or choose to nominate later")
        if name not in known and payload.get("nomination") != "new":
            raise Invalid(f"{name} is not among the company's personnel records: add them as a new person")
        return name, dict(name=name)
    if t == "projects":
        sel = v if isinstance(v, dict) else dict(specific=list(v or []), general=[])
        names = {x["name"] for x in (c.get("projects") or {}).get("items", [])}
        spec_, gen = [x for x in sel.get("specific") or [] if x in names], [x for x in sel.get("general") or [] if x in names]
        if not spec_ and not gen:
            raise Invalid("Select at least one project")
        individual = [x["name"] for x in c["projects"]["items"] if x["attribution"] == "individual" and x["name"] in spec_ + gen]
        if individual:
            raise Invalid("Individual experience (from a person's CV) cannot be presented as the company's experience: "
                          + "; ".join(individual)[:200])
        return (spec_ or gen), dict(specific=spec_, general=gen)
    if t == "equipment_commitments":
        rows = []
        for x in (v or {}).get("rows") or []:
            qty = int(x.get("quantity") or 0)
            if qty <= 0:
                continue
            src = x.get("sourcing") or "unconfirmed"
            if src not in dict(SOURCING):
                raise Invalid("Sourcing must be owned, hired, leased or unconfirmed")
            rows.append(dict(item=str(x.get("item") or "").strip()[:200], quantity=qty, sourcing=src,
                             availability=str(x.get("availability") or "")[:120] or None, lots=list(x.get("lots") or [])))
        if not rows:
            raise Invalid("Commit at least one item")
        reg = {re.sub(r"\W+", " ", r["item"].lower()).strip(): r for r in c.get("register") or []}
        for x in rows:  # owned beyond the inventory on record is not ownership
            r = reg.get(re.sub(r"\W+", " ", x["item"].lower()).strip())
            if r and x["sourcing"] == "owned" and r.get("inventory") is not None:
                owned = sum(y["quantity"] for y in rows if y["item"] == x["item"] and y["sourcing"] == "owned")
                have = int(r.get("compatible", r["inventory"]) or 0)
                if owned > have:
                    more = (f" ({r['inventory']} of this type on record, {have} meeting the specification)"
                            if (r.get("inventory") or 0) > have else "")
                    raise Invalid(f"{x['item']}: {owned} committed as owned but {have} on record{more} - mark the rest hired, "
                                  "leased or unconfirmed, or add the equipment to your records")
        return equipment_text(rows), dict(rows=rows)
    if t == "personnel_commitments":
        default = (v or {}).get("default") or dict(appointment=dict(mode="full_contract"), time=dict(mode="full_time"))
        people = {}
        for k, cm in ((v or {}).get("people") or {}).items():
            a = cm.get("appointment") or {}
            if a.get("mode") == "custom" and not int(a.get("days") or 0):
                raise Invalid("A custom appointment needs its number of days")
            tm = cm.get("time") or {}
            if tm.get("mode") not in (None, "full_time", "part_time", "custom"):
                raise Invalid("Time commitment must be full-time, part-time or custom")
            people[k] = dict(appointment=dict(mode=a.get("mode") or "full_contract", days=int(a["days"]) if a.get("days") else None,
                                              basis=a.get("basis") or "calendar"),
                             time=dict(mode=tm.get("mode") or "full_time", pct=tm.get("pct"), schedule=tm.get("schedule")),
                             lots=list(cm.get("lots") or []), availability=cm.get("availability"))
        dur, tim = commitment_text(default, c.get("construction"))
        plain = f"{dur}; {tim}" if not people else "; ".join(
            f"{x['role']}: " + " / ".join(commitment_text(people.get(x['role_key']) or default, c.get("construction"))) for x in c.get("people") or [])
        return plain, dict(default=default, people=people)
    if t == "confirm_value":
        val = v if v not in (None, "") else (c["recommendation"] or {}).get("value")
        if val in (None, ""):
            raise Invalid("State the value")
        m = re.search(r"\d+", str(val))
        if c["validation"].get("min") and m and int(m.group()) < c["validation"]["min"]:
            raise Invalid(f"The tender requires at least {c['validation']['min']} days")
        if c["validation"].get("max_days") and m and re.search(r"day", str(val), re.I) and int(m.group()) > c["validation"]["max_days"]:
            raise Invalid(f"The tender's time for completion is {c['validation']['max_days']} days")
        plain = (f"{val} days" if isinstance(val, (int, float)) or str(val).isdigit() else str(val)) if _base(c["key"]) == "bid_validity" else str(val)
        return plain, val
    if t == "money":
        try:
            amt = float(str(v).replace(",", "").replace("KES", "").strip())
        except ValueError:
            raise Invalid("State an amount") from None
        return f"KES {amt:,.2f}", amt
    if t == "financing":
        rows = [dict(source=x.get("source"), amount=x.get("amount"), institution=x.get("institution")) for x in (v or []) if x.get("source")]
        if not rows or any(x["source"] not in dict(FINANCING) for x in rows):
            raise Invalid("Choose own funds, an existing facility or a proposed facility")
        lab = dict(FINANCING)
        plain = "; ".join(f"{lab[x['source']]}" + (f" ({x['institution']})" if x.get("institution") else "") +
                          (f": KES {float(str(x['amount']).replace(',', '')):,.0f}" if x.get("amount") not in (None, "") else "") for x in rows)
        return plain, rows
    if t in ("number",):
        try:
            return float(v), float(v)
        except (TypeError, ValueError):
            raise Invalid("A number is required") from None
    val = str(v or "").strip()
    if not val:
        raise Invalid("An answer is required")
    return val, val


def answer(job_id: int, key: str, payload: dict, actor: str) -> dict:
    """Validate and record one typed answer (a new Response revision); the forms, commitments and outputs that consume
    it are refreshed by the existing follow-up step. Legally significant declarations need explicit confirmation."""
    from . import preparation as prep
    c = one(job_id, key)
    if c["state"] in ("not_applicable", "superseded") and not payload.get("force"):
        raise Invalid(c.get("state_note") or "This decision does not apply")
    if payload.get("later") and c["response"] == "person_ranked":
        with session_scope() as s:
            q = _ensure_question(s, job_id, key)
            q.meta = dict(q.meta or {}, later=_now(), later_by=actor)
        return one(job_id, key)
    plain, structured = validate(c, payload)
    if c["legal"] and not payload.get("confirm"):
        raise Invalid("This is a legal declaration: confirm it explicitly on behalf of the bidder")
    detail = dict(structured=structured, response=c["response"], answered_by=actor, at=_now())
    if payload.get("nomination"):
        detail["nomination"] = payload["nomination"]
    if c["legal"]:
        detail["confirmation"] = dict(by=actor, at=_now(), text=c["text"], answer=c["options"] and next(
            (o["label"] for o in c["options"] if o["value"] in (plain, (structured or {}).get("choice") if isinstance(structured, dict) else None)), None) or plain)
    with session_scope() as s:
        q = _ensure_question(s, job_id, key)
        if (q.meta or {}).get("later"):
            q.meta = {k: v for k, v in (q.meta or {}).items() if k not in ("later", "later_by")}
        qid = q.id
    prep.submit_responses(job_id, {qid: plain}, respondent="customer", details={qid: detail})  # who: detail.answered_by
    return one(job_id, key)


# ------------------------------------------------------------------ bulk actions
def bulk(job_id: int, action: str, body: dict, actor: str) -> dict:
    if action == "commit_personnel":
        c = one(job_id, "personnel_commitment")
        default = dict(appointment=dict(mode=body.get("appointment") or "full_contract"), time=dict(mode=body.get("time") or "full_time"))
        keep = ((c.get("reading") or {}).get("structured") or {}).get("people") or {} if body.get("keep_overrides", True) else {}
        return answer(job_id, "personnel_commitment", dict(value=dict(default=default, people=keep)), actor)
    if action == "commit_equipment":
        c = one(job_id, "equipment_commitment")
        lots = body.get("lots") or c.get("lots_selected") or []
        return answer(job_id, "equipment_commitment", dict(value=dict(rows=commit_all_equipment(c["register"], lots))), actor)
    if action in ("select_recommended_projects", "select_applicable_projects"):
        c = one(job_id, "experience_projects")
        items = c["projects"]["items"]
        pick = c["projects"]["recommended"] if action == "select_recommended_projects" else [x["name"] for x in items if x["applicable"]]
        if not pick:
            raise Invalid("No project in your records meets the tender's experience criteria yet: add projects or upload evidence")
        return answer(job_id, "experience_projects", dict(value=dict(specific=pick, general=[])), actor)
    raise Invalid("Unknown action")


# ------------------------------------------------------------------ new personnel and new projects
def nominate(job_id: int, key: str, actor: str, *, name: str, role: str | None = None, qualifications: str | None = None,
             years: str | None = None, experience: str | None = None, engagement: str = "not_stated", files=()) -> dict:
    """A person the records do not hold, nominated for a role. Linked to the Company Master as their own entity (never
    merged with a similar name), marked as stated by the customer: provisional until a CV or certificate is read. An
    external specialist is recorded as such, never as a permanent employee."""
    from . import kgraph, preparation as prep
    from .documents import store_upload
    name = re.sub(r"\s+", " ", (name or "")).strip()
    if len(name) < 3 or not re.search(r"[A-Za-z]{2}", name):
        raise Invalid("Give the person's full name")
    if not re.fullmatch(r"key_personnel:[a-z0-9_]{1,60}|authorised_representative", key or ""):
        raise Invalid("Unknown role")
    with session_scope() as s:
        job = s.get(Job, job_id)
        c = s.get(Company, job.company_id)
        cid = c.id
        v = c.master_version + 1
        attrs = [("role", role or _role_label(key)), ("engagement", {"employee": "Employee", "external": "External specialist (for this tender)"}
                                                      .get(engagement, "Engagement not stated")),
                 ("qualification", qualifications), ("years_experience", years), ("experience", experience)]
        for a, val in attrs:
            if val and str(val).strip():
                s.add(CompanyFact(company_id=cid, version=v, entity_type="person", entity_name=name, attribute=a, value=str(val).strip()[:2000],
                                  method="customer_nomination", review_status="proposed",
                                  excerpt=f"Nominated by {actor} for {_role_label(key)} (workspace {job_id}): stated, not yet evidenced"))
        c.master_version = v
        job.company_master_version = v  # this workspace sees the nomination at once; other workspaces when they refresh
    kgraph.sync_entities(cid)
    for fname, data in files or ():
        if data:
            store_upload("company", cid, fname, data)
    if files:
        with session_scope() as s:
            prep.enqueue(s, "ingest_company", None, {"company_id": cid})  # the CV is read by the existing extraction
    return answer(job_id, key, dict(value=name, nomination="new", confirm=True), actor)


def _role_label(key: str) -> str:
    return "Authorised representative" if key == "authorised_representative" else key.split(":", 1)[1].replace("_", " ").title()


def add_project(job_id: int, actor: str, *, name: str, client: str | None = None, value: str | None = None, completion: str | None = None,
                scope: str | None = None, role: str | None = None, files=()) -> dict:
    """A project the records do not hold: added to the Company Master as unverified (it never counts towards a
    confirmed qualification until its evidence is read)."""
    from . import kgraph, preparation as prep
    from .documents import store_upload
    name = (name or "").strip()
    if len(name) < 4:
        raise Invalid("Give the project's name")
    with session_scope() as s:
        job = s.get(Job, job_id)
        c = s.get(Company, job.company_id)
        cid, v = c.id, c.master_version + 1
        for a, val in (("client", client), ("contract_value", value), ("completion_year", completion), ("scope", scope),
                       ("role", role or "Main contractor")):
            if val and str(val).strip():
                s.add(CompanyFact(company_id=cid, version=v, entity_type="project", entity_name=name, attribute=a, value=str(val).strip()[:2000],
                                  method="customer_added", review_status="proposed", excerpt=f"Added by {actor} in workspace {job_id}: not yet evidenced"))
        c.master_version = v
        job.company_master_version = v
    kgraph.sync_entities(cid)
    for fname, data in files or ():
        if data:
            store_upload("company", cid, fname, data)
    if files:
        with session_scope() as s:
            prep.enqueue(s, "ingest_company", None, {"company_id": cid})
    return one(job_id, "experience_projects")


# ------------------------------------------------------------------ question quality: one question per decision
CATALOGUE_ALIASES = [  # a tender-specific wording of a decision the catalogue already asks
    (r"(name|capacity|designation).{0,30}(authori[sz]ed|signator)|signed\s+by|authori[sz]ed\s+(to\s+sign|representative|signatory)", "authorised_representative"),
    (r"tender\s+validity|validity\s+(of|period)\s+(the\s+)?(tender|bid)", "bid_validity"),
    (r"time\s+for\s+completion|completion\s+period|period\s+of\s+completion", "completion_period"),
    (r"litigation", "litigation"), (r"conflict\s+of\s+interest", "conflict_of_interest"), (r"debar", "debarment"),
    (r"commissions?|gratuit", "commissions"), (r"sub-?\s*contract", "subcontracting"), (r"discount", "discount"),
]


def _norm(t: str) -> set:
    stop = {"the", "of", "and", "or", "a", "an", "to", "in", "for", "please", "state", "give", "insert", "enter", "name", "your"}
    return {w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if w not in stop}


def suppress_duplicates(job_id: int) -> int:
    """Questions that ask the same thing in different words (two forms' wording of one decision, or a tender-specific
    wording of a catalogue decision) become one: the duplicate is superseded, its fields depend on the primary, and an
    answer to the primary also answers the duplicate's key (so every form reads it). Answered questions are never
    touched. Returns the number superseded."""
    n = 0
    with session_scope() as s:
        qs_ = s.query(Question).filter(Question.job_id == job_id, Question.status != "invalidated").order_by(Question.id).all()
        answered = {r.question_key for r in s.query(Response).filter_by(job_id=job_id)}
        keys = {q.question_key: q for q in qs_}
        for q in qs_:
            if q.question_key in answered or not q.question_key.startswith("custom:"):
                continue
            primary = None
            for rx, cat in CATALOGUE_ALIASES:
                if re.search(rx, q.text or "", re.I) and cat in keys and keys[cat] is not q:
                    primary = keys[cat]
                    break
            if primary is None:
                me = _norm(q.text)
                for p in qs_:
                    if p is q or p.id > q.id or p.status == "invalidated" or (p.meta or {}).get("duplicate_of"):
                        continue
                    other = _norm(p.text)
                    if me and other and len(me & other) / len(me | other) >= 0.85:
                        primary = p
                        break
            if primary is None:
                continue
            q.status = "invalidated"
            q.meta = dict(q.meta or {}, duplicate_of=primary.question_key)
            primary.meta = dict(primary.meta or {}, aliases=sorted(set((primary.meta or {}).get("aliases") or []) | {q.question_key}))
            for d in s.query(QuestionDependency).filter_by(question_id=q.id).all():
                if not s.query(QuestionDependency).filter_by(question_id=primary.id, field_id=d.field_id).first():
                    s.add(QuestionDependency(question_id=primary.id, field_id=d.field_id))
            n += 1
    return n


def project_of_job(s, job_id: int) -> Project | None:
    return s.query(Project).filter_by(job_id=job_id).first()
