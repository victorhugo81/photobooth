/* Guest step-flow for /booth
 *
 *   start → background → countdown → processing → review → share → thanks → start
 *
 * Only one <section class="screen"> is visible at a time (body[data-screen]).
 * A single <img id="preview"> carries the MJPEG stream and is moved between
 * screens; the stream is stopped on the start screen to save CPU on the Pi.
 */
(function () {
  'use strict';

  // ── Settings ────────────────────────────────────────────────────────────
  var COUNTDOWN_SECS   = 5;
  var MAX_RETAKES      = 2;
  var SHARE_SECS       = 30;     // share screen auto-advances after this
  var THANKS_MS        = 3000;
  var SLIDE_MS         = 6000;   // attract slideshow interval
  var IDLE_MS          = {       // inactivity → back to start
    background: 60000,
    review:     30000           // review times out by keeping the photo
  };
  var PROMPTS = [
    'Big smiles!', 'Silly faces!', 'Strike a pose!', 'Say cheese!',
    'Look surprised!', 'Squeeze in!', 'Best angle!', 'Show some love!'
  ];

  // ── State ───────────────────────────────────────────────────────────────
  var state = {
    screen: 'start',
    background: 'none',
    backgrounds: [],
    result: null,      // last /capture response
    retakes: 0,
    busy: false
  };
  var idleTimer = null;
  var shareTimer = null;
  var thanksTimer = null;

  var $ = function (id) { return document.getElementById(id); };
  var preview = $('preview');

  // ── Screen switching ────────────────────────────────────────────────────
  function show(screen) {
    state.screen = screen;
    document.body.dataset.screen = screen;
    clearTimeout(idleTimer);

    if (screen === 'background') movePreview('bg-preview-slot');
    if (screen === 'countdown')  movePreview('cd-preview-slot');
    if (screen === 'start')      stopPreview();

    if (IDLE_MS[screen]) armIdle();
  }

  function movePreview(slotId) {
    $(slotId).appendChild(preview);
    if (!preview.getAttribute('src')) preview.src = '/video_feed';
  }
  function stopPreview() {
    preview.removeAttribute('src');
    document.body.appendChild(preview);
  }

  function armIdle() {
    clearTimeout(idleTimer);
    var ms = IDLE_MS[state.screen];
    if (!ms) return;
    idleTimer = setTimeout(function () {
      if (state.screen === 'review') goShare();
      else resetToStart();
    }, ms);
  }
  // Any touch counts as activity
  ['pointerdown', 'keydown'].forEach(function (ev) {
    document.addEventListener(ev, function () { if (IDLE_MS[state.screen]) armIdle(); }, true);
  });

  function resetToStart() {
    clearTimeout(shareTimer);
    clearTimeout(thanksTimer);
    state.result = null;
    state.retakes = 0;
    state.busy = false;
    show('start');
  }

  // ── 1. Start / attract ──────────────────────────────────────────────────
  var slides = [$('attract-a'), $('attract-b')];
  var slidePhotos = [];
  var slideIdx = 0;
  var slideLayer = 0;

  function loadAttractPhotos() {
    return fetch('/api/events/active')
      .then(function (r) { return r.json(); })
      .then(function (active) {
        return fetch('/api/photos' + (active ? '?event=' + encodeURIComponent(active.id) : ''));
      })
      .then(function (r) { return r.json(); })
      .then(function (photos) {
        slidePhotos = (photos || []).slice(0, 30).map(function (p) { return p.r2_url; });
        document.querySelector('.attract-bg').classList.toggle('empty', slidePhotos.length === 0);
        if (slidePhotos.length && !slides[0].classList.contains('show') &&
            !slides[1].classList.contains('show')) nextSlide();
      })
      .catch(function () {
        document.querySelector('.attract-bg').classList.add('empty');
      });
  }

  function nextSlide() {
    if (!slidePhotos.length) return;
    var url = slidePhotos[slideIdx % slidePhotos.length];
    slideIdx++;
    var incoming = slides[slideLayer];
    var outgoing = slides[1 - slideLayer];
    var img = new Image();
    img.onload = function () {
      incoming.style.backgroundImage = 'url("' + url + '")';
      incoming.classList.remove('show');
      void incoming.offsetWidth;            // restart Ken Burns animation
      incoming.classList.add('show');
      outgoing.classList.remove('show');
      slideLayer = 1 - slideLayer;
    };
    img.src = url;
  }

  setInterval(function () { if (state.screen === 'start') nextSlide(); }, SLIDE_MS);
  setInterval(function () { if (state.screen === 'start') loadAttractPhotos(); }, 60000);

  $('screen-start').addEventListener('click', function () {
    requestFullscreen();
    requestWakeLock();
    if (state.backgrounds.length > 1) show('background');
    else startCountdown();                 // no backgrounds uploaded → skip step
  });

  // ── 2. Background picker ────────────────────────────────────────────────
  function loadBackgrounds() {
    return fetch('/backgrounds')
      .then(function (r) { return r.json(); })
      .then(function (list) {
        state.backgrounds = list || [];
        var tiles = $('bg-tiles');
        tiles.innerHTML = '';
        state.backgrounds.forEach(function (bg) {
          var b = document.createElement('button');
          b.className = 'bg-tile' + (bg.id === state.background ? ' selected' : '');
          b.setAttribute('role', 'option');
          b.setAttribute('aria-selected', bg.id === state.background ? 'true' : 'false');
          b.dataset.bg = bg.id;
          if (bg.preview) {
            var img = document.createElement('img');
            img.src = bg.preview;
            img.alt = '';
            img.loading = 'lazy';
            b.appendChild(img);
          } else {
            var none = document.createElement('div');
            none.className = 'tile-none';
            none.textContent = 'No background';
            b.appendChild(none);
          }
          var name = document.createElement('div');
          name.className = 'tile-name';
          name.textContent = bg.id === 'none' ? 'As is' : bg.name;
          b.appendChild(name);
          b.addEventListener('click', function () { selectBackground(bg.id); });
          tiles.appendChild(b);
        });
      })
      .catch(function () { state.backgrounds = []; });
  }

  function selectBackground(id) {
    state.background = id;
    Array.prototype.forEach.call(document.querySelectorAll('.bg-tile'), function (t) {
      var on = t.dataset.bg === id;
      t.classList.toggle('selected', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  // ── 3. Countdown ────────────────────────────────────────────────────────
  var CIRC = 339.3;   // ring circumference (matches CSS)

  function startCountdown() {
    if (state.busy) return;
    state.busy = true;
    show('countdown');

    var ring   = $('cd-progress');
    var num    = $('cd-number');
    var prompt = $('cd-prompt');
    var pose   = PROMPTS[Math.floor(Math.random() * PROMPTS.length)];
    var n      = COUNTDOWN_SECS;

    // Ring fills smoothly over the whole countdown
    ring.style.transition = 'none';
    ring.style.strokeDashoffset = CIRC;
    void ring.getBoundingClientRect();
    ring.style.transition = 'stroke-dashoffset ' + COUNTDOWN_SECS + 's linear';
    ring.style.strokeDashoffset = 0;

    function tick() {
      if (state.screen !== 'countdown') return;   // aborted
      if (n === 0) { capture(); return; }
      num.textContent = n;
      num.classList.remove('tick');
      void num.offsetWidth;
      num.classList.add('tick');
      prompt.textContent = n > 2 ? 'Get ready!' : pose;
      beep(n === 1 ? 880 : 660, 0.12);
      n--;
      setTimeout(tick, 1000);
    }
    tick();
  }

  function capture() {
    var flash = $('flash');
    flash.classList.remove('go');
    void flash.offsetWidth;
    flash.classList.add('go');
    shutter();

    // Let the flash play, then show "processing" — unless the capture already
    // finished (fast hardware) and moved on to review/error.
    setTimeout(function () {
      if (state.screen !== 'countdown') return;
      showProcessingState();
      show('processing');
    }, 350);

    fetch('/capture', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ background: state.background })
    })
      .then(function (r) {
        return r.json().then(function (data) { return { ok: r.ok, data: data }; });
      })
      .then(function (res) {
        state.busy = false;
        if (!res.ok) { showError(res.data && res.data.error); return; }
        state.result = res.data;
        goReview();
      })
      .catch(function () {
        state.busy = false;
        showError('Could not reach the camera.');
      });
  }

  // ── 4. Processing / error ───────────────────────────────────────────────
  function showProcessingState() {
    document.querySelector('.processing-box').classList.remove('has-error');
    $('error-box').hidden = true;
  }
  function showError(detail) {
    show('processing');
    document.querySelector('.processing-box').classList.add('has-error');
    $('error-detail').textContent = detail || 'Please try again.';
    $('error-box').hidden = false;
    idleTimer = setTimeout(resetToStart, 30000);
  }

  // ── 5. Review ───────────────────────────────────────────────────────────
  function goReview() {
    var photo = $('review-photo');
    photo.src = state.result.r2_url + '?t=' + Date.now();
    $('retake-btn').hidden = state.retakes >= MAX_RETAKES;
    // Re-trigger the "developing" animation
    photo.style.animation = 'none';
    void photo.offsetWidth;
    photo.style.animation = '';
    show('review');
  }

  function retake() {
    if (!state.result || state.retakes >= MAX_RETAKES) return;
    state.retakes++;
    var filename = state.result.filename;
    var token = state.result.delete_token || '';
    state.result = null;
    // Remove the rejected photo (DB, disk, R2, event index) — fire and forget.
    // The single-use token from /capture authorises deleting just this photo.
    fetch('/api/photos/' + encodeURI(filename) + '?token=' + encodeURIComponent(token),
          { method: 'DELETE' }).catch(function () {});
    startCountdown();
  }

  // ── 6. Share ────────────────────────────────────────────────────────────
  function goShare() {
    var r = state.result;
    if (!r) { resetToStart(); return; }
    $('share-photo').src = r.r2_url;
    var hasQr = !!r.qr_url;
    $('share-qr-block').hidden = !hasQr;
    $('share-noqr-block').hidden = hasQr;
    if (hasQr) $('share-qr').src = r.qr_url + '?t=' + Date.now();

    // "Done" button ring drains over SHARE_SECS, then auto-advance
    var ring = $('share-ring');
    ring.style.transition = 'none';
    ring.style.strokeDashoffset = 0;
    void ring.getBoundingClientRect();
    ring.style.transition = 'stroke-dashoffset ' + SHARE_SECS + 's linear';
    ring.style.strokeDashoffset = 106.8;

    clearTimeout(shareTimer);
    shareTimer = setTimeout(goThanks, SHARE_SECS * 1000);
    show('share');
  }

  // ── 7. Thanks ───────────────────────────────────────────────────────────
  function goThanks() {
    clearTimeout(shareTimer);
    show('thanks');
    clearTimeout(thanksTimer);
    thanksTimer = setTimeout(resetToStart, THANKS_MS);
  }

  // ── Button wiring ───────────────────────────────────────────────────────
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-action]') : null;
    if (!btn) return;
    switch (btn.dataset.action) {
      case 'back':   resetToStart(); break;
      case 'shoot':  startCountdown(); break;
      case 'retake': retake(); break;
      case 'keep':   goShare(); break;
      case 'done':   goThanks(); break;
      case 'retry':  state.backgrounds.length > 1 ? show('background') : resetToStart(); break;
    }
  });

  // ── Hidden operator access: 4 taps in the top-left corner within 2 s ────
  (function () {
    var taps = [];
    $('admin-corner').addEventListener('pointerdown', function (e) {
      e.stopPropagation();
      var now = Date.now();
      taps = taps.filter(function (t) { return now - t < 2000; });
      taps.push(now);
      if (taps.length >= 4) {
        if (document.fullscreenElement) document.exitFullscreen().catch(function () {});
        window.location.href = '/admin';
      }
    });
    $('admin-corner').addEventListener('click', function (e) { e.stopPropagation(); });
  })();

  // ── Sound (generated, no audio files) ───────────────────────────────────
  var audioCtx = null;
  function ctx() {
    if (!audioCtx) {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (AC) audioCtx = new AC();
    }
    return audioCtx;
  }
  function beep(freq, dur) {
    var ac = ctx(); if (!ac) return;
    var o = ac.createOscillator(), g = ac.createGain();
    o.frequency.value = freq;
    g.gain.setValueAtTime(0.15, ac.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, ac.currentTime + dur);
    o.connect(g); g.connect(ac.destination);
    o.start(); o.stop(ac.currentTime + dur);
  }
  function shutter() {
    var ac = ctx(); if (!ac) return;
    var len = Math.floor(ac.sampleRate * 0.12);
    var buf = ac.createBuffer(1, len, ac.sampleRate);
    var d = buf.getChannelData(0);
    for (var i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 3);
    var src = ac.createBufferSource(), g = ac.createGain();
    g.gain.value = 0.35;
    src.buffer = buf; src.connect(g); g.connect(ac.destination);
    src.start();
  }

  // ── Kiosk helpers ───────────────────────────────────────────────────────
  function requestFullscreen() {
    var el = document.documentElement;
    if (!document.fullscreenElement && el.requestFullscreen) el.requestFullscreen().catch(function () {});
  }
  var wakeLock = null;
  function requestWakeLock() {
    if (wakeLock || !navigator.wakeLock) return;
    navigator.wakeLock.request('screen')
      .then(function (l) { wakeLock = l; l.addEventListener('release', function () { wakeLock = null; }); })
      .catch(function () {});
  }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && state.screen !== 'start') requestWakeLock();
  });
  document.addEventListener('contextmenu', function (e) { e.preventDefault(); });

  // ── Boot ────────────────────────────────────────────────────────────────
  loadBackgrounds();
  loadAttractPhotos();
  show('start');
})();
