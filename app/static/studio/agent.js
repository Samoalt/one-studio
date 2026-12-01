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
  function done(op) {
    let bar = document.getElementById('agent-done');
    if (!bar) {
      bar = document.createElement('div'); bar.id = 'agent-done';
      bar.setAttribute('role', 'status');
      bar.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);top:12px;z-index:70;background:#ecfdf3;border:1px solid #12b76a;border-radius:12px;padding:10px 14px;box-shadow:0 6px 20px rgba(0,0,0,.1)';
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
      if (panel && d.panel !== undefined) panel.innerHTML = d.panel;   // swapped in place: the old content stays until the new is ready
      if (dock && d.dock !== undefined) dock.innerHTML = d.dock;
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
  bindRetry(); tick(); setInterval(tick, 1000);
  schedule(root.dataset.active === '1' ? 3000 : 20000);
})();
