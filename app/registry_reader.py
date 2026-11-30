"""2.0 WS2: the company registry search (CR12) read deterministically - the directors, secretaries and shareholders with
their shares, the company number and the issued shares - so the shareholding and officers questions are answered from
the registry document the company already gave Studio, with its page. No AI. Facts are added once (an identical current
fact is never repeated) and carry the exact registry line as their excerpt."""
import re

from .evidence import page_type, read_dates
from .models import Company, CompanyFact, Document

ROLE = r"DIRECTOR\s*/\s*SHAREHOLDER|SHAREHOLDER\s*/\s*DIRECTOR|DIRECTOR|SHAREHOLDER|SECRETARY"
ROW = re.compile(r"((?:[A-Z][A-Z.'\-]*\s+){1,4}[A-Z][A-Z.'\-]+)\s+(" + ROLE + r")\b(.*?)(?=(?:(?:[A-Z][A-Z.'\-]*\s+){1,4}[A-Z][A-Z.'\-]+\s+(?:"
                 + ROLE + r")\b)|TOTAL\s+\d|Yours|REGISTRAR|$)", re.S)
HEADER_WORDS = {"NAME", "DESCRIPTION", "ADDRESS", "NATIONALITY", "SHARES"}


def read(text: str) -> dict:
    """{'company_number', 'issued_shares', 'as_at', 'people': [{name, role, shares, nationality, address, line}]}."""
    flat = re.sub(r"\s+", " ", text or "")
    out = {"people": []}
    m = re.search(r"COMPANY NUMBER\s+([A-Z]{2,4}\s*/\s*\d{4}\s*/\s*\d+)", flat, re.I)
    if m:
        out["company_number"] = re.sub(r"\s+", "", m.group(1))
    m = re.search(r"TOTAL\s+(\d[\d,]*)\b", flat)
    if m:
        out["issued_shares"] = int(m.group(1).replace(",", ""))
    d = read_dates([text]).get("issued_on")
    if d:
        out["as_at"] = d.isoformat()
    body = flat.split("NATIONALITY SHARES", 1)[1] if "NATIONALITY SHARES" in flat else flat
    for r in ROW.finditer(body):
        words = [w for w in r.group(1).split() if w not in HEADER_WORDS]
        if len(words) < 2:
            continue
        rest = r.group(3)
        sh = re.search(r"ORDINARY\s*:\s*(\d[\d,]*)", rest)
        nat = re.search(r"\b(KENYAN|UGANDAN|TANZANIAN|BRITISH|INDIAN|CHINESE|AMERICAN)\b", rest)
        box = re.search(r"P\.?\s*O\.?\s*BOX\s+[\w.\- ]{2,40}?(?=\s+(?:KENYAN|UGANDAN|TANZANIAN|BRITISH|INDIAN|CHINESE|AMERICAN|ORDINARY|N/A)\b|$)", rest)
        out["people"].append(dict(name=" ".join(words).title(), role=re.sub(r"\s+", "", r.group(2)).title().replace("/", " / "),
                                  shares=int(sh.group(1).replace(",", "")) if sh else None,
                                  nationality=nat.group(1).title() if nat else None, address=box.group(0).strip() if box else None,
                                  line=r.group(0).strip()[:300]))
    return out


def apply(s, company_id: int) -> dict:
    """Facts from every CR12 page among the company's documents (not yet in the Company Master)."""
    c = s.get(Company, company_id)
    docs = s.query(Document).filter_by(owner_type="company", owner_id=company_id).all()
    current = {(f.entity_type, (f.entity_name or "").lower(), f.attribute, str(f.value).strip().lower())
               for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None)}
    added, pages = 0, 0

    def fact(etype, ename, attr, value, d, page, line):
        nonlocal added
        key = (etype, ename.lower(), attr, str(value).strip().lower())
        if value in (None, "") or key in current:
            return
        current.add(key)
        s.add(CompanyFact(company_id=company_id, version=c.master_version or 1, entity_type=etype, entity_name=ename, attribute=attr,
                          value=str(value), document_id=d.id, page=page, excerpt=line[:500], method="registry_reader",
                          verified_quote=True, review_status="extracted"))
        added += 1
    for d in docs:
        for i, t in enumerate(d.pages or []):
            if page_type(t or "") != "cr12":
                continue
            pages += 1
            r = read(t)
            if r.get("company_number"):
                fact("company", c.name, "registration_number", r["company_number"], d, i + 1, f"COMPANY NUMBER {r['company_number']}")
            if r.get("issued_shares"):
                fact("company", c.name, "issued_shares", r["issued_shares"], d, i + 1, f"TOTAL {r['issued_shares']}")
            for p in r["people"]:
                fact("person", p["name"], "position", p["role"], d, i + 1, p["line"])
                if p["shares"] is not None:
                    fact("person", p["name"], "shares", p["shares"], d, i + 1, p["line"])
                if p["nationality"]:
                    fact("person", p["name"], "nationality", p["nationality"], d, i + 1, p["line"])
                if p["address"]:
                    fact("person", p["name"], "postal_address", p["address"], d, i + 1, p["line"])
    return {"cr12_pages": pages, "facts_added": added}
