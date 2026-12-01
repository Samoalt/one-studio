/* UX06.1 theme integrity check, run inside the page. For every visible piece of interface text it composites the text
   colour over the element's actual background (all ancestor layers) and measures the WCAG contrast ratio; it also checks
   the boundaries of form controls. Document content (paper pages, previews, thumbnails) is excluded: it keeps its own
   presentation. Returns a list of failures. */
(() => {
  const DOC = '.paper,.pg,.tn-frame,.mini,.mini-pg,.realpg,img,iframe,canvas,svg,.doc-page,.vw-page,.viewer-page,[data-document]';
  const parse = c => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return [0, 0, 0, 0]; const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (top, bot) => { const a = top[3]; return [top[0] * a + bot[0] * (1 - a), top[1] * a + bot[1] * (1 - a), top[2] * a + bot[2] * (1 - a), 1]; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const rootBg = () => { const h = parse(getComputedStyle(document.documentElement).backgroundColor); const b = parse(getComputedStyle(document.body).backgroundColor); return b[3] ? over(b, h[3] ? h : [255, 255, 255, 1]) : (h[3] ? h : [255, 255, 255, 1]); };
  const bgOf = el => {
    const layers = [];
    for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
      const cs = getComputedStyle(e), c = parse(cs.backgroundColor);
      const op = parseFloat(cs.opacity);
      if (c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
      if (e === document.body) break;
    }
    let b = layers.length && layers[layers.length - 1][3] >= 1 ? layers.pop() : rootBg();
    while (layers.length) b = over(layers.pop(), b);
    return b;
  };
  const visible = el => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false; for (let e = el; e; e = e.parentElement) { const cs = getComputedStyle(e); if (cs.visibility === 'hidden' || cs.display === 'none' || parseFloat(cs.opacity) < 0.05) return false; } return true; };
  const effOpacity = el => { let o = 1; for (let e = el; e; e = e.parentElement) o *= parseFloat(getComputedStyle(e).opacity); return o; };
  const disabled = el => !!el.closest('[disabled],[aria-disabled="true"],.skipped');
  const label = el => (el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) + ' “' + (el.innerText || el.value || '').trim().slice(0, 40) + '”';
  const out = [], seen = new Set();
  const check = (el, text) => {
    if (!visible(el) || el.closest(DOC) || disabled(el)) return;
    const cs = getComputedStyle(el), fg0 = parse(cs.color), bg = bgOf(el);
    const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * effOpacity(el)], bg);
    const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight) >= 700;
    const need = (size >= 24 || (bold && size >= 18.66)) ? 3 : 4.5;
    const r = ratio(fg, bg);
    if (r + 0.01 < need) { const k = label(el) + r.toFixed(2); if (!seen.has(k)) { seen.add(k); out.push({ kind: 'text', el: label(el), ratio: +r.toFixed(2), need, fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')' }); } }
  };
  document.querySelectorAll('body *').forEach(el => {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'OPTION'].includes(el.tagName)) return;
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (own) check(el, true);
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) && el.type !== 'hidden' && el.type !== 'file' && el.type !== 'checkbox' && el.type !== 'radio') {
      if (el.value) check(el, true);
      // control boundary (WCAG 1.4.11): the border, or the field's own fill, must stand out from the surface around it
      if (visible(el) && !el.closest(DOC) && !disabled(el)) {
        // a borderless field inside a bordered composer takes its boundary from the composer
        let box = el;
        while (box && box !== document.body && !(parseFloat(getComputedStyle(box).borderTopWidth) > 0 && parse(getComputedStyle(box).borderTopColor)[3] > 0)
               && bgOf(box).join() === bgOf(box.parentElement || document.body).join()) box = box.parentElement;
        if (!box || box === document.body) box = el;
        const cs = getComputedStyle(box), outer = bgOf(box.parentElement || document.body), fill = bgOf(box), bc = parse(cs.borderTopColor);
        const bw = parseFloat(cs.borderTopWidth), edge = bw > 0 && bc[3] > 0 ? over(bc, outer) : fill;
        const r = Math.max(ratio(edge, outer), ratio(fill, outer));
        if (r + 0.01 < 3) out.push({ kind: 'boundary', el: label(el), ratio: +r.toFixed(2), need: 3, fg: cs.borderTopColor, bg: 'rgb(' + outer.slice(0, 3).map(Math.round).join(',') + ')' });
      }
    }
  });
  return out;
})()
