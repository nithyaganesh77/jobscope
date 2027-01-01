'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
/** Only ordinary web links may become an href. */
const href = (v) => (/^https?:\/\//i.test(String(v ?? '')) ? esc(v) : '');
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

const store = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem(`jobscope.${key}`)) ?? fallback; } catch { return fallback; }
  },
  set(key, value) { localStorage.setItem(`jobscope.${key}`, JSON.stringify(value)); },
};

const state = {
  sites: [], presets: [], picked: new Set(), preset: null, profile: null,
  run: null, jobs: [], open: null, verdict: null, marks: store.get('marks', {}), stream: null, live: null,
};

async function api(path, options = {}) {
  const init = { ...options };
  if (init.body !== undefined) {
    init.body = JSON.stringify(init.body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  let res;
  try { res = await fetch(path, init); } catch { throw new Error('JobScope is not responding. Check that it is still running.'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join('. ') : data.detail;
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return data;
}

let toastTimer;
function toast(message) {
  $('#toast').textContent = message;
  $('#toast').classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').classList.remove('on'), 3200);
}

/* ---------- token inputs ---------- */

class Tokens {
  constructor(id, onChange = () => {}) {
    this.box = $(`#${id}`);
    this.input = $('input', this.box);
    this.hint = this.input.placeholder;
    this.values = [];
    this.onChange = onChange;
    this.box.addEventListener('click', (e) => {
      const btn = e.target.closest('button');
      if (btn) { this.values.splice(Number(btn.dataset.i), 1); this.draw(); this.onChange(); }
      this.input.focus();
    });
    this.input.addEventListener('keydown', (e) => {
      if (e.key === ',' || (e.key === 'Enter' && this.input.value.trim())) { e.preventDefault(); this.commit(); }
      else if (e.key === 'Backspace' && !this.input.value && this.values.length) { this.values.pop(); this.draw(); this.onChange(); }
    });
    this.input.addEventListener('blur', () => this.commit());
    this.input.addEventListener('paste', () => setTimeout(() => this.input.value.includes(',') && this.commit()));
  }
  commit() {
    const added = this.input.value.split(',').map((v) => v.trim()).filter(Boolean);
    this.input.value = '';
    if (added.length) { this.set([...this.values, ...added]); this.onChange(); }
  }
  set(values) {
    const seen = new Set();
    this.values = (values || []).filter((v) => !seen.has(v.toLowerCase()) && seen.add(v.toLowerCase()));
    this.draw();
  }
  get() { this.commit(); return [...this.values]; }
  draw() {
    $$('.token', this.box).forEach((t) => t.remove());
    this.input.insertAdjacentHTML('beforebegin', this.values.map((v, i) =>
      `<span class="token">${esc(v)}<button type="button" data-i="${i}" aria-label="Remove ${esc(v)}">×</button></span>`).join(''));
    this.input.placeholder = this.values.length ? '' : this.hint;
  }
}

const formChanged = () => { countFilters(); saveForm(); };
const tokens = {
  roles: new Tokens('roles', formChanged), places: new Tokens('places', formChanged), countries: new Tokens('countries', () => { formChanged(); if (state.preset === 'visa_sponsorship') applyPreset(state.preset); }),
  must: new Tokens('must', formChanged), exclude: new Tokens('exclude', formChanged),
  skills: new Tokens('p-skills'), relocate: new Tokens('p-relocate'), auth: new Tokens('p-auth'),
};

/* ---------- navigation and theme ---------- */

const VIEWS = ['search', 'check', 'history', 'sites', 'profile'];
function route() {
  const name = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'search';
  VIEWS.forEach((v) => { $(`#view-${v}`).hidden = v !== name; });
  $$('#nav a').forEach((a) => (a.dataset.view === name ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
  closeReader();
  scrollTo(0, 0);
  const load = { history: loadHistory, sites: drawSites, profile: fillProfile }[name];
  if (load) Promise.resolve(load()).catch((e) => toast(e.message));
}
addEventListener('hashchange', route);

$('#theme').addEventListener('click', () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  root.dataset.theme = dark ? 'light' : 'dark';
  localStorage.setItem('jobscope.theme', root.dataset.theme);
});

/* ---------- search form ---------- */

const TYPES = [['full-time', 'Full-time'], ['internship', 'Internship'], ['graduate', 'Graduate programme'], ['contract', 'Contract'], ['part-time', 'Part-time']];
const DEFAULTS = {
  countries: [], must: [], exclude: ['Senior', 'Sr', 'Lead', 'Principal', 'Staff', 'Director'], types: [], exp: 'any', mode: 'any', days: '',
  similar: true, open: true, visa: false, translate: true, total: 40, per: 10, pages: 3,
};
const ACCESS = { api: 'Official API', rss: 'Feed', auto: 'Reads the site', manual: 'You open it', directory: 'Reference only', custom: 'Your link' };
$('#types').innerHTML = TYPES.map(([v, l]) => `<label><input type="checkbox" value="${v}"> ${l}</label>`).join('');

function readFilters() {
  return {
    countries: tokens.countries.values, must: tokens.must.values, exclude: tokens.exclude.values,
    types: $$('#types input:checked').map((i) => i.value),
    exp: $('#f-exp').value, mode: $('#f-mode').value, days: $('#f-days').value,
    similar: $('#f-similar').checked, open: $('#f-open').checked, visa: $('#f-visa').checked, translate: $('#f-translate').checked,
    total: Number($('#f-total').value) || DEFAULTS.total, per: Number($('#f-per').value) || DEFAULTS.per, pages: Number($('#f-pages').value) || DEFAULTS.pages,
  };
}
function writeFilters(f) {
  const v = { ...DEFAULTS, ...f };
  ['countries', 'must', 'exclude'].forEach((k) => tokens[k].set(v[k]));
  $$('#types input').forEach((i) => { i.checked = v.types.includes(i.value); });
  $('#f-exp').value = v.exp; $('#f-mode').value = v.mode; $('#f-days').value = v.days;
  ['similar', 'open', 'visa', 'translate'].forEach((k) => { $(`#f-${k}`).checked = v[k]; });
  $('#f-total').value = v.total; $('#f-per').value = v.per; $('#f-pages').value = v.pages;
  countFilters();
}
function countFilters() {
  const now = readFilters();
  const n = Object.keys(DEFAULTS).filter((k) => JSON.stringify(now[k]) !== JSON.stringify(DEFAULTS[k])).length;
  $('#filter-count').textContent = n;
  $('#filter-count').hidden = !n;
}
function saveForm() {
  store.set('form', { roles: tokens.roles.values, places: tokens.places.values, filters: readFilters(), preset: state.preset, picked: [...state.picked], custom: $('#custom').value });
}
$('#filters').addEventListener('change', formChanged);
$('#custom').addEventListener('input', () => { saveForm(); countSites(); });
$('#reset-filters').addEventListener('click', () => { writeFilters({}); saveForm(); });
for (const [btn, panel] of [['#toggle-filters', '#filters'], ['#toggle-sites', '#picker']]) {
  $(btn).addEventListener('click', () => {
    const show = $(panel).hidden;
    $(panel).hidden = !show;
    $(btn).setAttribute('aria-expanded', show);
  });
}

function presetMatch(id, s) {
  const region = s.region.toLowerCase();
  const wanted = tokens.countries.values.map((c) => c.toLowerCase());
  return {
    india: region === 'india' || (region === 'global' && s.category === 'aggregator'),
    remote_worldwide: s.category === 'remote_startup',
    visa_sponsorship: s.category === 'visa_relocation' || (s.country && wanted.includes(s.country.toLowerCase())),
    ai_robotics: s.category === 'ai_robotics_engineering',
    research_un: s.category === 'research_intl_org',
    api_only: s.access === 'api' || s.access === 'rss',
  }[id];
}
function applyPreset(id) {
  state.preset = id;
  state.picked = new Set(state.sites.filter((s) => s.access !== 'directory' && presetMatch(id, s)).map((s) => s.id));
  drawPresets(); drawPicker(); saveForm();
}
function drawPresets() {
  $('#presets').innerHTML = state.presets.map((p) =>
    `<button type="button" data-id="${esc(p.id)}" title="${esc(p.description)}" aria-pressed="${state.preset === p.id}">${esc(p.name)}</button>`).join('');
}
$('#presets').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) applyPreset(b.dataset.id); });

const shownSites = () => {
  const q = $('#pick-q').value.trim().toLowerCase();
  const region = $('#pick-region').value;
  const access = $('#pick-access').value;
  return state.sites.filter((s) => s.access !== 'directory' && (!region || s.region === region) && (!access || s.access === access)
    && (!q || `${s.name} ${s.url}`.toLowerCase().includes(q)));
};
const customUrls = () => $('#custom').value.split(/\s+/).filter(Boolean);
function countSites() {
  const chosen = state.sites.filter((s) => state.picked.has(s.id));
  const manual = chosen.filter((s) => s.access === 'manual').length;
  $('#site-count').textContent = `${chosen.length + customUrls().length}${manual ? ` (${manual} you open yourself)` : ''}`;
}
function drawPicker() {
  const list = shownSites();
  $('#pick-list').innerHTML = list.map((s) => `<label><input type="checkbox" value="${s.id}" ${state.picked.has(s.id) ? 'checked' : ''}><span>${esc(s.name)}<small>${esc(s.country || s.region)}, ${esc(ACCESS[s.access].toLowerCase())}</small></span></label>`).join('')
    || '<p class="dim">No sites match.</p>';
  $('#pick-shown').textContent = `${plural(list.length, 'site')} shown`;
  countSites();
}
const pickedByHand = () => { state.preset = null; drawPresets(); countSites(); saveForm(); };
$('#pick-list').addEventListener('change', (e) => { const id = Number(e.target.value); if (e.target.checked) state.picked.add(id); else state.picked.delete(id); pickedByHand(); });
$('#pick-all').addEventListener('click', () => { shownSites().forEach((s) => state.picked.add(s.id)); pickedByHand(); drawPicker(); });
$('#pick-none').addEventListener('click', () => { state.picked.clear(); pickedByHand(); drawPicker(); });
['#pick-q', '#pick-region', '#pick-access'].forEach((s) => $(s).addEventListener('input', drawPicker));

$('#search-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const roles = tokens.roles.get();
  const places = tokens.places.get();
  const custom = customUrls();
  ['countries', 'must', 'exclude'].forEach((k) => tokens[k].commit());
  if (!roles.length) { toast('Add at least one role.'); tokens.roles.input.focus(); return; }
  if (!state.picked.size && !custom.length) { toast('Choose where to search first.'); if ($('#picker').hidden) $('#toggle-sites').click(); return; }
  const bad = custom.find((u) => !/^https?:\/\//i.test(u));
  if (bad) { toast(`This is not a web address: ${bad}`); return; }
  const f = readFilters();
  startSearch({
    sites: [...state.picked], preset: null, custom_urls: custom, roles, locations: places, countries: f.countries,
    include_similar_titles: f.similar, translate_keywords: f.translate, work_mode: f.mode, remote_open_to_my_country: f.open,
    visa_sponsorship_required: f.visa, job_types: f.types, experience_level: f.exp, posted_within_days: f.days ? Number(f.days) : null,
    keywords_must: f.must, keywords_exclude: f.exclude, max_jobs_total: f.total, max_jobs_per_site: f.per, max_pages_per_site: f.pages, use_profile: true,
  });
});

/* ---------- running a search ---------- */

async function startSearch(body) {
  if (state.live) { toast('A search is already running. Stop it first.'); return; }
  $('#go').disabled = true;
  try {
    const { run_id: id } = await api('/api/search', { method: 'POST', body });
    follow(id);
    $('#progress').scrollIntoView({ block: 'center' });
  } catch (err) {
    toast(err.message);
    $('#go').disabled = false;
  }
}

function follow(id) {
  state.live = id;
  $('#go').disabled = true;
  $('#stop').disabled = false;
  $('#progress').hidden = false;
  $('#empty').hidden = true;
  $('#prog-title').textContent = 'Searching sites';
  $('#prog-line').textContent = 'Starting';
  $('#prog-log').innerHTML = '';
  $('#prog-bar').style.width = '3%';
  let found = 0;
  let matched = 0;
  const es = new EventSource(`/api/runs/${encodeURIComponent(id)}/events`);
  state.stream = es;
  const finish = async (message) => {
    es.close();
    state.live = null;
    $('#go').disabled = false;
    $('#progress').hidden = true;
    if (message) toast(message);
    await openRun(id).catch((e) => toast(e.message));
  };
  es.addEventListener('progress', (ev) => {
    const p = JSON.parse(ev.data);
    const li = document.createElement('li');
    li.textContent = p.site_health?.error ? `${p.message} (${p.site_health.error})` : p.message;
    $('#prog-log').append(li);
    if (p.stage === 'site') {
      found += p.site_health.found;
      matched += p.site_health.matched;
      $('#prog-line').textContent = `${p.current} of ${p.total} sites done. ${plural(found, 'job')} found, ${matched} worth reading.`;
      $('#prog-bar').style.width = `${3 + 47 * (p.current / p.total)}%`;
    } else if (p.stage === 'extract') {
      const failed = p.payload.failures ? ` ${p.payload.failures} could not be read by the AI.` : '';
      $('#prog-title').textContent = 'Reading postings';
      $('#prog-line').textContent = `${p.current} of ${p.total} compared with your profile.${failed}`;
      $('#prog-bar').style.width = `${50 + 50 * (p.current / p.total)}%`;
    } else if (p.stage === 'done' || p.stage === 'error') finish(p.message);
  });
  // The browser also reports the normal end of the stream here
  es.onerror = () => { if (state.live === id) finish(''); };
}
$('#stop').addEventListener('click', async () => {
  $('#stop').disabled = true;
  await api(`/api/runs/${encodeURIComponent(state.live)}/cancel`, { method: 'POST' }).catch((e) => toast(e.message));
});

/* ---------- results ---------- */

const VERDICTS = [
  ['Eligible', 'You qualify', 'v-ok'], ['Partially eligible', 'Partly', 'v-mid'], ['Unknown', 'Check yourself', 'v-un'],
  ['Not eligible', 'Not a fit', 'v-no'], ['failed', 'Not analysed', 'v-fail'],
];
// Runs saved by the first version carry the flag on the requirements only
const hasFailed = (rec) => rec.eligibility.analysis_failed || rec.requirements.extraction_failed;
const kind = (rec) => (hasFailed(rec) ? 'failed' : rec.eligibility.verdict);
const look = (rec) => { const [, label, cls] = VERDICTS.find(([k]) => k === kind(rec)); return { label, cls }; };
const skillsOf = (rec) => (hasFailed(rec) ? null : rec.eligibility.skills_match_percent);
const placeOf = (r) => {
  const all = r.location?.length ? r.location : [r.country].filter(Boolean);
  const text = all.slice(0, 2).join(', ') + (all.length > 2 ? ` and ${all.length - 2} more` : '');
  return [text, r.work_mode === 'remote' && !/remote/i.test(text) ? 'Remote' : r.work_mode === 'hybrid' ? 'Hybrid' : ''].filter(Boolean).join(', ') || 'Location not given';
};

const CHECKS = {
  degree: 'Degree', branch: 'Branch', graduation_year: 'Graduation year', cgpa: 'CGPA', school_percentage: '10th and 12th marks', backlogs: 'Backlogs',
  experience: 'Experience', location: 'Location', visa_sponsorship: 'Visa', remote_country: 'Hires from your country', language: 'Language', citizenship_or_clearance: 'Citizenship or clearance',
};
const checkName = (c) => CHECKS[c.check] || c.check;

/** One sentence that says what decided the verdict. */
function reason(rec) {
  const e = rec.eligibility;
  if (hasFailed(rec)) return 'The AI could not read this posting.';
  const failed = e.hard_checks.filter((c) => c.status === 'fail');
  if (failed.length) return failed.map((c) => c.reason).join('. ');
  const missing = e.missing_required_skills;
  const pct = e.skills_match_percent;
  if (e.verdict === 'Eligible') return missing.length ? `Meets every stated rule. Missing ${missing.slice(0, 2).join(' and ')}.` : 'Meets every stated rule and skill.';
  if (e.verdict === 'Unknown') return 'The posting leaves out most of the rules.';
  if (pct !== null && pct < 70) return `You have ${e.matched_skills.length} of the ${e.matched_skills.length + missing.length + e.missing_preferred_skills.length} skills it names.`;
  const open = e.hard_checks.filter((c) => c.status === 'unknown').map((c) => checkName(c).toLowerCase());
  return open.length ? `Check: ${open.join(', ')}.` : 'No skills are listed, so check the details.';
}

async function openRun(id) {
  const data = await api(`/api/runs/${encodeURIComponent(id)}`);
  showRun(data.summary, data.jobs);
}
function showRun(summary, jobs) {
  state.run = summary;
  state.jobs = jobs;
  state.verdict = null;
  state.open = null;
  $('#empty').hidden = true;
  $('#results').hidden = false;
  $('#res-show').value = 'open';
  $('#res-q').value = '';
  const n = jobs.length;
  $('#res-title').textContent = n ? plural(n, 'job') : { failed: 'This search failed', cancelled: 'Search stopped', running: 'Still searching' }[summary.status] || 'No jobs matched';
  const when = new Date(summary.created_at).toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
  const empty = !n && summary.status === 'completed' ? (summary.total_found ? ` ${plural(summary.total_found, 'job')} found, but none passed your filters.` : ' The sites returned no jobs. See what happened on each site below.') : '';
  $('#res-sub').textContent = `${summary.roles.join(', ')}. Searched ${when}.${summary.error ? ` ${summary.error}` : ''}${empty}`;
  $('#export').hidden = !n;
  $$('#export a').forEach((a) => { a.href = `/api/runs/${encodeURIComponent(summary.run_id)}/export?format=${a.dataset.fmt}`; });
  const failed = jobs.filter(hasFailed);
  const note = $('#fail-note');
  note.hidden = !failed.length;
  if (failed.length) {
    const why = [...new Set(failed.map((r) => r.requirements.extraction_error).filter(Boolean))].join('; ');
    note.innerHTML = `<span><b>${failed.length === 1 ? '1 job was' : `${failed.length} jobs were`} not analysed.</b> ${esc(why || 'The AI did not answer.')}</span><button type="button" class="btn quiet" id="retry">Try again</button>`;
  }
  ['.verdicts', '.tools', '.split'].forEach((s) => { $(s, $('#results')).hidden = !n; });
  drawVerdicts(); drawBySite(); drawJobs();
}
$('#fail-note').addEventListener('click', async (e) => {
  const btn = e.target.closest('#retry');
  if (!btn) return;
  btn.disabled = true;
  btn.textContent = 'Reading again';
  const id = state.run.run_id;
  try {
    const data = await api(`/api/runs/${encodeURIComponent(id)}/retry`, { method: 'POST' });
    if (state.run.run_id === id) showRun(data.summary, data.jobs);
    toast(data.summary.extraction_failures ? 'Some jobs still could not be read.' : 'All jobs analysed.');
  } catch (err) { toast(err.message); btn.disabled = false; btn.textContent = 'Try again'; }
});

const markOf = (rec) => state.marks[rec.fingerprint] || {};
function visible() {
  const show = $('#res-show').value;
  const q = $('#res-q').value.trim().toLowerCase();
  const sort = $('#res-sort').value;
  const rank = (r) => VERDICTS.findIndex(([k]) => k === kind(r));
  const posted = (r) => Date.parse(r.requirements.posted_date) || 0;
  const list = state.jobs.filter((r) => {
    const m = markOf(r);
    if (show === 'hidden' ? !m.hidden : m.hidden) return false;
    if ((show === 'new' && !r.is_new) || (show === 'saved' && !m.saved) || (show === 'applied' && !m.applied)) return false;
    if (state.verdict && kind(r) !== state.verdict) return false;
    const x = r.requirements;
    return !q || `${x.job_title} ${x.company} ${x.location.join(' ')} ${x.required_skills.join(' ')}`.toLowerCase().includes(q);
  });
  const bySkill = (a, b) => (skillsOf(b) ?? -1) - (skillsOf(a) ?? -1);
  return list.sort({
    fit: (a, b) => rank(a) - rank(b) || bySkill(a, b), skills: bySkill, date: (a, b) => posted(b) - posted(a),
    company: (a, b) => a.requirements.company.localeCompare(b.requirements.company),
  }[sort]);
}
function drawVerdicts() {
  $('#verdicts').innerHTML = VERDICTS.map(([key, label, cls]) => {
    const n = state.jobs.filter((r) => kind(r) === key).length;
    return n ? `<button type="button" class="${cls}" style="--n:${n}" data-k="${key}" aria-pressed="${state.verdict === key}"><b>${n}</b>${label}</button>` : '';
  }).join('');
}
$('#verdicts').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  state.verdict = state.verdict === b.dataset.k ? null : b.dataset.k;
  drawVerdicts(); drawJobs();
});
['#res-q', '#res-show', '#res-sort'].forEach((s) => $(s).addEventListener('input', () => drawJobs()));

function drawJobs() {
  const list = visible();
  if (!list.some((r) => r.fingerprint === state.open)) state.open = list[0]?.fingerprint ?? null;
  $('#jobs').innerHTML = list.map((rec) => {
    const r = rec.requirements;
    const m = markOf(rec);
    const { label, cls } = look(rec);
    const pct = skillsOf(rec);
    return `<li class="job ${cls}"><button type="button" data-fp="${esc(rec.fingerprint)}" aria-current="${rec.fingerprint === state.open}">
      <strong>${esc(r.job_title)}${rec.is_new ? '<span class="tag">New</span>' : ''}${m.applied ? '<span class="tag soft">Applied</span>' : m.saved ? '<span class="tag soft">Saved</span>' : ''}</strong>
      <span class="side"><span class="pill">${label}</span>${pct === null || pct === undefined ? '' : `<span class="pct">${Math.round(pct)}% skills</span>`}</span>
      <span class="meta">${esc(r.company)}, ${esc(placeOf(r))}</span>
      <span class="why">${esc(reason(rec))}</span></button></li>`;
  }).join('') || `<li class="none">No jobs here. <button type="button" class="btn quiet" id="show-all">Show all jobs</button></li>`;
  drawDetail();
}
$('#jobs').addEventListener('click', (e) => {
  if (e.target.id === 'show-all') {
    state.verdict = null; $('#res-q').value = ''; $('#res-show').value = 'open';
    drawVerdicts(); drawJobs();
    return;
  }
  const b = e.target.closest('[data-fp]');
  if (!b) return;
  state.open = b.dataset.fp;
  $$('#jobs [data-fp]').forEach((x) => x.setAttribute('aria-current', x === b));
  drawDetail();
  $('#detail').scrollTop = 0;
  if (matchMedia('(max-width:860px)').matches) { document.body.classList.add('reading'); $('#detail').focus(); }
});
$('#jobs').addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const all = $$('#jobs [data-fp]');
  const next = all[all.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)];
  if (next) { e.preventDefault(); next.focus(); if (!matchMedia('(max-width:860px)').matches) next.click(); }
});
function closeReader() {
  if (!document.body.classList.contains('reading')) return;
  document.body.classList.remove('reading');
  $(`#jobs [aria-current=true]`)?.focus();
}
addEventListener('keydown', (e) => { if (e.key === 'Escape') closeReader(); });

const ICON = { pass: '<path d="M5 12.5l4.5 4.5L19 7.5"/>', fail: '<path d="M6 6l12 12M18 6L6 18"/>', unknown: '<path d="M9 9.5a3 3 0 115 2.2c-1.2.9-2 1.5-2 2.8M12 18v.1"/>' };
const TONE = { pass: 'v-ok', fail: 'v-no', unknown: 'v-un' };
const STATUS_WORD = { pass: 'Met', fail: 'Not met', unknown: 'Unclear' };
const chips = (items, cls) => (items.length ? `<div class="chips ${cls}">${items.map((s) => `<span>${esc(s)}</span>`).join('')}</div>` : '');

function detailHtml(rec, { saved = true } = {}) {
  const r = rec.requirements;
  const e = rec.eligibility;
  const failed = hasFailed(rec);
  const { label, cls } = look(rec);
  const m = markOf(rec);
  const link = href(r.apply_url) || href(r.source_url);
  const unverified = /only on an aggregator/i;
  const warnings = e.caution_flags.filter((f) => !unverified.test(f));
  const order = { fail: 0, unknown: 1, pass: 2 };
  const checks = [...e.hard_checks].sort((a, b) => order[a.status] - order[b.status]);
  const pct = skillsOf(rec);
  const facts = [
    ['Where', placeOf(r)], ['Experience', r.experience.text || (r.experience.min_years != null ? `${r.experience.min_years}+ years` : '')], ['Pay', r.compensation.text],
    ['Job type', r.job_type && r.job_type[0].toUpperCase() + r.job_type.slice(1)],
    ['Education', [...r.education.degrees, r.education.graduation_years.length ? `batch ${r.education.graduation_years.join(', ')}` : ''].filter(Boolean).join(', ')],
    ['Visa sponsorship', { offered: 'Offered', not_offered: 'Not offered' }[r.work_authorization.visa_sponsorship]], ['Apply by', r.application_deadline], ['Bond', r.bond_or_service_agreement],
    ['Found on', rec.sites_found_on.join(', ')],
    ['Employer page', r.verified_on_employer_site ? 'Confirmed' : 'Not confirmed. Look for it on the company site before applying'],
  ].filter(([, v]) => v);
  return `${saved ? '<button type="button" class="btn quiet back" data-act="back">Back to jobs</button>' : ''}
    <header class="${cls}"><span class="pill">${label}</span><h2>${esc(r.job_title)}</h2><p>${esc(r.company)}</p></header>
    <p class="verdict-line">${esc(reason(rec))}${failed && r.extraction_error ? ` ${esc(r.extraction_error)}.` : ''}</p>
    <div class="row">${link ? `<a class="btn primary" href="${link}" target="_blank" rel="noopener noreferrer">${r.verified_on_employer_site ? 'Apply on company site' : 'Open posting'}</a>` : ''}
      ${saved ? `<button type="button" class="btn quiet" data-act="saved" aria-pressed="${!!m.saved}">${m.saved ? 'Saved' : 'Save'}</button>
      <button type="button" class="btn quiet" data-act="applied" aria-pressed="${!!m.applied}">${m.applied ? 'Applied' : 'Mark applied'}</button>
      <button type="button" class="btn quiet" data-act="hidden" aria-pressed="${!!m.hidden}">${m.hidden ? 'Unhide' : 'Hide'}</button>` : ''}</div>
    ${warnings.length ? `<div class="callout bad"><b>Be careful with this one</b><ul>${warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
    ${failed ? '' : `<section><h3>Skills</h3>${pct == null ? '<p class="dim">The posting names no skills.</p>' : `<p>${Math.round(pct)}% of the required skills</p><div class="skills-bar"><i style="width:${Math.min(100, pct)}%"></i></div>`}
      ${chips(e.matched_skills, 'v-ok')}${chips(e.missing_required_skills, 'v-no')}${chips(e.missing_preferred_skills, 'v-un')}
      ${e.missing_required_skills.length || e.missing_preferred_skills.length ? '<p class="dim">Green: you have it, so name it in your resume. Red: required and missing. Grey: nice to have.</p>' : ''}</section>`}
    ${checks.length ? `<section><h3>Rules</h3><ul class="rules">${checks.map((c) => `<li class="${TONE[c.status]}"><svg viewBox="0 0 24 24" role="img" aria-label="${STATUS_WORD[c.status]}">${ICON[c.status]}</svg><div><b>${esc(checkName(c))}</b><span>${esc(c.reason)}</span></div></li>`).join('')}</ul></section>` : ''}
    <dl class="facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    ${e.prep_tips.length ? `<section><h3>Prepare</h3><ul class="tips">${e.prep_tips.map((t) => `<li>${esc(t)}</li>`).join('')}</ul></section>` : ''}
    ${r.evidence_quotes.length ? `<details class="more"><summary>What the posting says</summary>${r.evidence_quotes.map((q) => `<blockquote>"${esc(q.quote)}"${q.translation ? `<br>${esc(q.translation)}` : ''}<small>${esc(q.field.replace(/_/g, ' '))}</small></blockquote>`).join('')}</details>` : ''}
    ${failed && r.raw_text_fallback ? `<details class="more" open><summary>Original text</summary><p style="white-space:pre-line;overflow-wrap:anywhere">${esc(r.raw_text_fallback.slice(0, 6000))}</p></details>` : ''}`;
}
function drawDetail() {
  const rec = state.jobs.find((r) => r.fingerprint === state.open);
  $('#detail').hidden = !rec;
  if (rec) $('#detail').innerHTML = detailHtml(rec);
  else document.body.classList.remove('reading');
}
$('#detail').addEventListener('click', (e) => {
  const act = e.target.closest('[data-act]')?.dataset.act;
  if (!act) return;
  if (act === 'back') { closeReader(); return; }
  const fp = state.open;
  const mark = { ...state.marks[fp], [act]: !state.marks[fp]?.[act] };
  state.marks[fp] = mark;
  store.set('marks', state.marks);
  if (act === 'hidden') { closeReader(); toast(mark.hidden ? 'Hidden. Find it again under "Hidden".' : 'Back in your list.'); }
  drawJobs();
  $(`#detail [data-act=${act}]`)?.focus({ preventScroll: true });
});

function siteStatus(h) {
  if (h.status === 'ok') return h.error ? `${plural(h.found, 'job')} found. ${h.error}` : `${plural(h.found, 'job')} found, ${h.matched} matched`;
  if (h.status.startsWith('needs API key')) return `${h.status[0].toUpperCase()}${h.status.slice(1)}`;
  return { 'blocked by robots.txt': 'Does not allow automated reading', 'anti-bot challenge': 'Blocked automated reading', 'login required': 'Needs you to sign in', 'rate limited': 'Asked us to slow down' }[h.status] || h.error || h.status;
}
function drawBySite() {
  const health = state.run.site_health;
  const open = health.filter((h) => href(h.deep_link));
  const rest = health.filter((h) => !href(h.deep_link));
  $('#by-site').innerHTML = `${open.length ? `<h2>Search these yourself</h2><p class="dim">These sites don't allow automated reading. Open one with your search filled in, then paste any job you like into <a href="#check">Check a job</a>.</p><div class="opens">${open.map((h) => `<a class="btn quiet" href="${href(h.deep_link)}" target="_blank" rel="noopener noreferrer">${esc(h.site_name)}</a>`).join('')}</div>` : ''}
    ${rest.length ? `<details><summary>What happened on each site</summary><ul>${rest.map((h) => `<li><b>${esc(h.site_name)}</b><span class="dim">${esc(siteStatus(h))}</span><span>${h.matched || ''}</span></li>`).join('')}</ul></details>` : ''}`;
}

/* ---------- check a job ---------- */

$('#check-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const url = $('#c-url').value.trim();
  const text = $('#c-text').value.trim();
  if (!url && !text) { toast('Add a link or paste the text.'); return; }
  $('#c-go').disabled = true;
  $('#c-status').textContent = 'Reading the posting';
  try {
    const d = await api('/api/extract', { method: 'POST', body: { url: url || null, text: text || null } });
    const box = $('#c-result');
    box.innerHTML = detailHtml({ fingerprint: '', is_new: false, sites_found_on: [d.requirements.source_site], ...d }, { saved: false });
    box.hidden = false;
    $('#c-status').textContent = '';
    box.scrollIntoView({ block: 'start' });
  } catch (err) { $('#c-status').textContent = err.message; } finally { $('#c-go').disabled = false; }
});

/* ---------- history ---------- */

let runs = [];
async function loadHistory() {
  runs = (await api('/api/runs')).runs;
  const word = { completed: '', running: 'Running', failed: 'Failed', cancelled: 'Stopped' };
  $('#runs').innerHTML = runs.map((r, i) => `<div class="run"><strong>${esc(r.roles.join(', '))}</strong>
    <span class="dim">${esc(new Date(r.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }))}. ${word[r.status] ? `${word[r.status]}. ` : ''}${plural(r.total_deduped, 'job')}, ${r.new_jobs_count} new${r.extraction_failures ? `, ${r.extraction_failures} not analysed` : ''}.</span>
    <div class="row"><button type="button" class="btn quiet" data-open="${i}">Open</button>${r.request ? `<button type="button" class="btn quiet" data-again="${i}">Search again</button>` : ''}</div></div>`).join('')
    || '<p class="none">Your searches will be listed here.</p>';
}
$('#runs').addEventListener('click', async (e) => {
  const { open, again } = e.target.dataset;
  if (open === undefined && again === undefined) return;
  const run = runs[Number(open ?? again)];
  location.hash = '#search';
  if (again !== undefined) { startSearch(run.request); return; }
  if (run.run_id === state.live) return;
  await openRun(run.run_id).catch((err) => toast(err.message));
  $('#results').scrollIntoView();
});

/* ---------- sites ---------- */

function drawSites() {
  const q = $('#s-q').value.trim().toLowerCase();
  const [region, cat, access] = ['#s-region', '#s-cat', '#s-access'].map((s) => $(s).value);
  const list = state.sites.filter((s) => (!region || s.region === region) && (!cat || s.category === cat) && (!access || s.access === access)
    && (!q || `${s.name} ${s.url} ${s.notes}`.toLowerCase().includes(q)));
  $('#s-count').textContent = plural(list.length, 'site');
  $('#site-rows').innerHTML = list.map((s) => `<div class="site" data-id="${s.id}">
    <div><a href="${href(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.name)}</a><small>${esc([s.country || s.region, catName(s.category)].join(', '))}</small></div>
    <small>${s.last_status ? `Last search: ${esc(s.last_status)}${s.last_jobs_found ? `, ${plural(s.last_jobs_found, 'job')}` : ''}` : 'Not searched yet'}</small>
    <select aria-label="How ${esc(s.name)} is searched" data-k="access">${Object.entries(ACCESS).filter(([k]) => k !== 'custom').map(([k, v]) => `<option value="${k}" ${s.access === k ? 'selected' : ''}>${v}</option>`).join('')}</select>
    <input aria-label="Note for ${esc(s.name)}" data-k="notes" placeholder="Add a note" value="${esc(s.notes)}"></div>`).join('');
}
const catName = (c) => c.replace(/_/g, ' ').replace(/\b(ai|intl|un)\b/g, (w) => ({ ai: 'AI', intl: 'international', un: 'UN' }[w]));
['#s-q', '#s-region', '#s-cat', '#s-access'].forEach((s) => $(s).addEventListener('input', drawSites));
$('#site-rows').addEventListener('change', async (e) => {
  const id = Number(e.target.closest('.site').dataset.id);
  try {
    const updated = await api(`/api/sites/${id}/override`, { method: 'PUT', body: { [e.target.dataset.k]: e.target.value } });
    state.sites[state.sites.findIndex((s) => s.id === id)] = updated;
    drawPicker();
    toast(`${updated.name} saved.`);
  } catch (err) { toast(err.message); }
});

/* ---------- profile ---------- */

const P = { '#p-name': 'name', '#p-loc': 'location', '#p-country': 'home_country' };
const E = { '#p-degree': 'degree', '#p-branch': 'branch' };
const N = { '#p-year': 'graduation_year', '#p-cgpa': 'cgpa', '#p-10': 'tenth_percent', '#p-12': 'twelfth_percent' };
const LEVELS = ['basic', 'intermediate', 'conversational', 'fluent', 'native'];
const langRow = (l = { language: '', level: 'fluent' }) => `<div><input aria-label="Language" value="${esc(l.language)}"><select aria-label="Level">${[...new Set([...LEVELS, l.level])].map((v) => `<option value="${esc(v)}" ${v === l.level ? 'selected' : ''}>${esc(v[0].toUpperCase() + v.slice(1))}</option>`).join('')}</select><button type="button" class="icon-btn" aria-label="Remove language">×</button></div>`;

function fillProfile() {
  const p = state.profile;
  if (!p) return;
  for (const [id, k] of Object.entries(P)) $(id).value = p[k] ?? '';
  for (const [id, k] of Object.entries({ ...E, ...N })) $(id).value = p.education[k] ?? '';
  $('#p-exp').value = p.experience_years;
  $('#p-back').value = p.education.active_backlogs;
  tokens.skills.set(p.skills); tokens.relocate.set(p.open_to_relocate); tokens.auth.set(p.work_authorization);
  $('#p-langs').innerHTML = p.languages.map(langRow).join('');
  $('#p-abroad').checked = p.open_to_abroad;
  $('#p-visa').checked = p.needs_visa_sponsorship_abroad;
}
$('#p-lang-add').addEventListener('click', () => { $('#p-langs').insertAdjacentHTML('beforeend', langRow()); $('#p-langs div:last-child input').focus(); });
$('#p-langs').addEventListener('click', (e) => { if (e.target.closest('button')) e.target.closest('div').remove(); });
$('#profile-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const num = (id) => ($(id).value === '' ? null : Number($(id).value));
  const body = { ...state.profile, education: { ...state.profile.education } };
  for (const [id, k] of Object.entries(P)) body[k] = $(id).value.trim();
  for (const [id, k] of Object.entries(E)) body.education[k] = $(id).value.trim();
  for (const [id, k] of Object.entries(N)) body.education[k] = num(id);
  body.experience_years = num('#p-exp') ?? 0;
  body.education.active_backlogs = num('#p-back') ?? 0;
  body.skills = tokens.skills.get(); body.open_to_relocate = tokens.relocate.get(); body.work_authorization = tokens.auth.get();
  body.languages = $$('#p-langs div').map((d) => ({ language: $('input', d).value.trim(), level: $('select', d).value })).filter((l) => l.language);
  body.open_to_abroad = $('#p-abroad').checked;
  body.needs_visa_sponsorship_abroad = $('#p-visa').checked;
  try {
    state.profile = await api('/api/profile', { method: 'PUT', body });
    drawAgainst();
    $('#p-status').textContent = 'Saved. New searches will use it.';
    setTimeout(() => { $('#p-status').textContent = ''; }, 4000);
  } catch (err) { $('#p-status').textContent = err.message; }
});
function drawAgainst() {
  const p = state.profile;
  const bits = [[p.education.degree, p.education.branch].filter(Boolean).join(' '), p.education.graduation_year, `${plural(p.experience_years, 'year')} of experience`, plural(p.skills.length, 'skill')].filter(Boolean);
  $('#against').innerHTML = `Compared with your profile: ${esc(bits.join(', '))}. <a href="#profile">Edit</a>`;
}

/* ---------- start ---------- */

async function start() {
  const [sites, profile, status, history] = await Promise.all([api('/api/sites'), api('/api/profile'), api('/api/status'), api('/api/runs')]);
  state.sites = sites.sites; state.presets = sites.presets; state.profile = profile;
  const fill = (sel, values, name = (v) => v) => { $(sel).insertAdjacentHTML('beforeend', [...new Set(values)].sort().map((v) => `<option value="${esc(v)}">${esc(name(v))}</option>`).join('')); };
  fill('#pick-region', state.sites.map((s) => s.region)); fill('#s-region', state.sites.map((s) => s.region));
  fill('#s-cat', state.sites.map((s) => s.category), (c) => { const n = catName(c); return n[0].toUpperCase() + n.slice(1); });
  if (!status.llm_ready) {
    $('#notice').innerHTML = 'JobScope needs an AI key to read postings. Add <code>GEMINI_API_KEY</code> or <code>GROQ_API_KEY</code> to the <code>.env</code> file, then restart.';
    $('#notice').hidden = false;
  }
  const form = store.get('form', null);
  tokens.roles.set(form?.roles?.length ? form.roles : profile.target_roles.length ? profile.target_roles.slice(0, 5) : ['AI Engineer']);
  tokens.places.set(form?.places || []);
  writeFilters(form?.filters || {});
  $('#custom').value = form?.custom || '';
  drawAgainst();
  if (form && !form.preset) { state.picked = new Set(form.picked); drawPresets(); drawPicker(); } else applyPreset(form?.preset || 'remote_worldwide');
  route();
  const live = history.runs.find((r) => r.status === 'running');
  const last = history.runs.find((r) => r.total_deduped) || history.runs.find((r) => r.status !== 'running');
  if (last) await openRun(last.run_id);
  else $('#empty').hidden = false;
  if (live) follow(live.run_id);
}
start().catch((e) => { $('#notice').textContent = e.message; $('#notice').hidden = false; route(); });
