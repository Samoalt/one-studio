"""Build 7 — the Universal Document Viewer (server side).

Every internal document — an uploaded original, a generated form pack, a CV, a priced workbook, an assembled
submission volume, a signature specimen — is already served by some route of this application, behind the
organisation and scope guard. The viewer never bypasses that: it fetches the document *through its own route, as the
signed-in person* (an in-process sub-request carrying their session), so access is decided exactly where it always
was. What it adds is a render cache keyed by content hash (no second document store, originals untouched):

  /view/open?u=<internal url>      → kind (pdf | sheet), pages, filename, a cache key
  /view/k/<key>/page/<n>.png       → one page, rendered on demand (zoom, rotation), cached
  /view/k/<key>/search?q=…         → hits with page-relative rectangles (search and source highlighting)
  /view/k/<key>/sheet?name=&offset= → spreadsheet rows (xlsx / csv), paginated
  /view/thumb?u=…&n=1              → thumbnail of page n

Word documents are rendered to PDF with LibreOffice for viewing (the original stays as uploaded); images become a
one-page document; workbooks are read as tables. Page requests re-check the grant: the organisation that opened the
document, and the member's scope against the URL it came from.
"""
import asyncio
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pymupdf as fitz
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .config import settings

router = APIRouter()
ROOT = Path(settings.storage_dir) / "preview"
SENSITIVE = re.compile(r"/execution/assets/|/specimen\.png")
MAX_BYTES = 120 * 1024 * 1024
_locks: dict = {}


def _dir(key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise HTTPException(404)
    return ROOT / key[:2] / key


def _meta(key: str) -> dict:
    p = _dir(key) / "meta.json"
    if not p.exists():
        raise HTTPException(404, "This preview has expired — open the document again")
    return json.loads(p.read_text())


def _save_meta(key: str, meta: dict) -> None:
    d = _dir(key)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"meta.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(meta))
    tmp.replace(d / "meta.json")


def _sniff(raw: bytes, name: str, ctype: str) -> str:
    low = (name or "").lower()
    if raw[:5] == b"%PDF-":
        return "pdf"
    if raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:3] == b"\xff\xd8\xff" or raw[:6] in (b"GIF87a", b"GIF89a") or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"):
        return "image"
    if raw[:2] == b"PK":
        import zipfile
        try:
            names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        except zipfile.BadZipFile:
            return "unknown"
        if any(n.startswith("word/") for n in names):
            return "docx"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
        if any(n.startswith("ppt/") for n in names):
            return "office"
        if "content.xml" in names:
            return "office"
        return "zip"
    if low.endswith((".csv", ".tsv")) or "text/csv" in ctype:
        return "csv"
    if raw[:4] == b"\xd0\xcf\x11\xe0":
        return "office"  # legacy .doc / .xls
    if low.endswith((".txt", ".md", ".json")) or ctype.startswith("text/"):
        return "text"
    return "unknown"


def _filename(url: str, headers) -> str:
    from urllib.parse import unquote
    cd = headers.get("content-disposition", "")
    m = re.search(r"filename\*=(?:[A-Za-z0-9-]+'[^']*')?([^;]+)", cd)
    if m:
        return unquote(m.group(1).strip().strip('"'))
    m = re.search(r'filename="?([^";]+)', cd)
    if m:
        return m.group(1)
    return url.split("?")[0].rstrip("/").split("/")[-1] or "document"


def _to_pdf_office(raw: bytes, ext: str) -> bytes:
    exe = shutil.which("libreoffice") or shutil.which("soffice")
    if not exe:
        raise ValueError("A preview of this document needs LibreOffice on the server")
    with tempfile.TemporaryDirectory(prefix="studio-view-") as folder:
        root = Path(folder)
        src = root / f"document.{ext}"
        src.write_bytes(raw)
        proc = subprocess.run([exe, f"-env:UserInstallation={(root / 'profile').as_uri()}", "--headless", "--convert-to", "pdf",
                               "--outdir", str(root / "out"), str(src)], capture_output=True, timeout=240, check=False)
        out = root / "out" / "document.pdf"
        if proc.returncode or not out.exists():
            raise ValueError("This document could not be converted for viewing")
        return out.read_bytes()


def _prepare(key: str, raw: bytes, kind: str, name: str) -> dict:
    """Make the viewable form once per content hash."""
    d = _dir(key)
    d.mkdir(parents=True, exist_ok=True)
    if kind in ("xlsx", "csv"):
        (d / f"original.{kind}").write_bytes(raw)
        sheets = _sheet_names(d / f"original.{kind}", kind)
        return dict(kind="sheet", pages=0, sheets=sheets, source_kind=kind)
    if kind == "pdf":
        pdf = raw
    elif kind == "image":
        with fitz.open(stream=raw) as img:
            pdf = img.convert_to_pdf()
    elif kind in ("docx", "office"):
        ext = "docx" if kind == "docx" else (name.rsplit(".", 1)[-1].lower() if "." in name else "doc")
        pdf = _to_pdf_office(raw, ext)
    elif kind == "text":
        doc = fitz.open()
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines() or [""]
        for i in range(0, len(lines), 60):
            p = doc.new_page()
            p.insert_textbox(fitz.Rect(40, 40, 555, 800), "\n".join(lines[i:i + 60]), fontsize=9, fontname="cour")
        pdf = doc.tobytes()
    else:
        raise ValueError("This kind of file cannot be previewed")
    try:
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ValueError("This PDF is password-protected — open it with its password outside Studio, or upload an unprotected copy")
            pages = len(doc)
            sizes = [[round(doc[i].rect.width, 1), round(doc[i].rect.height, 1)] for i in range(min(pages, 2000))]
    except (fitz.FileDataError, RuntimeError) as e:
        raise ValueError("This file is damaged and cannot be displayed — upload it again or replace it") from e
    (d / "view.pdf").write_bytes(pdf)
    return dict(kind="pdf", pages=pages, sizes=sizes, source_kind=kind)


def _sheet_names(path: Path, kind: str) -> list:
    if kind == "csv":
        return ["Sheet 1"]
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return wb.sheetnames
    finally:
        wb.close()


def _check_url(u: str) -> str:
    if not u or not u.startswith("/") or u.startswith("//") or u.startswith("/view/"):
        raise HTTPException(400, "Only documents inside Studio open in the viewer")
    return u


async def _fetch(request: Request, u: str):
    import httpx
    from .main import app
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://studio.internal", timeout=600) as c:
        r = await c.get(u, cookies=request.cookies)
    return r


def _grant_ok(request: Request, meta: dict) -> bool:
    """The organisation that opened it, and (for scoped members) one source URL still within scope."""
    org = getattr(request.state, "org_id", None)
    srcs = (meta.get("grants") or {}).get(str(org)) or []
    if not srcs:
        return False
    scope = getattr(request.state, "scope", None) or {}
    if not (scope.get("companies") or scope.get("jobs")):
        return True
    from .auth import _OWNED, owner_org, scope_allows
    from .db import session_scope
    with session_scope() as s:
        for u in srcs:
            path = u.split("?")[0]
            ok = True
            for rx, kind in _OWNED:
                mm = rx.match(path)
                if mm:
                    oid = int(mm.group(1))
                    ok = owner_org(s, kind, oid) == org and scope_allows(s, scope, kind, oid)
                    break
            if ok:
                return True
    return False


async def open_url(request: Request, u: str) -> dict:
    u = _check_url(u)
    r = await _fetch(request, u)
    if r.status_code in (401, 403, 404):
        raise HTTPException(r.status_code if r.status_code != 401 else 403, "You do not have access to this document")
    if r.status_code >= 300:
        raise HTTPException(422, "This document is not available to view yet")
    raw = r.content
    if not raw:
        raise HTTPException(422, "This document is empty")
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "This document is too large to preview — download it instead")
    name = _filename(u, r.headers)
    ctype = r.headers.get("content-type", "")
    if "text/html" in ctype and not name.lower().endswith((".html", ".htm")):
        raise HTTPException(422, "This link is a page, not a document")
    key = hashlib.sha256(raw).hexdigest()
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        try:
            meta = _meta(key)
        except HTTPException:
            kind = _sniff(raw, name, ctype)
            try:
                info = await asyncio.to_thread(_prepare, key, raw, kind, name)
            except ValueError as e:
                raise HTTPException(415, str(e)) from e
            meta = dict(info, filename=name, bytes=len(raw), grants={}, created=time.time())
        meta["filename"] = name
        grants = meta.setdefault("grants", {})
        org = str(request.state.org_id)
        if u not in grants.setdefault(org, []):
            grants[org] = (grants[org] + [u])[-50:]
        meta["sensitive"] = bool(meta.get("sensitive") or SENSITIVE.search(u))
        _save_meta(key, meta)
    return dict(key=key, kind=meta["kind"], pages=meta.get("pages", 0), sizes=meta.get("sizes", [])[:2000], sheets=meta.get("sheets"),
                filename=meta["filename"], bytes=meta["bytes"], source_kind=meta.get("source_kind"),
                can_download=not SENSITIVE.search(u), download=u, sensitive=bool(SENSITIVE.search(u)))


@router.get("/view/open")
async def view_open(request: Request, u: str):
    return JSONResponse(await open_url(request, u))


def _render(key: str, n: int, zoom: float, rot: int) -> bytes:
    d = _dir(key)
    zb = max(0.25, min(4.0, round(zoom * 4) / 4))
    rot = rot % 360 if rot % 90 == 0 else 0
    cached = d / f"p{n}-{zb}-{rot}.png"
    if cached.exists():
        return cached.read_bytes()
    with fitz.open(d / "view.pdf") as doc:
        if n < 1 or n > len(doc):
            raise HTTPException(404, "No such page")
        pg = doc[n - 1]
        pix = pg.get_pixmap(matrix=fitz.Matrix(zb, zb).prerotate(rot), alpha=False)
        png = pix.tobytes("png")
    tmp = d / f"p{n}-{zb}-{rot}.{os.getpid()}.tmp"
    tmp.write_bytes(png)
    tmp.replace(cached)
    return png


@router.get("/view/k/{key}/page/{n}.png")
async def view_page(request: Request, key: str, n: int, z: float = 1.5, r: int = 0):
    meta = _meta(key)
    if not _grant_ok(request, meta):
        raise HTTPException(404)
    if meta["kind"] != "pdf":
        raise HTTPException(404)
    png = await asyncio.to_thread(_render, key, n, z, r)
    cache = "private, no-store" if meta.get("sensitive") else "private, max-age=86400"
    return Response(png, media_type="image/png", headers={"Cache-Control": cache})


@router.get("/view/k/{key}/search")
async def view_search(request: Request, key: str, q: str, page: int = 0, limit: int = 200):
    meta = _meta(key)
    if not _grant_ok(request, meta) or meta["kind"] != "pdf":
        raise HTTPException(404)
    q = (q or "").strip()
    if len(q) < 2:
        return {"hits": []}

    def run():
        hits = []
        with fitz.open(_dir(key) / "view.pdf") as doc:
            rng = [page - 1] if page and 0 < page <= len(doc) else range(len(doc))
            for i in rng:
                pg = doc[i]
                w, h = pg.rect.width, pg.rect.height
                rects = pg.search_for(q, quads=False)
                if not rects and len(q) > 40:  # long excerpts: try the opening words
                    rects = pg.search_for(" ".join(q.split()[:6]))
                for rc in rects[:20]:
                    hits.append(dict(page=i + 1, rect=[rc.x0 / w, rc.y0 / h, rc.x1 / w, rc.y1 / h]))
                if len(hits) >= limit:
                    break
        return hits
    return {"hits": await asyncio.to_thread(run)}


@router.get("/view/k/{key}/text/{n}")
async def view_text(request: Request, key: str, n: int):
    meta = _meta(key)
    if not _grant_ok(request, meta) or meta["kind"] != "pdf":
        raise HTTPException(404)
    with fitz.open(_dir(key) / "view.pdf") as doc:
        if n < 1 or n > len(doc):
            raise HTTPException(404)
        return {"text": doc[n - 1].get_text()}


@router.get("/view/k/{key}/sheet")
async def view_sheet(request: Request, key: str, name: str = "", offset: int = 0, limit: int = 200, q: str = ""):
    meta = _meta(key)
    if not _grant_ok(request, meta) or meta["kind"] != "sheet":
        raise HTTPException(404)
    limit = max(1, min(limit, 1000))
    src = meta.get("source_kind")
    path = _dir(key) / f"original.{src}"
    ql = q.lower().strip()

    def read():
        rows = []
        if src == "csv":
            text = path.read_bytes().decode("utf-8-sig", errors="replace")
            it = csv.reader(io.StringIO(text))
        else:
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            ws = wb[name] if name in wb.sheetnames else wb[wb.sheetnames[0]]
            it = ws.iter_rows(values_only=True)
        total = 0
        width = 0
        for i, row in enumerate(it):
            vals = ["" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v)) for v in row]
            while vals and vals[-1] == "":
                vals.pop()
            if ql and not any(ql in v.lower() for v in vals):
                continue
            total += 1
            if offset < total <= offset + limit:
                rows.append([i + 1] + vals)
                width = max(width, len(vals))
        if src != "csv":
            wb.close()
        return dict(rows=rows, total=total, width=min(width, 60))
    return await asyncio.to_thread(read)


@router.get("/view/thumb")
async def view_thumb(request: Request, u: str, n: int = 1):
    try:
        info = await open_url(request, u)
    except HTTPException as e:
        return Response(_placeholder("Preview unavailable" if e.status_code != 404 else "Not found"), media_type="image/svg+xml",
                        headers={"Cache-Control": "no-store"})
    if info["kind"] == "sheet":
        return Response(_placeholder("Spreadsheet", sheet=True), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})
    n = max(1, min(n, info["pages"] or 1))
    png = await asyncio.to_thread(_render, info["key"], n, 0.5, 0)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store" if info.get("sensitive") else "private, max-age=3600"})


def _placeholder(label: str, sheet: bool = False) -> bytes:
    grid = "".join(f'<line x1="20" y1="{40 + i * 22}" x2="200" y2="{40 + i * 22}" stroke="#E3E7E1"/>' for i in range(10)) if sheet else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="220" height="300" viewBox="0 0 220 300"><rect width="220" height="300" fill="#fff"/>{grid}'
            f'<text x="110" y="280" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#5B6762">{label}</text></svg>').encode()
