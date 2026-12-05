/* AutoBonds Studio — UX09 intelligent customer decisions.
   Every customer decision is answered with the control its typed contract asks for (/api/v2/projects/{id}/decisions):
   yes / no / declare details, options the tender permits, ranked personnel with their evidence, a searchable multi-select
   of projects with the qualification arithmetic, an equipment register with quantities and sourcing, structured
   personnel commitments with one bulk confirmation, confirmation of values Studio identified. Recommendations show their
   source; legal declarations need an explicit confirmation; every answer says what happens next. Nothing here calls a
   model: the decisions are built and confirmed deterministically. */
'use strict';
let CCD = null, CCD_AT = 0, CCD_PID = null, DX_OPEN = {};
const DX_STATE_TONE = { outstanding: 'attn', recommended: 'live', answered: 'ok', provisionally_committed: 'attn', evidence_outstanding: 'attn', confirmed: 'ok', requires_review: 'err', superseded: 'quiet', not_applicable: 'quiet', deferred: 'quiet' };
const dxKes = v => v == null ? '—' : 'KES ' + Number(v).toLocaleString('en-KE', { maximumFractionDigits: 0 });
const dxId = k => 'dx-' + String(k).replace(/[^a-z0-9]+/gi, '-');
const dxEnc = k => encodeURIComponent(k);

async function dxLoad(force) {
  if (!active || !CC || !CC.project.job_id) return;
  if (!force && CCD && CCD_PID === active.id && Date.now() - CCD_AT < 20000) return;
  try { CCD = await API.get(`/api/v2/projects/${active.id}/decisions`); CCD_AT = Date.now(); CCD_PID = active.id; ccPaint(false); } catch (e) { /* the list still shows the plain controls */ }
}
function dxFind(key) { return CCD && CCD_PID === (active || {}).id ? CCD.decisions.find(c => c.key === key) : null; }
function dxPill(c) { return `<span class="cc-pill ${DX_STATE_TONE[c.state] || 'quiet'}">${esc(c.state_label)}</span>`; }

/* ---------------------------------------------------------------- the shared frame of a decision */
function dxFrame(c, body, opts) {
  opts = opts || {};
  const rec = c.recommendation;
  const req = c.requirement && c.requirement.text ? `<details class="dx-req"${DX_OPEN[c.key] ? ' open' : ''} ontoggle="DX_OPEN['${c.key}']=this.open"><summary>Tender requirement and context</summary><p>${esc(c.requirement.text)}</p></details>` : '';
  const src = rec && rec.reason ? `<p class="dx-rec"><b>Studio's recommendation:</b> ${esc(rec.reason)}${(rec.sources || []).length ? ` <small class="muted">(${rec.sources.length} source record${rec.sources.length > 1 ? 's' : ''}${rec.sources[0].page ? ', page ' + rec.sources[0].page : ''})</small>` : ''}</p>` : '';
  const conf = (c.conflicts || []).length ? `<div class="dx-conflict"><b>The tender's evidence conflicts:</b>${c.conflicts.map(x => `<div>${esc(x.title)}${x.statements.map(st => `<small>p${st.page || '?'}: ${esc(st.text || '')}</small>`).join('')}</div>`).join('')}</div>` : '';
  const note = c.state_note && c.state !== 'recommended' ? `<p class="dx-note ${DX_STATE_TONE[c.state] || ''}">${esc(c.state_note)}</p>` : '';
  const legal = c.legal ? `<label class="dx-legal"><input type="checkbox" id="${dxId(c.key)}-confirm"> I confirm this declaration on behalf of ${esc((CC && CC.project.company) || 'the bidder')}</label>` : '';
  return `<div class="dx" id="${dxId(c.key)}" data-key="${esc(c.key)}">${opts.head === false ? '' : `<div class="dx-head">${dxPill(c)}<small class="muted">${esc(c.agent || '')} · ${c.blocking === 'processing' ? 'needed to continue processing' : 'needed before final release'}</small></div>`}${req}${src}${conf}${note}${body}${legal}<p class="dx-next"><small>After you confirm: ${esc(c.next)}</small></p></div>`;
}
function dxButton(label, fn, primary) { return `<button class="${primary === false ? '' : 'primary'}" onclick="${fn}">${label}</button>`; }

/* ---------------------------------------------------------------- one control per response type */
function dxControl(c) {
  const t = c.response;
  if (t === 'single' || t === 'boolean') return dxFrame(c, dxChoices(c, t === 'boolean' ? [{ value: 'no', label: 'No' }, { value: 'yes', label: 'Yes' }] : c.options));
  if (t === 'declaration') return dxFrame(c, dxDeclaration(c));
  if (t === 'multi') return dxFrame(c, dxMulti(c));
  if (t === 'person_ranked') return dxFrame(c, dxPeople(c));
  if (t === 'personnel_commitments') return dxFrame(c, dxCommitments(c));
  if (t === 'projects') return dxFrame(c, dxProjects(c));
  if (t === 'equipment_commitments') return dxFrame(c, dxEquipment(c));
  if (t === 'confirm_value') return dxFrame(c, dxConfirmValue(c));
  if (t === 'financing') return dxFrame(c, dxFinancing(c));
  const v = c.value != null ? c.value : (c.recommendation || {}).value;
  return dxFrame(c, `<div class="cc-answer">${t === 'text' && (c.text || '').length > 60 ? `<textarea id="${dxId(c.key)}-v" rows="2" aria-label="${esc(c.text)}">${esc(v || '')}</textarea>` : `<input id="${dxId(c.key)}-v" aria-label="${esc(c.text)}" value="${esc(v == null ? '' : v)}"${t === 'money' || t === 'number' ? ' inputmode="decimal"' : ''}>`}${dxButton('Confirm', `dxSend('${c.key}', {value: $('${dxId(c.key)}-v').value})`)}</div>`);
}
function dxChoices(c, opts) {
  const cur = c.value != null ? String(c.value) : c.recommendation ? String(c.recommendation.value) : '';
  const name = dxId(c.key) + '-r';
  return `<div class="dx-choices" role="radiogroup" aria-label="${esc(c.text)}">${opts.map(o => `<label class="dx-choice"><input type="radio" name="${name}" value="${esc(o.value)}"${String(o.value) === cur ? ' checked' : ''}> <span>${esc(o.label)}${c.recommendation && String(c.recommendation.value) === String(o.value) ? ' <em>Recommended</em>' : ''}</span>${o.note ? `<small class="muted">${esc(o.note)}</small>` : ''}</label>`).join('')}</div><div class="controls">${dxButton('Confirm', `dxRadio('${c.key}')`)}</div>`;
}
function dxRadio(key) { const el = document.querySelector(`input[name="${dxId(key)}-r"]:checked`); if (!el) { toast('Choose an option first', true); return; } dxSend(key, { value: el.value }); }
function dxDeclaration(c) {
  const st = (c.reading || {}).structured || {}, cur = st.choice || '';
  const name = dxId(c.key) + '-r', yes = c.options.find(o => o.value !== 'none' && o.value !== 'no') || { value: 'yes', label: 'Yes — declare details' };
  const no = c.options.find(o => o.value === 'none' || o.value === 'no') || { value: 'none', label: 'No' };
  return `<div class="dx-choices" role="radiogroup" aria-label="${esc(c.text)}"><label class="dx-choice"><input type="radio" name="${name}" value="${esc(no.value)}"${cur === 'none' ? ' checked' : ''} onchange="dxShow('${c.key}', false)"> <span>${esc(no.label)}</span></label><label class="dx-choice"><input type="radio" name="${name}" value="${esc(yes.value)}"${cur && cur !== 'none' ? ' checked' : ''} onchange="dxShow('${c.key}', true)"> <span>${esc(yes.label)}</span></label></div><div class="field dx-details"${cur && cur !== 'none' ? '' : ' hidden'} id="${dxId(c.key)}-d"><label for="${dxId(c.key)}-t">Details (printed in the declaration)</label><textarea id="${dxId(c.key)}-t" rows="3">${esc(st.details || '')}</textarea></div><div class="controls">${dxButton('Confirm declaration', `dxDeclare('${c.key}')`)}</div>`;
}
function dxShow(key, on) { const d = $(dxId(key) + '-d'); if (d) d.hidden = !on; }
function dxDeclare(key) {
  const el = document.querySelector(`input[name="${dxId(key)}-r"]:checked`); if (!el) { toast('Choose an option first', true); return; }
  dxSend(key, { value: { choice: el.value, details: ($(dxId(key) + '-t') || {}).value || '' } });
}
function dxMulti(c) {
  const cur = new Set(Array.isArray(c.value) ? c.value.map(String) : []);
  const search = c.options.length > 8 ? `<input class="dx-search" placeholder="Search…" oninput="dxFilter(this, '${dxId(c.key)}-m')" aria-label="Search the options">` : '';
  return `${search}<div class="dx-multi" id="${dxId(c.key)}-m">${c.options.map(o => `<label class="dx-choice"><input type="checkbox" value="${esc(o.value)}"${cur.has(String(o.value)) ? ' checked' : ''}${o.exclusive ? ' data-exclusive="1"' : ''}> <span>${esc(o.label)}</span></label>`).join('')}</div><div class="controls">${c.options.length > 2 ? `<button onclick="dxAll('${dxId(c.key)}-m', true)">Select all</button>` : ''}${dxButton('Confirm selection', `dxSend('${c.key}', {value: dxChecked('${dxId(c.key)}-m')})`)}</div>`;
}
function dxChecked(id) { return Array.from(document.querySelectorAll(`#${id} input[type=checkbox]:checked`)).map(x => x.value); }
function dxAll(id, on) { document.querySelectorAll(`#${id} input[type=checkbox]:not([data-exclusive]):not(:disabled)`).forEach(x => { if (x.closest('label').style.display !== 'none') x.checked = on; }); }
function dxFilter(inp, id) { const q = inp.value.toLowerCase(); document.querySelectorAll(`#${id} > *`).forEach(el => { el.style.display = el.textContent.toLowerCase().includes(q) ? '' : 'none'; }); }

/* ---------------------------------------------------------------- personnel */
function dxChecks(a) {
  return `<div class="dx-checks">${(a.checks || []).filter(x => x.criterion !== 'Role' || x.result === 'met').map(x => `<span class="dx-chk ${x.result === 'met' ? 'ok' : x.result === 'not_met' ? 'err' : 'attn'}" title="${esc(x.detail || '')}">${x.result === 'met' ? '✓' : x.result === 'not_met' ? '✕' : '?'} ${esc(x.criterion)}</span>`).join('')}</div>`;
}
function dxPerson(c, a, name, cur) {
  return `<label class="dx-person"><input type="radio" name="${name}" value="${esc(a.name)}"${a.name === cur ? ' checked' : ''}><div><b>${esc(a.name)}</b> <span class="cc-pill ${a.category === 'evidenced_suitable' ? 'ok' : a.category === 'potentially_suitable' ? 'live' : 'attn'}">${esc(a.category_label)}</span>${a.role ? `<small class="muted"> · on record as ${esc(a.role)}</small>` : ''}${dxChecks(a)}${(a.similar_names || []).length ? `<small class="dx-warn">Similar name in your records: ${esc(a.similar_names.join(', '))} — kept as a separate person</small>` : ''}${a.committed_to ? `<small class="dx-warn">Already nominated as ${esc(a.committed_to)}</small>` : ''}</div></label>`;
}
function dxPeople(c) {
  const cd = c.candidates || { recommended: [], others: [] }, cur = c.value != null ? String(c.value) : c.recommendation ? String(c.recommendation.value) : '';
  const name = dxId(c.key) + '-p', id = dxId(c.key);
  const crit = cd.criteria ? `<p class="muted dx-crit">Assessed against: ${[cd.criteria.discipline && 'discipline ' + cd.criteria.discipline, cd.criteria.level && ({ 4: "master's degree", 3: 'degree', 2: 'diploma', 1: 'certificate' })[cd.criteria.level], cd.criteria.min_years && cd.criteria.min_years + ' years', (cd.criteria.bodies || []).length && 'registration ' + cd.criteria.bodies.join('/')].filter(Boolean).map(esc).join(' · ') || 'the role as the tender states it'}</p>` : '';
  const rec = cd.recommended.length ? cd.recommended.map(a => dxPerson(c, a, name, cur)).join('') : `<p class="muted">No one in your records meets this role's criteria from the evidence on file. Add the person you propose — they are recorded as a provisional nomination until their CV is read.</p>`;
  const others = cd.others.length ? `<details class="dx-others"><summary>View relevant existing personnel (${cd.others.length}) — with why they are not recommended</summary><input class="dx-search" placeholder="Search…" oninput="dxFilter(this, '${id}-o')" aria-label="Search personnel"><div id="${id}-o">${cd.others.map(a => dxPerson(c, a, name, cur)).join('')}</div></details>` : '';
  const ext = cd.external_note ? `<p class="muted dx-ext">${esc(cd.external_note)}</p>` : '';
  const newp = c.nomination === 'new' ? `<p class="dx-note attn">${esc(String(c.value))} is a new nomination: provisional until their CV and certificates are read.</p>` : '';
  return `${crit}${newp}<div class="dx-people" role="radiogroup" aria-label="${esc(cd.role)}">${rec}</div>${others}${ext}<div class="controls">${dxButton('Confirm nomination', `dxPersonSend('${c.key}')`)}<button onclick="dxNominate('${c.key}')">＋ Add new personnel</button>${c.response === 'person_ranked' && c.key !== 'authorised_representative' ? `<button onclick="dxSend('${c.key}', {later: true})">Nominate later</button>` : ''}<button onclick="dxEvidence('${c.key}', 'CV or certificates')">Upload CV / certificates</button></div>`;
}
function dxPersonSend(key) { const el = document.querySelector(`input[name="${dxId(key)}-p"]:checked`); if (!el) { toast('Select a person, add a new one or nominate later', true); return; } dxSend(key, { value: el.value }); }
function dxNominate(key) {
  const c = dxFind(key) || {}, role = (c.candidates || {}).role || '';
  modal(`<h2>Add new personnel</h2><p class="muted">For ${esc(role)}. A name alone records a provisional nomination: qualifications you type are shown as stated, not verified, until the CV and certificates are read.</p><div class="field"><label for="nmName">Full name</label><input id="nmName" autocomplete="off"></div><div class="field"><label for="nmRole">Proposed role</label><input id="nmRole" value="${esc(role)}"></div><div class="field"><label for="nmQual">Qualifications (as stated)</label><input id="nmQual" placeholder="e.g. BSc Land Surveying; ISK registered"></div><div class="field"><label for="nmYears">Years of experience</label><input id="nmYears" inputmode="numeric"></div><div class="field"><label for="nmExp">Relevant experience</label><textarea id="nmExp" rows="2"></textarea></div><div class="field"><label for="nmEng">Engagement</label><select id="nmEng"><option value="not_stated">Not stated</option><option value="employee">Employee</option><option value="external">External specialist for this tender</option></select></div><div class="field"><label for="nmFiles">CV and supporting documents (optional)</label><input id="nmFiles" type="file" multiple></div><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span><button class="primary" onclick="dxNominateSend('${key}')">Nominate</button></div>`);
}
async function dxNominateSend(key) {
  const fd = new FormData();
  [['name', 'nmName'], ['role', 'nmRole'], ['qualifications', 'nmQual'], ['years', 'nmYears'], ['experience', 'nmExp'], ['engagement', 'nmEng']].forEach(([k, id]) => fd.append(k, $(id).value));
  Array.from($('nmFiles').files || []).forEach(f => fd.append('files', f));
  try { await API.form(`/api/v2/projects/${active.id}/decisions/${dxEnc(key)}/nominate`, fd); closeModal(); toast('Nominated (provisional until the CV is read)'); await dxAfter(); } catch (e) { fail(e); }
}

/* ---------------------------------------------------------------- personnel commitments */
function dxCommitments(c) {
  const cons = c.construction, people = c.people || [], id = dxId(c.key);
  if (!people.length) return '<p class="muted">Nominate personnel first.</p>';
  const consText = cons && cons.days ? `${cons.days} ${cons.basis} days` : 'the contract period';
  const row = x => { const a = x.commitment.appointment || {}, t = x.commitment.time || {}; return `<div class="dx-crow" data-role="${esc(x.role_key)}"><div><b>${esc(x.role)}</b><small>${esc(x.name)}${x.provisional ? ' · provisional nomination' : ''}${x.confirmed_person ? '' : ' · proposed by Studio'}</small></div><label><span class="sr">Appointment for ${esc(x.role)}</span><select data-f="amode" onchange="this.nextElementSibling.hidden=this.value!=='custom'"><option value="full_contract"${a.mode !== 'custom' ? ' selected' : ''}>Full contract (${esc(consText)})</option><option value="custom"${a.mode === 'custom' ? ' selected' : ''}>Custom duration</option></select><input data-f="days" inputmode="numeric" placeholder="days"${a.mode === 'custom' ? '' : ' hidden'} value="${a.days || ''}" aria-label="Appointment days"></label><label><span class="sr">Time commitment for ${esc(x.role)}</span><select data-f="tmode">${(c.time_options || []).map(o => `<option value="${o.value}"${(t.mode || 'full_time') === o.value ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select></label>${(c.lots || []).length > 1 ? `<label><span class="sr">Lots</span><select data-f="lots" multiple>${c.lots.map(l => `<option${(x.lots || []).includes(l) ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></label>` : ''}${x.flags.length ? `<small class="dx-warn">${x.flags.map(esc).join('<br>')}</small>` : ''}</div>`; };
  return `<div class="dx-bulk"><p><b>Commit all selected personnel for the full contractual construction period (${esc(consText)}) on a full-time basis.</b></p>${dxButton('Confirm for everyone', `dxSend('${c.key}', {action: 'commit_personnel', appointment: 'full_contract', time: 'full_time'})`)}<small class="muted">Individual overrides below are kept. Appointment duration and the construction period are kept distinct.</small></div><div class="dx-ctable" id="${id}-c">${people.map(row).join('')}</div><div class="controls">${dxButton('Save individual commitments', `dxCommitSend('${c.key}')`, false)}</div>`;
}
function dxCommitSend(key) {
  const people = {};
  document.querySelectorAll(`#${dxId(key)}-c .dx-crow`).forEach(r => {
    const g = f => r.querySelector(`[data-f="${f}"]`);
    const lots = g('lots') ? Array.from(g('lots').selectedOptions).map(o => o.value) : [];
    people[r.dataset.role] = { appointment: { mode: g('amode').value, days: g('amode').value === 'custom' ? parseInt(g('days').value, 10) || 0 : null, basis: 'calendar' }, time: { mode: g('tmode').value }, lots };
  });
  dxSend(key, { value: { default: { appointment: { mode: 'full_contract' }, time: { mode: 'full_time' } }, people } });
}

/* ---------------------------------------------------------------- projects */
function dxProjects(c) {
  const P = c.projects || { items: [], position: {} }, pos = P.position || {}, id = dxId(c.key);
  const sel = new Set([...(c.selected.specific || []), ...(c.selected.general || [])]), gen = new Set(c.selected.general || []);
  const metrics = `<div class="cc-stats dx-metrics"><div><strong>${pos.selected_count || 0}${pos.required_count ? ' / ' + pos.required_count : ''}</strong><small>Selected${pos.required_count ? ' / required' : ''}</small></div><div><strong>${dxKes(pos.selected_value)}</strong><small>Selected contract value (attributable)</small></div><div><strong>${dxKes(pos.qualifying_value)}</strong><small>Evidence-backed qualifying value (${pos.qualifying_count || 0} project${pos.qualifying_count === 1 ? '' : 's'})</small></div><div><strong>${pos.outstanding_count != null ? pos.outstanding_count + ' project(s)' : '—'}${pos.outstanding_value ? ' · ' + dxKes(pos.outstanding_value) : ''}</strong><small>Outstanding qualification</small></div></div>`;
  const tone = { qualifies: 'ok', partly_established: 'live', evidence_outstanding: 'attn', does_not_meet: 'err', unverified: 'attn', individual: 'quiet' };
  const label = { qualifies: 'Qualifies on the evidence', partly_established: 'Partly established', evidence_outstanding: 'Evidence outstanding', does_not_meet: 'Does not meet the criteria', unverified: 'Added by you — unverified', individual: 'Individual experience' };
  const row = x => `<div class="dx-proj${x.attribution === 'individual' ? ' off' : ''}"><label class="dx-pick"><input type="checkbox" value="${esc(x.name)}"${sel.has(x.name) ? ' checked' : ''}${x.attribution === 'individual' ? ' disabled' : ''} aria-label="Select ${esc(x.name)}"></label><div><b>${esc(x.name)}</b> <span class="cc-pill ${tone[x.status]}">${label[x.status]}</span>${x.recommended ? ' <em>Recommended</em>' : ''}<small class="muted">${[x.client, x.value != null ? dxKes(x.value) : null, x.completion ? 'completed ' + x.completion : null, x.role, x.attribution === 'individual' ? 'experience of ' + (x.person || 'an individual') + ' (not the company\'s)' : null, x.share_pct ? 'JV share ' + x.share_pct + '%' : null].filter(Boolean).map(esc).join(' · ')}</small>${x.scope ? `<details><summary>Scope and similarity</summary><p>${esc(x.scope)}</p><p class="muted">${esc(x.similarity || '')}</p></details>` : ''}${dxChecks(x)}<div class="row dx-projrow"><label><span class="sr">Use for ${esc(x.name)}</span><select data-use>${['specific', 'general'].map(u => `<option value="${u}"${(gen.has(x.name) ? 'general' : 'specific') === u ? ' selected' : ''}>${u === 'specific' ? 'Specific (similar) and general experience' : 'General experience only'}</option>`).join('')}</select></label>${x.status !== 'qualifies' ? `<button onclick="dxEvidence('${c.key}', 'completion certificate for ${esc(x.name).replace(/'/g, '')}')">Upload evidence</button>` : ''}</div></div></div>`;
  return `${metrics}${(pos.criteria || []).length ? `<details class="dx-req"><summary>The tender's experience criteria</summary>${pos.criteria.map(t => `<p>${esc(t)}</p>`).join('')}</details>` : ''}<div class="controls"><button onclick="dxSend('${c.key}', {action: 'select_recommended_projects'})">Select all recommended</button><button onclick="dxSend('${c.key}', {action: 'select_applicable_projects'})">Select all applicable</button><button onclick="dxProject()">＋ Add new project</button></div><input class="dx-search" placeholder="Search projects, clients, scope…" oninput="dxFilter(this, '${id}-l')" aria-label="Search projects"><div class="dx-projects" id="${id}-l">${P.items.map(row).join('') || '<p class="muted">No projects in your records yet: add them, or upload the completion certificates.</p>'}</div><p class="muted"><small>Unverified, individual and non-qualifying experience is listed but never counted towards the confirmed qualification; a JV contract counts at the company's share.</small></p><div class="controls">${dxButton('Confirm project selection', `dxProjectsSend('${c.key}')`)}</div>`;
}
function dxProjectsSend(key) {
  const specific = [], general = [];
  document.querySelectorAll(`#${dxId(key)}-l .dx-proj`).forEach(r => { const cb = r.querySelector('input[type=checkbox]'); if (cb && cb.checked) ((r.querySelector('[data-use]') || {}).value === 'general' ? general : specific).push(cb.value); });
  if (!specific.length && !general.length) { toast('Select at least one project', true); return; }
  dxSend(key, { value: { specific, general } });
}
function dxProject() {
  modal(`<h2>Add a project</h2><p class="muted">Added to your company records as unverified: it is listed for selection but does not count towards the confirmed qualification until its completion evidence is read.</p><div class="field"><label for="prName">Project name</label><input id="prName"></div><div class="field"><label for="prClient">Client</label><input id="prClient"></div><div class="field"><label for="prValue">Contract value (KES)</label><input id="prValue" inputmode="decimal"></div><div class="field"><label for="prDone">Completion year</label><input id="prDone" inputmode="numeric"></div><div class="field"><label for="prRole">Your role</label><input id="prRole" value="Main contractor"></div><div class="field"><label for="prScope">Scope</label><textarea id="prScope" rows="2"></textarea></div><div class="field"><label for="prFiles">Completion certificate / contract (optional)</label><input id="prFiles" type="file" multiple></div><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span><button class="primary" onclick="dxProjectSend()">Add project</button></div>`);
}
async function dxProjectSend() {
  const fd = new FormData();
  [['name', 'prName'], ['client', 'prClient'], ['value', 'prValue'], ['completion', 'prDone'], ['role', 'prRole'], ['scope', 'prScope']].forEach(([k, id]) => fd.append(k, $(id).value));
  Array.from($('prFiles').files || []).forEach(f => fd.append('files', f));
  try { await API.form(`/api/v2/projects/${active.id}/projects`, fd); closeModal(); toast('Project added (unverified until its evidence is read)'); await dxAfter(); } catch (e) { fail(e); }
}

/* ---------------------------------------------------------------- equipment */
function dxEquipment(c) {
  const id = dxId(c.key), reg = c.register || [], src = c.sourcing_options || [];
  const lineFor = (r, x, i) => `<div class="dx-erow" data-item="${esc(r.item)}"><div><b>${esc(r.item)}</b>${r.spec && r.spec !== r.item ? `<details><summary>Specification</summary><p>${esc(r.spec)}</p></details>` : ''}<small class="muted">${r.required != null ? 'Required ' + r.required : 'Added by you'} · in your records ${r.inventory != null ? r.inventory : 'none recorded'}${r.compatible != null && r.compatible !== r.inventory ? ' · meeting the specification ' + r.compatible : ''} · evidenced ${r.evidenced || 0}${r.purchased ? ' · purchase evidence ' + r.purchased : ''}${r.page ? ' · tender p' + r.page : ''}</small>${(r.mismatch || []).length ? `<small class="dx-warn">${esc(r.mismatch.join('; '))}</small>` : ''}${i === 0 && (r.conflicts || []).length ? `<small class="dx-warn">${esc(r.conflicts.join('; '))}</small>` : ''}</div><label><span class="sr">Quantity committed for ${esc(r.item)}</span><input data-f="qty" inputmode="numeric" value="${x ? x.quantity : ''}" placeholder="qty"></label><label><span class="sr">Sourcing for ${esc(r.item)}</span><select data-f="src">${src.map(o => `<option value="${o.value}"${(x ? x.sourcing : 'unconfirmed') === o.value ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select></label>${(c.lots || []).length > 1 ? `<label><span class="sr">Lots</span><select data-f="lots" multiple>${c.lots.map(l => `<option${x && (x.lots || []).includes(l) ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></label>` : ''}<small class="${dxEqNeed(r, x) ? 'dx-warn' : 'muted'}">${dxEqNeed(r, x) || (x ? 'Committed' : '')}</small></div>`;
  const lines = reg.map(r => (r.committed && r.committed.length ? r.committed : [null]).map((x, i) => lineFor(r, x, i)).join('')).join('');
  return `<div class="dx-bulk"><p><b>Studio identified ${reg.filter(r => !r.extra).length} equipment requirement${reg.length === 1 ? '' : 's'}.</b> Commit all required equipment: owned up to what your records hold that meets the specification, the rest marked “sourcing unconfirmed” until you say hired or leased.</p>${dxButton('Commit all required equipment', `dxSend('${c.key}', {action: 'commit_equipment'})`)}</div>${(c.lot_conflicts || []).length ? `<div class="dx-warn" role="note">${c.lot_conflicts.map(esc).join('<br>')}</div>` : ''}<div class="dx-etable" id="${id}-e">${lines}</div><div class="controls"><button onclick="dxEquipAdd('${c.key}')">＋ Add equipment</button><button onclick="dxEvidence('${c.key}', 'logbooks, ownership or lease agreements')">Upload ownership / lease evidence</button>${dxButton('Confirm commitments', `dxEquipSend('${c.key}')`)}</div>`;
}
function dxEqNeed(r, x) {
  if (!x) return '';
  if (x.sourcing === 'unconfirmed') return 'Say whether this is owned, hired or leased';
  if (x.sourcing === 'hired' || x.sourcing === 'leased') return `Evidence outstanding: ${x.sourcing === 'hired' ? 'hire' : 'lease'} agreement`;
  if (x.sourcing === 'owned' && (r.evidenced || 0) < (x.quantity || 0)) return 'Evidence outstanding: logbook / ownership documents';
  return '';
}
function dxEquipAdd(key) {
  modal(`<h2>Add equipment</h2><p class="muted">Equipment you will commit beyond the tender's list (or under another description).</p><div class="field"><label for="eqName">Equipment item</label><input id="eqName"></div><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span><button class="primary" onclick="dxEquipAdded('${key}')">Add</button></div>`);
}
function dxEquipAdded(key) {
  const wrap = $(dxId(key) + '-e'), c = dxFind(key) || {}, src = c.sourcing_options || [], name = ($('eqName') || {}).value || '';
  if (!name.trim()) { toast('Name the equipment item', true); return; }
  closeModal();
  wrap.insertAdjacentHTML('beforeend', `<div class="dx-erow" data-item="${esc(name)}"><div><b>${esc(name)}</b><small class="muted">Added by you</small></div><label><input data-f="qty" inputmode="numeric" value="1" aria-label="Quantity"></label><label><select data-f="src" aria-label="Sourcing">${src.map(o => `<option value="${o.value}"${o.value === 'unconfirmed' ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select></label><small></small></div>`);
}
function dxEquipSend(key) {
  const rows = [];
  document.querySelectorAll(`#${dxId(key)}-e .dx-erow`).forEach(r => { const q = parseInt((r.querySelector('[data-f=qty]') || {}).value, 10); if (q > 0) rows.push({ item: r.dataset.item, quantity: q, sourcing: r.querySelector('[data-f=src]').value, lots: r.querySelector('[data-f=lots]') ? Array.from(r.querySelector('[data-f=lots]').selectedOptions).map(o => o.value) : [] }); });
  if (!rows.length) { toast('Enter a quantity for at least one item', true); return; }
  dxSend(key, { value: { rows } });
}

/* ---------------------------------------------------------------- values Studio identified, financing */
function dxConfirmValue(c) {
  const rec = c.recommendation || {}, cur = c.value != null ? c.value : rec.value;
  return `${rec.value != null ? `<div class="dx-bulk"><p><b>${esc(rec.reason || '')}</b></p>${dxButton('Confirm ' + esc(String(rec.value)) + (c.key === 'bid_validity' && /^\d+$/.test(String(rec.value)) ? ' days' : ''), `dxSend('${c.key}', {value: ${JSON.stringify(rec.value).replace(/"/g, '&quot;')}})`)}</div>` : ''}<details><summary>State a different value</summary><div class="cc-answer"><input id="${dxId(c.key)}-v" value="${esc(cur == null ? '' : cur)}" aria-label="${esc(c.text)}">${dxButton('Confirm', `dxSend('${c.key}', {value: $('${dxId(c.key)}-v').value})`, false)}</div>${c.validation && c.validation.rule ? `<small class="muted">Must be ${esc(c.validation.rule)}.</small>` : ''}</details>`;
}
function dxFinancing(c) {
  const id = dxId(c.key), rows = (c.reading || {}).structured || (c.recommendation || {}).value || [{ source: 'own_funds' }];
  const line = x => `<div class="dx-frow"><select data-f="src" aria-label="Source of financing">${c.sources.map(o => `<option value="${o.value}"${x.source === o.value ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}</select><input data-f="amt" inputmode="decimal" placeholder="Amount (KES)" value="${esc(x.amount || '')}" aria-label="Amount"><input data-f="inst" placeholder="Institution (for a facility)" value="${esc(x.institution || '')}" aria-label="Institution"></div>`;
  return `<div id="${id}-f">${(Array.isArray(rows) ? rows : []).map(line).join('')}</div><div class="controls"><button onclick="$('${id}-f').insertAdjacentHTML('beforeend', ${JSON.stringify(line({ source: 'existing_facility' })).replace(/"/g, '&quot;')})">＋ Add a source</button>${dxButton('Confirm', `dxFinSend('${c.key}')`)}</div>`;
}
function dxFinSend(key) { const v = Array.from(document.querySelectorAll(`#${dxId(key)}-f .dx-frow`)).map(r => ({ source: r.querySelector('[data-f=src]').value, amount: r.querySelector('[data-f=amt]').value, institution: r.querySelector('[data-f=inst]').value })); dxSend(key, { value: v }); }

/* ---------------------------------------------------------------- evidence upload inline */
function dxEvidence(key, what) {
  modal(`<h2>Upload ${esc(what)}</h2><p class="muted">Stored in your Company Vault and read by Studio; the assessments that depend on it are refreshed. Your answer stays as it is.</p><div class="field"><label for="evFiles">Files</label><input id="evFiles" type="file" multiple></div><div class="row"><button onclick="closeModal()">Cancel</button><span class="spacer"></span><button class="primary" onclick="dxEvidenceSend('${key}')">Upload</button></div>`);
}
async function dxEvidenceSend(key) {
  const fd = new FormData(); Array.from($('evFiles').files || []).forEach(f => fd.append('files', f));
  if (!fd.has('files')) { toast('Choose a file first', true); return; }
  try { await API.form(`/api/v2/projects/${active.id}/decisions/${dxEnc(key)}/evidence`, fd); closeModal(); toast('Evidence received: Studio reads it and refreshes the assessment'); await dxAfter(); } catch (e) { fail(e); }
}

/* ---------------------------------------------------------------- sending */
async function dxSend(key, body) {
  const c = dxFind(key);
  if (c && c.legal && !body.action && !body.later) {
    const box = $(dxId(key) + '-confirm');
    if (!box || !box.checked) { toast('This is a legal declaration: tick the confirmation first', true); if (box) box.focus(); return; }
    body.confirm = true;
  }
  try {
    const r = await API.json(`/api/v2/projects/${active.id}/decisions/${dxEnc(key)}`, body);
    toast(`${r.state_label}: ${r.state_note || 'recorded'}`.slice(0, 160));
    await dxAfter();
  } catch (e) { fail(e); }
}
async function dxAfter() { document.activeElement && document.activeElement.blur && document.activeElement.blur(); CCR = null; await ccRefresh(false); await dxLoad(true); ccReadiness(); }

/* ---------------------------------------------------------------- the Decisions destination (grouped) */
function dxGroups() {
  if (!CCD) return '';
  const list = CCD.decisions;
  const open = list.filter(c => ['outstanding', 'recommended', 'requires_review', 'deferred'].includes(c.state));
  const evid = list.filter(c => ['provisionally_committed', 'evidence_outstanding'].includes(c.state));
  const done = list.filter(c => ['confirmed', 'answered'].includes(c.state));
  const by = {}; open.forEach(c => (by[c.group] = by[c.group] || []).push(c));
  const card = c => `<article class="card dx-card"><h3>${esc(c.text)}</h3>${dxControl(c)}</article>`;
  const lots = CCD.lots && CCD.lots.note ? `<p class="dx-note attn">Multi-lot: ${esc(CCD.lots.note)}</p>` : '';
  return `${lots}${Object.entries(by).map(([g, cs]) => `<h3 class="cc-sub attn">${esc(g)} <span class="cc-count quiet">${cs.length}</span></h3><div class="dx-list">${cs.map(card).join('')}</div>`).join('')}${evid.length ? `<h3 class="cc-sub attn">Committed — evidence or confirmation outstanding <span class="cc-count quiet">${evid.length}</span></h3><p class="muted">An answer is not evidence: these stay open until the evidence is read. A provisional commitment is not professional approval.</p><div class="dx-list">${evid.map(card).join('')}</div>` : ''}${done.length ? `<details class="dx-done"><summary>Recorded decisions (${done.length}) — change any of them</summary><div class="dx-list">${done.map(c => `<article class="card dx-card"><h3>${esc(c.text)}</h3><p class="muted">${esc(c.display || '')}${c.history.length > 1 ? ` · revision ${c.history[c.history.length - 1].revision}` : ''}</p>${dxControl(c)}</article>`).join('')}</div></details>` : ''}`;
}
