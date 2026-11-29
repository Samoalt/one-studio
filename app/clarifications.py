"""1.9.0 — the Tender Clarifications Register: where the tender contradicts itself, leaves a criterion blank, or asks for
something that changes how the bid must be made. Generated from the tender's own text right after it is read.

Studio never silently picks one of two contradictory instructions. Each item lists every statement with its page, says
which reading is safe (the one that satisfies both, where there is one), and stays open until a person records how it
was resolved (a clarification from the procuring entity, or an explicit decision). Open critical items block release.

    critical   a wrong reading can make the bid non-responsive (security amount or validity, BoQ format …)
    major      it changes what must be prepared or delivered
    info       worth knowing; nothing to decide
"""
import hashlib
import re
from datetime import datetime, timezone

from .requirements import W, readable, words_amount

AMT = r"(?:k\.?\s*shs?|kes|ksh)[\s\-.:=/]*([\d,]{5,}(?:\.\d{2})?)"
SEC = r"(?:tender|bid)\s*(?:security|bond|guarantee)(?!\s*-?\s*securing)|bank\s*guarantee"


def _flat(pages):
    return [(i + 1, re.sub(r"\s+", " ", p or "")) for i, p in enumerate(pages)]


def _quote(t: str, a: int, b: int, width: int = 220) -> str:
    """The sentence holding the match, from its start (or a word boundary just before the match)."""
    lo = t.rfind(". ", max(0, a - 160), a)
    lo = lo + 2 if lo >= 0 else max(0, a - 60)
    if lo > 0 and t[lo - 1].isalnum():
        sp = t.find(" ", lo, a)
        lo = sp + 1 if sp >= 0 else a
    return readable(t[lo: min(len(t), b + width)]).strip()[:300]


def _key(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _money(v: float) -> str:
    return f"KES {v:,.0f}"


def security_amounts(pages) -> list[dict]:
    """Every amount the tender states for the tender security, with page and wording."""
    out = []
    for pg, t in _flat(pages):
        for m in re.finditer(SEC, t, re.I):
            win = t[m.start(): m.end() + 260]
            if re.search(r"\[insert|\.\.\.\.|performance\s*security", win[:120], re.I):
                continue
            a = re.search(AMT, win, re.I)
            v = float(a.group(1).replace(",", "")) if a else None
            if v is None:
                w = re.search(r"(?:amount\s*of\s*)?(?:kenya\s*shillings)\s*\W{0,6}\s*([A-Za-z ,\-]{4,60}?(?:million|thousand)[A-Za-z ,\-]{0,40})", win, re.I)
                v = words_amount(w.group(1)) if w else None
            if v and v >= 10_000:
                out.append(dict(value=v, page=pg, quote=_quote(t, m.start(), m.end())))
    return out


def tender_validity(pages) -> tuple[int | None, int | None]:
    for pg, t in _flat(pages):
        m = re.search(r"(?:tenders?|bids?)\s*shall\s*remain\s*valid\s*for\s*(\d{2,3})", t, re.I) or \
            re.search(r"tender\s*validity\s*period\s*(?:shall\s*be|is|of)\s*(\d{2,3})\s*days", t, re.I)
        if m:
            return int(m.group(1)), pg
    return None, None


def security_validity(pages) -> list[dict]:
    """[{days, page, quote, how}] — explicit ('valid for 180 days') and relative ('30 days beyond the tender validity')."""
    out = []
    tv, tvp = tender_validity(pages)
    for pg, t in _flat(pages):
        for m in re.finditer(SEC, t, re.I):
            win = t[m.start(): m.end() + 260]
            e = re.search(r"valid\s*(?:for)?\s*(\d{2,3})\s*days", win, re.I)
            if e:
                out.append(dict(days=int(e.group(1)), page=pg, quote=_quote(t, m.start(), m.end()), how="stated"))
                continue
            r = re.search(r"(?:thirty|\(?(\d{2})\)?)\s*\(?(?:30)?\)?\s*days\s*beyond\s*(?:the\s*)?(?:original\s*)?(?:end\s*of\s*the\s*)?(?:tender\s*)?validity", win, re.I)
            if r and tv:
                extra = int(r.group(1)) if r.group(1) else 30
                out.append(dict(days=tv + extra, page=pg, quote=_quote(t, m.start(), m.end()),
                                how=f"{extra} days beyond the tender validity of {tv} days (page {tvp})"))
    return out


def experience_periods(pages) -> list[dict]:
    out = []
    for pg, t in _flat(pages):
        for m in re.finditer(r"(?:last|past)\s*(?:the\s*)?\(?([a-z]+|\d{1,2})\)?\s*(?:\(\s*(\d{1,2})\s*\))?\s*years", t, re.I):
            cut = t.rfind(". ", max(0, m.start() - 160), m.start())
            sent = t[(cut + 2 if cut >= 0 else max(0, m.start() - 160)): m.end() + 40]  # the sentence the period belongs to
            if not re.search(r"projects?|contracts?|similar\s*nature|completed|completion", sent, re.I):
                continue
            if re.search(r"audited|financial|practi[cs]ing|turn-?\s*over|payments?\s*received|litigation|arbitra|bank\s*statement", sent, re.I):
                continue
            n = m.group(2) or m.group(1)
            n = int(n) if n.isdigit() else {"three": 3, "five": 5, "ten": 10, "two": 2, "four": 4, "seven": 7, "fifteen": 15}.get(n.lower())
            if n:
                out.append(dict(years=n, page=pg, quote=_quote(t, m.start(), m.end())))
    return out


def build(pages: list[str], reg: dict | None = None) -> list[dict]:
    """The register for one tender. `reg` is requirements.read(pages) when already computed."""
    from . import requirements
    reg = reg or requirements.read(pages)
    items = []

    def add(kind, title, severity, statements, safe, decision=True):
        items.append(dict(key=_key(kind, *[s.get("page") for s in statements]), kind=kind, title=title, severity=severity,
                          statements=statements, safe=safe, decision=decision))

    amts = security_amounts(pages)
    distinct = sorted({a["value"] for a in amts})
    if len(distinct) > 1:
        st = []
        for v in distinct:
            first = list({a["page"]: a for a in amts if a["value"] == v}.values())[:2]
            st += [dict(text=f"{_money(v)}: “{a['quote']}”", page=a["page"], value=v) for a in first]
        add("security_amount", f"Tender security amount: {' versus '.join(_money(v) for v in distinct)}", "critical", st,
            f"Ask the procuring entity before the clarification deadline. Until answered, a security for {_money(max(distinct))} "
            "satisfies every statement; a lower amount risks rejection.")
    vals = security_validity(pages)
    dv = sorted({v["days"] for v in vals})
    if len(dv) > 1:
        st = []
        for d in dv:
            v = [x for x in vals if x["days"] == d][0]
            st.append(dict(text=f"{d} days ({v['how']}): “{v['quote']}”", page=v["page"], value=d))
        add("security_validity", f"Tender security validity: {' versus '.join(str(d) + ' days' for d in dv)}", "critical", st,
            f"Request the guarantee for at least {max(dv)} days from the tender opening date: the longer validity meets both statements.")
    rules = {r["key"]: r for r in reg.get("submission") or []}
    if "handwritten_boq" in rules:
        st = [dict(text=rules["handwritten_boq"]["text"], page=rules["handwritten_boq"]["page"])]
        if "electronic_only" in rules:
            st.append(dict(text=rules["electronic_only"]["text"], page=rules["electronic_only"]["page"]))
        add("boq_format", "The priced BoQ must be filled in by hand (indelible ink, not typed)" + (" — yet the tender is submitted electronically" if "electronic_only" in rules else ""),
            "critical", st, "Use Studio's priced BoQ as the worksheet: copy every rate and amount by hand in indelible ink onto the tender's own "
            "BoQ pages" + (", scan them and upload the scan with the electronic submission. Confirm with the procuring entity that a scanned "
                           "handwritten BoQ is what it expects." if "electronic_only" in rules else ". A typed BoQ is non-responsive under this tender."))
    if "hard_copy_security" in rules and "electronic_only" in rules:
        add("physical_delivery", "Electronic submission only, but the original tender security must be delivered by hand before opening", "major",
            [dict(text=rules["electronic_only"]["text"], page=rules["electronic_only"]["page"]),
             dict(text=rules["hard_copy_security"]["text"], page=rules["hard_copy_security"]["page"])],
            "Upload a copy of the guarantee with the tender and deliver the original to the address stated before the opening date and time.", decision=False)
    exp = experience_periods(pages)
    dy = sorted({e["years"] for e in exp})
    if len(dy) > 1:
        st = []
        for y in dy:
            e = [x for x in exp if x["years"] == y][0]
            st.append(dict(text=f"{y} years: “{e['quote']}”", page=e["page"], value=y))
        add("experience_period", f"Period for completed projects: {' versus '.join(str(y) + ' years' for y in dy)}", "major", st,
            f"Prefer projects completed within the last {min(dy)} years (they satisfy both); include older ones only to reach the count, and ask the procuring entity.")
    sc = reg.get("scorecard") or {}
    if sc.get("parameters") and sc.get("stated_total") and abs((sc.get("total") or 0) - sc["stated_total"]) > 0.01:
        add("scorecard_total", f"Technical marks add up to {sc['total']:g}, but the tender states a total of {sc['stated_total']}", "major",
            [dict(text="; ".join(f"{p['name']} {p['points']:g}" for p in sc["parameters"]), page=sc.get("page"))],
            "Ask how the marks are distributed; prepare for every listed parameter.")
    by_level = {}
    for p in reg.get("personnel") or []:
        by_level.setdefault(p["level"], []).append(p)
    for lv, ps in by_level.items():
        stated = next((p["group_count"] for p in ps if p.get("group_count")), None)
        if stated and stated != len(ps):
            add(f"personnel_{lv}", f"Key personnel ({lv}): the tender asks for {stated} but lists {len(ps)} roles", "major",
                [dict(text=f"{stated} No. {lv} holders; listed: {', '.join(p['role'] for p in ps)}", page=ps[0]["page"])],
                f"Propose a qualified person for every listed role ({len(ps)}): that satisfies both readings.")
    for pg, t in _flat(pages):
        if re.search(r"minimum\s*average\s*annual\s*construction\s*turnover[^\[]{0,90}\[\s*insert", t, re.I):
            add("blank_turnover", "Minimum average annual turnover is left blank in the qualification criteria", "info",
                [dict(text="“Minimum average annual construction turnover of Kenya Shillings [insert amount]”", page=pg)],
                "Studio evaluates turnover against the scoring instead (average annual turnover ≥ the project's expected annual turnover).", decision=False)
            break
    for pg, t in _flat(pages):
        if re.search(r"at\s*least\s*\(?\s*insert\s*number\s*\)?\s*of\s*contract", t, re.I):
            add("blank_contracts", "The number of similar contracts required is left blank in the qualification criteria", "info",
                [dict(text="“At least (insert number) of contract(s) of a similar nature …”", page=pg)],
                "The scoring asks for 3 projects of similar nature; Studio prepares 3.", decision=False)
            break
    return items


_CACHE: dict = {}


def for_tender(s, tender_id: int) -> list[dict]:
    """The register with each item's resolution (Tender.office['clarifications'])."""
    from . import requirements
    from .models import Document, Tender
    t = s.get(Tender, tender_id)
    seen, items = set(), []
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id).all():
        k = (d.id, d.sha256, len(d.pages or []))
        if k not in _CACHE:
            _CACHE[k] = build(d.pages or [], requirements.read_document(d))
        for it in [dict(x) for x in _CACHE[k]]:
            if it["key"] in seen:
                continue
            seen.add(it["key"])
            it["document_id"] = d.id
            items.append(it)
    res = ((t.office or {}).get("clarifications") or {}) if t else {}
    for it in items:
        r = res.get(it["key"])
        it["resolution"] = r
        it["open"] = it["decision"] and not r
    order = {"critical": 0, "major": 1, "info": 2}
    return sorted(items, key=lambda x: (not x["open"], order[x["severity"]]))


def resolve(s, tender_id: int, key: str, how: str, note: str, actor: str) -> None:
    from .models import Tender
    if how not in ("clarified", "decided", "reopen"):
        raise ValueError("Unknown resolution")
    if how != "reopen" and len(note.strip()) < 5:
        raise ValueError("Record how this was resolved (the procuring entity's answer, or the decision and why)")
    t = s.get(Tender, tender_id)
    o = dict(t.office or {})
    c = dict(o.get("clarifications") or {})
    if how == "reopen":
        c.pop(key, None)
    else:
        c[key] = dict(how=how, note=note.strip()[:2000], by=actor, at=datetime.now(timezone.utc).isoformat(timespec="minutes"))
    o["clarifications"] = c
    t.office = o
