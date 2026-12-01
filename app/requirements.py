"""1.9.0 — the tender's requirement register, read deterministically from the tender's own text (no AI).

The Tender Master is the authority for what a submission must contain. This module reads, with the page each comes from:

    mandatory      the numbered mandatory/preliminary requirements (MR1…, M1…, or a numbered S/No table 01, 02 …)
    scorecard      the technical scoring summary: parameters with their maximum marks, the stated total, the pass mark
    personnel      the key personnel the scoring asks for (role, qualification level, number)
    equipment      the equipment the scoring asks for
    submission     submission rules that change how the bid is made (electronic portal, hard copies, handwritten BoQ,
                   serialised pages, letterhead)

Tenders are often printed with the spaces lost ("AttachValid certified form of CR12"); every pattern tolerates that and
the text shown to people is re-spaced (`readable`). Nothing is guessed: a part that cannot be read is reported empty,
and the clarifications register says why.
"""
import re
from functools import lru_cache

# ------------------------------------------------------------------ text helpers


def W(phrase: str) -> str:
    """A phrase as a regex that tolerates lost or extra spaces between its words ("tender security" ~ "TenderSecurity")."""
    return r"\s*".join(re.escape(w) for w in phrase.split())


@lru_cache(maxsize=4096)
def _split_word(tok: str) -> str:
    try:
        import wordninja
    except ImportError:  # optional: without it the text is shown as printed
        return tok
    parts = wordninja.split(tok)
    if len(parts) <= 1:
        return tok
    out, i = [], 0
    for p in parts:  # keep the original letters (and their case)
        out.append(tok[i:i + len(p)])
        i += len(p)
    return " ".join(out) + tok[i:]


TRADE_WORDS = [(r"\bTowercranes\b", "Tower cranes"), (r"\bSteelfixing\b", "Steel fixing"), (r"\bmetals\s?cal\s?folding\b", "metal scaffolding"),
               (r"\bmetalscaffolding\b", "metal scaffolding"), (r"\bwoodlathe\b", "wood lathe"), (r"\bscalfolding\b", "scaffolding")]


def readable(text: str) -> str:
    """Re-space words that were printed run together (only long all-letter runs; codes like CR12 or NCA5 are kept)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    for rx, rep in TRADE_WORDS:
        t = re.sub(rx, rep, t, flags=re.I)
    t = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", t)  # "AttachValid" -> "Attach Valid"
    t = re.sub(r"(?<=[a-z,.;:])(?=\()|(?<=\))(?=[A-Za-z])", lambda m: " ", t)
    t = re.sub(r"[A-Za-z’']{13,}", lambda m: _split_word(m.group(0)), t)
    for rx, rep in TRADE_WORDS:
        t = re.sub(rx, rep, t, flags=re.I)
    return t


NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
             "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
             "ninety": 90, "hundred": 100}


def words_amount(t: str) -> float | None:
    """'Four million', 'two million five hundred thousand' -> number (the common tender forms only)."""
    t = re.sub(r"[^a-z ]", " ", (t or "").lower())
    t = re.sub(r"(million|thousand|hundred)", r" \1 ", t)
    for w in NUM_WORDS:
        t = re.sub(rf"(?<=[a-z]){w}\b|\b{w}(?=[a-z])", f" {w} ", t)
    total, cur, seen = 0, 0, False
    for w in t.split():
        if w in NUM_WORDS and w != "hundred":
            cur += NUM_WORDS[w]
            seen = True
        elif w == "hundred":
            cur = (cur or 1) * 100
        elif w == "thousand":
            total += (cur or 1) * 1000
            cur = 0
        elif w == "million":
            total += (cur or 1) * 1_000_000
            cur = 0
    total += cur
    return float(total) if seen and total >= 1000 else None


def _num(s: str) -> float:
    return float(re.sub(r"[^\d.]", "", s) or 0)


def _lines(pages: list[str]):
    """[(page_no, line)] over all pages, blank lines dropped; a bullet printed on its own line joins the next line."""
    for i, p in enumerate(pages):
        pend = None
        for ln in (p or "").splitlines():
            s = ln.strip()
            if not s:
                continue
            if re.fullmatch(r"[▪•●◦]", s):
                pend = s
                continue
            yield i + 1, (f"{pend} {s}" if pend else s)
            pend = None


def _is_toc(line: str) -> bool:
    return bool(re.search(r"\.{6,}\s*[ivxlc\d]*\s*$", line, re.I))


# ------------------------------------------------------------------ mandatory requirements

MAND_HEAD = re.compile(W("mandatory requirements") + r"|" + W("preliminary evaluation") + r"|" + W("mandatory requirement") + r"\b", re.I)
MAND_END = re.compile(r"non-?\s*responsive|" + W("technical evaluation") + r"|" + W("at this stage") + r"|" + W("stage ii") + r"\b", re.I)
SKIP_HEAD = re.compile(r"^(s\s*/?\s*no\.?|no\.?|item|mandatory\s*requirements?|requirement|yes\s*\(.*|description|remarks?)$", re.I)


def mandatory(pages: list[str]) -> list[dict]:
    """The numbered mandatory requirements, in the tender's own order and numbering, each with its page."""
    from .evidence_intel import checklist_rows
    rows = checklist_rows(pages)  # MR1 / M1 labelled schemes (Kajiado style)
    if len(rows) >= 3:
        return [dict(label=r["label"], n=r["n"], text=readable(r["text"]), page=r["page"]) for r in rows]
    lines = list(_lines(pages))
    best: list = []
    for start, (pg, ln) in enumerate(lines):
        if _is_toc(ln) or not MAND_HEAD.search(ln):
            continue
        out, expect, cur, j = [], 1, None, start + 1
        stop = min(len(lines), start + 600)
        while j < stop:
            p, t = lines[j]
            m = re.match(r"^0?(\d{1,2})[.)]?(?:\s+(.*))?$", t)
            if m and int(m.group(1)) == expect and (m.group(2) is None or len(m.group(2)) > 8):
                cur = dict(n=expect, label=f"MR{expect:02d}", page=p, text=(m.group(2) or ""))
                out.append(cur)
                expect += 1
            elif cur is not None:
                if MAND_END.search(t) and len(out) >= 3:
                    break
                if not SKIP_HEAD.match(t) and not re.fullmatch(r"\d{1,3}", t):  # page numbers printed on the page
                    cur["text"] = (cur["text"] + " " + t).strip()
            elif j - start > 25:
                break
            j += 1
        out = [r for r in out if len(r["text"]) >= 12]
        if len(out) > len(best):
            best = out
    for r in best:
        r["text"] = readable(r["text"])[:1500]
    return best if len(best) >= 3 else []


# ------------------------------------------------------------------ technical scorecard

SCORE_HEAD = re.compile(W("summary of the marks") + r"|" + W("summary of marks") + r"|" + W("summary of scores") + r"|"
                        + W("technical evaluation criteria") + r"|" + r"max(?:imum)?\s*(?:score|points|marks)", re.I)
CATS = [("subcontractor", r"sub-?\s*contractor"), ("personnel", r"personnel|staff"), ("financial", r"financ|audited|turn-?\s*over|bank"),
        ("experience", r"experience|completed|contracts?\s*completed|on-?\s*going|projects"), ("equipment", r"equipment|plant|machinery|transport"),
        ("technical", r"program|methodolog|work\s*plan|quality|risk|environment|safety|polic"), ("litigation", r"litigation|arbitration"),
        ("presentation", r"presentation|bid\s*document")]


def category_of(name: str) -> str | None:
    n = re.sub(r"\s+", " ", name or "")
    return next((k for k, rx in CATS if re.search(rx, n, re.I)), None)


def scorecard(pages: list[str]) -> dict:
    """{'parameters': [{no, name, points, category}], 'total', 'stated_total', 'minimum_pct', 'page'} from the tender's
    marks summary. The parameters must add up to the stated total, or the summary is reported with a mismatch."""
    from .evidence_intel import technical_register
    out = dict(parameters=[], total=None, stated_total=None, minimum_pct=None, page=None)
    legacy = technical_register(pages)
    if legacy["parameters"]:
        out.update(parameters=[dict(no=p["no"], name=readable(p["name"]), points=p["points"], category=category_of(p["name"]) or p["category"])
                               for p in legacy["parameters"]], page=legacy["page"])
        out["total"] = sum(p["points"] for p in out["parameters"])
        out["minimum_pct"] = legacy["minimum"]
    else:
        lines = list(_lines(pages))
        best = None
        for start, (pg, ln) in enumerate(lines):
            if _is_toc(ln) or not re.search(W("summary of the marks") + "|" + W("summary of marks") + "|" + W("summary of scores"), ln, re.I):
                continue
            params, j, stated = [], start + 1, None
            while j < min(len(lines), start + 160):
                p, t = lines[j]
                if re.match(r"^total\s*(marks|score|points)?\b", t, re.I) or re.fullmatch(r"TOTAL\s*MARKS", t, re.I):
                    k = j + 1
                    while k < min(len(lines), j + 4):
                        if re.fullmatch(r"\d{2,3}", lines[k][1]):
                            stated = int(lines[k][1])
                            break
                        k += 1
                    if not stated:
                        mm = re.search(r"(\d{2,3})\s*$", t)
                        stated = int(mm.group(1)) if mm else None
                    break
                m = re.match(r"^0?(\d{1,2})$", t)
                if m and int(m.group(1)) == len(params) + 1:
                    name, k = [], j + 1
                    while k < len(lines) and not re.fullmatch(r"\d{1,3}(?:\.\d)?", lines[k][1]) and len(name) < 8:
                        name.append(lines[k][1])
                        k += 1
                    if k < len(lines) and re.fullmatch(r"\d{1,3}(?:\.\d)?", lines[k][1]) and name:
                        nm = readable(" ".join(name))
                        params.append(dict(no=int(m.group(1)), name=nm, points=float(lines[k][1]), category=category_of(nm)))
                        j = k + 1
                        continue
                j += 1
            if len(params) >= 3 and (best is None or len(params) > len(best[0])):
                best = (params, stated, pg)
        if best:
            out["parameters"], out["stated_total"], out["page"] = best[0], best[1], best[2]
            out["total"] = sum(p["points"] for p in best[0])
    text = "\n".join(pages)
    mm = (re.search(r"score\s*at\s*least\s*(\d{2})\s*%", text, re.I) or re.search(r"at\s*least\s*(\d{2})\s*%\s*(?:of\s*the\s*)?total\s*marks", text, re.I)
          or re.search(r"minimum\s*(?:technical\s*)?(?:score|mark|points)\s*(?:of\s*)?(\d{2})\s*(?:%|marks|points)?", text, re.I)
          or re.search(r"pass\s*mark\s*(?:of|is)?\s*(\d{2})\s*%", text, re.I))
    if mm and out["minimum_pct"] is None:
        out["minimum_pct"] = int(mm.group(1))
    if out["stated_total"] is None and out["total"]:
        out["stated_total"] = out["total"]
    return out


# ------------------------------------------------------------------ personnel and equipment asked for by the scoring

LEVELS = [("degree", r"degree"), ("diploma", r"diploma"), ("certificate", r"certificate|trades?men")]
BULLET = re.compile(r"^[▪•●◦\-–*]\s*(.+)$")


def _section(pages: list[str], head_rx: str, end_rx: str, limit: int = 120) -> list[tuple[int, str]]:
    lines = list(_lines(pages))
    for i, (pg, ln) in enumerate(lines):
        if _is_toc(ln) or not re.search(head_rx, ln, re.I):
            continue
        chunk = []
        for p, t in lines[i: i + limit]:
            if chunk and re.search(end_rx, t, re.I):
                break
            chunk.append((p, t))
        if any(BULLET.match(t) for _, t in chunk):
            return chunk
    return []


def personnel(pages: list[str]) -> list[dict]:
    """[{role, level, page, required_count?}] — every role the technical scoring names (bulleted lists under 'Key
    personnel'), with the qualification level of the group it is listed under."""
    chunk = _section(pages, W("key personnel") + r".*(attach|evidence|format)|" + W("key personnel") + r"\s*\(", r"works\s*program|methodolog|^[VIX]+\s*$|contracts?\s*completed")
    out, level, count = [], None, None
    for pg, t in chunk:
        b = BULLET.match(t)
        if not b:
            for lv, rx in LEVELS:
                if re.search(rx, t, re.I) and re.search(r"holders?|No\.?\s*(?:" + rx + ")|qualif", t, re.I):
                    level = lv
                    m = re.search(r"(\d+)\s*No\.?\s*(?:of\s*)?(?:" + rx + ")", t, re.I)
                    count = int(m.group(1)) if m else None
                    break
            continue
        role = readable(b.group(1)).strip(" .;:")
        role = re.sub(r"\bStrucuctural\b", "Structural", role)
        if 3 <= len(role) <= 80 and not re.search(r"\d", role):
            out.append(dict(role=role, level=level or "unspecified", page=pg, group_count=count))
    return out


def equipment(pages: list[str]) -> list[dict]:
    """[{item, page}] — the equipment and transport the scoring lists."""
    chunk = _section(pages, r"schedule\s*of\s*contractors?\s*equipment|contractors?\s*equipment\s*and\s*transport|" + W("key equipment"),
                     r"financ|^V?I{0,3}X?\s*$|litigation|audited")
    out = []
    for pg, t in chunk:
        b = BULLET.match(t)
        if b:
            item = readable(b.group(1)).strip(" .;:")
            item = re.sub(r"\(any\s*\d+\s*x\s*\d+\s*mrk\s*each\)", "", item, flags=re.I).strip()
            # 'Evidence of ownership or hire of metal scaffolding' asks for the scaffolding: the item is the equipment
            item = re.sub(r"^(?:evidence|proof)\s+of\s+(?:ownership|lease|hire)(?:\s+(?:or|and|/)\s+(?:ownership|lease|hire))*\s+of\s+", "", item, flags=re.I)
            item = item[:1].upper() + item[1:]
            if 3 <= len(item) <= 90 and item.lower() not in {x["item"].lower() for x in out}:
                out.append(dict(item=item, page=pg))
    return out


# ------------------------------------------------------------------ submission rules

def submission_rules(pages: list[str]) -> list[dict]:
    """Rules that change how the bid is made. [{key, text, page}]"""
    rules = [
        ("electronic_only", r"hard\s*copy\s*tenders?\s*shall\s*not\s*be\s*accepted|submitted\s*(?:only\s*)?(?:through|via)\s*the\s*(?:IFMIS|e-?\s*procurement|supplier\s*portal|online)"),
        ("handwritten_boq", r"(?:boq|bills?\s*of\s*quantities)[^.]{0,120}indelible\s*ink[^.]{0,60}(?:not\s*be\s*typed|shall\s*not\s*be\s*typed)|indelible\s*ink\s*and\s*should\s*not\s*be\s*typed"),
        ("hard_copy_security", r"hard\s*copy\s*to\s*be\s*delivered|original\s*(?:tender\s*)?security\s*(?:shall|must|to)\s*be\s*delivered"),
        ("serialised", r"sequentially\s*and\s*chronologically\s*serial|chronologically\s*seriali[sz]e"),
        ("letterhead", r"company'?s?\s*letter\s*-?\s*head"),
        ("power_of_attorney", r"power\s*of\s*attorney"),
    ]
    flat = [(i + 1, re.sub(r"\s+", " ", p or "")) for i, p in enumerate(pages)]
    out = []
    for key, rx in rules:
        for pg, t in flat:
            m = re.search(rx, t, re.I)
            if m:
                a = max(0, t.rfind(".", 0, m.start()) + 1)
                b = t.find(".", m.end())
                out.append(dict(key=key, text=readable(t[a: b + 1 if b > 0 else m.end() + 120])[:300], page=pg))
                break
    return out


# ------------------------------------------------------------------ deliverables produced in other studios

DELIVERABLES = [("methodology", "Works methodology", r"\b(?:works?\s*|construction\s*)?methodology|\bmethod\s*statement"),
                ("programme", "Work programme", r"\bworks?\s*programme|\bprogramme\s*of\s*works|\bbar\s*chart|\bgantt"),
                ("boq", "Priced bill of quantities", r"\bbills?\s*of\s*quantities|\bboq\b")]
DELIVER_VERB = re.compile(r"\b(provide|submit|attach|furnish|enclose)\b(?!\s+that)", re.I)


def deliverables(pages: list[str]) -> list[dict]:
    """[{key, name, text, page}] - the methodology, work programme and priced bill of quantities a tender tells the bidder
    to submit: the item is the object of the instruction ('Provide works methodology, work programme and completed bill
    of quantities'), not a passing mention. Each once, first mention. Met by the Technical and Pricing studios."""
    out, seen = [], set()
    for pg, page in enumerate(pages or [], 1):
        flat = re.sub(r"\s+", " ", page or "")
        for sent in re.split(r"(?<=[.;])\s+", flat):
            if _is_toc(sent) or re.search(r"\bdo\s+not\b|evaluator|for\s+official\s+use", sent, re.I):
                continue
            for v in DELIVER_VERB.finditer(sent):
                obj = sent[v.end(): v.end() + 160]
                for key, name, rx in DELIVERABLES:
                    if key not in seen and re.search(rx, obj, re.I):
                        seen.add(key)
                        out.append(dict(key=key, name=name, text=readable(sent)[:300], page=pg))
    return out


# ------------------------------------------------------------------ qualification requirements stated in sentences

NUMWORD = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "a": 1, "an": 1, "single": 1}
ROLE = r"[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3}"


def _sentences(pages):
    for pg, page in enumerate(pages or [], 1):
        for sent in re.split(r"(?<=[.;])\s+", re.sub(r"\s+", " ", page or "")):
            if sent and not _is_toc(sent) and not re.search(r"\bdo\s+not\b|evaluator|for\s+official\s+use", sent, re.I):
                yield pg, sent


def stated_requirements(pages: list[str]) -> dict:
    """Personnel roles, equipment items and the financial years a tender states in its own requirement sentences
    ('submit ... PER-2 for Architect and Structural Engineer', 'Form EQU for one tower crane', 'FIN-3.1 ... for 2022, 2023
    and 2024, with all audited statements'), each with its page and sentence. Deterministic: the source text, not a
    model's summary of it, so the same tender always yields the same register."""
    out = dict(personnel=[], equipment=[], financial=[])
    for pg, sent in _sentences(pages):
        if re.search(r"\bPER-?\s*[12]\b|curricul|\bCVs?\b|key\s+(?:personnel|staff)|personnel\s+schedule", sent, re.I):
            m = re.search(r"\bfor\s+(?:the\s+)?(?:following\s+)?(?:roles?\s*:?\s*)?(" + ROLE + r"(?:\s*(?:,|and|&)\s*" + ROLE + r")*)", sent)
            if m:
                for role in re.split(r"\s*(?:,|\band\b|&)\s*", m.group(1)):
                    role = role.strip()
                    if 3 <= len(role) <= 60 and not re.match(r"(PER|EQU|FIN|Form)\b", role) and \
                            role.lower() not in {x["role"].lower() for x in out["personnel"]}:
                        out["personnel"].append(dict(role=role, page=pg, text=readable(sent)[:300]))
        if re.search(r"\bEQU\b|equipment|plant", sent, re.I):
            for m in re.finditer(r"\bfor\s+(\d+|one|two|three|four|five|six|an?|single)\s+(?:No\.?\s+)?([a-z][a-z \-]{2,40}?)(?=\s*(?:[.,;]|and\b|$))", sent, re.I):
                n = m.group(1).lower()
                item = m.group(2).strip()
                if item.lower() not in {x["item"].lower() for x in out["equipment"]}:
                    out["equipment"].append(dict(item=item, quantity=int(n) if n.isdigit() else NUMWORD.get(n), page=pg, text=readable(sent)[:300]))
        if re.search(r"FIN-?\s*3|audited|financial\s+statements|turnover", sent, re.I) and not out["financial"]:
            years = sorted(set(re.findall(r"\b(?:19|20)\d{2}\b", sent)))
            m = re.search(r"(?:last|past|previous|preceding)\s+\(?(\d|one|two|three|four|five)\)?\s*(?:financial\s+)?years", sent, re.I)
            n = len(years) if len(years) >= 2 else (int(m.group(1)) if m and m.group(1).isdigit() else NUMWORD.get(m.group(1).lower()) if m else None)
            if n:
                out["financial"].append(dict(years=n, listed=years, page=pg, text=readable(sent)[:300]))
    return out


def read(pages: list[str]) -> dict:
    """The whole register for one tender document."""
    return dict(mandatory=mandatory(pages), scorecard=scorecard(pages), personnel=personnel(pages), equipment=equipment(pages),
                submission=submission_rules(pages), deliverables=deliverables(pages))


_CACHE: dict = {}


def read_document(d) -> dict:
    """read() for one stored document, cached on its identity and content (re-read when the document changes)."""
    k = (d.id, d.sha256, len(d.pages or []))
    if k not in _CACHE:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[k] = read(d.pages or [])
    return _CACHE[k]


def read_tender(s, tender_id: int) -> dict:
    """The register over a tender's documents (the main document first; the richest reading of each part wins)."""
    from .models import Document
    best = dict(mandatory=[], scorecard=dict(parameters=[], total=None, stated_total=None, minimum_pct=None, page=None),
                personnel=[], equipment=[], submission=[], deliverables=[], document_id=None)
    for d in s.query(Document).filter_by(owner_type="tender", owner_id=tender_id).order_by(Document.id).all():
        r = read_document(d)
        for k in ("mandatory", "personnel", "equipment", "submission", "deliverables"):
            if len(r[k]) > len(best[k]):
                best[k] = [dict(x, document_id=d.id) for x in r[k]]
        if len(r["scorecard"]["parameters"]) > len(best["scorecard"]["parameters"]):
            best["scorecard"] = dict(r["scorecard"], document_id=d.id)
        if best["document_id"] is None and (r["mandatory"] or r["scorecard"]["parameters"]):
            best["document_id"] = d.id
    return best
