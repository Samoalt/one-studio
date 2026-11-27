"""The spreadsheet view the local QS app shows: one row per bill line with the rate-book rate, the market rate,
our rate and the amount, plus what the two agents did on that line."""
from .agent.tools import Job

ENGINE_BOOK = {"matched", "converted", "built_up", "scaled", "derived", "closest", "learned", "policy", "fixed", "included"}
LABEL = {"matched": "Rate book", "converted": "Converted", "built_up": "Build-up",
         "scaled": "Scaled", "derived": "Derived", "closest": "Closest match", "learned": "Learned",
         "policy": "Policy", "fixed": "Printed sum", "included": "Included", "user": "QS rate", "agent": "Agent proposal",
         "market": "Market price", "none": "Needs rate"}


def _book(it, prop):
    """The rate-book figure for the line: what the engine (or the agent's rate-book build-up) gives."""
    st = it["status"]
    if st == "agent" and prop:
        codes = " + ".join(f"{c['code']}×{c['qty']:g}" for c in prop.get("components") or [])
        return {"rate": prop.get("rate"), "ref": codes, "by": "agent"}
    if st in ENGINE_BOOK and it["rate"] is not None and st not in ("fixed", "policy", "included"):
        m = it.get("match") or {}
        return {"rate": it["rate"], "ref": m.get("code") or "", "by": "engine"}
    m = it.get("match")
    if m and m.get("rate") is not None:
        return {"rate": m["rate"], "ref": m.get("code") or "", "by": "engine"}
    alt = next((a for a in it.get("alternatives") or [] if a.get("rate") is not None and a.get("score", 0) >= 50), None)
    if alt:
        return {"rate": alt["rate"], "ref": alt.get("code") or "", "by": "closest"}
    return None


def sheet(job_dir):
    j = Job(job_dir)
    rep = j.report
    props = j.load("proposals.json", {})
    rejected = j.load("rejected.json", {})
    accepted = j.load("accepted.json", {})
    market = j.load("market.json", {})
    routed = j.load("routed.json", {})
    qs = j.load("questions.json", {})
    answers = j.load("answers.json", {})
    rows = []
    for it in rep["items"]:
        iid = it["id"]
        p = props.get(iid)
        mk = market.get(iid)
        mrate = None
        if mk and mk.get("candidates"):
            ch = mk.get("chosen")
            if isinstance(ch, int) and ch < len(mk["candidates"]):
                mrate = mk["candidates"][ch].get("unit_price")
            elif mk.get("suggested"):
                mrate = mk["suggested"]["rate"]
        flag = None
        if it["status"] == "agent":
            flag = "agent"
        elif iid in qs:
            flag = "question"
        elif iid in routed and routed[iid].get("to") == "sourcing" and it["status"] in ("none", "closest"):
            flag = "sourcing"
        elif it["status"] == "none":
            flag = "needs_rate"
        elif it["status"] == "closest":
            flag = "closest"
        elif it["status"] == "market":
            flag = "market"
        rows.append({
            "id": iid, "ref": it["ref"], "page": it["page"], "bill": it.get("group") or "", "kind": it["kind"],
            "desc": it.get("resolved") or it["text"], "leadin": it.get("leadin") or "", "full": it.get("full_description") or "",
            "unit": it["unit"] or "", "qty": it["qty"], "status": it["status"], "source": LABEL.get(it["status"], it["status"]),
            "book": _book(it, p), "market": mrate, "rate": it["rate"], "display_rate": it.get("display_rate"),
            "amount": it["amount"], "basis": it.get("basis") or [], "components": it.get("components") or [],
            "alternatives": it.get("alternatives") or [], "flag": flag,
            "agent": p and {k: p.get(k) for k in ("rate", "method", "rationale", "confidence", "components", "allowances",
                                                   "spec_refs", "engine_rate", "warnings")},
            "agent_state": "accepted" if iid in accepted else "rejected" if iid in rejected else "open" if p else None,
            "question": qs.get(iid), "answer": answers.get(iid), "routed": routed.get(iid), "market_detail": mk})
    bills = []
    for r in rows:
        if not bills or bills[-1]["name"] != r["bill"]:
            if r["bill"] not in [b["name"] for b in bills]:
                bills.append({"name": r["bill"], "items": 0, "amount": 0.0, "open": 0})
        b = next(b for b in bills if b["name"] == r["bill"])
        b["items"] += 1
        b["amount"] += r["amount"] or 0
        b["open"] += 1 if r["flag"] in ("agent", "needs_rate", "question", "sourcing") else 0
    s = rep["summary"]
    agent_value = sum(r["amount"] or 0 for r in rows if r["status"] == "agent")
    market_value = sum(r["amount"] or 0 for r in rows if r["status"] == "market")
    return {"id": rep["id"], "previous": rep.get("previous"), "tender": rep["tender"], "library": rep["library"],
            "region": rep.get("region"), "vat_inclusive": (rep.get("policy") or {}).get("rates_include_vat", True),
            "summary": dict(s, agent_value=agent_value, market_value=market_value,
                            unpriced=sum(1 for r in rows if r["rate"] is None and r["kind"] == "measured"),
                            open_proposals=sum(1 for r in rows if r["agent_state"] == "open" and r["status"] == "agent"),
                            questions=len(qs), routed=sum(1 for v in routed.values() if v.get("to") == "sourcing")),
            "bills": bills, "rows": rows,
            "runs": {"qs": j.load("run.json", {}), "market": j.load("market_run.json", {})},
            "pdfs_ready": rep.get("pdfs") != "pending"}
