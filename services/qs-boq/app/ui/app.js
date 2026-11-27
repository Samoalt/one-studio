/* QS workbook: a spreadsheet over the QS BoQ service. Vanilla JS, no build step. */
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const fmt = (n, d = 2) => n == null || n === '' || isNaN(n) ? '' : Number(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  const short = (n) => n == null ? '—' : Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : fmt(n, 0);
  const S = { job: null, data: null, filter: 'all', bill: 'all', q: '', sel: null, edits: {}, cfg: null, poll: null, lastQ: -1, lastM: -1 };

  // ------------------------------------------------------------------ api
  async function api(path, opt = {}) {
    const r = await fetch(path, opt);
    const t = await r.text();
    let j; try { j = t ? JSON.parse(t) : {}; } catch { j = { detail: t }; }
    if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail || j));
    return j;
  }
  const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  function form(path, obj) { const f = new FormData(); Object.entries(obj).forEach(([k, v]) => f.append(k, v)); return api(path, { method: 'POST', body: f }); }

  function toast(msg, err) { const t = $('#toast'); t.textContent = msg; t.className = 'toast' + (err ? ' err' : ''); t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), err ? 7000 : 3500); }
  async function busy(msg, fn) { $('#busyMsg').textContent = msg; $('#busy').hidden = false; try { return await fn(); } catch (e) { toast(e.message, true); } finally { $('#busy').hidden = true; } }

  // ------------------------------------------------------------------ boot
  async function boot() {
    S.cfg = await api('/v1/config').catch(() => null);
    const k = $('#keyState');
    if (S.cfg) {
      k.textContent = S.cfg.qs_agent.key_set ? `OpenAI key set · ${S.cfg.qs_agent.model}` : 'No OpenAI key: agents off';
      k.className = 'keystate ' + (S.cfg.qs_agent.key_set ? 'ok' : 'no');
      const mp = S.cfg.market_agent.policy || {};
      $('#mkUp').value = mp.supply_only_uplift_pct == null ? 0 : mp.supply_only_uplift_pct;
      if (S.cfg.rate_libraries.length) {
        $('#libIdWrap').hidden = false;
        $('#libIdWrap select').innerHTML = '<option value="">—</option>' + S.cfg.rate_libraries.map((l) => `<option>${esc(l)}</option>`).join('');
      }
    }
    await loadJobs();
    const h = new URLSearchParams(location.hash.slice(1)).get('job');
    const first = h || ($('#jobPick').options[1] && $('#jobPick').options[1].value);
    if (first) open(first); else showEmpty();
  }

  async function loadJobs() {
    const { jobs } = await api('/v1/jobs');
    $('#jobPick').innerHTML = '<option value="">Open a priced BoQ…</option>' + jobs.map((j) =>
      `<option value="${j.id}">${esc(j.tender)} · KES ${short(j.total)} · ${esc((j.created || '').replace('T', ' ').slice(0, 16))}</option>`).join('');
    if (S.job) $('#jobPick').value = S.job;
  }

  function showEmpty() { $('#empty').hidden = false; $('#work').hidden = true; }

  async function open(id, keepSel) {
    if (Object.keys(S.edits).length && id !== S.job && !confirm('You have unsaved rates. Discard them?')) return;
    S.edits = {};
    const d = await api(`/v1/boq/${id}/sheet`).catch((e) => { toast(e.message, true); return null; });
    if (!d) return showEmpty();
    S.job = id; S.data = d;
    location.hash = 'job=' + id;
    if (!keepSel || !d.rows.find((r) => r.id === S.sel)) S.sel = (d.rows.find((r) => r.flag === 'agent') || d.rows.find((r) => r.kind === 'measured') || d.rows[0] || {}).id;
    $('#empty').hidden = true; $('#work').hidden = false;
    await loadJobs();
    render();
    watch();
  }

  // ------------------------------------------------------------------ render
  const FILTERS = [['all', 'All lines'], ['agent', 'Agent proposals'], ['market', 'Market prices'], ['needs_rate', 'Needs rate'], ['closest', 'Closest'], ['question', 'Questions'], ['user', 'My rates']];
  function match(r) {
    if (S.bill !== 'all' && r.bill !== S.bill) return false;
    if (S.q) { const q = S.q.toLowerCase(); if (!(r.desc + ' ' + r.leadin + ' ' + r.id + ' ' + r.ref).toLowerCase().includes(q)) return false; }
    switch (S.filter) {
      case 'agent': return r.status === 'agent' || (r.agent && r.agent_state === 'open');
      case 'market': return !!r.market_detail || r.status === 'market' || r.flag === 'sourcing';
      case 'needs_rate': return r.kind === 'measured' && (r.rate == null || r.status === 'none');
      case 'closest': return r.status === 'closest';
      case 'question': return !!r.question;
      case 'user': return r.status === 'user' || S.edits[r.id] !== undefined;
      default: return true;
    }
  }
  function count(f) { const keep = S.filter; S.filter = f; const n = S.data.rows.filter(match).length; S.filter = keep; return n; }

  function render() {
    const d = S.data, s = d.summary;
    $('#crumb').textContent = `${d.library}${d.region ? ' · ' + d.region : ''} · job ${d.id.slice(0, 8)} · rates ${d.vat_inclusive ? 'incl.' : 'excl.'} VAT`;
    $('#tTitle').textContent = d.tender.replace(/\.pdf$/i, '');
    $('#stats').innerHTML = [
      ['Tender sum (KES)', short(s.total), s.agent_value ? `incl. ${short(s.agent_value)} agent, ${short(s.market_value)} market` : 'from the priced lines', ''],
      ['Priced on firm rates', fmt(s.firm_value_pct, 1) + '%', 'rate book, learned and QS rates', ''],
      ['Agent proposals to confirm', s.open_proposals, s.questions + ' questions for you', 'ab'],
      ['Market lines', s.routed, 'routed by the QS agent', 'mk'],
      ['Lines without a rate', s.unpriced, fmt(s.lines_priced_pct, 1) + '% of lines priced', 'rv'],
    ].map(([l, v, n, c]) => `<div class="stat ${c}"><div class="l">${l}</div><div class="v">${esc(v)}</div><div class="n">${esc(n)}</div></div>`).join('');
    $('#filters').innerHTML = FILTERS.map(([id, l]) => `<button class="seg" data-f="${id}" aria-pressed="${S.filter === id}">${l}<span class="c">${count(id)}</span></button>`).join('');
    $('#billtabs').innerHTML = `<button data-b="all" aria-current="${S.bill === 'all'}">All bills</button>` + d.bills.map((b) =>
      `<button data-b="${esc(b.name)}" aria-current="${S.bill === b.name}">${esc(b.name || 'General')}${b.open ? `<span class="o">${b.open}</span>` : ''}</button>`).join('');
    $('#xlsx').href = `/v1/boq/${d.id}/files/priced_boq.xlsx`;
    $('#pdf').href = `/v1/boq/${d.id}/files/tender_priced.pdf`;
    $('#pdf').title = d.pdfs_ready ? '' : 'Rendered on first download (takes a little while on a large tender)';
    renderRows();
    renderPanel();
    renderRuns();
    saveState();
  }

  function rateCell(r) {
    const e = S.edits[r.id];
    const v = e !== undefined ? (e === null ? '' : fmt(e)) : (r.display_rate || (r.rate == null ? '' : fmt(r.rate)));
    const cls = ['rate', e !== undefined ? 'edited' : r.rate == null && r.kind === 'measured' ? 'empty' : r.status === 'agent' ? 'agent' : r.status === 'market' ? 'market' : r.status === 'user' ? 'user' : ''].join(' ');
    const ro = r.kind === 'fixed' || r.kind === 'percent' || r.kind === 'prelim' ? 'readonly tabindex="-1"' : '';
    return `<td class="${cls}"><input data-id="${r.id}" value="${esc(v)}" ${ro} placeholder="${r.kind === 'measured' ? 'enter rate' : ''}" inputmode="decimal" aria-label="Our rate ${esc(r.id)}"></td>`;
  }
  function chip(r) {
    if (S.edits[r.id] !== undefined) return '<span class="chip rev">Edited · unsaved</span>';
    const m = { agent: ['ab', 'Agent · ' + (r.agent && r.agent.confidence != null ? r.agent.confidence : '')], market: ['mk', 'Market price'], user: ['user', 'QS rate'],
      none: ['fail', 'Needs rate'], closest: ['rev', 'Closest match'], policy: ['rev', 'Policy'], fixed: ['', 'Printed sum'], included: ['', 'Included'] }[r.status];
    if (r.flag === 'question') return '<span class="chip rev">Question for you</span>';
    if (r.flag === 'sourcing') return '<span class="chip mk">' + (r.market_detail ? 'Prices found' : 'To market') + '</span>';
    if (r.agent_state === 'open' && r.status !== 'agent') return '<span class="chip ab">Proposal ready</span>';
    return m ? `<span class="chip ${m[0]}">${esc(m[1])}</span>` : `<span class="chip pass">${esc(r.source)}</span>`;
  }
  function renderRows() {
    const vis = S.data.rows.filter(match);
    let html = '', bill = null, n = 0, sum = 0;
    for (const r of vis) {
      if (S.bill === 'all' && r.bill !== bill) { bill = r.bill; html += `<tr class="grp"><td class="rn"></td><td colspan="9">${esc(bill || 'General')}</td></tr>`; }
      n += 1;
      const e = S.edits[r.id];
      const amt = e !== undefined ? (e == null ? null : e * (r.qty || 0)) : r.amount;
      sum += amt || 0;
      const bk = r.book ? `${r.book.ref ? `<small>${esc(r.book.ref.length > 14 ? r.book.ref.slice(0, 13) + '…' : r.book.ref)}</small>` : ''}${fmt(r.book.rate)}` : '';
      html += `<tr data-id="${r.id}" class="${r.id === S.sel ? 'sel' : ''} ${r.kind !== 'measured' ? 'nonm' : ''}">
        <td class="rn">${n}</td><td class="mono">${esc(r.ref)}</td>
        <td class="d" title="${esc(r.full || r.desc)}">${r.leadin ? `<span class="lead">${esc(r.leadin.split(' | ').pop().slice(0, 40))} › </span>` : ''}${esc(r.desc)}</td>
        <td class="mono">${esc(r.unit)}</td><td class="num">${r.qty == null ? '' : fmt(r.qty, r.qty % 1 ? 2 : 0)}</td>
        <td class="num bk">${bk}</td><td class="num mk">${r.market == null ? '' : fmt(r.market)}</td>
        ${rateCell(r)}<td class="num">${amt == null ? '—' : fmt(amt)}</td><td>${chip(r)}</td></tr>`;
    }
    $('#rows').innerHTML = html || '<tr><td></td><td colspan="9" class="dim" style="padding:16px">No lines match.</td></tr>';
    $('#footLabel').textContent = `${n} lines shown${S.bill !== 'all' ? ' · ' + (S.bill || 'General') : ''}`;
    $('#footSum').textContent = fmt(sum);
    const ne = Object.keys(S.edits).length;
    $('#save').disabled = !ne || running();
    $('#save').textContent = ne ? `Save ${ne} change${ne > 1 ? 's' : ''}` : 'Save changes';
    fxbar();
  }
  function fxbar() {
    const r = S.data.rows.find((x) => x.id === S.sel);
    const vis = S.data.rows.filter(match);
    const i = vis.findIndex((x) => x.id === S.sel);
    $('#fxRef').textContent = i >= 0 ? 'H' + (i + 1) : '—';
    if (!r) { $('#fxVal').textContent = ''; return; }
    let f = '';
    if (r.components && r.components.length && r.components.some((c) => c.code)) f = r.components.filter((c) => c.code).map((c) => `${c.qty == null ? '' : fmt(c.qty, 3).replace(/\.?0+$/, '') + ' × '}${c.code}`).join(' + ') + ' = ' + fmt(r.rate);
    else f = (r.basis || []).join(' · ');
    $('#fxVal').textContent = f;
    $('#fxVal').title = f;
  }

  // ------------------------------------------------------------------ panel
  function renderPanel() {
    const r = S.data.rows.find((x) => x.id === S.sel);
    const P = $('#panel');
    if (!r) { P.innerHTML = '<p class="dim">Select a line.</p>'; return; }
    const a = r.agent, mk = r.market_detail;
    let h = `<div><div class="mono small dim">${esc(r.id)} · ${esc(r.bill || 'General')} · item ${esc(r.ref)} · p${r.page} · ${r.qty == null ? '' : fmt(r.qty, r.qty % 1 ? 2 : 0)} ${esc(r.unit)}</div>
      <h2>${esc(r.desc)}</h2></div><div>${chip(r)}</div>`;
    if (r.full && r.full !== r.desc) h += `<p class="small">${esc(r.full.slice(0, 420))}</p>`;
    h += `<div class="kv"><div><div class="l">Rate book</div><div class="v">${r.book ? fmt(r.book.rate) : '—'}</div></div>
      <div class="mk"><div class="l">Market</div><div class="v">${r.market == null ? '—' : fmt(r.market)}</div></div>
      <div class="ab"><div class="l">Our rate</div><div class="v">${r.rate == null ? '—' : esc(r.display_rate || fmt(r.rate))}</div></div></div>`;
    if (r.basis.length) h += `<div><h3>How our rate is set</h3><ul class="basis">${r.basis.slice(0, 6).map((b) => `<li>${esc(b)}</li>`).join('')}</ul></div>`;

    if (a) {
      const comps = (a.components || []).map((c) => `<div class="br"><span>${esc(c.code)} ${esc((c.description || '').slice(0, 60))}</span><span>${fmt(c.qty, 3).replace(/\.?0+$/, '')} × ${fmt(c.rate)}</span></div>`).join('');
      const al = (a.allowances || []).map((x) => `<div class="br"><span>Allowance: ${esc(x.name)}</span><span>+${x.pct}%</span></div>`).join('');
      h += `<div class="box"><div class="bh"><span>QS agent · ${esc((a.method || '').replace('_', ' '))}</span><span>confidence ${a.confidence}</span></div>${comps}${al}
        <div class="br" style="font-weight:600"><span>Rate per ${esc(r.unit)}</span><span>${fmt(a.rate)}</span></div></div>
        <p>${esc(a.rationale)}</p>`;
      if ((a.warnings || []).length) h += `<p class="small" style="color:var(--rev)">${a.warnings.map(esc).join(' · ')}</p>`;
      if (r.agent_state === 'open') {
        h += `<div class="opts">${r.status === 'agent' ? '<button class="btn ok" data-act="accept">Accept rate</button>' : '<button class="btn secondary" data-act="apply1">Put in sheet</button>'}
          <button class="btn secondary" data-act="reject">Reject</button></div>`;
      } else h += `<div class="small dim">Proposal ${esc(r.agent_state)}.</div>`;
    }

    if (r.question) {
      h += `<div class="box"><div class="bh"><span>The agent asks</span></div><div style="padding:10px;display:flex;flex-direction:column;gap:8px">
        <p>${esc(r.question.question)}</p><div class="opts">${(r.question.options || []).map((o, i) => `<button class="btn sm secondary" data-ans="${i}">${esc(o)}</button>`).join('')}</div>
        <div class="opts"><input id="ansFree" type="text" placeholder="Or type your answer" style="flex:1"><button class="btn sm" data-act="ansFree">Answer</button></div></div></div>`;
    }
    if (r.answer) h += `<div class="box"><div class="bh"><span>You answered</span></div><div style="padding:10px"><p><b>${esc(r.answer.answer)}</b> — ${esc(r.answer.question.slice(0, 160))}</p>
      <div style="margin-top:8px"><button class="btn sm secondary" data-act="rerun1">Re-run QS agent on this line</button></div></div></div>`;

    if (mk || r.flag === 'sourcing' || r.status === 'market') {
      h += `<div><h3>Market prices${mk && mk.searched_at ? ' · searched ' + esc(mk.searched_at.replace('T', ' ').slice(0, 16)) : ''}</h3>`;
      if (r.routed && r.routed.reason) h += `<p class="small" style="margin-bottom:8px">Routed: ${esc(r.routed.reason)}</p>`;
      if (mk && mk.state === 'error') h += `<p class="small" style="color:var(--fail)">Search failed: ${esc(mk.error)}</p>`;
      if (mk && mk.candidates && mk.candidates.length) {
        if (mk.suggested) h += `<div class="br box" style="padding:8px 10px;display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><span class="small">Median of ${mk.suggested.n} usable · range ${fmt(mk.suggested.low)}–${fmt(mk.suggested.high)}</span><button class="btn sm secondary" data-act="rerun1">Build QS rate</button></div>`;
        h += mk.candidates.map((c, i) => `<div class="cand ${mk.chosen === i ? 'on' : ''}">
          <div class="t"><span>${esc(c.supplier)}</span><span>${esc(c.currency)} ${fmt(c.price)}</span></div>
          <div class="small">${esc(c.product)}</div>
          <div class="m"><span>${esc(c.sold_as || '')}</span><span>VAT ${esc(c.vat)}</span><span>${esc((c.price_basis || '').replace('_', ' '))}</span><span>${c.as_of ? esc(c.as_of) : 'no date on page'}</span><span>spec: ${esc(c.spec_match)}</span>${c.page_check === true ? '<span style="color:var(--pass)">price seen on page</span>' : ''}</div>
          ${c.differences ? `<div class="small dim">${esc(c.differences)}</div>` : ''}
          ${(c.warnings || []).length ? `<div class="w">${c.warnings.map(esc).join(' · ')}</div>` : ''}
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><a class="small" href="${esc(c.url)}" target="_blank" rel="noopener">${esc((c.url_title || c.url).slice(0, 60))}</a>
          ${c.unit_price != null ? `<button class="btn sm ${mk.chosen === i ? 'ok' : 'secondary'}" data-act="rerun1">Review offers with QS</button>` : ''}</div></div>`).join('');
        if ((mk.dropped || []).length) h += `<p class="small dim" style="margin-top:6px">${mk.dropped.length} result(s) dropped: link not among the pages the search returned, or no price.</p>`;
      } else if (mk && mk.state === 'nothing_found') h += `<p class="small">Nothing usable found. ${esc(mk.notes || '')}</p>`;
      else if (!mk) h += '<p class="small">Not searched yet.</p>';
      h += `<div class="opts" style="margin-top:8px"><button class="btn sm secondary" data-act="mk1">${mk ? 'Search again' : 'Search market for this line'}</button>
        <input id="ownQ" type="text" placeholder="My quote, KES/${esc(r.unit)}" style="width:150px"><button class="btn sm" data-act="ownQ">Use quote</button></div></div>`;
    } else if (r.kind === 'measured') {
      h += `<div class="opts"><button class="btn sm secondary" data-act="mk1">Search market price for this line</button></div>`;
    }

    const alts = (r.alternatives || []).filter((x) => x.code && x.rate != null);
    if (alts.length && r.kind === 'measured') {
      h += `<div><h3>Rate-book candidates</h3>${alts.map((x) => `<div class="br box" style="display:flex;justify-content:space-between;gap:8px;padding:8px 10px;margin-bottom:6px;align-items:center">
        <span class="small">${esc(x.code)} ${esc(x.description.slice(0, 70))}${x.converted ? ' · ' + esc(x.converted) : ''} <span class="dim mono">${x.score}</span></span>
        <button class="btn sm secondary" data-code="${esc(x.code)}">${fmt(x.rate)}</button></div>`).join('')}</div>`;
    }
    if (r.status === 'user' || r.status === 'market') h += `<div><button class="btn link" data-act="clear">Clear my rate (back to the engine)</button></div>`;
    P.innerHTML = h;
  }

  // ------------------------------------------------------------------ runs
  const running = () => { const q = S.data && S.data.runs.qs, m = S.data && S.data.runs.market; return [q && q.state, m && m.state].some((x) => x === 'queued' || x === 'running'); };
  function runText(st, what) {
    if (!st || !st.state) return null;
    const t = st.tokens ? ` · ${fmt((st.tokens.input + st.tokens.output) / 1000, 0)}k tokens` : '';
    if (st.state === 'queued' || st.state === 'running') return `Working ${st.done || 0} of ${st.total || '?'} ${what}${t}…`;
    if (st.state === 'partial' || st.state === 'error') return `${st.succeeded || 0} succeeded, ${st.failed || 0} failed${t}. ${((st.log || []).filter(x => x.outcome.startsWith("error:")).slice(-1)[0] || {}).outcome || st.error || ""}`;
    if (st.state === 'finished') return `Last run: ${st.total} ${what} done${t}.`;
    return `${st.state}: ${st.error || ''}`;
  }
  function renderRuns() {
    const d = S.data, q = d.runs.qs || {}, m = d.runs.market || {}, s = d.summary;
    const unapplied = d.rows.filter((r) => r.agent && r.agent_state === 'open' && r.status !== 'agent').length;
    $('#qsState').textContent = runText(q, 'lines') || `${s.unpriced} lines without a rate, ${d.rows.filter((r) => r.status === 'closest').length} closest matches. The agent prices them from your rate book and asks when it can't.`;
    $('#qsBar').style.width = q.total ? Math.round(100 * (q.done || 0) / q.total) + '%' : '0';
    const ap = $('#qsApply'); ap.hidden = !unapplied; ap.textContent = `Put ${unapplied} proposal${unapplied > 1 ? 's' : ''} in the sheet`;
    const nr = d.rows.filter((r) => r.routed && r.routed.to === 'sourcing').length;
    $('#mkState').textContent = runText(m, 'lines') || (nr ? `${nr} lines routed by the QS agent are waiting for supplier prices.` : 'Run the QS agent first: it routes manufactured products here. Or tick "also lines with no rate".');
    $('#mkBar').style.width = m.total ? Math.round(100 * (m.done || 0) / m.total) + '%' : '0';
    const key = S.cfg && S.cfg.qs_agent.key_set;
    $('#qsRun').disabled = !key || (q.state === 'running' || q.state === 'queued');
    $('#mkRun').disabled = !(S.cfg && S.cfg.market_agent.key_set) || (m.state === 'running' || m.state === 'queued');
    if (!key) $('#qsRun').title = $('#mkRun').title = 'Set OPENAI_API_KEY in .env and restart';
  }
  function watch() {
    clearInterval(S.poll);
    if (!running()) return;
    S.poll = setInterval(async () => {
      const [q, m] = await Promise.all([api(`/v1/boq/${S.job}/agent`).catch(() => null), api(`/v1/boq/${S.job}/market`).catch(() => null)]);
      if (!q || !m) return;
      S.data.runs.qs = q.run; S.data.runs.market = m.run;
      const qd = (q.run && q.run.done) || 0, md = (m.run && m.run.done) || 0;
      if (qd !== S.lastQ || md !== S.lastM) { S.lastQ = qd; S.lastM = md; await refresh(); } else renderRuns();
      if (!running()) { clearInterval(S.poll); await refresh(); toast('Agent run ended — review status and proposals'); }
    }, 3000);
  }
  async function refresh() {
    const d = await api(`/v1/boq/${S.job}/sheet`).catch(() => null);
    if (!d) return;
    S.data = d;
    const keep = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.id;
    render();
    if (keep) { const el = document.querySelector(`input[data-id="${keep}"]`); if (el) el.focus(); }
  }
  async function newJob(p, msg) { const r = await busy(msg, () => p()); if (r && r.id) { S.edits = {}; await open(r.id, true); } return r; }

  // ------------------------------------------------------------------ events
  function saveState() { try { localStorage.setItem('qsw', JSON.stringify({ filter: S.filter, bill: S.bill })); } catch {} }
  try { const st = JSON.parse(localStorage.getItem('qsw') || '{}'); S.filter = st.filter || 'all'; S.bill = st.bill || 'all'; } catch {}

  $('#jobPick').addEventListener('change', (e) => e.target.value && open(e.target.value));
  $('#newBtn').addEventListener('click', () => { if (Object.keys(S.edits).length && !confirm('Discard unsaved rates?')) return; S.edits = {}; showEmpty(); });
  $('#newForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    if (!f.get('rate_library').size) f.delete('rate_library');
    if (!f.get('company_rates').size) f.delete('company_rates');
    if (!f.get('rate_library') && !f.get('library_id')) return toast('Choose a rate book', true);
    $('#newMsg').textContent = '';
    const r = await busy('Reading the bills and pricing every line… (a large tender takes about a minute)', () => api('/v1/boq/price', { method: 'POST', body: f }));
    if (r && r.id) { S.bill = 'all'; S.filter = 'all'; e.target.reset(); open(r.id); }
  });
  $('#filters').addEventListener('click', (e) => { const b = e.target.closest('[data-f]'); if (b) { S.filter = b.dataset.f; render(); } });
  $('#billtabs').addEventListener('click', (e) => { const b = e.target.closest('[data-b]'); if (b) { S.bill = b.dataset.b; render(); $('#scroller').scrollTop = 0; } });
  $('#q').addEventListener('input', (e) => { S.q = e.target.value.trim(); renderRows(); });
  $('#rows').addEventListener('click', (e) => { const tr = e.target.closest('tr[data-id]'); if (tr && tr.dataset.id !== S.sel) { S.sel = tr.dataset.id; document.querySelectorAll('#rows tr.sel').forEach((x) => x.classList.remove('sel')); tr.classList.add('sel'); renderPanel(); fxbar(); } });
  $('#rows').addEventListener('focusin', (e) => { const i = e.target.closest('input[data-id]'); if (i && i.dataset.id !== S.sel) { S.sel = i.dataset.id; document.querySelectorAll('#rows tr.sel').forEach((x) => x.classList.remove('sel')); i.closest('tr').classList.add('sel'); renderPanel(); fxbar(); } });
  function setEdit(id, raw) {
    const r = S.data.rows.find((x) => x.id === id);
    const t = String(raw).replace(/[,\sKESkes]/g, '');
    const v = t === '' ? null : Number(t);
    if (t !== '' && isNaN(v)) return false;
    if ((v === null && r.rate == null) || (v !== null && r.rate != null && Math.abs(v - r.rate) < 0.005)) delete S.edits[id];
    else S.edits[id] = v;
    return true;
  }
  $('#rows').addEventListener('change', (e) => {
    const i = e.target.closest('input[data-id]'); if (!i || i.readOnly) return;
    if (!setEdit(i.dataset.id, i.value)) { toast('Rates are numbers, e.g. 1,250.00', true); return; }
    const y = $('#scroller').scrollTop; renderRows(); $('#scroller').scrollTop = y; renderPanel();
  });
  $('#rows').addEventListener('keydown', (e) => {
    const i = e.target.closest('input[data-id]'); if (!i) return;
    if (e.key === 'Enter' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const all = [...document.querySelectorAll('#rows input[data-id]:not([readonly])')];
      const k = all.indexOf(i); const nx = all[k + (e.key === 'ArrowUp' ? -1 : 1)];
      const id = nx && nx.dataset.id;
      i.dispatchEvent(new Event('change', { bubbles: true }));
      const el = id && document.querySelector(`input[data-id="${id}"]`); if (el) { el.focus(); el.select(); }
    } else if (e.key === 'Escape') { delete S.edits[i.dataset.id]; renderRows(); }
  });
  $('#rows').addEventListener('paste', (e) => {
    const i = e.target.closest('input[data-id]'); if (!i) return;
    const txt = (e.clipboardData || window.clipboardData).getData('text');
    const vals = txt.replace(/\r/g, '').split('\n').filter((x, k, a) => x !== '' || k < a.length - 1).map((x) => x.split('\t')[0]);
    if (vals.length < 2) return;
    e.preventDefault();
    const all = [...document.querySelectorAll('#rows input[data-id]:not([readonly])')];
    let k = all.indexOf(i), n = 0;
    for (const v of vals) { if (!all[k]) break; if (setEdit(all[k].dataset.id, v)) n++; k++; }
    renderRows(); toast(`Pasted ${n} rates`);
  });
  $('#save').addEventListener('click', () => {
    const ov = {}; Object.entries(S.edits).forEach(([k, v]) => (ov[k] = v));
    newJob(() => form(`/v1/boq/${S.job}/reprice`, { rate_overrides: JSON.stringify(ov), remember: 'true' }), 'Re-pricing the bill…').then((r) => r && toast(`Saved. ${r.learned && r.learned.length ? r.learned.length + ' rates remembered for future tenders.' : ''}`));
  });
  window.addEventListener('beforeunload', (e) => { if (Object.keys(S.edits).length) { e.preventDefault(); e.returnValue = ''; } });

  $('#qsRun').addEventListener('click', () => busy('Starting the QS agent…', async () => {
    await post(`/v1/boq/${S.job}/agent/run`, { max_lines: Number($('#qsLines').value) || 40 }); await refresh(); S.lastQ = -1; watch();
  }));
  $('#qsApply').addEventListener('click', () => newJob(() => post(`/v1/boq/${S.job}/agent/apply`, {}), 'Putting the proposals in the sheet…'));
  $('#mkRun').addEventListener('click', () => busy('Starting the market search…', async () => {
    await post(`/v1/boq/${S.job}/market/run`, { statuses: $('#mkNone').checked ? 'none' : null, max_lines: 40 }); await refresh(); S.lastM = -1; watch();
  }));
  $('#mkUp').addEventListener('change', (e) => {
    const v = Number(e.target.value);
    if (isNaN(v) || v < 0 || v > 100) return toast('Uplift is a % between 0 and 100', true);
    newJob(() => post('/v1/qs/market-policy', { supply_only_uplift_pct: v, job: S.job }), 'Saving the uplift and re-pricing market lines…')
      .then((r) => r && toast(`Fixing uplift ${v}% saved${r.repriced ? ', ' + r.repriced + ' market lines re-priced' : ''}`));
  });
  $('#acceptHigh').addEventListener('click', () => {
    const ids = S.data.rows.filter((r) => r.status === 'agent' && r.agent_state === 'open' && r.agent && r.agent.confidence >= 0.85).map((r) => r.id);
    if (!ids.length) return toast('No open agent rates at 0.85 or above');
    newJob(() => post(`/v1/boq/${S.job}/agent/accept`, { item_ids: ids }), `Accepting ${ids.length} rates…`);
  });

  $('#panel').addEventListener('click', async (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const id = S.sel, r = S.data.rows.find((x) => x.id === id);
    if (b.dataset.code) return newJob(() => form(`/v1/boq/${S.job}/reprice`, { rate_overrides: JSON.stringify({ [id]: { code: b.dataset.code } }), remember: 'true' }), 'Using that rate-book item…');
    if (b.dataset.mk !== undefined) { const c = b.dataset.mk === 'suggested' ? 'suggested' : Number(b.dataset.mk); return newJob(() => post(`/v1/boq/${S.job}/market/accept`, { item_id: id, candidate: c }), 'Putting the market price on the bill…'); }
    if (b.dataset.ans !== undefined) return answer(r.question.options[Number(b.dataset.ans)]);
    switch (b.dataset.act) {
      case 'accept': return newJob(() => post(`/v1/boq/${S.job}/agent/accept`, { item_ids: [id] }), 'Accepting…');
      case 'apply1': return newJob(() => post(`/v1/boq/${S.job}/agent/apply`, { item_ids: [id] }), 'Putting it in the sheet…');
      case 'reject': return newJob(async () => {
        await post(`/v1/boq/${S.job}/agent/reject`, { item_ids: [id], reason: 'Rejected in the QS workbook' });
        if (r.status !== 'agent') { await refresh(); return null; }
        return form(`/v1/boq/${S.job}/reprice`, { rate_overrides: JSON.stringify({ [id]: null }), remember: 'false' });
      }, 'Rejecting…');
      case 'clear': return newJob(() => form(`/v1/boq/${S.job}/reprice`, { rate_overrides: JSON.stringify({ [id]: null }), remember: 'false' }), 'Clearing…');
      case 'mk1': return busy('Starting the market search for this line…', async () => { await post(`/v1/boq/${S.job}/market/run`, { item_ids: [id], max_lines: 1 }); await refresh(); S.lastM = -1; watch(); });
      case 'ownQ': { const v = Number(($('#ownQ').value || '').replace(/,/g, '')); if (!v) return toast('Enter your quote in KES per ' + r.unit, true); return newJob(() => post(`/v1/boq/${S.job}/market/accept`, { item_id: id, price: v, supplier: 'QS quote' }), 'Using your quote…'); }
      case 'ansFree': { const v = ($('#ansFree').value || '').trim(); if (v) return answer(v); return; }
      case 'rerun1': return busy('Starting the QS agent on this line…', async () => { await post(`/v1/boq/${S.job}/agent/run`, { item_ids: [id], max_lines: 1 }); await refresh(); S.lastQ = -1; watch(); });
    }
  });
  async function answer(text) {
    await busy('Saving your answer…', async () => {
      await post(`/v1/boq/${S.job}/agent/answer`, { item_id: S.sel, answer: text });
      if (S.cfg && S.cfg.qs_agent.key_set) { await post(`/v1/boq/${S.job}/agent/run`, { item_ids: [S.sel], max_lines: 1 }); toast('Answer saved; the agent is pricing the line again'); }
      await refresh(); S.lastQ = -1; watch();
    });
  }

  boot();
})();
