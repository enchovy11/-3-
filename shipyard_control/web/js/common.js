/* 공통: API 호출, 실시간 연결(SSE), 시간 표시, 아이콘, 알림 소리, 토스트, 확인 창 */
'use strict';
window.YC = (function () {
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.prototype.slice.call((el || document).querySelectorAll(s));
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = s => (s === null || s === undefined ? '' : String(s)).replace(/[&<>"']/g, c => ESC[c]);

  // ── 시간 (서버 시계 기준) ──
  let skew = 0;
  const now = () => Date.now() / 1000 + skew;
  function setServerTime(ts) { if (typeof ts === 'number') skew = ts - Date.now() / 1000; }
  const p2 = n => (n < 10 ? '0' : '') + n;
  function hm(ts) { if (!ts) return ''; const d = new Date(ts * 1000); return p2(d.getHours()) + ':' + p2(d.getMinutes()); }
  function hms(ts) { if (!ts) return ''; const d = new Date(ts * 1000); return hm(ts) + ':' + p2(d.getSeconds()); }
  function dur(sec) {
    if (sec === null || sec === undefined || !isFinite(sec)) return '—';
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return sec + '초';
    const m = Math.floor(sec / 60), s = sec % 60;
    if (m < 60) return s ? m + '분 ' + s + '초' : m + '분';
    return Math.floor(m / 60) + '시간 ' + (m % 60) + '분';
  }
  /* 숫자는 크게, 단위는 작게: "2분 14초" → <b>2</b><small>분</small>… */
  function durHTML(sec) {
    if (sec === null || sec === undefined || !isFinite(sec)) return '—';
    return esc(dur(sec)).replace(/(\d+)([^\d\s]+)/g, '$1<small>$2</small>');
  }
  function mmss(sec) { sec = Math.max(0, Math.floor(sec)); return Math.floor(sec / 60) + ':' + p2(sec % 60); }
  function ago(ts) {
    const d = now() - ts;
    if (d < 5) return '방금';
    if (d < 60) return Math.floor(d) + '초 전';
    if (d < 3600) return Math.floor(d / 60) + '분 전';
    if (d < 86400) return Math.floor(d / 3600) + '시간 전';
    return hm(ts);
  }
  function until(ts) {
    const d = ts - now();
    if (d < 60) return '1분 이내';
    if (d < 3600) return '약 ' + Math.round(d / 60) + '분 후';
    return '약 ' + Math.floor(d / 3600) + '시간 ' + Math.round((d % 3600) / 60) + '분 후';
  }
  function etaText(sec) {
    if (sec === null || sec === undefined) return '';
    if (sec < 3) return '곧 도착';
    if (sec < 60) return '약 ' + Math.round(sec) + '초 후 도착';
    return '약 ' + Math.floor(sec / 60) + '분 ' + p2(Math.round(sec % 60)) + '초 후 도착';
  }

  /* 조사 '(으)로' — 절단장→절단장으로, 자재창고 B→자재창고 B로 */
  function ro(w) {
    if (!w) return w || '';
    const c = w.charCodeAt(w.length - 1);
    if (c >= 0xAC00 && c <= 0xD7A3) { const j = (c - 0xAC00) % 28; return w + (j === 0 || j === 8 ? '로' : '으로'); }
    const ch = w[w.length - 1];
    if (/[0-9]/.test(ch)) return w + ('036'.indexOf(ch) >= 0 ? '으로' : '로');
    if (/[mnMN]/.test(ch)) return w + '으로';
    return w + '로';
  }

  /* data-t 속성이 붙은 요소의 시간 글자를 1초마다 갱신 */
  function tickTimes(root) {
    $$('[data-t]', root).forEach(el => {
      const ts = +el.dataset.ts;
      let s = '';
      if (ts) {
        switch (el.dataset.t) {
          case 'ago': s = ago(ts); break;
          case 'hm': s = hm(ts); break;
          case 'hms': s = hms(ts); break;
          case 'elapsed': s = mmss(now() - ts); break;
          case 'until': s = until(ts); break;
        }
      }
      if (el.textContent !== s) el.textContent = s;
    });
  }
  setInterval(() => tickTimes(document), 1000);

  /* 내용이 바뀐 경우에만 다시 그림 (열려 있는 선택 상자·포커스 유지) */
  function setHTML(el, html) {
    if (!el || el._html === html) return false;
    el._html = html;
    el.innerHTML = html;
    tickTimes(el);
    return true;
  }

  // ── 아이콘 (24×24 선 아이콘) ──
  const ICONS = {
    truck: '<path d="M2.5 6.5h11v9h-11z"/><path d="M13.5 9.5h4l3 3.2v2.8h-7"/><circle cx="6.5" cy="17.5" r="1.8"/><circle cx="16.5" cy="17.5" r="1.8"/>',
    loadIn: '<rect x="4" y="12.5" width="16" height="8" rx="1.5"/><path d="M12 3v7.5M8.5 7.5 12 11l3.5-3.5"/>',
    loadOut: '<rect x="4" y="12.5" width="16" height="8" rx="1.5"/><path d="M12 11V3.5M8.5 6.5 12 3l3.5 3.5"/>',
    pause: '<rect x="6.5" y="5" width="3.5" height="14" rx="1"/><rect x="14" y="5" width="3.5" height="14" rx="1"/>',
    octagon: '<path d="M8.2 2.8h7.6l5.4 5.4v7.6l-5.4 5.4H8.2l-5.4-5.4V8.2z"/><path d="M8.5 12h7"/>',
    alert: '<path d="M12 3.5 21.5 20h-19z"/><path d="M12 10v4.5M12 17.3v.1"/>',
    wifiOff: '<path d="M2 8.8a15 15 0 0 1 20 0M5.2 12.3a10.5 10.5 0 0 1 13.6 0M8.6 15.7a5.5 5.5 0 0 1 6.8 0"/><path d="M12 19.3v.1"/><path d="M3.5 3.5l17 17"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="m8 12.3 2.8 2.8L16.2 9.5"/>',
    ok: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    home: '<path d="M3.5 11 12 4l8.5 7"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5.5h4V20"/>',
    play: '<path d="M7.5 5.2v13.6a.8.8 0 0 0 1.2.7l10.6-6.8a.8.8 0 0 0 0-1.4L8.7 4.5a.8.8 0 0 0-1.2.7z" fill="currentColor" stroke="none"/>',
    retry: '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20.2 4v4.6h-4.6"/>',
    x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    pin: '<path d="M12 21s-6.5-6.2-6.5-11.5a6.5 6.5 0 0 1 13 0C18.5 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.3"/>',
    battery: '<rect x="2.5" y="7" width="17" height="10" rx="2"/><path d="M22 10.5v3M6 10.5v3"/>',
    sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    bell: '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    crosshair: '<circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="1.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    vol: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18.3 6.5a7.5 7.5 0 0 1 0 11"/>',
    volX: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="m16 9.5 5 5M21 9.5l-5 5"/>',
    qr: '<rect x="3.5" y="3.5" width="6.5" height="6.5" rx="1"/><rect x="14" y="3.5" width="6.5" height="6.5" rx="1"/><rect x="3.5" y="14" width="6.5" height="6.5" rx="1"/><path d="M14 14h2.5v2.5H14zM18.5 18.5h2v2h-2zM14 20h1M20.5 14v2"/>',
    arrow: '<path d="M4.5 12h15M13.5 6l6 6-6 6"/>',
    trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13"/>',
    zap: '<path d="M13 2.5 4.5 13.5H11l-1 8 8.5-11H12z"/>',
    map: '<path d="M3.5 6.5 9 4l6 2.5L20.5 4v13.5L15 20l-6-2.5-5.5 2.5z"/><path d="M9 4v13.5M15 6.5V20"/>',
    user: '<circle cx="12" cy="8" r="3.8"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
    monitor: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8.5 20h7M12 16v4"/>',
    robot: '<rect x="5" y="8" width="14" height="11" rx="2.5"/><path d="M12 4.5V8M9.3 13.2v.1M14.7 13.2v.1M3 13v2M21 13v2"/>',
    server: '<rect x="4" y="4" width="16" height="6.5" rx="1.5"/><rect x="4" y="13.5" width="16" height="6.5" rx="1.5"/><path d="M8 7.2v.1M8 16.7v.1"/>',
    list: '<path d="M9 6h11M9 12h11M9 18h11M4.5 6v.1M4.5 12v.1M4.5 18v.1"/>',
    box: '<path d="M3.5 7.5 12 3.5l8.5 4v9L12 20.5l-8.5-4z"/><path d="M3.5 7.5 12 11.5l8.5-4M12 11.5v9"/>',
    up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
    ext: '<path d="M14 4.5h5.5V10M19.5 4.5 11 13M18 14v5.5H4.5V6H10"/>',
    gauge: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="m12 18 4-5.5"/>',
    yard: '<path d="M3 20.5h18"/><path d="M5 20.5V9l7-4.5L19 9v11.5"/><path d="M9 20.5v-5h6v5"/><path d="M9 11h6"/>',
    print: '<path d="M7 9V3.5h10V9"/><path d="M7 16.5H5.5a2 2 0 0 1-2-2V11a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2v3.5a2 2 0 0 1-2 2H17"/><path d="M7 13.5h10v7H7z"/>',
    wifi: '<path d="M2 8.8a15 15 0 0 1 20 0M5.2 12.3a10.5 10.5 0 0 1 13.6 0M8.6 15.7a5.5 5.5 0 0 1 6.8 0"/><path d="M12 19.3v.1"/>',
    gantt: '<path d="M3.5 4v16.5H20"/><path d="M7 7.5h6.5M10 12h7.5M8 16.5h5"/>',
    checklist: '<path d="M11 6.5h9M11 12h9M11 17.5h9"/><path d="m3.5 6.5 1.6 1.6 2.8-3.2M3.5 12l1.6 1.6 2.8-3.2M3.5 17.5l1.6 1.6 2.8-3.2"/>',
    phone: '<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.8 18.3h2.4"/>',
    flag: '<path d="M5.5 21V3.8"/><path d="M5.5 4.5h12l-2.6 4.2 2.6 4.3h-12"/>',
    dots: '<path d="M6 12h.1M12 12h.1M18 12h.1"/>',
  };
  function icon(name, cls) {
    return '<svg class="ic' + (cls ? ' ' + cls : '') + '" viewBox="0 0 24 24" aria-hidden="true">' + (ICONS[name] || '') + '</svg>';
  }
  /* 서버가 보낸 버튼 글자 앞의 기호(▶ 🏠 ↻ ✔ ✕)를 아이콘으로 */
  const SYMBOL_ICON = { '▶': 'play', '🏠': 'home', '↻': 'retry', '✔': 'ok', '✕': 'x' };
  function labelHTML(label) {
    const m = /^(\S+)\s+(.+)$/.exec(label || '');
    if (m && SYMBOL_ICON[m[1]]) return icon(SYMBOL_ICON[m[1]]) + esc(m[2]);
    return esc(label);
  }

  // ── 서버 호출 ──
  async function api(path, body) {
    const opt = body === undefined ? { cache: 'no-store' }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    let res;
    try { res = await fetch(path, opt); } catch (e) { throw new Error('관제 서버에 연결할 수 없습니다'); }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || ('요청 실패 (' + res.status + ')'));
    return data || {};
  }

  /* 실시간 상태 수신. 끊기면 자동으로 다시 연결 */
  function stream(h) {
    let es = null, timer = null, last = Date.now();
    function open() {
      clearTimeout(timer);
      if (es) { try { es.close(); } catch (e) { /* 무시 */ } }
      es = new EventSource('/api/stream');
      es.addEventListener('state', e => { last = Date.now(); if (h.state) h.state(JSON.parse(e.data)); });
      es.addEventListener('pose', e => { last = Date.now(); if (h.pose) h.pose(JSON.parse(e.data)); });
      es.onopen = () => { last = Date.now(); if (h.online) h.online(true); };
      es.onerror = () => {
        if (h.online) h.online(false);
        if (es.readyState === 2) timer = setTimeout(open, 3000);
      };
    }
    open();
    // 노트북 덮개를 닫았다 열었을 때처럼 연결이 조용히 죽은 경우 다시 연결
    setInterval(() => {
      if (es && es.readyState === 1 && Date.now() - last > 6000) { if (h.online) h.online(false); open(); }
    }, 2000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && es && es.readyState === 2) open();
    });
  }

  // ── 토스트 ──
  function toast(msg, kind) {
    let box = $('#toasts');
    if (!box) { box = document.createElement('div'); box.id = 'toasts'; box.className = 'toasts'; document.body.appendChild(box); }
    const t = document.createElement('div');
    t.className = 'toast ' + (kind || 'info');
    t.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    t.innerHTML = icon(kind === 'error' ? 'alert' : kind === 'ok' ? 'ok' : 'bell') + '<span>' + esc(msg) + '</span>';
    box.appendChild(t);
    while (box.children.length > 4) box.removeChild(box.firstChild);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, kind === 'error' ? 4800 : 2600);
  }

  // ── 확인 창 ──
  function confirmBox(o) {
    return new Promise(resolve => {
      const d = document.createElement('dialog');
      d.className = 'modal confirm';
      d.innerHTML = '<div class="m-h"><h2>' + esc(o.title || '확인') + '</h2></div>' +
        '<div class="m-b"><p>' + esc(o.message || '') + '</p></div>' +
        '<div class="m-f"><button class="btn" value="no">' + esc(o.cancel || '취소') + '</button>' +
        '<button class="btn ' + (o.danger ? 'danger' : 'primary') + '" value="yes">' + esc(o.ok || '확인') + '</button></div>';
      document.body.appendChild(d);
      let done = false;
      const fin = v => { if (done) return; done = true; try { d.close(); } catch (e) { /* 무시 */ } d.remove(); resolve(v); };
      d.addEventListener('click', e => {
        const b = e.target.closest('button');
        if (b) fin(b.value === 'yes'); else if (e.target === d) fin(false);
      });
      d.addEventListener('cancel', e => { e.preventDefault(); fin(false); });
      d.showModal();
      d.querySelector('button[value=yes]').focus();
    });
  }

  // ── 알림 소리 (브라우저 정책상 화면을 한 번 클릭해야 소리가 남) ──
  const Sound = (function () {
    let ctx = null, on = true, primed = false;
    try { on = localStorage.getItem('yc.sound') !== 'off'; } catch (e) { /* 무시 */ }
    function unlock() {
      try {
        if (!ctx) { const AC = window.AudioContext || window.webkitAudioContext; if (!AC) return; ctx = new AC(); }
        if (ctx.state === 'suspended') ctx.resume();
        if (!primed) {   // iOS Safari: 터치 중에 소리를 한 번 내야 이후에도 소리가 남 (무음 1샘플)
          const src = ctx.createBufferSource();
          src.buffer = ctx.createBuffer(1, 1, 22050);
          src.connect(ctx.destination);
          src.start(0);
          primed = true;
        }
      } catch (e) { /* 무시 */ }
    }
    ['pointerdown', 'pointerup', 'touchend', 'click', 'keydown'].forEach(ev => document.addEventListener(ev, unlock, true));
    function tone(f, t0, d, v) {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = 'sine'; o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(v, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + d);
      o.connect(g); g.connect(ctx.destination);
      o.start(t0); o.stop(t0 + d + 0.05);
    }
    function play(kind) {
      if (!on || !ctx || ctx.state !== 'running') return false;
      const t = ctx.currentTime + 0.03;
      if (kind === 'error') { [0, 0.22, 0.44, 0.66].forEach((dt, i) => tone(i % 2 ? 620 : 880, t + dt, 0.18, 0.22)); }
      else if (kind === 'ok') { tone(660, t, 0.12, 0.16); tone(990, t + 0.13, 0.28, 0.16); }
      else { tone(784, t, 0.16, 0.18); tone(1047, t + 0.18, 0.32, 0.18); }
      return true;
    }
    return {
      play: play,
      unlock: unlock,
      get on() { return on; },
      set on(v) { on = !!v; try { localStorage.setItem('yc.sound', on ? 'on' : 'off'); } catch (e) { /* 무시 */ } },
      get ready() { return !!ctx && ctx.state === 'running'; },
    };
  })();

  return {
    $, $$, esc, now, setServerTime, hm, hms, dur, durHTML, mmss, ago, until, etaText, ro,
    tickTimes, setHTML, icon, labelHTML, api, stream, toast, confirmBox, Sound,
  };
})();
