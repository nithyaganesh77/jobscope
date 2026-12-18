// JobScope v2 Single-Page UI Controller

const state = {
  sites: [],
  presets: [],
  selectedSiteIds: new Set(),
  activePreset: null,
  currentRunId: null,
  currentJobs: [],
  verdictFilter: 'all',
  profile: null,
  eventSource: null,
};

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function verdictBadge(verdict) {
  const map = {
    'Eligible': 'bg-emerald-950 text-emerald-300 border-emerald-700',
    'Partially eligible': 'bg-amber-950 text-amber-300 border-amber-700',
    'Not eligible': 'bg-rose-950 text-rose-300 border-rose-700',
    'Unknown': 'bg-slate-800 text-slate-300 border-slate-600',
  };
  const cls = map[verdict] || map['Unknown'];
  return `<span class="px-2 py-0.5 rounded-full border text-[11px] font-medium ${cls}">${esc(verdict)}</span>`;
}

// Navigation Tabs
function switchTab(tabName) {
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.add('hidden'));
  document.getElementById(`tab-${tabName}`).classList.remove('hidden');
  document.querySelectorAll('.tab-btn').forEach(b => {
    const active = b.dataset.tab === tabName;
    b.className = `tab-btn px-3 py-1.5 rounded-lg text-sm font-medium ${
      active ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:bg-slate-800'
    }`;
  });
  if (tabName === 'sites') renderRegistryTable();
  if (tabName === 'history') loadHistory();
  if (tabName === 'profile') loadProfileForm();
}

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});
document.getElementById('btn-open-paste-shortcut').addEventListener('click', () => switchTab('paste'));

// Load Sites & Presets
async function initSites() {
  const res = await fetch('/api/sites');
  const data = await res.json();
  state.sites = data.sites || [];
  state.presets = data.presets || [];

  const regions = [...new Set(state.sites.map(s => s.region))].sort();
  const categories = [...new Set(state.sites.map(s => s.category))].sort();

  for (const selId of ['picker-region', 'reg-region']) {
    const sel = document.getElementById(selId);
    regions.forEach(r => {
      const opt = document.createElement('option');
      opt.value = r;
      opt.textContent = r;
      sel.appendChild(opt);
    });
  }
  for (const selId of ['picker-category', 'reg-category']) {
    const sel = document.getElementById(selId);
    categories.forEach(c => {
      const opt = document.createElement('option');
      opt.value = c;
      opt.textContent = c;
      sel.appendChild(opt);
    });
  }

  renderPresets();
  renderPickerList();
}

function renderPresets() {
  const box = document.getElementById('preset-buttons');
  box.innerHTML = '';
  state.presets.forEach(p => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.title = p.description;
    const isActive = state.activePreset === p.id;
    btn.className = `px-2.5 py-1 rounded-lg text-xs border ${
      isActive
        ? 'bg-indigo-600 border-indigo-500 text-white'
        : 'bg-slate-950 border-slate-700 text-slate-300 hover:border-indigo-500'
    }`;
    btn.textContent = p.name;
    btn.addEventListener('click', () => applyPreset(p.id));
    box.appendChild(btn);
  });
}

function applyPreset(presetId) {
  state.activePreset = presetId;
  state.selectedSiteIds.clear();
  const countries = document.getElementById('f-countries').value
    .split(',').map(s => s.trim().toLowerCase()).filter(Boolean);

  state.sites.forEach(s => {
    let match = false;
    if (presetId === 'india') {
      match = s.region.toLowerCase() === 'india' || (s.region.toLowerCase() === 'global' && s.category === 'aggregator');
    } else if (presetId === 'remote_worldwide') {
      match = s.category === 'remote_startup';
    } else if (presetId === 'visa_sponsorship') {
      match = s.category === 'visa_relocation' || (s.country && countries.includes(s.country.toLowerCase()));
    } else if (presetId === 'ai_robotics') {
      match = s.category === 'ai_robotics_engineering';
    } else if (presetId === 'research_un') {
      match = s.category === 'research_intl_org';
    } else if (presetId === 'api_only') {
      match = s.access === 'api' || s.access === 'rss';
    }
    if (match) state.selectedSiteIds.add(s.id);
  });
  renderPresets();
  renderPickerList();
}

function getFilteredPickerSites() {
  const reg = document.getElementById('picker-region').value.toLowerCase();
  const cat = document.getElementById('picker-category').value.toLowerCase();
  const acc = document.getElementById('picker-access').value.toLowerCase();
  const q = document.getElementById('picker-search').value.toLowerCase();
  return state.sites.filter(s => {
    if (s.access === 'directory') return false;
    if (reg && s.region.toLowerCase() !== reg) return false;
    if (cat && s.category.toLowerCase() !== cat) return false;
    if (acc && s.access.toLowerCase() !== acc) return false;
    if (q && !s.name.toLowerCase().includes(q) && !s.url.toLowerCase().includes(q)) return false;
    return true;
  });
}

function renderPickerList() {
  const container = document.getElementById('picker-list');
  const filtered = getFilteredPickerSites();
  document.getElementById('selected-sites-count').textContent = `${state.selectedSiteIds.size} selected`;
  container.innerHTML = filtered.slice(0, 120).map(s => `
    <label class="flex items-center justify-between px-3 py-1.5 hover:bg-slate-900 cursor-pointer text-xs">
      <span class="flex items-center gap-2">
        <input type="checkbox" class="site-chk rounded bg-slate-950 border-slate-700" data-id="${s.id}" ${state.selectedSiteIds.has(s.id) ? 'checked' : ''} />
        <span class="font-medium text-slate-200">${esc(s.name)}</span>
        <span class="text-slate-500">${esc(s.country || s.region)}</span>
      </span>
      <span class="px-1.5 py-0.5 rounded bg-slate-800 text-[10px] text-slate-300">${esc(s.access)}</span>
    </label>
  `).join('');

  container.querySelectorAll('.site-chk').forEach(chk => {
    chk.addEventListener('change', (e) => {
      const id = Number(e.target.dataset.id);
      if (e.target.checked) state.selectedSiteIds.add(id);
      else state.selectedSiteIds.delete(id);
      state.activePreset = null;
      renderPresets();
      document.getElementById('selected-sites-count').textContent = `${state.selectedSiteIds.size} selected`;
    });
  });
}

['picker-region', 'picker-category', 'picker-access', 'picker-search'].forEach(id => {
  document.getElementById(id).addEventListener('input', renderPickerList);
});

document.getElementById('btn-select-filtered').addEventListener('click', () => {
  getFilteredPickerSites().forEach(s => state.selectedSiteIds.add(s.id));
  renderPickerList();
});

document.getElementById('btn-clear-sites').addEventListener('click', () => {
  state.selectedSiteIds.clear();
  state.activePreset = null;
  renderPresets();
  renderPickerList();
});

// Start Search + SSE Progress
document.getElementById('search-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const roles = document.getElementById('f-roles').value.split(',').map(s => s.trim()).filter(Boolean);
  const customUrls = document.getElementById('custom-urls').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);

  if (state.selectedSiteIds.size === 0 && !state.activePreset && customUrls.length === 0) {
    alert('Select at least one site, a preset, or enter a custom URL.');
    return;
  }

  const body = {
    sites: [...state.selectedSiteIds],
    preset: state.activePreset,
    custom_urls: customUrls,
    roles,
    include_similar_titles: document.getElementById('f-similar').checked,
    translate_keywords: document.getElementById('f-translate').checked,
    countries: document.getElementById('f-countries').value.split(',').map(s => s.trim()).filter(Boolean),
    locations: document.getElementById('f-locations').value.split(',').map(s => s.trim()).filter(Boolean),
    work_mode: document.getElementById('f-work-mode').value,
    remote_open_to_my_country: document.getElementById('f-remote-open').checked,
    visa_sponsorship_required: document.getElementById('f-visa').checked,
    job_type: document.getElementById('f-job-type').value,
    experience_level: document.getElementById('f-exp').value,
    posted_within_days: document.getElementById('f-posted-days').value ? Number(document.getElementById('f-posted-days').value) : null,
    keywords_must: document.getElementById('f-must').value.split(',').map(s => s.trim()).filter(Boolean),
    keywords_exclude: document.getElementById('f-exclude').value.split(',').map(s => s.trim()).filter(Boolean),
    max_jobs_total: Number(document.getElementById('f-max-total').value || 40),
    max_jobs_per_site: Number(document.getElementById('f-max-site').value || 10),
    max_pages_per_site: Number(document.getElementById('f-max-pages').value || 3),
    use_profile: document.getElementById('f-use-profile').checked,
  };

  startSearchRequest(body);
});

async function startSearchRequest(body) {
  const btn = document.getElementById('btn-start-search');
  btn.disabled = true;
  btn.textContent = 'Running…';
  document.getElementById('run-telemetry').classList.remove('hidden');
  document.getElementById('sse-log').innerHTML = '';
  document.getElementById('manual-sites-panel').innerHTML = '';
  document.getElementById('site-health-body').innerHTML = '';
  document.getElementById('search-status-line').textContent = 'Starting run…';

  const res = await fetch('/api/search', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    btn.disabled = false;
    btn.textContent = 'Start Search';
    alert(data.detail || 'Search failed to start');
    return;
  }

  state.currentRunId = data.run_id;
  listenToRunEvents(data.run_id);
}

function listenToRunEvents(runId) {
  if (state.eventSource) state.eventSource.close();
  const es = new EventSource(`/api/runs/${runId}/events`);
  state.eventSource = es;

  es.addEventListener('progress', async (ev) => {
    const payload = JSON.parse(ev.data);
    document.getElementById('search-status-line').textContent = payload.message;
    const log = document.getElementById('sse-log');
    const row = document.createElement('div');
    row.textContent = `[${payload.stage}] ${payload.message}`;
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;

    if (payload.site_health) {
      appendSiteHealthRow(payload.site_health);
    }

    if (payload.stage === 'done' || payload.stage === 'error') {
      es.close();
      const btn = document.getElementById('btn-start-search');
      btn.disabled = false;
      btn.textContent = 'Start Search';
      await loadRunResults(runId);
    }
  });

  es.onerror = async () => {
    es.close();
    const btn = document.getElementById('btn-start-search');
    btn.disabled = false;
    btn.textContent = 'Start Search';
    await loadRunResults(runId);
  };
}

function appendSiteHealthRow(sh) {
  const tbody = document.getElementById('site-health-body');
  const tr = document.createElement('tr');
  const cls = sh.status === 'ok' ? 'text-emerald-400' : (sh.status.includes('manual') ? 'text-amber-300' : 'text-rose-400');
  tr.innerHTML = `
    <td class="py-1 pr-2 font-medium text-slate-200">${esc(sh.site_name)}</td>
    <td class="py-1 pr-2 text-slate-400">${esc(sh.access)}</td>
    <td class="py-1 pr-2 ${cls}" title="${esc(sh.error || '')}">${esc(sh.status)}</td>
    <td class="py-1 pr-2">${sh.found}</td>
    <td class="py-1">${sh.matched}</td>
  `;
  tbody.appendChild(tr);

  if (sh.deep_link) {
    addManualLinkButton(sh.site_name, sh.deep_link, sh.status);
  }
}

function addManualLinkButton(siteName, deepLink, reason) {
  const panel = document.getElementById('manual-sites-panel');
  const wrapper = document.createElement('div');
  wrapper.className = 'flex items-center gap-1.5 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs';
  wrapper.innerHTML = `
    <a href="${esc(deepLink)}" target="_blank" rel="noopener" class="text-indigo-300 hover:underline font-medium">Open search on ${esc(siteName)}</a>
    <button type="button" class="text-[11px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 hover:bg-slate-700 paste-shortcut">Paste JD</button>
  `;
  wrapper.querySelector('.paste-shortcut').addEventListener('click', () => switchTab('paste'));
  panel.appendChild(wrapper);
}

async function loadRunResults(runId) {
  const res = await fetch(`/api/runs/${runId}`);
  if (!res.ok) return;
  const data = await res.json();
  state.currentRunId = runId;
  state.currentJobs = data.jobs || [];

  // Re-populate health & manual panels when loaded from history
  document.getElementById('run-telemetry').classList.remove('hidden');
  document.getElementById('site-health-body').innerHTML = '';
  document.getElementById('manual-sites-panel').innerHTML = '';
  (data.summary.site_health || []).forEach(appendSiteHealthRow);

  document.getElementById('results-section').classList.remove('hidden');
  ['csv', 'json', 'txt', 'md'].forEach(fmt => {
    document.getElementById(`exp-${fmt}`).href = `/api/runs/${runId}/export?format=${fmt}`;
  });
  renderResultsTable();
}

function renderResultsTable() {
  const tbody = document.getElementById('results-body');
  const filtered = state.currentJobs.filter(rec => {
    if (state.verdictFilter === 'all') return true;
    if (state.verdictFilter === 'NEW') return rec.is_new;
    return rec.eligibility.verdict === state.verdictFilter;
  });

  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="12" class="py-6 text-center text-slate-400">No jobs match the current filter.</td></tr>';
    return;
  }

  tbody.innerHTML = filtered.map((rec, i) => {
    const r = rec.requirements;
    const e = rec.eligibility;
    const exp = r.experience.text || (r.experience.min_years !== null ? `${r.experience.min_years}+ yrs` : '—');
    const edu = [
      (r.education.degrees || []).join('/'),
      (r.education.graduation_years || []).length ? `Batch ${r.education.graduation_years.join(',')}` : '',
    ].filter(Boolean).join(' · ') || '—';
    const loc = (r.location || []).join(', ') || r.country || '—';
    const cautionIcon = (e.caution_flags || []).length
      ? `<span class="px-1.5 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-700" title="${esc(e.caution_flags.join('; '))}">&#9888; ${e.caution_flags.length}</span>`
      : '<span class="text-slate-600">—</span>';
    const newTag = rec.is_new ? '<span class="ml-1 px-1.5 py-0.5 rounded bg-sky-900 text-sky-200 text-[10px]">NEW</span>' : '';
    const empTag = r.verified_on_employer_site ? '<span class="ml-1 text-emerald-400" title="Verified on employer site">&#10003;</span>' : '';

    return `
      <tr class="hover:bg-slate-800/50 cursor-pointer result-row" data-idx="${i}">
        <td class="py-2.5 pr-3 font-medium text-white">${esc(r.company)}${empTag}</td>
        <td class="py-2.5 pr-3 text-indigo-300 font-medium">${esc(r.job_title)}${newTag}</td>
        <td class="py-2.5 pr-3 text-slate-300">${esc(loc)}</td>
        <td class="py-2.5 pr-3 text-slate-300">${esc(r.work_mode || '—')}</td>
        <td class="py-2.5 pr-3 text-slate-300">${esc(exp)}</td>
        <td class="py-2.5 pr-3 text-slate-300">${esc(edu)}</td>
        <td class="py-2.5 pr-3 text-slate-300">${esc(r.work_authorization.visa_sponsorship)}</td>
        <td class="py-2.5 pr-3 font-semibold">${e.skills_match_percent}%</td>
        <td class="py-2.5 pr-3">${verdictBadge(e.verdict)}</td>
        <td class="py-2.5 pr-3">${cautionIcon}</td>
        <td class="py-2.5 pr-3 text-slate-400">${esc((rec.sites_found_on || []).join(', '))}</td>
        <td class="py-2.5"><a href="${esc(r.apply_url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()" class="text-indigo-400 hover:underline">Apply &rarr;</a></td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.result-row').forEach(tr => {
    tr.addEventListener('click', () => {
      const rec = filtered[Number(tr.dataset.idx)];
      openDrawer(rec);
    });
  });
}

document.querySelectorAll('.chip-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    state.verdictFilter = btn.dataset.filter;
    document.querySelectorAll('.chip-btn').forEach(b => b.classList.remove('bg-indigo-600', 'text-white'));
    btn.classList.add('bg-indigo-600', 'text-white');
    renderResultsTable();
  });
});

// Detail Drawer HTML Builder (shared with Paste JD)
function buildJobDetailHtml(req, elig, sitesFound = []) {
  const hardRows = (elig.hard_checks || []).map(hc => {
    const color = hc.status === 'pass' ? 'text-emerald-400' : (hc.status === 'fail' ? 'text-rose-400' : 'text-slate-400');
    return `<li class="flex justify-between gap-2 py-1 border-b border-slate-800"><span class="font-medium text-slate-200">${esc(hc.check)}</span><span class="${color}">${esc(hc.status.toUpperCase())}: ${esc(hc.reason)}</span></li>`;
  }).join('');

  const quotesHtml = (req.evidence_quotes || []).map(q => `
    <div class="bg-slate-950 border border-slate-800 rounded p-2">
      <div class="text-[11px] text-indigo-300 font-semibold">${esc(q.field)}</div>
      <div class="text-slate-200 italic">"${esc(q.quote)}"</div>
      ${q.translation ? `<div class="text-slate-400 mt-1">Translation: ${esc(q.translation)}</div>` : ''}
    </div>
  `).join('') || '<p class="text-slate-500">No evidence quotes returned.</p>';

  const cautionHtml = (elig.caution_flags || []).length ? `
    <div class="bg-amber-950/60 border border-amber-700 rounded-lg p-3 space-y-1">
      <div class="font-semibold text-amber-300">Caution / Safety Warnings</div>
      <ul class="list-disc pl-4 text-amber-200">${elig.caution_flags.map(f => `<li>${esc(f)}</li>`).join('')}</ul>
    </div>` : '';

  return `
    <div class="flex flex-wrap items-center gap-2">
      ${verdictBadge(elig.verdict)}
      <span class="px-2 py-0.5 rounded bg-slate-800 text-slate-200">Skills Match: <strong>${elig.skills_match_percent}%</strong></span>
      <span class="px-2 py-0.5 rounded bg-slate-800 text-slate-300">Confidence: ${esc(req.extraction_confidence)}</span>
      <span class="px-2 py-0.5 rounded bg-slate-800 text-slate-300">Lang: ${esc(req.posting_language)}</span>
      ${req.verified_on_employer_site ? '<span class="px-2 py-0.5 rounded bg-emerald-950 text-emerald-300">Verified Employer Site</span>' : ''}
    </div>

    ${cautionHtml}

    <div class="grid grid-cols-2 gap-2 bg-slate-950 border border-slate-800 rounded-lg p-3">
      <div><span class="text-slate-400">Location:</span> ${esc((req.location || []).join(', ') || req.country || 'Not mentioned')}</div>
      <div><span class="text-slate-400">Mode / Type:</span> ${esc(req.work_mode || '—')} / ${esc(req.job_type || '—')}</div>
      <div><span class="text-slate-400">Experience:</span> ${esc(req.experience.text || 'Not mentioned')}</div>
      <div><span class="text-slate-400">Compensation:</span> ${esc(req.compensation.text || 'Not mentioned')}</div>
      <div><span class="text-slate-400">Visa Sponsorship:</span> ${esc(req.work_authorization.visa_sponsorship)}</div>
      <div><span class="text-slate-400">Relocation:</span> ${esc(req.work_authorization.relocation_support)}</div>
      <div class="col-span-2"><span class="text-slate-400">Apply URL:</span> <a href="${esc(req.apply_url)}" target="_blank" class="text-indigo-400 hover:underline break-all">${esc(req.apply_url)}</a></div>
      ${sitesFound.length ? `<div class="col-span-2"><span class="text-slate-400">Sites found on:</span> ${esc(sitesFound.join(', '))}</div>` : ''}
    </div>

    <div>
      <h4 class="font-semibold text-slate-200 mb-1">Hard Eligibility Checks</h4>
      <ul>${hardRows}</ul>
    </div>

    <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
      <div class="bg-slate-950 border border-slate-800 rounded-lg p-3">
        <h4 class="font-semibold text-emerald-300 mb-1">Resume Keywords to Add</h4>
        <p class="text-slate-300">${esc((elig.resume_keywords_to_add || []).join(', ') || 'None')}</p>
      </div>
      <div class="bg-slate-950 border border-slate-800 rounded-lg p-3">
        <h4 class="font-semibold text-rose-300 mb-1">Missing Required Skills (Learn First)</h4>
        <p class="text-slate-300">${esc((elig.missing_required_skills || []).join(', ') || 'None')}</p>
      </div>
    </div>

    <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
      <div class="bg-slate-950 border border-slate-800 rounded-lg p-3">
        <h4 class="font-semibold text-slate-200 mb-1">Missing Preferred Skills</h4>
        <p class="text-slate-400">${esc((elig.missing_preferred_skills || []).join(', ') || 'None')}</p>
      </div>
      <div class="bg-slate-950 border border-slate-800 rounded-lg p-3">
        <h4 class="font-semibold text-slate-200 mb-1">Prep Tips</h4>
        <ul class="list-disc pl-4 text-slate-300">${(elig.prep_tips || []).map(t => `<li>${esc(t)}</li>`).join('') || '<li>Review role fundamentals</li>'}</ul>
      </div>
    </div>

    <div>
      <h4 class="font-semibold text-slate-200 mb-1">Verbatim Evidence Quotes</h4>
      <div class="space-y-2">${quotesHtml}</div>
    </div>

    <div class="text-[11px] text-slate-500">
      <strong>Not mentioned in posting:</strong> ${esc((req.not_mentioned || []).join(', ') || '—')}
    </div>
  `;
}

function openDrawer(rec) {
  document.getElementById('drawer-title').textContent = `${rec.requirements.company} — ${rec.requirements.job_title}`;
  document.getElementById('drawer-sub').textContent = rec.requirements.official_url || rec.requirements.source_url || '';
  document.getElementById('drawer-content').innerHTML = buildJobDetailHtml(rec.requirements, rec.eligibility, rec.sites_found_on || []);
  document.getElementById('drawer-backdrop').classList.remove('hidden');
}

document.getElementById('drawer-close').addEventListener('click', () => {
  document.getElementById('drawer-backdrop').classList.add('hidden');
});

// Paste JD
document.getElementById('btn-extract-jd').addEventListener('click', async () => {
  const url = document.getElementById('paste-url').value.trim();
  const text = document.getElementById('paste-text').value.trim();
  const statusEl = document.getElementById('paste-status');
  statusEl.textContent = 'Extracting…';

  const res = await fetch('/api/extract', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url: url || null, text: text || null }),
  });
  const data = await res.json();
  if (!res.ok) {
    statusEl.textContent = data.detail || 'Extraction failed';
    return;
  }
  statusEl.textContent = 'Done';
  const box = document.getElementById('paste-result');
  box.classList.remove('hidden');
  box.innerHTML = `
    <h3 class="text-base font-semibold text-white mb-3">${esc(data.requirements.company)} — ${esc(data.requirements.job_title)}</h3>
    ${buildJobDetailHtml(data.requirements, data.eligibility, [data.requirements.source_site])}
  `;
});

// Sites Registry Table + Overrides
function renderRegistryTable() {
  const q = document.getElementById('reg-q').value.toLowerCase();
  const reg = document.getElementById('reg-region').value.toLowerCase();
  const cat = document.getElementById('reg-category').value.toLowerCase();
  const acc = document.getElementById('reg-access').value.toLowerCase();

  const filtered = state.sites.filter(s => {
    if (reg && s.region.toLowerCase() !== reg) return false;
    if (cat && s.category.toLowerCase() !== cat) return false;
    if (acc && s.access.toLowerCase() !== acc) return false;
    if (q && !`${s.name} ${s.url} ${s.notes}`.toLowerCase().includes(q)) return false;
    return true;
  });

  const tbody = document.getElementById('registry-body');
  tbody.innerHTML = filtered.map(s => `
    <tr>
      <td class="py-2 pr-2 text-slate-400">${s.id}</td>
      <td class="py-2 pr-2"><a href="${esc(s.url)}" target="_blank" class="font-medium text-indigo-300 hover:underline">${esc(s.name)}</a></td>
      <td class="py-2 pr-2 text-slate-300">${esc(s.region)}${s.country ? ' / ' + esc(s.country) : ''}</td>
      <td class="py-2 pr-2 text-slate-400">${esc(s.category)}</td>
      <td class="py-2 pr-2">
        <select data-id="${s.id}" class="reg-access-sel bg-slate-950 border border-slate-700 rounded px-1.5 py-0.5 text-xs">
          ${['api','rss','auto','manual','directory'].map(m => `<option value="${m}" ${s.access === m ? 'selected' : ''}>${m}</option>`).join('')}
        </select>
      </td>
      <td class="py-2 pr-2 text-slate-300">${esc(s.last_status || '—')}</td>
      <td class="py-2 pr-2 text-slate-400">${s.last_run_at ? esc(s.last_run_at.slice(0, 16)) : '—'} (${s.last_jobs_found || 0})</td>
      <td class="py-2 pr-2"><input data-id="${s.id}" class="reg-notes-inp w-48 bg-slate-950 border border-slate-700 rounded px-2 py-0.5 text-xs" value="${esc(s.notes)}" /></td>
      <td class="py-2"><button data-id="${s.id}" class="reg-save-btn px-2 py-0.5 rounded bg-indigo-600 hover:bg-indigo-500 text-white text-[11px]">Save</button></td>
    </tr>
  `).join('');

  tbody.querySelectorAll('.reg-save-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.id);
      const access = tbody.querySelector(`.reg-access-sel[data-id="${id}"]`).value;
      const notes = tbody.querySelector(`.reg-notes-inp[data-id="${id}"]`).value;
      const res = await fetch(`/api/sites/${id}/override`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ access, notes }),
      });
      if (res.ok) {
        const updated = await res.json();
        const idx = state.sites.findIndex(x => x.id === id);
        if (idx >= 0) state.sites[idx] = updated;
        btn.textContent = 'Saved';
        setTimeout(() => { btn.textContent = 'Save'; }, 1200);
      }
    });
  });
}

['reg-q', 'reg-region', 'reg-category', 'reg-access'].forEach(id => {
  document.getElementById(id).addEventListener('input', renderRegistryTable);
});

// History
async function loadHistory() {
  const res = await fetch('/api/runs');
  const data = await res.json();
  const list = document.getElementById('history-list');
  const runs = data.runs || [];
  if (!runs.length) {
    list.innerHTML = '<p class="py-4 text-xs text-slate-400">No search runs recorded yet.</p>';
    return;
  }
  list.innerHTML = runs.map(r => `
    <div class="py-3 flex flex-wrap items-center justify-between gap-2 text-xs">
      <div>
        <div class="font-medium text-white">${esc(r.run_id)} <span class="text-slate-400">(${esc(r.status)})</span></div>
        <div class="text-slate-400">Roles: ${esc((r.roles || []).join(', '))} · Found: ${r.total_found} · Deduped: ${r.total_deduped} · NEW: ${r.new_jobs_count}</div>
      </div>
      <div class="flex gap-2">
        <button class="hist-view px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-indigo-300" data-id="${esc(r.run_id)}">View</button>
        ${r.request ? `<button class="hist-rerun px-2.5 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-white" data-id="${esc(r.run_id)}">Re-run</button>` : ''}
      </div>
    </div>
  `).join('');

  list.querySelectorAll('.hist-view').forEach(b => {
    b.addEventListener('click', async () => {
      switchTab('search');
      await loadRunResults(b.dataset.id);
    });
  });
  list.querySelectorAll('.hist-rerun').forEach(b => {
    b.addEventListener('click', async () => {
      const r = runs.find(x => x.run_id === b.dataset.id);
      if (r && r.request) {
        switchTab('search');
        startSearchRequest(r.request);
      }
    });
  });
}
document.getElementById('btn-refresh-history').addEventListener('click', loadHistory);

// Profile
async function loadProfileForm() {
  const res = await fetch('/api/profile');
  const p = await res.json();
  state.profile = p;
  document.getElementById('p-name').value = p.name || '';
  document.getElementById('p-country').value = p.home_country || '';
  document.getElementById('p-location').value = p.location || '';
  document.getElementById('p-exp').value = p.experience_years ?? 0;
  document.getElementById('p-degree').value = p.education?.degree || '';
  document.getElementById('p-branch').value = p.education?.branch || '';
  document.getElementById('p-grad-year').value = p.education?.graduation_year ?? '';
  document.getElementById('p-cgpa').value = p.education?.cgpa ?? '';
  document.getElementById('p-tenth').value = p.education?.tenth_percent ?? '';
  document.getElementById('p-twelfth').value = p.education?.twelfth_percent ?? '';
  document.getElementById('p-backlogs').value = p.education?.active_backlogs ?? 0;
  document.getElementById('p-relocate').value = (p.open_to_relocate || []).join(', ');
  document.getElementById('p-skills').value = (p.skills || []).join(', ');
}

document.getElementById('profile-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const base = state.profile || {};
  const updated = {
    ...base,
    name: document.getElementById('p-name').value,
    home_country: document.getElementById('p-country').value,
    location: document.getElementById('p-location').value,
    experience_years: Number(document.getElementById('p-exp').value || 0),
    open_to_relocate: document.getElementById('p-relocate').value.split(',').map(s => s.trim()).filter(Boolean),
    skills: document.getElementById('p-skills').value.split(',').map(s => s.trim()).filter(Boolean),
    education: {
      ...(base.education || {}),
      degree: document.getElementById('p-degree').value,
      branch: document.getElementById('p-branch').value,
      graduation_year: document.getElementById('p-grad-year').value ? Number(document.getElementById('p-grad-year').value) : null,
      cgpa: document.getElementById('p-cgpa').value ? Number(document.getElementById('p-cgpa').value) : null,
      tenth_percent: document.getElementById('p-tenth').value ? Number(document.getElementById('p-tenth').value) : null,
      twelfth_percent: document.getElementById('p-twelfth').value ? Number(document.getElementById('p-twelfth').value) : null,
      active_backlogs: Number(document.getElementById('p-backlogs').value || 0),
    },
  };
  const res = await fetch('/api/profile', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updated),
  });
  if (res.ok) {
    state.profile = await res.json();
    document.getElementById('profile-save-status').textContent = 'Saved to profile.yaml';
    setTimeout(() => { document.getElementById('profile-save-status').textContent = ''; }, 2000);
  }
});

initSites();
