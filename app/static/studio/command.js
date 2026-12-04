/* AutoBonds Studio — UX07 Agent Command Centre.
   The project experience: a persistent AutoCompile panel (the story of the work, the instruction composer) beside four
   destinations - Workspace, Activity, Decisions, Deliverables. Everything shown comes from /api/v2/projects/{id}/command
   (the read model over the real tasks, records and documents) and /readiness (UX03); every action goes through the
   existing endpoints. No simulated counters: elapsed times are computed from the tasks' recorded start times against
   the server's clock, so they survive refreshes and navigation and stop when the operation stops. */
'use strict';
let CC = null, CCR = null, CC_AT = 0, CC_SKEW = 0, CC_TAB = 'Workspace', CC_AGENT = '', CC_SIDE = true, CC_DOC = null, CC_RT = 0;
try { CC_SIDE = localStorage.getItem('studio.cc.side') !== '0'; } catch (e) { /* default open */ }
const CC_DEST = ['Workspace', 'Activity', 'Decisions', 'Deliverables'];
const ccNow = () => Date.now() - CC_SKEW;
const ccSecs = iso => iso ? Math.max(0, Math.floor((ccNow() - Date.parse(iso)) / 1000)) : 0;
const ccDur = n => n == null ? '—' : n < 60 ? `${n}s` : n < 3600 ? `${Math.floor(n / 60)}m ${String(n % 60).padStart(2, '0')}s` : `${Math.floor(n / 3600)}h ${String(Math.floor(n % 3600 / 60)).padStart(2, '0')}m`;
const ccWave = () => `<span class="cc-wave" aria-hidden="true">${'<i></i>'.repeat(12)}</span>`;
const ccTime = iso => { try { return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); } catch (e) { return ''; } };
const CC_TONE = { processing: 'live', queued: 'quiet', waiting: 'quiet', needs_customer: 'attn', needs_review: 'attn', failed: 'err', completed: 'done', not_applicable: 'na' };
const CC_STATE = { processing: 'Thinking · processing', queued: 'Queued', waiting: 'Waiting for dependencies', needs_customer: 'Needs you', needs_review: 'Needs specialist review', failed: 'Interrupted', completed: 'Completed', not_applicable: 'Not needed' };
const CC_KIND = { decision: ['Customer decision', 'attn'], evidence: ['Information needed', 'attn'], review: ['Professional review', 'attn'], system: ['Studio recovery', 'err'] };
const CC_PRIO = { operation: 'Blocks a processing step', release: 'Blocks final release', review: 'Professional review', recovery: 'System recovery', optional: 'Optional improvement' };

/* ------------------------------------------------------------------ entering a project */
openProject = async function (id) {
  if (inOffice) showStudio();
  stopPoll(); view = 'project'; CACHE = {};
  active = { id, notes: {}, docs: {}, page: 0, answers: {} };
  CC = null; CCR = null; CC_RT = 0; CC_AGENT = ''; CC_DOC = null; CC_TAB = 'Workspace';
  render(`<div class="cc-shell${CC_SIDE ? '' : ' collapsed'}" id="ccShell"><aside class="cc-side" aria-label="AutoCompile activity"><div class="cc-sidehead"><div class="row"><button class="cc-toggle" onclick="ccSide()" aria-label="Show or hide the activity panel" aria-expanded="${CC_SIDE}">☰</button><h2>✧ AutoCompile</h2><span class="spacer"></span><small id="ccCount"></small></div><div class="cc-progress"><i id="ccProg"></i></div><small id="ccStatus" class="muted">Loading…</small></div><div class="cc-feed" id="ccFeed" aria-live="polite"></div><div class="cc-composer"><label class="sr" for="ccInstr">Instruction for Studio</label><textarea id="ccInstr" rows="2" placeholder="Give Studio an instruction…"></textarea><div class="row"><button onclick="ccIntake()">＋ Documents</button><span class="spacer"></span><button class="primary" onclick="ccInstruct()">Send ↑</button></div><small class="muted">Instructions and activity stay with this project.</small></div></aside><main class="cc-main" id="ccMain"><div class="cc-loading card"><p class="muted">Opening your project…</p></div></main></div>`, 'Project');
  await ccRefresh(true);
};
refresh = function () { return ccRefresh(false); };
workspace = function () { ccPaint(); };
goto = function (t) { const map = { Progress: 'Workspace', Submission: 'Deliverables', Examiner: 'Decisions', Forms: 'Decisions', Requirements: 'Decisions', Commercial: 'Deliverables', Technical: 'Deliverables' }; ccNav(map[t] || (CC_DEST.includes(t) ? t : 'Workspace')); };
function ccSide() { CC_SIDE = !CC_SIDE; try { localStorage.setItem('studio.cc.side', CC_SIDE ? '1' : '0'); } catch (e) { /* not kept */ } const sh = $('ccShell'); if (sh) sh.classList.toggle('collapsed', !CC_SIDE); }
function ccNav(t) { CC_TAB = t; CC_DOC = null; ccPaint(true); const m = $('ccMain'); if (m) m.scrollIntoView({ block: 'start' }); }

async function ccRefresh(first) {
  if (view !== 'project' || !active) return;
  const id = active.id;
  clearTimeout(POLL);
  try {
    const t0 = Date.now(), v = await API.get(`/api/v2/projects/${id}/command`);
    if (!active || active.id !== id || view !== 'project') return;
    CC_SKEW = Date.now() - Date.parse(v.now) - Math.round((Date.now() - t0) / 2);
    CC = v; CC_AT = Date.now();
    Object.assign(active, { title: v.project.title, company: v.project.company, job_id: v.project.job_id });
    LIVE = { id: v.project.id, title: v.project.title, company: v.project.company, status: v.project.status, steps: [], needs: [], messages: v.messages, tender: { status: v.project.tender_status }, intake: {}, scope: v.project.scope };
    if (first || !CCR || Date.now() - CC_RT > 20000) ccReadiness();
    ccPaint(first);
    if (typeof dxLoad === 'function') dxLoad(first);
  } catch (e) { if (first) $('ccMain').innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
  const busy = CC && CC.mode.processing;
  POLL = setTimeout(() => ccRefresh(false), busy ? 3000 : 15000);
}
async function ccReadiness() {
  CC_RT = Date.now();
  try { CCR = await API.get(`/api/v2/projects/${active.id}/readiness`); } catch (e) { CCR = { state: 'unavailable', note: e.message }; }
  ccPaint(false);
}

/* ------------------------------------------------------------------ painting (never while the customer is typing) */
function ccPaint(force) {
  if (!CC || view !== 'project') return;
  ccSidePaint();
  const main = $('ccMain'); if (!main) return;
  const typing = document.activeElement && main.contains(document.activeElement) && document.activeElement.matches('input,textarea,select');
  if (typing && !force) { ccTick(); return; }
  const y = window.scrollY;
  main.innerHTML = ccHead() + `<div id="ccBody">${{ Workspace: ccWorkspace, Activity: ccActivity, Decisions: ccDecisions, Deliverables: ccDeliverables }[CC_TAB]()}</div>`;
  if (!force) window.scrollTo(0, y);
  if (CC_DOC) ccDocPaint();
  ccTick();
}
function ccSidePaint() {
  const p = CC.progress, feed = $('ccFeed'); if (!feed) return;
  $('ccCount').textContent = `${p.done} / ${p.total} steps`;
  $('ccProg').style.width = `${Math.round(100 * p.done / Math.max(1, p.total))}%`;
  $('ccStatus').textContent = CC.mode.processing ? `${CC.strip.active ? CC.strip.active + (CC.strip.active === 1 ? ' agent' : ' agents') : 'Agents'} working · dependencies respected` : CC.draft.state === 'available' ? 'Working draft available · review required' : { needs_you: 'Waiting for you', paused: 'Paused', ready: 'Working draft ready' }[CC.project.status] || 'Up to date';
  const atEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40, top = feed.scrollTop, n = CC.narrative.length;
  if (feed.dataset.n === String(n) && feed.dataset.last === (CC.narrative[n - 1] || {}).at) return;   // nothing new: never disturb the reader
  feed.innerHTML = n ? CC.narrative.map(e => `<div class="cc-event ${e.tone}"><time>${esc(e.agent)} · ${ccTime(e.at)}</time><h3>${esc(e.title)}</h3>${e.detail ? `<p>${esc(e.detail)}</p>` : ''}</div>`).join('') : '<p class="muted">Studio\'s agents report here as they work. Activity stays visible while you review the workspace.</p>';
  feed.dataset.n = n; feed.dataset.last = (CC.narrative[n - 1] || {}).at || '';
  feed.scrollTop = atEnd ? feed.scrollHeight : top;   // follow new events only when the reader is already at the newest
}
function ccHead() {
  const p = CC.project, nd = CC.decisions.filter(d => d.priority !== 'optional').length, dl = CC.deliverables.length;
  const pill = CC.mode.processing ? ['live', 'Preparing'] : CC.decisions.length ? ['attn', 'Needs attention'] : CC.draft.state === 'available' ? ['done', 'Working draft ready'] : ['quiet', { paused: 'Paused' }[p.status] || 'Up to date'];
  return `<div class="cc-project"><div class="row"><span class="eyebrow"><a class="link" onclick="portfolio()">Your projects</a> / Preparation</span><span class="spacer"></span><span class="cc-pill ${pill[0]}">${pill[1]}</span><button onclick="office('/jobs/${p.job_id || ''}')" ${p.job_id ? '' : 'disabled'}>Your Office ↗</button></div><h1>${esc(p.title)}</h1><p class="muted">${esc(p.company)}${p.reference ? ' · ' + esc(p.reference) : ''}</p></div><nav class="cc-nav" aria-label="Studio destinations">${CC_DEST.map(t => `<button class="${CC_TAB === t ? 'active' : ''}" aria-current="${CC_TAB === t ? 'page' : 'false'}" onclick="ccNav('${t}')">${t}${t === 'Decisions' && nd ? ` <span class="cc-count">${nd}</span>` : t === 'Deliverables' && dl ? ` <span class="cc-count quiet">${dl}</span>` : ''}</button>`).join('')}</nav>`;
}

/* ------------------------------------------------------------------ the live thinking strip (main workspace only) */
function ccStrip() {
  const s = CC.strip; if (!s.active) return '';
  return `<section class="cc-strip" aria-label="Agents thinking"><div class="row"><span class="cc-orb" aria-hidden="true"></span><b>Agents thinking</b><small>${s.active} active</small><span class="spacer"></span><span class="cc-elapsed" data-since="${s.since || ''}">—</span>${ccWave()}</div><div class="cc-strip-items">${s.agents.map(a => `<button onclick="ccAgent('${a.key}')"><b>${esc(a.name)}</b><span class="cc-elapsed" data-since="${a.started_at || ''}">—</span><small>${esc(a.operation)}</small></button>`).join('')}</div></section>`;
}

/* ------------------------------------------------------------------ Workspace */
function ccWorkspace() {
  const d = CC.draft, f = CC.facts, done = d.state === 'available' || d.state === 'outdated';
  const sub = CC.deliverables.find(x => x.key === 'submission');
  const urgent = CC.decisions.filter(x => ['operation', 'release', 'recovery'].includes(x.priority)).slice(0, 5);
  const pricedLines = f.commercial && f.commercial.priced != null ? f.commercial.priced : null;
  const briefing = done ? `<section class="cc-hero"><div class="row">${sub && sub.cover ? `<button class="cc-cover" onclick="ccPreview('submission')" aria-label="Preview the working draft"><img src="${sub.cover}" alt="First page of the working draft"></button>` : ''}<div class="spacer"><div class="eyebrow ok">✓ Working draft prepared${d.state === 'outdated' ? ' · outdated' : ''}</div><h2>Your tender is taking shape.</h2><p>I've prepared ${f.commercial || f.technical ? 'your commercial and technical documents and ' : ''}a working draft from what you have supplied. ${CC.decisions.length ? 'The items below need attention before you can finalise your tender.' : 'Review it before you finalise.'}</p></div></div><div class="cc-stats"><div><strong>${d.pages}</strong><small>Pages prepared</small></div>${pricedLines != null ? `<div><strong>${pricedLines}</strong><small>BoQ lines priced</small></div>` : ''}${f.technical ? `<div><strong>${f.technical.packages}</strong><small>Work packages</small></div>` : ''}<div><strong>${f.draft ? f.draft.sections : '—'}</strong><small>Sections</small></div></div><div class="controls"><button class="primary" onclick="ccPreview('submission')">Review your working draft →</button>${sub && sub.preview ? `<a class="btn" href="${sub.preview.u}" download>Download</a>` : ''}<button onclick="ccNav('Deliverables')">All deliverables</button></div><p class="cc-note">${esc(d.note)}</p></section>`
    : `<section class="cc-brief"><div class="eyebrow ok">✧ Studio's briefing</div><h2>${esc(ccHeadline())}</h2>${ccBriefing()}</section>`;
  const attention = urgent.length ? `<section class="cc-attn" aria-label="Needs your attention"><div class="eyebrow attn">${done ? 'Before you finalise' : 'Attention · while agents work'}</div><h2>${done ? 'These items need attention before final release.' : 'I need a few things from you.'}</h2><p class="muted">${done ? 'Your working draft stays available while you resolve them.' : 'You can respond here without interrupting the agents that do not depend on it.'}</p>${urgent.map(ccPriority).join('')}<div class="controls"><button onclick="ccNav('Decisions')">All decisions and findings (${CC.decisions.length})</button></div></section>` : '';
  const agents = CC.agents.filter(a => a.state !== 'not_applicable'), na = CC.agents.filter(a => a.state === 'not_applicable');
  return `${ccStrip()}${briefing}${ccTrio()}${attention}${ccCommercial(true)}<h2 class="cc-section">${done && !CC.mode.processing ? 'Agent outcomes' : 'Your agents at work'}</h2>${ccGrid(agents)}${na.length ? `<p class="muted cc-na">Not needed for this preparation: ${na.map(a => esc(a.name)).join(', ')}.</p>` : ''}${ccDetail()}<h2 class="cc-section">Deliverables</h2>${ccOutputs(true)}`;
}
function ccHeadline() {
  const f = CC.facts, live = CC.strip.active;
  if (!f.tender.files) return 'Let\'s prepare your tender.';
  if (!f.tender.read) return 'I\'m examining your documents.';
  if (f.tender.read && !f.tender.instructions) return 'I\'m preparing what your documents allow.';
  if (live) return 'I\'m coordinating your preparation.';
  return CC.decisions.length ? 'Here is where your tender stands.' : 'Your preparation is up to date.';
}
function ccBriefing() {
  const f = CC.facts, r = CCR || {}, el = r.eligibility || {}, bits = [];
  bits.push(f.tender.read ? (f.tender.instructions ? `I've read ${f.tender.pages} pages of the tender: ${f.tender.forms} prescribed form(s) for you${f.tender.reference ? ' (' + esc(f.tender.reference) + ')' : ''}.` : `I've read ${f.tender.pages} pages: a bill of quantities, but not the tender's instructions or forms.`) : f.tender.files ? `I'm reading ${f.tender.files} tender file(s).` : 'Add the tender documents to begin.');
  bits.push(f.company.facts ? `I hold ${f.company.facts} records about ${esc(CC.project.company)} (${f.company.domains} of ${f.company.domain_total} kinds of information).` : `I have only ${esc(CC.project.company)}'s name so far: every document you add fills more of the tender.`);
  if (r.state === 'assessed' && r.requirements && !['needs_tender_info', 'not_assessed'].includes(el.state)) bits.push(`${r.satisfied_count} of ${r.requirements} requirement(s) already satisfied; ${r.missing_count} still need you.`);
  else if (r.state === 'assessed') bits.push(el.state === 'needs_tender_info' ? 'Eligibility waits for the main tender document; pricing can go ahead.' : 'Eligibility has not been assessed yet.');
  const next = (r.next || [])[0];
  return `<p>${bits.join(' ')}</p>${next ? `<p class="cc-next"><b>Most valuable next:</b> ${esc(next.what)} <span class="muted">— ${esc(next.why)}</span></p>` : ''}<div class="controls">${!f.tender.read || !f.tender.instructions ? '<button onclick="ccIntake(\'main_tender\')">＋ Add the main tender</button>' : ''}<button onclick="ccIntake()">＋ Add documents</button>${r.compile && r.compile.ready && !CC.mode.processing ? '<button onclick="ccCompile()">Compile a working draft now</button>' : ''}</div>`;
}
function ccTrio() {
  const r = CCR || {}, el = r.eligibility || {}, d = CC.draft, rel = CC.release;
  const elState = r.state === 'assessed' ? el.state : r.state === 'assessing' ? 'assessing' : 'not_assessed';
  const elLabel = r.state === 'assessed' ? el.label : r.state === 'assessing' ? 'Assessment underway' : 'Not assessed';
  const tone = { met: 'ok', no_mandatory_criteria: 'ok', outstanding: 'attn', needs_tender_info: 'attn', assessing: 'quiet', not_assessed: 'attn', ineligible: 'err' }[elState] || 'attn';
  const dt = { available: 'ok', outdated: 'attn', compiling: 'live', failed: 'err', none: 'quiet' }[d.state] || 'quiet';
  return `<section class="cc-trio card" aria-label="Readiness"><div><div class="eyebrow">Working draft</div><b class="${dt}">${esc(d.label)}</b><small>${d.state === 'none' ? 'Never gated on completeness' : 'Provisional, not a submission'}</small></div><div><div class="eyebrow">Eligibility to bid</div><b class="${tone}">${esc(elLabel)}</b><small>${esc((r.state === 'assessed' ? el.note : r.note) || '')}</small></div><div><div class="eyebrow">Final release</div><b class="${rel.state === 'blocked' ? 'err' : 'ok'}">${rel.state === 'blocked' ? '🔒 ' : ''}${esc(rel.label)}</b><small>${esc(rel.note)}</small></div></section>`;
}

/* ------------------------------------------------------------------ the agents */
function ccGrid(list) { return `<div class="cc-grid">${list.map(ccCard).join('')}</div>`; }
function ccCard(a) {
  if (a.key === 'market') return ccMarketCard(a);
  const tone = CC_TONE[a.state] || 'quiet', live = a.state === 'processing', sel = CC_AGENT === a.key ? ' selected' : '';
  const t = a.timing || {}, took = t.run_seconds != null && !live ? ` · took ${ccDur(t.run_seconds)}` : '';
  const prog = a.progress && a.progress.total ? `<div class="cc-bar" role="progressbar" aria-valuemin="0" aria-valuemax="${a.progress.total}" aria-valuenow="${a.progress.done}"><i style="width:${Math.min(100, 100 * a.progress.done / a.progress.total)}%"></i></div><small class="muted">${a.progress.done} of ${a.progress.total}</small>` : '';
  const head = `<div class="row"><span class="cc-glyph" aria-hidden="true">${a.glyph}</span><h3>${esc(a.name)} agent</h3><span class="spacer"></span>${live ? '<span class="cc-orb" aria-hidden="true"></span>' : '<small aria-hidden="true">⌄</small>'}</div><div class="row cc-st"><span class="${tone}">● ${CC_STATE[a.state] || a.state}</span><span class="spacer"></span>${live ? `<span class="cc-elapsed big" data-since="${t.started_at || ''}">—</span>` : a.state === 'queued' && t.queued_at ? `<span class="cc-elapsed" data-since="${t.queued_at}">—</span>` : ''}</div>`;
  let body;
  if (live) body = `<div class="cc-thinking">${esc(a.operation)}</div>${ccWave()}${prog}${a.findings.length ? `<ul class="cc-finds">${a.findings.slice(0, 3).map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}<small class="muted">${a.events} event(s) recorded${t.previous_attempts && t.previous_attempts.length ? ` · attempt ${t.previous_attempts.length + 1}` : ''}</small>`;
  else if (a.state === 'failed') body = `<p>${esc(a.operation)}</p>${a.interrupted ? `<p class="muted">${esc(a.interrupted)}</p>` : ''}${a.task_id && a.recover ? `<button onclick="event.stopPropagation();ccRetry(${a.task_id})">${a.provider ? 'Try again once the service is restored' : 'Try again'}</button>` : ''}`;
  else if (a.state === 'waiting' || a.state === 'queued') body = `<p class="muted">${a.state === 'queued' ? esc(a.operation || 'Waiting for the worker to start') : 'Waiting for ' + esc(a.waiting_for || 'earlier steps')}</p>${a.metric ? `<div class="cc-metric">${esc(a.metric)}</div><p class="muted">${esc(a.metric_label)}</p>` : ''}`;
  else if (a.state === 'needs_customer' || a.state === 'needs_review') body = `${a.metric ? `<div class="cc-metric">${esc(a.metric)}</div><p class="muted">${esc(a.metric_label)}</p>` : ''}<p>${esc(a.operation)}</p><button onclick="event.stopPropagation();ccNav('Decisions')">${a.state === 'needs_review' ? 'Review' : 'Respond'}</button>`;
  else body = `<div class="cc-metric">${esc(a.metric || '—')}</div><p class="muted">${esc(a.metric_label || '')}</p><p>${esc(a.outcome || '')}${took}</p>`;
  return `<article tabindex="0" role="button" aria-expanded="${CC_AGENT === a.key}" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();ccAgent('${a.key}')}" onclick="ccAgent('${a.key}')" class="card cc-agent ${tone}${sel}">${head}${body}</article>`;
}
function ccAgent(k) { CC_AGENT = CC_AGENT === k ? '' : k; if (CC_TAB === 'Decisions' || CC_TAB === 'Deliverables') CC_TAB = 'Workspace'; ccPaint(true); const el = $('ccDetail'); if (el) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
function ccDetail() {
  if (!CC_AGENT) return '';
  const a = CC.agents.find(x => x.key === CC_AGENT); if (!a) return '';
  const ev = CC.narrative.filter(e => e.agent === a.name), t = a.timing || {};
  return `<section class="card cc-detail" id="ccDetail"><div class="row"><h3>${esc(a.name)} · processing detail</h3><span class="spacer"></span><small class="muted">Observable engine events</small><button onclick="ccAgent('${a.key}')">Close</button></div><div class="cc-kv">${t.queued_at ? `<span>Queued ${ccTime(t.queued_at)}${t.queue_seconds != null ? ' · waited ' + ccDur(t.queue_seconds) : ''}</span>` : ''}${t.started_at ? `<span>Started ${ccTime(t.started_at)}</span>` : ''}${t.run_seconds != null && a.state !== 'processing' ? `<span>Ran ${ccDur(t.run_seconds)}</span>` : ''}${(t.previous_attempts || []).map(x => `<span class="err">Attempt ${x.n}: ${ccDur(x.seconds)} · ${x.outcome === 'provider_unavailable' ? 'service unavailable' : x.outcome}</span>`).join('')}</div>${a.subops ? `<div class="cc-subops">${a.subops.map(o => `<div class="cc-subop"><span class="${o.running ? 'live' : o.started_at ? 'ok' : 'quiet'}">${o.running ? '●' : o.started_at ? '✓' : '○'}</span><b>${esc(o.name)}</b><small>${esc(o.detail)}</small><span class="cc-elapsed"${o.running && o.started_at ? ` data-since="${o.started_at}"` : ''}>${o.running ? '—' : o.seconds != null ? ccDur(o.seconds) : ''}</span></div>`).join('')}</div>` : ''}${a.findings.length ? `<ul class="cc-finds">${a.findings.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}${ev.length ? ev.map(e => `<div class="cc-step"><span class="${e.tone === 'fail' ? 'err' : e.tone === 'pending' ? 'attn' : 'ok'}">${e.tone === 'fail' ? '!' : e.tone === 'live' ? '…' : '✓'}</span> <b>${esc(e.title)}</b> <small class="muted">${ccTime(e.at)}</small>${e.detail ? `<p class="muted">${esc(e.detail)}</p>` : ''}</div>`).join('') : '<p class="muted">No processing events yet.</p>'}</section>`;
}

/* ------------------------------------------------------------------ Activity */
function ccActivity() {
  const ops = CC.agents.filter(a => a.timing);
  return `${ccStrip()}<h2 class="cc-section">Agent execution</h2>${ccGrid(CC.agents.filter(a => a.state !== 'not_applicable'))}${ccDetail()}<section class="card"><h3>Operations and timings</h3><p class="muted">Real times from the work Studio's worker recorded: time queued, time running, earlier attempts.</p><div class="cc-table" role="table">${ops.length ? ops.map(a => { const t = a.timing; return `<div class="cc-tr" role="row"><b role="cell">${esc(a.name)}</b><span role="cell" class="${CC_TONE[a.state]}">${CC_STATE[a.state]}</span><span role="cell">${t.queue_seconds != null ? 'queued ' + ccDur(t.queue_seconds) : ''}</span><span role="cell">${a.state === 'processing' ? `running <span class="cc-elapsed" data-since="${t.started_at}">—</span>` : t.run_seconds != null ? 'ran ' + ccDur(t.run_seconds) : ''}</span><span role="cell">${(t.previous_attempts || []).length ? (t.previous_attempts.length + ' earlier attempt(s): ' + t.previous_attempts.map(x => ccDur(x.seconds)).join(', ')) : ''}</span></div>`; }).join('') : '<p class="muted">No operations yet.</p>'}</div></section><section class="card"><h3>Project event history</h3>${CC.narrative.slice().reverse().map(e => `<div class="cc-step"><small class="muted">${esc(e.agent)} · ${new Date(e.at).toLocaleString()}</small><div><b>${esc(e.title)}</b></div>${e.detail ? `<p class="muted">${esc(e.detail)}</p>` : ''}</div>`).join('') || '<p class="muted">Nothing recorded yet.</p>'}</section>`;
}

/* ------------------------------------------------------------------ Decisions */
function ccAllDecisions() {
  const out = CC.decisions.slice(), r = CCR || {};
  (r.missing || []).forEach(m => { const k = 'req:' + m.label; if (!out.some(d => d.key === k)) out.push({ key: k, kind: 'evidence', priority: 'release', title: `${m.label}: ${m.short || m.text}${m.short && m.short.length < (m.text || '').length ? '…' : ''}`, why: `${m.text}${(m.needs || []).length ? ' — ' + m.needs.map(n => n.what + (n.why ? ' (' + n.why + ')' : '')).join('; ') : ''}`, agent: 'Company Intelligence', action: { type: 'upload', target: 'company_evidence' } }); });
  return out;
}
function ccDecisions() {
  const all = ccAllDecisions(), groups = ['decision', 'evidence', 'review', 'system'];
  if (!all.length) return `<h2 class="cc-section">Decisions and outstanding information</h2><div class="card"><p class="muted">Nothing needs you right now. Studio lists here every decision, document, review or recovery it needs, as soon as it needs it.</p></div>`;
  const typed = typeof dxGroups === 'function' && CCD && CCD_PID === active.id;
  return `<h2 class="cc-section">Decisions and outstanding information</h2><p class="muted">Customer decisions and information requests are kept apart from professional reviews and from Studio's own processing issues, which are never yours to solve. Complete diagnostics stay in Your Office.</p>${groups.map(g => { const list = all.filter(d => d.kind === g && !(typed && g === 'decision' && ccAsk(d))); const head = typed && g === 'decision' ? dxGroups() : ''; return list.length || head ? `<h3 class="cc-sub ${CC_KIND[g][1]}">${CC_KIND[g][0]} <span class="cc-count quiet">${list.length + (typed && g === 'decision' ? CCD.open : 0)}</span></h3>${head}${list.length ? `<div class="cc-actions">${list.map(ccDecisionCard).join('')}</div>` : ''}` : ''; }).join('')}`;
}
const ccAsk = d => d.action.type === 'answer' || d.action.type === 'decision';
function ccTyped(d) { const c = d.action.type === 'decision' && typeof dxFind === 'function' ? dxFind(d.action.key) : null; return c ? dxControl(c) : d.action.legal ? '<p class="muted"><small>Loading the declaration…</small></p>' : ccAnswerControl(d); }
function ccWhy(d) { const w = d.why || ''; return w.length > 220 ? `<details class="dx-why"><summary>${esc(w.slice(0, 200))}…</summary><p>${esc(w)}</p></details>` : esc(w); }
function ccPriority(d) { return `<div class="cc-priority"><div><b class="${CC_KIND[d.kind][1]}">${esc(d.title)}</b><small>${esc(CC_PRIO[d.priority] || '')}${d.why && !ccAsk(d) ? ' · ' : ''}</small>${d.why && !ccAsk(d) ? `<small>${ccWhy(d)}</small>` : ''}${ccAsk(d) ? ccTyped(d) : ''}</div>${!ccAsk(d) ? ccActionButton(d) : ''}</div>`; }
function ccDecisionCard(d) { return `<div class="card cc-action"><span class="eyebrow ${CC_KIND[d.kind][1]}">${CC_KIND[d.kind][0]} · ${esc(CC_PRIO[d.priority] || '')}</span><h3>${esc(d.title)}</h3>${ccAsk(d) && d.action.type === 'decision' ? '' : `<p>${ccWhy(d)}</p>`}<small class="muted">${esc(d.agent)}</small><div class="controls dx-host">${ccAsk(d) ? ccTyped(d) : ccActionButton(d)}</div></div>`; }
function ccAnswerControl(d) {
  const a = d.action, opts = (a.options || []).map(o => Array.isArray(o) ? { value: o[0], label: o[1] } : o), id = `ccq${a.question}`;
  const field = opts.length ? `<select id="${id}" aria-label="${esc(d.title)}"><option value="">Choose…</option>${opts.map(o => `<option value="${esc(o.value)}">${esc(o.label ?? o.value)}</option>`).join('')}</select>` : a.answer_type === 'narrative' ? `<textarea id="${id}" rows="2" aria-label="${esc(d.title)}" placeholder="${esc(a.suggested || '')}"></textarea>` : `<input id="${id}" aria-label="${esc(d.title)}" placeholder="${esc(a.suggested || '')}">`;
  return `<div class="cc-answer">${field}<button class="primary" onclick="ccAnswer(${a.question})">Confirm</button></div>`;
}
function ccActionButton(d) {
  const a = d.action;
  if (a.type === 'upload') return `<button class="primary" onclick="ccIntake('${a.target}')">${a.target === 'main_tender' ? 'Add the main tender' : 'Add document'}</button>`;
  if (a.type === 'authorise') return a.resume ? `<button class="primary" onclick="ccResearch('resume')">Resume research</button>` : `<button class="primary" onclick="ccAuthorise()">${d.title.startsWith('Authorise additional') ? 'Authorise more research' : 'Authorise research'}</button>`;
  if (a.type === 'approve') return `<button class="primary" onclick="ccReview('${a.what}')">Review${a.blocked ? '' : ' and approve'}</button>`;
  if (a.type === 'retry') return a.enabled ? `<button onclick="ccRetry(${a.task})">${esc(a.label)}</button>` : '<small class="muted">Studio restarts this automatically.</small>';
  if (a.type === 'office') return `<button onclick="office('${a.path}')">${esc(a.label || 'Open')} ↗</button>`;
  return '';
}
async function ccAnswer(qid) {
  const el = $(`ccq${qid}`), v = el && el.value.trim();
  if (!v) { toast('Choose or type an answer first', true); return; }
  try { await API.json(`/api/v2/projects/${active.id}/answers`, { answers: { [qid]: v } }); toast('Answer recorded: AutoCompile continues'); el.blur(); CCR = null; await ccRefresh(false); ccReadiness(); } catch (e) { fail(e); }
}
async function ccRetry(tid) { try { await API.req(`/tasks/${tid}/retry`, { method: 'POST' }); toast('Queued again: the agent picks it up in a moment'); ccRefresh(false); } catch (e) { fail(e); } }
async function ccCompile() { try { const r = await API.req(`/api/v2/projects/${active.id}/compile`, { method: 'POST' }); toast(`Assembling working draft revision ${r.revision}`); ccRefresh(false); } catch (e) { fail(e); } }

/* professional review: the supporting output first, then the existing approval with its safeguards */
function ccReview(what) {
  const f = CC.facts, k = what === 'commercial' ? f.commercial : f.technical, del = CC.deliverables.find(x => x.key === (what === 'commercial' ? 'boq' : 'technical'));
  if (!k) return;
  const facts = what === 'commercial'
    ? [['Provisional total', k.total != null ? 'KES ' + Number(k.total).toLocaleString('en-KE', { minimumFractionDigits: 2 }) : '—'], ['Payable lines priced', `${k.priced} of ${k.payable}`], ['Unpriced lines', k.unpriced], ['Priced from the closest match', k.closest], ['Reconciliation', k.reconciled ? 'Complete' : 'Open: ' + (k.blocking.join(', ') || 'see the workbook')], ['Rates', k.region || '—']]
    : [['Programme', (k.working_days || '—') + ' working days'], ['Contract period', k.contract ? k.contract + ' working days' : 'not established'], ['Work packages', k.packages], ['Without a duration', k.no_duration], ['Outstanding', k.blocking.join(', ') || 'none'], ['Cash flow', k.reconciles === false ? 'does not reconcile' : 'reconciles']];
  const blocked = what === 'commercial' ? (k.unpriced || !k.reconciled) : k.blocking.length;
  modal(`<h2>${what === 'commercial' ? 'Review the priced bill of quantities' : 'Review the technical proposal'}</h2><p class="muted">The same approval as Your Office, with the same safeguards. ${what === 'commercial' ? 'Approval sets the tender price on the Form of Tender.' : 'Approval authorises every assumption and commitment in this revision.'}</p><div class="cc-kvt">${facts.map(([a, b]) => `<div><span>${esc(a)}</span><b>${esc(String(b))}</b></div>`).join('')}</div>${del && del.preview ? `<p><button onclick="closeModal();ccPreview('${del.key}')">Preview the document</button></p>` : ''}${blocked ? `<div class="warn">Not approvable yet: ${what === 'commercial' ? 'every payable line must be priced and the reconciliation complete. Resolve the items in the QS workbook.' : 'resolve the outstanding items (durations, sequencing) in the technical workspace.'}</div>` : ''}${what === 'technical' ? `<div class="field"><label for="ccNote">Approval note (what you reviewed)</label><textarea id="ccNote" rows="2"></textarea></div>` : ''}<div class="row"><button onclick="office('/jobs/${CC.project.job_id}/${what === 'commercial' ? 'qs' : 'technical'}')">Open in Your Office ↗</button><span class="spacer"></span><button onclick="closeModal()">Cancel</button><button class="primary" onclick="ccApprove('${what}')">Approve</button></div>`);
}
async function ccApprove(what) {
  const f = CC.facts, data = what === 'commercial' ? { run_id: f.commercial.run } : { revision: f.technical.revision, note: ($('ccNote') || {}).value || '' };
  try { await API.form(`/api/v2/projects/${active.id}/approve/${what}`, data); closeModal(); toast('Approved'); ccRefresh(false); } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ Deliverables (actual documents, previewed inline) */
function ccOutputs(compact) {
  const list = CC.deliverables;
  const pending = [];
  if (!list.find(x => x.key === 'submission')) pending.push(['Working submission', CC.draft.state === 'compiling' ? 'being assembled' : 'awaiting preparation']);
  if (!list.find(x => x.key === 'boq') && !CC.agents.find(a => a.key === 'commercial' && a.state === 'not_applicable')) pending.push(['Priced bill of quantities', 'awaiting pricing']);
  if (!list.find(x => x.key === 'technical') && !CC.agents.find(a => a.key === 'technical' && a.state === 'not_applicable')) pending.push(['Technical proposal', 'awaiting the Technical agent']);
  const shown = compact ? list.filter(x => ['submission', 'boq', 'technical'].includes(x.key)) : list;
  return `<div class="card cc-outputs">${shown.map(ccOutput).join('') || '<p class="muted">Nothing prepared yet.</p>'}${pending.length ? `<details class="cc-pending"><summary>${pending.length} deliverable(s) pending</summary>${pending.map(p => `<p>${esc(p[0])} · ${esc(p[1])}</p>`).join('')}</details>` : ''}</div>${CC.release.state === 'blocked' ? '<div class="cc-notice">🔒 Final release blocked until eligibility, pricing reconciliation and approvals are resolved — the existing approval, signature and assurance safeguards apply.</div>' : ''}`;
}
function ccOutput(x) {
  const tone = { approved: 'ok', released: 'ok', review: 'attn', blocking: 'err', outdated: 'attn' }[x.status] || 'quiet';
  return `<div class="cc-output"><div class="cc-fileicon" aria-hidden="true">▤</div><div class="spacer"><h3>${esc(x.name)}</h3><small>${esc(x.type)}${x.revision ? ' · revision ' + x.revision : ''} · ${esc(x.detail || '')}${x.issues ? ` · <span class="attn">${x.issues} outstanding</span>` : ''}</small></div><span class="cc-pill ${tone}">${esc(x.label)}</span>${x.preview ? `<button onclick="ccPreview('${x.key}')">Preview</button>` : ''}${x.download || (x.preview && x.key !== 'programme') ? `<a class="btn" href="${x.download || x.preview.u}" download>Download</a>` : ''}${x.office ? `<button onclick="office('${x.office}')" aria-label="Edit ${esc(x.name)} in Your Office">Edit ↗</button>` : ''}</div>`;
}
function ccDeliverables() {
  return `<h2 class="cc-section">Your deliverables</h2><p class="muted">The actual documents Studio prepared, with their revision and approval status. Documents keep their own white pages.</p>${ccCommercial(false)}${ccOutputs(false)}<div id="ccDoc"></div>${CC.deliverables.find(x => x.key === 'submission') ? '<section class="card"><div class="row"><h3 class="spacer">Working draft, page by page</h3><button onclick="ccPages()">Inspect section by section</button></div><div id="ccPages"></div></section>' : ''}`;
}
function ccPreview(key) {
  const x = CC.deliverables.find(d => d.key === key); if (!x || !x.preview) return;
  if (window.Viewer && Viewer.open) Viewer.open({ u: x.preview.u, title: `${x.name}${x.revision ? ' · revision ' + x.revision : ''}`, mode: 'full', versions: (x.volumes || []).map(v => ({ label: v.name, u: v.u })) });
  else window.open(x.preview.u, '_blank', 'noopener');
}
async function ccPages() { CC_DOC = 'pages'; ccDocPaint(); }
async function ccDocPaint() {
  const el = $('ccPages'); if (!el || CC_DOC !== 'pages') return;
  try { CACHE = {}; el.innerHTML = await subPanel(); decorate(el); } catch (e) { el.innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
fillPanel = function () { if (CC_DOC === 'pages') ccDocPaint(); };

/* ------------------------------------------------------------------ document intake: what it is decides where it goes */
const CC_DOCKIND = [['main_tender', 'Main tender (instructions, criteria, forms)'], ['addendum', 'Addendum'], ['blank_boq', 'Blank bill of quantities'], ['company_profile', 'Company profile'], ['company_evidence', 'Company evidence (certificate, CV, financials…)'], ['priced_boq', 'A bill you priced yourself'], ['technical_proposal', 'Your own technical proposal'], ['other', 'Other supporting document']];
function ccGuess(name) {
  const n = (name || '').toLowerCase();
  if (/addend/.test(n)) return 'addendum';
  if (/b\.?o\.?q|bill.?of.?quant|bq\b/.test(n)) return 'blank_boq';
  if (/tender|itt|rfp|rfq|bidding|sbd|invitation/.test(n)) return 'main_tender';
  if (/profile/.test(n)) return 'company_profile';
  if (/cr ?12|certificate|incorporat|kra|pin|tax|nca|cv|resume|audit|financial|permit|licen/.test(n)) return 'company_evidence';
  return '';
}
function ccIntake(kind) {
  modal(`<h2>Add documents</h2><p class="muted">Tell Studio what the document is so it goes to the right place. Studio reads only what is new; an identical file is never read or priced twice.</p><div class="drop"><input type="file" id="ccFiles" multiple onchange="ccIntakeGuess()"></div><div class="field"><label for="ccKind">Document type</label><select id="ccKind">${CC_DOCKIND.map(([k, l]) => `<option value="${k}" ${k === (kind || '') ? 'selected' : ''}>${l}</option>`).join('')}</select></div><p class="muted" id="ccKindNote">${kind === 'main_tender' ? 'The main tender joins this project: Studio reads it, reassesses the requirements and forms, and keeps the work that still applies.' : ''}</p><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span><button class="primary" onclick="ccUpload()">Add to project</button></div>`);
  if (!kind) $('ccKind').value = 'company_evidence';
}
function ccIntakeGuess() {
  const f = [...($('ccFiles').files || [])], g = f.length ? ccGuess(f[0].name) : '';
  if (g) { $('ccKind').value = g; $('ccKindNote').textContent = `Studio thinks this is: ${CC_DOCKIND.find(x => x[0] === g)[1]}. Change it if not.`; }
}
async function ccUpload() {
  const files = [...($('ccFiles').files || [])], kind = $('ccKind').value;
  if (!files.length) { toast('Choose a file first', true); return; }
  const fd = new FormData(); fd.append('kind', kind); fd.append('target', kind.startsWith('company') ? 'company' : 'tender');
  files.forEach(f => fd.append('files', f, f.name));
  try {
    const r = await API.form(`/api/v2/projects/${active.id}/documents`, fd);
    closeModal(); CCR = null;
    toast(r.routed === 'tender_version' ? 'Added to the tender: Studio reads it and reassesses this project, keeping what still applies' : r.routed === 'company' ? 'Added to your company records: Studio reads it and reassesses this tender' : 'Added to the tender: Studio reads it next');
    ccRefresh(false); ccReadiness();
  } catch (e) { fail(e); }
}
addDocs = () => ccIntake();

/* ------------------------------------------------------------------ instructions */
async function ccInstruct() {
  const el = $('ccInstr'), text = el.value.trim(); if (!text) return;
  try { const r = await API.form(`/api/v2/projects/${active.id}/message`, { text }); el.value = ''; toast(r.outcome); ccRefresh(false); } catch (e) { fail(e); }
}
sendInstruction = ccInstruct;

/* ------------------------------------------------------------------ the clock: real elapsed times, one tick per second */
function ccTick() { document.querySelectorAll('.cc-elapsed[data-since]').forEach(el => { if (el.dataset.since) el.textContent = ccDur(ccSecs(el.dataset.since)); }); }
setInterval(() => { if (view === 'project' && CC) ccTick(); }, 1000);

/* ------------------------------------------------------------------ COM09: the Commercial Agent's outcome and research policy */
const ccKes = v => v == null ? '—' : 'KES ' + Number(v).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function ccCommercial(compact) {
  const cm = CC.facts.commercial, pl = cm && cm.pipeline; if (!pl) return '';
  const c = pl.counts || {}, sp = pl.spent || {}, cats = Object.entries(pl.categories || {}).filter(([k]) => !['existing_price', 'research_applied'].includes(k));
  const pay = c.payable || 0, pct = n => pay ? Math.round(100 * n / pay) + '%' : '—';
  const delta = (pl.value_now != null && pl.value_start != null) ? pl.value_now - pl.value_start : null;
  const live = pl.live, state = live ? 'Researching' : { complete: 'Complete', paused: 'Paused', researching: 'Researching', indexing: 'Checking the Price Index', applying: 'Applying prices' }[pl.state] || pl.state;
  const cost = pl.cost_known ? `USD ${Number(sp.usd).toFixed(2)}${sp.kes != null ? ' (' + ccKes(sp.kes) + ')' : ''}` : (sp.tokens ? 'not known: provider prices are not configured' : 'none');
  const rb = pl.remaining_budget || {}, pol = pl.policy || {};
  const head = `<div class="row"><div class="spacer"><div class="eyebrow ${pl.state === 'paused' ? 'attn' : live ? 'live' : 'ok'}">Commercial Agent · ${esc(state)}</div><h2>${pl.state === 'complete' ? 'Commercial preparation complete' : pl.state === 'paused' ? 'Commercial preparation paused' : 'Commercial preparation in progress'}</h2>${pl.pause_reason ? `<p class="muted">${esc(pl.pause_reason)}.</p>` : ''}</div>${live ? `<span class="cc-elapsed big" data-since="${live.started_at}">—</span>` : ''}</div>`;
  const stats = `<div class="cc-stats"><div><strong>${pct(c.initial_priced || 0)} → ${pct(c.final_priced != null ? c.final_priced : c.initial_priced || 0)}</strong><small>Payable lines priced (${c.initial_priced ?? '—'} → ${c.final_priced ?? '—'} of ${pay || '—'})</small></div><div><strong>${c.index_applied || 0}</strong><small>From existing price intelligence</small></div><div><strong>${c.research_applied || 0}</strong><small>From new market research (${c.groups || 0} specifications)</small></div><div><strong>${c.remaining ?? c.initial_unpriced ?? '—'}</strong><small>Still unpriced</small></div><div><strong>${delta == null ? '—' : (delta >= 0 ? '+' : '') + Number(delta).toLocaleString('en-KE', { maximumFractionDigits: 0 })}</strong><small>Change in provisional value (KES)</small></div></div>`;
  const detail = `<div class="cc-kvt"><div><span>Provisional tender value</span><b>${ccKes(pl.value_now)}</b></div><div><span>Reconciliation</span><b class="${(pl.reconciliation || {}).complete && !((pl.reconciliation || {}).blocking || []).length ? 'ok' : 'attn'}">${pl.reconciliation ? ((pl.reconciliation.complete && !pl.reconciliation.blocking.length) ? 'Complete' : (pl.reconciliation.blocking.length || 'Some') + ' item(s) open') : '—'}</b></div><div><span>Supplier price observations saved</span><b>${c.observations || 0}</b></div><div><span>Prices proposed for review</span><b>${c.proposals || 0}</b></div><div><span>AI tokens · web searches</span><b>${(sp.tokens || 0).toLocaleString()} · ${sp.web_searches || 0}</b></div><div><span>Research expenditure</span><b>${esc(cost)}</b></div><div><span>Research authorised</span><b>${pol.authorised ? (pol.paused ? 'Yes · paused' : 'Yes') : 'No'}</b></div><div><span>Remaining budget</span><b>${rb.web_searches != null ? rb.web_searches + ' searches' : '—'}${rb.tokens != null ? ' · ' + rb.tokens.toLocaleString() + ' tokens' : ''}${rb.usd != null ? ' · USD ' + rb.usd.toFixed(2) : pol.max_usd ? ' · USD limit set (cost unknown)' : ''}</b></div></div>`;
  const why = cats.length ? `<div class="cc-cats">${cats.map(([k, v]) => `<span class="cc-pill ${['quotation_required', 'research_failed', 'budget_exhausted'].includes(k) ? 'attn' : 'quiet'}">${esc(v.label)} · ${v.n}</span>`).join('')}</div>` : '';
  const jid = CC.project.job_id, boq = CC.deliverables.find(x => x.key === 'boq');
  const acts = `<div class="controls">${(c.proposals || 0) ? `<button class="primary" onclick="office('/jobs/${jid}/qs/market')">Review proposed prices ↗</button>` : ''}<button onclick="ccUnresolved()">Review unresolved items</button><button onclick="office('/price-index')">Inspect price sources ↗</button>${boq && boq.preview ? `<button onclick="ccPreview('boq')">Preview priced BoQ</button>` : ''}${boq && boq.download ? `<a class="btn" href="${boq.download}" download>Download workbook</a>` : ''}${pl.state !== 'researching' ? `<button onclick="ccAuthorise()">${pol.authorised ? 'Authorise additional research' : 'Authorise research'}</button>` : `<button onclick="ccResearch('pause')">Pause research</button>`}<button onclick="office('/jobs/${jid}/qs')">Open QS workspace ↗</button></div>`;
  if (compact) return `<section class="card cc-com">${head}${stats}${why}${acts}</section>`;
  return `<section class="card cc-com">${head}${stats}${detail}${why}${acts}</section>`;
}
function ccAuthorise() {
  const pl = (CC.facts.commercial || {}).pipeline || CC.facts.market || {}, pol = (CC.facts.market || {}).policy || pl.policy || {}, sp = (CC.facts.market || {}).spent || pl.spent || {};
  modal(`<h2>Authorise market research</h2><p class="muted">The Market Rate Agent searches supplier prices on the web for the product lines the Price Index cannot answer, in bounded batches, within these limits. Every price it finds is kept with its evidence for future tenders; only prices that meet every evidence rule are applied, provisionally, for your review. ${pl.cost_known ? '' : 'Provider prices are not configured, so expenditure is counted in tokens and searches, not money.'}</p><div class="cc-kvt"><div><span>Spent so far</span><b>${(sp.tokens || 0).toLocaleString()} tokens · ${sp.web_searches || 0} searches${sp.usd != null ? ' · USD ' + Number(sp.usd).toFixed(2) : ''}</b></div></div><div class="field"><label for="rsTok">Token limit (total for this tender)</label><input id="rsTok" type="number" min="1000" value="${pol.max_tokens || 400000}"></div><div class="field"><label for="rsWeb">Web-search limit</label><input id="rsWeb" type="number" min="1" value="${pol.max_web_searches || 80}"></div><div class="field"><label for="rsUsd">Expenditure limit (USD, optional)</label><input id="rsUsd" type="number" min="0" step="0.5" value="${pol.max_usd ?? ''}"></div><div class="field"><label for="rsBatch">Specifications per batch</label><input id="rsBatch" type="number" min="1" max="20" value="${pol.batch || 8}"></div><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span>${pol.authorised ? '<button onclick="ccResearch(\'withdraw\')">Withdraw authority</button>' : ''}<button class="primary" onclick="ccResearch('authorise')">Authorise and start</button></div>`);
}
async function ccResearch(action) {
  const v = id => ($(id) || {}).value || '';
  const data = action === 'authorise' ? { action, max_tokens: v('rsTok'), max_web_searches: v('rsWeb'), max_usd: v('rsUsd'), batch: v('rsBatch') } : { action };
  try { await API.form(`/api/v2/projects/${active.id}/commercial`, data); closeModal(); toast(action === 'authorise' ? 'Research authorised: the Market Rate Agent starts on the worker' : action === 'pause' ? 'Research paused after the current batch' : 'Research authority withdrawn'); ccRefresh(false); } catch (e) { fail(e); }
}
async function ccUnresolved() {
  try {
    const r = await API.get(`/api/v2/projects/${active.id}/commercial/agent`), by = {};
    r.lines.filter(x => !['existing_price', 'research_applied'].includes(x.category)).forEach(x => (by[x.label] = by[x.label] || []).push(x));
    modal(`<h2>Unresolved and proposed items</h2><p class="muted">Why each payable line is not yet priced from verified evidence. Nothing is priced by guesswork.</p>${Object.entries(by).map(([k, v]) => `<h3 class="cc-sub">${esc(k)} <span class="cc-count quiet">${v.length}</span></h3>${v.slice(0, 40).map(x => `<div class="cc-step"><b>${esc(x.item_id)}</b> <small class="muted">${esc(x.why || '')}</small></div>`).join('')}${v.length > 40 ? `<p class="muted">and ${v.length - 40} more in the QS workspace</p>` : ''}`).join('') || '<p class="muted">Nothing outstanding.</p>'}<div class="row"><span class="spacer"></span><button onclick="office('/jobs/${CC.project.job_id}/qs')">Open the QS workspace ↗</button><button onclick="closeModal()">Close</button></div>`);
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------------ COM09.1: the Market Rate Agent (a view of the research the Commercial Agent coordinates) */
function ccMarketCard(a) {
  const mv = a.market || {}, m = mv.metrics || {}, sp = mv.spent || {}, rb = mv.remaining_budget || {}, pol = mv.policy || {}, st = mv.state || 'idle';
  const tone = { researching: 'live', queued: 'live', awaiting_authorisation: 'attn', paused: 'attn', budget_exhausted: 'attn', interrupted: 'err', completed: 'ok', idle: 'quiet' }[st];
  const live = st === 'researching', sel = CC_AGENT === a.key ? ' selected' : '', t = a.timing || {}, jid = CC.project.job_id;
  const admin = !ME || !ME.user || ['owner', 'admin'].includes(ME.user.role);
  const prog = a.progress && a.progress.total ? `<div class="cc-bar" role="progressbar" aria-label="Research progress" aria-valuemin="0" aria-valuemax="${a.progress.total}" aria-valuenow="${a.progress.done}"><i style="width:${Math.min(100, 100 * a.progress.done / a.progress.total)}%"></i></div><small class="muted">${a.progress.done} of ${a.progress.total} specification(s) in this batch${mv.progress && mv.progress.current ? ' · now: ' + esc(mv.progress.current) : ''}</small>` : '';
  const cost = mv.cost_known ? `USD ${Number(sp.usd || 0).toFixed(2)}${sp.kes != null ? ' (≈ KES ' + Math.round(sp.kes).toLocaleString() + ')' : ''}` : (sp.tokens ? 'not known — provider prices not configured' : 'none');
  const budget = [rb.web_searches != null ? rb.web_searches + ' searches' : null, rb.tokens != null ? rb.tokens.toLocaleString() + ' tokens' : null, rb.usd != null ? 'USD ' + rb.usd.toFixed(2) : pol.max_usd ? 'USD limit set (cost not measurable)' : null].filter(Boolean).join(' · ') || (pol.authorised ? 'no limit set' : 'set when you authorise');
  const kpi = (n, l) => `<div><strong>${n == null ? '—' : n}</strong><small>${l}</small></div>`;
  const acts = [];
  if (mv.can_authorise && st !== 'paused' && admin) acts.push(`<button class="primary" onclick="event.stopPropagation();ccAuthorise()">${pol.authorised ? 'Authorise additional research' : 'Authorise market research'}</button>`);
  if (st === 'paused' && pol.paused && admin) acts.push(`<button class="primary" onclick="event.stopPropagation();ccResearch('resume')">Resume research</button>`);
  if ((live || st === 'queued') && admin) acts.push(`<button onclick="event.stopPropagation();ccResearch('pause')">Pause after this batch</button>`);
  if (m.observations || m.index_matches) acts.push(`<button onclick="event.stopPropagation();office('/price-index')">Inspect evidence ↗</button>`);
  if (m.proposed || (CC.facts.commercial && CC.facts.commercial.pipeline && (CC.facts.commercial.pipeline.counts || {}).proposals)) acts.push(`<button onclick="event.stopPropagation();office('/jobs/${jid}/qs/market')">Review proposed prices ↗</button>`);
  if (mv.can_authorise && !admin) acts.push('<small class="muted">An owner or admin authorises paid research.</small>');
  return `<article tabindex="0" role="button" aria-expanded="${CC_AGENT === a.key}" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();ccAgent('market')}" onclick="ccAgent('market')" class="card cc-agent cc-market ${tone}${sel}"><div class="row"><span class="cc-glyph" aria-hidden="true">${a.glyph}</span><h3>Market Rate Agent</h3><span class="spacer"></span>${live ? '<span class="cc-orb" aria-hidden="true"></span>' : ''}<small class="muted">coordinated by the Commercial Agent</small></div><div class="row cc-st"><span class="${tone === 'quiet' ? 'quiet' : tone}">● ${esc(mv.label || 'Idle')}</span><span class="spacer"></span>${live ? `<span class="cc-elapsed big" data-since="${t.started_at || ''}">—</span>` : ''}</div>${live ? `<div class="cc-thinking">${esc(mv.stage || '')}</div>${ccWave()}${prog}` : `<p class="${st === 'awaiting_authorisation' || st === 'budget_exhausted' ? '' : 'muted'}">${esc(mv.stage || mv.reason || '')}</p>`}<div class="cc-stats cc-mstats">${kpi(m.eligible, 'Eligible product lines')}${kpi(m.specifications, 'Distinct specifications researched')}${kpi(m.index_matches, 'Answered from the Price Index')}${kpi(m.observations, 'Supplier observations')}${kpi(m.verified, 'Verified observations')}${kpi(m.applied, 'Provisional rates applied')}${kpi(m.quotations, 'Quotations still needed')}</div><div class="cc-kvt cc-mspend"><div><span>Tokens · web searches</span><b>${(sp.tokens || 0).toLocaleString()} · ${sp.web_searches || 0}</b></div><div><span>Known expenditure</span><b>${esc(cost)}</b></div><div><span>Remaining budget</span><b>${esc(budget)}</b></div><div><span>Research authorised</span><b>${pol.authorised ? (pol.paused ? 'Yes · paused' : 'Yes') : 'No'}</b></div></div>${acts.length ? `<div class="controls">${acts.join('')}</div>` : ''}</article>`;
}
