/* 관리자 대시보드: 현재 상황 · 지도 · 알림 · 오더 · 기록 · KPI · 로봇 제어 */
'use strict';
(function () {
  const Y = window.YC;
  const { $, $$, esc, icon, labelHTML, api, toast, confirmBox, Sound, hm, hms, dur, durHTML, etaText, ro, setHTML } = Y;

  // ── 고정 값 ──
  const STEPS = [
    { label: '출발지 이동', tone: 'pick', ic: 'truck' },
    { label: '적치', tone: 'pick', ic: 'loadIn' },
    { label: '출발 승인', tone: 'warn', ic: 'pause' },
    { label: '운송', tone: 'drop', ic: 'truck' },
    { label: '하역', tone: 'drop', ic: 'loadOut' },
    { label: '완료', tone: 'good', ic: 'ok' },
  ];
  const STEP_INDEX = { to_pickup: 0, loading: 1, wait_depart: 2, to_dropoff: 3, unloading: 4, done: 5 };
  const STATUS_TONE = { queued: 'muted', to_pickup: 'pick', loading: 'pick', wait_depart: 'warn', to_dropoff: 'drop', unloading: 'drop', done: 'good', cancelled: 'muted' };
  const STATUS_ICON = { queued: 'clock', to_pickup: 'truck', loading: 'loadIn', wait_depart: 'pause', to_dropoff: 'truck', unloading: 'loadOut', done: 'ok', cancelled: 'x' };
  const ACTOR_ICON = { admin: 'monitor', worker: 'user', robot: 'robot', system: 'server' };
  const CRIT_EVENTS = { nav_fail: 1, issue: 1, estop: 1, disconnect: 1, auto_fail: 1 };
  const GOOD_EVENTS = { done: 1, connect: 1 };
  const SPEEDS = [0.5, 1, 2, 4];
  const COL = { pick: '#e76624', drop: '#338ced', ink: '#efefef', ink2: '#9c9c9c', crit: '#dc3c3d', bg: '#0e131a', line: '#34435a' };
  const FONT = getComputedStyle(document.body).fontFamily;
  const DEMO_MAP = 'demo_shipyard';

  let S = null;          // 마지막 전체 상태
  let P = null;          // 마지막 위치/남은 거리
  let stById = {};
  let tab = 'live';
  let lastAlertId = null;
  let renderPending = false;
  let soundHintShown = false;

  // ── 도우미 ──
  const active = () => (S && S.active_id ? S.orders.find(o => o.id === S.active_id) || null : null);
  const queue = () => S.orders.filter(o => o.status === 'queued').sort((a, b) => a.queue_pos - b.queue_pos);
  const connected = () => !!(S && S.robot.connected);
  const deg = r => ((((r || 0) * 180) / Math.PI) % 360 + 360) % 360;
  const etaShort = sec => (sec === null || sec === undefined ? '' : sec < 3 ? '곧 도착' : sec < 60 ? Math.round(sec) + '초' : Math.floor(sec / 60) + '분 ' + Math.round(sec % 60) + '초');
  const mapLabel = m => (m ? (m.name === DEMO_MAP ? '가상 조선소 맵' : m.name) : '맵 없음');

  function btn(label, ic, o) {
    o = o || {};
    let a = '';
    if (o.api) a += ' data-api="' + esc(o.api) + '"';
    if (o.act) a += ' data-act="' + esc(o.act) + '"';
    if (o.body) a += ' data-body="' + esc(JSON.stringify(o.body)) + '"';
    if (o.confirm) a += ' data-confirm="' + esc(o.confirm) + '"';
    if (o.danger) a += ' data-danger="1"';
    if (o.ok) a += ' data-ok="' + esc(o.ok) + '"';
    if (o.sid !== undefined) a += ' data-sid="' + o.sid + '"';
    if (o.title) a += ' title="' + esc(o.title) + '"';
    if (o.disabled) a += ' disabled';
    return '<button class="btn ' + (o.cls || '') + '"' + a + '>' + (ic ? icon(ic) : '') + esc(label) + '</button>';
  }
  const routeHTML = o => '<span class="route"><i class="dot pick"></i>' + esc(o.src_name) + icon('arrow') +
    '<i class="dot drop"></i>' + esc(o.dst_name) + '</span>';
  const statusChip = o => '<span class="chip t-' + STATUS_TONE[o.status] + '">' + icon(STATUS_ICON[o.status]) + esc(o.status_label) + '</span>';
  const lateChip = () => '<span class="chip t-warn">' + icon('clock') + '지연 예상</span>';
  function prioChip(o) {
    if (o.priority === 1) return '<span class="chip t-serious">' + icon('up') + '긴급</span>';
    if (o.priority === 3) return '<span class="chip t-muted">낮음</span>';
    return '';
  }
  function roundRect(c, x, y, w, h, r) {
    c.moveTo(x + r, y); c.lineTo(x + w - r, y); c.quadraticCurveTo(x + w, y, x + w, y + r);
    c.lineTo(x + w, y + h - r); c.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    c.lineTo(x + r, y + h); c.quadraticCurveTo(x, y + h, x, y + h - r);
    c.lineTo(x, y + r); c.quadraticCurveTo(x, y, x + r, y); c.closePath();
  }
  /* 로봇 위치부터 목표까지 남은 경로 */
  function remainingPath(path, pose) {
    if (!pose) return path;
    let best = 0, bd = Infinity;
    for (let i = 0; i < path.length - 1; i++) {
      const a = path[i], b = path[i + 1], dx = b[0] - a[0], dy = b[1] - a[1], L2 = dx * dx + dy * dy;
      const k = L2 ? Math.max(0, Math.min(1, ((pose.x - a[0]) * dx + (pose.y - a[1]) * dy) / L2)) : 0;
      const px = a[0] + dx * k, py = a[1] + dy * k, d = (pose.x - px) * (pose.x - px) + (pose.y - py) * (pose.y - py);
      if (d < bd) { bd = d; best = i; }
    }
    return [[pose.x, pose.y]].concat(path.slice(best + 1));
  }

  // ═════════════════════════ 지도 ═════════════════════════
  class MapView {
    constructor(wrap) {
      this.wrap = wrap;
      this.cv = $('#mapCanvas');
      this.ctx = this.cv.getContext('2d');
      this.W = 1; this.H = 1; this.dpr = 1;
      this.v = { s: 40, cx: 0, cy: 0 };      // 화면 배율(px/m), 화면 중심(월드 좌표)
      this.meta = null; this.mapKey = null; this.img = null; this.userMoved = false;
      this.anim = null; this.pick = null; this.drag = null; this.pinch = null; this.ptrs = new Map();
      this.marks = []; this.robotMark = null; this.hoverId = null;
      this.dirty = true; this.lastDraw = 0;
      this.onPick = null; this.onStationClick = null;
      new ResizeObserver(() => this.resize()).observe(wrap);
      this.bind();
      const loop = t => { this.frame(t); requestAnimationFrame(loop); };
      requestAnimationFrame(loop);
    }

    // ── 상태 반영 ──
    setState(s) {
      const m = s.map;
      if (m) {
        const key = m.name + ':' + m.version;
        if (key !== this.mapKey) {
          const renamed = !this.meta || this.meta.name !== m.name;
          this.mapKey = key; this.meta = m;
          if (renamed) this.userMoved = false;
          const img = new Image();
          img.onload = () => { if (this.mapKey === key) { this.img = img; if (!this.userMoved) this.fit(); this.dirty = true; } };
          img.src = '/api/map.png?v=' + encodeURIComponent(key);
          if (!this.userMoved) this.fit();
        }
        // 스테이션 위치가 바뀌면(실제 맵에 새로 지정 등) 작업 구역 다시 맞춤 — 직접 옮겨 본 뒤에는 그대로 둠
        const sig = s.stations.map(st => st.id + ':' + st.x.toFixed(1) + ',' + st.y.toFixed(1)).join('|');
        if (this.stSig !== undefined && sig !== this.stSig && !this.userMoved) this.fit(this.fitMode === 'map' ? undefined : this.fitMode);
        this.stSig = sig;
      }
      if (!this.anim && s.robot.pose) this.setPose(s.robot.pose);
      if (!s.robot.pose) this.anim = null;
      this.dirty = true;
    }
    setPose(p) {
      const t = performance.now();
      if (!p) { this.anim = null; this.dirty = true; return; }
      const cur = this.pose(t);
      const jump = !cur || Math.hypot(p.x - cur.x, p.y - cur.y) > 1.0;
      this.anim = { from: jump ? p : cur, to: p, t0: t, dur: 220 };
      this.dirty = true;
    }
    pose(t) {
      const a = this.anim;
      if (!a) return null;
      const k = Math.min(1, (t - a.t0) / a.dur);
      let dy = (a.to.yaw || 0) - (a.from.yaw || 0);
      while (dy > Math.PI) dy -= 2 * Math.PI;
      while (dy < -Math.PI) dy += 2 * Math.PI;
      return { x: a.from.x + (a.to.x - a.from.x) * k, y: a.from.y + (a.to.y - a.from.y) * k, yaw: (a.from.yaw || 0) + dy * k };
    }

    // ── 좌표 ──
    resize() {
      const r = this.wrap.getBoundingClientRect();
      this.W = Math.max(1, r.width); this.H = Math.max(1, r.height);
      this.dpr = window.devicePixelRatio || 1;
      this.cv.width = Math.round(this.W * this.dpr); this.cv.height = Math.round(this.H * this.dpr);
      this.cv.style.width = this.W + 'px'; this.cv.style.height = this.H + 'px';
      if (!this.userMoved) this.fit(this.fitMode);
      this.dirty = true;
    }
    w2s(x, y) { return [this.W / 2 + (x - this.v.cx) * this.v.s, this.H / 2 - (y - this.v.cy) * this.v.s]; }
    s2w(px, py) { return [this.v.cx + (px - this.W / 2) / this.v.s, this.v.cy - (py - this.H / 2) / this.v.s]; }
    bounds() {
      const m = this.meta;
      if (!m) return null;
      const c = m.crop, r = m.resolution;
      const xL = m.origin[0] + c[0] * r, yT = m.origin[1] + (m.height - c[1]) * r;
      return { xL: xL, xR: xL + c[2] * r, yT: yT, yB: yT - c[3] * r };
    }
    /* 작업 구역: 스테이션과 로봇(이동 목표 포함)을 감싸는 범위. 여유 1.5 m, 최소 6 m */
    workBounds() {
      const pts = (S ? S.stations : []).map(s => [s.x, s.y]);
      if (pts.length < 2) return null;
      const p = S.robot && S.robot.pose;
      if (p) pts.push([p.x, p.y]);
      if (S.leg && S.leg.point) pts.push([S.leg.point.x, S.leg.point.y]);
      const xs = pts.map(q => q[0]), ys = pts.map(q => q[1]);
      let xL = Math.min.apply(null, xs) - 1.5, xR = Math.max.apply(null, xs) + 1.5;
      let yB = Math.min.apply(null, ys) - 1.5, yT = Math.max.apply(null, ys) + 1.5;
      const cx = (xL + xR) / 2, cy = (yB + yT) / 2, w = Math.max(6, xR - xL), h = Math.max(6, yT - yB);
      return { xL: cx - w / 2, xR: cx + w / 2, yB: cy - h / 2, yT: cy + h / 2 };
    }
    /* 지도 맞춤. mode: 'work'(작업 구역) | 'map'(전체 맵) | 없으면 자동 — 큰 맵의 일부만 쓰면 작업 구역 */
    fit(mode) {
      const mb = this.bounds();
      if (!mb) return;
      const wb = this.workBounds();
      const area = q => (q.xR - q.xL) * (q.yT - q.yB);
      let work = !!wb && area(wb) < 0.35 * area(mb);
      if (mode === 'map') work = false;
      else if (mode === 'work' && wb) work = true;
      this.fitMode = work ? 'work' : 'map';
      this.canToggleFit = !!wb && area(wb) < 0.35 * area(mb);
      const btn = $('#fitBtn');
      if (btn) btn.title = !this.canToggleFit ? '지도 맞춤' : work ? '작업 구역에 맞춤 — 한 번 더 누르면 전체 맵' : '전체 맵 — 한 번 더 누르면 작업 구역';
      const b = work ? wb : mb;
      let xL = b.xL, xR = b.xR, yB = b.yB, yT = b.yT;
      if (!work) {
        (S ? S.stations : []).forEach(s => {
          xL = Math.min(xL, s.x - 0.4); xR = Math.max(xR, s.x + 0.4); yB = Math.min(yB, s.y - 0.4); yT = Math.max(yT, s.y + 0.4);
        });
      }
      const ov = this.wrap.querySelector('.mapBottom');
      const padX = 28, padT = 34, padB = (ov ? ov.offsetHeight : 34) + 22;   // 아래쪽 범례·속도 상자에 가리지 않게
      const s = Math.min((this.W - 2 * padX) / Math.max(0.5, xR - xL), (this.H - padT - padB) / Math.max(0.5, yT - yB));
      this.v.s = Math.max(4, Math.min(400, s));
      this.v.cx = (xL + xR) / 2;
      this.v.cy = (yB + yT) / 2 - (padB - padT) / 2 / this.v.s;
      this.userMoved = false; this.dirty = true;
    }
    zoomAt(px, py, k) {
      const w = this.s2w(px, py);
      this.v.s = Math.max(4, Math.min(400, this.v.s * k));
      this.v.cx = w[0] - (px - this.W / 2) / this.v.s;
      this.v.cy = w[1] + (py - this.H / 2) / this.v.s;
      this.userMoved = true; this.dirty = true;
      hidePop();
    }

    // ── 그리기 ──
    frame(t) {
      const animating = this.anim && t - this.anim.t0 < this.anim.dur + 30;
      const live = S && ((S.leg && !S.robot.stopped && !S.robot.nav_error) || this.pick);
      if (!this.dirty && !animating && !(live && t - this.lastDraw > 40)) return;
      this.dirty = false; this.lastDraw = t;
      this.draw(t);
    }
    draw(t) {
      const c = this.ctx, s = this.v.s;
      c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      c.fillStyle = COL.bg; c.fillRect(0, 0, this.W, this.H);
      const b = this.bounds();
      if (!b || !S) return;
      if (this.img) {
        const p0 = this.w2s(b.xL, b.yT);
        c.imageSmoothingEnabled = s * this.meta.resolution < 2.5;
        c.drawImage(this.img, p0[0], p0[1], (b.xR - b.xL) * s, (b.yT - b.yB) * s);
      }
      this.drawGrid(c, b);
      const pose = this.pose(t);
      this.drawPath(c, t, pose);
      this.drawStations(c, t);
      this.drawPoint(c, t);
      this.drawRobot(c, t, pose);
      this.drawPick(c);
      this.drawScale(c);
    }
    drawGrid(c, b) {
      const s = this.v.s;
      if (s < 14) return;
      const step = s > 120 ? 0.5 : 1;
      const top = this.w2s(0, b.yT)[1], bot = this.w2s(0, b.yB)[1], left = this.w2s(b.xL, 0)[0], right = this.w2s(b.xR, 0)[0];
      c.beginPath();
      for (let x = Math.ceil(b.xL / step) * step; x <= b.xR; x += step) {
        const px = Math.round(this.w2s(x, 0)[0]) + 0.5; c.moveTo(px, top); c.lineTo(px, bot);
      }
      for (let y = Math.ceil(b.yB / step) * step; y <= b.yT; y += step) {
        const py = Math.round(this.w2s(0, y)[1]) + 0.5; c.moveTo(left, py); c.lineTo(right, py);
      }
      c.strokeStyle = 'rgba(255,255,255,0.045)'; c.lineWidth = 1; c.stroke();
    }
    drawPath(c, t, pose) {
      const leg = S.leg;
      if (!leg) return;
      if (!S.path || S.path.length < 2) return;   // 경로가 없으면 그리지 않음 (직선은 벽을 가로질러 오해를 줌)
      const pts = remainingPath(S.path, pose);
      if (pts.length < 2) return;
      const frozen = S.robot.stopped || !!S.robot.nav_error;
      const col = leg.kind === 'pickup' ? COL.pick : leg.kind === 'dropoff' ? COL.drop : COL.ink2;
      c.save();
      c.lineJoin = 'round'; c.lineCap = 'round';
      c.beginPath();
      pts.forEach((q, i) => { const p = this.w2s(q[0], q[1]); if (i) c.lineTo(p[0], p[1]); else c.moveTo(p[0], p[1]); });
      c.strokeStyle = 'rgba(14,19,26,0.85)'; c.lineWidth = 6; c.stroke();
      c.strokeStyle = col; c.lineWidth = 2.5; c.globalAlpha = frozen ? 0.45 : 1;
      c.setLineDash([7, 6]); c.lineDashOffset = frozen ? 0 : -((t / 45) % 13);
      c.stroke();
      c.restore();
    }
    drawStations(c, t) {
      const act = active(), role = {};
      if (act) { role[act.src] = 'pick'; role[act.dst] = 'drop'; }
      const target = S.leg && !S.robot.stopped ? S.leg.station_id : null;
      this.marks = [];
      S.stations.forEach(st => {
        const p = this.w2s(st.x, st.y), rl = role[st.id], col = rl ? COL[rl] : COL.ink2, r = rl ? 8 : 6;
        const hx = p[0] + Math.cos(st.yaw) * (r + 8), hy = p[1] - Math.sin(st.yaw) * (r + 8);
        c.lineCap = 'round';
        c.beginPath(); c.moveTo(p[0], p[1]); c.lineTo(hx, hy); c.strokeStyle = COL.bg; c.lineWidth = 5; c.stroke();
        c.beginPath(); c.moveTo(p[0], p[1]); c.lineTo(hx, hy); c.strokeStyle = col; c.lineWidth = 2; c.stroke();
        if (st.id === target) {
          const k = (t % 1600) / 1600;
          c.beginPath(); c.arc(p[0], p[1], r + 3 + k * 14, 0, Math.PI * 2);
          c.strokeStyle = col; c.globalAlpha = (1 - k) * 0.85; c.lineWidth = 2; c.stroke(); c.globalAlpha = 1;
        }
        c.beginPath();
        if (st.kind === 'home') roundRect(c, p[0] - r - 2, p[1] - r - 2, 2 * r + 4, 2 * r + 4, 4); else c.arc(p[0], p[1], r + 2, 0, Math.PI * 2);
        c.fillStyle = COL.bg; c.fill();
        c.beginPath();
        if (st.kind === 'home') roundRect(c, p[0] - r, p[1] - r, 2 * r, 2 * r, 3); else c.arc(p[0], p[1], r, 0, Math.PI * 2);
        c.fillStyle = col; c.fill();
        if (this.hoverId === st.id) {
          c.beginPath(); c.arc(p[0], p[1], r + 5, 0, Math.PI * 2); c.strokeStyle = COL.ink; c.lineWidth = 1.5; c.stroke();
        }
        this.marks.push({ id: st.id, x: p[0], y: p[1], r: r + 7 });
      });
      // 이름표: 역할이 있는 스테이션부터, 다른 이름표·마커·로봇과 겹치지 않는 자리에
      const placed = [];
      const dots = this.marks.map(m => ({ id: m.id, x: m.x, y: m.y, r: m.r - 2 }));
      const rp = this.pose(t);
      if (rp) { const q = this.w2s(rp.x, rp.y); dots.push({ id: -1, x: q[0], y: q[1], r: Math.max(0.42 * this.v.s, 20) * 0.5 }); }
      const hitsDot = (x, y, w, h, own) => dots.some(d => {
        if (d.id === own) return false;
        const cx = Math.max(x, Math.min(d.x, x + w)), cy = Math.max(y, Math.min(d.y, y + h));
        return (cx - d.x) * (cx - d.x) + (cy - d.y) * (cy - d.y) < d.r * d.r;
      });
      const order = S.stations.slice().sort((a, b) => (role[b.id] ? 1 : 0) - (role[a.id] ? 1 : 0));
      c.textBaseline = 'middle';
      order.forEach(st => {
        const p = this.w2s(st.x, st.y), rl = role[st.id], r = rl ? 8 : 6;
        const tag = rl === 'pick' ? '출발지' : rl === 'drop' ? '도착지' : '';
        c.font = '600 12px ' + FONT;
        const wName = c.measureText(st.name).width;
        let wTag = 0;
        if (tag) { c.font = '700 11px ' + FONT; wTag = c.measureText(tag).width + 18; }
        const w = Math.ceil(wName + wTag + 16), h = 22, off = r + 8;
        const cands = [
          [p[0] + off, p[1] - h / 2, 0], [p[0] - off - w, p[1] - h / 2, Math.PI],
          [p[0] - w / 2, p[1] - off - h, Math.PI / 2], [p[0] - w / 2, p[1] + off, -Math.PI / 2],
        ];
        let best = cands[0], bestScore = Infinity;
        cands.forEach((q, i) => {
          let score = i * 0.1;
          let da = Math.abs(((st.yaw - q[2]) % (2 * Math.PI) + 3 * Math.PI) % (2 * Math.PI) - Math.PI);
          if (da < Math.PI / 4) score += 2;          // 도착 방향 표시와 겹침
          if (placed.some(o => q[0] < o.x + o.w + 2 && q[0] + w + 2 > o.x && q[1] < o.y + o.h + 2 && q[1] + h + 2 > o.y)) score += 10;
          if (hitsDot(q[0], q[1], w, h, st.id)) score += 6;
          if (q[0] < 4 || q[1] < 4 || q[0] + w > this.W - 4 || q[1] + h > this.H - 4) score += 5;
          if (score < bestScore) { bestScore = score; best = q; }
        });
        const x0 = best[0], y0 = best[1];
        placed.push({ x: x0, y: y0, w: w, h: h });
        c.beginPath(); roundRect(c, x0 + 0.5, y0 + 0.5, w, h, 6);
        c.fillStyle = 'rgba(11,15,20,0.86)'; c.fill();
        c.strokeStyle = rl ? COL[rl] : COL.line; c.lineWidth = 1; c.stroke();
        let x = x0 + 8;
        if (tag) {
          c.beginPath(); c.arc(x + 3.5, y0 + h / 2 + 0.5, 3.5, 0, Math.PI * 2); c.fillStyle = COL[rl]; c.fill();
          x += 11;
          c.font = '700 11px ' + FONT; c.fillStyle = COL.ink2; c.fillText(tag, x, y0 + h / 2 + 1);
          x += wTag - 11;
        }
        c.font = '600 12px ' + FONT; c.fillStyle = COL.ink; c.fillText(st.name, x, y0 + h / 2 + 1);
        this.marks.push({ id: st.id, box: [x0, y0, w, h] });
      });
    }
    drawRobot(c, t, pose) {
      this.robotMark = null;
      if (!pose) return;
      const p = this.w2s(pose.x, pose.y), L = Math.max(0.42 * this.v.s, 20);
      const r = S.robot, moving = !!S.leg && !r.stopped && !r.nav_error;
      if (moving) {
        const k = (t % 1500) / 1500;
        c.beginPath(); c.arc(p[0], p[1], L * 0.55 + k * L * 0.9, 0, Math.PI * 2);
        c.strokeStyle = 'rgba(239,239,239,' + (0.35 * (1 - k)).toFixed(3) + ')'; c.lineWidth = 2; c.stroke();
      }
      if (r.connected && (r.stopped || r.nav_error)) {
        c.beginPath(); c.arc(p[0], p[1], L * 0.8, 0, Math.PI * 2);
        c.strokeStyle = COL.crit; c.lineWidth = 2.5; c.setLineDash([5, 4]); c.stroke(); c.setLineDash([]);
      }
      c.save();
      c.translate(p[0], p[1]); c.rotate(-(pose.yaw || 0));
      c.beginPath();
      c.moveTo(L * 0.55, 0); c.lineTo(-L * 0.45, L * 0.4); c.lineTo(-L * 0.2, 0); c.lineTo(-L * 0.45, -L * 0.4); c.closePath();
      c.lineJoin = 'round'; c.lineWidth = 4; c.strokeStyle = COL.bg; c.stroke();
      c.fillStyle = r.connected ? COL.ink : '#5b6a80'; c.fill();
      c.restore();
      this.robotMark = { x: p[0], y: p[1], r: L * 0.6 };
    }
    /* 지도에서 고른 지점으로 이동 중일 때 목표 표시 (마름모 + 바라볼 방향) */
    drawPoint(c, t) {
      const pt = S.leg && S.leg.point;
      if (!pt) return;
      const p = this.w2s(pt.x, pt.y), r = 7;
      c.save();
      c.lineCap = 'round';
      if (!S.robot.stopped) {
        const k = (t % 1600) / 1600;
        c.beginPath(); c.arc(p[0], p[1], r + 3 + k * 14, 0, Math.PI * 2);
        c.strokeStyle = COL.ink; c.globalAlpha = (1 - k) * 0.7; c.lineWidth = 2; c.stroke(); c.globalAlpha = 1;
      }
      c.beginPath(); c.moveTo(p[0], p[1]); c.lineTo(p[0] + Math.cos(pt.yaw) * (r + 9), p[1] - Math.sin(pt.yaw) * (r + 9));
      c.strokeStyle = COL.bg; c.lineWidth = 5; c.stroke(); c.strokeStyle = COL.ink; c.lineWidth = 2; c.stroke();
      c.beginPath(); c.moveTo(p[0], p[1] - r - 2); c.lineTo(p[0] + r + 2, p[1]); c.lineTo(p[0], p[1] + r + 2); c.lineTo(p[0] - r - 2, p[1]); c.closePath();
      c.fillStyle = COL.bg; c.fill();
      c.beginPath(); c.moveTo(p[0], p[1] - r); c.lineTo(p[0] + r, p[1]); c.lineTo(p[0], p[1] + r); c.lineTo(p[0] - r, p[1]); c.closePath();
      c.fillStyle = COL.ink; c.fill();
      c.restore();
    }
    drawPick(c) {
      const k = this.pick;
      if (!k || !k.start) return;
      const a = this.w2s(k.start[0], k.start[1]), b = this.w2s(k.cur[0], k.cur[1]);
      c.beginPath(); c.arc(a[0], a[1], 8, 0, Math.PI * 2);
      c.fillStyle = 'rgba(239,239,239,0.25)'; c.fill(); c.strokeStyle = COL.ink; c.lineWidth = 2; c.stroke();
      if (Math.hypot(b[0] - a[0], b[1] - a[1]) > 10) {
        const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
        c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(b[0], b[1]);
        c.moveTo(b[0] - 11 * Math.cos(ang - 0.45), b[1] - 11 * Math.sin(ang - 0.45)); c.lineTo(b[0], b[1]);
        c.lineTo(b[0] - 11 * Math.cos(ang + 0.45), b[1] - 11 * Math.sin(ang + 0.45));
        c.stroke();
      }
    }
    drawScale(c) {
      const s = this.v.s, opts = [0.25, 0.5, 1, 2, 5, 10, 20];
      let m = opts[opts.length - 1];
      for (let i = 0; i < opts.length; i++) { if (opts[i] * s >= 48) { m = opts[i]; break; } }
      const len = m * s, x = 14, y = 22;
      c.strokeStyle = COL.ink2; c.lineWidth = 1.5; c.lineCap = 'butt';
      c.beginPath(); c.moveTo(x, y - 5); c.lineTo(x, y); c.lineTo(x + len, y); c.lineTo(x + len, y - 5); c.stroke();
      c.fillStyle = COL.ink2; c.font = '600 11px ' + FONT; c.textBaseline = 'middle';
      c.fillText(m < 1 ? Math.round(m * 100) + ' cm' : m + ' m', x + len + 7, y - 2);
    }

    // ── 마우스 / 터치 ──
    bind() {
      const cv = this.cv;
      cv.addEventListener('wheel', e => {
        e.preventDefault();
        this.zoomAt(e.offsetX, e.offsetY, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016)));
      }, { passive: false });
      cv.addEventListener('pointerdown', e => this.down(e));
      cv.addEventListener('pointermove', e => this.move(e));
      cv.addEventListener('pointerup', e => this.up(e, false));
      cv.addEventListener('pointercancel', e => this.up(e, true));
      cv.addEventListener('pointerleave', () => { if (!this.drag) this.setHover(null); });
      cv.addEventListener('contextmenu', e => e.preventDefault());
    }
    down(e) {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      this.cv.setPointerCapture(e.pointerId);
      this.ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
      hidePop();
      this.setHover(null);
      if (this.ptrs.size === 2) {
        const v = Array.from(this.ptrs.values());
        this.pinch = { d: Math.hypot(v[0][0] - v[1][0], v[0][1] - v[1][1]), m: [(v[0][0] + v[1][0]) / 2, (v[0][1] + v[1][1]) / 2] };
        this.drag = null;
        if (this.pick) this.pick.start = null;
        return;
      }
      if (this.pick) {
        const w = this.s2w(e.offsetX, e.offsetY);
        this.pick.start = w; this.pick.cur = w; this.pick.sp = [e.offsetX, e.offsetY];
        this.dirty = true;
        return;
      }
      this.drag = { x: e.offsetX, y: e.offsetY, cx: this.v.cx, cy: this.v.cy, moved: false };
    }
    move(e) {
      if (this.ptrs.has(e.pointerId)) this.ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
      if (this.pinch && this.ptrs.size === 2) {
        const v = Array.from(this.ptrs.values());
        const d = Math.hypot(v[0][0] - v[1][0], v[0][1] - v[1][1]), m = [(v[0][0] + v[1][0]) / 2, (v[0][1] + v[1][1]) / 2];
        this.v.cx -= (m[0] - this.pinch.m[0]) / this.v.s;
        this.v.cy += (m[1] - this.pinch.m[1]) / this.v.s;
        this.zoomAt(m[0], m[1], this.pinch.d ? d / this.pinch.d : 1);
        this.pinch = { d: d, m: m };
        return;
      }
      if (this.pick && this.pick.start) { this.pick.cur = this.s2w(e.offsetX, e.offsetY); this.dirty = true; return; }
      if (this.drag) {
        const dx = e.offsetX - this.drag.x, dy = e.offsetY - this.drag.y;
        if (!this.drag.moved && Math.hypot(dx, dy) > 4) { this.drag.moved = true; this.cv.classList.add('dragging'); }
        if (this.drag.moved) {
          this.v.cx = this.drag.cx - dx / this.v.s; this.v.cy = this.drag.cy + dy / this.v.s;
          this.userMoved = true; this.dirty = true;
        }
        return;
      }
      if (e.pointerType === 'mouse') this.setHover(this.hit(e.offsetX, e.offsetY), e.offsetX, e.offsetY);
    }
    up(e, cancel) {
      this.ptrs.delete(e.pointerId);
      if (this.pinch) { if (this.ptrs.size < 2) this.pinch = null; this.drag = null; return; }
      const k = this.pick;
      if (k && k.start) {
        if (cancel) { k.start = null; this.dirty = true; return; }
        const moved = Math.hypot(e.offsetX - k.sp[0], e.offsetY - k.sp[1]) > 10;
        const yaw = moved ? Math.atan2(k.cur[1] - k.start[1], k.cur[0] - k.start[0]) : k.yaw0;
        const x = k.start[0], y = k.start[1];
        this.endPick();
        if (this.onPick) this.onPick(k, x, y, yaw);
        return;
      }
      const d = this.drag;
      this.drag = null;
      this.cv.classList.remove('dragging');
      if (d && !d.moved && !cancel) {
        const h = this.hit(e.offsetX, e.offsetY);
        if (h && h.type === 'station' && this.onStationClick) this.onStationClick(h.id, e.offsetX, e.offsetY);
      }
    }
    hit(px, py) {
      for (let i = this.marks.length - 1; i >= 0; i--) {
        const m = this.marks[i];
        if (m.box) {
          if (px >= m.box[0] && px <= m.box[0] + m.box[2] && py >= m.box[1] && py <= m.box[1] + m.box[3]) return { type: 'station', id: m.id };
        } else if (Math.hypot(px - m.x, py - m.y) <= m.r) return { type: 'station', id: m.id };
      }
      const r = this.robotMark;
      if (r && Math.hypot(px - r.x, py - r.y) <= r.r) return { type: 'robot' };
      return null;
    }
    setHover(h, px, py) {
      const id = h && h.type === 'station' ? h.id : null;
      if (id !== this.hoverId) { this.hoverId = id; this.dirty = true; }
      this.cv.classList.toggle('over', !!h && !this.pick);
      const tip = $('#mapTip');
      if (!h || this.pick || !S) { tip.classList.add('hidden'); return; }
      let html;
      if (h.type === 'station') {
        const st = stById[h.id];
        if (!st) { tip.classList.add('hidden'); return; }
        const act = active();
        const role = act && act.src === st.id ? '출발지 · [' + act.code + '] 적치' : act && act.dst === st.id ? '도착지 · [' + act.code + '] 하역' : '';
        html = '<b>' + esc(st.name) + '</b><div class="muted">' + esc(S.labels.kind[st.kind] || st.kind) +
          (st.id === S.home_id ? ' · 대기 장소' : '') + '</div>' + (role ? '<div>' + esc(role) + '</div>' : '') +
          '<div class="muted num">(' + st.x.toFixed(2) + ', ' + st.y.toFixed(2) + ') · ' + Math.round(deg(st.yaw)) + '°</div>' +
          '<div class="muted">클릭: 이동 · 위치 지정</div>';
      } else {
        const p = this.pose(performance.now());
        html = '<b>운송 로봇</b><div class="muted">' + (S.mode === 'real' ? 'LIMO ' + esc(S.robot_host) : '가상 로봇') + '</div>' +
          (p ? '<div class="num">(' + p.x.toFixed(2) + ', ' + p.y.toFixed(2) + ') · ' + Math.round(deg(p.yaw)) + '°</div>' : '') +
          (S.robot.battery ? '<div class="muted">배터리 ' + S.robot.battery.toFixed(1) + ' V</div>' : '');
      }
      tip.innerHTML = html;
      tip.classList.remove('hidden');
      const tw = tip.offsetWidth, th = tip.offsetHeight;
      let x = px + 14, y = py + 14;
      if (x + tw > this.W - 8) x = px - tw - 14;
      if (y + th > this.H - 8) y = py - th - 14;
      tip.style.left = Math.max(8, x) + 'px'; tip.style.top = Math.max(8, y) + 'px';
    }

    // ── 지도에서 위치 고르기 ──
    startPick(k) {
      this.pick = k;
      this.cv.classList.add('picking');
      hidePop(); this.setHover(null);
      const hint = $('#mapHint');
      hint.innerHTML = icon(k.mode === 'init' ? 'crosshair' : k.mode === 'goto' ? 'truck' : 'pin') + '<span>' + esc(k.label) + '</span>' +
        '<button class="btn sm" data-act="cancelPick">취소 (Esc)</button>';
      hint.classList.remove('hidden');
      this.dirty = true;
    }
    endPick() {
      this.pick = null;
      this.cv.classList.remove('picking');
      $('#mapHint').classList.add('hidden');
      this.dirty = true;
    }
  }

  // ═════════════════════════ 화면 그리기 ═════════════════════════
  function scheduleRender() {
    if (renderPending) return;
    renderPending = true;
    requestAnimationFrame(() => { renderPending = false; render(); });
  }

  function render() {
    if (!S) return;
    renderTop();
    renderBanner();
    renderAlerts();
    renderOrders();
    renderEvents();
    renderKpi();
    renderMapChrome();
    mapView.setState(S);
    renderPlan();
    renderLive();
    if ($('#dlgStations').open) renderStations(false);
    if ($('#dlgSettings').open) syncSettings(false);
    const n = S.alerts.filter(a => !a.resolved).length;
    document.title = (n ? '(' + n + ') ' : '') + S.banner.title + ' · 조선소 관제';
  }

  function renderTop() {
    setHTML($('#modePill'), S.mode === 'real'
      ? icon('robot') + '실제 로봇 <span class="muted num">' + esc(S.robot_host) + '</span>'
      : icon('monitor') + '가상 로봇 (시뮬레이션)');
    const cp = $('#connPill');
    cp.className = 'pill ' + (S.robot.connected ? 't-good' : 't-crit');
    setHTML(cp, '<i class="dot"></i>' + (S.robot.connected ? '로봇 연결됨' : '로봇 연결 안 됨'));
    $('#autoToggle').checked = !!S.auto_mode;
    const ph = S.phones || [], pp = $('#phonePill');
    const names = ph.map(c => (c.station && stById[c.station] ? stById[c.station].name : '스테이션 고르는 중'));
    pp.className = 'pill hide-md' + (ph.length ? ' t-good' : '');
    setHTML(pp, icon('phone') + '<span>작업자 <b class="num">' + ph.length + '</b>대</span>');
    pp.title = ph.length ? '작업자 화면을 연 휴대폰: ' + names.join(', ') : '작업자 화면을 연 휴대폰이 없습니다 — [작업자 화면]에서 접속 주소·QR 코드 확인';
  }

  function renderBattery() {
    const v = P && P.battery !== null && P.battery !== undefined ? P.battery : S.robot.battery;
    const warn = S.battery_warn_v || 10.5;
    const low = v !== null && v !== undefined && v < warn;
    const bp = $('#battPill');
    bp.className = 'pill hide-md' + (low ? ' t-warn' : '');
    setHTML(bp, icon(low ? 'alert' : 'battery') + (v === null || v === undefined ? '배터리 —' : '<span class="num">' + v.toFixed(1) + ' V</span>' + (low ? ' 충전 필요' : '')));
  }

  function bannerStyle(act) {
    const b = S.banner, r = S.robot;
    if (b.level === 'bad') return ['crit', !r.connected ? 'wifiOff' : r.stopped ? 'octagon' : 'alert'];
    if (b.level === 'warn') return ['warn', 'pause'];
    if (b.level === 'idle') return ['good', 'check'];
    if (act && (act.status === 'to_pickup' || act.status === 'loading')) return ['pick', act.status === 'loading' ? 'loadIn' : 'truck'];
    if (act && (act.status === 'to_dropoff' || act.status === 'unloading')) return ['drop', act.status === 'unloading' ? 'loadOut' : 'truck'];
    if (S.leg) return ['neutral', S.leg.kind === 'home' ? 'home' : 'truck'];
    return ['neutral', 'check'];
  }

  function renderBanner() {
    const act = active(), st = bannerStyle(act);
    $('#banner').className = 'banner tone-' + st[0];
    setHTML($('#bIcon'), icon(st[1]));
    $('#bTitle').textContent = S.banner.title;
    $('#bDetail').textContent = S.banner.detail || ' ';
    setHTML($('#bActions'), bannerActions(act));
    setHTML($('#bSub'), bannerSub(act));
  }

  function bannerActions(act) {
    const r = S.robot, leg = S.leg, out = [];
    const notHome = S.home_id && r.at_station !== S.home_id;
    if (!r.connected) return btn('로봇 연결 설정', 'sliders', { act: 'openSettings', cls: 'lg' });
    if (leg && r.stopped) return btn('재개', 'play', { api: '/api/robot/resume', cls: 'lg primary' });
    if (leg && r.nav_error) {
      return btn('재시도', 'retry', { api: '/api/robot/retry', cls: 'lg primary' }) +
        btn('도착 처리', 'ok', { api: '/api/robot/arrived', cls: 'lg', title: '로봇이 실제로 도착했다면 도착으로 처리합니다' });
    }
    if (act) {
      const id = act.id;
      if (act.status === 'wait_depart') out.push(btn(ro(act.dst_name) + ' 출발', 'play', { api: '/api/orders/' + id + '/depart', cls: 'lg primary' }));
      if (act.status === 'loading') out.push(btn('적치 완료 처리', 'loadIn', { api: '/api/orders/' + id + '/loaded', cls: 'lg', title: '작업자 대신 적치 완료로 처리합니다' }));
      if (act.status === 'unloading') out.push(btn('하역 완료 처리', 'loadOut', { api: '/api/orders/' + id + '/unloaded', cls: 'lg', title: '작업자 대신 하역 완료로 처리합니다' }));
      if (act.status === 'to_pickup' || act.status === 'to_dropoff') {
        out.push(btn('도착 처리', 'ok', { api: '/api/robot/arrived', cls: 'lg ghost', title: '로봇이 도착했는데 인식되지 않을 때 누르세요' }));
      }
    } else if (leg) {
      out.push(btn('도착 처리', 'ok', { api: '/api/robot/arrived', cls: 'lg ghost', title: '로봇이 도착했는데 인식되지 않을 때 누르세요' }));
    } else {
      const q = queue();
      if (q.length) out.push(btn('다음 오더 시작', 'play', { api: '/api/orders/' + q[0].id + '/start', cls: 'lg primary', title: '[' + q[0].code + '] ' + q[0].material }));
      else out.push(btn('오더 등록', 'plus', { act: 'newOrder', cls: 'lg primary' }));
      if (notHome) out.push(btn('대기 장소로', 'home', { api: '/api/robot/home', cls: 'lg' }));
    }
    return out.join('');
  }

  function bannerSub(act) {
    const r = S.robot;
    if (!r.connected) {
      const v = S.mode === 'real'
        ? 'LIMO ' + esc(S.robot_host) + ' · ' + esc(r.info || '연결을 시도하는 중') + ' — LIMO에서 web_navigation_diff 바로가기를 실행했는지, 같은 Wi-Fi인지 확인하세요'
        : '가상 로봇을 준비하는 중';
      return '<div class="next-line"><span class="k">연결 정보</span><span class="v">' + v + '</span></div>';
    }
    if (act) return stepperHTML(act);
    if (S.leg) {
      return '<div class="legline"><span class="txt">' + esc(ro(S.leg.target_name || '?')) +
        ' 이동<small id="liveRem"></small></span><div class="bar"><i id="liveBar"></i></div></div>';
    }
    const q = queue();
    if (q.length) {
      const o = q[0];
      return '<div class="next-line"><span class="k">다음 오더</span><span class="v"><span class="code">' + esc(o.code) + '</span><b>' +
        esc(o.material) + '</b>' + routeHTML(o) + prioChip(o) +
        (o.est_end ? '<span class="muted num">예상 완료 ' + hm(o.est_end) + '</span>' : '') + '</span>' +
        (q.length > 1 ? '<span class="spacer"></span><span class="muted">외 ' + (q.length - 1) + '건 대기</span>' : '') + '</div>';
    }
    return '<div class="next-line"><span class="k">다음 오더</span><span class="v muted">대기 중인 오더가 없습니다 — [오더 등록]으로 운송을 추가하세요</span></div>';
  }

  function stepperHTML(o) {
    const cur = STEP_INDEX[o.status];
    const ts = [o.started_ts, o.pickup_ts, o.loaded_ts, o.departed_ts, o.dropoff_ts, o.done_ts];
    const moving = (o.status === 'to_pickup' || o.status === 'to_dropoff') && !!S.leg;
    return '<ol class="stepper">' + STEPS.map((s, i) => {
      const state = i < cur ? 'done' : i === cur ? 'cur' : 'up';
      const where = i <= 1 ? o.src_name : i === 2 ? (S.auto_mode ? '자동 승인' : '관리자 승인') : i <= 4 ? o.dst_name
        : (o.est_end ? '예정 ' + hm(o.est_end) : '');
      let meta = esc(where), mini = '';
      if (state === 'done' && ts[i] && ts[i + 1]) meta += (meta ? ' · ' : '') + dur(ts[i + 1] - ts[i]);
      else if (state === 'cur' && moving) { meta = '<span id="liveRem" class="short"></span>'; mini = '<div class="mini"><i id="liveBar"></i></div>'; }
      else if (state === 'cur' && ts[i]) meta += ' · <span data-t="elapsed" data-ts="' + ts[i] + '"></span> 경과';
      const ball = state === 'done' ? icon('ok') : state === 'cur' ? icon(s.ic) : String(i + 1);
      return '<li class="step ' + state + ' s-' + s.tone + '"><div class="ball">' + ball + '</div><div class="lbl">' + s.label +
        '</div><div class="sub">' + meta + '</div>' + mini + '</li>';
    }).join('') + '</ol>';
  }

  /* 0.2초마다: 남은 거리 · 도착 예상 · 배터리 · 로봇 좌표 */
  function renderLive() {
    if (!S) return;
    const p = P || {};
    const rem = $('#liveRem');
    if (rem) {
      let t;
      if (S.robot.stopped) t = '정지됨';
      else if (S.robot.nav_error) t = '주행 실패';
      else if (p.remaining !== null && p.remaining !== undefined) {
        t = '남은 ' + p.remaining.toFixed(1) + ' m · ' + (rem.classList.contains('short') ? etaShort(p.eta) : etaText(p.eta));
      }
      else t = '경로 계산 중…';
      if (rem.textContent !== t) rem.textContent = t;
    }
    const bar = $('#liveBar');
    if (bar) bar.style.width = (Math.max(0, Math.min(1, p.progress || 0)) * 100).toFixed(1) + '%';
    renderBattery();
    const pose = p.pose || S.robot.pose;
    let h;
    if (!pose) h = S.robot.connected ? '로봇 위치 수신 대기 중' : '로봇 위치 정보 없음';
    else {
      h = '로봇 <b>' + pose.x.toFixed(2) + ', ' + pose.y.toFixed(2) + '</b> · ' + Math.round(deg(pose.yaw)) + '°';
      if (S.mode === 'real' && S.robot.pose_src) h += ' · ' + (S.robot.pose_src === 'tf' ? 'TF' : 'AMCL');
    }
    setHTML($('#mapInfo'), h);
  }

  function renderAlerts() {
    const list = S.alerts.filter(a => !a.resolved);
    const c = $('#alertCount');
    c.textContent = list.length;
    c.className = 'count' + (list.length ? ' hot' + (list.some(a => a.level === 'error') ? ' err' : '') : '');
    setHTML($('#alertsBody'), list.length ? list.map(alertHTML).join('')
      : '<div class="empty">' + icon('ok') + '처리할 알림이 없습니다</div>');
  }
  function alertHTML(a) {
    const err = a.level === 'error';
    const acts = a.actions.map((x, i) => {
      const cancel = /\/cancel$/.test(x.api);
      return '<button class="btn sm' + (i === 0 && !cancel ? ' primary' : '') + '" data-api="' + esc(x.api) + '"' +
        (cancel ? ' data-confirm="이 오더를 취소할까요?" data-danger="1"' : '') + '>' + labelHTML(x.label) + '</button>';
    }).join('');
    const extra = a.kind === 'map' ? btn('스테이션 관리', 'pin', { act: 'openStations', cls: 'sm' }) : '';
    return '<div class="alert ' + (err ? 'error' : 'warn') + '"><div class="a-ic">' + icon(err ? 'alert' : 'bell') + '</div>' +
      '<div class="a-body"><div class="a-msg">' + esc(a.message) + '</div>' +
      '<div class="a-meta"><span data-t="hm" data-ts="' + a.ts + '"></span> · <span data-t="ago" data-ts="' + a.ts + '"></span></div>' +
      '<div class="a-acts">' + acts + extra +
      '<button class="btn sm ghost" data-api="/api/alerts/' + a.id + '/ack" title="알림을 목록에서 지웁니다">확인</button></div></div></div>';
  }

  function renderOrders() {
    const live = S.orders.filter(o => o.status !== 'done' && o.status !== 'cancelled');
    const hist = S.orders.filter(o => o.status === 'done' || o.status === 'cancelled');
    $('#tabLiveN').textContent = live.length;
    $('#tabHistN').textContent = hist.length;
    $$('#orderTabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
    let h = '';
    if (tab === 'live') {
      const act = active(), q = queue();
      if (act) h += '<div class="sec-t">진행 중</div>' + activeCard(act);
      if (q.length) h += '<div class="sec-t">대기 ' + q.length + '건 · 우선순위와 마감 시각 순서로 진행</div>' + q.map(queueRow).join('');
      if (!act && !q.length) h = '<div class="empty">' + icon('box') + '진행 중이거나 대기 중인 오더가 없습니다</div>';
    } else {
      h = hist.length ? hist.map(histRow).join('') : '<div class="empty">' + icon('box') + '완료된 오더가 없습니다</div>';
    }
    setHTML($('#ordersBody'), h);
  }

  function activeCard(o) {
    const id = o.id, acts = [];
    if (o.status === 'loading') acts.push(btn('적치 완료 처리', 'loadIn', { api: '/api/orders/' + id + '/loaded', cls: 'sm', title: '작업자 대신 적치 완료로 처리합니다' }));
    if (o.status === 'wait_depart') acts.push(btn(ro(o.dst_name) + ' 출발', 'play', { api: '/api/orders/' + id + '/depart', cls: 'sm primary' }));
    if (o.status === 'unloading') acts.push(btn('하역 완료 처리', 'loadOut', { api: '/api/orders/' + id + '/unloaded', cls: 'sm', title: '작업자 대신 하역 완료로 처리합니다' }));
    acts.push(btn('오더 취소', 'x', {
      api: '/api/orders/' + id + '/cancel', cls: 'sm ghost', danger: true,
      confirm: '[' + o.code + '] ' + o.material + ' 오더를 취소할까요? 이동 중이면 로봇이 그 자리에 멈춥니다.',
    }));
    const times = [];
    if (o.started_ts) times.push('<span>시작 <b>' + hm(o.started_ts) + '</b></span>');
    if (o.est_end) times.push('<span>완료 예정 <b>' + hm(o.est_end) + '</b></span>');
    if (o.due_ts) times.push('<span>마감 <b>' + hm(o.due_ts) + '</b></span>');
    const tone = STATUS_TONE[o.status];
    return '<div class="ocard" style="--tone:var(--' + (tone === 'muted' ? 'line-2' : tone) + ')">' +
      '<div class="o-top"><span class="code">' + esc(o.code) + '</span>' + prioChip(o) + '<span class="spacer"></span>' + statusChip(o) + '</div>' +
      '<div class="o-mat">' + esc(o.material) + (o.qty ? '<small>' + esc(o.qty) + '</small>' : '') + '</div>' +
      '<div class="o-route"><span class="ep"><i class="dot pick"></i>' + esc(o.src_name) + '</span>' + icon('arrow') +
      '<span class="ep"><i class="dot drop"></i>' + esc(o.dst_name) + '</span></div>' +
      '<div class="o-times">' + times.join('') + (o.late ? lateChip() : '') + '</div>' +
      (o.note ? '<div class="o-times">메모 · ' + esc(o.note) + '</div>' : '') +
      (o.issue ? '<div class="o-issue">' + icon('alert') + '<span>' + esc(o.issue) + '</span></div>' : '') +
      '<div class="o-acts">' + acts.join('') + '</div></div>';
  }

  function queueRow(o) {
    const can = !S.active_id && connected();
    const why = S.active_id ? '진행 중인 오더가 끝나야 시작할 수 있습니다' : !connected() ? '로봇이 연결되어 있지 않습니다' : '이 오더를 지금 시작합니다';
    return '<div class="orow"><div class="o-n">' + (o.queue_pos + 1) + '</div><div class="o-main">' +
      '<div class="o-l1"><b>' + esc(o.material) + '</b>' + (o.qty ? '<small>' + esc(o.qty) + '</small>' : '') + prioChip(o) + '</div>' +
      '<div class="o-l2">' + routeHTML(o) + '</div>' +
      '<div class="o-l3"><span class="code">' + esc(o.code) + '</span>' + (o.est_start ? '<span>예상 ' + hm(o.est_start) + '–' + hm(o.est_end) + '</span>' : '') +
      (o.due_ts ? '<span>마감 ' + hm(o.due_ts) + '</span>' : '') + (o.late ? lateChip() : '') + '</div></div>' +
      '<div class="o-side">' +
      btn('시작', 'play', { api: '/api/orders/' + o.id + '/start', cls: 'sm' + (can && o.queue_pos === 0 ? ' primary' : ''), disabled: !can, title: why }) +
      '<select data-prio="' + o.id + '" title="우선순위">' + [1, 2, 3].map(p => '<option value="' + p + '"' +
        (p === o.priority ? ' selected' : '') + '>' + esc(S.labels.priority[p]) + '</option>').join('') + '</select>' +
      btn('', 'x', { api: '/api/orders/' + o.id + '/cancel', cls: 'sm icon ghost', title: '오더 취소', danger: true, confirm: '[' + o.code + '] ' + o.material + ' 오더를 취소할까요?' }) +
      '</div></div>';
  }

  function histRow(o) {
    let due = '';
    if (o.status === 'done' && o.due_ts) {
      due = o.done_ts <= o.due_ts ? '<span class="chip t-good">' + icon('ok') + '마감 준수</span>'
        : '<span class="chip t-serious">' + icon('clock') + '마감 지연</span>';
    }
    const cyc = o.status === 'done' && o.done_ts && o.started_ts ? '<span>소요 ' + dur(o.done_ts - o.started_ts) + '</span>' : '';
    return '<div class="orow"><div class="o-main">' +
      '<div class="o-l1"><b>' + esc(o.material) + '</b>' + (o.qty ? '<small>' + esc(o.qty) + '</small>' : '') + '<span class="spacer"></span>' + statusChip(o) + '</div>' +
      '<div class="o-l2">' + routeHTML(o) + '</div>' +
      '<div class="o-l3"><span class="code">' + esc(o.code) + '</span><span>' + (o.status === 'done' ? '완료 ' : '취소 ') + hm(o.done_ts || o.updated_ts) + '</span>' + cyc + due + '</div>' +
      '</div></div>';
  }

  function renderEvents() {
    setHTML($('#eventsBody'), S.events.length ? S.events.map(e => {
      const cls = CRIT_EVENTS[e.kind] ? ' crit' : GOOD_EVENTS[e.kind] ? ' good' : '';
      return '<div class="ev' + cls + '"><span class="ev-t">' + hms(e.ts) + '</span><span class="ev-a" title="' +
        esc(S.labels.actor[e.actor] || e.actor) + '">' + icon(ACTOR_ICON[e.actor] || 'server') + '</span><span class="ev-m">' +
        esc(e.message) + '</span></div>';
    }).join('') : '<div class="empty">기록이 없습니다</div>');
  }

  function renderKpi() {
    const k = S.kpi, n = (v, u) => v + '<small>' + u + '</small>';
    const tiles = [
      ['오늘 완료', n(k.done, '건'), k.cancelled ? '취소 ' + k.cancelled + '건' : '하역까지 끝난 운송'],
      ['대기 오더', n(k.queued, '건'), k.active ? '진행 중 1건' : '진행 중인 오더 없음'],
      ['평균 운송 시간', durHTML(k.avg_cycle), '운송 시작부터 하역 완료까지'],
      ['평균 적치 시간', durHTML(k.avg_load), '도착부터 적치 완료 보고까지'],
      ['평균 하역 시간', durHTML(k.avg_unload), '도착부터 하역 완료 보고까지'],
      ['정시 완료율', k.ontime !== null && k.ontime !== undefined ? n(Math.round(k.ontime * 100), '%') : '—',
        k.ontime_n ? '마감 지정 ' + k.ontime_n + '건 기준' : '마감 지정 오더 없음'],
    ];
    setHTML($('#kpis'), tiles.map(t => '<div class="tile"><div class="t-l">' + t[0] + '</div><div class="t-v">' + t[1] +
      '</div><div class="t-s">' + t[2] + '</div></div>').join(''));
  }

  function renderMapChrome() {
    const act = active(), conn = connected();
    $('#mapName').textContent = mapLabel(S.map);
    const home = $('#homeBtn');
    home.disabled = !conn || !!act || !S.home_id;
    home.title = !S.home_id ? '대기 장소가 지정되지 않았습니다' : act ? '진행 중인 오더가 있어 이동할 수 없습니다' : '로봇을 대기 장소로 보냅니다';
    const sel = $('#moveSel');
    setHTML(sel, '<option value="">스테이션으로 이동…</option>' + S.stations.map(s => '<option value="' + s.id + '">' + esc(s.name) + '</option>').join('') +
      '<option value="pick">지도에서 지점 고르기…</option>');
    sel.disabled = !conn || !!act;
    sel.title = act ? '진행 중인 오더가 있어 이동할 수 없습니다' : '로봇을 스테이션으로 이동';
    $('#initBtn').disabled = !conn;
    $('#initBtn').title = '지도에서 로봇의 실제 위치와 방향을 지정합니다 (위치 추정이 틀렸을 때)';
    const sim = S.mode === 'sim';
    $('#simBox').classList.toggle('hidden', !sim);
    if (sim) {
      const canFault = !!S.leg && !S.robot.stopped && !S.robot.nav_error;
      setHTML($('#simBox'), '<span title="가상 로봇 속도">' + icon('gauge') + '</span><span class="lbl-md">가상 로봇 속도</span><div class="seg sm">' + SPEEDS.map(v => '<button data-act="speed" data-v="' + v + '" class="' +
        (Math.abs(S.sim_time_scale - v) < 0.01 ? 'on' : '') + '">' + v + '×</button>').join('') + '</div>' +
        btn('가상 고장', 'zap', { api: '/api/robot/fault', cls: 'sm', disabled: !canFault, title: '이동 중인 로봇에 주행 실패를 일으켜 복구 과정을 시연합니다' }));
    }
    const empty = $('#mapEmpty');
    empty.classList.toggle('hidden', !!S.map);
    empty.textContent = '맵을 불러오는 중…';
  }

  // ═════════════════════════ 운송 일정표 ═════════════════════════
  /* 오더마다 한 줄: 오늘 끝난 오더(실제 기록) → 진행 중(실제 + 남은 예상) → 대기(예상). 서버가 단계별 구간을 보냄 */
  const PH = {
    to_pickup: { col: '#5b6a80', t: o => ro(o.src_name) + ' 이동' },
    loading: { col: COL.pick, t: o => o.src_name + ' 적치' },
    wait_depart: { col: COL.ink2, t: () => '출발 승인 대기' },
    to_dropoff: { col: '#5b6a80', t: o => ro(o.dst_name) + ' 운송' },
    unloading: { col: COL.drop, t: o => o.dst_name + ' 하역' },
  };
  const PLAN_HIST_MAX = 8;
  let view = 'map';
  try { if (localStorage.getItem('yc.view') === 'plan') view = 'plan'; } catch (e) { /* 무시 */ }
  let planGeo = null;      // 마지막으로 그린 일정표 {t0, t1, rows}
  let planMouse = null;    // 마지막 마우스 위치 (다시 그린 뒤 설명 창 유지용)

  function setView(v) {
    view = v;
    try { localStorage.setItem('yc.view', v); } catch (e) { /* 무시 */ }
    $$('#viewTabs button').forEach(b => { const on = b.dataset.view === v; b.classList.toggle('on', on); b.setAttribute('aria-selected', on ? 'true' : 'false'); });
    $('.mapPanel').classList.toggle('v-plan', v === 'plan');
    $('#planWrap').classList.toggle('hidden', v !== 'plan');
    $('#planSum').classList.toggle('hidden', v !== 'plan');
    hidePop();
    if (mapView.pick && v === 'plan') ACTIONS.cancelPick();
    planMouse = null;
    $('#planTip').classList.add('hidden');
    renderPlan();
  }

  /* 서버가 보낸 예상 구간을 지금 시각에 맞춤: 진행 중 단계는 지금부터, 늦어지면 뒤 구간을 밀어냄 */
  function planModel() {
    const now = Y.now();
    const d0 = new Date(now * 1000); d0.setHours(0, 0, 0, 0);
    const day0 = d0.getTime() / 1000;
    const endOf = o => o.segs[o.segs.length - 1].e;
    let hist = S.orders.filter(o => (o.status === 'done' || o.status === 'cancelled') && o.segs && o.segs.length && o.segs[0].s >= day0)
      .sort((a, b) => endOf(a) - endOf(b));
    const older = Math.max(0, hist.length - PLAN_HIST_MAX);
    hist = hist.slice(older);
    const act = active();
    const live = (act ? [act] : []).concat(queue()).filter(o => o.segs && o.segs.length);
    let cursor = now, push = 0;
    let rows = hist.map(o => ({ o: o, segs: o.segs, kind: 'hist' })).concat(live.map(o => {
      const segs = o.segs.map(g => {
        const n = Object.assign({}, g);
        if (n.live) { n.e = Math.max(n.e, now); return n; }
        if (!n.est) return n;
        let a = n.s + push, b = n.e + push;
        if (n.cont) { a = Math.max(a, now); b = Math.max(b, a); }
        else if (a < cursor) { const d = cursor - a; a += d; b += d; push += d; }
        n.s = a; n.e = b; cursor = b;
        return n;
      });
      return { o: o, segs: segs, kind: o.status === 'queued' ? 'queue' : 'act' };
    }));
    rows.forEach(r => { r.start = r.segs[0].s; r.end = r.segs[r.segs.length - 1].e; });
    const M = { now: now, rows: rows, older: older, cut: 0 };
    if (!rows.length) return M;
    let t0 = Math.min(now, Math.min.apply(null, rows.map(r => r.start)));
    const t1a = Math.max(now, Math.max.apply(null, rows.map(r => r.end)));
    // 지난 기록이 너무 길면 앞부분을 잘라 앞으로의 일정이 넓게 보이게
    const maxPast = Math.max(20 * 60, (t1a - now) * 1.5);
    if (now - t0 > maxPast) {
      t0 = now - maxPast;
      rows = rows.filter(r => r.end >= t0);
      M.cut = M.rows.length - rows.length;
      M.rows = rows;
    }
    const t1 = Math.max(t1a, t0 + 3 * 60);
    const pad = (t1 - t0) * 0.025;
    M.t0 = t0 - pad; M.t1 = t1 + pad;
    return M;
  }

  function planTicks(t0, t1, px) {
    const want = (t1 - t0) / Math.max(2, px / 84);
    const step = [15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200].find(v => v >= want) || 7200;
    const out = [];
    for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) out.push(t);
    return { step: step, ticks: out };
  }

  function renderPlan() {
    if (view !== 'plan' || !S) return;
    const M = planModel();
    planGeo = M;
    const labW = parseFloat(getComputedStyle($('#planWrap')).getPropertyValue('--lab')) || 236;
    const trackW = Math.max(100, $('#planScroll').clientWidth - labW);
    renderPlanSum(M);
    if (!M.rows.length) {
      setHTML($('#planAxis'), '');
      setHTML($('#planRows'), '<div class="pl-empty">' + icon('gantt') + '오늘 운송 기록과 대기 중인 오더가 없습니다<br><small class="muted">오더를 등록하면 예상 일정이 여기에 표시됩니다</small></div>');
      setHTML($('#planNote'), '');
      $('#planTip').classList.add('hidden');
      return;
    }
    const span = M.t1 - M.t0;
    const X = t => ((t - M.t0) / span) * 100;
    const T = planTicks(M.t0, M.t1, trackW);
    const fmt = T.step < 60 ? hms : hm;
    const nowX = X(M.now);
    setHTML($('#planAxis'), '<div class="ax-l">오더</div><div class="ax-t">' +
      T.ticks.filter(t => Math.abs(X(t) - nowX) / 100 * trackW > 46).map(t => '<span class="tk" style="left:' + X(t).toFixed(3) + '%">' + fmt(t) + '</span>').join('') +
      '<span class="now" style="left:' + nowX.toFixed(3) + '%">지금 ' + hm(M.now) + '</span></div>');
    const rowsHTML = M.rows.map((r, i) => {
      const o = r.o, cxl = o.status === 'cancelled';
      const segs = r.segs.map((g, j) => {
        const a = X(Math.max(g.s, M.t0)), b = X(Math.min(g.e, M.t1));
        if (b < 0 || a > 100) return '';
        return '<i class="pl-seg k-' + g.k + (g.est ? ' est' : '') + (g.live ? ' live' : '') + (cxl ? ' cxl' : '') + '" data-j="' + j +
          '" style="left:calc(' + a.toFixed(3) + '% + 1px);width:max(2px, calc(' + (b - a).toFixed(3) + '% - 2px))"></i>';
      }).join('');
      const late = !!o.late;
      const due = o.due_ts && o.due_ts >= M.t0 && o.due_ts <= M.t1
        ? '<i class="pl-due' + (late ? ' late' : '') + '" style="left:' + X(o.due_ts).toFixed(3) + '%"></i>' : '';
      const endTxt = r.kind === 'hist' ? '<b>' + hm(r.end) + '</b> ' + (cxl ? '취소' : '완료') : '<b>' + hm(r.end) + '</b> 완료 예상';
      const xs = X(r.start), xe = X(r.end);
      let end = '';
      if (xe <= 80) end = '<span class="pl-end" style="left:calc(' + xe.toFixed(3) + '% + 7px)">' + endTxt + '</span>';
      else if (xs >= 22) end = '<span class="pl-end" style="right:calc(' + (100 - xs).toFixed(3) + '% + 7px)">' + endTxt + '</span>';
      const chip = late ? (r.kind === 'hist' ? '<span class="chip t-warn">' + icon('clock') + '마감 초과</span>' : lateChip()) : '';
      const ic = r.kind === 'hist' ? (cxl ? icon('x') : icon('ok', 't-good')) : icon(STATUS_ICON[o.status]);
      return '<div class="pl-row ' + r.kind + '" data-i="' + i + '"><div class="pl-lab"><div class="l1">' + ic + '<b>' + esc(o.material || o.code) + '</b>' + chip +
        '</div><div class="l2"><i class="dot pick"></i>' + esc(o.src_name) + icon('arrow') + '<i class="dot drop"></i>' + esc(o.dst_name) +
        '</div></div><div class="pl-track">' + segs + due + end + '</div></div>';
    }).join('');
    const grid = '<div class="pl-grid">' + T.ticks.map(t => '<i class="gl" style="left:' + X(t).toFixed(3) + '%"></i>').join('') +
      '<i class="nl" style="left:' + nowX.toFixed(3) + '%"></i></div>';
    setHTML($('#planRows'), grid + rowsHTML);
    const hidden = M.older + M.cut;
    setHTML($('#planNote'), hidden ? '이전 완료 ' + hidden + '건은 오더 목록의 [완료] 탭에서 볼 수 있습니다'
      : '예상 시간은 로봇 속도와 오늘의 평균 적치·하역 시간으로 계산합니다');
    if (planMouse) planHover(planMouse);
  }

  function renderPlanSum(M) {
    const live = M.rows.filter(r => r.kind !== 'hist');
    let h = '';
    if (live.length) {
      const end = Math.max.apply(null, live.map(r => r.end));
      const late = live.filter(r => r.o.late).length;
      h = icon('flag') + '<span>남은 오더 <b>' + live.length + '</b>건 · 모두 끝나는 시각 <b>' + hm(end) + '</b> 예상</span>' +
        (late ? '<span class="chip t-warn">' + icon('clock') + '지연 예상 ' + late + '건</span>' : '');
    } else if (M.rows.length) {
      h = icon('ok') + '<span>오늘 완료 <b>' + S.kpi.done + '</b>건 · 남은 오더 없음</span>';
    }
    setHTML($('#planSum'), h);
  }

  /* 마우스 아래 구간 찾기: 구간이 얇아도 좌우 6px 안이면 잡힘 */
  function planHit(cx, cy) {
    if (!planGeo || !planGeo.rows.length) return null;
    const el = document.elementFromPoint(cx, cy);
    const row = el && el.closest ? el.closest('.pl-row') : null;
    if (!row) return null;
    const R = planGeo.rows[+row.dataset.i];
    if (!R) return null;
    const tr = row.querySelector('.pl-track').getBoundingClientRect();
    const hit = { row: row, R: R };
    if (cx < tr.left) return hit;
    const span = planGeo.t1 - planGeo.t0;
    const t = planGeo.t0 + ((cx - tr.left) / tr.width) * span;
    const tol = (6 / tr.width) * span;
    let best = -1, bd = Infinity;
    R.segs.forEach((g, j) => { const d = t < g.s ? g.s - t : t > g.e ? t - g.e : 0; if (d < bd) { bd = d; best = j; } });
    const o = R.o;
    if (o.due_ts && Math.abs(t - o.due_ts) <= tol && bd > 0) hit.due = true;
    else if (best >= 0 && bd <= tol) hit.j = best;
    return hit;
  }

  function planTipHTML(h) {
    const o = h.R.o, R = h.R;
    const head = esc(o.material || '') + ' <span class="muted">· ' + esc(o.code) + '</span>';
    if (h.due) {
      const diff = R.end - o.due_ts;
      return '<b>' + icon('flag') + '마감 ' + hm(o.due_ts) + '</b><div class="r">' + head + '</div><div class="r">' +
        (R.kind === 'hist' ? '완료 ' + hm(R.end) : '완료 예상 ' + hm(R.end)) + ' — ' +
        (diff > 0 ? '<em>' + dur(diff) + ' 늦음</em>' : dur(-diff) + ' 여유') + '</div>';
    }
    if (h.j !== undefined) {
      const g = R.segs[h.j], ph = PH[g.k];
      const kind = g.live ? '진행 중 (지금까지)' : g.est ? (g.cont ? '남은 예상 시간' : '예상') : '실제 기록';
      const w = g.est ? '~' : '';
      return '<b><i style="background:' + ph.col + '"></i>' + esc(ph.t(o)) + '</b><div class="r">' + head + '</div>' +
        '<div class="r">' + w + hms(g.s) + ' – ' + w + hms(g.e) + ' · <em>' + dur(g.e - g.s) + '</em></div>' +
        '<div class="r">' + kind + '</div>';
    }
    const st = R.kind === 'hist' ? (o.status === 'cancelled' ? '취소' : '완료') : o.status_label;
    const w = R.kind === 'hist' ? '' : '~';
    return '<b>' + esc(o.material || o.code) + '</b><div class="r">' + esc(o.code) + ' · ' + esc(st) + '</div>' +
      '<div class="r">' + esc(o.src_name) + ' → ' + esc(o.dst_name) + '</div>' +
      '<div class="r">' + w + hm(R.start) + ' – ' + w + hm(R.end) + ' · 총 <em>' + dur(R.end - R.start) + '</em></div>' +
      (o.due_ts ? '<div class="r">마감 ' + hm(o.due_ts) + '</div>' : '');
  }

  function planHover(m) {
    const tip = $('#planTip');
    $$('#planRows .hot, #planRows .hov').forEach(e => e.classList.remove('hot', 'hov'));
    const h = m ? planHit(m.x, m.y) : null;
    if (!h) { tip.classList.add('hidden'); return; }
    h.row.classList.add('hov');
    if (h.j !== undefined) { const e = h.row.querySelector('.pl-seg[data-j="' + h.j + '"]'); if (e) e.classList.add('hot'); }
    setHTML(tip, planTipHTML(h));
    tip.classList.remove('hidden');
    const wr = $('#planWrap').getBoundingClientRect();
    let x = m.x - wr.left + 14, y = m.y - wr.top + 16;
    if (x + tip.offsetWidth > wr.width - 8) x = m.x - wr.left - tip.offsetWidth - 14;
    if (y + tip.offsetHeight > wr.height - 8) y = m.y - wr.top - tip.offsetHeight - 12;
    tip.style.left = Math.max(8, x) + 'px';
    tip.style.top = Math.max(8, y) + 'px';
  }

  // ═════════════════════════ 알림 소리 ═════════════════════════
  function checkNewAlerts() {
    const maxId = S.alerts.reduce((m, a) => Math.max(m, a.id), 0);
    if (lastAlertId === null) { lastAlertId = maxId; return; }
    const fresh = S.alerts.filter(a => a.id > lastAlertId && !a.resolved);
    lastAlertId = maxId;
    if (!fresh.length) return;
    if (fresh.some(a => a.sound)) Sound.play(fresh.some(a => a.level === 'error') ? 'error' : 'warn');
    const p = $('#alertsPanel');
    p.classList.remove('flash'); void p.offsetWidth; p.classList.add('flash');
  }
  function updateSoundBtn() {
    const b = $('#soundBtn');
    b.innerHTML = icon(Sound.on ? 'vol' : 'volX');
    b.title = Sound.on ? '알림 소리 켜짐 (누르면 끔)' : '알림 소리 꺼짐 (누르면 켬)';
  }

  // ═════════════════════════ 지도 팝업 ═════════════════════════
  function showStationPop(sid, px, py) {
    const st = stById[sid];
    if (!st) return;
    const act = active(), conn = connected();
    const pop = $('#mapPop');
    pop.innerHTML = '<div class="pop-t">' + esc(st.name) + '</div><div class="pop-s">' + esc(S.labels.kind[st.kind] || '') +
      ' · (' + st.x.toFixed(2) + ', ' + st.y.toFixed(2) + ')</div>' +
      btn(ro(st.name) + ' 이동', 'truck', {
        api: '/api/robot/move', body: { station_id: sid }, cls: 'sm', disabled: !conn || !!act,
        title: act ? '진행 중인 오더가 있어 이동할 수 없습니다' : !conn ? '로봇이 연결되어 있지 않습니다' : '',
      }) +
      btn('지도에서 위치 다시 지정', 'pin', { act: 'pickStation', sid: sid, cls: 'sm' }) +
      btn('로봇 현재 위치로 지정', 'robot', {
        api: '/api/stations/' + sid + '/from_robot', cls: 'sm', disabled: !S.robot.pose,
        confirm: "'" + st.name + "' 위치를 로봇의 현재 위치와 방향으로 바꿀까요?", ok: "'" + st.name + "' 위치를 바꿨습니다",
      }) +
      '<a class="btn sm" href="/worker?station=' + sid + '" target="_blank" rel="noopener">' + icon('user') + '작업자 화면 열기</a>';
    pop.classList.remove('hidden');
    const w = pop.offsetWidth, h = pop.offsetHeight;
    let x = px + 14, y = py - 12;
    if (x + w > mapView.W - 8) x = px - w - 14;
    if (y + h > mapView.H - 8) y = mapView.H - h - 8;
    pop.style.left = Math.max(8, x) + 'px'; pop.style.top = Math.max(8, y) + 'px';
  }
  function hidePop() { const p = $('#mapPop'); if (p) p.classList.add('hidden'); }

  // ═════════════════════════ 대화상자 ═════════════════════════
  function showDialog(d) {
    if (!d.open) d.showModal();
    const f = document.activeElement;
    if (f && f.matches && f.matches('[data-close]')) f.blur();   // 닫기(×) 버튼에 포커스 테두리가 생기지 않게
  }
  function openOrder() {
    if (!S) return;
    const f = $('#orderForm');
    f.reset();
    const sts = S.stations.filter(s => s.kind !== 'home');
    const opts = '<option value="">선택하세요</option>' + sts.map(s => '<option value="' + s.id + '">' + esc(s.name) + '</option>').join('');
    f.elements.src.innerHTML = opts;
    f.elements.dst.innerHTML = opts;
    showDialog($('#dlgOrder'));
    setTimeout(() => f.elements.material.focus(), 30);
  }

  function openStations() {
    if (!S) return;
    $('#newStKind').innerHTML = Object.keys(S.labels.kind).map(k => '<option value="' + k + '"' + (k === 'etc' ? ' selected' : '') + '>' +
      esc(S.labels.kind[k]) + '</option>').join('');
    renderStations(true);
    showDialog($('#dlgStations'));
  }
  function renderStations(force) {
    const tb = $('#stRows'), ae = document.activeElement;
    if (!force && ae && tb.contains(ae) && ae.tagName === 'INPUT' && ae.type !== 'radio') return;  // 이름 입력 중에는 그대로
    const kinds = S.labels.kind;
    setHTML(tb, S.stations.map(st => {
      const d = Math.round(deg(st.yaw));
      return '<tr data-sid="' + st.id + '">' +
        '<td><input type="radio" name="homeRadio" value="' + st.id + '"' + (st.id === S.home_id ? ' checked' : '') + ' title="대기 장소로 지정"></td>' +
        '<td><input class="inp sm" data-st="name" value="' + esc(st.name) + '" maxlength="30"></td>' +
        '<td><select class="inp sm" data-st="kind">' + Object.keys(kinds).map(k => '<option value="' + k + '"' +
          (k === st.kind ? ' selected' : '') + '>' + esc(kinds[k]) + '</option>').join('') + '</select></td>' +
        '<td class="pos">' + st.x.toFixed(2) + ', ' + st.y.toFixed(2) + ' · <span class="yaw" style="transform:rotate(' + (-d) + 'deg)">→</span> ' + d + '°</td>' +
        '<td class="acts">' + btn('지도에서', 'pin', { act: 'pickStation', sid: st.id, cls: 'sm' }) +
        btn('로봇 위치', 'robot', { api: '/api/stations/' + st.id + '/from_robot', cls: 'sm', disabled: !S.robot.pose, title: '로봇의 현재 위치와 방향으로 지정', ok: "'" + st.name + "' 위치를 로봇 위치로 지정했습니다" }) +
        btn('', 'trash', { api: '/api/stations/' + st.id + '/delete', cls: 'sm icon ghost', title: '삭제', danger: true, confirm: "'" + st.name + "' 스테이션을 삭제할까요?" }) +
        '</td></tr>';
    }).join(''));
    const m = S.map;
    $('#stInfo').textContent = '현재 맵: ' + mapLabel(m) + (S.stations_map && m && S.stations_map !== m.name
      ? " — 스테이션 좌표가 다른 맵('" + S.stations_map + "') 기준입니다. 위치를 다시 지정하세요."
      : ' · 스테이션 ' + S.stations.length + '곳');
  }

  function openSettings() {
    if (!S) return;
    syncSettings(true);
    showDialog($('#dlgSettings'));
  }
  function syncSettings(full) {
    if (full) {
      $$('input[name=modeSel]').forEach(r => { r.checked = r.value === S.mode; });
      $('#robotHost').value = S.robot_host || '';
    }
    $('#autoToggle2').checked = !!S.auto_mode;
    const hs = $('#homeSel');
    setHTML(hs, (S.home_id ? '' : '<option value="">지정 안 됨</option>') + S.stations.map(s => '<option value="' + s.id + '">' + esc(s.name) + '</option>').join(''));
    if (document.activeElement !== hs) hs.value = S.home_id ? String(S.home_id) : '';
    $('#simSec').classList.toggle('hidden', S.mode !== 'sim');
    setHTML($('#speedSeg'), SPEEDS.map(v => '<button data-act="speed" data-v="' + v + '" class="' +
      (Math.abs(S.sim_time_scale - v) < 0.01 ? 'on' : '') + '">' + v + '×</button>').join(''));
    $('#connInfo').textContent = S.mode === 'real'
      ? (S.robot.connected ? '연결됨 · ' + S.robot_host : (S.robot.info || '연결을 시도하는 중'))
      : '지금은 가상 로봇을 쓰는 중';
  }
  async function applyMode() {
    const sel = $('input[name=modeSel]:checked');
    if (!sel) return;
    const mode = sel.value, host = $('#robotHost').value.trim();
    if (mode === 'real' && !host) { toast('LIMO IP 주소를 입력하세요', 'error'); return; }
    if (S.leg && !(await confirmBox({ title: '로봇 연결 전환', message: '진행 중인 이동이 멈춥니다. 전환한 뒤 [재개]로 이어 갈 수 있습니다. 전환할까요?', ok: '전환' }))) return;
    try {
      await api('/api/mode', { mode: mode, robot_host: host || null });
      toast(mode === 'sim' ? '가상 로봇으로 전환했습니다' : 'LIMO(' + host + ')에 연결합니다', 'ok');
    } catch (err) { toast(err.message, 'error'); }
  }

  async function openWorker() {
    if (!S) return;
    setHTML($('#stLinks'), S.stations.filter(s => s.kind !== 'home').map(s => '<a class="btn sm" target="_blank" rel="noopener" href="/worker?station=' +
      s.id + '">' + icon('user') + esc(s.name) + '</a>').join(''));
    showDialog($('#dlgWorker'));
    try {
      const info = await api('/api/info');
      setHTML($('#workerUrls'), info.ips.map(ip => '<li>' + icon('monitor') + 'http://' + esc(ip) + ':' + info.port + '/worker</li>').join(''));
    } catch (err) { setHTML($('#workerUrls'), '<li>' + esc(err.message) + '</li>'); }
  }

  // ═════════════════════════ 시연 전 점검 ═════════════════════════
  const CHK_ICON = { ok: 'ok', warn: 'alert', bad: 'x', wait: 'dots', info: 'dots' };
  const CHK_LV = { ok: '정상', warn: '확인 필요', bad: '문제', wait: '확인 중', info: '참고' };
  const CHK_ACT = {
    settings: { label: '설정 열기', ic: 'sliders', act: 'openSettings' },
    stations: { label: '스테이션 관리', ic: 'pin', act: 'openStations' },
    home: { label: '대기 장소로', ic: 'home', api: '/api/robot/home', ok: '로봇을 대기 장소로 보냅니다' },
    seed: { label: '샘플 오더 만들기', ic: 'plus', api: '/api/demo/seed', ok: '샘플 오더를 만들었습니다' },
    qr: { label: 'QR 코드 인쇄', ic: 'qr', href: '/qr' },
    sound: { label: '소리 시험', ic: 'vol', act: 'testSound' },
  };
  let checkTimer = null, checkData = null;

  function openCheck() {
    showDialog($('#dlgCheck'));
    loadCheck();
    clearInterval(checkTimer);
    checkTimer = setInterval(() => {
      if (!$('#dlgCheck').open) { clearInterval(checkTimer); checkTimer = null; return; }
      loadCheck();
    }, 1500);
  }
  async function loadCheck() {
    try {
      checkData = await api('/api/preflight');
      renderCheck();
    } catch (err) {
      $('#checkUpd').textContent = '점검 정보를 받지 못했습니다 — ' + err.message;
    }
  }
  function soundCheck() {
    if (!Sound.on) return { key: 'sound', level: 'warn', title: '이 노트북의 알림 소리가 꺼져 있습니다', detail: '상단의 스피커 버튼이나 [소리 시험]으로 켜세요', act: 'sound' };
    if (!Sound.ready) return { key: 'sound', level: 'warn', title: '알림 소리가 아직 잠겨 있습니다', detail: '브라우저 정책상 이 화면을 한 번 클릭해야 소리가 납니다', act: 'sound' };
    return { key: 'sound', level: 'ok', title: '알림 소리 켜짐', detail: '시연장에서 들리도록 노트북 볼륨을 올려 두세요', act: 'sound' };
  }
  function renderCheck() {
    if (!checkData) return;
    const items = checkData.items.slice();
    items.splice(items.findIndex(i => i.key === 'net') + 1, 0, soundCheck());
    const nBad = items.filter(i => i.level === 'bad').length, nWarn = items.filter(i => i.level === 'warn').length;
    const sum = $('#checkSum');
    sum.className = 'chip ' + (nBad ? 't-crit' : nWarn ? 't-warn' : 't-good');
    setHTML(sum, nBad ? icon('x') + '문제 ' + nBad + '건' + (nWarn ? ' · 확인 ' + nWarn + '건' : '')
      : nWarn ? icon('alert') + '확인할 항목 ' + nWarn + '건' : icon('ok') + '시연 준비 완료');
    setHTML($('#checkList'), items.map(it => {
      const a = it.act && CHK_ACT[it.act];
      let b = '';
      if (a && a.href) b = '<a class="btn" href="' + a.href + '" target="_blank" rel="noopener">' + icon(a.ic) + esc(a.label) + '</a>';
      else if (a) b = btn(a.label, a.ic, { act: a.act, api: a.api, ok: a.ok });
      return '<li class="chk l-' + it.level + '"><span class="ci">' + icon(CHK_ICON[it.level]) + '</span><div class="ct"><b><span class="lv">' +
        CHK_LV[it.level] + '</span>' + esc(it.title) + '</b>' + (it.detail ? '<small>' + esc(it.detail) + '</small>' : '') + '</div>' + b + '</li>';
    }).join(''));
    $('#checkUpd').textContent = hms(checkData.ts) + ' 기준 · 1.5초마다 새로 고침';
  }

  // ═════════════════════════ 동작 ═════════════════════════
  async function call(path, body, okMsg) {
    try { await api(path, body || {}); if (okMsg) toast(okMsg, 'ok'); return true; } catch (err) { toast(err.message, 'error'); return false; }
  }
  function newStationName() {
    const name = $('#newStName').value.trim();
    if (!name) { toast('새 스테이션 이름을 입력하세요', 'error'); $('#newStName').focus(); }
    return name;
  }

  const ACTIONS = {
    tab(b) { tab = b.dataset.tab; renderOrders(); },
    newOrder: () => openOrder(),
    openSettings: () => openSettings(),
    openStations: () => openStations(),
    openWorker: () => openWorker(),
    toggleSound() {
      Sound.on = !Sound.on;
      Sound.unlock();
      updateSoundBtn();
      if (Sound.on) setTimeout(() => Sound.play('ok'), 60);
      toast(Sound.on ? '알림 소리를 켰습니다' : '알림 소리를 껐습니다');
    },
    fit() {   // 옮겨 봤으면 같은 방식으로 다시 맞춤, 아니면 작업 구역 ↔ 전체 맵
      if (mapView.userMoved || !mapView.canToggleFit) mapView.fit(mapView.fitMode);
      else mapView.fit(mapView.fitMode === 'work' ? 'map' : 'work');
    },
    pickInit() {
      const p = S.robot.pose;
      mapView.startPick({ mode: 'init', yaw0: p ? p.yaw : 0, label: '로봇이 실제로 있는 곳을 누른 채, 로봇이 바라보는 방향으로 끌었다 놓으세요' });
    },
    pickStation(b) {
      const st = stById[+b.dataset.sid];
      if (!st) return;
      const dlg = $('#dlgStations'), fromDlg = dlg.open;
      if (fromDlg) dlg.close();
      mapView.startPick({ mode: 'station', sid: st.id, name: st.name, yaw0: st.yaw, reopen: fromDlg,
        label: "'" + st.name + "' 자리를 누른 채 도착 방향으로 끌었다 놓으세요 (클릭만 하면 방향은 그대로)" });
    },
    addStMap() {
      const name = newStationName();
      if (!name) return;
      $('#dlgStations').close();
      mapView.startPick({ mode: 'new', name: name, kind: $('#newStKind').value, yaw0: 0, reopen: true,
        label: "새 스테이션 '" + name + "' 자리를 누른 채 도착 방향으로 끌었다 놓으세요" });
    },
    async addStRobot() {
      const name = newStationName();
      if (!name) return;
      if (await call('/api/stations', { name: name, kind: $('#newStKind').value }, "'" + name + "' 스테이션을 로봇 위치에 추가했습니다")) {
        $('#newStName').value = '';
        renderStations(true);
      }
    },
    cancelPick() {
      const k = mapView.pick;
      mapView.endPick();
      if (k && k.reopen) openStations();
    },
    speed(b) { call('/api/settings', { sim_time_scale: +b.dataset.v }); },
    applyMode: () => applyMode(),
    view: b => setView(b.dataset.view),
    openCheck: () => openCheck(),
    testSound() {
      if (!Sound.on) { Sound.on = true; updateSoundBtn(); }
      Sound.unlock();
      setTimeout(() => { Sound.play('alert'); renderCheck(); }, 80);
    },
    async prepare(b) {
      if (!(await confirmBox({ title: '시연 준비', message: '모든 오더와 작업 기록을 지우고, 샘플 오더를 새로 만든 뒤, 로봇을 대기 장소로 보냅니다. 스테이션과 설정은 그대로 둡니다. 진행할까요?', ok: '시연 준비', danger: true }))) return;
      b.disabled = true;
      try {
        const r = await api('/api/demo/prepare', {});
        toast('샘플 오더 ' + r.created + '건을 만들었습니다 · ' + r.home, 'ok');
        tab = 'live';
        if ($('#dlgCheck').open) loadCheck();
      } catch (err) { toast(err.message, 'error'); } finally { b.disabled = false; }
    },
  };

  document.addEventListener('click', async e => {
    const close = e.target.closest('[data-close]');
    if (close) { const d = close.closest('dialog'); if (d) d.close(); return; }
    if (e.target.closest('#mapPop a')) { hidePop(); return; }
    const b = e.target.closest('button[data-api], button[data-act]');
    if (!b || b.disabled) return;
    if (b.closest('#mapPop')) hidePop();
    if (b.dataset.act) { const f = ACTIONS[b.dataset.act]; if (f) f(b, e); return; }
    if (b.dataset.confirm && !(await confirmBox({ title: '확인', message: b.dataset.confirm, ok: b.dataset.danger ? '예, 진행합니다' : '확인', danger: !!b.dataset.danger }))) return;
    b.disabled = true;
    try {
      await api(b.dataset.api, b.dataset.body ? JSON.parse(b.dataset.body) : {});
      if (b.dataset.ok) toast(b.dataset.ok, 'ok');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      b.disabled = false;
      scheduleRender();
    }
  });

  document.addEventListener('change', async e => {
    const t = e.target;
    if (t.matches('select[data-prio]')) { call('/api/orders/' + t.dataset.prio + '/priority', { priority: +t.value }); return; }
    if (t.id === 'moveSel') {
      const v = t.value;
      t.value = '';
      if (v === 'pick') {
        const p = S.robot.pose;
        mapView.startPick({ mode: 'goto', yaw0: p ? p.yaw : 0, label: '로봇을 보낼 곳을 누른 채, 도착했을 때 바라볼 방향으로 끌었다 놓으세요' });
      } else if (+v) call('/api/robot/move', { station_id: +v });
      return;
    }
    if (t.id === 'autoToggle' || t.id === 'autoToggle2') {
      const v = t.checked;
      if (!(await call('/api/settings', { auto_mode: v }, v ? '자동 진행을 켰습니다' : '자동 진행을 껐습니다'))) t.checked = !v;
      return;
    }
    if (t.id === 'homeSel' || t.name === 'homeRadio') { call('/api/settings', { home_id: +t.value }, '대기 장소를 바꿨습니다'); return; }
    if (t.matches('#stRows [data-st]')) {
      const body = {};
      body[t.dataset.st] = t.value;
      if (!(await call('/api/stations/' + t.closest('tr').dataset.sid, body))) renderStations(true);
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (mapView.pick) { e.preventDefault(); ACTIONS.cancelPick(); }
      hidePop();
    }
  });
  document.addEventListener('pointerdown', e => {
    if (!e.target.closest('#mapPop') && e.target !== mapView.cv) hidePop();
  }, true);

  $('#orderForm').addEventListener('submit', async e => {
    e.preventDefault();
    const f = e.target.elements;
    const body = {
      material: f.material.value.trim(), qty: f.qty.value.trim(),
      src: +f.src.value || null, dst: +f.dst.value || null,
      priority: +f.priority.value || 2, due: f.due.value || null, note: f.note.value.trim(),
    };
    if (!body.material) { toast('자재명을 입력하세요', 'error'); f.material.focus(); return; }
    if (!body.src || !body.dst) { toast('출발지와 도착지를 고르세요', 'error'); return; }
    if (body.src === body.dst) { toast('출발지와 도착지가 같습니다', 'error'); return; }
    const sb = $('#orderSubmit');
    sb.disabled = true;
    try {
      const r = await api('/api/orders', body);
      $('#dlgOrder').close();
      toast('[' + r.code + '] ' + body.material + ' 오더를 등록했습니다', 'ok');
      tab = 'live';
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      sb.disabled = false;
    }
  });

  // ═════════════════════════ 시작 ═════════════════════════
  function initStatic() {
    $('#logo').innerHTML = icon('yard');
    $('#estopBtn').innerHTML = icon('octagon') + '비상정지';
    $('#settingsBtn').innerHTML = icon('sliders');
    $('#workerBtn').innerHTML = icon('qr') + '<span class="lbl-md">작업자 화면</span>';
    $('#viewMapBtn').innerHTML = icon('map') + '<span>작업장 지도</span>';
    $('#viewPlanBtn').innerHTML = icon('gantt') + '<span>운송 일정표</span>';
    $('#checkBtn').innerHTML = icon('checklist') + '<span class="lbl-lg">시연 점검</span>';
    $('#prepareBtn').innerHTML = icon('retry') + '시연 준비';
    $('#planLegend').innerHTML = '<span><i class="sw mv"></i>로봇 이동</span><span><i class="sw ld"></i>적치 (출발지)</span><span><i class="sw ul"></i>하역 (도착지)</span>' +
      '<span><i class="sw wt"></i>출발 승인 대기</span><span><i class="sw es"></i>예상 (흐린 색)</span><span><i class="dueg"></i>마감</span><span><i class="nowg"></i>지금</span>';
    $('#homeBtn').innerHTML = icon('home') + '<span class="lbl-md">대기 장소로</span>';
    $('#initBtn').innerHTML = icon('crosshair') + '<span class="lbl-md">초기 위치</span>';
    $('#stBtn').innerHTML = icon('pin') + '<span class="lbl-md">스테이션</span>';
    $('#fitBtn').innerHTML = icon('fit');
    $('#alertsTitle').innerHTML = icon('bell') + '알림';
    $('#ordersTitle').innerHTML = icon('list') + '운송 오더';
    $('#eventsTitle').innerHTML = icon('clock') + '작업 기록';
    $('#newOrderBtn').innerHTML = icon('plus') + '오더 등록';
    $('#offline').innerHTML = icon('wifiOff') + '관제 서버와 연결이 끊겼습니다 — 다시 연결하는 중…';
    $('#ofArrow').innerHTML = icon('arrow');
    $('#addStMapBtn').innerHTML = icon('pin') + '지도에서 지정해 추가';
    $('#addStRobotBtn').innerHTML = icon('robot') + '로봇 위치에 추가';
    $('#qrLink').innerHTML = icon('qr') + 'QR 코드 인쇄';
    $('#orderForm').noValidate = true;
    $$('[data-close]').forEach(b => { if (!b.textContent.trim()) b.innerHTML = icon('x'); });
    $('#legend').innerHTML = '<span><i class="dot pick"></i>출발지 (적치)</span><span><i class="dot drop"></i>도착지 (하역)</span>' +
      '<span><i class="st-g"></i>스테이션</span><span><i class="robot-g"></i>로봇</span><span><i class="path-g"></i>남은 경로</span>';
    updateSoundBtn();
    const tickClock = () => {
      const t = Y.now(), d = new Date(t * 1000);
      $('#clockT').textContent = hms(t);
      $('#clockD').textContent = (d.getMonth() + 1) + '월 ' + d.getDate() + '일 (' + '일월화수목금토'[d.getDay()] + ')';
    };
    tickClock();
    setInterval(tickClock, 1000);
  }

  initStatic();
  const mapView = new MapView($('#mapWrap'));
  mapView.onPick = async (k, x, y, yaw) => {
    if (k.mode === 'init') await call('/api/robot/initialpose', { x: x, y: y, yaw: yaw }, '로봇 초기 위치를 지정했습니다');
    else if (k.mode === 'goto') await call('/api/robot/goto', { x: x, y: y, yaw: yaw }, '고른 지점으로 이동합니다 — 도착하면 [스테이션] → [로봇 위치]로 스테이션을 저장할 수 있습니다');
    else if (k.mode === 'station') await call('/api/stations/' + k.sid, { x: x, y: y, yaw: yaw }, "'" + k.name + "' 위치를 지정했습니다");
    else if (k.mode === 'new' && await call('/api/stations', { name: k.name, kind: k.kind, x: x, y: y, yaw: yaw }, "'" + k.name + "' 스테이션을 추가했습니다")) {
      $('#newStName').value = '';
    }
    if (k.reopen) openStations();
  };
  mapView.onStationClick = showStationPop;
  setView(view);
  setInterval(() => { if (view === 'plan' && S) renderPlan(); }, 1000);
  new ResizeObserver(() => { if (view === 'plan' && S) renderPlan(); }).observe($('#planWrap'));
  $('#planScroll').addEventListener('mousemove', e => { planMouse = { x: e.clientX, y: e.clientY }; planHover(planMouse); });
  $('#planScroll').addEventListener('mouseleave', () => { planMouse = null; planHover(null); });
  $('#planScroll').addEventListener('scroll', () => { if (planMouse) planHover(planMouse); }, { passive: true });

  Y.stream({
    state(s) {
      S = s;
      Y.setServerTime(s.ts);
      stById = {};
      s.stations.forEach(x => { stById[x.id] = x; });
      checkNewAlerts();
      scheduleRender();
      if (!soundHintShown && Sound.on && !Sound.ready) {
        soundHintShown = true;
        setTimeout(() => { if (!Sound.ready) toast('알림 소리를 들으려면 화면을 한 번 클릭해 주세요'); }, 1500);
      }
    },
    pose(p) {
      P = p;
      mapView.setPose(p.pose);
      if (S) renderLive();
    },
    online(on) { $('#offline').classList.toggle('hidden', on); },
  });

  window.__yc = { get S() { return S; }, get P() { return P; }, mapView: mapView };   // 점검용
})();
