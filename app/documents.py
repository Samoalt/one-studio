"""Document vault: store originals, extract text per page, transcribe scanned pages."""
import base64
import hashlib
import os
import re
import time

import pymupdf

from .config import settings
from .db import session_scope
from .models import Document, Usage

SCANNED_MIN_CHARS = 40


def store_upload(owner_type: str, owner_id: int, filename: str, data: bytes) -> int:
    digest = hashlib.sha256(data).hexdigest()
    folder = os.path.join(settings.storage_dir, owner_type, str(owner_id))
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename))[:150] or "upload"
    path = os.path.join(folder, f"{digest[:12]}_{safe}")
    with open(path, "wb") as f:
        f.write(data)
    with session_scope() as s:
        existing = (
            s.query(Document)
            .filter_by(owner_type=owner_type, owner_id=owner_id, sha256=digest)
            .first()
        )
        if existing:  # extract once: identical file is not reprocessed
            return existing.id
        d = Document(owner_type=owner_type, owner_id=owner_id, filename=filename, path=path, sha256=digest)
        s.add(d)
        s.flush()
        return d.id


def _transcribe_page(page, scope: str, scope_id: int) -> str:
    """Level 2 vision transcription for scanned pages (OpenAI only)."""
    if settings.llm_provider != "openai" or not settings.openai_api_key:
        return ""
    from .llm import _openai

    pix = page.get_pixmap(dpi=150)
    b64 = base64.b64encode(pix.tobytes("png")).decode()
    t0 = time.time()
    resp = _openai().chat.completions.create(
        model=settings.model_light,
        messages=[
            {"role": "system", "content": "Transcribe all text on this document page exactly, preserving tables as rows separated by ' | '. Do not summarise or add anything."},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]},
        ],
    )
    text = resp.choices[0].message.content or ""
    u = resp.usage
    with session_scope() as s:
        s.add(Usage(scope=scope, scope_id=scope_id, prompt_name="page_transcription", prompt_version="1",
                    model=settings.model_light, level=2,
                    input_tokens=u.prompt_tokens if u else 0, output_tokens=u.completion_tokens if u else 0,
                    cost_usd=((u.prompt_tokens if u else 0) / 1e6 * settings.price_in_light
                              + (u.completion_tokens if u else 0) / 1e6 * settings.price_out_light),
                    duration_ms=int((time.time() - t0) * 1000)))
    if not text.strip():
        return ""  # CI10: nothing recovered is recorded as an unreadable page, never as a successful transcription
    return "[transcribed from scan]\n" + text


def extract_text(document_id: int) -> None:
    with session_scope() as s:
        d = s.get(Document, document_id)
        if d.status == "extracted" and d.pages:
            return
        path, name, owner_type, owner_id = d.path, d.filename.lower(), d.owner_type, d.owner_id

    pages: list[str] = []
    unreadable: dict[int, str] = {}  # CI10: scanned pages nothing could be read from (page number -> why), never silent
    if name.endswith(".docx"):
        import docx

        doc = docx.Document(path)
        buf = []
        for p in doc.paragraphs:
            buf.append(p.text)
        for t in doc.tables:
            for r in t.rows:
                buf.append(" | ".join(c.text.strip() for c in r.cells))
        text = "\n".join(buf)
        # Word files have no fixed pages: split into ~3,000-character pseudo pages.
        pages = [text[i:i + 3000] for i in range(0, max(len(text), 1), 3000)]
    elif name.endswith(".txt") or name.endswith(".md"):
        text = open(path, encoding="utf-8", errors="ignore").read()
        pages = [p for p in text.split("\f")] if "\f" in text else [text[i:i + 3000] for i in range(0, max(len(text), 1), 3000)]
    else:
        pdf = pymupdf.open(path)
        for n, page in enumerate(pdf, 1):
            t = page.get_text("text") or ""
            if len(t.strip()) < SCANNED_MIN_CHARS:
                why = None
                try:
                    v = _transcribe_page(page, owner_type, owner_id)
                    if v:
                        t = v
                    elif page.get_images():
                        why = ("scanned image: the visual reading recovered no text" if settings.llm_provider == "openai"
                               and settings.openai_api_key else "scanned image: visual reading is not available here")
                except Exception as e:  # keep going; the page is recorded as unreadable, never passed on as text
                    why = f"scanned image could not be read: {str(e)[:160]}"
                if why and len(t.strip()) < SCANNED_MIN_CHARS:
                    unreadable[n] = why
            pages.append(t)

    with session_scope() as s:
        d = s.get(Document, document_id)
        d.pages = pages
        d.page_count = len(pages)
        d.status = "extracted"
        if unreadable:
            d.ingest = dict(d.ingest or {}, unreadable_pages={str(k): v for k, v in unreadable.items()})


def page_batches(pages: list[tuple[int, int, str]], max_chars: int | None = None):
    """Group (document_id, page_no, text) into batches under the character budget."""
    max_chars = max_chars or settings.chunk_chars
    batch, size = [], 0
    for item in pages:
        n = len(item[2]) + 40
        if batch and size + n > max_chars:
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += n
    if batch:
        yield batch


def render_batch(batch) -> str:
    return "\n\n".join(f"=== DOCUMENT {d} PAGE {p} ===\n{t.strip()}" for d, p, t in batch)
