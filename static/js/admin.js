// Session expired / not logged in → go to the PIN screen
(function () {
  const _fetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const resp = await _fetch(...args);
    if (resp.status === 401) {
      window.location.href = '/login?next=' + encodeURIComponent(location.pathname);
    }
    return resp;
  };
})();

const fileInput   = document.getElementById('file-input');
const uploadZone  = document.getElementById('upload-zone');
const bgGrid      = document.getElementById('bg-grid');
const bgCount     = document.getElementById('bg-count');
const emptyMsg    = document.getElementById('empty-msg');
const uploadProg  = document.getElementById('upload-progress');
const progressBar = document.getElementById('progress-bar');
const progressLbl = document.getElementById('progress-label');

async function loadBackgrounds() {
  const resp = await fetch('/backgrounds');
  const list = await resp.json();
  const real = list.filter(b => b.id !== 'none');
  bgGrid.innerHTML = '';
  real.forEach(addCard);
  updateCount(real.length);
}

function updateCount(n) {
  bgCount.textContent = `${n} image${n !== 1 ? 's' : ''}`;
  emptyMsg.style.display = n === 0 ? 'block' : 'none';
}

function addCard(bg) {
  const col = document.createElement('div');
  col.className = 'col';
  col.id = `card-${bg.id}`;
  col.innerHTML = `
    <div class="bg-card">
      <img src="${bg.preview}?t=${Date.now()}" alt="${bg.name}">
      <div class="bg-card-body">
        <span class="bg-card-name" title="${bg.name}">${bg.name}</span>
        <span class="color-dot" id="dot-${bg.id}"></span>
        <button class="btn-del" onclick="deleteBackground('${bg.id}')">✕</button>
      </div>
    </div>`;
  bgGrid.appendChild(col);
  loadDot(bg.id);
}

async function loadDot(bgId) {
  try {
    const r = await fetch(`/backgrounds/${bgId}/color`);
    const d = await r.json();
    if (d.color) {
      const dot = document.getElementById(`dot-${bgId}`);
      if (dot) dot.style.background = d.color;
    }
  } catch (_) {}
}

async function deleteBackground(bgId) {
  if (!confirm(`Delete "${bgId.replace(/_/g, ' ')}"?`)) return;
  const resp = await fetch(`/backgrounds/${bgId}`, { method: 'DELETE' });
  if (resp.ok) {
    document.getElementById(`card-${bgId}`)?.remove();
    updateCount(bgGrid.querySelectorAll('.col').length);
    toast('Deleted', 'success');
  } else {
    toast('Delete failed', 'error');
  }
}

fileInput.addEventListener('change', () => uploadFiles(fileInput.files));

uploadZone.addEventListener('dragover', e => {
  e.preventDefault();
  uploadZone.classList.add('drag-over');
});
uploadZone.addEventListener('dragleave', () => uploadZone.classList.remove('drag-over'));
uploadZone.addEventListener('drop', e => {
  e.preventDefault();
  uploadZone.classList.remove('drag-over');
  uploadFiles(e.dataTransfer.files);
});

async function uploadFiles(files) {
  if (!files.length) return;
  const arr = Array.from(files);
  uploadProg.style.display = 'block';
  progressBar.style.width = '0%';

  for (let i = 0; i < arr.length; i++) {
    const f = arr[i];
    progressLbl.textContent = `${f.name} (${i + 1}/${arr.length})`;
    progressBar.style.width = `${Math.round((i / arr.length) * 100)}%`;

    if (f.size > 20 * 1024 * 1024) { toast(`${f.name} exceeds 20 MB`, 'error'); continue; }

    const fd = new FormData();
    fd.append('file', f);
    try {
      const resp = await fetch('/backgrounds/upload', { method: 'POST', body: fd });
      const data = await resp.json();
      if (resp.ok) {
        document.getElementById(`card-${data.id}`)?.remove();
        addCard(data);
        updateCount(bgGrid.querySelectorAll('.col').length);
        toast(`Uploaded: ${data.name}`, 'success');
      } else {
        toast(`${f.name}: ${data.error}`, 'error');
      }
    } catch (_) { toast(`${f.name}: network error`, 'error'); }
  }

  progressBar.style.width = '100%';
  progressLbl.textContent = 'Done';
  setTimeout(() => { uploadProg.style.display = 'none'; }, 1500);
  fileInput.value = '';
}

function toast(msg, type = 'success') {
  const el = document.createElement('div');
  el.className = `toast-msg ${type}`;
  el.textContent = msg;
  document.getElementById('toast-container').appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

loadBackgrounds();
loadEvents();
loadEvent();
loadLabel();
loadQrUrl();
loadRemovalMode();
loadOnlineAccess();
loadDateFilter();
loadUiTheme();
loadEnv();

async function loadOnlineAccess() {
  try {
    const resp = await fetch('/api/online-access');
    const data = await resp.json();
    setOnlineAccessUI(data.enabled, data.r2_configured);
  } catch (_) {}
}

function setOnlineAccessUI(enabled, r2Configured) {
  document.getElementById('online-yes-btn').classList.toggle('active', enabled);
  document.getElementById('online-no-btn').classList.toggle('active', !enabled);
  const status = document.getElementById('online-access-status');
  if (enabled && !r2Configured) {
    status.textContent = 'R2 not configured';
    status.classList.add('warn');
  } else {
    status.textContent = enabled ? 'Cloud upload active' : 'Local storage only';
    status.classList.remove('warn');
  }
  const bulkBtn = document.getElementById('bulk-upload-btn');
  if (bulkBtn) bulkBtn.disabled = !r2Configured;
  const rebuildBtn = document.getElementById('rebuild-photos-json-btn');
  if (rebuildBtn) rebuildBtn.disabled = false;
}

document.getElementById('online-yes-btn').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/online-access', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: true }),
    });
    const data = await resp.json();
    if (resp.ok) {
      setOnlineAccessUI(true, data.r2_configured);
      toast(data.r2_configured ? 'Online access enabled' : 'Enabled — R2 not configured in .env', data.r2_configured ? 'success' : 'error');
    } else {
      toast('Failed to save setting', 'error');
    }
  } catch (_) { toast('Network error', 'error'); }
});

document.getElementById('bulk-upload-btn').addEventListener('click', async () => {
  const btn = document.getElementById('bulk-upload-btn');
  const original = btn.textContent.trim();
  btn.disabled = true;
  btn.textContent = 'Uploading…';
  try {
    const resp = await fetch('/api/bulk-upload', { method: 'POST' });
    const data = await resp.json();
    if (!resp.ok) {
      toast(data.error || 'Bulk upload failed', 'error');
    } else if (data.uploaded === 0 && data.failed === 0) {
      toast('No local photos to upload', 'success');
    } else {
      const msg = `Uploaded ${data.uploaded} photo${data.uploaded !== 1 ? 's' : ''}${data.failed ? `, ${data.failed} failed` : ''}`;
      toast(msg, data.failed ? 'error' : 'success');
    }
  } catch (_) {
    toast('Network error', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
});

document.getElementById('rebuild-photos-json-btn').addEventListener('click', async () => {
  const btn = document.getElementById('rebuild-photos-json-btn');
  const original = btn.textContent.trim();
  btn.disabled = true;
  btn.textContent = 'Scanning R2…';
  try {
    const resp = await fetch('/api/rebuild-photos-json', { method: 'POST' });
    const data = await resp.json();
    if (!resp.ok) {
      toast(data.error || 'Rebuild failed', 'error');
    } else {
      toast(`photos.json rebuilt — ${data.count} photo${data.count !== 1 ? 's' : ''} found in R2`, 'success');
    }
  } catch (_) {
    toast('Network error', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
});

document.getElementById('online-no-btn').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/online-access', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: false }),
    });
    if (resp.ok) {
      setOnlineAccessUI(false, false);
      toast('Local-only mode — no cloud uploads', 'success');
    } else {
      toast('Failed to save setting', 'error');
    }
  } catch (_) { toast('Network error', 'error'); }
});

async function loadQrUrl() {
  try {
    const resp = await fetch('/api/qr-url');
    const data = await resp.json();
    document.getElementById('qr-url-input').value = data.url || '';
  } catch (_) {}
}

async function loadRemovalMode() {
  try {
    const resp = await fetch('/api/removal-mode');
    const data = await resp.json();
    setRemovalModeUI(data.mode, data.rembg);
  } catch (_) {}
}

function setRemovalModeUI(mode, rembgAvail) {
  document.getElementById('removal-greenscreen-btn').classList.toggle('active', mode === 'greenscreen');
  const aiBtn = document.getElementById('removal-ai-btn');
  aiBtn.classList.toggle('active', mode === 'ai');
  aiBtn.disabled = !rembgAvail;
  aiBtn.title = rembgAvail ? '' : 'rembg not installed';
  const status = document.getElementById('removal-mode-status');
  if (mode === 'ai' && !rembgAvail) {
    status.textContent = 'AI unavailable';
    status.classList.add('warn');
  } else {
    status.textContent = mode === 'ai' ? 'AI mode' : 'Green screen';
    status.classList.remove('warn');
  }
}

document.getElementById('removal-greenscreen-btn').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/removal-mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'greenscreen' }),
    });
    if (resp.ok) { setRemovalModeUI('greenscreen', true); toast('Green Screen mode set', 'success'); }
    else toast('Failed to save setting', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

document.getElementById('removal-ai-btn').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/removal-mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'ai' }),
    });
    if (resp.ok) { setRemovalModeUI('ai', true); toast('AI Remove mode set', 'success'); }
    else toast('Failed to save setting', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

document.getElementById('qr-url-save-btn').addEventListener('click', async () => {
  const url = document.getElementById('qr-url-input').value.trim();
  try {
    const resp = await fetch('/api/qr-url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (resp.ok) toast('QR URL saved', 'success');
    else toast('Failed to save QR URL', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

async function loadDateFilter() {
  try {
    const resp = await fetch('/api/date-filter');
    const data = await resp.json();
    setDateFilterUI(data.date);
  } catch (_) {}
}

function setDateFilterUI(date) {
  const input  = document.getElementById('date-filter-input');
  const status = document.getElementById('date-filter-status');
  input.value  = date || '';
  status.textContent = date ? `Filtered: ${date}` : 'Showing all dates';
}

document.getElementById('date-filter-save-btn').addEventListener('click', async () => {
  const date = document.getElementById('date-filter-input').value;
  if (!date) { toast('Pick a date first', 'error'); return; }
  try {
    const resp = await fetch('/api/date-filter', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ date }),
    });
    if (resp.ok) { setDateFilterUI(date); toast(`Filter set: ${date}`, 'success'); }
    else toast('Failed to set date filter', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

document.getElementById('date-filter-clear-btn').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/date-filter', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ date: null }),
    });
    if (resp.ok) { setDateFilterUI(null); toast('Date filter cleared', 'success'); }
    else toast('Failed to clear date filter', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

let labelState = null;

async function loadLabel() {
  try {
    const resp = await fetch('/api/label');
    labelState = await resp.json();
    renderLabel();
  } catch (_) {}
}

function renderLabel() {
  const st    = labelState;
  const input = document.getElementById('label-input');
  const scope = document.getElementById('label-scope');
  const hint  = document.getElementById('label-hint');
  if (!st) return;
  if (st.scope === 'event') {
    scope.textContent = `For event: ${st.event_name}`;
    input.value = st.own;
    input.placeholder = st.default;
    hint.textContent = `Printed on this event's photos above the date. Leave blank to use the default, “${st.default}”.`;
  } else {
    scope.textContent = 'Default (no active event)';
    input.value = st.default;
    input.placeholder = 'PHOTOBOOTH';
    hint.textContent = 'Printed on photos above the date when no event is active, and on events without their own label.';
  }
}

document.getElementById('label-save-btn').addEventListener('click', async () => {
  const text = document.getElementById('label-input').value.trim();
  if (!text && labelState?.scope !== 'event') { toast('Enter a label', 'error'); return; }
  try {
    const resp = await fetch('/api/label', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    const data = await resp.json();
    if (resp.ok) {
      labelState = data;
      renderLabel();
      toast(data.scope === 'event'
        ? (data.own ? `Label saved for ${data.event_name}` : `${data.event_name} now uses the default label`)
        : 'Default label saved', 'success');
      loadEvents();
    } else toast(data.error || 'Failed to save label', 'error');
  } catch (_) { toast('Network error', 'error'); }
});

async function loadEvent() {
  try {
    const resp = await fetch('/api/event');
    const data = await resp.json();
    setActiveEvent(data.event);
  } catch (_) {}
}

function setActiveEvent(event) {
  document.querySelectorAll('.event-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.event === event);
  });
}

async function loadUiTheme() {
  try {
    const resp = await fetch('/api/ui-theme');
    const data = await resp.json();
    setActiveUiTheme(data.theme);
  } catch (_) {}
}

function setActiveUiTheme(theme) {
  document.querySelectorAll('.theme-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.theme === theme);
  });
  document.body.className = document.body.className
    .replace(/\btheme-\S+/g, '').trim();
  document.body.classList.add(`theme-${theme}`);
}

document.querySelectorAll('.theme-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    const theme = btn.dataset.theme;
    try {
      const resp = await fetch('/api/ui-theme', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme }),
      });
      if (resp.ok) {
        setActiveUiTheme(theme);
        toast(`Theme: ${btn.querySelector('.event-label').textContent}`, 'success');
      } else {
        toast('Failed to save theme', 'error');
      }
    } catch (_) { toast('Network error', 'error'); }
  });
});

const ENV_KEYS = [
  'R2_ACCOUNT_ID', 'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY',
  'R2_BUCKET_NAME', 'R2_PUBLIC_URL', 'SHARE_SITE_URL',
  'PHOTOSLIDE_URL', 'FLASK_ENV', 'FLASK_RUN_HOST', 'FLASK_RUN_PORT',
  'ADMIN_PIN', 'SHARE_PIN_SECRET',
];

async function loadEnv() {
  try {
    const resp = await fetch('/api/env');
    const data = await resp.json();
    const secretSet = data._secret_set || {};
    ENV_KEYS.forEach(k => {
      const el = document.getElementById(`env-${k}`);
      if (!el) return;
      el.value = data[k] || '';
      // Secrets are never sent to the browser — show whether one is saved
      if (k in secretSet) {
        el.placeholder = secretSet[k] ? '•••••••• saved — leave blank to keep'
                                      : (k === 'ADMIN_PIN' ? '4–12 digits' : 'not set');
      }
    });
  } catch (_) {}
}

document.getElementById('env-secret-toggle').addEventListener('click', () => {
  const el = document.getElementById('env-R2_SECRET_ACCESS_KEY');
  el.type = el.type === 'password' ? 'text' : 'password';
});

document.getElementById('env-save-btn').addEventListener('click', async () => {
  const payload = {};
  ENV_KEYS.forEach(k => {
    const el = document.getElementById(`env-${k}`);
    if (el) payload[k] = el.value;
  });
  const status = document.getElementById('env-status');
  try {
    const resp = await fetch('/api/env', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      status.textContent = 'Saved';
      toast('Saved to .env — restart the app to apply changes', 'success');
      setTimeout(() => { status.textContent = ''; }, 3000);
    } else {
      const d = await resp.json();
      toast(d.error || 'Failed to save .env', 'error');
    }
  } catch (_) { toast('Network error', 'error'); }
});

document.querySelectorAll('.event-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    const event = btn.dataset.event;
    try {
      const resp = await fetch('/api/event', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ event }),
      });
      if (resp.ok) {
        setActiveEvent(event);
        toast(`Event set: ${btn.querySelector('.event-label').textContent}`, 'success');
      } else {
        toast('Failed to save event', 'error');
      }
    } catch (_) { toast('Network error', 'error'); }
  });
});

// ── Event record management ──────────────────────────────────────────

async function loadEvents() {
  try {
    const resp = await fetch('/api/events');
    const data = await resp.json();
    renderEvents(data);
  } catch (_) {}
}

function renderEvents(events) {
  const list   = document.getElementById('events-list');
  const status = document.getElementById('events-status');
  if (!events.length) {
    list.innerHTML = '<p class="label-hint" style="text-align:center">No events yet — create one above.</p>';
    status.textContent = 'No active event';
    return;
  }
  const active = events.find(e => e.active);
  status.textContent = active ? `Active: ${active.name}` : 'No active event';
  eventsById = Object.fromEntries(events.map(e => [e.id, e]));
  list.innerHTML = events.map(ev => `
    <div class="event-record${ev.active ? ' event-record-active' : ''}" id="evrow-${ev.id}">
      <div class="event-record-info">
        <span class="event-record-name">${escHtml(ev.name)}</span>
        <span class="event-record-date">${escHtml(ev.date)}</span>
        ${ev.label ? `<span class="event-record-label" title="Photo label">“${escHtml(ev.label)}”</span>` : ''}
        ${ev.active ? '<span class="event-record-badge">Active</span>' : ''}
        ${ev.has_pin
          ? '<span class="event-record-pin" title="Guests need the PIN to see this event\'s photos">&#128274; PIN</span>'
          : '<span class="event-record-pin warn" title="Anyone with the link can see this event\'s photos — click Edit to set a PIN">No PIN</span>'}
        ${ev.website_lock === 'on'
          ? '<span class="event-record-pin" title="Your photo website asks for this PIN too">Website &#10003;</span>'
          : ev.website_lock === 'needs_pin'
            ? '<span class="event-record-pin warn" title="The website keeps this event locked until you re-enter its PIN (Edit → New PIN)">Website: re-enter PIN</span>'
            : ''}
      </div>
      <div class="event-record-actions">
        ${ev.active
          ? `<button class="label-save-btn" onclick="deactivateEvents()">Stop</button>`
          : `<button class="label-save-btn" onclick="activateEvent('${ev.id}')">Activate</button>`}
        <button class="label-save-btn" onclick="editEvent('${ev.id}')">Edit</button>
        <button class="label-save-btn" onclick="copyEventLink('${ev.id}')">Copy Link</button>
        ${!ev.active ? `<button class="btn-del" onclick="deleteEvent('${ev.id}')">✕</button>` : ''}
      </div>
    </div>
  `).join('');
}

document.getElementById('event-create-btn').addEventListener('click', async () => {
  const name = document.getElementById('event-name-input').value.trim();
  const date = document.getElementById('event-date-input').value;
  const label = document.getElementById('event-label-input').value.trim();
  const pin = document.getElementById('event-pin-input').value.trim();
  if (!name) { toast('Enter an event name', 'error'); return; }
  if (!date) { toast('Pick a date', 'error'); return; }
  if (!/^\d{4,8}$/.test(pin)) { toast('Enter a guest PIN of 4–8 digits', 'error'); document.getElementById('event-pin-input').focus(); return; }
  try {
    const resp = await fetch('/api/events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, date, label, pin }),
    });
    const data = await resp.json();
    if (resp.ok) {
      document.getElementById('event-name-input').value = '';
      document.getElementById('event-date-input').value = '';
      document.getElementById('event-label-input').value = '';
      document.getElementById('event-pin-input').value = '';
      await loadEvents();
      toast(`Created & activated: ${data.name} — share the PIN with your guests`, 'success');
    } else {
      toast(data.error || 'Failed to create event', 'error');
    }
  } catch (_) { toast('Network error', 'error'); }
});

let eventsById = {};

function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function editEvent(id) {
  const ev  = eventsById[id];
  const row = document.getElementById(`evrow-${id}`);
  if (!ev || !row) return;
  row.classList.add('editing');
  row.innerHTML = `
    <div class="event-edit-fields">
      <input type="text" class="label-input event-edit-name" maxlength="100" aria-label="Event name">
      <input type="date" class="label-input event-edit-date" aria-label="Event date">
      <input type="text" class="label-input event-edit-label" maxlength="80" aria-label="Photo label">
      <input type="text" class="label-input event-edit-pin" inputmode="numeric" pattern="[0-9]*" maxlength="8" autocomplete="off" aria-label="New guest PIN">
    </div>
    <div class="event-record-actions">
      <button class="btn-primary btn-sm event-edit-save">Save</button>
      <button class="btn-ghost btn-sm event-edit-cancel">Cancel</button>
    </div>`;
  const nameIn = row.querySelector('.event-edit-name');
  const dateIn = row.querySelector('.event-edit-date');
  const labelIn = row.querySelector('.event-edit-label');
  nameIn.value = ev.name;
  dateIn.value = ev.date;
  labelIn.value = ev.label || '';
  const pinIn = row.querySelector('.event-edit-pin');
  pinIn.placeholder = ev.has_pin ? 'New PIN (blank = keep)' : 'Set a guest PIN';
  labelIn.placeholder = `Photo label — default: ${labelState?.default || 'PHOTOBOOTH'}`;
  nameIn.focus();
  nameIn.select();

  const save = async () => {
    const name = nameIn.value.trim();
    const date = dateIn.value;
    if (!name) { toast('Enter an event name', 'error'); nameIn.focus(); return; }
    if (!date) { toast('Pick a date', 'error'); dateIn.focus(); return; }
    const pin = pinIn.value.trim();
    if (pin && !/^\d{4,8}$/.test(pin)) { toast('PIN must be 4–8 digits', 'error'); pinIn.focus(); return; }
    try {
      const resp = await fetch(`/api/events/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, date, label: labelIn.value.trim(), pin }),
      });
      const data = await resp.json();
      if (resp.ok) { await loadEvents(); toast(`Saved: ${data.name}`, 'success'); }
      else toast(data.error || 'Failed to save event', 'error');
    } catch (_) { toast('Network error', 'error'); }
  };
  row.querySelector('.event-edit-save').addEventListener('click', save);
  row.querySelector('.event-edit-cancel').addEventListener('click', loadEvents);
  row.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); save(); }
    if (e.key === 'Escape') loadEvents();
  });
}

async function activateEvent(id) {
  try {
    const resp = await fetch(`/api/events/${id}/activate`, { method: 'POST' });
    const data = await resp.json();
    if (resp.ok) { await loadEvents(); toast(`Active: ${data.name}`, 'success'); }
    else toast(data.error || 'Failed to activate', 'error');
  } catch (_) { toast('Network error', 'error'); }
}

async function deactivateEvents() {
  try {
    const resp = await fetch('/api/events/deactivate', { method: 'POST' });
    if (resp.ok) { await loadEvents(); toast('Event stopped — photos will not be tagged', 'success'); }
    else toast('Failed to stop event', 'error');
  } catch (_) { toast('Network error', 'error'); }
}

async function deleteEvent(id) {
  if (!confirm('Delete this event and ALL its photos? This cannot be undone.')) return;
  try {
    const resp = await fetch(`/api/events/${id}`, { method: 'DELETE' });
    const data = await resp.json();
    if (resp.ok) { await loadEvents(); toast('Event deleted', 'success'); }
    else toast(data.error || 'Failed to delete', 'error');
  } catch (_) { toast('Network error', 'error'); }
}

function copyEventLink(id) {
  const link = `${window.location.origin}/live-show?event=${id}`;
  if (navigator.clipboard) {
    navigator.clipboard.writeText(link).then(() => toast('Link copied!', 'success'));
  } else {
    prompt('Copy this link:', link);
  }
}

// ── Sidebar pages: Event · Booth · Sharing · Appearance · System ─────────
(function pages() {
  const links = Array.from(document.querySelectorAll('.side-nav a[data-page]'));
  const pageEls = Array.from(document.querySelectorAll('.page[data-page]'));
  const names = pageEls.map(p => p.dataset.page);
  function show(name) {
    if (!names.includes(name)) name = names[0];
    pageEls.forEach(p => p.classList.toggle('active', p.dataset.page === name));
    links.forEach(a => a.classList.toggle('active', a.dataset.page === name));
    window.scrollTo(0, 0);
  }
  window.addEventListener('hashchange', () => show(location.hash.slice(1)));
  show(location.hash.slice(1));
})();

// ── Sidebar "active event" indicator ─────────────────────────────────────
async function loadActiveEventChip() {
  try {
    const ev = await fetch('/api/events/active').then(r => r.json());
    const chip = document.getElementById('active-event-chip');
    chip.classList.toggle('on', !!ev);
    document.getElementById('active-event-name').textContent = ev ? ev.name : 'No active event';
  } catch (_) {}
}
loadActiveEventChip();

// ── Enter key saves single-field settings (same as clicking Save) ────────
[['label-input', 'label-save-btn'], ['qr-url-input', 'qr-url-save-btn'],
 ['event-name-input', 'event-create-btn']].forEach(([inputId, btnId]) => {
  const input = document.getElementById(inputId);
  const btn   = document.getElementById(btnId);
  if (input && btn) input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); btn.click(); }
  });
});

// ── Start screen background (per event) ──────────────────────────────────
async function loadStartScreenAdmin() {
  const grid  = document.getElementById('start-bg-grid');
  const scope = document.getElementById('start-screen-scope');
  if (!grid) return;
  try {
    const [bgs, cur] = await Promise.all([
      fetch('/backgrounds').then(r => r.json()),
      fetch('/api/start-screen').then(r => r.json()),
    ]);
    scope.textContent = cur.scope === 'event'
      ? `For event: ${cur.event_name}`
      : 'Default (no active event)';
    grid.innerHTML = '';
    bgs.forEach(bg => {
      const selected = (cur.background || 'none') === bg.id;
      const btn = document.createElement('button');
      btn.className = 'start-bg-tile' + (selected ? ' selected' : '');
      btn.title = bg.id === 'none' ? 'Plain (theme colour glow)' : bg.name;
      btn.innerHTML = (bg.preview
          ? `<img src="${bg.preview}" alt="" loading="lazy">`
          : '<div class="start-bg-none">Plain</div>') +
        `<span>${bg.id === 'none' ? 'Plain' : bg.name}</span>`;
      btn.addEventListener('click', async () => {
        const resp = await fetch('/api/start-screen', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ background: bg.id }),
        });
        if (resp.ok) {
          toast(`Start screen: ${bg.id === 'none' ? 'Plain' : bg.name}`, 'success');
          loadStartScreenAdmin();
        } else {
          const d = await resp.json().catch(() => ({}));
          toast(d.error || 'Failed to save start screen', 'error');
        }
      });
      grid.appendChild(btn);
    });
  } catch (_) {}
}
loadStartScreenAdmin();

// ── Booth backgrounds: which ones guests may choose (per event) ──────────
let boothBgAll = [];
let boothBgChosen = new Set();
let boothBgMax = 3;

async function saveBoothBackgrounds() {
  const ids = boothBgAll.map(b => b.id).filter(id => boothBgChosen.has(id));
  const resp = await fetch('/api/booth-backgrounds', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ backgrounds: ids }),
  });
  if (!resp.ok) {
    const d = await resp.json().catch(() => ({}));
    toast(d.error || 'Failed to save booth backgrounds', 'error');
  }
  renderBoothBackgrounds();
}

function renderBoothBackgrounds() {
  const grid = document.getElementById('booth-bg-grid');
  grid.innerHTML = '';
  boothBgAll.forEach(bg => {
    const on = boothBgChosen.has(bg.id);
    const label = bg.id === 'none' ? 'As is (no background)' : bg.name;
    const btn = document.createElement('button');
    btn.className = 'start-bg-tile booth-bg-tile' + (on ? ' selected' : '');
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.title = label;
    btn.innerHTML = (bg.preview
        ? `<img src="${bg.preview}" alt="" loading="lazy">`
        : '<div class="start-bg-none">As is</div>') +
      `<span>${on ? '&#10003; ' : ''}${label}</span>`;
    const full = !on && boothBgChosen.size >= boothBgMax;
    if (full) btn.classList.add('at-limit');
    btn.addEventListener('click', () => {
      if (boothBgChosen.has(bg.id)) boothBgChosen.delete(bg.id);
      else if (boothBgChosen.size >= boothBgMax) {
        toast(`Up to ${boothBgMax} backgrounds — untick one first`, 'error');
        return;
      } else boothBgChosen.add(bg.id);
      saveBoothBackgrounds();
    });
    grid.appendChild(btn);
  });
  const n = boothBgChosen.size;
  document.getElementById('booth-bg-count').textContent =
    n === 0 ? 'None selected — picker is skipped'
    : n === 1 ? '1 selected — used automatically, picker is skipped'
    : `${n} of ${boothBgMax} selected`;
}

async function loadBoothBackgroundsAdmin() {
  if (!document.getElementById('booth-bg-grid')) return;
  try {
    const [all, cur] = await Promise.all([
      fetch('/backgrounds').then(r => r.json()),
      fetch('/api/booth-backgrounds').then(r => r.json()),
    ]);
    boothBgAll = all;
    boothBgMax = cur.max || 3;
    boothBgChosen = new Set(cur.backgrounds.map(b => b.id));
    document.getElementById('booth-bg-scope').textContent = cur.scope === 'event'
      ? `For event: ${cur.event_name}` : 'Default (no active event)';
    renderBoothBackgrounds();
  } catch (_) {}
}
document.getElementById('booth-bg-none').addEventListener('click', () => {
  boothBgChosen = new Set();
  saveBoothBackgrounds();
});
loadBoothBackgroundsAdmin();

// Keep it in sync when events are activated/stopped or images are uploaded/deleted
['loadEvents', 'loadBackgrounds'].forEach(name => {
  const orig = window[name];
  if (typeof orig !== 'function') return;
  window[name] = async function (...args) {
    const r = await orig.apply(this, args);
    loadStartScreenAdmin();
    loadBoothBackgroundsAdmin();
    loadActiveEventChip();
    if (name === 'loadEvents') loadLabel();
    return r;
  };
});

// ── Website PIN secret: generate a random value to paste into the Worker ──
document.getElementById('share-secret-gen')?.addEventListener('click', () => {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  const el = document.getElementById('env-SHARE_PIN_SECRET');
  el.type = 'text';
  el.value = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
  el.select();
  toast('Copy this into the Worker’s SHARE_PIN_SECRET, then save system settings', 'success');
});
