/* AutoBonds Studio — the live layer (Build 6).
   The Complete Journey's screens, wired to the real Studio: sign-up and log-in, the office, AutoCompile projects,
   their outputs and the Action Centre. Everything shown here comes from /api/v2; nothing is sample data. */
'use strict';
const API = {
  async req(url, opt = {}) {
    const r = await fetch(url, Object.assign({ credentials: 'same-origin' }, opt));
    if (r.status === 401 && !url.includes('/api/v2/login')) { location.href = '/'; throw new Error('Sign in required'); }
    const ct = r.headers.get('content-type') || '';
    const body = ct.includes('json') ? await r.json() : await r.text();
    if (!r.ok) throw new Error((body && body.detail) || r.statusText);
    return body;
  },
  get(u) { return this.req(u); },
  form(u, data) { const fd = data instanceof FormData ? data : Object.entries(data || {}).reduce((f, [k, v]) => (f.append(k, v ?? ''), f), new FormData()); return this.req(u, { method: 'POST', body: fd }); },
  json(u, o) { return this.req(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(o || {}) }); },
};
const toast = (msg, bad) => { let t = document.getElementById('toast'); if (!t) { t = document.createElement('div'); t.id = 'toast'; document.body.appendChild(t); } t.className = bad ? 'bad' : ''; t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 4200); };
const fail = e => toast(e.message || String(e), true);
let ME = null, COS = [], LIVE = null, POLL = null, CACHE = {};
const STAGE = { running: 'AutoCompile running', needs_you: 'Needs you', ready: 'Working draft ready', paused: 'Paused' };
const STEP_TAB = { tender: 'Tender', requirements: 'Requirements', company: 'Company', evidence: 'Requirements', forms: 'Forms', pricing: 'Commercial', technical: 'Technical', examiner: 'Examiner', submission: 'Submission' };


async function loadMe() {
  ME = await API.get('/api/v2/me');
  org = ME.org.name; COS = ME.companies; companies = COS.map(c => c.name);
  profileName = ME.user.name || profileName;
  const ps = await API.get('/api/v2/projects');
  projects = ps.map(p => ({ id: p.id, title: p.title, company: p.company, company_id: p.company_id, status: p.status, stage: STAGE[p.status] || p.status, needs: p.needs, job_id: p.job_id }));
}

/* ---------------------------------------------------------------- entry: landing, log-in, sign-up, onboarding */
let entryFileObjs = [];
{
  const _show = entryShow;
  entryShow = function (m) {
    _show(m);
    const E = $('entry');
    E.querySelectorAll('[onclick*="demoOffice"]').forEach(b => { b.textContent = 'Log in'; b.setAttribute('onclick', "auth('login')"); });
    E.querySelectorAll('.entry-note').forEach(n => { if (/prototype|demonstration/i.test(n.textContent)) n.textContent = 'From tender documents to a complete working response.'; });
    E.querySelectorAll('.entry-footer span').forEach(n => { if (/demonstration/i.test(n.textContent)) n.textContent = 'Tender preparation for contractors and consultancies'; });
    const up = $('publicUpload');
    if (up) up.onchange = () => { entryFileObjs.push(...up.files); entryFiles.push(...Array.from(up.files, f => f.name)); $('publicFiles').textContent = entryFiles.join(' · '); };
  };
}
auth = function (mode) {
  authMode = mode;
  entryShow(`<div class="entry-card"><button class="entry-link" onclick="landing()">← Back</button><h1>${mode === 'signup' ? 'Your next tender starts here.' : 'Welcome back.'}</h1><p class="muted">${mode === 'signup' ? 'Create your Studio account.' : 'Log in to continue your work.'}</p>${entryIntent || entryFiles.length ? `<div class="card saved"><strong>Your project is waiting</strong><p class="muted">${esc(entryIntent)} ${entryFiles.length ? `· ${entryFiles.length} file(s) selected` : ''}</p></div>` : ''}<form onsubmit="event.preventDefault();authSubmit()">${mode === 'signup' ? `<div class="field"><label for="entryName">Full name</label><input id="entryName" required autocomplete="name" value="${esc(entryName)}"></div>` : ''}<div class="field"><label for="entryEmail">Email address</label><input id="entryEmail" type="email" required autocomplete="email" value="${esc(entryEmail)}"></div><div class="field"><label for="entryPassword">Password</label><input id="entryPassword" type="password" required minlength="${mode === 'signup' ? 10 : 1}" autocomplete="${mode === 'signup' ? 'new-password' : 'current-password'}" placeholder="${mode === 'signup' ? 'At least 10 characters' : ''}"></div><p class="err-line" id="authErr"></p><button class="primary full" type="submit">${mode === 'signup' ? 'Create account' : 'Log in'}</button></form><p style="text-align:center;margin-top:18px"><button class="entry-link" onclick="auth('${mode === 'signup' ? 'login' : 'signup'}')">${mode === 'signup' ? 'Already have an account? Log in' : 'New to Studio? Create an account'}</button></p></div>`);
};
authSubmit = async function () {
  entryEmail = $('entryEmail').value.trim();
  const pw = $('entryPassword').value;
  try {
    if (authMode === 'signup') {
      entryName = $('entryName').value.trim();
      await API.form('/api/v2/signup', { name: entryName, email: entryEmail, password: pw, org: '' });
      await loadMe(); entryStep = 0; onboard();
    } else {
      await API.form('/api/v2/login', { email: entryEmail, password: pw });
      await loadMe(); enterApp(); afterEntry();
    }
  } catch (e) { $('authErr').textContent = e.message; }
};
advanceEntry = async function () {
  if (entryStep === 1 && !entryOrg.trim()) { $('entryOrg').focus(); return; }
  if (entryStep < 2) { entryStep++; onboard(); return; }
  try { await API.form('/api/v2/org', { name: entryOrg, kind: entryKind, country: entryCountry }); await loadMe(); } catch (e) { fail(e); }
  enterApp(); afterEntry();
};
function afterEntry() {
  if (entryJob === 'Add my company' || entryJob === 'Add my first company') { companyList(); addCompany(); return; }
  if (entryJob === 'Find opportunities' || entryIntent === 'Find opportunities') { opportunities(); return; }
  if (entryIntent || entryFileObjs.length || entryJob === 'Prepare a tender') {
    startWizard(entryIntent); draft.files = entryFiles.slice(); draft._files = { files: entryFileObjs.slice(), companyFiles: [] }; if (entryFiles.length) { draft.tmode = 'upload'; wizard(); }
    if (entryFileObjs.length) draft.title = entryFileObjs[0].name.replace(/\.[^.]+$/, '');
    if (entryIntent === 'Price a BoQ') draft.scope = 'Price the BoQ';
    wizard();
  }
}
googleDemo = () => auth(authMode);
demoOffice = () => auth('login');
resetDemo = () => auth('login');

/* ---------------------------------------------------------------- profile */
function appearanceRow(env, label, def) {
  let a = {}; try { a = JSON.parse(localStorage.getItem('studio.appearance') || '{}'); } catch (e) { /* defaults */ }
  const v = a[env] || def;
  return `<div class="field"><label for="ap-${env}">${label}</label><select id="ap-${env}" onchange="setAppearance('${env}',this.value)">${[['dark', 'Dark'], ['light', 'Light'], ['system', 'Match device']].map(([k, l]) => `<option value="${k}" ${v === k ? 'selected' : ''}>${l}${k === def ? ' (default)' : ''}</option>`).join('')}</select></div>`;
}
function setAppearance(env, value) {
  window.__setAppearance(env, value);
  if (env === 'studio') window.__appearance('studio');
  const f = document.getElementById('officeFrame');   // the office frame follows at once, without losing its page
  try { if (env === 'office' && f && f.contentWindow && f.contentWindow.__appearance) f.contentWindow.__appearance('office'); } catch (e) { /* next page */ }
  if (env === 'office') { let o = value; if (o === 'system') o = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'; document.documentElement.dataset.officeTheme = o; }
}
profileSettings = function () {
  modal(`<h2>Your profile</h2><p class="muted">${esc(ME?.user?.email || '')} · ${esc(ME?.user?.role || '')} · ${esc(org)}</p><h3 style="margin-top:14px">Appearance</h3>${appearanceRow('studio', 'Studio', 'dark')}${appearanceRow('office', 'Your Office', 'light')}<div class="row" style="margin-top:14px"><button onclick="closeModal();office('/organisation')">Organisation & team</button><div class="spacer"></div><button class="primary" onclick="signOut()">Sign out</button></div>`);
};
async function signOut() { await fetch('/logout', { credentials: 'same-origin' }); location.href = '/'; }

/* ---------------------------------------------------------------- home and projects */
projectRow = function (p) {
  const chip = { running: chipH('autobonds', 'AutoCompile running'), needs_you: chipH('review', p.needs ? `${p.needs} need${p.needs === 1 ? 's' : ''} you` : 'Needs you'), ready: chipH('pass', 'Working draft ready'), paused: chipH('neutral', 'Paused') }[p.status] || chipH('neutral', p.stage || '');
  return `<div class="item row"><span class="proj-ic">▤</span><div class="spacer"><strong>${esc(p.title)}</strong><br><small>${esc(p.company)}</small></div>${chip}<button onclick="openProject(${p.id})">Open →</button></div>`;
};
{
  const _home = originalHome;
  home = function () {
    if (inOffice) { showStudio(); return; }
    stopPoll(); _home();
    const list = document.querySelector('.recent-projects .card');
    if (list && !projects.length) list.innerHTML = `<div class="item"><strong>No projects yet.</strong><p class="muted" style="margin:4px 0 0">Add a tender's documents and Studio will prepare the response.</p></div>`;
    const note = [...document.querySelectorAll('.recent-projects p.muted')].find(x => /prototype/i.test(x.textContent));
    if (note) note.remove();
    const ta = $('intent'); if (ta) ta.placeholder = 'Tell Studio what you would like to do';
  };
}
portfolio = function () {
  stopPoll(); view = 'portfolio';
  render(`<div class="shell"><div class="toolbar"><h2 class="spacer">All projects</h2><button class="primary" onclick="startWizard()">New project</button></div><label>Filter by bidder</label><select onchange="document.querySelectorAll('[data-company]').forEach(e=>e.hidden=this.value!==''&&e.dataset.company!==this.value)"><option value="">All companies</option>${companies.map(c => `<option>${esc(c)}</option>`).join('')}</select><div class="card" style="margin-top:18px;padding:4px 20px">${projects.map(p => `<div data-company="${esc(p.company)}">${projectRow(p)}</div>`).join('') || '<p class="muted">No projects yet.</p>'}</div></div>`, 'Projects');
};

/* ---------------------------------------------------------------- the preparation wizard (real files) */
startWizard = function (intent = '') {
  // 1.8.1: an office may hold several companies — the bidder is chosen, never assumed (one company: preselected)
  w = 0; draft = { title: '', company: companies.length === 1 ? companies[0] : (companies.length ? '' : 'New company'), mode: 'Independent', signatory: '', partner: '', files: [], companyFiles: [], _files: { files: [], companyFiles: [] }, instructions: intent, scope: 'Complete tender response', declaration: 'Unknown' };
  wizard();
};
fileAdd = function (k, el) { draft._files[k].push(...el.files); draft[k].push(...Array.from(el.files, f => f.name)); wizard(); };
{
  const _wiz = wizard;
  wizard = function () {
    stopPoll(); if (!companies.length && w === 1) draft.company = 'New company';
    _wiz();
    document.querySelectorAll('#app .wizard button').forEach(b => { if (/historical/i.test(b.textContent)) b.remove(); });
    document.querySelectorAll('#app .wizard p.muted').forEach(p => { if (/demonstration/i.test(p.textContent)) p.textContent = 'Studio reads the tender and your records, prepares what it can, asks you only what it cannot know, and builds a working tender you can inspect page by page.'; });
    const sel = document.querySelector('#app .wizard select'); if (sel && w === 1 && !companies.length) sel.value = 'New company';
    if (w === 1) {
      const h = document.querySelector('#app .wizard h1'); if (h) h.textContent = 'Which company is bidding?';
      const m = document.querySelector('#app .wizard h1 + p.muted');
      if (m) m.textContent = `Your office${typeof org !== 'undefined' && org ? ' (' + org + ')' : ''} can bid through any of its companies. Choose the legal bidder for this tender, or add a new company. The bid, its forms and its evidence belong to that company.`;
      if (sel && !draft.company && companies.length) { sel.insertAdjacentHTML('afterbegin', '<option value="" selected disabled>Choose the bidding company</option>'); sel.value = ''; }
    }
  };
}
/* 1.8.3 — step 1: find the tender by its number (your tenders, or the national portal via the AutoBonds feed), or upload */
{
  const _wiz2 = wizard;
  let tsTimer = null, tsSeq = 0, TS = { mine: [], market: [] };
  const st = () => { if (document.getElementById('tsStyle')) return; const s = document.createElement('style'); s.id = 'tsStyle'; s.textContent = `
    .ts-seg{display:inline-flex;gap:4px;padding:4px;border:1px solid var(--line-control,#d9dcd6);border-radius:12px;margin:6px 0 18px}
    .ts-seg button{border:0;background:transparent;min-height:0;padding:8px 14px;border-radius:9px;font-weight:600}
    .ts-seg button{color:var(--ink-soft)}.ts-seg button.on{background:var(--selected-bg);color:var(--selected-fg)}
    .ts-res{margin-top:12px;display:flex;flex-direction:column;gap:6px;max-height:420px;overflow:auto}
    .ts-g{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--ink-muted,#667);margin:12px 0 2px;font-weight:600}
    .ts-i{display:block;flex-shrink:0;width:100%;height:auto!important;white-space:normal;line-height:1.3;text-align:left;border:1px solid var(--line-control,#d9dcd6);border-radius:12px;padding:12px 14px;background:var(--raised);color:var(--raised-fg);min-height:0;cursor:pointer}
    .ts-i:hover{border-color:var(--studio-teal-text)}.ts-i b{display:block;font-size:15px;line-height:1.35}
    .ts-i small{display:block;color:var(--raised-fg-muted);margin-top:3px;font-weight:400}
    .ts-i .ref{font-family:var(--font-mono,monospace);font-size:12.5px}
    .ts-pick{border:2px solid var(--studio-teal-text);border-radius:14px;padding:16px 18px;background:var(--highlight-bg);color:var(--highlight-fg)}.ts-pick .muted{color:var(--highlight-fg-muted)}
    .ts-tag{display:inline-block;font-size:12px;padding:2px 9px;border-radius:999px;background:var(--autobonds-bg);color:var(--autobonds-fg);margin-right:6px;font-weight:600}
    .ts-tag.g{background:var(--pass-bg);color:var(--pass-fg)}.ts-tag.w{background:var(--review-bg);color:var(--review-fg)}`; document.head.appendChild(s); };
  const line = x => [x.reference ? `<span class="ref">${esc(x.reference)}</span>` : '', esc(x.entity || ''), x.closing ? (x.past ? 'closed ' : 'closes ') + esc(x.closing) : ''].filter(Boolean).join(' · ');
  const item = (x, i) => `<button type="button" class="ts-i" onclick="tsPick('${x.kind}',${i})"><b>${esc(x.title)}</b><small>${line(x)}</small><small>${x.kind === 'mine'
      ? `<span class="ts-tag g">In your tenders</span>${x.documents} document${x.documents === 1 ? '' : 's'}${x.bidders && x.bidders.length ? ' · already prepared for ' + esc(x.bidders.join(', ')) : ''}`
      : `<span class="ts-tag">On the portal</span>${x.documents} document${x.documents === 1 ? '' : 's'} · Studio fetches them${x.category ? ' · ' + esc(x.category) : ''}`}${x.past ? ' <span class="ts-tag w">Closing date passed</span>' : ''}</small></button>`;
  window.tsRender = function () {
    const el = document.getElementById('tsres'); if (!el) return;
    const q = (draft.tq || '').trim();
    let h = '';
    if (TS.mine.length) h += `<div class="ts-g">${q ? 'In your tenders' : 'Your recent tenders'}</div>` + TS.mine.map(item).join('');
    if (q && TS.market.length) h += `<div class="ts-g">Published on the national portal</div>` + TS.market.map(item).join('');
    if (q && !TS.mine.length && !TS.market.length) h += `<p class="muted" style="margin:10px 0 0">No tender matches “${esc(q)}” in your tenders or among the ${TS.market_size || 0} open tenders on the portal. Check the number, or upload the documents.</p>`;
    if (!q && !TS.mine.length) h += `<p class="muted" style="margin:10px 0 0">Type a tender number to search ${TS.market_size ? TS.market_size + ' open tenders on the national portal' : 'the national portal'}.</p>`;
    el.innerHTML = h;
  };
  window.tsSearch = function (v) {
    draft.tq = v; clearTimeout(tsTimer);
    const mine = ++tsSeq;
    tsTimer = setTimeout(async () => { try { const r = await API.get('/api/v2/tender-search?q=' + encodeURIComponent(v || '')); if (mine === tsSeq) { TS = r; tsRender(); } } catch (e) { fail(e); } }, 220);
  };
  window.tsPick = function (kind, i) { const x = (kind === 'mine' ? TS.mine : TS.market)[i]; if (!x) return; draft.pick = x; draft.title = x.title; wizard(); };
  window.tsMode = function (m) { draft.tmode = m; if (m === 'upload') { draft.pick = null; if (draft.title && !draft._files.files.length) draft.title = ''; } wizard(); };
  wizard = function () {
    _wiz2();
    if (w === 4) {
      const pm = [...document.querySelectorAll('#app .wizard .card p.muted')].find(p => /tender files/.test(p.textContent));
      if (pm && draft.pick) pm.textContent = draft.pick.kind === 'mine' ? `Tender from your tenders · ${draft.pick.documents} document(s) · ${draft.companyFiles.length} additional company files`
        : `Tender from the national portal · its ${draft.pick.documents} document(s) are fetched when you start · ${draft.companyFiles.length} additional company files`;
      return;
    }
    if (w !== 0) return;
    st();
    const card = document.querySelector('#app .wizard .card'); if (!card) return;
    const nav = card.querySelector(':scope > .row:last-child');
    [...card.children].forEach(c => { if (c !== nav) c.remove(); });
    const mode = draft.tmode || 'find';
    let body = `<h1>What are we bidding for?</h1><p class="muted">Find the tender by its number — in your tenders or among the tenders published on the national portal — or upload its documents.</p>
      <div class="ts-seg"><button type="button" class="${mode === 'find' ? 'on' : ''}" onclick="tsMode('find')">Find by tender number</button><button type="button" class="${mode === 'upload' ? 'on' : ''}" onclick="tsMode('upload')">Upload the documents</button></div>`;
    if (mode === 'find' && draft.pick) {
      const x = draft.pick;
      body += `<div class="ts-pick"><span class="ts-tag ${x.kind === 'mine' ? 'g' : ''}">${x.kind === 'mine' ? 'In your tenders' : 'From the national portal'}</span>${x.past ? '<span class="ts-tag w">Closing date passed</span>' : ''}
        <h2 style="margin:10px 0 4px;font-size:21px">${esc(x.title)}</h2><p class="muted" style="margin:0">${line(x)}</p>
        <p class="muted" style="margin:8px 0 0">${x.kind === 'mine' ? `${x.documents} tender document${x.documents === 1 ? '' : 's'} already in Studio.` : `Studio fetches its ${x.documents} document${x.documents === 1 ? '' : 's'} from the portal, adds the tender to your tenders and reads it.`}</p>
        <button type="button" style="margin-top:12px" onclick="draft.pick=null;draft.title='';wizard()">Choose another tender</button></div>`;
    } else if (mode === 'find') {
      body += `<div class="field"><label>Tender number</label><input id="tq" value="${esc(draft.tq || '')}" placeholder="e.g. KPA/070/2025-26 — or words from the tender name" oninput="tsSearch(this.value)" autocomplete="off"></div><div class="ts-res" id="tsres"></div>`;
    } else {
      body += `<div class="field"><label>Tender / project name</label><input value="${esc(draft.title)}" oninput="update('title',this.value)" placeholder="Enter tender name"></div>
        <div class="drop"><label>Upload tender documents</label><input type="file" multiple accept=".pdf,.docx,.xlsx,.xls" onchange="fileAdd('files',this)">${draft.files.map(f => `<p>✓ ${esc(f)}</p>`).join('')}</div>`;
    }
    nav.insertAdjacentHTML('beforebegin', body);
    if (mode === 'find' && !draft.pick) { const i = document.getElementById('tq'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } tsSearch(draft.tq || ''); }
  };
}
const SCOPE = { 'Complete tender response': 'complete', 'Check whether we qualify': 'qualify', 'Price the BoQ': 'price', 'Prepare the technical proposal': 'technical' };
nextWizard = async function () {
  if (w === 0 && (draft.tmode || 'find') === 'find' && !draft.pick) { toast('Search for the tender by its number and choose it — or upload its documents', true); return; }
  if (w === 0 && draft.tmode === 'upload' && !draft.title.trim()) { toast('Enter a tender name', true); return; }
  if (w === 0 && draft.tmode === 'upload' && !draft._files.files.length) { toast('Add the tender documents: Studio reads the tender itself', true); return; }
  if (w === 1 && !draft.company) { toast('Choose which company is bidding', true); return; }
  if (w === 1 && draft.company === 'New company' && !draft.newName?.trim()) { toast('Enter the legal company name', true); return; }
  if (w < 4) { w++; wizard(); return; }
  const fd = new FormData();
  fd.append('title', draft.title.trim());
  if (draft.company === 'New company') fd.append('new_company', draft.newName.trim());
  else fd.append('company_id', (COS.find(c => c.name === draft.company) || {}).id || '');
  fd.append('mode', draft.mode); fd.append('partner', draft.partner || ''); fd.append('signatory', draft.signatory || '');
  fd.append('declaration', draft.declaration); fd.append('scope', SCOPE[draft.scope] || 'complete'); fd.append('instructions', draft.instructions || '');
  if (draft.pick && (draft.tmode || 'find') === 'find') fd.append(draft.pick.kind === 'mine' ? 'tender_id' : 'market_id', draft.pick.id);
  else draft._files.files.forEach(f => fd.append('tender_files', f, f.name));
  draft._files.companyFiles.forEach(f => fd.append('company_files', f, f.name));
  const btn = document.querySelector('#app .wizard button.primary'); if (btn) { btn.disabled = true; btn.textContent = 'Uploading…'; }
  try { const r = await API.form('/api/v2/projects', fd); await loadMe(); openProject(r.id); }
  catch (e) { fail(e); if (btn) { btn.disabled = false; btn.textContent = 'Prepare my tender →'; } }
};

/* ---------------------------------------------------------------- the project workspace */
function stopPoll() { clearTimeout(POLL); POLL = null; }
openProject = async function (id) {
  if (inOffice) showStudio();
  stopPoll(); view = 'project'; CACHE = {};
  active = { id, notes: {}, docs: {}, page: 0, answers: {} };
  tab = 'Progress';
  await refresh(true);
};
async function refresh(first) {
  if (view !== 'project' || !active) return;
  const id = active.id;
  try { LIVE = await API.get(`/api/v2/projects/${id}`); } catch (e) { fail(e); return; }
  if (!active || active.id !== id) return;
  Object.assign(active, { title: LIVE.title, company: LIVE.company, job_id: LIVE.job_id });
  if (first && LIVE.status === 'ready') tab = 'Submission';
  const typing = document.activeElement && document.activeElement.matches('input,textarea,select');
  if (first || !typing) workspace(true);
  if (LIVE.status === 'running') POLL = setTimeout(() => refresh(false), 3000);
  else if (LIVE.status !== 'paused') POLL = setTimeout(() => refresh(false), 15000);
}
const STEP_CLS = { done: '', running: 'active', needs_you: 'needs', failed: 'failed', skipped: 'skipped', waiting: 'skipped' };
workspace = function (keep) {
  if (!active || !LIVE) return;
  const p = LIVE, scroll = keep ? $('eventlist')?.scrollTop : 0;
  const tabs = ['Progress', 'Submission', 'Tender', 'Company', 'Requirements', 'Forms', 'Commercial', 'Technical', 'Examiner', 'Execution', 'Instructions'];
  const st = p.steps || [], done = st.filter(x => x.status === 'done' || x.status === 'skipped').length;
  const updated = p.updated_at ? new Date(p.updated_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
  render(`<div class="workspace" style="${expanded ? '' : 'grid-template-columns:0 minmax(0,1fr)'}"><aside class="activity" style="${expanded ? '' : 'visibility:hidden'}"><div class="activityhead"><div class="row"><strong>✳ AutoCompile</strong><div class="spacer"></div><small>${done}/9</small></div><div class="statusline">${esc(STAGE[p.status] || p.status)}${updated ? ' · updated ' + updated : ''}</div></div><div class="events" id="eventlist">${p.messages.map(m => `<div class="card" style="padding:10px;margin-bottom:14px"><small class="muted">Your instruction</small><br>${esc(m.text)}</div>`).join('')}${st.map(e => `<div class="event ${STEP_CLS[e.status] || ''}"><h3>${esc(e.title)}</h3><p>${esc(e.detail || '')}</p>${(e.needs || []).length ? `<div class="needs">${e.needs.map(n => `<div>◆ ${esc(n)}</div>`).join('')}</div>` : ''}<time>${{ done: 'Done', running: 'In progress', needs_you: 'Needs you', failed: 'Stopped', skipped: 'Not needed', waiting: 'Waiting' }[e.status] || e.status}</time>${e.status !== 'running' && e.status !== 'skipped' ? `<p><a class="link" onclick="goto('${STEP_TAB[e.key]}')">${e.status === 'needs_you' ? 'Resolve' : 'Inspect output'} →</a></p>` : ''}</div>`).join('')}</div><div class="activityfoot"><div class="row"><textarea id="instruction" rows="2" placeholder="Give Studio another instruction…"></textarea><button onclick="sendInstruction()" aria-label="Send">↑</button></div><div class="row" style="margin-top:8px">${p.status === 'paused' ? '<button class="primary" onclick="setState(\'resume\')">Resume AutoCompile</button>' : p.status === 'running' ? '<button onclick="setState(\'pause\')">Pause</button>' : `<button onclick="goto('${p.needs.length ? 'Forms' : 'Submission'}')">${p.needs.length ? 'Resolve items' : 'Open working tender'}</button>`}<div class="spacer"></div><button onclick="addDocs()">＋ Documents</button></div></div></aside><main class="main"><div class="projecthead"><div class="row"><button onclick="expanded=!expanded;workspace()">${expanded ? '◧' : '▥'}</button><div class="spacer"><h2>${esc(p.title)}</h2><small>${esc(p.company)} · ${esc(p.tender.reference || p.tender.title)} · ${esc(STAGE[p.status] || p.status)}</small></div><button onclick="portfolio()">Projects</button></div><div class="tabs">${tabs.map(t => `<button class="${tab === t ? 'on' : ''}" onclick="goto('${t}')">${t}</button>`).join('')}</div></div><div class="content" id="panel">${panelLive()}</div></main></div>`, p.title);
  if (keep && $('eventlist')) $('eventlist').scrollTop = scroll;
  fillPanel();
};
goto = function (t) { tab = t; workspace(); };
sendInstruction = async function () {
  const s = $('instruction').value.trim(); if (!s) return;
  try { await API.form(`/api/v2/projects/${active.id}/message`, { text: s }); toast('Instruction saved to the project'); refresh(false); } catch (e) { fail(e); }
};
async function setState(a) { try { await API.req(`/api/v2/projects/${active.id}/state/${a}`, { method: 'POST' }); refresh(false); } catch (e) { fail(e); } }
function addDocs() {
  modal(`<h2>Add documents</h2><p class="muted">AutoCompile redoes only what depends on the new documents.</p><div class="field"><label>Documents for</label><select id="docTarget"><option value="company">${esc(LIVE.company)} (company records)</option>${LIVE.tender.status !== 'analysed' ? '<option value="tender">The tender</option>' : ''}</select></div><div class="drop"><input type="file" id="docFiles" multiple></div><div class="row"><button onclick="closeModal()">Cancel</button><div class="spacer"></div><button class="primary" onclick="uploadDocs()">Upload</button></div>`);
}
async function uploadDocs() {
  const fd = new FormData(); fd.append('target', $('docTarget').value);
  [...$('docFiles').files].forEach(f => fd.append('files', f, f.name));
  try { await API.form(`/api/v2/projects/${active.id}/documents`, fd); closeModal(); CACHE = {}; ASSESS = null; toast('Added: Studio is reading it and will reassess this tender'); refresh(false); } catch (e) { fail(e); }
}
const load = async (k, url) => { if (!CACHE[k] || Date.now() - CACHE[k].t > 8000) CACHE[k] = { t: Date.now(), v: await API.get(url) }; return CACHE[k].v; };
const officeLink = (path, label) => `<button onclick="office('${path}')">${label} ↗</button>`;
const kes = n => n == null ? '—' : 'KES ' + Number(n).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function panelLive() {
  const p = LIVE;
  if (tab === 'Progress') {
    const st = p.steps || [], done = st.filter(x => ['done', 'skipped'].includes(x.status)).length, cur = st.find(x => x.status === 'running') || st.find(x => x.status === 'needs_you');
    return `<div id="assess">${ASSESS && ASSESS.pid === active.id ? ASSESS.html : '<div class="card assess"><div class="eyebrow">Studio\'s assessment</div><p class="muted">Studio is assessing this tender against your company\'s information and evidence…</p></div>'}</div><div class="card"><div class="eyebrow">${p.status === 'running' ? 'Compiling your response' : p.status === 'ready' ? 'Ready for your review' : p.status === 'paused' ? 'Paused' : 'Waiting for you'}</div><h1>${esc(cur ? cur.title : 'Your working response is ready')}</h1><p class="muted">${esc(cur ? cur.detail : 'Inspect the working tender page by page, then resolve what the examiner found.')}</p><div class="bar"><i style="width:${done / 9 * 100}%"></i></div><p class="muted">${done} of 9 steps complete</p></div>${p.needs.length ? `<h3 style="margin-top:22px">Needs you</h3><div class="card" style="padding:4px 20px">${p.needs.map(n => `<div class="item row"><span class="spacer">${esc(n.item)}</span><button onclick="goto('${STEP_TAB[n.step]}')">Resolve</button></div>`).join('')}</div>` : ''}<h3 style="margin-top:22px">Outputs</h3><div class="grid">${['Tender', 'Requirements', 'Forms', 'Commercial', 'Technical', 'Submission'].map(t => { const s = st.find(x => STEP_TAB[x.key] === t && x.key !== 'evidence'); return `<div class="card"><strong>${t}</strong><p class="muted">${esc(s ? s.detail || s.status : 'Not started')}</p><button onclick="goto('${t}')">Inspect</button></div>`; }).join('')}</div>`;
  }
  return `<div class="card"><p class="muted">Loading…</p></div>`;
}
/* UX03 in Studio: the tender assessed against what the company has supplied so far - what is satisfied, what mandatory and
   qualification evidence is missing, what to supply next - with compiling, eligibility and final submission kept apart.
   Re-assessed after every document or record; refreshed in place (cached between AutoCompile updates, never blanked). */
let ASSESS = null;
const li = (a, b) => `<div class="item"><strong>${esc(a)}</strong>${b ? `<br><small class="muted">${esc(b)}</small>` : ''}</div>`;
async function fillAssess(force) {
  if (!active || tab !== 'Progress') return;
  const pid = active.id;
  if (!force && ASSESS && ASSESS.pid === pid && Date.now() - ASSESS.at < 20000) return;
  let d;
  try { d = await API.get(`/api/v2/projects/${pid}/readiness`); } catch (e) { return; }
  let html;
  if (d.state !== 'assessed') {
    html = `<div class="card assess"><div class="eyebrow">Studio's assessment</div><p class="muted">${esc(d.note || 'Assessing…')}</p></div>`;
  } else {
    const st = (ok, label, note) => `<div class="assess-gate ${ok ? 'ok' : 'open'}"><small>${label}</small><strong>${ok ? '✓ ' : ''}${esc(note)}</strong></div>`;
    const comp = d.compile, el = d.eligibility, sub = d.submission;
    html = `<div class="card assess"><div class="eyebrow">Studio's assessment</div>
      <h2>${d.satisfied_count} of ${d.requirements} requirements already satisfied by what you have supplied</h2>
      <p class="muted">${d.records} company record(s) so far${Object.keys(d.sources || {}).length ? ' (' + Object.entries(d.sources).map(([k, n]) => n + ' ' + k).join(', ') + ')' : ''}. Studio never waits for a complete profile: every document or detail you add is assessed again.</p>
      <div class="assess-gates">
        ${st(comp.ready, 'Working draft', comp.ready ? 'Can be compiled now' : comp.note)}
        ${st(el.met, 'Eligibility to bid', el.met ? 'All requirements met' : `${el.mandatory_open} mandatory · ${el.qualification_open} qualification open`)}
        ${st(sub.ready, 'Final submission', sub.ready ? 'No open items' : 'Not yet')}
      </div>
      <p class="muted" style="margin-top:10px">${esc(el.note)} ${esc(sub.note)}</p>
      <div class="row" style="gap:8px;flex-wrap:wrap;margin:6px 0 14px">${comp.ready ? '<button class="primary" onclick="compileNow()">Compile a working draft now</button>' : ''}<button onclick="addDocs()">＋ Add a document</button>${officeLink('/companies', 'Enter details in Your office')}</div>
      ${d.decisions?.length ? `<div class="warn" style="margin:4px 0 12px"><strong>${esc(d.partial_note)}</strong>${d.decisions.map(x => `<div class="field" style="margin-top:8px"><label>${esc(x.text)}</label>${x.options?.length ? `<select data-q="${x.id}"><option value="">Choose…</option>${x.options.map(o => `<option value="${esc(o.value ?? o[0])}">${esc(o.label ?? o[1])}</option>`).join('')}</select>` : `<input data-q="${x.id}" placeholder="${esc(x.suggested || '')}">`}</div>`).join('')}<button class="primary" onclick="sendAnswers().then(() => fillAssess(true))">Save and reassess</button></div>` : ''}
      ${d.next.length ? `<h3>Most valuable next</h3><div class="assess-list">${d.next.map(n => li(n.what[0].toUpperCase() + n.what.slice(1), n.why)).join('')}</div>` : ''}
      ${d.missing.length ? `<details ${d.missing.length <= 4 ? 'open' : ''}><summary><h3 style="display:inline">Missing for eligibility (${d.missing_count})</h3></summary><div class="assess-list">${d.missing.map(m => li(`${m.label}: ${m.text}`, m.needs.map(x => x.what + (x.why ? ' — ' + x.why : '')).join(' · '))).join('')}</div></details>` : ''}
      ${d.satisfied.length ? `<details><summary><h3 style="display:inline">Already satisfied (${d.satisfied_count})</h3></summary><div class="assess-list">${d.satisfied.map(x => li(`${x.label}: ${x.text}`, x.how)).join('')}</div></details>` : ''}
      ${d.unlocked.length ? `<details><summary><h3 style="display:inline">What your information unlocked</h3></summary><div class="assess-list">${d.unlocked.map(u => li(u.source, `${u.fields} field(s) filled${u.requirements.length ? ' · evidences ' + u.requirements.join(', ') : ''}`)).join('')}</div></details>` : ''}
    </div>`;
  }
  ASSESS = { pid, html, at: Date.now() };
  if (active && active.id === pid && tab === 'Progress' && $('assess')) { $('assess').innerHTML = html; decorate($('assess')); }
}
async function compileNow() {
  try { const r = await API.form(`/api/v2/projects/${active.id}/compile`, {}); toast(`Compiling working draft (revision ${r.revision}) with what you have supplied so far`); } catch (e) { fail(e); }
}
async function fillPanel() {
  const el = $('panel'); if (!el) return;
  if (tab === 'Progress') { fillAssess(false); return; }
  const pid = active.id, t = tab;
  try {
    const html = await ({ Submission: subPanel, Tender: tenderPanel, Company: companyLive, Requirements: reqPanel, Forms: formsPanel, Commercial: comPanel, Technical: techPanel, Examiner: examPanel, Execution: execPanel, Instructions: instrPanel }[t] || (async () => ''))();
    if (active && active.id === pid && tab === t && $('panel')) { $('panel').innerHTML = html; decorate($('panel')); }
  } catch (e) { if ($('panel')) $('panel').innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
async function tenderPanel() {
  const t = LIVE.tender, s = (LIVE.steps || []).find(x => x.key === 'tender'), r = (LIVE.steps || []).find(x => x.key === 'requirements');
  return `<div class="card"><div class="eyebrow">Tender</div><h2>${esc(t.title)}</h2><p class="muted">${esc(s?.detail || '')}</p><p>${esc(r?.detail || '')}</p><h3>Original documents</h3>${t.files.map(f => `<div class="item">${esc(f)}</div>`).join('')}<div class="toolbar" style="margin-top:14px">${officeLink('/tenders/' + t.id, 'Tender Master')}</div></div>`;
}
async function companyLive() {
  if (!CACHE.me) { CACHE.me = { t: Date.now() }; await loadMe(); }
  const c = COS.find(x => x.name === LIVE.company) || {};
  const ppl = c.id ? await load('people' + c.id, `/api/companies/${c.id}/people`) : [];
  return `<div class="toolbar"><div class="spacer"><h2 style="margin:0">${esc(LIVE.company)}</h2><small>${c.facts ?? 0} facts · ${c.documents ?? 0} documents · reused across every tender</small></div>${officeLink('/companies/' + c.id, 'Company Master')}${officeLink('/companies/' + c.id + '/execution', 'Stamps & signatures')}</div><div class="card" style="padding:4px 20px">${ppl.map(x => `<div class="item row"><div class="spacer"><strong>${esc(x.name)}</strong><br><small>${esc(x.position || '—')} · ${x.facts} facts${x.missing.length ? ' · ' + x.missing.length + ' to add' : ''}</small>${x.possibly_same?.length ? `<br><small class="muted">Possibly the same person as ${esc(x.possibly_same.join(', '))}</small>` : ''}</div>${x.corporate_only ? chipH('review', 'Corporate officer') : chipH(x.missing.length ? 'missing' : 'pass', x.missing.length ? 'Evidence to add' : 'Complete')}<button onclick="Viewer.open({u:'/companies/${c.id}/people/${x.id}/cv.pdf',title:'Standard CV'})">Standard CV</button></div>`).join('') || '<p class="muted">No people recorded yet.</p>'}</div>`;
}
const REQ_CHIP = s => ({ satisfied: 'pass', met: 'pass', routed: 'autobonds', missing: 'missing', expired: 'fail', not_met: 'fail', insufficient: 'review' }[s] || 'review');
async function reqPanel() {
  const d = await load('req', `/api/v2/projects/${active.id}/requirements`);
  if (!d.rows?.length) return `<div class="card"><p class="muted">The requirement register appears once the tender has been read and the workspace is open.</p></div>`;
  const n = k => d.rows.filter(r => REQ_CHIP(r.status) === k).length;
  return `<div class="toolbar"><div class="spacer"><h2 style="margin:0">Requirements</h2><small>${d.rows.length} from the tender${d.closing ? ' · closing ' + esc(d.closing) : ''}</small></div>${chipH('pass', n('pass') + ' met')}${chipH('missing', n('missing') + ' missing')}${chipH('review', n('review') + ' to review')}${LIVE.job_id ? officeLink(`/jobs/${LIVE.job_id}/evidence`, 'Evidence') : ''}</div><div class="card" style="padding:4px 20px">${d.rows.map(r => `<div class="item row"><div class="spacer"><strong>${esc(r.label || '')}</strong> <small class="muted">${esc(r.stage || '')}</small><br><small>${esc(r.text)}</small>${r.why ? `<br><small class="muted">${esc(r.why)}</small>` : ''}</div>${chipH(REQ_CHIP(r.status), String(r.status || '').replace(/_/g, ' '))}</div>`).join('')}</div>`;
}
async function formsPanel() {
  const d = await load('forms', `/api/v2/projects/${active.id}/forms`);
  const q = d.questions || [];
  const input = x => x.options?.length ? `<select data-q="${x.id}"><option value="">Choose…</option>${x.options.map(o => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join('')}</select>` : `<input data-q="${x.id}" placeholder="${esc(x.suggested || '')}">`;
  const FCHIP = s => ({ populated: 'pass', approved: 'pass', not_applicable: 'neutral', reserved_for_signature: 'autobonds', proposed: 'review', awaiting_decision: 'review', missing_evidence: 'missing', conflicting_evidence: 'fail' }[s] || 'review');
  return `${q.length ? `<div class="card" style="margin-bottom:16px"><h2>Studio needs your answers</h2><p class="muted">Only what Studio cannot know from your records or the tender.</p>${q.map(x => `<div class="field"><label>${esc(x.text)}</label>${input(x)}</div>`).join('')}<button class="primary" onclick="sendAnswers()">Save answers and continue</button></div>` : ''}<div class="toolbar"><h2 class="spacer" style="margin:0">Prescribed forms</h2>${d.job_id ? officeLink(`/jobs/${d.job_id}?tab=register`, 'Field register') : ''}</div>${(d.forms || []).map(f => `<div class="card" style="margin-bottom:12px"><h3>${esc(f.code)} · ${esc(f.title)}</h3>${f.fields.map(x => `<div class="item row"><span class="spacer"><small class="muted">${esc(x.label)}</small><br>${esc(x.value ?? '') || '<span class="muted">—</span>'}</span>${chipH(FCHIP(x.status), String(x.status).replace(/_/g, ' '))}</div>`).join('')}</div>`).join('') || '<div class="card"><p class="muted">Forms appear once the workspace is prepared.</p></div>'}`;
}
async function sendAnswers() {
  const a = {}; document.querySelectorAll('[data-q]').forEach(e => { if (e.value.trim()) a[e.dataset.q] = e.value.trim(); });
  if (!Object.keys(a).length) { toast('Answer at least one question', true); return; }
  try { await API.json(`/api/v2/projects/${active.id}/answers`, { answers: a }); CACHE = {}; toast('Saved — AutoCompile continues'); refresh(false); } catch (e) { fail(e); }
}
async function comPanel() {
  const d = await load('com', `/api/v2/projects/${active.id}/commercial`), r = d.run;
  if (!r) return `<div class="card"><h2>Commercial · QS</h2><p class="muted">${esc((LIVE.steps.find(x => x.key === 'pricing') || {}).detail || 'The BoQ is priced once the forms are prepared.')}</p>${d.job_id ? officeLink(`/jobs/${d.job_id}/qs`, 'Pricing workspace') : ''}</div>`;
  return `<div class="toolbar"><div class="spacer"><h2 style="margin:0">Commercial · QS</h2><small>Priced bill of quantities</small></div>${officeLink(`/jobs/${d.job_id}/qs`, 'Open the BoQ sheet')}</div><div class="kstats"><div class="kstat"><span>Status</span><b style="font-size:16px">${esc(r.status)}</b>${chipH(r.approved ? 'pass' : 'review', r.approved ? 'Approved' : 'Awaiting approval')}</div>${r.lines != null ? `<div class="kstat"><span>Lines priced</span><b>${r.lines - r.unpriced} / ${r.lines}</b>${r.unpriced ? chipH('fail', r.unpriced + ' unpriced') : chipH('pass', 'All priced')}</div>` : ''}<div class="kstat"><span>Priced total</span><b>${r.total_text ? (String(r.total_text).startsWith('KES') ? '' : 'KES ') + esc(r.total_text) : '—'}</b></div></div>${r.approved ? '' : '<div class="warn">Review the rates and approve the BoQ in the pricing workspace; Studio does not commit a price for you.</div>'}`;
}
async function techPanel() {
  const d = await load('tech', `/api/v2/projects/${active.id}/technical`);
  // CI10: the project organogram, drawn from the current nominations and commitments (no revision needed)
  const org = d.job_id ? `<div class="card"><div class="toolbar"><div class="spacer"><h2 style="margin:0">Project organogram</h2><small>Required positions · confirmed and provisional nominations · vacancies</small></div>${officeLink(`/jobs/${d.job_id}/organogram.pdf`, 'PDF')}${officeLink(`/jobs/${d.job_id}/technical?tab=organogram`, 'Open')}</div><div class="org-preview"><img src="/jobs/${d.job_id}/organogram.svg?ts=${Date.now()}" alt="Project organogram"></div></div>` : '';
  if (!d.revision) return `<div class="card"><h2>Technical proposal</h2><p class="muted">${esc((LIVE.steps.find(x => x.key === 'technical') || {}).detail || 'Drafted after the BoQ is priced and approved.')}</p>${d.job_id ? officeLink(`/jobs/${d.job_id}/technical`, 'Technical workspace') : ''}</div>${org}`;
  const b = d.findings.filter(f => f.severity === 'blocking').length;
  return `<div class="toolbar"><div class="spacer"><h2 style="margin:0">Technical proposal</h2><small>Revision ${d.revision} · ${d.packages} work packages</small></div>${officeLink(`/jobs/${d.job_id}/technical`, 'Open the programme')}</div><div class="kstats"><div class="kstat"><span>Programme</span><b>${d.working_days ?? '—'} working days</b>${d.contract_workdays ? chipH((d.working_days || 0) <= d.contract_workdays ? 'pass' : 'fail', 'of ' + d.contract_workdays + ' allowed') : chipH('review', 'Contract period not set')}<span>${esc(d.contract_period || '')}</span></div><div class="kstat"><span>Blocking findings</span><b>${b}</b>${chipH(d.state === 'approved' ? 'pass' : 'review', d.state === 'approved' ? 'Approved' : 'To approve')}</div></div><div class="card" style="padding:4px 20px">${d.findings.map(f => `<div class="item row"><span class="spacer">${esc(f.message)}</span>${chipH({ blocking: 'fail', warning: 'review' }[f.severity] || 'neutral', f.severity)}</div>`).join('') || '<p class="muted">No findings.</p>'}</div>`+org;
}
const SEV = s => ({ blocking: 'fail', exception: 'review', action: 'neutral' }[s] || 'neutral');
async function examPanel() {
  const d = await load('sub', `/api/v2/projects/${active.id}/submission`);
  if (!d.revision) return `<div class="card"><h2>Independent examiner</h2><p class="muted">The examiner runs when the working tender is composed.</p></div>`;
  const n = s => d.groups.filter(g => g.severity === s).length;
  return `<div class="toolbar"><div class="spacer"><h2 style="margin:0">Independent examiner</h2><small>Revision ${d.revision} · ${d.can_execute ? 'ready for final review' : 'not ready for final review yet'}</small></div>${chipH('fail', n('blocking') + ' blocking')}${chipH('review', n('exception') + ' to review')}${chipH('neutral', n('action') + ' actions')}</div><div class="card" style="padding:4px 20px">${d.groups.map(g => `<div class="item row"><div class="spacer"><strong>${esc(g.title)}</strong>${g.fields.length ? `<br><small class="muted">${esc(g.fields.join(' · '))}</small>` : ''}</div>${chipH(SEV(g.severity), g.severity)}${g.where ? `<button onclick="office('/jobs/${d.job_id}${g.where[1].startsWith('?') ? g.where[1] : g.where[1]}')">${esc(g.where[0])} ↗</button>` : ''}</div>`).join('') || '<p class="muted">No findings.</p>'}</div>`;
}
const SEC = { mandatory: 'Mandatory documents', qualification: 'Qualification', forms: 'Prescribed forms', evidence: 'Supporting evidence', technical: 'Technical proposal', pricing: 'Priced BoQ', security: 'Tender security' };
const SEC_DOMAIN = { mandatory: ['requirements', 'evidence', 'qualification'], qualification: ['qualification', 'financial'], forms: ['forms', 'execution'], evidence: ['evidence', 'attachment'], technical: ['technical'], pricing: ['pricing'], security: ['security'] };
async function subPanel() {
  const d = await load('sub', `/api/v2/projects/${active.id}/submission`);
  if (!d.revision) return `<div class="card"><h2>Your working tender</h2><p class="muted">${esc((LIVE.steps.find(x => x.key === 'submission') || {}).detail || 'Studio composes the working tender once the forms are prepared.')}</p></div>`;
  if (d.status !== 'compiled') return `<div class="card"><h2>Your working tender</h2><p class="muted">Revision ${d.revision}: ${esc(d.status)}${d.error ? ' — ' + esc(d.error) : ''}</p></div>`;
  const short = t => String(t || '').split(' — ')[0].slice(0, 70);
  const secs = d.sections.map(x => Object.assign({}, x, { title: short(x.title), full: x.title })), i = Math.min(active.page || 0, Math.max(0, secs.length - 1)), cur = secs[i];
  const status = s => { const f = d.findings.filter(x => (SEC_DOMAIN[s.kind] || []).includes(x.domain)); return s.placeholder ? ['missing', 'Missing document'] : f.some(x => x.severity === 'blocking') ? ['fail', 'Blocking'] : f.some(x => x.severity === 'exception') ? ['review', 'To resolve'] : ['pass', 'Ready']; };
  const st = secs.map(status), cnt = k => st.filter(x => x[0] === k).length;
  const pg = active.subpage && active.subpage.sec === i ? active.subpage.n : cur.page_from, z = active.zoom || .9;
  const vol = `volume-${String(cur.volume).padStart(2, '0')}.pdf`;
  const finds = d.findings.filter(x => (SEC_DOMAIN[cur.kind] || []).includes(x.domain));
  return `<div class="sub-head"><div class="spacer"><h2>Your working tender</h2><div class="sub-sum">${chipH('pass', cnt('pass') + ' ready')}${chipH('review', cnt('review') + ' to resolve')}${chipH('missing', cnt('missing') + ' missing')}${chipH('fail', cnt('fail') + ' blocking')}<span class="muted" style="font-size:13px;align-self:center">Draft revision ${d.revision} · ${d.volumes.reduce((a, v) => a + v.pages, 0)} pages</span></div></div><button onclick="Viewer.open({u:'/jobs/${d.job_id}/submission/${d.revision}/download/draft-${vol}',title:'Working draft'})">Download draft</button><button class="primary" onclick="goto('Examiner')">Review outstanding items</button></div>
  <div class="studio2"><div class="s2-rail"><div class="lbl"><span>Sections</span><span class="mono">${secs.length}</span></div>${secs.map((s, j) => `<button class="tn ${i === j ? 'on' : ''}" onclick="active.page=${j};active.subpage=null;fillPanel()"><div class="tn-frame"><img loading="lazy" src="/api/v2/projects/${active.id}/page/volume-${String(s.volume).padStart(2, '0')}.pdf/${s.page_from}.png?w=300" alt=""></div><div class="tn-cap"><span>${j + 1}. ${esc(s.title)}</span><span class="mk ${st[j][0]}"></span></div></button>`).join('')}</div>
  <div class="s2-canvas"><div class="s2-bar"><span class="sec">${esc(cur.title)}</span><span class="pos">p.${pg} · ${cur.page_from}–${cur.page_to}</span><div class="spacer"></div><button class="ib" onclick="active.zoom=Math.max(.5,(active.zoom||.9)-.1);fillPanel()" aria-label="Zoom out">−</button><span class="pos">${Math.round(z * 100)}%</span><button class="ib" onclick="active.zoom=Math.min(1.6,(active.zoom||.9)+.1);fillPanel()" aria-label="Zoom in">＋</button><button class="ib" onclick="subNav(${i},${pg - 1},${cur.page_from},${cur.page_to})" aria-label="Previous page">←</button><button class="ib" onclick="subNav(${i},${pg + 1},${cur.page_from},${cur.page_to})" aria-label="Next page">→</button></div><div class="s2-stage"><img class="realpg" style="width:${Math.round(600 * z)}px" src="/api/v2/projects/${active.id}/page/${vol}/${pg}.png?w=1000" alt="Page ${pg}"></div></div>
  <div class="s2-insp"><div><div class="row" style="justify-content:space-between;align-items:flex-start"><h3>${esc(cur.title)}</h3>${chipH(...st[i])}</div>${cur.full !== cur.title ? `<p class="muted" style="font-size:12px;margin:6px 0 0">${esc(cur.full)}</p>` : ''}<div class="s2-foot">${st.map(s => `<i class="${s[0]}"></i>`).join('')}</div></div><div class="grp"><div class="k">Part of</div><div class="src">▤ ${esc(SEC[cur.kind] || cur.kind)} · volume ${cur.volume}</div></div><div class="grp"><div class="k">Examiner findings</div>${finds.slice(0, 8).map(f => `<div class="fnd"><span class="mk ${SEV(f.severity)}"></span><div><b>${esc(f.severity)}</b><p>${esc(f.message)}</p></div></div>`).join('') || '<p class="muted" style="margin:0">Nothing to resolve in this part.</p>'}</div><div class="acts">${officeLink(`/jobs/${d.job_id}/submission?rid=${d.revision}`, 'Submission Studio')}${d.approved ? officeLink(`/jobs/${d.job_id}/submission/${d.revision}/execution`, 'Prepare for signing') : ''}</div></div></div>`;
}
function subNav(i, n, a, b) { if (n < a || n > b) { const secs = CACHE.sub.v.sections, j = n < a ? i - 1 : i + 1; if (j < 0 || j >= secs.length) return; active.page = j; active.subpage = { sec: j, n: n < a ? secs[j].page_to : secs[j].page_from }; } else active.subpage = { sec: i, n }; fillPanel(); }
async function execPanel() {
  const d = await load('sub', `/api/v2/projects/${active.id}/submission`);
  if (!d.revision) return `<div class="card"><h2>Execution</h2><p class="muted">Signing is prepared once the working tender is composed.</p></div>`;
  return `<div class="card"><h2>Prepare your tender for signing</h2><p class="muted">Studio reads where the tender must be signed, stamped, initialled, witnessed or certified. The authorised signatory authorises; nothing is applied because it is stored.</p>${d.execution.map(q => `<div class="item row"><span class="spacer"><strong>${esc(q.label)}</strong><br><small class="muted">tender page ${q.page}</small></span>${chipH(['commissioner', 'certified_copy', 'witness'].includes(q.key) ? 'review' : 'neutral', ['commissioner', 'certified_copy', 'witness'].includes(q.key) ? 'Executed outside Studio' : 'Signing')}</div>`).join('') || '<p class="muted">No specific execution instructions read from the tender; the forms\' own signature and stamp lines apply.</p>'}<div class="toolbar" style="margin-top:14px">${d.approved ? officeLink(`/jobs/${d.job_id}/submission/${d.revision}/execution`, 'Open execution mode') : `<span class="muted">The consolidated review comes first: ${d.can_execute ? 'approve the execution copy in Submission Studio.' : 'resolve the examiner\'s findings, then approve the execution copy.'}</span>`}${officeLink(`/jobs/${d.job_id}/submission?rid=${d.revision}`, 'Submission Studio')}</div></div>`;
}
async function instrPanel() {
  const i = LIVE.intake || {};
  return `<div class="card"><h2>Your instructions</h2><div class="kv2">${[['Bidding', i.mode], ['Partner', i.partner], ['Signatory', i.signatory], ['Pending litigation', i.declaration], ['Studio prepares', { complete: 'Complete tender response', qualify: 'Check whether we qualify', price: 'Price the BoQ', technical: 'Technical proposal' }[LIVE.scope]]].filter(x => x[1]).map(([k, v]) => `<div class="item row"><span class="muted spacer">${k}</span><strong>${esc(v)}</strong></div>`).join('')}</div><h3 style="margin-top:18px">Further instructions</h3>${LIVE.messages.map(m => `<div class="item">${esc(m.text)}<br><small class="muted">${esc(m.by || '')}</small></div>`).join('') || '<p class="muted">None.</p>'}</div>`;
}

/* ---------------------------------------------------------------- the office: the real back office in the frame */
pushOffice = () => {}; pullOffice = () => {};
office = function (path) {
  closeModal(); stopPoll(); inOffice = true;
  $('app').hidden = true; const f = $('officeFrame'); f.hidden = false;
  $('modeStudio').classList.remove('selected'); $('modeOffice').classList.add('selected'); $('crumb').textContent = 'Your office';
  const target = typeof path === 'string' ? path : '/office';
  if (f.getAttribute('src') !== target) f.setAttribute('src', target);
};
{
  const _studio = showStudio;
  showStudio = function () { inOffice = false; $('officeFrame').hidden = true; $('app').hidden = false; $('modeStudio').classList.add('selected'); $('modeOffice').classList.remove('selected'); loadMe().then(() => { if (view === 'project' && active) refresh(false); else if (view === 'wizard') wizard(); else originalHome(); }).catch(fail); };
}
companyList = function () {
  stopPoll(); view = 'companies';
  render(`<div class="shell"><div class="toolbar"><h1 class="spacer">My companies</h1><button onclick="addCompany()">Add company</button></div><p class="muted">Each legal company keeps its own records, people, stamps and signatures, reused across every tender.</p><div class="card" style="padding:4px 20px">${COS.map(c => `<div class="item row"><div class="spacer"><strong>${esc(c.name)}</strong><br><small>${c.facts} facts · ${c.documents} documents</small></div><button onclick="office('/companies/${c.id}')">Company Master ↗</button><button onclick="office('/companies/${c.id}/people')">Personnel & CVs ↗</button><button onclick="office('/companies/${c.id}/execution')">Stamps & signatures ↗</button></div>`).join('') || '<p class="muted">No companies yet.</p>'}</div></div>`, 'Companies');
};
addCompany = function () {
  modal(`<h2>Add a bidding company</h2><div class="field"><label>Legal company name</label><input id="newco"></div><div class="drop">Company profile or individual documents (optional)<input type="file" id="newcoFiles" multiple></div><div class="row"><button onclick="closeModal()">Cancel</button><div class="spacer"></div><button class="primary" onclick="createCompany()">Create company</button></div>`);
};
async function createCompany() {
  const n = $('newco').value.trim(); if (!n) { toast('Enter the legal name', true); return; }
  const fd = new FormData(); fd.append('name', n); [...$('newcoFiles').files].forEach(f => fd.append('files', f, f.name));
  try { await API.form('/api/v2/companies', fd); closeModal(); await loadMe(); companyList(); toast('Company created — Studio is reading its documents'); } catch (e) { fail(e); }
}
inbox = async function () {
  stopPoll(); view = 'inbox';
  render(`<div class="shell"><h1>Action centre</h1><p class="muted">Everything waiting for you, across every company and tender.</p><div class="card" id="acts"><p class="muted">Loading…</p></div></div>`, 'Actions');
  try {
    const a = await API.get('/api/v2/actions');
    $('acts').innerHTML = a.map(x => `<div class="item row"><div class="spacer"><strong>${esc(x.title)}</strong><br><small>${esc(x.item)}</small></div>${chipH({ approval: 'autobonds', decision: 'review', info: 'missing' }[x.kind] || 'neutral', { approval: 'Approval', decision: 'Decision', info: 'Information' }[x.kind] || x.kind)}<button onclick="${x.url ? `office('${x.url}')` : `openProject(${x.project})`}">Resolve</button></div>`).join('') || '<p class="muted">Nothing waiting for you.</p>';
    decorate($('acts'));
  } catch (e) { fail(e); }
};
library = () => office('/rate-books');
showOrg = () => office('/organisation');
opportunities = function () {
  stopPoll(); view = 'opportunities';
  render(`<div class="shell"><h1>Opportunities</h1><p class="muted">Live tender listings and published awards are not connected on this installation yet.</p><div class="card"><h3>Have a tender already?</h3><p class="muted">Add its documents and Studio prepares the response.</p><button class="primary" onclick="startWizard()">Prepare a tender →</button></div></div>`, 'Opportunities');
};
readiness = () => office('/companies');

/* ---------------------------------------------------------------- start */
async function boot() {
  try {
    const s = await API.get('/api/v2/session');
    if (s.signed_in) { await loadMe(); enterApp(); return; }
  } catch (e) { /* fall through to the landing page */ }
  landing();
}

/* ---------------------------------------------------------------- build 7: Your Office modules, deep links, viewer */
companyList = () => office('/companies');
inbox = () => office('/actions');
opportunities = () => office('/opportunities');
readiness = () => office('/companies');
{
  const _office = office;
  office = function (path) {
    _office(path);
    const target = typeof path === 'string' ? path : '/office';
    try { history.replaceState(null, '', '#office=' + encodeURIComponent(target)); } catch (e) { /* ignore */ }
  };
  const f = document.getElementById('officeFrame');
  if (f) f.addEventListener('load', () => {
    try { const p = f.contentWindow.location.pathname + f.contentWindow.location.search; if (inOffice && p && p !== 'blank') history.replaceState(null, '', '#office=' + encodeURIComponent(p)); } catch (e) { /* cross-origin: ignore */ }
  });
  const _studio2 = showStudio;
  showStudio = function () { try { history.replaceState(null, '', location.pathname); } catch (e) { /* ignore */ } _studio2(); };
}
{
  const _enter = enterApp;
  enterApp = function () {
    _enter();
    const h = decodeURIComponent(location.hash || '');
    let m;
    if ((m = h.match(/^#office=(\/[^#]*)$/))) office(m[1]);
    else if ((m = h.match(/^#project=(\d+)/))) openProject(+m[1]);
    else if (h.startsWith('#new')) startWizard();
  };
}
