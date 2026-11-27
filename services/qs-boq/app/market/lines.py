"""Which BoQ lines need a market price, described the way a supplier search needs them."""
import re

_BOILER = re.compile(r"\b(supply|deliver|install|installation|fix|fixing|test|testing|commission|commissioning|and|"
                     r"complete with all|all necessary|accessories|as specified|or equal(ly)? approved|or approved equivalent|"
                     r"to the satisfaction of the (engineer|architect)|including|allow for)\b", re.I)


def hint(it):
    t = " ".join(x for x in [(it.get("leadin") or "").split(" | ")[-1], it.get("sub") or "", it.get("resolved") or it["text"]] if x)
    t = _BOILER.sub(" ", t)
    t = re.sub(r"[:;,()]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:160]


def line(it, routed=None):
    from ..boq.match import attrs
    a = attrs(it.get("full_description") or it["text"])
    spec = {k: sorted(v) for k, v in a.items() if isinstance(v, set) and v}
    return {"item_id": it["id"], "page": it["page"], "ref": it["ref"], "bill": it.get("group"),
            "leadin": it.get("leadin"), "unit": it["unit"], "qty": it["qty"], "status": it["status"],
            "current_rate": it["rate"], "description": it.get("full_description") or it.get("resolved") or it["text"],
            "search_hint": hint(it), "spec": spec, "routed_reason": (routed or {}).get("reason")}


def sourcing_lines(report, routed=None, item_ids=None, statuses=None):
    """Lines for the market agent, in bill order: the ones the QS agent routed to sourcing, plus explicit item_ids,
    plus (optionally) every measured line in the given statuses."""
    routed = {k: v for k, v in (routed or {}).items() if v.get("to") == "sourcing"}
    want = set(item_ids or []) | set(routed)
    st = set((statuses or "").split(",")) - {""}
    out = []
    for it in report["items"]:
        if it["kind"] != "measured":
            continue
        if it["id"] in want or it["status"] in st:
            out.append(line(it, routed.get(it["id"])))
    return out
