const POLL_MS  = 3000;   // how often to check for a new capture (slot 0)
const SLIDE_MS = 15000;  // how often slots 1–5 cycle
const FADE_MS  = 1200;   // fade duration — must match CSS transition

// When the page is opened via a QR or share link the URL carries either
// ?event=evt_abc123  (event record filter — preferred)
// ?date=YYYY-MM-DD   (date filter — fallback)
const URL_EVENT = new URLSearchParams(window.location.search).get('event');
const URL_DATE  = new URLSearchParams(window.location.search).get('date');

let allPhotos  = [];
let cycleIndex = 0;   // start index for cycling slots 1–5
let latestKey  = '';  // filename of photo in slot 0

function makeCard(photo) {
  const col = document.createElement('div');
  col.className = 'col';
  col.innerHTML = `<a class="photo-card" href="${SHARE_SITE_URL}/?f=${encodeURIComponent(photo.filename)}" target="_blank" rel="noopener">
    <img src="${photo.r2_url}" alt="${photo.filename}">
  </a>`;
  return col;
}

// Fade a slot out, swap its content, fade back in
function setSlot(slotEl, photo, animate = false) {
  if (!animate) {
    slotEl.innerHTML = photo ? makeCard(photo).innerHTML : '';
    return;
  }
  slotEl.classList.add('col-fade-out');
  setTimeout(() => {
    slotEl.innerHTML = photo ? makeCard(photo).innerHTML : '';
    slotEl.classList.remove('col-fade-out');
  }, FADE_MS);
}

async function fetchPhotos() {
  let url = '/api/photos';
  if (URL_EVENT)     url += `?event=${encodeURIComponent(URL_EVENT)}`;
  else if (URL_DATE) url += `?date=${encodeURIComponent(URL_DATE)}`;
  const resp = await fetch(url);
  if (!resp.ok) throw new Error('fetch failed');
  return resp.json();
}

async function init() {
  const slots      = Array.from({ length: 6 }, (_, i) => document.getElementById(`slot-${i}`));
  const photoCount = document.getElementById('photo-count');

  const emptyEl = document.getElementById('live-empty');
  const gridEl  = document.getElementById('photo-grid');

  function updateCount() {
    const n = allPhotos.length;
    if (photoCount) photoCount.textContent = `${n} photo${n !== 1 ? 's' : ''}`;
    if (emptyEl && gridEl) {
      emptyEl.hidden = n > 0;
      gridEl.hidden  = n === 0;
    }
  }

  // Slot 0: always the most recent photo; only redraws on a new capture
  function refreshLatest(animate = false) {
    const latest = allPhotos[0] ?? null;
    const key    = latest?.filename ?? '';
    if (key === latestKey) return;
    latestKey = key;
    setSlot(slots[0], latest, animate);
    updateCount();
  }

  // Slots 1–5: cycle through all photos
  // With fewer than 6 photos, leave extra slots empty instead of repeating
  function refreshCycle(animate = false) {
    const others = allPhotos.length - 1; // photos not shown in slot 0
    for (let i = 0; i < 5; i++) {
      const photo = others >= 5
        ? allPhotos[(cycleIndex + i) % allPhotos.length]
        : (i < others ? allPhotos[i + 1] : null);
      setSlot(slots[i + 1], photo, animate);
    }
  }

  // Initial fill — no animation on first render
  try { allPhotos = await fetchPhotos(); } catch (_) {}
  refreshLatest();
  updateCount();
  cycleIndex = Math.min(1, Math.max(0, allPhotos.length - 1));
  refreshCycle();

  // Poll for new captures (slot 0 only)
  async function pollLatest() {
    try {
      const before = allPhotos.length;
      allPhotos = await fetchPhotos();
      refreshLatest(true);
      updateCount();
      // Fill empty slots as soon as new photos arrive while there are < 6
      if (allPhotos.length !== before && allPhotos.length <= 6) refreshCycle(true);
    } catch (_) {}
    setTimeout(pollLatest, POLL_MS);
  }
  setTimeout(pollLatest, POLL_MS);

  // Advance slideshow every 15 s (slots 1–5)
  setInterval(() => {
    if (allPhotos.length <= 6) return; // everything already on screen
    cycleIndex = (cycleIndex + 5) % allPhotos.length;
    refreshCycle(true);
  }, SLIDE_MS);
}

document.addEventListener('DOMContentLoaded', init);
