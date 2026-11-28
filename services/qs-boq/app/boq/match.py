"""Match bill items to the rate library the way a QS would.

A QS prices "200mm thick walling" under "Masonry walling ... 7 N/mm2 ... cement and sand (1:4)"
as a different item from 150mm walling, and never prices m2 work with an m3 rate. So:
  1. Unit must agree (after normalising SM/m2, LM/m, No/Nr, CM/m3 ...).
  2. Specification attributes are compared: sizes (200mm, 63 x 50mm), concrete classes (Class 25,
     C25, 25MPa, 1:2:4), steel (Y10, A142, Grade 500), and key materials. A conflicting size or
     class is a strong penalty; a matching one is a bonus.
  3. Text similarity is measured on the item's own words and on its full context
     (headings > lead-in > sub-heading > item).
Result per item: best library rate, score 0-100, status matched | closest | none, and the reasons.
"""
import functools
import re
from rapidfuzz import fuzz, process

from .extract import full_description

STOP = set("""a an the and or of to in on at for with by as be is are all any other including include includes
complete approved equal similar etc e.t.c ditto supply supplying deliver delivering install installing fix fixing
provide providing allow for item items work works as described specified per detail details drawing drawings
architect engineer s.e structural engineer's architects shall must thick wide high deep size overall girth
average approx minimum maximum exceeding not over under than from into onto both each per mm m
internally externally generally following all-in havells breaking capacity premium quality grade range economy
dia type brand make equivalent ditto""".split())

COMPAT = {"m": {"m"}, "m2": {"m2"}, "m3": {"m3"}, "kg": {"kg"}, "t": {"t"}, "nr": {"nr", "set", "pair"},
          "set": {"set", "nr"}, "pair": {"pair", "nr"}, "item": {"item", "sum", "lot"}, "sum": {"sum", "item", "lot"},
          "lot": {"lot", "item", "sum"}, "l": {"l"}, "day": {"day"}, "week": {"week"}, "month": {"month"}, "hr": {"hr"},
          "point": {"point", "nr"}}


ABBR = [(r"\brender\b", "render plaster"), (r"\bform\s*-?\s*work\b", "formwork"), (r"\bsills?\b", "cill"), (r"\bhand\s*-?\s*packed\b", "handpacked"), (r"\bpp-?r(?:-c)?\b", "ppr"), (r"\bu\.?p\.?v\.?c\.?\b", "upvc"), (r"\bg\.?i\.?\s*pipe", "galvanised iron pipe"),
        (r"\btp\s*&\s*n\b|\btp/n\b|\btpn\b", "triple pole neutral"), (r"\bsp\b", "single pole"),
        (r"\bdp\b", "double pole"), (r"\btp\b", "triple pole"), (r"\bg\.?i\.?\b", "galvanised iron"),
        (r"\bm\.?s\.?\b", "mild steel"), (r"\bdb\b", "distribution board"), (r"\bdpc\b", "damp proof course"),
        (r"\bdpm\b", "damp proof membrane"), (r"\brc\b", "reinforced concrete"), (r"\bbrc\b", "brc mesh"),
        (r"\bc/w\b", "complete with"), (r"\bdia\.?\b", "diameter"), (r"\bnr\b|\bno\.\b", "number")]


def norm(t):
    t = (t or "").lower()
    for rx, rep in ABBR:
        t = re.sub(rx, rep, t).replace("ø", " dia ").replace("”", '"').replace("“", '"').replace("–", "-")
    t = re.sub(r"\b[dy](\d{1,2})\s*mm\b", r"\1mm", t)
    t = re.sub(r"(\d)\s*(mm|m|cm)\b", r"\1\2", t)
    t = re.sub(r"(\d)\s*x\s*(\d)", r"\1x\2", t)
    t = re.sub(r"[^a-z0-9.:x/\"\- ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_KB = None


def set_knowledge(kb):
    """Plug in the QS thesaurus (app/boq/kb.py); words are matched on their canonical form."""
    global _KB
    _KB = kb
    _tokens_cached.cache_clear()
    _work_cached.cache_clear()


def tokens(t):
    return list(_tokens_cached(t or ""))


@functools.lru_cache(maxsize=400000)
def _tokens_cached(t):
    return tuple(_tokens(t))


def _tokens(t):
    t = re.sub(r"\bpre\s*-?\s*cast\b", "precast", t or "", flags=re.I)
    t = re.sub(r"(?<=[A-Za-z])/(?=[A-Za-z])", " ", t)
    if _KB is not None:
        t = _KB.canon_text(t)
    out = [w for w in norm(t).split() if w not in STOP and len(w) > 1]
    return [_KB.canon_word(w) for w in out] if _KB is not None else out


STEEL_DENSITY = 7.85  # kg per m per 1000 mm2 of section


def steel_kg_per_m(text):
    """Mass per metre of a steel section from its description (CHS, RHS/SHS, angle, flat)."""
    t = (text or "").lower().replace("ø", " dia ")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:dia(?:meter)?\.?)?\s*x\s*(\d+(?:\.\d+)?)\s*mm?\s*(?:thick\s*)?(?:wall\s*)?(?:thick\s*)?chs|chs[^\d]*(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:dia\w*)?\s*x\s*(\d+(?:\.\d+)?)", t)
    if m or re.search(r"\bchs\b|circular hollow|tube|pipe", t):
        mm = m or re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:dia\w*)?\s*x\s*(\d+(?:\.\d+)?)\s*mm", t)
        if mm:
            g = [x for x in mm.groups() if x]
            d, th = float(g[0]), float(g[1])
            return round(3.14159 * (d - th) * th * STEEL_DENSITY / 1000, 3)
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*mm", t)
    if m:
        a, b, th = map(float, m.groups())
        if re.search(r"angle|\bl\b", t):
            return round((a + b - th) * th * STEEL_DENSITY / 1000, 3)
        if re.search(r"rhs|shs|hollow|box|tube", t) or True:
            return round(2 * (a + b - 2 * th) * th * STEEL_DENSITY / 1000, 3)
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*mm\s*(?:thick\s*)?flat", t)
    if m:
        a, th = map(float, m.groups())
        return round(a * th * STEEL_DENSITY / 1000, 3)
    return None


def attrs(t):
    """Specification attributes that must not conflict."""
    n = norm(t)
    a = {}
    n = re.sub(r"\b\d+(?:\.\d+)?mm\s+long\b", " ", n)                                     # lengths of precast units
    n = re.sub(r"\(\s*\d+(?:\.\d+)?mm[^)]*\)|\b\d+(?:\.\d+)?mm\s*(?:thick\s*)?joints?\b", " ", n)   # mortar joints are not sizes
    n2 = re.sub(r"(\d)\s*x\s*(\d)", r"\1x\2", re.sub(r"mm\s+(wide|high|deep|thick|long|girth)?\s*x\s*(\d)", r"mmx\2", n))
    a["size"] = set(re.findall(r"\b\d+(?:\.\d+)?(?:mm)?(?:x\d+(?:\.\d+)?(?:mm)?)*mm\b", n2))
    a["size"] |= {m + "mm" for m in re.findall(r"\b(\d+(?:\.\d+)?)\s*dia", n)}
    cls = set(re.findall(r"class\s*(\d{2})", n)) | set(re.findall(r"\bc(\d{2})(?:/\d{2})?\b", n)) | set(re.findall(r"\b(\d{2})\s*mpa", n))
    a["class"] = cls
    a["mix"] = set(re.findall(r"\b1:\d(?:\.\d)?:\d\b|\b1:\d\b", n))
    a["bar"] = set(re.findall(r"\b[ry](\d{1,2})\b", n)) | set(re.findall(r"\ba(\d{3})\b", n))
    raw = (t or "").lower()
    a["amp"] = set(re.findall(r"(?<![\d.])(\d{1,3})\s?a\b", raw))
    for grp in re.findall(r"(?<![\d.])((?:\d{1,3}\s*[,&]\s*)+\d{1,3})\s*a\b", raw):
        a["amp"] |= set(re.findall(r"\d{1,3}", grp))
    m_ = re.search(r"(?<![\d.])(\d{1,3})\s*-\s*(\d{1,3})\s*a\b", raw)
    if m_:
        a["amp"] |= {str(x) for x in range(int(m_.group(1)), int(m_.group(2)) + 1)}
    a["core"] = set(re.findall(r"\b(\d)c\b|\b(\d)\s*core", n))
    a["core"] = {x for tup in a["core"] for x in (tup if isinstance(tup, tuple) else (tup,)) if x}
    for lo, hi in re.findall(r"\b(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)mm\b", n):
        a["size"] |= {lo + "mm", hi + "mm"}
    a["csa"] = set(re.findall(r"(\d+(?:\.\d+)?)\s*mm\s*(?:2|sq|²)", (t or "").lower().replace(" mm2", "mm2")))
    nums = []
    for sz in a["size"]:
        nums += [float(x) for x in re.findall(r"\d+(?:\.\d+)?", sz)]
    a["nums"] = tuple(nums)
    m = re.search(r"\b[ry](\d{1,2})\s*(?:to|-|–)\s*[ry](\d{1,2})\b", n)
    a["bar_range"] = (int(m.group(1)), int(m.group(2))) if m else None
    return a


def _fmt(x):
    return f"{x:g}"


def attr_score(item_a, lib_a):
    """+ for agreeing specification, - for conflicting; 0 when the library entry is silent."""
    s, why = 0.0, []
    if lib_a.get("bar_range"):
        lo, hi = lib_a["bar_range"]
        dias = {int(float(x[:-2])) for x in item_a["size"] if re.fullmatch(r"\d+(\.\d+)?mm", x)} | {int(x) for x in item_a["bar"] if x.isdigit() and len(x) <= 2}
        if dias:
            if all(lo <= d <= hi for d in dias):
                s += 9; why.append(f"bar {','.join(map(str, sorted(dias)))}mm within Y{lo}-Y{hi}")
            else:
                s -= 20; why.append(f"bar differs (item {','.join(map(str, sorted(dias)))}mm, rate Y{lo}-Y{hi})")
    # sizes: compare the numbers (305 x 305 x 150mm agrees with "305 x 305mm ... 150mm thick")
    from collections import Counter as _C
    Ln, In = _C(lib_a["nums"]), _C(item_a["nums"])
    # treat 300 vs 305 (imperial/metric) as the same size
    free = list(In.elements())
    snapped = []
    for x in Ln.elements():
        hit = next((y for y in free if abs(x - y) <= 0.03 * max(x, y, 1)), None)
        if hit is not None:
            free.remove(hit); snapped.append(hit)
        else:
            snapped.append(x)
    Ln = _C(snapped)
    if Ln:
        if In and Ln == In:
            s += 9; why.append(f"size {'/'.join(map(_fmt, sorted(Ln.elements())))}mm agrees")
        elif In and not (Ln - In):
            s += 1; why.append(f"size partly differs (rate {'/'.join(map(_fmt, sorted(Ln.elements())))}mm covers only part of item {'/'.join(map(_fmt, sorted(In.elements())))})")
        elif In and (Ln & In):
            s -= 14; why.append(f"size partly differs (item {'/'.join(map(_fmt, sorted(In.elements())))}, rate {'/'.join(map(_fmt, sorted(Ln.elements())))})")
        elif In:
            s -= 20; why.append(f"size differs (item {'/'.join(map(_fmt, sorted(In.elements())))}mm, rate {'/'.join(map(_fmt, sorted(Ln.elements())))}mm)")
        else:
            s -= 3
    for k, w in (("class", 12), ("mix", 8), ("bar", 8), ("amp", 8), ("core", 6), ("csa", 10)):
        L, I = lib_a[k], item_a[k]
        if not L:
            continue
        if L & I:
            s += w
            why.append(f"{k} {','.join(sorted(L & I))} agrees")
        elif I:
            s -= 2.2 * w
            why.append(f"{k} differs (item {','.join(sorted(I))}, rate {','.join(sorted(L))})")
        else:
            s -= 0.4 * w
    return s, why


class Library:
    def __init__(self, rates):
        self.rates = rates
        for r in self.rates:
            # rate books carry numbers where text is expected (a trade coded 12, a description that is a size):
            # always text from here on
            r["trade"] = str(r["trade"]).strip() if r.get("trade") not in (None, "") else None
            r["description"] = str(r.get("description") if r.get("description") is not None else "")
            r["_norm"] = " ".join(tokens(((r.get("trade") or "") + " " + r["description"])))
            r["_own"] = " ".join(tokens(r["description"]))
            r["_attrs"] = attrs(r.get("attr_text") or r["description"])
        self.by_code = {r["code"]: r for r in rates if r.get("code")}
        self.vocab = set()
        self.index = {}
        for n_, r in enumerate(rates):
            ws_ = _words((r.get("trade") or "") + " " + r["description"])
            self.vocab |= ws_
            for w in ws_:
                self.index.setdefault(w, set()).add(id(r))

    def candidates(self, unit, thickness=None, area=None, kg_per_m=None):
        if unit is None:
            return self.rates
        ok = COMPAT.get(unit, {unit})
        out = [r for r in self.rates if r["unit"] in ok or r["unit"] is None]
        if unit == "m2" and thickness:
            # a QS prices "100mm thick slab" (m2) from the m3 concrete rate x 0.10
            for r in self.rates:
                if r["unit"] == "m3" and re.search(r"concrete|class \d|hardcore|fill|murram|ballast|gravel|blinding|screed", r["description"], re.I) \
                        and not re.search(r"mortar", r["description"], re.I):
                    c = dict(r)
                    c["rate"] = round(r["rate"] * thickness / 1000, 2)
                    c["unit"] = "m2"
                    c["converted"] = f"{r['rate']:,.0f}/m3 x {thickness / 1000:g} m thick"
                    c["_norm"], c["_own"], c["_attrs"] = r["_norm"], r["_own"], r["_attrs"]
                    out.append(c)
        if unit == "m" and thickness:
            # "DPC to 200mm walls" (m) from the m2 rate x 0.20
            for r in self.rates:
                if r["unit"] == "m2" and re.search(r"damp proof|dpc|dpm|membrane|hessian|bitumen|felt", r["description"], re.I):
                    c = dict(r)
                    c["rate"] = round(r["rate"] * thickness / 1000, 2)
                    c["unit"] = "m"
                    c["converted"] = f"{r['rate']:,.0f}/m2 x {thickness / 1000:g} m wide"
                    c["_norm"], c["_own"], c["_attrs"] = r["_norm"], r["_own"], r["_attrs"]
                    out.append(c)
        if unit == "nr" and area:
            # "Window 2700 x 2400mm" (No.) from the per-m2 rate x 6.48 m2
            for r in self.rates:
                if r["unit"] == "m2" and re.search(r"window|door|grille|panel|gate|louvre|louver|screen|shutter", r["description"], re.I):
                    c = dict(r)
                    c["rate"] = round(r["rate"] * area, 2)
                    c["unit"] = "nr"
                    c["converted"] = f"{r['rate']:,.0f}/m2 x {area:g} m2"
                    c["_norm"], c["_own"], c["_attrs"] = r["_norm"], r["_own"], r["_attrs"]
                    out.append(c)
        if unit in ("m", "kg") and kg_per_m:
            for r in self.rates:
                if r["unit"] == ("kg" if unit == "m" else "m") and re.search(r"steel|hollow|section|angle|channel|tube", r["description"], re.I):
                    c = dict(r)
                    if unit == "m":
                        c["rate"] = round(r["rate"] * kg_per_m, 2)
                        c["converted"] = f"{r['rate']:,.0f}/kg x {kg_per_m:g} kg/m"
                    else:
                        c["rate"] = round(r["rate"] / kg_per_m, 2)
                        c["converted"] = f"{r['rate']:,.0f}/m / {kg_per_m:g} kg/m"
                    c["unit"] = unit
                    c["_norm"], c["_own"], c["_attrs"] = r["_norm"], r["_own"], r["_attrs"]
                    out.append(c)
        return out

    def match(self, item, top=3):
        own_raw = " ".join(x for x in [item.get("resolved") or item["text"]] if x)
        th = re.findall(r"(\d+(?:\.\d+)?)\s*mm\s*(?:average\s+)?thick", own_raw, re.I) or \
            (re.findall(r"to\s+(\d+(?:\.\d+)?)\s*mm\s+(?:thick\s+)?wall", own_raw, re.I) if item["unit"] == "m" else []) or \
            re.findall(r"thick(?:ness)?\s*(\d+(?:\.\d+)?)\s*mm", own_raw, re.I)
        thickness = float(th[0]) if th else None
        area = None
        if item["unit"] == "nr":
            m_ = re.search(r"(\d{3,4})\s*(?:mm)?\s*x\s*(\d{3,4})\s*(?:mm)?", own_raw, re.I)
            if m_ and re.search(r"window|door|grille|gate|panel|louv|screen|shutter", own_raw + " " + (item.get("leadin") or ""), re.I):
                area = round(float(m_.group(1)) * float(m_.group(2)) / 1e6, 3)
        kgm = steel_kg_per_m(own_raw) if item["unit"] in ("m", "kg") and re.search(r"chs|rhs|shs|hollow|angle|tube|channel|flat|handrail|steel", own_raw + " " + (item.get("leadin") or ""), re.I) else None
        cands = self.candidates(item["unit"], thickness, area, kgm)
        if not cands:
            return None, []
        own_text = " ".join(x for x in [item.get("sub"), item.get("resolved") or item["text"]] if x)
        ctx_text = full_description(item)
        ctx = _words(ctx_text)
        # only words the library knows can tell rates apart ("ribbed", "provisional" cannot)
        # what the item IS usually lives in the lead-in ("Insitu concrete class 15", "Mesh fabric reinforcement");
        # the item line adds where/what size. Read them in that order, as a QS does.
        lead = (item.get("leadin") or "").split(" | ")[-1]
        lead_seq = [w for w in _seq(lead) if _known(w, self.vocab)][:8]
        own_seq = [w for w in _seq(own_text) if _known(w, self.vocab)]
        # the item's own work words, plus work words in the opening of its lead-in (where the trade is named)
        own_for_work = re.split(r"\bto (?:receive|take)\b|\bready for\b|\bfor receiving\b", own_text, flags=re.I)[0]
        item_work = _work(_seq(own_for_work)) + _work(_seq(lead)[:8])
        if not _work(_seq(own_text)):
            # the item line only says WHERE ("Concrete/masonry surfaces"); WHAT is in the lead-in
            own_seq = lead_seq + [w for w in own_seq if w not in lead_seq]
        lead_first = own_seq[:4] + [w for w in lead_seq if w not in own_seq[:4]] + own_seq[4:]
        own = set(own_seq)
        # sizes belong to the item line when it gives any ("200mm thick walling"); class, mix, bar
        # and rating usually come from the lead-in ("concrete class 25 in:"), so take those from context
        ia = attrs(ctx_text)
        io = attrs(own_text)
        if io["size"]:
            ia["size"], ia["nums"] = io["size"], io["nums"]
        # shortlist cheaply, then score with QS rules
        pool = [r["_norm"] for r in cands]
        short = {i for _, _, i in process.extract(" ".join(tokens(ctx_text)), pool, scorer=fuzz.token_set_ratio, limit=30)}
        short |= {i for _, _, i in process.extract(" ".join(tokens(own_text)), [r["_own"] for r in cands],
                                                   scorer=fuzz.token_set_ratio, limit=30)}
        # plus every rate that shares at least two of the item's words (catches terse rate books)
        words = set(own_seq) | set(lead_seq)
        cnt = {}
        for w in words:
            for rid in self.index.get(w, ()):
                cnt[rid] = cnt.get(rid, 0) + 1
        need = 2 if len(words) > 2 else 1
        iw = set(item_work)
        for i, r in enumerate(cands):
            rid = id(r) if not r.get("converted") else id(next((x for x in self.rates if x["code"] == r["code"]), r))
            if cnt.get(rid, 0) >= need or (iw and set(r.setdefault("_heads_all", _work(_seq(r["description"])))) & iw):
                short.add(i)
        scored = []
        for i in short:
            r = cands[i]
            lw = r.setdefault("_words", _words(r["description"]))
            lw_own = r.setdefault("_words_own", _words(r.get("attr_text") or r["description"]) or lw)
            if not lw:
                continue
            # what the item says first matters most; read with and without its lead-in, keep the better
            rev = max(_wcover(own_seq, lw) if own_seq else 0.0, _wcover(lead_first, lw) if lead_first else 0.0) \
                if (own_seq or lead_first) else _cover(ctx, lw)
            cov = _cover(lw_own, ctx)             # how much of the rate's own description the item supports
            base = 100 * (rev * cov) ** 0.5
            ia_r = ia
            if r.get("converted") and ("/m3" in r["converted"] or "/m2 x" in r["converted"] and "wide" in r["converted"] or "m2" in r["converted"] or "kg" in r["converted"]):
                ia_r = dict(ia, size=set(), nums=())
            a, why = attr_score(ia_r, r["_attrs"])
            if r.get("converted"):
                why = why + [f"converted: {r['converted']}"]
            # the kind of work must agree: a plaster item is not priced as tiles, a door not as a bolt
            if "_head" not in r:
                parts = r["description"].split(" - ")
                r["_head"] = _work(_seq(parts[0])) if len(parts) > 1 and _work(_seq(parts[0])) else _work(_seq(r["description"]))[:1]
            lib_head = r["_head"]
            if item_work and lib_head and not (set(lib_head) & set(item_work)) and not any(
                    set(item_work) & COMPAT_WORK.get(h, set()) for h in lib_head):
                a -= 22
                why.append(f"work differs (item {'/'.join(item_work[:3])}, rate {lib_head[0]})")
            # an electrical rate does not price a plumbing item and vice versa
            idom = _domain(" ".join(item.get("headings") or []) + " " + (item.get("group") or ""))
            ldom = r.setdefault("_dom", _domain(r.get("trade") or ""))
            if idom and ldom and idom != ldom:
                a -= 20
                why.append(f"trade differs (item {idom}, rate {ldom})")
            im = _mats(set(own_seq)) or _mats(set(_seq(lead))) or _mats(set(_seq(item.get("sub") or "")))
            lm = _mats(lw)
            if im and lm and not (im & lm):
                a -= 25
                why.append(f"material differs (item {','.join(sorted(im))}, rate {','.join(sorted(lm))})")
            for w in own | ctx:                    # "unequal tee" is not an "equal tee"
                if re.match(r"^(un|non)", w) and w[2:] in lw and w not in lw or w.startswith("non") and w[3:] in lw and w not in lw:
                    a -= 25
                    why.append(f"'{w}' vs '{w[3:] if w.startswith('non') else w[2:]}' differs")
                    break
            unit_bonus = 3 if r["unit"] == item["unit"] else 0
            tw = r.setdefault("_trade_words", {w for w in _words((r.get("trade") or "") + " " + (r["description"].split(" - ")[0] if " - " in r["description"] else ""))
                                               if w not in ("works", "work", "products", "others", "other", "general", "fittings")})
            if tw and (tw & ctx):
                unit_bonus += 8
            raw = base + a + unit_bonus
            score = max(0.0, min(100.0, raw))
            if cov < 0.66:
                why = why + [f"only {cov:.0%} of the rate's description is supported by the item"]
            scored.append((score, r, why, cov, raw))
        scored.sort(key=lambda t: -t[4])                     # rank on the uncapped score
        scored = [t[:4] for t in scored]
        return (scored[0] if scored else None), scored[:top]


def _words(t):
    return {w for w in tokens(t) if not re.search(r"\d", w) and len(w) > 2}


MATERIALS = {"masonry", "stone", "brick", "concrete", "timber", "hardwood", "softwood", "steel", "aluminium",
             "copper", "ppr", "upvc", "pvc", "hdpe", "glass", "ceramic", "porcelain", "terrazzo", "granite",
             "murram", "hardcore", "gypsum", "cement", "galvanised", "cast"}


def _domain(t):
    t = (t or "").lower()
    if re.search(r"electric", t):
        return "electrical"
    if re.search(r"mechanical|plumbing|drainage|sanitary|fire fighting|fire alarm", t):
        return "plumbing"
    return None


def _mats(words):
    return {w for w in words if w in MATERIALS} - {"cement"}


WORK = ["undercoat", "skim", "purlin", "rafter", "strut", "batten", "plaster", "render", "screed", "paint", "emulsion", "primer", "varnish", "tile", "formwork", "walling",
        "hardcore", "blinding", "excavat", "reinforcement", "bars", "mesh", "pipe", "valve", "tee", "elbow", "bend",
        "reducer", "union", "socket", "cable", "switch", "mcb", "breaker", "board", "lamp", "luminaire", "door", "window",
        "frame", "lock", "bolt", "handle", "hinge", "roof", "sheet", "gutter", "fascia", "timber", "ceiling", "skirting",
        "cill", "coping", "kerb", "paving", "membrane", "damp", "insulation", "glazing", "sink", "basin", "toilet",
        "urinal", "tap", "shower", "tank", "pump", "extinguisher", "alarm", "detector", "trunking", "conduit", "dryer",
        "mirror", "holder", "rail", "grating", "manhole", "fence", "gate", "termite", "cladding", "slab", "beam",
        "column", "joist", "truss", "purlin", "louver", "louvre", "ventilation"]


# a rate for the left-hand work also prices these items ("STRUCTURAL TIMBER" prices purlins and rafters)
COMPAT_WORK = {"timber": {"rafter", "purlin", "joist", "truss", "fascia", "frame", "skirting"},
               "formwork": {"column", "beam", "slab", "footing", "edge", "side", "soffit"},
               "plaster": {"screed"}, "screed": {"plaster"},
               "pipe": {"tee", "elbow", "bend", "reducer", "union", "socket"},
               "reinforcement": {"bars", "mesh"}, "walling": set(), "paint": {"emulsion", "primer", "varnish"}}

SAME_WORK = {"render": "plaster", "louvre": "louver", "bars": "reinforcement", "mesh": "reinforcement", "breaker": "mcb"}


def _work(words_in_order):
    return list(_work_cached(tuple(words_in_order)))


@functools.lru_cache(maxsize=400000)
def _work_cached(words_in_order):
    out = []
    for w in words_in_order:
        for k in WORK:
            if w.startswith(k):
                k = SAME_WORK.get(k, k)
                if k not in out:
                    out.append(k)
    return out


def _seq(t):
    seen, out = set(), []
    for w in tokens(re.sub(r"\bpre\s+cast\b", "precast", t, flags=re.I)):
        if not re.search(r"\d", w) and len(w) > 2 and w not in seen:
            seen.add(w); out.append(w)
    return out


def _wcover(seq, b):
    """Position-weighted share of the item's words found in the rate: the head noun phrase
    ("ventilation blocks") outweighs trailing workmanship words ("bedded in cement and sand")."""
    tot = hit = 0.0
    for i, w in enumerate(seq):
        wt = 1.0 / (1.0 + 0.18 * i)
        tot += wt
        if w in b or any(fuzz.ratio(w, x) >= 86 for x in b if abs(len(x) - len(w)) <= 3 and x[:2] == w[:2]):
            hit += wt
    return hit / tot if tot else 0.0


def _known(w, vocab):
    return w in vocab or any(fuzz.ratio(w, x) >= 86 for x in vocab if abs(len(x) - len(w)) <= 3 and x[:2] == w[:2])


def _cover(a, b):
    """Share of words in a that appear in b (tolerating plurals/typos)."""
    if not a:
        return 0.0
    hit = 0
    for w in a:
        if w in b or any(fuzz.ratio(w, x) >= 86 for x in b if abs(len(x) - len(w)) <= 3 and x[:2] == w[:2]):
            hit += 1
    return hit / len(a)
