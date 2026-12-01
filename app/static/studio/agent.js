/* D1: the agent panel and dock update in place from /api/activity (no page reloads, never a blank workspace).
   Times shown are counted from the backend's own timestamps; nothing here invents progress. When an operation of
   this page finishes, a completion bar offers the direct review link. */
(function () {
  'use strict';
  const root = document.getElementById('agent-root');
  if (!root) return;
  const job = root.dataset.job || '';
  let known = {};
  document.querySelectorAll('[data-op]').forEach(e => { known[e.dataset.op] = e.dataset.state; });

  function fmt(sec) {
    sec = Math.max(0, Math.floor(sec));
    if (sec < 60) return sec + ' s';
    const m = Math.floor(sec / 60), s = sec % 60;
    if (m < 60) return m + ' min ' + (s < 10 ? '0' : '') + s + ' s';
    const h = Math.floor(m / 60);
    return h + ' h ' + (m % 60) + ' min';
  }
  let skew = 0; // server clock minus browser clock, so elapsed times are the backend's
  function tick() {
    const now = Date.now() + skew;
    document.querySelectorAll('[data-since]').forEach(e => { e.textContent = fmt((now - Date.parse(e.dataset.since)) / 1000); });
    document.querySelectorAll('[data-ago]').forEach(e => { if (e.dataset.ago) e.textContent = fmt((now - Date.parse(e.dataset.ago)) / 1000); });
    document.querySelectorAll('[data-span]').forEach(e => { const [a, b] = e.dataset.span.split('|'); e.textContent = fmt((Date.parse(b) - Date.parse(a)) / 1000); });
  }
  // UX05: the customer's open / collapsed choice is remembered across pages. A collapsed panel opens again by itself
  // only when something new starts or a new problem appears (stalled / failed are never hidden behind an old choice).
  const applyPrefs = window.__agentPrefs || function () {};
  // swap new content in place without moving what the customer is reading: keep open/closed states, and when the panel
  // above the reader changes height, scroll by the difference
  function swap(el, html) {
    const top = el.getBoundingClientRect().top, before = el.offsetHeight;
    const states = {}; el.querySelectorAll('details[data-pref]').forEach(d => { states[d.dataset.pref] = d.open; });
    el.innerHTML = html;
    applyPrefs(el);
    const after = el.offsetHeight;
    if (top < 0 && after !== before && el.id !== 'agent-dock') window.scrollBy(0, after - before);
  }

  function done(op) {
    let bar = document.getElementById('agent-done');
    if (!bar) {
      bar = document.createElement('div'); bar.id = 'agent-done';
      bar.setAttribute('role', 'status');
      bar.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);top:12px;z-index:70;background:var(--pass-bg,#ecfdf3);color:var(--pass-fg,#1F6B3D);border:1px solid var(--pass-mark,#12b76a);border-radius:12px;padding:10px 14px;box-shadow:var(--shadow-pop,0 6px 20px rgba(0,0,0,.1))';
      document.body.appendChild(bar);
    }
    bar.innerHTML = '<b>Finished:</b> ' + op.title + ' &nbsp; <a class="btn sm" href="' + op.link + '">' + op.review + ' →</a>';
  }
  let timer = null, busy = false;
  async function poll() {
    if (busy) return; busy = true;
    try {
      const r = await fetch('/api/activity' + (job ? ('?job=' + encodeURIComponent(job)) : ''), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } });
      if (!r.ok) return;
      const d = await r.json();
      skew = Date.parse(d.server_now) - Date.now();
      const panel = document.getElementById('agent-panel'), dock = document.getElementById('agent-dock');
      if (panel && d.panel !== undefined && panel.innerHTML !== d.panel) swap(panel, d.panel);   // in place: old content stays until the new is ready
      if (dock && d.dock !== undefined && dock.innerHTML !== d.dock) swap(dock, d.dock);
      (d.ops || []).forEach(op => {
        const was = known[op.id];
        if (was && was !== 'completed' && op.state === 'completed' && (!job || String(op.job_id) === job)) done(op);
        known[op.id] = op.state;
      });
      bindRetry();
      tick();
      schedule(d.summary && d.summary.active ? 4000 : 20000);
    } catch (e) { schedule(15000); } finally { busy = false; }
  }
  function schedule(ms) { clearTimeout(timer); timer = setTimeout(poll, ms); }
  function bindRetry() {
    document.querySelectorAll('form[data-retry]').forEach(f => {
      if (f._bound) return; f._bound = true;
      f.addEventListener('submit', async ev => {
        ev.preventDefault();
        const b = f.querySelector('button'); b.disabled = true; b.textContent = 'Queued…';   // one click, one request
        await fetch(f.action, { method: 'POST', credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } });
        poll();
      });
    });
  }
  // a button that starts processing is disabled once pressed: a second click never queues a duplicate
  document.addEventListener('submit', ev => {
    const f = ev.target;
    if (!f.matches || !f.matches('form[method="post" i]') || f.hasAttribute('data-retry')) return;
    const b = f.querySelector('button:not([type="button"])');
    if (b && /price|compile|assemble|generate|draft|refresh|propose|start|run/i.test(b.textContent)) {
      setTimeout(() => { b.disabled = true; b.dataset.label = b.textContent; b.textContent = 'Starting…'; }, 0);
    }
  }, true);
  applyPrefs(document); bindRetry(); tick(); setInterval(tick, 1000);
  schedule(root.dataset.active === '1' ? 3000 : 20000);
})();
