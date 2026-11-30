"""The QS resolution ladder: how one bill line gets its rate.

Each line goes down the ladder and stops at the first step that prices it with confidence:

  1. learned   a QS already decided this wording -> that rate (exact or near-identical wording)
  2. matched   the rate book has the item (thesaurus-aware; unit, size, class, material agree)
  3. converted the rate book has it in another unit; converted by thickness / width / area / kg per m
  4. built-up  composite item priced from components by a recipe (knowledge/recipes.json)
  5. scaled    same family, different size or class: interpolated between neighbouring rates
  6. derived   extra-over item priced from its base fitting/operation
  7. closest   nearest sensible rate, flagged for the QS
  8. policy    preliminaries, allowances and percentages from the company's pricing policy (second pass)
  9. none      left for the QS (or a supplier quote) - and whatever the QS decides is learned (step 1)

Every priced line carries `basis`: the working a QS can check.
"""
import re

from rapidfuzz import fuzz

from .extract import full_description
from .kb import signature
from .match import Library, set_knowledge, _work, _seq, attrs

ORDER = ["user", "fixed", "learned", "matched", "converted", "built_up", "scaled", "derived", "agent", "market", "closest", "policy",
         "included", "descriptive", "none"]


def _num_key(text):
    """First size in a description, used to order a product family (25mm, 32mm, 50mm ...)."""
    n = re.sub(r"\(\s*[\d\s/]+\"?\s*\)", " ", (text or "").lower())
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|a\b|kva|kw|way|core|sq)", n) or re.search(r"\b(\d+(?:\.\d+)?)\b", n)
    return float(m.group(1)) if m else None


def _class_key(text):
    m = re.search(r"class\s*(\d{2})|\bc(\d{2})\b|(\d{2})\s*mpa", (text or "").lower())
    return float(next(g for g in m.groups() if g)) if m else None


def _stem(text):
    t = re.sub(r"\(\s*[\d\s/]+\"?\s*\)", " ", (text or "").lower())
    t = re.sub(r"\d+(?:\.\d+)?(?:\s*(?:mm|m|a|kva|kw|way|core|mm2|sq))?", " ", t)
    return re.sub(r"[^a-z ]+", " ", t)


class Pricer:
    def __init__(self, rates, kb, library_key="default", company_rates=None):
        self.kb = kb
        set_knowledge(kb)
        tagged = []
        for r in company_rates or []:
            r = dict(r)
            r["source"] = (r.get("source") or "company price list") + " [company]"
            r["company"] = True
            tagged.append(r)
        self.lib = Library(tagged + list(rates))
        self.by_code = {}
        for r in self.lib.rates:
            if r.get("code"):
                self.by_code.setdefault(r["code"], r)
        self.library_key = library_key
        self.maps = kb.mappings(library_key)
        self.pol = kb.policy
        self.threshold = float(self.pol.get("match_threshold", 80))
        self.floor = float(self.pol.get("closest_floor", 50))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _m(r):
        return {"code": r.get("code"), "description": r.get("display") or r["description"], "unit": r["unit"],
                "rate": r["rate"], "trade": r.get("trade"), "source": r.get("source"),
                "converted": r.get("converted")}

    def _done(self, it, status, rate, basis, match=None, score=None, components=None):
        it["status"], it["rate"] = status, (round(rate, 2) if rate is not None else None)
        it["basis"] = [b for b in basis if b]
        it["match"] = match
        it["score"] = round(score, 1) if score is not None else None
        it["components"] = components or []
        if rate is not None and it.get("qty") is not None:
            it["amount"] = round(it["rate"] * it["qty"], 2)
        return it

    # ------------------------------------------------------------------ the ladder
    def price(self, it, override=None):
        it.update(rate=None, amount=None, status=None, score=None, match=None, alternatives=[], basis=[], components=[])
        it["full_description"] = full_description(it)
        it["signature"] = signature(it)
        if override is not None:
            return self._user(it, override)
        if it["kind"] == "fixed":
            q = it["qty"] or 1.0
            it["qty"] = q
            return self._done(it, "fixed", it["given_amount"] / q, ["Amount printed in the tender; not changed"])
        if it["kind"] in ("percent", "prelim"):
            it["status"] = "pending_policy"
            return it
        r = self._learned(it)
        if r:
            return r
        best, top = self.lib.match(it, top=5)
        it["alternatives"] = [{"code": r_.get("code"), "description": r_.get("display") or r_["description"],
                               "unit": r_["unit"], "rate": r_["rate"], "score": round(s, 1),
                               "converted": r_.get("converted")} for s, r_, _, _ in top[:3]]
        if best:
            score, r_, why, cov = best
            conflict = any("differs" in w for w in why) or cov < 0.66
            if score >= self.threshold and not conflict:
                st = "converted" if r_.get("converted") else "matched"
                return self._done(it, st, r_["rate"], [f"{r_.get('code')}: {r_.get('display') or r_['description']}",
                                                       r_.get("converted") and f"converted: {r_['converted']}"],
                                  self._m(r_), score)
        rec = self._recipe(it)
        if rec:
            return rec
        if best:
            # try the best candidate first, then any near candidate whose only problem is its size/class
            for cand in [best] + [t for t in top if t is not best]:
                sc = self._scale(it, cand)
                if sc:
                    return sc
        eo = self._extra_over(it)
        if eo:
            return eo
        if best:
            score, r_, why, cov = best
            weak_trade = any("work differs" in w for w in why) and score < 60
            if score >= self.floor and not weak_trade:
                return self._done(it, "closest", r_["rate"],
                                  [f"Closest: {r_.get('code')} {r_.get('display') or r_['description']}"] + why +
                                  [r_.get("converted") and f"converted: {r_['converted']}"], self._m(r_), score)
            it["basis"] = [f"Nearest rate scored {score:.0f}/100 - too far to use"] + why[:2]
        else:
            it["basis"] = [f"No rate in the library with a unit compatible with '{it['unit']}'"]
        if re.search(r"\b(allow for|allow for all|keeping|upholding|testing and commissioning|commission|inspect all|attendance|making good|builders?.? work)\b",
                     (it.get("resolved") or it["text"]).lower()) and it["unit"] in ("item", "sum", "lot", None):
            it["status"] = "pending_policy"
            it["allowance"] = True
            return it
        it["status"] = "none"
        return it

    def _market(self, it, ov):
        """A price found by the sourcing module (online supplier / marketplace / public contract price)."""
        mp = self.kb.policy.get("market_prices", {})
        price = float(ov.get("price", ov.get("rate")))
        basis = []
        src = ov.get("sources") or ([{"supplier": ov.get("supplier"), "url": ov.get("source_url"), "price": price,
                                      "as_of": ov.get("as_of")}] if ov.get("source_url") or ov.get("supplier") else [])
        for x in src[:5]:
            basis.append(f"Market: {x.get('supplier') or '?'} {x.get('price', '')} ({x.get('as_of') or 'date?'}) {x.get('url') or ''}".strip())
        rate = price
        vat_in = self.kb.policy.get("rates_include_vat", True)
        if ov.get("vat") == "excl" and vat_in:
            rate *= 1 + mp.get("vat_pct", 16.0) / 100
            basis.append(f"+{mp.get('vat_pct', 16.0):g}% VAT to match the rate book (VAT-inclusive)")
        elif ov.get("vat") == "incl" and not vat_in:
            rate /= 1 + mp.get("vat_pct", 16.0) / 100
            basis.append(f"VAT removed to match the rate book (VAT-exclusive)")
        if ov.get("price_basis", "supply") == "supply":
            up = float(mp.get("supply_only_uplift_pct") or 0)
            if up:
                rate *= 1 + up / 100
                basis.append(f"+{up:g}% supply-only to supply-and-fix uplift (company policy)")
            else:
                basis.append("Supply-only price; no fixing uplift set in policy (market_prices.supply_only_uplift_pct)")
        if ov.get("confidence") is not None:
            basis.append(f"Sourcing confidence {ov['confidence']}")
        return self._done(it, "market", round(rate, 2), basis)

    def _agent(self, it, ov):
        """A QS-agent proposal: rate computed from rate-book components by the agent tools, not yet accepted."""
        basis = [f"Agent proposal (confidence {ov.get('confidence', 0):.0%}): {ov.get('rationale', '')}"]
        basis += [f"Spec: {r}" for r in ov.get("spec_refs") or []]
        basis += [f"{a['name']} +{a['pct']:g}%" + (f" ({a['reason']})" if a.get("reason") else "") for a in ov.get("allowances") or []]
        comps = [dict(c) for c in ov.get("components") or []]
        return self._done(it, "agent", float(ov["rate"]), basis, None, None, comps)

    def _user(self, it, ov):
        from .structure import NEVER_PRICED
        if it.get("row_class") in NEVER_PRICED or it.get("row_class") in ("prelim_included", "prelim_uncertain"):
            # a QS price on a row the reader did not treat as payable is an explicit reclassification, recorded, so the
            # workbook, the priced pages and the reconciliation count the same rows
            it["reclassified"] = dict(was=it["row_class"], by="QS price")
            it["row_class"] = "prelim_obligation" if it.get("kind") == "prelim" else "lump_sum"
        if isinstance(ov, dict) and ov.get("source") == "market":
            return self._market(it, ov)
        if isinstance(ov, dict) and ov.get("source") == "agent":
            return self._agent(it, ov)
        if isinstance(ov, dict):
            code = ov.get("code")
            if code and code in self.by_code:
                r = self.by_code[code]
                f = float(ov.get("factor", 1))
                return self._done(it, "user", r["rate"] * f,
                                  [f"QS chose {code}: {r.get('display') or r['description']}" + (f" x {f:g}" if f != 1 else "")],
                                  self._m(r))
            return self._done(it, "user", float(ov["rate"]), [ov.get("note") or "Rate set by the QS"], components=ov.get("components"))
        return self._done(it, "user", float(ov), ["Rate set by the QS"])

    def _learned(self, it):
        d = self.maps.get(it["signature"])
        how = "same wording"
        if d is None and self.maps:
            unit = it["unit"]
            own = it["signature"].split("|", 1)[1]
            best, bk = 0, None
            for k in self.maps:
                ku, kt = k.split("|", 1)
                if ku != str(unit):
                    continue
                s = fuzz.token_sort_ratio(own, kt)
                if s > best:
                    best, bk = s, k
            if best >= 95 and attrs(own)["nums"] == attrs(bk.split("|", 1)[1])["nums"]:
                d, how = self.maps[bk], f"near-identical wording ({best:.0f}%)"
        if d is None:
            return None
        if d.get("code") and d["code"] in self.by_code:
            r = self.by_code[d["code"]]
            f = float(d.get("factor", 1))
            return self._done(it, "learned", r["rate"] * f,
                              [f"Learned ({how}, saved {d.get('saved')}): {d['code']} {r.get('display') or r['description']}"
                               + (f" x {f:g}" if f != 1 else "")], self._m(r), 100)
        if d.get("rate") is not None:
            return self._done(it, "learned", float(d["rate"]),
                              [f"Learned ({how}, saved {d.get('saved')}): QS rate {float(d['rate']):,.2f}" + (f" - {d['note']}" if d.get("note") else "")],
                              None, 100)
        return None

    # ------------------------------------------------------------------ recipes
    def _recipe(self, it):
        text = " ".join(x for x in [(it.get("leadin") or "").split(" | ")[-1], it.get("sub"), it.get("resolved") or it["text"]] if x)
        low = text.lower()
        for rec in self.kb.recipes:
            w = rec.get("when", {})
            if w.get("unit") and it["unit"] not in w["unit"]:
                continue
            m = re.search(w.get("pattern", "$^"), low, re.I | re.S)
            if not m:
                continue
            env = {"coats": _coats(low), "w": None, "h": None, "t": None}
            for k, g in (rec.get("params") or {}).items():
                try:
                    env[k] = float(m.group(g))
                except (IndexError, TypeError, ValueError):
                    env[k] = None
            th = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:\(minimum\)\s*)?(?:average\s+)?(?:thick|two coat|one coat|three coat|two-coat)", low)
            env["thick"] = th.group(1) if th else ""
            from .match import steel_kg_per_m
            env["steel_kg_per_m"] = steel_kg_per_m(low)
            g = re.findall(r"(\d+(?:\.\d+)?)\s*mm\s*(?:extreme\s*)?girth|girth[^\d]{0,40}?(\d+(?:\.\d+)?)\s*mm", low)
            g = [float(a or b) for a, b in g]
            env["girth_m"] = max(g) / 1000 if g else None
            env["per_m"] = env["girth_m"] if it["unit"] == "m" else 1.0
            fc = re.findall(r"\b(one|two|three|four|1|2|3|4)\s+(?:no\.?\s+)?(?:finishing\s+|final\s+|full\s+)?coats?\b", low)
            env["finish_coats"] = {"one": 1, "two": 2, "three": 3, "four": 4}.get(fc[-1], None) if fc else 1
            if fc and env["finish_coats"] is None:
                env["finish_coats"] = int(fc[-1])
            if env.get("w") and env.get("h"):
                env["area_m2"] = env["w"] * env["h"] / 1e6
            comps, total, ok = [], 0.0, True
            for c in rec["components"]:
                q_text = c["query"].format(item=it.get("resolved") or it["text"], leadin=(it.get("leadin") or "").split(" | ")[-1],
                                           thick=env["thick"], t=int(env["t"]) if env.get("t") else "")
                try:
                    qty = float(eval(c["qty"], {"__builtins__": {}}, {k: v for k, v in env.items() if v is not None}))  # noqa: S307
                except Exception:  # noqa: BLE001
                    ok = False
                    break
                if c.get("if") and not re.search(c["if"], low, re.I):
                    continue
                probe = {"text": q_text, "resolved": q_text, "leadin": "", "sub": None, "headings": it.get("headings", [])[:1],
                         "unit": c["unit"], "kind": "measured", "qty": 1, "id": "probe"}
                best, top = self.lib.match(probe, top=5)
                scaled = None
                if best and any(("size" in x and "differs" in x) for x in best[2]):
                    for cand in top:
                        sc = self._scale(dict(probe), cand)
                        if sc:
                            scaled = sc
                            break
                if scaled:
                    m = scaled.get("match") or {}
                    comps.append({"code": m.get("code"), "description": scaled["basis"][0][:140], "unit": c["unit"],
                                  "rate": scaled["rate"], "qty": round(qty, 4), "amount": round(scaled["rate"] * qty, 2),
                                  "score": scaled.get("score"), "note": c.get("note")})
                    total += scaled["rate"] * qty
                    continue
                need = 45 if c.get("work") else max(self.floor, 55)     # the work-type check already guards the component
                if not best or best[0] < need or any("work differs" in x for x in best[2]):
                    if c.get("optional"):
                        comps.append({"description": q_text, "unit": c["unit"], "qty": qty, "rate": None, "amount": 0,
                                      "note": (c.get("note") or "") + " - not in the rate book, omitted"})
                        continue
                    ok = False
                    break
                s, r, why, _ = best
                if c.get("work") and not (set(_work(_seq(r["description"]))) & set(c["work"])):
                    if c.get("optional"):
                        continue
                    ok = False
                    break
                if c.get("requires") and c["requires"].lower() not in (r["description"] + " " + (r.get("trade") or "")).lower():
                    qty = 1.0   # the rate already covers the full specification
                comps.append({"code": r.get("code"), "description": r.get("display") or r["description"], "unit": r["unit"],
                              "rate": r["rate"], "qty": round(qty, 4), "amount": round(r["rate"] * qty, 2),
                              "score": round(s, 1), "note": c.get("note"), "converted": r.get("converted")})
                total += r["rate"] * qty
            if ok and comps and total > 0 and any(c.get("rate") for c in comps):
                basis = [f"Built-up ({rec['name']}): " + " + ".join(
                    f"{c.get('code') or c['description'][:20]} {c['rate']:,.2f} x {c['qty']:g}" for c in comps if c.get("rate"))]
                return self._done(it, "built_up", total, basis, None, min(c.get("score") or 100 for c in comps), comps)
        return None

    # ------------------------------------------------------------------ size / class scaling
    def _scale(self, it, best):
        score, r0, why, cov = best
        if not any(("size" in w and "differs" in w) or "class differs" in w for w in why):
            return None
        factor, conv = 1.0, None
        if r0.get("converted"):
            # scale the rate-book family first, then apply the same unit conversion (class 20 slab in m2)
            if not any("class differs" in w for w in why):
                return None
            base = next((x for x in self.lib.rates if x.get("code") == r0.get("code") and not x.get("converted")), None)
            if not base or not base["rate"]:
                return None
            factor, conv = r0["rate"] / base["rate"], r0["converted"]
            r0 = base
        # scale only when the item and the rate are the same thing apart from size/class
        size_pen = 20 if any(w.startswith("size differs") or w.startswith("class differs") for w in why) else (14 if any("partly differs" in w for w in why) else 0)
        if cov < 0.5 or score + size_pen < 45 or any(("work differs" in w) or ("material differs" in w) or
                                                            ("differs" in w and "size" not in w and "class" not in w
                                                             and not (w.startswith("mix differs") and any(x.startswith("class differs") for x in why)))
                                                            for w in why):
            return None
        own = (it.get("resolved") or it["text"])
        use_class = any("class differs" in w for w in why)
        # only one-dimension families (25/32/50mm valves, 12/24mm render, class 15/20/25 concrete);
        # multi-dimension items (300 x 100 coping, 63 x 50 tee) go to the QS as closest
        if not use_class:
            nums_own = set(attrs(own)["nums"]) or set(attrs(full_description(it))["nums"])
            if len(nums_own) != 1:
                return None
        key_item = _class_key(full_description(it)) if use_class else (next(iter(set(attrs(own)["nums"]) or set(attrs(full_description(it))["nums"])), None))
        if key_item is None:
            return None
        # the rate must be the same product: every kind of work the item line names must be in the rate
        own_work = set(_work(_seq(re.split(r"\bto (?:receive|take)\b", own, flags=re.I)[0] + " " + (it.get("sub") or "")))[:1])
        r_work = set(_work(_seq(r0["description"])))
        if own_work and not own_work <= r_work and not use_class:
            return None
        base = r0.get("attr_text") or r0["description"]
        stem0 = _stem(r0["description"])
        if len([w for w in stem0.split() if len(w) > 2]) < 2:
            return None
        head = set(_work(_seq(r0["description"])))
        ck = (r0.get("code"), r0["description"], use_class)
        cache = self.__dict__.setdefault("_fam", {})
        if ck in cache:
            pts = cache[ck]
        else:
            pts = cache[ck] = self._family(r0, head, stem0, use_class)
        res = self._from_family(it, pts, key_item, use_class, score)
        if res and factor != 1.0:
            res["rate"] = round(res["rate"] * factor, 2)
            res["amount"] = round(res["rate"] * (res["qty"] or 0), 2) if res.get("qty") is not None else None
            res["basis"].append(f"then converted as {conv.split(' x ', 1)[0]} x {conv.split(' x ', 1)[1] if ' x ' in conv else factor}")
        return res

    def _family(self, r0, head, stem0, use_class):
        pts = {}
        for r in self.lib.rates:
            if r["unit"] != r0["unit"] or r.get("converted"):
                continue
            if head and not (set(_work(_seq(r["description"]))) & head):
                continue
            d = r.get("attr_text") or r["description"]
            if (r.get("trade") != r0.get("trade")) or fuzz.token_set_ratio(_stem(r["description"]), stem0) < (70 if use_class else 88):
                continue
            p0, p1 = r0["description"].split(" - ")[0], r["description"].split(" - ")[0]
            if " - " in r0["description"] and p0 != p1:
                continue          # same sub-section of the rate book only (PP-R tees are not GI tees)
            if not use_class and len(set(attrs(d)["nums"])) > 1:
                continue
            k = _class_key(d) if use_class else _num_key(d)
            if k is not None and k not in pts:
                pts[k] = r
        return pts

    def _from_family(self, it, pts, key_item, use_class, score):
        if len(pts) < 2:
            return None
        ks = sorted(pts)
        if not (0.5 * ks[0] <= key_item <= 1.5 * ks[-1]):
            return None
        if key_item in pts:
            r = pts[key_item]
            return self._done(it, "scaled", r["rate"], [f"Same family, exact size: {r.get('code')} {r.get('display') or r['description']}"],
                              self._m(r), score)
        lo = max([k for k in ks if k < key_item], default=None)
        hi = min([k for k in ks if k > key_item], default=None)
        if lo is None:
            lo, hi = ks[0], ks[1]
        elif hi is None:
            lo, hi = ks[-2], ks[-1]
        rl, rh = pts[lo]["rate"], pts[hi]["rate"]
        rate = rl + (rh - rl) * (key_item - lo) / (hi - lo)
        rate = max(rate, 0.5 * min(rl, rh))
        word = "class" if use_class else "size"
        mode = "interpolated" if lo < key_item < hi else "extrapolated"
        return self._done(it, "scaled", rate,
                          [f"{mode.capitalize()} by {word}: {pts[lo].get('code')} @{lo:g} = {rl:,.2f}, {pts[hi].get('code')} @{hi:g} = {rh:,.2f} -> {key_item:g} = {rate:,.2f}"],
                          self._m(pts[lo]), score,
                          [{"code": pts[lo].get("code"), "description": pts[lo].get("display") or pts[lo]["description"], "unit": pts[lo]["unit"], "rate": rl, "qty": None, "amount": None, "note": f"{word} {lo:g}"},
                           {"code": pts[hi].get("code"), "description": pts[hi].get("display") or pts[hi]["description"], "unit": pts[hi]["unit"], "rate": rh, "qty": None, "amount": None, "note": f"{word} {hi:g}"}])

    # ------------------------------------------------------------------ extra-over
    def _extra_over(self, it):
        t = " ".join(x for x in [it.get("leadin"), it.get("sub"), it.get("resolved") or it["text"]] if x)
        if not re.search(r"extra\s*over", t, re.I):
            return None
        clean = lambda s: re.sub(r"extra\s*over\s*(for|on|the)?\s*", "", s or "", flags=re.I)  # noqa: E731
        probe = dict(it, text=clean(it["text"]), resolved=clean(it.get("resolved") or it["text"]),
                     leadin=clean(it.get("leadin")), sub=clean(it.get("sub")))
        best, _ = self.lib.match(probe, top=1)
        if not best or best[0] < 65 or best[3] < 0.6:
            return None
        s, r, why, _ = best
        if any("work differs" in w or "material differs" in w for w in why):
            return None
        return self._done(it, "derived", r["rate"],
                          [f"Extra-over priced at the full rate of {r.get('code')} {r.get('display') or r['description']} "
                           "(the run it interrupts is measured through - QS may deduct the displaced length)"], self._m(r), s)

    # ------------------------------------------------------------------ policy pass (needs totals)
    def policy_pass(self, items):
        pol = self.pol
        measured = sum(i["amount"] or 0 for i in items if i["status"] not in ("fixed", "pending_policy", "user") and i["kind"] not in ("prelim", "percent"))
        # allowances: % of the measured value of their own bill
        for n, it in enumerate(items):
            if it["status"] == "pending_policy" and it.get("allowance") and it["kind"] not in ("prelim", "percent"):
                grp = it.get("group")
                el = next((h for h in it["headings"] if re.search(r"element", h, re.I)), None)
                same = [i for i in items if i.get("group") == grp and i["status"] not in ("fixed", "pending_policy")
                        and ((el and el in i["headings"]) or (not el and abs(i["page"] - it["page"]) <= 1))]
                base = sum(i["amount"] or 0 for i in same)
                grp = el or f"{grp} p{it['page']}"
                pct = float(pol.get("allowance_items_pct_of_section", 0.5))
                if base:
                    self._done(it, "policy", base * pct / 100 / (it["qty"] or 1),
                               [f"Policy: allowance {pct:g}% of the measured value of {grp} (KES {base:,.0f})"])
                else:
                    it["status"] = "none"
        # percentages on sums above
        from .structure import NEVER_PRICED as _NP
        for n, it in enumerate(items):
            if it["kind"] != "percent" or it["status"] not in ("pending_policy", None):
                continue
            if it.get("row_class") in _NP:
                self._done(it, "descriptive", None, ["Descriptive clause - not a payable item; never priced"])
                continue
            if it.get("row_class") == "prelim_included":
                self._done(it, "included", 0.0, ["Obligation without a cost head of its own - included in the rates"])
                continue
            base_items = []
            for x in reversed(items[:n]):
                if x["kind"] == "percent" or x["page"] < it["page"] - 1:
                    break
                if x["kind"] == "fixed":
                    base_items.append(x)
            base = sum(x["amount"] or 0 for x in base_items)
            lib_pct = [r for r in self.lib.rates if r.get("unit") == "pct" and re.search(r"profit|overhead|attendance", r["description"], re.I)]
            p = lib_pct[0]["rate"] if lib_pct else float(pol.get("profit_and_attendance_pct", 5))
            src = f"{lib_pct[0].get('code')} {lib_pct[0]['description']}" if lib_pct else "company policy"
            if base:
                it["qty"] = round(base, 2)
                it["pct_base"] = base
                self._done(it, "policy", p / 100, [f"{p:g}% ({src}) of KES {base:,.0f} prime cost / provisional sums above"])
                it["display_rate"] = f"{p:g}%"
            else:
                it["status"] = "none"
                it["basis"] = ["Percentage line with no sums above it"]
        # preliminaries: % of measured works shared across the priceable clauses
        pre = pol.get("preliminaries", {})
        from .structure import NEVER_PRICED, prelim_class, prelim_treatment
        prelims = [i for i in items if i["kind"] == "prelim" and i["status"] == "pending_policy"]
        weights = {}
        for it in prelims:
            base = prelim_class(it)
            if base in NEVER_PRICED:
                # the parties, the site, definitions, instructions: not payable rows; nothing is written against them
                it["row_class"] = base
                self._done(it, "descriptive", None, ["Descriptive clause - not a payable item; never priced"])
                continue
            it["row_class"], weights[it["id"]] = prelim_treatment(it, pre.get("priceable") or {})
            if it["row_class"] == "prelim_uncertain":
                self._done(it, "none", None, ["QS review: an obligation that names a cost only in passing - price it, or mark it "
                                              "included in the rates"])
            elif it["row_class"] == "prelim_included":
                self._done(it, "included", 0.0, ["Obligation without a cost head of its own - included in the rates"])
        prelims = [i for i in prelims if i.get("row_class") == "prelim_obligation"]
        total_w = sum(weights.values())
        pot = measured * float(pre.get("total_pct_of_measured_works", 0)) / 100
        for it in prelims:
            w = weights[it["id"]]
            if w and total_w and pot:
                self._done(it, "policy", pot * w / total_w,
                           [f"Policy: preliminaries {pre.get('total_pct_of_measured_works')}% of measured works (KES {measured:,.0f}), "
                            f"weight {w:g}/{total_w:g} for this clause"])
            else:
                self._done(it, "included", 0.0, ["Payable clause with no share of the allowance - priced as included"])
        return items


def _coats(t):
    m = re.search(r"\b(one|two|three|four|1|2|3|4)\s+coats?\b", t)
    if not m:
        return 1
    return {"one": 1, "two": 2, "three": 3, "four": 4}.get(m.group(1), None) or int(m.group(1))
