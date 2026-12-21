/* คู่มือวิดีโอบนหน้าจริง — ข้อมูลจาก app/guide.py (ฝังใน base.html เป็น #guide-data)
   ฉาก (scene) 3 แบบ: card = การ์ดอธิบาย (ทำอะไร/ใครทำ/ทำเพื่ออะไร/ได้อะไร) · spot = ไฮไลท์ชิ้นส่วนบนหน้าจริง · end = การ์ดจบ
   เสียง: ไฟล์ MP3 ที่สร้างไว้ล่วงหน้า (scripts/build_guide_audio.py) · ไม่มีไฟล์/ปิดเสียง = เดินตามเวลาโดยประมาณ */
(function () {
  'use strict';
  var el = document.getElementById('guide-data');
  if (!el) return;
  var D;
  try { D = JSON.parse(el.textContent); } catch (e) { return; }
  var LS = { get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
             set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) {} } };
  var ICON = {
    play: '<svg viewBox="0 0 24 24"><path d="M7 4.5v15l13-7.5z"/></svg>',
    pause: '<svg viewBox="0 0 24 24"><path d="M6 4h4.5v16H6zM13.5 4H18v16h-4.5z"/></svg>',
    prev: '<svg viewBox="0 0 24 24"><path d="M6 5h2.5v14H6zM20 5v14L9.5 12z"/></svg>',
    next: '<svg viewBox="0 0 24 24"><path d="M15.5 5H18v14h-2.5zM4 5v14l10.5-7z"/></svg>',
    vol: '<svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4zM16 8.5a5 5 0 0 1 0 7M18.5 6a8.5 8.5 0 0 1 0 12" stroke="#fff" stroke-width="1.8" fill="none"/><path d="M4 9h4l5-4v14l-5-4H4z"/></svg>',
    mute: '<svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16.5 9.5l5 5M21.5 9.5l-5 5" stroke="#fff" stroke-width="1.8"/></svg>'
  };
  function h(tag, cls, html) { var n = document.createElement(tag); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  var mobile = function () { return window.innerWidth <= 860; };

  // ── ปุ่มคู่มือ (ซ้ายของกระดิ่งแจ้งเตือน) + เมนูเล็ก ──
  var btn = document.querySelector('.guide-btn'), menu = document.querySelector('.guide-menu');
  if (btn && menu) {
    if (D.page && !LS.get('gd-seen-' + D.page.key)) btn.classList.add('is-new');
    btn.addEventListener('click', function (e) { e.stopPropagation(); menu.classList.toggle('show'); });
    document.addEventListener('click', function (e) { if (!menu.contains(e.target)) menu.classList.remove('show'); });
    menu.addEventListener('click', function (e) {
      var b = e.target.closest('[data-gd]'); if (!b) return;
      menu.classList.remove('show');
      open(b.dataset.gd === 'welcome' ? D.welcome : D.page, true);
    });
  }

  // ── ผู้เล่น ──
  var P = null;   // สถานะของการเล่นปัจจุบัน
  function open(G, play) {
    if (!G) return;
    close();
    var root = h('div', 'gd-root'), shade = h('div', 'gd-shade'), spot = h('div', 'gd-spot'), tip = h('div', 'gd-tip gd-hide');
    var card = h('div', 'gd-card'), bar = h('div', 'gd-bar');
    root.append(shade, spot, card, tip, bar);
    document.body.appendChild(root);
    P = { G: G, i: -1, root: root, shade: shade, spot: spot, tip: tip, card: card, bar: bar, playing: false, muted: LS.get('gd-mute') === '1',
          rate: +(LS.get('gd-rate') || 1), audio: new Audio(), timer: null, raf: 0, t0: 0, dur: 0, target: null, navOpened: false };
    P.audio.preload = 'auto';
    P.audio.playbackRate = P.rate;
    P.audio.addEventListener('ended', function () { if (P && P.playing) P.timer = setTimeout(next, 650); });
    P.audio.addEventListener('error', function () { if (P && P.playing && P.audio.src) fallbackTimer(); });
    buildCard();
    buildBar();
    shade.addEventListener('click', function () { if (P.i >= 0) toggle(); });
    window.addEventListener('resize', place); window.addEventListener('scroll', place, true);
    document.addEventListener('keydown', keys, true);
    show(-1);
    if (play) start();
  }
  function close() {
    if (!P) return;
    stopMedia();
    if (P.navOpened) document.body.classList.remove('nav-open');
    window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true);
    document.removeEventListener('keydown', keys, true);
    P.root.remove(); P = null;
  }
  function keys(e) {
    if (!P) return;
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === ' ' || e.key === 'k') { e.preventDefault(); if (P.i < 0) start(); else toggle(); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); next(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); prev(); }
  }

  function buildCard() {
    var G = P.G, c = G.card, html = '<span class="gc-eye">' + esc(c.eyebrow) + '</span><h2>' + esc(c.title) + '</h2>';
    if (c.sub) html += '<p class="gc-sub">' + esc(c.sub) + '</p>';
    if (c.layout === 'scenes') {
      html += '<div class="gc-scenes">' + c.boxes.map(function (b) { return '<div class="gc-scene" data-box="' + esc(b.id) + '"><b>' + esc(b.icon + ' ' + b.h) + '</b><span>' + esc(b.p) + '</span></div>'; }).join('') + '</div>';
    } else {
      html += '<div class="gc-grid">' + c.boxes.map(function (b) { return '<div class="gc-box" data-box="' + esc(b.id) + '"><h3>' + esc(b.icon + ' ' + b.h) + '</h3><p>' + esc(b.p) + '</p></div>'; }).join('') + '</div>';
    }
    html += '<div class="gc-go"><button class="gc-big" data-a="start">' + ICON.play.replace('<svg', '<svg width="16" height="16" fill="#fff"') + esc(c.cta || 'เริ่มดูคู่มือ') + '</button>'
      + '<button class="gc-ghost" data-a="close">' + esc(G.kind === 'welcome' ? 'ไว้ทีหลัง' : 'ปิด') + '</button>'
      + (G.kind === 'welcome' ? '<label class="gc-chk"><input type="checkbox" data-a="off"' + (LS.get('gd-welcome-off') === '1' ? ' checked' : '') + '> ไม่ต้องแสดงตอนเข้าระบบอีก</label>' : '')
      + '</div>';
    P.card.innerHTML = html;
    P.card.addEventListener('click', function (e) {
      var a = e.target.closest('[data-a]'); if (!a) return;
      if (a.dataset.a === 'start') start();
      else if (a.dataset.a === 'close') close();
      else if (a.dataset.a === 'again') { show(-1); start(); }
      else if (a.dataset.a === 'page') { var pg = D.page; close(); open(pg, true); }
    });
    P.card.addEventListener('change', function (e) { if (e.target.dataset.a === 'off') LS.set('gd-welcome-off', e.target.checked ? '1' : '0'); });
  }
  function endCard() {
    var G = P.G, e = G.end;
    P.card.innerHTML = '<span class="gc-eye">' + esc(e.eyebrow) + '</span><h2>' + esc(e.title) + '</h2><p class="gc-sub">' + esc(e.sub) + '</p>'
      + (e.tips && e.tips.length ? '<div class="gc-grid">' + e.tips.map(function (t) { return '<div class="gc-box"><h3>' + esc(t.icon + ' ' + t.h) + '</h3><p>' + esc(t.p) + '</p></div>'; }).join('') + '</div>' : '')
      + '<div class="gc-go"><button class="gc-big" data-a="close">เริ่มใช้งานเลย</button><button class="gc-ghost" data-a="again">ดูอีกครั้ง</button>'
      + (G.kind === 'welcome' && D.page ? '<button class="gc-ghost" data-a="page">▶ คู่มือหน้านี้: ' + esc(D.page.title) + '</button>' : '')
      + (D.index_url && G.kind !== 'welcome' ? '<a class="gc-ghost" style="text-decoration:none" href="' + esc(D.index_url) + '">คู่มือทุกโมดูล</a>' : '') + '</div>';
  }
  function buildBar() {
    var n = P.G.scenes.length;
    P.bar.innerHTML = '<div class="gd-prog">' + new Array(n + 1).join('<i><u></u></i>') + '</div>'
      + '<div class="gd-row"><button class="gd-prev" title="ย้อนกลับ (←)">' + ICON.prev + '</button>'
      + '<button class="gd-pp" title="เล่น/หยุด (Space)">' + ICON.play + '</button>'
      + '<button class="gd-next" title="ถัดไป (→)">' + ICON.next + '</button>'
      + '<div class="gd-lbl"></div>'
      + '<button class="gd-spd" title="ความเร็ว">' + P.rate + '×</button>'
      + '<button class="gd-mute" title="เปิด/ปิดเสียง">' + (P.muted ? ICON.mute : ICON.vol) + '</button>'
      + '<button class="gd-x" title="ปิด (Esc)">✕</button></div>';
    var q = function (s) { return P.bar.querySelector(s); };
    q('.gd-prev').onclick = prev; q('.gd-next').onclick = next;
    q('.gd-pp').onclick = function () { if (P.i < 0) start(); else toggle(); };
    q('.gd-x').onclick = close;
    q('.gd-spd').onclick = function () {
      var r = [1, 1.25, 1.5, 0.85], k = (r.indexOf(P.rate) + 1) % r.length; P.rate = r[k];
      LS.set('gd-rate', P.rate); P.audio.playbackRate = P.rate; this.textContent = P.rate + '×';
    };
    q('.gd-mute').onclick = function () {
      P.muted = !P.muted; LS.set('gd-mute', P.muted ? '1' : '0'); this.innerHTML = P.muted ? ICON.mute : ICON.vol;
      if (P.playing && P.i >= 0) play(P.i);
    };
    [].forEach.call(P.bar.querySelectorAll('.gd-prog i'), function (b, k) { b.onclick = function () { P.playing = true; setPP(); play(k); }; });
  }
  function setPP() { if (P) P.bar.querySelector('.gd-pp').innerHTML = P.playing ? ICON.pause : ICON.play; }
  function label() {
    var n = P.G.scenes.length, s = P.G.scenes[P.i], l = P.bar.querySelector('.gd-lbl');
    l.innerHTML = P.i < 0 ? '<b>' + esc(P.G.title) + '</b> · ' + n + ' ฉาก · ประมาณ ' + esc(P.G.minutes) + ' นาที'
      : '<b>' + (P.i + 1) + '/' + n + '</b> · ' + esc(s.label || P.G.title);
    [].forEach.call(P.bar.querySelectorAll('.gd-prog i'), function (b, k) { b.classList.toggle('done', k < P.i); b.firstChild.style.width = k < P.i ? '' : (k > P.i ? '0' : '0'); });
  }

  function start() {
    if (!P) return;
    P.playing = true; setPP();
    if (P.G.key) { LS.set('gd-seen-' + P.G.key, '1'); if (btn && D.page && P.G.key === D.page.key) btn.classList.remove('is-new'); }
    play(Math.max(0, P.i));
  }
  function toggle() {
    if (!P) return;
    if (P.i >= P.G.scenes.length) return;
    P.playing = !P.playing; setPP();
    if (P.playing) {
      if (P.audio.src && !P.muted && P.audio.paused && P.audio.currentTime > 0 && !P.audio.ended) { P.audio.play().catch(function () {}); tick(); }
      else play(P.i);
    } else { P.audio.pause(); clearTimeout(P.timer); cancelAnimationFrame(P.raf); P.pausedAt = performance.now(); }
  }
  function next() { if (!P) return; if (P.i + 1 >= P.G.scenes.length) return finish(); if (P.i < 0) { start(); return; } play(P.i + 1); }
  function prev() { if (!P) return; play(Math.max(0, P.i - 1)); }
  function stopMedia() { if (!P) return; clearTimeout(P.timer); cancelAnimationFrame(P.raf); try { P.audio.pause(); } catch (e) {} }

  function play(i) {
    if (!P) return;
    stopMedia();
    show(i);
    var s = P.G.scenes[i];
    P.dur = (s.dur || Math.max(3.5, s.text.length / 13)) / P.rate;
    P.t0 = performance.now();
    if (!P.playing) return;
    if (!P.muted && s.audio) {
      P.audio.src = s.audio; P.audio.playbackRate = P.rate;
      var pr = P.audio.play();
      if (pr && pr.catch) pr.catch(function () { if (P && P.audio.src === s.audio || P) { P.playing = false; setPP(); hint(); } });
    } else {
      P.audio.removeAttribute('src');
      fallbackTimer();
    }
    tick();
  }
  function hint() {   // เบราว์เซอร์ไม่ยอมเล่นเสียงเอง (ยังไม่ได้แตะหน้า) → รอให้กด ▶
    var l = P.bar.querySelector('.gd-lbl'); l.innerHTML = '<b>กด ▶ เพื่อฟังเสียงพากษ์</b>';
  }
  function fallbackTimer() { clearTimeout(P.timer); P.timer = setTimeout(function () { if (P && P.playing) next(); }, P.dur * 1000 + 400); P.audio.removeAttribute('src'); }
  function tick() {
    cancelAnimationFrame(P.raf);
    var bar = P.bar.querySelectorAll('.gd-prog i')[P.i];
    (function f() {
      if (!P || !bar) return;
      var a = P.audio, p = (a.src && !P.muted && a.duration) ? a.currentTime / a.duration : (performance.now() - P.t0) / (P.dur * 1000);
      bar.firstChild.style.width = Math.min(100, p * 100) + '%';
      if (P.playing) P.raf = requestAnimationFrame(f);
    })();
  }
  function finish() {
    stopMedia();
    P.i = P.G.scenes.length; P.playing = false; setPP();
    [].forEach.call(P.bar.querySelectorAll('.gd-prog i'), function (b) { b.classList.add('done'); });
    P.bar.querySelector('.gd-lbl').innerHTML = '<b>จบคู่มือ</b> · ' + esc(P.G.title);
    unspot(); P.card.classList.remove('gd-hide'); P.tip.classList.add('gd-hide');
    endCard();
    if (P.G.end && P.G.end.audio && !P.muted) { P.audio.src = P.G.end.audio; P.audio.playbackRate = P.rate; P.audio.play().catch(function () {}); }
  }

  // ── แสดงฉาก ──
  function show(i) {
    P.i = i; label();
    var s = P.G.scenes[i];
    if (i < 0 || s.type === 'card') {
      if (i < 0) { buildCardHTMLAgain(); }
      unspot(); P.tip.classList.add('gd-hide'); P.card.classList.remove('gd-hide');
      P.card.querySelector('.gc-go').classList.toggle('gd-hide', i >= 0);
      [].forEach.call(P.card.querySelectorAll('[data-box]'), function (b) { b.classList.toggle('on', !!s && b.dataset.box === s.box); });
      var on = s && P.card.querySelector('[data-box="' + s.box + '"]'); if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      return;
    }
    P.card.classList.add('gd-hide');
    P.tip.classList.remove('gd-hide');
    P.tip.innerHTML = '<div class="gd-k"><b>ขั้นที่ ' + s.n + '</b>' + esc(s.label || '') + '</div><div class="gd-t">' + esc(s.text) + '</div>';
    if (s.click) { var c = find(s.click); if (c) try { c.click(); } catch (e) {} }
    var t = find(s.sel);
    P.target = t;
    if (!t) {   // ส่วนที่ขึ้นเฉพาะตอนมีข้อมูล (เช่น ปุ่มยืนยันยอดเมื่อมีคนแจ้งโอน) → ยังเล่าต่อ พร้อมบอกว่าตอนนี้ยังไม่มี
      P.tip.insertAdjacentHTML('beforeend', '<div class="gd-note">ตอนนี้หน้านี้ยังไม่มีรายการส่วนนี้ — จะขึ้นให้เห็นเมื่อมีข้อมูล</div>');
      if (P.navOpened) { document.body.classList.remove('nav-open'); P.navOpened = false; }
      unspot(); place(); return;
    }
    var side = t.closest('.sidebar');
    if (side && mobile() && !document.body.classList.contains('nav-open')) { document.body.classList.add('nav-open'); P.navOpened = true; }
    if (!side && P.navOpened) { document.body.classList.remove('nav-open'); P.navOpened = false; }
    for (var d = t.parentElement; d; d = d.parentElement) if (d.tagName === 'DETAILS' && !d.open) d.open = true;
    t.scrollIntoView({ block: 'center', behavior: 'smooth' });
    P.root.classList.add('has-spot');
    place(); setTimeout(place, 380); setTimeout(place, 800);
  }
  function buildCardHTMLAgain() { if (!P.card.querySelector('.gc-go')) { var n = P.card.cloneNode(false); P.card.replaceWith(n); P.card = n; buildCard(); } }
  function unspot() { P.target = null; P.root.classList.remove('has-spot'); }
  function visible(n) { var r = n.getBoundingClientRect(); return r.width > 2 && r.height > 2 && getComputedStyle(n).visibility !== 'hidden'; }
  function find(sel) {
    if (!sel) return null;
    var list = [].concat(sel), firstAny = null;
    for (var k = 0; k < list.length; k++) {
      var all; try { all = document.querySelectorAll(list[k]); } catch (e) { continue; }
      for (var j = 0; j < all.length; j++) {
        if (all[j].closest('.gd-root')) continue;
        if (visible(all[j])) return all[j];
        if (!firstAny && all[j].closest('details:not([open])')) firstAny = all[j];
      }
    }
    return firstAny;
  }
  function place() {
    if (!P || P.i < 0 || P.i >= P.G.scenes.length || P.G.scenes[P.i].type === 'card') return;
    var vw = window.innerWidth, vh = window.innerHeight, barH = P.bar.offsetHeight + 24, tip = P.tip, tw = tip.offsetWidth, th = tip.offsetHeight, pad = 8, x, y;
    if (!P.target) { tip.style.left = (vw - tw) / 2 + 'px'; tip.style.top = Math.max(12, (vh - barH - th) / 2) + 'px'; return; }
    var r = P.target.getBoundingClientRect();
    var L = Math.max(4, r.left - pad), T = Math.max(4, r.top - pad), R = Math.min(vw - 4, r.right + pad), B = Math.min(vh - 4, r.bottom + pad);
    if (B - T > vh * 0.62) B = T + vh * 0.62;   // ชิ้นใหญ่มาก: ไฮไลท์ส่วนบนพอ ให้มีที่วางคำบรรยาย
    var S = P.spot.style; S.left = L + 'px'; S.top = T + 'px'; S.width = Math.max(0, R - L) + 'px'; S.height = Math.max(0, B - T) + 'px';
    if (P.target.closest('.sidebar') && !mobile() && R + 14 + tw < vw) { x = R + 14; y = T; }   // เมนูซ้าย: วางขวามือ ไม่บังเมนูถัดไป
    else if (B + 14 + th < vh - barH) { y = B + 14; x = L; }
    else if (T - 14 - th > 8) { y = T - 14 - th; x = L; }
    else if (R + 14 + tw < vw) { x = R + 14; y = T; }
    else if (L - 14 - tw > 0) { x = L - 14 - tw; y = T; }
    else { x = (vw - tw) / 2; y = vh - barH - th - 6; }
    tip.style.left = Math.max(10, Math.min(vw - tw - 10, x)) + 'px';
    tip.style.top = Math.max(10, Math.min(vh - barH - th - 4, y)) + 'px';
  }

  // ── เริ่มอัตโนมัติ: วิดีโอต้อนรับหลังเข้าสู่ระบบ · ?guide=1 = เปิดคู่มือหน้านี้ ──
  function boot() {
    var q = new URLSearchParams(location.search);
    if (q.get('guide') === '1' && D.page) open(D.page, false);
    else if (q.get('guide') === 'welcome' && D.welcome) open(D.welcome, false);
    else if (D.auto_welcome && D.welcome && LS.get('gd-welcome-off') !== '1') open(D.welcome, false);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
  window.JeraiGuide = { open: function (k) { open(k === 'welcome' ? D.welcome : D.page, true); }, close: close };
})();
