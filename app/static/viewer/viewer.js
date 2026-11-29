/* AutoBonds Studio — Universal Document Viewer (build 7).
   One component for every internal document: full-screen (inside Studio, never a new tab), side panel, or inline.
   PDF/Word/images render page by page from the server (progressive, cached); spreadsheets as tables with sheet tabs.
   Thumbnails, page navigation, zoom, rotation, text search, source highlighting, versions, original-vs-generated
   comparison, a context panel for correcting the record beside the document, and an explicit Download button.

   Usage:  <a href="/documents/12/source" data-view data-page="3" data-hl="Registration No" data-title="CR12">…</a>
           Viewer.open({u, title, page, hl, mode:'full'|'side', versions:[{label,u}], compare:{u,label}, context:url})
           Viewer.inline(element, {u, page})
   Any link to an internal document (sources, downloads, generated files) opens here automatically; a link with the
   `download` attribute stays an explicit download. */
(function () {
  'use strict';
  const IC = {
    x: '<path d="M6 6l12 12M18 6 6 18"/>', l: '<path d="m15 6-6 6 6 6"/>', r: '<path d="m9 6 6 6-6 6"/>',
    zin: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6M11 8v6"/>', zout: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6"/>',
    fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', rot: '<path d="M20 11a8 8 0 1 1-2.3-5.7L20 8"/><path d="M20 3v5h-5"/>',
    dl: '<path d="M12 4v12M7 11l5 5 5-5"/><path d="M4 20h16"/>', rail: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    side: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>', cmp: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16"/>',
    full: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', srch: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  };
  const svg = k => `<svg viewBox="0 0 24 24" aria-hidden="true">${IC[k]}</svg>`;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const DOC_RX = /^\/(documents\/\d+\/(source|original)|.+\/(download|files)\/[^/]+|.+\.(pdf|docx?|xlsx?|csv|png|jpe?g|webp|gif)(\?|$)|.+\/specimen\.png)/i;
  const NOT_DOC = /^\/(static|view)\//;
  const fmtBytes = n => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';

  async function api(url) {
    const r = await fetch(url, { credentials: 'same-origin' });
    let j = null; try { j = await r.json(); } catch (e) { /* not json */ }
    if (!r.ok) throw new Error((j && j.detail) || ('Could not open the document (' + r.status + ')'));
    return j;
  }

  /* ---------------- one document surface (used by panes) ---------------- */
  class Surface {
    constructor(host, opts, owner) {
      this.host = host; this.o = opts; this.owner = owner; this.zoom = 0; this.rot = 0; this.hits = []; this.hi = -1;
      this.cur = Math.max(1, +opts.page || 1);
    }
    async load() {
      this.host.innerHTML = `<div class="dv-state"><div class="dv-spin"></div>Opening ${esc(this.o.title || 'document')}…</div>`;
      try { this.m = await api('/view/open?u=' + encodeURIComponent(this.o.u)); }
      catch (e) { this.host.innerHTML = `<div class="dv-state"><b>This document can't be shown</b>${esc(e.message)}${this.o.u && !/specimen/.test(this.o.u) ? `<p><a href="${esc(this.o.u)}" download>Download the original instead</a></p>` : ''}</div>`; this.owner.meta(this, null); return; }
      this.owner.meta(this, this.m);
      if (this.m.kind === 'sheet') return this.sheet(this.m.sheets[0]);
      this.pdf();
    }
    pdf() {
      const m = this.m;
      this.host.innerHTML = '<div class="dv-scroll"></div>';
      this.sc = this.host.firstChild;
      const avail = Math.max(320, this.sc.clientWidth - 40);
      const w0 = (m.sizes[0] || [595, 842])[0];
      if (!this.zoom) this.zoom = Math.min(1.6, avail / w0);
      this.layout();
      this.sc.addEventListener('scroll', () => this.onScroll(), { passive: true });
      requestAnimationFrame(() => this.go(this.cur, false));
      if (this.o.hl) this.find(this.o.hl, this.o.page || 0, true);
    }
    layout() {
      const m = this.m, z = this.zoom, sideways = this.rot % 180 !== 0;
      if (this.io) this.io.disconnect();
      this.io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) this.paint(e.target); }), { root: this.sc, rootMargin: '900px 0px' });
      let html = '';
      for (let i = 1; i <= m.pages; i++) {
        const s = m.sizes[i - 1] || m.sizes[0] || [595, 842];
        const w = (sideways ? s[1] : s[0]) * z, h = (sideways ? s[0] : s[1]) * z;
        html += `<div class="dv-pg" data-n="${i}" style="width:${w}px;height:${h}px"><span class="lbl">${i}</span></div>`;
      }
      this.sc.innerHTML = html;
      this.sc.querySelectorAll('.dv-pg').forEach(el => this.io.observe(el));
      this.drawHits();
    }
    paint(el) {
      if (el.dataset.z == this.zoom + ':' + this.rot) return;
      el.dataset.z = this.zoom + ':' + this.rot;
      const q = Math.min(3, Math.max(0.5, this.zoom * (window.devicePixelRatio || 1)));
      let img = el.querySelector('img');
      if (!img) { img = document.createElement('img'); img.alt = 'Page ' + el.dataset.n; img.decoding = 'async'; el.prepend(img); }
      img.src = `/view/k/${this.m.key}/page/${el.dataset.n}.png?z=${(Math.round(q * 4) / 4).toFixed(2)}&r=${this.rot}`;
    }
    onScroll() {
      if (!this.sc) return;
      const mid = this.sc.scrollTop + this.sc.clientHeight / 3;
      let n = 1;
      for (const el of this.sc.children) { if (el.offsetTop <= mid) n = +el.dataset.n; else break; }
      if (n !== this.cur) { this.cur = n; this.owner.paged(this, n); }
    }
    go(n, smooth = true) {
      if (!this.m || this.m.kind !== 'pdf') return;
      n = Math.max(1, Math.min(this.m.pages, +n || 1));
      const el = this.sc.querySelector(`.dv-pg[data-n="${n}"]`);
      if (el) { this.sc.scrollTo({ top: el.offsetTop - 18, behavior: smooth ? 'smooth' : 'auto' }); this.paint(el); }
      this.cur = n; this.owner.paged(this, n);
    }
    setZoom(z) { const keep = this.cur; this.zoom = Math.max(0.3, Math.min(4, z)); this.layout(); this.go(keep, false); }
    fit() { const s = this.m.sizes[this.cur - 1] || this.m.sizes[0] || [595, 842]; const w = this.rot % 180 ? s[1] : s[0]; this.setZoom((this.sc.clientWidth - 40) / w); }
    rotate() { this.rot = (this.rot + 90) % 360; const keep = this.cur; this.layout(); this.go(keep, false); }
    async find(q, page = 0, first = false) {
      this.hits = []; this.hi = -1; this.drawHits();
      if (!q || q.length < 2 || !this.m || this.m.kind !== 'pdf') { this.owner.found(this, 0, 0); return; }
      let r = await api(`/view/k/${this.m.key}/search?q=${encodeURIComponent(q)}${page ? '&page=' + page : ''}`).catch(() => ({ hits: [] }));
      if (!r.hits.length && page) r = await api(`/view/k/${this.m.key}/search?q=${encodeURIComponent(q)}`).catch(() => ({ hits: [] }));
      this.hits = r.hits; this.drawHits();
      if (this.hits.length) this.nextHit(first ? 0 : 1); else this.owner.found(this, 0, 0);
    }
    nextHit(d = 1) {
      if (!this.hits.length) return;
      this.hi = (this.hi + d + this.hits.length) % this.hits.length;
      const h = this.hits[this.hi];
      this.drawHits();
      const el = this.sc.querySelector(`.dv-pg[data-n="${h.page}"]`);
      if (el) { this.paint(el); this.sc.scrollTo({ top: el.offsetTop + h.rect[1] * el.offsetHeight - this.sc.clientHeight / 3, behavior: 'smooth' }); }
      this.owner.found(this, this.hi + 1, this.hits.length);
    }
    drawHits() {
      if (!this.sc) return;
      this.sc.querySelectorAll('.hl').forEach(x => x.remove());
      this.hits.forEach((h, i) => {
        const el = this.sc.querySelector(`.dv-pg[data-n="${h.page}"]`); if (!el) return;
        let [x0, y0, x1, y1] = h.rect;
        for (let k = 0; k < this.rot / 90; k++) [x0, y0, x1, y1] = [1 - y1, x0, 1 - y0, x1];
        const d = document.createElement('div'); d.className = 'hl' + (i === this.hi ? ' cur' : '');
        Object.assign(d.style, { left: (x0 * 100) + '%', top: (y0 * 100) + '%', width: ((x1 - x0) * 100) + '%', height: ((y1 - y0) * 100) + '%' });
        el.appendChild(d);
      });
    }
    async sheet(name, offset = 0, q = '') {
      this.sheetName = name; this.sq = q;
      if (!offset) this.host.innerHTML = `<div class="dv-sheet"><div class="dv-state"><div class="dv-spin"></div>Reading ${esc(name)}…</div></div><div class="dv-tabs">${this.m.sheets.map(s => `<button data-s="${esc(s)}" class="${s === name ? 'on' : ''}">${esc(s)}</button>`).join('')}</div>`;
      this.host.querySelectorAll('.dv-tabs button').forEach(b => b.onclick = () => this.sheet(b.dataset.s, 0, this.sq));
      const box = this.host.querySelector('.dv-sheet');
      let d;
      try { d = await api(`/view/k/${this.m.key}/sheet?name=${encodeURIComponent(name)}&offset=${offset}&limit=300&q=${encodeURIComponent(q)}`); }
      catch (e) { box.innerHTML = `<div class="dv-state"><b>This sheet can't be read</b>${esc(e.message)}</div>`; return; }
      const cols = Math.max(1, d.width);
      const L = i => { let s = ''; i++; while (i) { const r = (i - 1) % 26; s = String.fromCharCode(65 + r) + s; i = Math.floor((i - 1) / 26); } return s; };
      const rows = d.rows.map(r => `<tr><td class="rn">${r[0]}</td>${Array.from({ length: cols }, (_, i) => `<td title="${esc(r[i + 1] || '')}">${esc(r[i + 1] || '')}</td>`).join('')}</tr>`).join('');
      if (!offset) box.innerHTML = `<table><thead><tr><th></th>${Array.from({ length: cols }, (_, i) => `<th>${L(i)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table><div class="dv-more"></div>`;
      else box.querySelector('tbody').insertAdjacentHTML('beforeend', rows);
      const more = box.querySelector('.dv-more');
      const shown = offset + d.rows.length;
      more.innerHTML = shown < d.total ? `<button class="dv-b">Show more rows (${shown} of ${d.total})</button>` : `<span class="dv-count">${d.total} rows${q ? ' matching “' + esc(q) + '”' : ''}</span>`;
      const b = more.querySelector('button'); if (b) b.onclick = () => this.sheet(name, shown, q);
      this.owner.found(this, d.total, null, true);
    }
  }

  /* ---------------- the viewer ---------------- */
  class DocViewer {
    constructor(opts, inlineHost) {
      this.o = Object.assign({ mode: 'full' }, opts);
      this.inlineHost = inlineHost; this.panes = []; this.dirty = false;
      this.build();
    }
    build() {
      const o = this.o;
      const root = document.createElement('div');
      root.className = 'dv' + (this.inlineHost ? ' inline' : '');
      root.setAttribute('role', 'dialog'); root.setAttribute('aria-label', o.title || 'Document');
      const versions = (o.versions || []).length > 1 ? `<select class="dv-sel" data-a="ver" title="Version">${o.versions.map((v, i) => `<option value="${i}" ${v.u === o.u ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}</select>` : '';
      root.innerHTML = `<div class="dv-head">
        <div class="dv-title"><b>${esc(o.title || 'Document')}</b><small data-r="sub">${esc(o.sub || '')}</small></div>
        <div class="dv-tools">
          <button class="dv-b" data-a="rail" title="Page thumbnails">${svg('rail')}</button><span class="sep"></span>
          <button class="dv-b" data-a="prev" title="Previous page">${svg('l')}</button>
          <input class="dv-page" data-a="page" value="1" aria-label="Page"><span class="dv-count" data-r="of">/ –</span>
          <button class="dv-b" data-a="next" title="Next page">${svg('r')}</button><span class="sep"></span>
          <button class="dv-b" data-a="zout" title="Zoom out">${svg('zout')}</button><span class="dv-count" data-r="zoom">100%</span>
          <button class="dv-b" data-a="zin" title="Zoom in">${svg('zin')}</button>
          <button class="dv-b" data-a="fit" title="Fit width">${svg('fit')}</button>
          <button class="dv-b" data-a="rot" title="Rotate">${svg('rot')}</button><span class="sep"></span>
          <input class="dv-q" data-a="q" placeholder="Search in document" aria-label="Search in document"><span class="dv-count" data-r="hits"></span>
          ${versions}
          ${(o.compare || (o.versions || []).length > 1) ? `<button class="dv-b" data-a="cmp" title="Compare side by side">${svg('cmp')} Compare</button>` : ''}
          ${o.context ? `<button class="dv-b on" data-a="ctx" title="Details panel">${svg('side')}</button>` : ''}
          ${this.inlineHost ? `<button class="dv-b" data-a="pop" title="Full screen">${svg('full')}</button>` : (o.mode === 'side' ? `<button class="dv-b" data-a="full" title="Full screen">${svg('full')}</button>` : '')}
          <button class="dv-b" data-a="dl" title="Download the original" hidden>${svg('dl')} Download</button>
          ${this.inlineHost ? '' : `<button class="dv-b" data-a="close" title="Close (Esc)">${svg('x')}</button>`}
        </div></div>
        <div class="dv-body"><div class="dv-rail" hidden></div><div class="dv-panes"></div>${o.context ? '<aside class="dv-side"><div class="dv-state"><div class="dv-spin"></div></div></aside>' : ''}</div>`;
      this.root = root;
      this.$ = s => root.querySelector(s);
      if (this.inlineHost) { this.inlineHost.innerHTML = ''; this.inlineHost.appendChild(root); }
      else {
        this.ov = document.createElement('div');
        this.ov.className = 'dv-overlay ' + (o.mode === 'side' ? 'side' : 'full');
        this.ov.appendChild(root);
        this.ov.addEventListener('mousedown', e => { if (e.target === this.ov) this.close(); });
        this.prevFocus = document.activeElement; this.prevOverflow = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        document.body.appendChild(this.ov);
        this.keys = e => { if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); this.close(); } else if ((e.key === 'PageDown' || (e.key === 'ArrowRight' && e.target.tagName !== 'INPUT')) && this.panes[0]) this.panes[0].go(this.panes[0].cur + 1); else if ((e.key === 'PageUp' || (e.key === 'ArrowLeft' && e.target.tagName !== 'INPUT')) && this.panes[0]) this.panes[0].go(this.panes[0].cur - 1); };
        document.addEventListener('keydown', this.keys);
        try { history.pushState({ dv: 1 }, ''); this.pop = () => this.close(true); window.addEventListener('popstate', this.pop); } catch (e) { /* sandboxed */ }
      }
      root.addEventListener('click', e => { const b = e.target.closest('[data-a]'); if (b && b.tagName === 'BUTTON') this.act(b.dataset.a, b); });
      this.$('[data-a="page"]').addEventListener('change', e => this.panes.forEach(p => p.go(e.target.value)));
      this.$('[data-a="q"]').addEventListener('keydown', e => {
        if (e.key !== 'Enter') return;
        const q = e.target.value.trim(), p = this.panes[0];
        if (p.m && p.m.kind === 'sheet') return p.sheet(p.sheetName, 0, q);
        if (q === p.lastQ && p.hits.length) p.nextHit(e.shiftKey ? -1 : 1); else { p.lastQ = q; p.find(q); }
      });
      const ver = this.$('[data-a="ver"]'); if (ver) ver.onchange = () => { const v = this.o.versions[+ver.value]; this.swap(v.u, v.page); };
      this.addPane(o);
      if (o.context) this.loadContext();
    }
    addPane(opts, label) {
      const host = document.createElement('div'); host.className = 'dv-pane';
      if (label) host.innerHTML = `<div class="dv-plabel">${esc(label)}</div>`;
      const box = document.createElement('div'); box.style.cssText = 'flex:1;display:flex;flex-direction:column;min-height:0';
      host.appendChild(box); this.$('.dv-panes').appendChild(host);
      const s = new Surface(box, opts, this); s.wrap = host; this.panes.push(s); s.load(); return s;
    }
    swap(u, page) { const p = this.panes[0]; p.o = Object.assign({}, p.o, { u, hl: '', page: page || 1 }); p.zoom = 0; p.load(); }
    meta(s, m) {
      if (s !== this.panes[0]) return;
      const sub = this.$('[data-r="sub"]');
      if (!m) return;
      sub.textContent = [this.o.sub, m.filename, m.kind === 'pdf' ? `${m.pages} page${m.pages === 1 ? '' : 's'}` : `${(m.sheets || []).length} sheet(s)`, fmtBytes(m.bytes), m.source_kind === 'docx' ? 'Word document (preview)' : ''].filter(Boolean).join(' · ');
      this.$('[data-r="of"]').textContent = m.kind === 'pdf' ? '/ ' + m.pages : '';
      const dl = this.$('[data-a="dl"]'); dl.hidden = !m.can_download || this.o.download === false;
      ['prev', 'next', 'page', 'zin', 'zout', 'fit', 'rot', 'rail'].forEach(a => { const el = this.$(`[data-a="${a}"]`); if (el) el.style.display = m.kind === 'pdf' ? '' : 'none'; });
      this.$('[data-r="zoom"]').style.display = m.kind === 'pdf' ? '' : 'none';
      if (m.sensitive) sub.insertAdjacentHTML('beforeend', ' <span class="dv-badge">Protected execution asset · view only</span>');
      if (m.kind === 'pdf' && m.pages > 1 && !this.inlineHost) { this.rail(true); }
      setTimeout(() => this.zoomLabel(), 50);
    }
    zoomLabel() { const p = this.panes[0]; if (p && p.zoom) this.$('[data-r="zoom"]').textContent = Math.round(p.zoom * 100) + '%'; }
    paged(s, n) {
      if (s !== this.panes[0]) return;
      this.$('[data-a="page"]').value = n;
      const rail = this.$('.dv-rail');
      if (!rail.hidden) { rail.querySelectorAll('button').forEach(b => b.classList.toggle('on', +b.dataset.n === n)); const on = rail.querySelector('button.on'); if (on && (on.offsetTop < rail.scrollTop || on.offsetTop > rail.scrollTop + rail.clientHeight - 80)) rail.scrollTop = on.offsetTop - 60; }
    }
    found(s, i, n, sheet) {
      if (s !== this.panes[0]) return;
      this.$('[data-r="hits"]').textContent = sheet ? '' : (n ? `${i} of ${n}` : (s.lastQ ? 'No matches' : ''));
    }
    rail(show) {
      const rail = this.$('.dv-rail'), p = this.panes[0];
      rail.hidden = !show; this.$('[data-a="rail"]').classList.toggle('on', show);
      if (!show || rail.dataset.k === p.m.key) return;
      rail.dataset.k = p.m.key;
      const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { const im = e.target.querySelector('img'); if (!im.src) im.src = `/view/k/${p.m.key}/page/${e.target.dataset.n}.png?z=0.25&r=0`; } }), { root: rail, rootMargin: '400px 0px' });
      rail.innerHTML = Array.from({ length: p.m.pages }, (_, i) => `<button data-n="${i + 1}" title="Page ${i + 1}"><img alt="" loading="lazy"><span>${i + 1}</span></button>`).join('');
      rail.querySelectorAll('button').forEach(b => { io.observe(b); b.onclick = () => this.panes.forEach(x => x.go(+b.dataset.n)); });
    }
    act(a, b) {
      const p = this.panes[0];
      if (a === 'close') return this.close();
      if (a === 'prev') return this.panes.forEach(x => x.go(x.cur - 1));
      if (a === 'next') return this.panes.forEach(x => x.go(x.cur + 1));
      if (a === 'zin') { this.panes.forEach(x => x.m && x.setZoom(x.zoom * 1.2)); return this.zoomLabel(); }
      if (a === 'zout') { this.panes.forEach(x => x.m && x.setZoom(x.zoom / 1.2)); return this.zoomLabel(); }
      if (a === 'fit') { this.panes.forEach(x => x.m && x.fit()); return this.zoomLabel(); }
      if (a === 'rot') return this.panes.forEach(x => x.m && x.rotate());
      if (a === 'rail') return this.rail(this.$('.dv-rail').hidden);
      if (a === 'dl') { const l = document.createElement('a'); l.href = p.o.u; l.download = (p.m && p.m.filename) || ''; document.body.appendChild(l); l.click(); l.remove(); return; }
      if (a === 'ctx') { const s = this.$('.dv-side'); s.hidden = !s.hidden; b.classList.toggle('on', !s.hidden); return; }
      if (a === 'full') { this.ov.classList.remove('side'); this.ov.classList.add('full'); b.remove(); return; }
      if (a === 'pop') { Viewer.open(Object.assign({}, this.o, { page: p.cur, mode: 'full' })); return; }
      if (a === 'cmp') {
        if (this.panes.length > 1) { const x = this.panes.pop(); x.wrap.remove(); b.classList.remove('on'); if (this.panes[0].label) this.panes[0].wrap.querySelector('.dv-plabel')?.remove(); return; }
        let other = this.o.compare;
        if (!other && this.o.versions) { const cur = this.panes[0].o.u; const v = this.o.versions.find(v => v.u !== cur); other = v && { u: v.u, label: v.label }; }
        if (!other) return;
        const first = this.panes[0];
        if (!first.wrap.querySelector('.dv-plabel')) first.wrap.insertAdjacentHTML('afterbegin', `<div class="dv-plabel">${esc(this.o.label || (this.o.versions || []).find(v => v.u === first.o.u)?.label || 'This document')}</div>`);
        this.addPane({ u: other.u, page: other.page || first.cur, title: other.label }, other.label || 'Compared with');
        b.classList.add('on');
        setTimeout(() => this.panes.forEach(x => x.m && x.m.kind === 'pdf' && x.fit()), 400);
      }
    }
    async loadContext() {
      const side = this.$('.dv-side');
      try {
        const r = await fetch(this.o.context, { credentials: 'same-origin' });
        side.innerHTML = r.ok ? await r.text() : '<p class="muted">Details are not available.</p>';
      } catch (e) { side.innerHTML = '<p class="muted">Details are not available.</p>'; }
      side.querySelectorAll('form[data-ajax]').forEach(f => f.addEventListener('submit', async e => {
        e.preventDefault();
        const btn = f.querySelector('button[type=submit],button:not([type])'); if (btn) btn.disabled = true;
        let msg = f.querySelector('.dv-msg'); if (!msg) { msg = document.createElement('div'); msg.className = 'dv-msg'; f.appendChild(msg); }
        try {
          const r = await fetch(f.action, { method: 'POST', body: new FormData(f), credentials: 'same-origin', headers: { 'X-Requested-With': 'viewer' } });
          let j = {}; try { j = await r.json(); } catch (x) { /* redirect or html */ }
          if (!r.ok) throw new Error(j.detail || 'Could not save');
          msg.className = 'dv-msg'; msg.textContent = j.msg || 'Saved. Affected outputs are marked for regeneration.';
          this.dirty = true;
          if (f.dataset.reload !== undefined) setTimeout(() => this.loadContext(), 600);
          if (j.replaced_url) this.swap(j.replaced_url);
        } catch (err) { msg.className = 'dv-msg bad'; msg.textContent = err.message; }
        if (btn) btn.disabled = false;
      }));
      side.querySelectorAll('[data-goto]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); const [pg, hl] = [a.dataset.goto, a.dataset.hl]; if (hl) this.panes[0].find(hl, +pg, true); else this.panes[0].go(+pg); }));
    }
    close(fromPop) {
      if (this.closed) return; this.closed = true;
      this.panes.forEach(p => p.io && p.io.disconnect());
      if (this.ov) {
        this.ov.remove(); document.body.style.overflow = this.prevOverflow || '';
        document.removeEventListener('keydown', this.keys);
        if (this.pop) window.removeEventListener('popstate', this.pop);
        if (!fromPop) { try { if (history.state && history.state.dv) history.back(); } catch (e) { /* ignore */ } }
        if (this.prevFocus && this.prevFocus.focus) try { this.prevFocus.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }
      Viewer.current = null;
      if (this.dirty) { if (typeof this.o.onSaved === 'function') this.o.onSaved(); else location.reload(); }
    }
  }

  function fromLink(a) {
    const d = a.dataset;
    let versions = null; try { versions = d.versions ? JSON.parse(d.versions) : null; } catch (e) { /* ignore */ }
    return {
      u: (a.getAttribute('href') || '').split('#')[0], title: d.title || a.textContent.trim().slice(0, 120) || 'Document', sub: d.sub || '', page: +d.page || +(((a.getAttribute('href') || '').match(/#page=(\d+)/) || [])[1]) || 1,
      hl: d.hl || '', versions, compare: d.compare ? { u: d.compare, label: d.compareLabel || 'Compared with', page: +d.comparePage || 0 } : null,
      context: d.context || '', mode: d.mode || (d.context ? 'full' : 'full'), label: d.label || ''
    };
  }

  const Viewer = {
    open(opts) { if (Viewer.current) Viewer.current.close(true); Viewer.current = new DocViewer(opts); return Viewer.current; },
    inline(el, opts) { return new DocViewer(Object.assign({ mode: 'inline' }, opts), el); },
    isDoc(href) { if (!href || !href.startsWith('/') || href.startsWith('//') || NOT_DOC.test(href)) return false; return DOC_RX.test(href.split('#')[0]); },
  };
  window.Viewer = Viewer;

  document.addEventListener('click', e => {
    if (e.defaultPrevented || e.button !== 0) return;
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a || a.hasAttribute('download') || a.dataset.noview !== undefined) return;
    const href = a.getAttribute('href');
    if (a.dataset.view === undefined && !Viewer.isDoc(href)) return;
    e.preventDefault();
    Viewer.open(fromLink(a));
  });
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-viewer-inline]').forEach(el => Viewer.inline(el, { u: el.dataset.viewerInline, page: +el.dataset.page || 1, title: el.dataset.title || '', hl: el.dataset.hl || '', context: el.dataset.context || '' }));
  });
})();
