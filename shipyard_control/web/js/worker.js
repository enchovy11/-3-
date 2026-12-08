/* 작업자 화면 (휴대폰): 내 스테이션의 할 일, 적치/하역 완료 보고, 문제 보고, 비상정지 */
'use strict';
(function () {
  const Y = window.YC;
  const { $, $$, esc, icon, api, toast, Sound, hm, etaText, ro, setHTML } = Y;
  const STORE = 'yc.station';
  const ISSUES = [
    '자재가 아직 준비되지 않았습니다',
    '적치·하역할 공간이 부족합니다',
    '로봇이 정해진 자리에 서지 않았습니다',
    '자재 수량이 다르거나 파손되었습니다',
    '로봇 주변에 장애물이 있습니다',
  ];

  let S = null, P = null, sid = null, stById = {};
  let lastKey = null, lastModel = null, pending = null, doneTimer = null, online = false;

  const active = () => (S && S.active_id ? S.orders.find(o => o.id === S.active_id) || null : null);
  /* 진동: 안드로이드만 (아이폰은 지원 안 함). 화면을 한 번도 누르지 않았으면 브라우저가 막으므로 건너뜀 */
  const vibrate = p => {
    try {
      const ua = navigator.userActivation;
      if (navigator.vibrate && (!ua || ua.hasBeenActive)) navigator.vibrate(p);
    } catch (e) { /* 무시 */ }
  };
  /* 스테이션 이름이 종류와 같으면(예: 절단장) 종류는 따로 쓰지 않음 */
  const kindOf = st => { const k = (S && S.labels.kind[st.kind]) || ''; return k === st.name ? '' : k; };
  const upcoming = () => S.orders.filter(o => o.status === 'queued' && (o.src === sid || o.dst === sid))
    .sort((a, b) => a.queue_pos - b.queue_pos);

  // ── 관제 화면에 이 휴대폰이 열려 있음을 알림 (10초마다, 화면이 꺼지면 접속 해제) ──
  const CID = (() => {
    const mk = () => Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
    try { let v = sessionStorage.getItem('yc.cid'); if (!v) { v = mk(); sessionStorage.setItem('yc.cid', v); } return v; } catch (e) { return mk(); }
  })();
  function hello() {
    if (document.hidden) return;
    api('/api/hello', { id: CID, kind: 'worker', station: sid }).catch(() => { /* 연결 끊김은 화면 위 띠로 표시됨 */ });
  }
  function bye() {
    try { if (navigator.sendBeacon) navigator.sendBeacon('/api/bye', JSON.stringify({ id: CID })); } catch (e) { /* 무시 */ }
  }
  setInterval(hello, 10000);
  document.addEventListener('visibilitychange', () => { if (document.hidden) bye(); else hello(); });
  window.addEventListener('pagehide', bye);

  // ── 스테이션 선택 (주소 ?station=번호, 없으면 이 휴대폰에 기억된 값) ──
  function readStation() {
    const q = new URLSearchParams(location.search).get('station');
    if (q) return +q || null;
    try { return +localStorage.getItem(STORE) || null; } catch (e) { return null; }
  }
  function setStation(id) {
    sid = id || null;
    try { if (sid) localStorage.setItem(STORE, String(sid)); else localStorage.removeItem(STORE); } catch (e) { /* 무시 */ }
    history.replaceState(null, '', sid ? '/worker?station=' + sid : '/worker');
    hello();
    lastKey = null;
    closeSheets();
    render();
    window.scrollTo(0, 0);
  }

  // ── 이 스테이션에서 지금 해야 할 일 ──
  function model() {
    const r = S.robot, act = active();
    const mine = act && (act.src === sid || act.dst === sid) ? act : null;
    const role = mine ? (mine.src === sid ? 'pick' : 'drop') : null;
    const legHere = !!(S.leg && S.leg.station_id === sid);
    const movingForMe = !!S.leg && (legHere || (mine && S.leg.order_id === mine.id));
    const m = {
      tone: 'good', ic: 'check', title: '', detail: '', eta: false, order: mine, role: role,
      action: role ? (role === 'pick' ? 'loaded' : 'unloaded') : null, enabled: false,
      hint: '로봇이 도착하면 누를 수 있습니다', key: 'idle',
    };
    const set = o => Object.assign(m, o);

    if (movingForMe && !r.connected) return set({ tone: 'crit', ic: 'wifiOff', title: '로봇 연결이 끊겼습니다', detail: '관리자가 확인하고 있습니다. 잠시 기다려 주세요', hint: '로봇이 다시 움직이면 진행됩니다', key: 'conn' });
    if (movingForMe && r.stopped) return set({ tone: 'crit', ic: 'octagon', title: '로봇이 비상정지했습니다', detail: '로봇에 다가가지 마세요. 관리자가 안전을 확인한 뒤 다시 움직입니다', hint: '로봇이 다시 움직이면 진행됩니다', key: 'stop' });
    if (movingForMe && r.nav_error) return set({ tone: 'crit', ic: 'alert', title: '로봇 주행에 문제가 생겼습니다', detail: '관리자가 확인하고 있습니다. 로봇에 다가가지 마세요', hint: '로봇이 다시 움직이면 진행됩니다', key: 'nav' });

    if (mine && role === 'pick') {
      switch (mine.status) {
        case 'to_pickup': return set({ tone: 'pick', ic: 'truck', title: '로봇이 자재를 가지러 오고 있습니다', detail: '실을 자재를 준비해 주세요', eta: legHere, key: 'coming:' + mine.id });
        case 'loading': return set({ tone: 'pick', ic: 'loadIn', title: '로봇 도착 — 자재를 실어 주세요', detail: '적치가 끝나면 아래 [적치 완료]를 누르세요', enabled: true, hint: '누르면 관리자에게 바로 알려집니다', key: 'act:' + mine.id + ':load' });
        case 'wait_depart': return set({ tone: 'warn', ic: 'pause', title: '적치 완료 — 출발 승인 대기 중', detail: '곧 출발합니다. 로봇에서 한 걸음 떨어져 주세요', action: null, key: 'wait:' + mine.id });
        case 'to_dropoff': return set({ tone: 'good', ic: 'check', title: '로봇이 출발했습니다', detail: ro(mine.dst_name) + ' 운송 중입니다 · 이 스테이션 작업은 끝났습니다', action: null, key: 'gone:' + mine.id });
        default: return set({ tone: 'good', ic: 'check', title: '운송이 거의 끝났습니다', detail: mine.dst_name + '에서 하역 중입니다 · 이 스테이션 작업은 끝났습니다', action: null, key: 'gone:' + mine.id });
      }
    }
    if (mine && role === 'drop') {
      switch (mine.status) {
        case 'to_pickup': return set({ tone: 'neutral', ic: 'clock', title: '곧 자재가 옵니다', detail: '로봇이 ' + ro(mine.src_name) + ' 자재를 가지러 가는 중입니다', key: 'soon:' + mine.id });
        case 'loading': return set({ tone: 'neutral', ic: 'clock', title: '곧 자재가 옵니다', detail: mine.src_name + '에서 자재를 싣는 중입니다', key: 'soon:' + mine.id });
        case 'wait_depart': return set({ tone: 'neutral', ic: 'clock', title: '곧 자재가 옵니다', detail: mine.src_name + '에서 출발 승인을 기다리는 중입니다', key: 'soon:' + mine.id });
        case 'to_dropoff': return set({ tone: 'drop', ic: 'truck', title: '로봇이 자재를 싣고 오고 있습니다', detail: '하역할 자리를 비워 주세요', eta: legHere, key: 'coming:' + mine.id });
        default: return set({ tone: 'drop', ic: 'loadOut', title: '로봇 도착 — 자재를 내려 주세요', detail: '하역이 끝나면 아래 [하역 완료]를 누르세요', enabled: true, hint: '누르면 관리자에게 바로 알려집니다', key: 'act:' + mine.id + ':unload' });
      }
    }
    if (legHere) {
      return set({ tone: 'neutral', ic: S.leg.kind === 'home' ? 'home' : 'truck', title: '로봇이 이쪽으로 오고 있습니다',
        detail: S.leg.kind === 'home' ? '대기 장소로 돌아오는 중입니다' : '관리자의 이동 지시입니다 · 작업은 없습니다', eta: true, key: 'move' });
    }
    const next = upcoming()[0];
    return set({
      tone: 'good', ic: 'check', title: '지금은 할 일이 없습니다', key: 'idle',
      detail: next ? '다음 작업: ' + next.material + ' ' + (next.src === sid ? '적치' : '하역') + (next.est_start ? ' · 예상 ' + hm(next.est_start) + ' 시작' : '')
        : '새 작업이 생기면 소리와 진동으로 알려 드립니다',
    });
  }

  // ── 그리기 ──
  function show(id) {
    $('#vChoose').classList.toggle('hidden', id !== 'choose');
    $('#vStation').classList.toggle('hidden', id !== 'station');
  }

  function render() {
    if (!sid) return renderChoose();
    if (!S) { show('station'); return; }
    const st = stById[sid];
    if (!st) return renderChoose('번호 ' + sid + ' 스테이션이 없습니다. 다시 골라 주세요.');
    show('station');
    $('#wName').textContent = st.name;
    $('#wKind').textContent = kindOf(st);
    document.title = st.name + ' · 작업자 화면';
    const m = model();
    lastModel = m;
    $('#wHero').className = 'w-hero tone-' + m.tone;
    setHTML($('#wHeroIc'), icon(m.ic));
    $('#wHeroT').textContent = m.title;
    $('#wHeroD').textContent = m.detail;
    $('#wEta').classList.toggle('hidden', !m.eta);
    renderTask(m);
    renderMain(m);
    renderNext();
    $('#wFoot').textContent = '로봇 상태: ' + S.banner.title + ' · ' + (S.mode === 'real' ? 'LIMO ' + S.robot_host : '가상 로봇');
    renderLive();
    notify(m);
    // 확인 창을 띄운 사이에 상태가 바뀌어 더 이상 보고할 수 없으면 닫음
    if (pending && !(m.enabled && m.order && m.order.id === pending.order.id && m.action === pending.kind)) {
      if (!$('#shConfirm').classList.contains('hidden')) { closeSheets(); toast('상황이 바뀌어 확인 창을 닫았습니다'); }
      pending = null;
    }
  }

  function renderTask(m) {
    const o = m.order, el = $('#wTask');
    if (!o) { el.classList.add('hidden'); return; }
    el.classList.remove('hidden');
    const here = '<em>여기</em>';
    setHTML(el,
      '<div class="w-task-k">' + (m.role === 'pick' ? '이 스테이션에서 실을 자재' : '이 스테이션으로 오는 자재') + '</div>' +
      '<div class="w-mat">' + esc(o.material) + (o.qty ? '<small>' + esc(o.qty) + '</small>' : '') + '</div>' +
      '<div class="w-route"><span><i class="dot pick"></i>' + esc(o.src_name) + (m.role === 'pick' ? here : '') + '</span>' + icon('arrow') +
      '<span><i class="dot drop"></i>' + esc(o.dst_name) + (m.role === 'drop' ? here : '') + '</span></div>' +
      '<div class="w-meta"><span class="code">' + esc(o.code) + '</span>' +
      (o.priority === 1 ? '<span class="chip t-serious">' + icon('up') + '긴급</span>' : '') +
      (o.due_ts ? '<span>마감 ' + hm(o.due_ts) + '</span>' : '') + '</div>' +
      (o.note ? '<div class="w-note">' + icon('list') + '<span>' + esc(o.note) + '</span></div>' : ''));
  }

  function renderMain(m) {
    const b = $('#wMain'), h = $('#wMainHint');
    if (!m.action) { b.classList.add('hidden'); h.classList.add('hidden'); return; }
    const pick = m.action === 'loaded';
    b.className = 'w-main ' + (pick ? 'pick' : 'drop');
    setHTML(b, icon(pick ? 'loadIn' : 'loadOut') + '<span>' + (pick ? '적치 완료' : '하역 완료') + '</span>');
    b.disabled = !m.enabled;
    h.className = 'w-main-hint';
    h.textContent = m.hint;
  }

  function renderNext() {
    const list = upcoming().slice(0, 5), el = $('#wNext');
    if (!list.length) { el.classList.add('hidden'); return; }
    el.classList.remove('hidden');
    setHTML(el, '<h3>이 스테이션 예정 작업 ' + list.length + '건</h3>' + list.map(o => {
      const pick = o.src === sid;
      return '<div class="w-nrow"><span class="chip t-' + (pick ? 'pick' : 'drop') + '">' + icon(pick ? 'loadIn' : 'loadOut') + (pick ? '적치' : '하역') + '</span>' +
        '<div class="w-nmain"><b>' + esc(o.material) + (o.qty ? ' <small>' + esc(o.qty) + '</small>' : '') + '</b>' +
        '<span>' + (pick ? '→ ' + esc(o.dst_name) : esc(o.src_name) + '에서 옴') + (o.est_start ? ' · 예상 ' + hm(o.est_start) + ' 시작' : '') + '</span></div>' +
        (o.priority === 1 ? '<span class="chip t-serious">' + icon('up') + '긴급</span>' : '') + '</div>';
    }).join(''));
  }

  /* 0.2초마다: 로봇이 이 스테이션까지 남은 거리 */
  function renderLive() {
    const m = lastModel;
    if (!S || !sid || !m || !m.eta) return;
    const p = P || {};
    const t = p.remaining !== null && p.remaining !== undefined
      ? '남은 거리 ' + p.remaining.toFixed(1) + ' m · ' + etaText(p.eta) : '경로를 계산하는 중…';
    const el = $('#wEtaT');
    if (el.textContent !== t) el.textContent = t;
    $('#wEtaBar').style.width = (Math.max(0, Math.min(1, p.progress || 0)) * 100).toFixed(1) + '%';
  }

  function renderChoose(msg) {
    show('choose');
    document.title = '작업자 화면 · 조선소 자재 운송';
    $('#chLead').textContent = msg || '고른 스테이션은 이 휴대폰에 기억됩니다.';
    if (!S) { setHTML($('#chList'), '<div class="empty">스테이션 목록을 불러오는 중…</div>'); return; }
    const sts = S.stations.filter(s => s.kind !== 'home');
    setHTML($('#chList'), sts.length ? sts.map(s => {
      const b = badge(s.id);
      const k = kindOf(s);
      return '<button class="w-stbtn" data-act="pick" data-sid="' + s.id + '"><span class="w-stbtn-m"><span class="nm">' + esc(s.name) +
        '</span>' + (k ? '<span class="kd">' + esc(k) + '</span>' : '') + '</span>' +
        (b ? '<span class="chip t-' + b[0] + '">' + icon(b[1]) + esc(b[2]) + '</span>' : '') + icon('arrow') + '</button>';
    }).join('') : '<div class="empty">등록된 스테이션이 없습니다. 관리자 화면에서 스테이션을 추가하세요.</div>');
    $('#chFoot').textContent = '로봇 상태: ' + S.banner.title;
  }
  function badge(id) {
    const act = active();
    if (act && act.src === id && act.status === 'loading') return ['pick', 'loadIn', '적치할 차례'];
    if (act && act.src === id && act.status === 'to_pickup') return ['pick', 'truck', '로봇 오는 중'];
    if (act && act.dst === id && act.status === 'unloading') return ['drop', 'loadOut', '하역할 차례'];
    if (act && act.dst === id && act.status === 'to_dropoff') return ['drop', 'truck', '로봇 오는 중'];
    const n = S.orders.filter(o => o.status === 'queued' && (o.src === id || o.dst === id)).length;
    return n ? ['muted', 'clock', '예정 ' + n + '건'] : null;
  }

  /* 내 차례가 되면 소리 + 진동 */
  function notify(m) {
    if (lastKey === null) { lastKey = m.key; return; }
    if (m.key === lastKey) return;
    lastKey = m.key;
    if (m.key.indexOf('act:') === 0) { Sound.play('warn'); vibrate([250, 120, 250, 120, 250]); }
    else if (m.key.indexOf('coming:') === 0) { Sound.play('ok'); vibrate(160); }
    else if (m.key === 'stop' || m.key === 'nav' || m.key === 'conn') { Sound.play('error'); vibrate([400, 150, 400]); }
  }

  function updateSoundBtn() {
    const b = $('#wSound');
    b.classList.toggle('hidden', !sid || !Sound.on || Sound.ready);
  }

  // ── 시트 / 완료 화면 ──
  function openSheet(sel) { closeSheets(); $(sel).classList.remove('hidden'); }
  function closeSheets() { $$('.sheet').forEach(s => s.classList.add('hidden')); }
  function showDone(kind) {
    const pick = kind === 'loaded';
    setHTML($('#wDoneIc'), icon('ok'));
    $('#wDoneT').textContent = pick ? '적치 완료를 보고했습니다' : '하역 완료를 보고했습니다';
    $('#wDoneD').textContent = pick
      ? (S && S.auto_mode ? '로봇이 곧 출발합니다. 로봇에서 떨어져 주세요' : '관리자가 승인하면 로봇이 출발합니다. 로봇에서 떨어져 주세요')
      : '수고하셨습니다. 운송이 완료되었습니다';
    const el = $('#wDone');
    el.classList.remove('hidden');
    clearTimeout(doneTimer);
    doneTimer = setTimeout(() => el.classList.add('hidden'), 2800);
  }

  const ACT = {
    pick: b => setStation(+b.dataset.sid),
    choose: () => setStation(null),
    unlockSound() { Sound.unlock(); setTimeout(() => { Sound.play('ok'); updateSoundBtn(); }, 120); },
    main() {
      const m = lastModel;
      if (!m || !m.enabled || !m.order) return;
      const o = m.order, pick = m.action === 'loaded';
      pending = { kind: m.action, order: o };
      $('#cfT').textContent = pick ? '적치를 마쳤나요?' : '하역을 마쳤나요?';
      $('#cfD').textContent = '[' + o.code + '] ' + o.material + (o.qty ? ' ' + o.qty : '') +
        (pick ? ' · ' + ro(o.dst_name) + ' 운송' : ' · ' + o.src_name + '에서 옴');
      const y = $('#cfYes');
      y.className = 'w-main ' + (pick ? 'pick' : 'drop');
      y.innerHTML = icon('ok') + '<span>예, ' + (pick ? '적치' : '하역') + ' 완료</span>';
      openSheet('#shConfirm');
    },
    async confirmYes(b) {
      const p = pending;
      if (!p) return;
      b.disabled = true;
      try {
        await api('/api/worker/' + sid + '/' + p.kind, { order_id: p.order.id });
        pending = null;
        closeSheets();
        Sound.play('ok');
        vibrate(90);
        showDone(p.kind);
      } catch (err) {
        closeSheets();
        pending = null;
        toast(err.message, 'error');
      } finally {
        b.disabled = false;
      }
    },
    issue() {
      setHTML($('#issueOpts'), ISSUES.map((t, i) => '<button class="opt" data-act="issuePick" data-i="' + i + '">' + esc(t) + '</button>').join(''));
      $('#issueText').value = '';
      openSheet('#shIssue');
    },
    issuePick: b => sendIssue(ISSUES[+b.dataset.i]),
    issueSend() {
      const t = $('#issueText').value.trim();
      if (!t) { toast('보낼 내용을 입력하세요', 'error'); $('#issueText').focus(); return; }
      sendIssue(t);
    },
    closeSheet: () => { closeSheets(); pending = null; },
    async estop(b) {
      b.disabled = true;
      vibrate(200);
      try {
        await api('/api/worker/' + sid + '/estop', {});
        toast('비상정지를 보냈습니다 — 관리자가 확인한 뒤 재개합니다', 'ok');
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        b.disabled = false;
      }
    },
  };
  async function sendIssue(msg) {
    closeSheets();
    try { await api('/api/worker/' + sid + '/issue', { message: msg }); toast('관리자에게 알렸습니다', 'ok'); }
    catch (err) { toast(err.message, 'error'); }
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (b && !b.disabled && ACT[b.dataset.act]) { ACT[b.dataset.act](b, e); return; }
    if (e.target.classList.contains('sheet')) { closeSheets(); pending = null; }
    if (e.target.closest('#wDone')) $('#wDone').classList.add('hidden');
  });
  $('#issueText').addEventListener('keydown', e => { if (e.key === 'Enter') ACT.issueSend(); });

  // ── 시작 ──
  $('#chLogo').innerHTML = icon('user');
  $('#wEstop').innerHTML = icon('octagon') + '<span>비상정지</span>';
  $('#wIssue').innerHTML = icon('alert') + '<span>문제 있음 · 관리자에게 알리기</span>';
  $('#wSound').innerHTML = icon('vol') + '<span>여기를 눌러 알림 소리 켜기</span>';
  $('#offline').innerHTML = icon('wifiOff') + '관제 서버와 연결이 끊겼습니다 — 다시 연결하는 중…';
  $('#wHeroIc').innerHTML = icon('clock');
  setInterval(updateSoundBtn, 1000);

  sid = readStation();
  if (sid) history.replaceState(null, '', '/worker?station=' + sid);
  hello();
  render();
  updateSoundBtn();

  Y.stream({
    state(s) {
      S = s;
      Y.setServerTime(s.ts);
      stById = {};
      s.stations.forEach(x => { stById[x.id] = x; });
      render();
    },
    pose(p) { P = p; renderLive(); },
    online(on) {
      if (on && !online) hello();
      online = on;
      $('#offline').classList.toggle('hidden', on);
      document.body.classList.toggle('is-offline', !on);
      const c = $('#wConn');
      c.className = 'w-conn ' + (on ? 'on' : 'off');
      c.innerHTML = '<i class="dot"></i>' + (on ? '연결됨' : '끊김');
    },
  });

  window.__ycw = { get S() { return S; }, get model() { return lastModel; }, get sid() { return sid; } };   // 점검용
})();
