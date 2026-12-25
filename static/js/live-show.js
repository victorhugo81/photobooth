/* Live show (/live-show)
 *
 * Slot 0 (large) always shows the newest photo; polled every POLL_MS and
 * swapped with a fade + "new" glow when a capture arrives.
 * Slots 1…n cycle through the rest in batches every SLIDE_MS.
 *
 * A QR / share link opens this page with ?event=evt_abc123 (preferred) or
 * ?date=YYYY-MM-DD; both are passed through to /api/photos.
 */
const POLL_MS  = 3000;    // check for a new capture
const SLIDE_MS = 15000;   // advance the cycling tiles
const FADE_MS  = 1200;    // must match .slot transition in live-show.css
const IDLE_MS  = 3000;    // hide cursor + nav after this long without mouse movement

const params    = new URLSearchParams(window.location.search);
const URL_EVENT = params.get('event');
const URL_DATE  = params.get('date');

let allPhotos  = [];
let cycleIndex = 0;    // index into allPhotos of the first cycling tile
let latestKey  = '';   // filename currently in slot 0

const $ = (id) => document.getElementById(id);

// Link target: the share site when configured, else the local photo page
function photoLink(photo) {
  return SHARE_SITE_URL
    ? `${SHARE_SITE_URL}/?f=${encodeURIComponent(photo.filename)}`
    : `/photo/${encodeURI(photo.filename)}`;
}

function timeAgo(iso) {
  const secs = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!isFinite(secs) || secs < 60) return 'Just now';
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} hr${hrs > 1 ? 's' : ''} ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function fillSlot(slot, photo, isHero) {
  slot.textContent = '';
  slot.classList.toggle('placeholder', !photo && !isHero);
  if (!photo) return;
  const a = document.createElement('a');
  a.href = photoLink(photo);
  a.target = '_blank';
  a.rel = 'noopener';
  const img = document.createElement('img');
  img.src = photo.r2_url;
  img.alt = 'Photo from the booth';
  a.appendChild(img);
  slot.appendChild(a);
  if (isHero) {
    const badge = document.createElement('span');
    badge.className = 'hero-badge';
    badge.dataset.ts = photo.timestamp;
    badge.textContent = `Latest · ${timeAgo(photo.timestamp)}`;
    slot.appendChild(badge);
    img.addEventListener('load', () => placeBadge(slot));
  }
}

// Pin the "Latest" badge to the photo's top-left corner (the photo is
// letterboxed inside the slot, so the slot's corner can be far from it)
function placeBadge(slot) {
  const img = slot.querySelector('img');
  const badge = slot.querySelector('.hero-badge');
  if (!img || !badge || !img.naturalWidth) return;
  const s = slot.getBoundingClientRect();
  const r = img.getBoundingClientRect();
  const inset = Math.max(8, Math.min(r.width, r.height) * 0.03);
  badge.style.left = `${r.left - s.left + inset}px`;
  badge.style.top  = `${r.top - s.top + inset}px`;
}

// Fade a slot out, swap its content, fade back in
function setSlot(slot, photo, { animate = false, isHero = false } = {}) {
  if (!animate) { fillSlot(slot, photo, isHero); return; }
  slot.classList.add('fading');
  setTimeout(() => {
    fillSlot(slot, photo, isHero);
    slot.classList.remove('fading');
  }, FADE_MS);
}

async function fetchPhotos() {
  let url = '/api/photos';
  if (URL_EVENT)     url += `?event=${encodeURIComponent(URL_EVENT)}`;
  else if (URL_DATE) url += `?date=${encodeURIComponent(URL_DATE)}`;
  const resp = await fetch(url, { cache: 'no-store' });
  if (!resp.ok) throw new Error('fetch failed');
  return resp.json();
}

function init() {
  const slots = Array.from(document.querySelectorAll('#photo-grid .slot'));
  const hero  = slots[0];
  const tiles = slots.slice(1);
  const count = $('photo-count');
  const empty = $('live-empty');
  const wall  = $('photo-grid');

  function updateCount() {
    const n = allPhotos.length;
    count.textContent = n ? `${n} photo${n !== 1 ? 's' : ''}` : '';
    empty.hidden = n > 0;
    wall.hidden  = n === 0;
  }

  // Slot 0: only redraws when there's a new latest photo
  function refreshLatest(animate) {
    const latest = allPhotos[0] || null;
    const key = latest ? latest.filename : '';
    if (key === latestKey) return false;
    latestKey = key;
    setSlot(hero, latest, { animate, isHero: true });
    if (animate && latest) {
      hero.classList.remove('is-new');
      void hero.offsetWidth;
      hero.classList.add('is-new');
    }
    return true;
  }

  // Tiles: cycle through everything except the hero. With too few photos to
  // fill them, show the ones there are and placeholders for the rest.
  function refreshTiles(animate) {
    const rest = allPhotos.slice(1);
    tiles.forEach((tile, i) => {
      const photo = rest.length > tiles.length
        ? rest[(cycleIndex + i) % rest.length]
        : (rest[i] || null);
      setSlot(tile, photo, { animate });
    });
  }

  async function poll(first) {
    try {
      const before = allPhotos.length;
      allPhotos = await fetchPhotos();
      const changed = refreshLatest(!first);
      updateCount();
      // While not all tiles are used yet, show new photos as they come in
      if (first || (changed && before <= tiles.length + 1)) refreshTiles(!first);
    } catch (_) { /* keep showing what we have; try again next poll */ }
    setTimeout(() => poll(false), POLL_MS);
  }
  poll(true);

  setInterval(() => {
    const rest = allPhotos.length - 1;
    if (rest <= tiles.length) return;          // everything is already on screen
    cycleIndex = (cycleIndex + tiles.length) % rest;
    refreshTiles(true);
  }, SLIDE_MS);

  window.addEventListener('resize', () => placeBadge(hero));

  // Keep "Latest · 3 min ago" current
  setInterval(() => {
    const badge = hero.querySelector('.hero-badge');
    if (badge) badge.textContent = `Latest · ${timeAgo(badge.dataset.ts)}`;
  }, 30000);

  // Kiosk: hide cursor + nav when the mouse is still
  let idleTimer;
  const wake = () => {
    document.body.classList.remove('idle');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => document.body.classList.add('idle'), IDLE_MS);
  };
  ['mousemove', 'pointerdown', 'keydown'].forEach((ev) => document.addEventListener(ev, wake));
  wake();

  // QR code pop-up (button only rendered when there's a QR to show)
  const qrOpen = $('qr-open');
  const qrOverlay = $('qr-overlay');
  if (qrOpen && qrOverlay) {
    let qrTimer;
    const closeQr = () => { clearTimeout(qrTimer); qrOverlay.hidden = true; };
    qrOpen.addEventListener('click', () => {
      $('qr-overlay-img').src = `/qr-image?t=${Date.now()}`;
      qrOverlay.hidden = false;
      clearTimeout(qrTimer);
      qrTimer = setTimeout(closeQr, 60000);
    });
    qrOverlay.addEventListener('click', closeQr);
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeQr(); });
  }

  $('fullscreen-btn').addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else document.documentElement.requestFullscreen().catch(() => {});
  });
}

document.addEventListener('DOMContentLoaded', init);
