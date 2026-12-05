"""CI10 - organograms: the company's own structure and the project team, drawn deterministically (no image model).

Company organogram - lives in the Company Master. Each person's role, department and reporting line are facts:
  - read from documents (a readable organisation chart, a profile, CVs): a reporting line read from a document is a
    PROPOSAL until someone confirms it
  - entered or corrected in Your Office (manual facts, history kept): confirmed
  - vacancies and external specialists are people records with engagement 'vacancy' / 'external'
  Witnesses, auditors and commissioners are not staff and never appear (matching.person_class).

Project organogram - a Technical Agent deliverable, separate from the company organogram. Built from the tender's
personnel requirements (every required position appears, filled or not), the canonical commitments (confirmed and
provisional nominations kept distinct, lots shown), and the company organogram's CONFIRMED reporting lines between the
named people. Where no confirmed line exists, positions are arranged by role (management, site leadership, specialist
and supervisory roles) and those lines are drawn dashed and labelled as a role structure to confirm - never presented
as a named reporting relationship. No workforce numbers are invented.

render(tree) draws either as SVG: automatic tidy layout, wide levels stacked into columns, wrapped text, orthogonal
connectors, a legend, white background, sized to print. pdf(svg) places it on an A4 landscape page.
"""
import hashlib
import html
import re

# ------------------------------------------------------------------ the trees
ROLE_RANK = [  # (rank, pattern): lower rank leads (role structure only - used when no confirmed line exists)
    (0, r"contract(s)?\s+manager|project\s+(manager|director)|managing\s+director|director\s+of\s+works"),
    (1, r"site\s+(agent|manager)|resident\s+(engineer|agent)|construction\s+manager|project\s+engineer"),
    (2, r"engineer|surveyor|quantity\s+surveyor|architect|planner|\bqs\b|safety|health|environment|she\b|hse|quality"),
    (3, r"foreman|supervisor|inspector|clerk|technician|storekeeper|operator|chargehand"),
]
STAFF_EXCLUDE = re.compile(r"witness|auditor|commissioner\s+for\s+oaths|advocate\s+.*oath|notary", re.I)


def _rank(role: str) -> int:
    for n, rx in ROLE_RANK:
        if re.search(rx, role or "", re.I):
            return n
    return 2


def _slug(v: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (v or "").lower()).strip("_")


def company(s, company_id: int, facts: list | None = None) -> dict:
    """The company organogram from the Company Master (current facts)."""
    from . import kgraph
    from .models import Company, CompanyFact
    c = s.get(Company, company_id)
    if facts is None:
        facts = [f for f in s.query(CompanyFact).filter_by(company_id=company_id, superseded_in=None).all()
                 if f.review_status != "quarantined"]
    kgraph.sync_entities(company_id)
    by_e = kgraph.facts_by_entity(s, company_id, facts)
    people = []
    for e in kgraph.entities(s, company_id, "person"):
        fs = by_e.get(e.id, [])
        if not fs:
            continue
        a: dict = {}
        for f in sorted(fs, key=lambda x: (x.method != "manual" and x.method != "manual_correction", -x.id)):
            a.setdefault(f.attribute.lower(), f)
        role = str((a.get("role") or a.get("designation") or a.get("position") or a.get("capacity") or type("", (), {"value": ""})).value or "")
        if STAFF_EXCLUDE.search(role) or STAFF_EXCLUDE.search(e.name):
            continue
        eng = str(getattr(a.get("engagement"), "value", "") or "").lower()
        kind = "vacancy" if "vacan" in eng or e.name.lower().startswith("vacant") else "external" if "extern" in eng or "consult" in eng else "staff"
        rep = a.get("reports_to")
        people.append(dict(id=f"person:{e.id}", entity_id=e.id, name=e.name, role=role[:120],
                           department=str(getattr(a.get("department"), "value", "") or "")[:80], kind=kind,
                           reports_to_name=str(rep.value) if rep else None, reports_to_fact=rep.id if rep else None,
                           line_confirmed=bool(rep and (rep.method in ("manual", "manual_correction") or rep.review_status == "verified")),
                           source=dict(document_id=rep.document_id, page=rep.page) if rep and rep.document_id else None))
    by_name = {kgraph.norm(p["name"]): p for p in people}
    root = dict(id="company", title=c.name if c else "Company", subtitle="Company", style="root", children=[])
    nodes = {"company": root}
    for p in people:
        nodes[p["id"]] = dict(id=p["id"], title="Vacant position" if p["kind"] == "vacancy" else p["name"],
                              subtitle=" · ".join(x for x in (p["role"], p["department"]) if x) or "Role not recorded",
                              style={"vacancy": "vacant", "external": "external"}.get(p["kind"], "confirmed"), children=[], person=p)
    lines = []
    for p in people:
        parent = None
        if p["reports_to_name"]:
            boss = by_name.get(kgraph.norm(p["reports_to_name"])) or next(
                (q for q in people if q is not p and kgraph.norm(q["role"]) == kgraph.norm(p["reports_to_name"])), None)
            if boss and boss is not p:
                parent = boss["id"]
        edge = "confirmed" if parent and p["line_confirmed"] else "proposed" if parent else "unrecorded"
        lines.append(dict(child=p["id"], parent=parent or "company", state=edge))
    # a reporting cycle in the records is broken at the company (and shown as unrecorded) rather than drawn
    parent_of = {x["child"]: x["parent"] for x in lines}
    for x in lines:
        seen, cur = set(), x["parent"]
        while cur != "company" and cur not in seen:
            seen.add(cur)
            cur = parent_of.get(cur, "company")
        if cur != "company":
            x["parent"], x["state"] = "company", "unrecorded"
            parent_of[x["child"]] = "company"
    for x in sorted(lines, key=lambda x: (_rank(nodes[x["child"]]["person"]["role"]), nodes[x["child"]]["title"])):
        n = nodes[x["child"]]
        n["edge"] = x["state"]
        nodes[x["parent"]]["children"].append(n)
    return dict(kind="company", title=f"{root['title']} — company organogram", root=root, people=people, lines=lines,
                proposed=[x for x in lines if x["state"] == "proposed"],
                note="Reporting lines read from documents are proposals until confirmed. Unrecorded lines are shown under the company.")


def project(s, job) -> dict:
    """The project organogram: required positions, nominations (confirmed / provisional), lots, and the company's
    confirmed reporting lines between the named people; otherwise a role structure to confirm."""
    from . import commitments as cmm
    from . import kgraph
    from .models import Company, Tender
    from .requirements import read_tender
    c, t = s.get(Company, job.company_id), s.get(Tender, job.tender_id)
    from .models import Criterion
    reqs = list(read_tender(s, t.id).get("personnel") or [])
    # the qualification criteria name positions too (a tender whose personnel table was read as criteria)
    reqs += [dict(role=c_.subject, page=c_.page) for c_ in s.query(Criterion).filter_by(tender_id=t.id, category="personnel").all()
             if c_.subject]
    commits = {x["key"]: x for x in cmm.build(s, job) if x["key"].startswith("personnel:")}
    roles, seen = [], set()
    for p in reqs:
        slug = _slug(p.get("role") or "")
        if slug and slug not in seen:
            seen.add(slug)
            roles.append(dict(slug=slug, role=p.get("role"), page=p.get("page"), required=True))
    for k in commits:  # a position the customer nominated that the tender reading did not list
        slug = k.split(":", 1)[1]
        if slug not in seen:
            seen.add(slug)
            roles.append(dict(slug=slug, role=slug.replace("_", " ").title(), page=None, required=False))
    from .preparation import latest_responses
    pc = latest_responses(s, job.id).get("personnel_commitment")
    pc_people = (((pc.detail or {}).get("structured") or {}).get("people") or {}) if pc is not None and isinstance(pc.detail, dict) else {}
    comp = company(s, job.company_id)
    by_name = {kgraph.norm(p["name"]): p for p in comp["people"]}
    nodes, named = {}, {}
    for r in roles:
        cm = commits.get(f"personnel:{r['slug']}") or {}
        v = cm.get("value") or {}
        who = v.get("text") if isinstance(v, dict) else None
        state = "vacant" if not who else ("provisional" if cm.get("status") != "confirmed" or v.get("provisional") else "confirmed")
        lots = list((pc_people.get(f"key_personnel:{r['slug']}") or {}).get("lots") or [])
        appointment = (v.get("commitment") or {}) if isinstance(v, dict) else {}
        sub = " · ".join(x for x in [appointment.get("duration"), appointment.get("time")] if x)
        nodes[r["slug"]] = dict(id=f"role:{r['slug']}", title=r["role"] + (f" ({', '.join(lots)})" if lots else ""),
                                subtitle=(who or "To be named") + (f" — {sub}" if sub and who else ""),
                                style=state, children=[], role=r["role"], person=who, rank=_rank(r["role"]), lots=lots,
                                tender_page=r["page"])
        if who:
            named[kgraph.norm(who)] = r["slug"]
    root = dict(id="contractor", title=c.name if c else "Contractor", subtitle=f"Contractor — {t.title}"[:120] if t else "Contractor",
                style="root", children=[])
    parent: dict = {}
    for slug, n in nodes.items():
        # 1) the company organogram's CONFIRMED line between two named people on this team
        p = by_name.get(kgraph.norm(n["person"] or ""))
        if p and p["line_confirmed"] and p["reports_to_name"]:
            boss = named.get(kgraph.norm(p["reports_to_name"]))
            if boss and boss != slug:
                parent[slug] = (boss, "confirmed")
                continue
    # 2) otherwise by role: the next higher-ranked position present (a role structure to confirm)
    ranks = sorted({n["rank"] for n in nodes.values()})
    for slug, n in nodes.items():
        if slug in parent:
            continue
        higher = [r for r in ranks if r < n["rank"]]
        if higher:
            lead = sorted((x for x in nodes.values() if x["rank"] == higher[-1]), key=lambda x: x["title"])[0]
            parent[slug] = (lead["id"].split(":", 1)[1], "role")
        else:
            parent[slug] = (None, "role")
    # break any cycle the confirmed lines could form
    for slug in list(parent):
        seen, cur = set(), slug
        while cur and cur not in seen:
            seen.add(cur)
            cur = parent.get(cur, (None, ""))[0]
        if cur:
            parent[slug] = (None, "role")
    for slug, n in sorted(nodes.items(), key=lambda kv: (kv[1]["rank"], kv[1]["title"])):
        p, how = parent[slug]
        n["edge"] = "confirmed" if how == "confirmed" else "role"
        (nodes[p]["children"] if p else root["children"]).append(n)
    states = [n["style"] for n in nodes.values()]
    return dict(kind="project", title=f"Project organogram — {t.title if t else ''}".strip(" —"), root=root,
                positions=len(nodes), confirmed=states.count("confirmed"), provisional=states.count("provisional"),
                vacant=states.count("vacant"),
                note="Positions are those the tender requires. Lines marked 'role structure' follow the usual site hierarchy by "
                     "role and are to be confirmed; solid lines are reporting lines confirmed in the company's records. "
                     "No workforce numbers are shown.")


def fingerprint(tree: dict) -> str:
    def walk(n):
        return [n["id"], n["title"], n.get("subtitle"), n.get("style"), n.get("edge"), [walk(c) for c in n["children"]]]
    return hashlib.sha256(repr(walk(tree["root"])).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ deterministic SVG
BOX_W, BOX_H, HGAP, VGAP, STACK_AT, MARGIN = 196, 66, 22, 54, 5, 36
STYLE = {  # fill, stroke, dash, label (all text is dark ink on a light fill: printable and legible)
    "root": ("#E8EEF7", "#23395B", None, "Company"),
    "confirmed": ("#FFFFFF", "#23395B", None, "Confirmed"),
    "provisional": ("#FFF6E0", "#9A6200", "6 4", "Provisional nomination"),
    "vacant": ("#F4F4F4", "#6B6B6B", "3 3", "Vacant / to be named"),
    "external": ("#EEF6EE", "#2F6B2F", None, "External specialist"),
}
EDGE = {"confirmed": (None, "#23395B"), "proposed": ("6 4", "#9A6200"), "role": ("6 4", "#6B6B6B"), "unrecorded": ("2 4", "#9B9B9B")}
EDGE_LABEL = {"confirmed": "Confirmed reporting line", "proposed": "Reporting line read from a document (to confirm)",
              "role": "Role structure (to confirm)", "unrecorded": "Reporting line not recorded"}


def _wrap(text: str, width: int, lines: int) -> list[str]:
    words, out, cur = str(text or "").split(), [], ""
    for w in words:
        if len(w) > width:
            w = w[:width - 1] + "…"
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = f"{cur} {w}".strip()
        else:
            out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = (out[-1][:width - 1] + "…") if len(out[-1]) >= width else out[-1] + "…"
    return out or [""]


def _layout(n: dict) -> tuple[float, float]:
    """Size of the subtree; leaf-only families wider than STACK_AT are stacked in columns under the parent."""
    kids = n["children"]
    if not kids:
        n["_w"], n["_h"], n["_stack"] = BOX_W, BOX_H, 0
        return BOX_W, BOX_H
    for k in kids:
        _layout(k)
    if len(kids) > STACK_AT and all(not k["children"] for k in kids):
        cols = -(-len(kids) // 6)  # at most six boxes per column
        per = -(-len(kids) // cols)
        n["_stack"], n["_cols"], n["_per"] = 1, cols, per
        w = max(BOX_W, cols * (BOX_W + 28) + (cols - 1) * HGAP)
        n["_w"], n["_h"] = w, BOX_H + VGAP + per * (BOX_H + 16)
        return n["_w"], n["_h"]
    n["_stack"] = 0
    w = sum(k["_w"] for k in kids) + HGAP * (len(kids) - 1)
    n["_w"] = max(BOX_W, w)
    n["_h"] = BOX_H + VGAP + max(k["_h"] for k in kids)
    return n["_w"], n["_h"]


def _place(n: dict, x: float, y: float, boxes: list, edges: list):
    n["_x"], n["_y"] = x + (n["_w"] - BOX_W) / 2, y
    boxes.append(n)
    kids = n["children"]
    if not kids:
        return
    cy = y + BOX_H + VGAP
    if n["_stack"]:
        total = n["_cols"] * (BOX_W + 28) + (n["_cols"] - 1) * HGAP
        x0 = x + (n["_w"] - total) / 2
        for i, k in enumerate(kids):
            col, row = divmod(i, n["_per"])
            kx, ky = x0 + col * (BOX_W + 28 + HGAP) + 28, cy + row * (BOX_H + 16)
            k["_x"], k["_y"] = kx, ky
            boxes.append(k)
            edges.append(("stack", n, k, kx - 14))
        return
    w = sum(k["_w"] for k in kids) + HGAP * (len(kids) - 1)
    kx = x + (n["_w"] - w) / 2
    for k in kids:
        _place(k, kx, cy, boxes, edges)
        edges.append(("tree", n, k, None))
        kx += k["_w"] + HGAP


def _scene(tree: dict) -> dict:
    """The drawing as primitives (one layout, two writers: SVG for the screen, native PDF drawing for print - MuPDF's
    SVG import drops dash patterns, which carry meaning here)."""
    root = tree["root"]
    _layout(root)
    boxes, edges = [], []
    top = MARGIN + 44
    _place(root, MARGIN, top, boxes, edges)
    width = max(root["_w"] + 2 * MARGIN, 760)
    used_styles = sorted({b.get("style") for b in boxes}, key=list(STYLE).index)
    used_edges = sorted({k.get("edge") or "confirmed" for _, _, k, _ in edges}, key=list(EDGE).index)
    items = [("box", s_, STYLE[s_][3]) for s_ in used_styles] + [("edge", e_, EDGE_LABEL[e_]) for e_ in used_edges]
    legend_y = top + root["_h"] + 34
    # legend columns as wide as the longest label needs (labels never run into each other)
    need = 40 + 6.2 * max((len(x[2]) for x in items), default=10)
    ncol = max(1, min(3, int((width - 2 * MARGIN) // need)))
    col_w = (width - 2 * MARGIN) / ncol
    rows = -(-len(items) // ncol)
    note = _wrap(tree.get("note") or "", int((width - 2 * MARGIN) / 5.4), 4) if tree.get("note") else []
    height = legend_y + 26 * rows + MARGIN + 14 * len(note) + (8 if note else 0)
    ops = [("text", MARGIN, MARGIN + 14, tree["title"], 17, True, "#141414", "start")]
    for kind, p, k, trunk in edges:  # connectors first, so boxes sit on top of them
        dash, col = EDGE.get(k.get("edge") or "confirmed", EDGE["confirmed"])
        px, py = p["_x"] + BOX_W / 2, p["_y"] + BOX_H
        my = py + VGAP / 2
        if kind == "tree":
            kx = k["_x"] + BOX_W / 2
            pts = [(px, py), (px, my), (kx, my), (kx, k["_y"])]
        else:
            ky = k["_y"] + BOX_H / 2
            pts = [(px, py), (px, my), (trunk, my), (trunk, ky), (k["_x"], ky)]
        ops.append(("path", pts, col, dash, 1.4))
    for b in boxes:
        fill, stroke, dash, _ = STYLE.get(b.get("style"), STYLE["confirmed"])
        x, y = b["_x"], b["_y"]
        ops.append(("rect", x, y, BOX_W, BOX_H, fill, stroke, dash))
        ty = y + 18
        for ln in _wrap(b["title"], 28, 2):
            ops.append(("text", x + BOX_W / 2, ty, ln, 12, True, "#141414", "middle"))
            ty += 14
        for ln in _wrap(b.get("subtitle") or "", 34, 2 if ty < y + 36 else 1):
            ops.append(("text", x + BOX_W / 2, ty + 1, ln, 10.5, False, "#3A3A3A", "middle"))
            ty += 13
    for i, (kind, k, label) in enumerate(items):
        cx, cy = MARGIN + (i % ncol) * col_w, legend_y + (i // ncol) * 26
        if kind == "box":
            fill, stroke, dash, _ = STYLE[k]
            ops.append(("rect", cx, cy - 10, 22, 14, fill, stroke, dash))
        else:
            dash, col = EDGE[k]
            ops.append(("path", [(cx, cy - 3), (cx + 22, cy - 3)], col, dash, 1.6))
        ops.append(("text", cx + 30, cy + 1, label, 11, False, "#141414", "start"))
    for i, ln in enumerate(note):  # the note wrapped to the drawing's width (never clipped)
        ops.append(("text", MARGIN, legend_y + 26 * rows + 4 + 14 * i, ln, 10, False, "#3A3A3A", "start"))
    return dict(width=width, height=height, ops=ops, boxes=boxes, edges=edges)


def render(tree: dict) -> str:
    """The organogram as a standalone SVG (white background, legend, title). Deterministic for the same tree."""
    sc = _scene(tree)
    w, h = sc["width"], sc["height"]
    esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="{w:.0f}" height="{h:.0f}" '
           f'font-family="Helvetica, Arial, sans-serif" role="img" aria-label="{esc(tree["title"])}">',
           f'<title>{esc(tree["title"])}</title>', f'<rect x="0" y="0" width="{w:.0f}" height="{h:.0f}" fill="#FFFFFF"/>']
    for op in sc["ops"]:
        if op[0] == "rect":
            _, x, y, bw, bh, fill, stroke, dash = op
            da = f' stroke-dasharray="{dash}"' if dash else ""
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw}" height="{bh}" rx="{6 if bw > 30 else 3}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"{da}/>')
        elif op[0] == "path":
            _, pts, col, dash, sw = op
            da = f' stroke-dasharray="{dash}"' if dash else ""
            d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{sw}"{da}/>')
        else:
            _, x, y, t, size, bold, fill, anchor = op
            out.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}"{" font-weight=\"700\"" if bold else ""} fill="{fill}" '
                       f'text-anchor="{anchor}">{esc(t)}</text>')
    out.append("</svg>")
    return "\n".join(out)


def _rgb(hexv: str) -> tuple:
    hexv = hexv.lstrip("#")
    return tuple(int(hexv[i:i + 2], 16) / 255 for i in (0, 2, 4))


def pdf(tree: dict, title: str | None = None) -> bytes:
    """The drawing on one A4 landscape page, scaled to fit and never cropped, drawn natively (dashes kept)."""
    import pymupdf
    sc = _scene(tree)
    doc = pymupdf.open()
    pw, ph = 842, 595
    page = doc.new_page(width=pw, height=ph)
    k = min((pw - 56) / sc["width"], (ph - 56) / sc["height"])
    ox, oy = (pw - sc["width"] * k) / 2, (ph - sc["height"] * k) / 2
    P = lambda x, y: pymupdf.Point(ox + x * k, oy + y * k)  # noqa: E731
    for op in sc["ops"]:
        if op[0] == "rect":
            _, x, y, bw, bh, fill, stroke, dash = op
            page.draw_rect(pymupdf.Rect(P(x, y), P(x + bw, y + bh)), color=_rgb(stroke), fill=_rgb(fill), width=1.2 * k * 1.4,
                           dashes=f"[{dash}] 0" if dash else None, radius=0.06 if bw > 30 else None)
        elif op[0] == "path":
            _, pts, col, dash, sw = op
            page.draw_polyline([P(x, y) for x, y in pts], color=_rgb(col), width=sw * k, dashes=f"[{dash}] 0" if dash else None)
        else:
            _, x, y, t, size, bold, fill, anchor = op
            # the base-14 fonts carry WinAnsi only: dashes, ellipses and similar marks are written plainly
            t = t.replace("—", " - ").replace("–", "-").replace("…", "...").replace("×", "x").replace("’", "'").replace("·", "-")
            t = t.encode("latin-1", "replace").decode("latin-1")
            font, fs = ("hebo" if bold else "helv"), size * k
            tw = pymupdf.get_text_length(t, fontname=font, fontsize=fs)
            pt = P(x, y)
            if anchor == "middle":
                pt = pymupdf.Point(pt.x - tw / 2, pt.y)
            page.insert_text(pt, t, fontsize=fs, fontname=font, color=_rgb(fill))
    doc.set_metadata({"title": title or tree["title"], "creator": "ONE STUDIO"})
    return doc.tobytes(deflate=True)


def layout_report(tree: dict) -> dict:
    """Checks the drawing is legible: no two boxes overlap, every box inside the canvas (used by the tests)."""
    root = tree["root"]
    _layout(root)
    boxes, edges = [], []
    _place(root, MARGIN, MARGIN + 44, boxes, edges)
    width = max(root["_w"] + 2 * MARGIN, 760)
    overlaps = 0
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if a["_x"] < b["_x"] + BOX_W and b["_x"] < a["_x"] + BOX_W and a["_y"] < b["_y"] + BOX_H and b["_y"] < a["_y"] + BOX_H:
                overlaps += 1
    outside = sum(1 for b in boxes if b["_x"] < 0 or b["_x"] + BOX_W > width)
    return dict(boxes=len(boxes), connectors=len(edges), overlaps=overlaps, outside=outside, width=width)
