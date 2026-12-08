/* QR 인쇄 페이지: 스테이션마다 작업자 화면으로 바로 들어가는 QR 코드 (A4 한 장에 6개) */
'use strict';
(function () {
  const Y = window.YC;
  const { $, esc, icon, api, toast } = Y;
  const STORE = 'yc.qrip';
  const PER_PAGE = 6;
  let info = null, S = null;

  const isLocal = h => h === 'localhost' || h === '[::1]' || /^127\./.test(h);
  const noNet = h => isLocal(h) || /^169\.254\./.test(h);

  /* 휴대폰이 접속할 노트북 주소 후보: 지금 이 페이지를 연 주소(localhost 제외) → 서버가 알려준 주소 */
  function hosts() {
    const list = [];
    const add = h => { if (h && list.indexOf(h) < 0) list.push(h); };
    if (!isLocal(location.hostname)) add(location.hostname);
    (info ? info.ips : []).forEach(add);
    if (!list.length) add(location.hostname || '127.0.0.1');
    return list;
  }
  function base() {
    const port = info ? +info.port : (+location.port || 80);
    return 'http://' + $('#qIp').value + (port === 80 ? '' : ':' + port);
  }

  /* QR 코드 → SVG (오류 정정 M, 둘레 여백 4칸, 가로로 이어진 칸은 한 사각형으로) */
  function qrSVG(text) {
    const q = qrcode(0, 'M');
    q.addData(text);
    q.make();
    const n = q.getModuleCount(), pad = 4, size = n + pad * 2;
    let d = '';
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n;) {
        if (!q.isDark(r, c)) { c++; continue; }
        let e = c + 1;
        while (e < n && q.isDark(r, e)) e++;
        d += 'M' + (c + pad) + ' ' + (r + pad) + 'h' + (e - c) + 'v1h' + (c - e) + 'z';
        c = e;
      }
    }
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + size + ' ' + size + '" shape-rendering="crispEdges" role="img" aria-label="QR 코드: ' +
      esc(text) + '"><rect width="' + size + '" height="' + size + '" fill="#fff"/><path d="' + d + '" fill="#000"/></svg>';
  }

  function card(c) {
    const url = base() + c.path;
    return '<article class="q-card" data-url="' + esc(url) + '">' +
      '<div class="q-top">' + icon('user') + '조선소 자재 운송 · 작업자 화면</div>' +
      '<h2 class="q-name' + (c.title.length > 9 ? ' long' : '') + '">' + esc(c.title) + '</h2>' +
      (c.kind && c.kind !== c.title ? '<span class="q-kind">' + esc(c.kind) + '</span>' : '') +
      '<div class="q-code">' + qrSVG(url) + '</div>' +
      '<div class="q-how">휴대폰 카메라로 QR을 비추세요</div>' +
      '<a class="q-url" href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(url) + '</a>' +
      '<div class="q-wifi">' + icon('wifi') + '관제 노트북과 같은 Wi-Fi에서 열립니다</div>' +
      '</article>';
  }

  function render() {
    if (!S) return;
    const withHome = $('#qHome').checked;
    const sts = S.stations.filter(s => withHome || s.kind !== 'home');
    const cards = sts.map(s => ({ title: s.name, kind: S.labels.kind[s.kind] || '스테이션', path: '/worker?station=' + s.id }));
    cards.push({ title: '작업자 화면', kind: '스테이션을 직접 고르는 화면', path: '/worker' });
    let html = '';
    for (let i = 0; i < cards.length; i += PER_PAGE) {
      html += '<section class="q-page">' + cards.slice(i, i + PER_PAGE).map(card).join('') + '</section>';
    }
    $('#qCards').innerHTML = html;

    const h = $('#qIp').value;
    const warn = noNet(h)
      ? icon('alert') + '<span><b>' + esc(h) + '</b> 주소로는 휴대폰에서 접속할 수 없습니다. 노트북을 Wi-Fi에 연결한 뒤 이 페이지를 새로 고침하세요.</span>'
      : !sts.filter(s => s.kind !== 'home').length
        ? icon('alert') + '<span>등록된 작업 스테이션이 없습니다. 관리자 화면 [스테이션]에서 먼저 추가하세요.</span>' : '';
    $('#qWarn').innerHTML = warn;
    $('#qWarn').classList.toggle('hidden', !warn);
    const pages = Math.ceil(cards.length / PER_PAGE);
    $('#qInfo').innerHTML = icon('qr') + '<span>QR 코드 ' + cards.length + '개 · A4 ' + pages + '장. QR에는 노트북 주소 <b>' + esc(base()) +
      '</b> 가 들어갑니다. 다른 Wi-Fi로 바꾸는 등 노트북 주소가 바뀌면 다시 인쇄하세요.' +
      (hosts().length > 1 ? ' 주소가 여러 개면 노트북의 Wi-Fi 주소(명령 프롬프트 <b>ipconfig</b> 의 Wi-Fi IPv4 주소)를 고르세요.' : '') +
      ' 인쇄 창에서 용지 A4, 배율 100%(기본값)로 인쇄합니다.</span>';
  }

  function fillHosts() {
    const list = hosts(), sel = $('#qIp');
    let saved = null;
    try { saved = localStorage.getItem(STORE); } catch (e) { /* 무시 */ }
    sel.innerHTML = list.map(h => '<option value="' + esc(h) + '">' + esc(h) + (noNet(h) ? ' (네트워크 없음)' : '') + '</option>').join('');
    sel.value = list.indexOf(saved) >= 0 ? saved : (list.find(h => !noNet(h)) || list[0]);
  }

  $('#qLogo').innerHTML = icon('qr');
  $('#qBack').innerHTML = icon('monitor') + '관리자 화면';
  $('#qPrint').innerHTML = icon('print') + '인쇄하기';
  $('#qPrint').addEventListener('click', () => window.print());
  $('#qIp').addEventListener('change', () => {
    try { localStorage.setItem(STORE, $('#qIp').value); } catch (e) { /* 무시 */ }
    render();
  });
  $('#qHome').addEventListener('change', render);

  Promise.all([api('/api/info').catch(() => null), api('/api/state')]).then(r => {
    info = r[0];
    S = r[1];
    fillHosts();
    render();
  }).catch(err => {
    $('#qCards').innerHTML = '<div class="q-loading">' + esc(err.message) + '</div>';
    toast(err.message, 'error');
  });
})();
