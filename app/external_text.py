"""2.0 WS5/WS6: what may appear in a document the procuring entity reads. Studio's internal identifiers (entity:12,
req:<digest>, form codes such as PER-2#structural_engineer or tenderers_eligibility_confidential_business_questi) are
for Studio's records, never for the tender: titles use the tender's own form code, prose uses the person's or
requirement's name. Deterministic; applied when a document is rendered for the volume."""
import io
import re

def form_code(code: str | None) -> str | None:
    """The code as the tender prints it: 'FORMFIN-3.1' -> 'FIN-3.1', 'PER-2#site_agent' -> 'PER-2', a slug -> None."""
    c = (code or "").split("#")[0].strip()
    if not c or re.fullmatch(r"[a-z0-9_]+", c) and "_" in c:
        return None
    c = re.sub(r"^FORM\s*(?=[A-Z]{2,4}\s*[-–]?\s*\d)", "", c)  # 'FORMFIN-3.1' is printed 'FIN-3.1'; 'SD1' stays 'SD1'
    return c if re.fullmatch(r"[A-Z0-9 .\-]{2,20}(?:\([a-z]\))?", c) and not re.fullmatch(r"[A-Z ]{12,}", c) else None


def form_title(code: str | None, title: str | None, label: str | None = None) -> str:
    """'FIN-3.1 — Financial Situation and Performance', 'PER-2 — Resume and Declaration ... — Structural Engineer'."""
    t = (title or "").strip()
    c = form_code(code)
    out = f"{c} — {t}" if c and c.lower() not in t.lower() else t
    if label and label.lower() not in out.lower():
        out += f" — {label}"
    return out


ENTITY = re.compile(r"\bentity:(\d+)\b")
REQ = re.compile(r"\breq:[0-9a-f]{6,}\b")


def clean(text: str, names: dict | None = None, reqs: dict | None = None) -> str:
    """Prose for the tender: '(entity:19)' after a name is dropped, a bare 'entity:4' becomes the person's name,
    '(req:...)' is dropped and a bare reference becomes the requirement's name. Nothing else changes."""
    names, reqs = names or {}, reqs or {}
    if not text or ("entity:" not in text and "req:" not in text):
        return text
    t = re.sub(r"\s*\((?:\s*(?:entity:\d+|req:[0-9a-f]{6,})\s*[,;/]?\s*(?:and\s*)?)+\)", "", text)
    t = ENTITY.sub(lambda m: names.get(f"entity:{m.group(1)}") or names.get(int(m.group(1))) or "a member of the team", t)
    t = REQ.sub(lambda m: reqs.get(m.group(0)) or reqs.get(m.group(0)[4:]) or "the tender requirement", t)
    return re.sub(r"[ \t]{2,}", " ", t)


def clean_docx(raw: bytes, names: dict | None = None, reqs: dict | None = None) -> bytes:
    """The same cleaning over every paragraph and table cell of a Word document (runs are joined where an identifier
    spans them; formatting of the first run is kept)."""
    from docx import Document
    d = Document(io.BytesIO(raw))

    def paras():
        yield from d.paragraphs
        for tb in d.tables:
            for row in tb.rows:
                for cell in row.cells:
                    yield from cell.paragraphs
    changed = False
    for p in paras():
        full = "".join(r.text for r in p.runs)
        new = clean(full, names, reqs)
        if new != full and p.runs:
            p.runs[0].text = new
            for r in p.runs[1:]:
                r.text = ""
            changed = True
    if not changed:
        return raw
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def leaks(text: str) -> list[str]:
    """Internal identifiers still present in rendered text (for the volume's own audit)."""
    pats = [ENTITY, REQ, re.compile(r"\b[A-Z]{2,4}-\d(?:\.\d)?#[a-z_]+"), re.compile(r"\b[a-z]+(?:_[a-z]+){3,}\b")]
    return sorted({m.group(0) for p in pats for m in p.finditer(text or "")})
