"""UX06.1 theme integrity: component colours follow the surface they are drawn on, in both environments and appearances.

1. Static contract (always runs): an interface rule that paints a hard-coded fill also sets the foreground meant for that
   fill (or uses a paired token). Inherited text on a hard-coded fill is exactly the defect behind the unreadable tender
   cards in dark Studio. Document surfaces (paper pages, previews, thumbnails, spreadsheets) are exempt: they keep their
   own light presentation and re-apply the light token set inside them.
2. Rendered contract (runs when a headless Chrome is available): Studio and Your Office screens are rendered dark and light
   and every visible piece of interface text is measured against its actual composited background (WCAG AA 4.5:1, large
   text 3:1); form-control boundaries 3:1; keyboard focus visible.
"""
import os
import re
import shutil
import socket
import threading
import time

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
SHEETS = ["app/static/studio/studio.css", "app/static/studio/live.css", "app/static/studio/command.css", "app/static/studio/decisions.css", "app/static/office/ui.css", "app/static/style.css",
          "app/static/viewer/viewer.css", "app/static/design/tokens.css"]
SCRIPTS = ["app/static/studio/live.js", "app/static/studio/agent.js", "app/static/studio/decisions.js"]
TEMPLATES = "app/templates"
# document content and purely decorative layers (not text containers)
DOC = re.compile(r"\.paper|\.pg\b|\.tn-frame|\.mini|\.form-paper|\.specimen|\.dv-pg|\.dv-sheet|\.dv-rail|\.realpg|\.docgrid|\.thumb|"
                 r"avatar-lg\.logo|\.overlay|dv-overlay|::before|::after|\.marquee|\.hero-field|\.scan|\.xbox|\.s2-canvas|\.cov|"
                 r"\.tl i|\.gt span|\.ph\b|data-theme|data-office-theme|#officeFrame|\.band\.resolve|tr\.hl|:root|\.q-market|"
                 r"\.bar i|\.dv-pg \.hl|\.sk\b|\.rule\b|\.pg ")
FILL = re.compile(r"background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,8}\b|white\b|rgb)")


def _rules(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css):
        yield m.group(1).strip(), m.group(2)


def test_hard_coded_fills_carry_their_own_foreground():
    bad = []
    blocks = []
    for p in SHEETS:
        blocks.append((p, open(os.path.join(ROOT, p)).read()))
    for p in SCRIPTS:  # stylesheets injected from scripts
        blocks += [(p, m) for m in re.findall(r"textContent\s*=\s*`([^`]*)`", open(os.path.join(ROOT, p)).read())]
    for p, css in blocks:
        for sel, body in _rules(css):
            if FILL.search(body) and not re.search(r"(^|;)\s*color\s*:", body) and not DOC.search(sel):
                bad.append(f"{p}: {sel[:80]} {{{body[:80]}}}")
    for d, _, files in os.walk(os.path.join(ROOT, TEMPLATES)):
      for name in [f for f in files if f.endswith(".html")]:
        for m in re.finditer(r'style="([^"]*)"', open(os.path.join(d, name)).read()):
            body = m.group(1)
            if FILL.search(body) and not re.search(r"(^|;)\s*color\s*:", body):
                bad.append(f"{name}: style=\"{body[:100]}\"")
    assert not bad, "hard-coded fill with inherited text colour:\n" + "\n".join(bad)


def test_dark_and_light_token_sets_pair_every_surface_with_a_readable_foreground():
    def lum(h):
        h = h.lstrip("#")
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        f = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]

    def ratio(a, b):
        x, y = lum(a), lum(b)
        return (max(x, y) + 0.05) / (min(x, y) + 0.05)

    for p in ("app/static/design/tokens.css", "app/static/studio/studio.css"):
        css = open(os.path.join(ROOT, p)).read()
        light = dict(re.findall(r"--([a-z-]+):(#[0-9A-Fa-f]{6})", re.search(r":root\{(.*?)\n\}", css, re.S).group(1)))
        dark = dict(light, **dict(re.findall(r"--([a-z-]+):(#[0-9A-Fa-f]{6})", re.search(r'\[data-theme="dark"\]\{(.*?)\n\}', css, re.S).group(1))))
        for name, t in (("light", light), ("dark", dark)):
            for bg in ("paper", "surface", "surface-muted"):
                assert ratio(t["ink"], t[bg]) >= 4.5 and ratio(t["ink-muted"], t[bg]) >= 4.5, (p, name, bg)
                assert ratio(t["line-control"], t[bg]) >= 3, (p, name, "control boundary", bg)
                assert ratio(t["focus"], t[bg]) >= 3, (p, name, "focus", bg)
            assert ratio(t["ink-inverse"], t["surface-inverse"]) >= 4.5, (p, name)
            assert ratio(t["inv-soft"], t["surface-inverse"]) >= 4.5, (p, name, "inverse secondary")
            for k in ("pass", "fail", "review", "autobonds"):
                assert ratio(t[f"{k}-fg"], t[f"{k}-bg"]) >= 4.5, (p, name, k)
        assert dark["paper"].upper() == "#141D1A" and dark["surface"].upper() == "#202C27" and dark["surface-muted"].upper() == "#26362E"


def _chrome():
    try:
        import playwright  # noqa: F401
    except ImportError:
        return None
    return next((x for x in ("/usr/bin/google-chrome", shutil.which("chromium") or "", shutil.which("google-chrome") or "") if x and os.path.exists(x)), None)


@pytest.mark.skipif(not _chrome(), reason="headless Chrome / Playwright not available")
def test_rendered_screens_meet_contrast_in_both_environments_and_appearances():
    from tests.test_pipeline import FIX, client
    from app.worker import run_pending
    import uvicorn
    from app.main import app
    with open(os.path.join(FIX, "tender.txt"), "rb") as f:
        pid = client.post("/api/v2/projects", data={"title": "Theme audit tender", "new_company": "Contrast Check Builders Ltd", "scope": "qualify"},
                          files=[("tender_files", ("tender.txt", f.read(), "text/plain"))]).json()["id"]
    for _ in range(8):
        run_pending()
        client.get(f"/api/v2/projects/{pid}")
        a = client.get(f"/api/v2/projects/{pid}/readiness").json()
        if a["state"] == "assessed":
            break
    jid = a["job_id"]
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"
    check = open(os.path.join(ROOT, "tests", "theme", "contrast.js")).read()
    cookie = client.cookies
    from playwright.sync_api import sync_playwright
    failures = {}
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=_chrome(), args=["--no-sandbox"])
            for studio_ap, office_ap in (("dark", "light"), ("light", "dark")):
                ctx = b.new_context(viewport={"width": 1280, "height": 860})
                ctx.add_cookies([dict(name=k, value=v, url=base) for k, v in cookie.items()])
                ctx.add_init_script(f"try{{localStorage.setItem('studio.appearance', JSON.stringify({{studio:'{studio_ap}',office:'{office_ap}'}}))}}catch(e){{}}")
                pg = ctx.new_page()
                for name, js in (("landing", "home()"), ("wizard-find", "startWizard('');tsSearch('Theme')"),
                                 ("wizard-picked", "startWizard('');tsSearch('');setTimeout(()=>{const b=document.querySelector('.ts-i');b&&b.click()},700)"),
                                 ("wizard-company", "startWizard('');w=1;wizard()"), ("wizard-review", "startWizard('');w=4;wizard()"),
                                 ("assessment", f"openProject({pid})"), ("appearance", "home();profileSettings()"),
                                 ("cc-activity", f"openProject({pid}).then(()=>ccNav('Activity'))"),
                                 ("cc-decisions", f"openProject({pid}).then(()=>ccNav('Decisions'))"),
                                 ("cc-deliverables", f"openProject({pid}).then(()=>ccNav('Deliverables'))"),
                                 ("cc-intake", f"openProject({pid}).then(()=>ccIntake('main_tender'))")):
                    pg.goto(base + "/")
                    pg.wait_for_function("typeof home==='function' && typeof ME!=='undefined' && ME && document.querySelector('#app').innerHTML.length>50")
                    assert pg.evaluate("document.documentElement.dataset.theme") == studio_ap   # applied before first paint
                    pg.evaluate(js)
                    time.sleep(1.8)
                    if out := pg.evaluate(check):
                        failures[f"studio {studio_ap} {name}"] = out[:6]
                pg.keyboard.press("Tab"); pg.keyboard.press("Tab")
                ring = pg.evaluate("(()=>{const e=document.activeElement,c=getComputedStyle(e);return e!==document.body&&(parseFloat(c.outlineWidth)>0&&c.outlineStyle!=='none'||c.boxShadow!=='none')})()")
                assert ring, f"keyboard focus not visible in Studio ({studio_ap})"
                for path in ("/office", f"/jobs/{jid}", f"/jobs/{jid}/forms", f"/jobs/{jid}/plan", "/companies", "/actions"):
                    pg.goto(base + path)
                    assert pg.evaluate("document.documentElement.dataset.theme") == office_ap
                    time.sleep(0.6)
                    if out := pg.evaluate(check):
                        failures[f"office {office_ap} {path}"] = out[:6]
                ctx.close()
            b.close()
    finally:
        server.should_exit = True
    assert not failures, failures


def test_every_colour_token_used_is_defined():
    """An undefined token silently falls back to its hard-coded light value, which is how a light fill reaches dark Studio."""
    import glob
    files = [f for pat in ("app/static/**/*.css", "app/static/**/*.js", "app/templates/**/*.html")
             for f in glob.glob(os.path.join(ROOT, pat), recursive=True)]
    defined, used = set(), {}
    for f in files:
        t = open(f).read()
        defined |= set(re.findall(r"(--[a-zA-Z0-9-]+)\s*:", t))
        for u in re.findall(r"var\((--[a-zA-Z0-9-]+)", t):
            used.setdefault(u, os.path.relpath(f, ROOT))
    assert not {u: f for u, f in used.items() if u not in defined}
