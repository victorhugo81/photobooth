// Gallery page (/gallery): lightbox, admin selection + bulk delete.
(function () {
  'use strict';

  var G = window.GALLERY || {};
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var grid = $('#g-grid');

  // ── Dates & times in the viewer's locale ─────────────────────────────
  $$('.js-date').forEach(function (el) {
    var d = new Date(el.getAttribute('datetime') + 'T12:00:00');
    if (!isNaN(d)) el.textContent = d.toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' });
  });
  $$('.js-time').forEach(function (el) {
    var d = new Date(el.getAttribute('datetime'));
    if (isNaN(d)) return;
    el.textContent = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' · ' +
                     d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  });

  // ── Toast ────────────────────────────────────────────────────────────
  var toastEl = $('#g-toast'), toastTimer;
  function toast(msg, isError) {
    toastEl.textContent = msg;
    toastEl.classList.toggle('error', !!isError);
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove('show'); }, 3200);
  }

  function items() { return $$('.g-item', grid || document); }
  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function setCount(n) {
    G.total = n;
    var c = $('#g-count');
    if (c) c.textContent = plural(n, 'photo');
    var all = $('#g-delete-all-btn');
    if (all) all.lastChild.textContent = ' Delete all ' + n;
  }

  // ── Lightbox ─────────────────────────────────────────────────────────
  var lb = $('#g-lightbox'), lbImg = $('.g-lb-img', lb), lbIndex = 0, lastFocus = null;

  function showAt(i) {
    var list = items();
    if (!list.length) { closeLightbox(); return; }
    lbIndex = (i + list.length) % list.length;
    var it = list[lbIndex];
    lbImg.src = it.dataset.src;
    lbImg.alt = $('img', it).alt;
    $('.g-lb-pos', lb).textContent = (lbIndex + 1) + ' / ' + list.length;
    var dl = $('.g-lb-open', lb);
    dl.href = it.dataset.src;
    dl.setAttribute('download', it.dataset.filename.split('/').pop());
    var multi = list.length > 1;
    $('.g-lb-prev', lb).hidden = !multi;
    $('.g-lb-next', lb).hidden = !multi;
  }
  function openLightbox(i) {
    lastFocus = document.activeElement;
    lb.hidden = false;
    document.body.style.overflow = 'hidden';
    showAt(i);
    $('.g-lb-close', lb).focus();
  }
  function closeLightbox() {
    lb.hidden = true;
    lbImg.removeAttribute('src');
    document.body.style.overflow = '';
    if (lastFocus) lastFocus.focus();
  }
  $('.g-lb-close', lb).addEventListener('click', closeLightbox);
  $('.g-lb-prev', lb).addEventListener('click', function () { showAt(lbIndex - 1); });
  $('.g-lb-next', lb).addEventListener('click', function () { showAt(lbIndex + 1); });
  lb.addEventListener('click', function (e) { if (e.target === lb) closeLightbox(); });
  document.addEventListener('keydown', function (e) {
    var openDialog = document.querySelector('dialog[open]');
    if (openDialog) return;  // Esc closes just the dialog
    if (lb.hidden) {
      if (e.key === 'Escape' && document.body.classList.contains('selecting')) exitSelect();
      return;
    }
    if (e.key === 'Escape') closeLightbox();
    else if (e.key === 'ArrowLeft') showAt(lbIndex - 1);
    else if (e.key === 'ArrowRight') showAt(lbIndex + 1);
  });
  // Swipe on touch screens
  var touchX = null;
  lb.addEventListener('touchstart', function (e) { touchX = e.touches[0].clientX; }, { passive: true });
  lb.addEventListener('touchend', function (e) {
    if (touchX === null) return;
    var dx = e.changedTouches[0].clientX - touchX;
    if (Math.abs(dx) > 50) showAt(lbIndex + (dx < 0 ? 1 : -1));
    touchX = null;
  });

  if (grid) {
    grid.addEventListener('click', function (e) {
      var it = e.target.closest('.g-item');
      if (!it) return;
      if (e.target.closest('.g-trash')) { e.preventDefault(); deleteOne(it); return; }
      if (!e.target.closest('.g-link')) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;  // let "open in new tab" work
      e.preventDefault();
      if (document.body.classList.contains('selecting')) toggleSelected(it);
      else openLightbox(items().indexOf(it));
    });
  }

  // ── Scope switcher (admin) ───────────────────────────────────────────
  var scopeSel = $('#g-scope');
  if (scopeSel) scopeSel.addEventListener('change', function () {
    window.location.href = '/gallery?' + scopeSel.value;
  });

  if (!G.isAdmin) return;

  // ── Admin: confirm dialog ────────────────────────────────────────────
  var dlg = $('#g-confirm');
  function confirmDelete(title, bodyHtml, okLabel) {
    return new Promise(function (resolve) {
      $('#g-confirm-title').textContent = title;
      $('#g-confirm-body').innerHTML = bodyHtml;
      $('#g-confirm-ok').textContent = okLabel;
      dlg.returnValue = '';
      dlg.addEventListener('close', function onClose() {
        dlg.removeEventListener('close', onClose);
        resolve(dlg.returnValue === 'ok');
      });
      dlg.showModal();
      dlg.querySelector('button[value="cancel"]').focus();
    });
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  var cantUndo = ' from ' + esc(G.storage) + '. This can’t be undone.';

  async function api(url, opts) {
    var resp = await fetch(url, opts);
    if (resp.status === 401) { window.location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search); throw new Error('login'); }
    var data = await resp.json().catch(function () { return {}; });
    if (!resp.ok) throw new Error(data.error || 'Delete failed');
    return data;
  }

  function removeItems(els) {
    els.forEach(function (el) { el.classList.add('removing'); });
    setTimeout(function () {
      els.forEach(function (el) { el.remove(); });
      if (!items().length) window.location.reload();  // next page, or the empty state
    }, 300);
    setCount(Math.max(0, G.total - els.length));
  }

  // Single photo (hover trash, lightbox Delete)
  async function deleteOne(it) {
    var ok = await confirmDelete('Delete this photo?', 'It will be removed' + cantUndo, 'Delete photo');
    if (!ok) return false;
    try {
      await api('/api/photos/' + it.dataset.filename, { method: 'DELETE' });
      removeItems([it]);
      toast('Photo deleted');
      return true;
    } catch (err) {
      if (err.message !== 'login') toast(err.message, true);
      return false;
    }
  }
  var lbDel = $('.g-lb-delete', lb);
  if (lbDel) lbDel.addEventListener('click', async function () {
    var it = items()[lbIndex];
    if (!it) return;
    // The confirm dialog opens in the top layer, above the viewer.
    if (!(await deleteOne(it))) return;
    if (items().length <= 1) { closeLightbox(); return; }
    setTimeout(function () { showAt(lbIndex); }, 320);  // after the tile is removed
  });

  // ── Admin: selection mode ────────────────────────────────────────────
  var selbar = $('#g-selbar'), selBtn = $('#g-select-btn'), selDel = $('#g-sel-delete');
  function selected() { return items().filter(function (el) { return el.classList.contains('selected'); }); }
  function updateSel() {
    var n = selected().length;
    $('#g-sel-count').textContent = n + ' selected';
    selDel.disabled = n === 0;
    selDel.textContent = n ? 'Delete ' + plural(n, 'photo') : 'Delete';
    $('#g-sel-page').textContent = n === items().length ? 'Clear selection' : 'Select all on page';
  }
  function toggleSelected(it) { it.classList.toggle('selected'); updateSel(); }
  function enterSelect() {
    document.body.classList.add('selecting');
    selbar.hidden = false;
    selBtn.classList.add('active');
    updateSel();
  }
  function exitSelect() {
    document.body.classList.remove('selecting');
    selbar.hidden = true;
    selBtn.classList.remove('active');
    items().forEach(function (el) { el.classList.remove('selected'); });
  }
  if (selBtn) selBtn.addEventListener('click', function () {
    document.body.classList.contains('selecting') ? exitSelect() : enterSelect();
  });
  $('#g-sel-cancel').addEventListener('click', exitSelect);
  $('#g-sel-page').addEventListener('click', function () {
    var all = selected().length === items().length;
    items().forEach(function (el) { el.classList.toggle('selected', !all); });
    updateSel();
  });
  selDel.addEventListener('click', async function () {
    var els = selected();
    if (!els.length) return;
    var ok = await confirmDelete('Delete ' + plural(els.length, 'photo') + '?',
      'The selected photos will be removed' + cantUndo, 'Delete ' + plural(els.length, 'photo'));
    if (!ok) return;
    selDel.disabled = true;
    try {
      var data = await api('/api/photos/bulk-delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filenames: els.map(function (el) { return el.dataset.filename; }) }),
      });
      var failed = new Set(data.failed || []);
      removeItems(els.filter(function (el) { return !failed.has(el.dataset.filename); }));
      exitSelect();
      toast(failed.size ? (data.deleted + ' deleted, ' + failed.size + ' failed') : (plural(data.deleted, 'photo') + ' deleted'), failed.size > 0);
    } catch (err) {
      if (err.message !== 'login') toast(err.message, true);
      updateSel();
    }
  });

  // ── Admin: delete everything in this view ────────────────────────────
  var allBtn = $('#g-delete-all-btn');
  if (allBtn) allBtn.addEventListener('click', async function () {
    var n = G.total;
    var where = G.scope.event ? ('from <strong>' + esc(G.scopeName) + '</strong>')
              : G.scope.date  ? ('taken on <strong>' + esc(G.scopeName) + '</strong>')
              : 'from <strong>every event</strong>';
    var ok = await confirmDelete('Delete all ' + plural(n, 'photo') + '?',
      'All <strong>' + plural(n, 'photo') + '</strong> ' + where + ' will be removed' + cantUndo,
      'Delete all ' + n);
    if (!ok) return;
    allBtn.disabled = true;
    allBtn.lastChild.textContent = ' Deleting…';
    var body = { all: true };
    if (G.scope.event) body.event = G.scope.event;
    else if (G.scope.date) body.date = G.scope.date;
    try {
      var data = await api('/api/photos/bulk-delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      sessionStorage.setItem('g-flash', plural(data.deleted, 'photo') + ' deleted' +
        (data.failed && data.failed.length ? ' (' + data.failed.length + ' failed)' : ''));
      var url = new URL(window.location.href);
      url.searchParams.delete('page');
      window.location.href = url.toString();
    } catch (err) {
      if (err.message !== 'login') toast(err.message, true);
      allBtn.disabled = false;
      setCount(G.total);
    }
  });

  var flash = sessionStorage.getItem('g-flash');
  if (flash) { sessionStorage.removeItem('g-flash'); toast(flash); }
})();
