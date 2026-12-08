# -*- coding: utf-8 -*-
"""
맵 처리
  - ROS map_server 형식(.yaml + .pgm) 읽기
  - 관제 화면용 PNG 만들기 (알려진 영역만 잘라서)
  - 가상 로봇용 경로 계획 (A*, 벽에서 약간 띄움)
  - 개발/리허설용 가상 조선소 맵 생성
"""
from __future__ import division

import collections
import heapq
import io
import math
import os
import re
import struct
import zlib

UNKNOWN, FREE, OCC = 0, 1, 2
# 화면 색: 미지 / 빈 공간 / 벽·장애물 (어두운 관제 화면용)
PALETTE = [(14, 19, 26), (30, 41, 54), (150, 170, 192)]


# ───────────────────────── 파일 읽기 ─────────────────────────
def _parse_yaml(path):
    """map_server yaml 은 단순한 key: value 형식이라 직접 읽음 (PyYAML 불필요)"""
    out = {}
    with io.open(path, encoding='utf-8-sig') as f:
        for line in f:
            if ':' not in line or line.lstrip().startswith('#'):
                continue
            k, v = line.split(':', 1)
            out[k.strip()] = v.split(' #', 1)[0].strip().strip('\'"')
    return out


def _read_pgm(path):
    with open(path, 'rb') as f:
        data = f.read()
    tokens, i, n = [], 0, len(data)
    while len(tokens) < 4 and i < n:
        c = data[i:i + 1]
        if c.isspace():
            i += 1
        elif c == b'#':
            while i < n and data[i:i + 1] not in (b'\n', b'\r'):
                i += 1
        else:
            j = i
            while j < n and not data[j:j + 1].isspace():
                j += 1
            tokens.append(data[i:j])
            i = j
    if len(tokens) < 4:
        raise ValueError('PGM 헤더를 읽을 수 없습니다: %s' % path)
    magic = tokens[0]
    w, h, maxval = int(tokens[1]), int(tokens[2]), int(tokens[3])
    i += 1  # 헤더 뒤 공백 한 칸
    if magic == b'P5':
        if maxval < 256:
            pix = bytearray(data[i:i + w * h])
        else:  # 16bit → 상위 바이트
            pix = bytearray(data[i:i + 2 * w * h][0::2])
            maxval >>= 8
    elif magic == b'P2':
        pix = bytearray(int(v) for v in data[i:].split()[:w * h])
    else:
        raise ValueError('지원하지 않는 PGM 형식입니다: %r' % magic)
    if len(pix) < w * h:
        raise ValueError('PGM 데이터가 잘렸습니다: %s' % path)
    if maxval and maxval != 255:
        pix = bytearray(min(255, v * 255 // maxval) for v in pix)
    return w, h, bytes(pix)


def _png_palette(w, h, raw, palette):
    """팔레트 PNG (raw: 행마다 필터 바이트 0 + 픽셀 인덱스)"""
    def chunk(tag, body):
        return (struct.pack('>I', len(body)) + tag + body +
                struct.pack('>I', zlib.crc32(tag + body) & 0xffffffff))
    plte = b''.join(struct.pack('BBB', *c) for c in palette)
    return (b'\x89PNG\r\n\x1a\n' +
            chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 3, 0, 0, 0)) +
            chunk(b'PLTE', plte) +
            chunk(b'IDAT', zlib.compress(raw, 9)) +
            chunk(b'IEND', b''))


# ───────────────────────── 경로 길이 ─────────────────────────
def path_length(pts):
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1))


def remaining_along(path, x, y):
    """로봇(x,y)에서 경로 끝까지 남은 거리. 로봇에서 가장 가까운 경로 위 지점부터 계산."""
    if not path:
        return None
    best_d = math.hypot(path[0][0] - x, path[0][1] - y)
    best_next, best_p = 0, path[0]
    for i in range(len(path) - 1):
        ax, ay = path[i]
        bx, by = path[i + 1]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / l2))
        px, py = ax + t * dx, ay + t * dy
        d = math.hypot(x - px, y - py)
        if d < best_d:
            best_d, best_next, best_p = d, i + 1, (px, py)
    rem = best_d
    if best_next < len(path):
        rem += math.hypot(path[best_next][0] - best_p[0], path[best_next][1] - best_p[1])
        rem += path_length(path[best_next:])
    return rem


# ───────────────────────── A* ─────────────────────────
_NB = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
       (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142))


def _astar(blocked, gw, gh, s, g):
    if s == g:
        return [s]
    gx, gy = g % gw, g // gw

    def h(c):
        dx, dy = abs(c % gw - gx), abs(c // gw - gy)
        return dx + dy - 0.5858 * min(dx, dy)

    openh = [(h(s), 0.0, s)]
    came = {s: None}
    cost = {s: 0.0}
    while openh:
        _, cg, cur = heapq.heappop(openh)
        if cur == g:
            break
        if cg > cost.get(cur, 1e18):
            continue
        cx, cy = cur % gw, cur // gw
        for dx, dy, w in _NB:
            nx, ny = cx + dx, cy + dy
            if nx < 0 or ny < 0 or nx >= gw or ny >= gh:
                continue
            n = ny * gw + nx
            if blocked[n]:
                continue
            if dx and dy and (blocked[cy * gw + nx] or blocked[ny * gw + cx]):
                continue  # 모서리 가로지르기 금지
            ng = cg + w
            if ng < cost.get(n, 1e18):
                cost[n] = ng
                came[n] = cur
                heapq.heappush(openh, (ng + h(n), ng, n))
    if g not in came:
        return None
    out, c = [], g
    while c is not None:
        out.append(c)
        c = came[c]
    out.reverse()
    return out


def _los(blocked, gw, a, b):
    """두 셀 사이 직선이 막혔는지 (Bresenham)"""
    x0, y0, x1, y1 = a % gw, a // gw, b % gw, b // gw
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x1 > x0 else -1), (1 if y1 > y0 else -1)
    err, x, y = dx - dy, x0, y0
    while True:
        if blocked[y * gw + x]:
            return False
        if x == x1 and y == y1:
            return True
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy


def _smooth(blocked, gw, cells):
    out, i, n = [cells[0]], 0, len(cells)
    while i < n - 1:
        j = i + 1
        while j + 1 < n and _los(blocked, gw, cells[i], cells[j + 1]):
            j += 1
        out.append(cells[j])
        i = j
    return out


# ───────────────────────── 맵 ─────────────────────────
class MapData(object):
    def __init__(self, yaml_path):
        meta = _parse_yaml(yaml_path)
        img = meta.get('image', '')
        if not os.path.isabs(img):
            img = os.path.join(os.path.dirname(os.path.abspath(yaml_path)), img)
        if not os.path.exists(img):  # 다른 PC 에서 만든 yaml 의 절대 경로 대비
            img = os.path.join(os.path.dirname(os.path.abspath(yaml_path)), os.path.basename(img.replace('\\', '/')))
        self.name = os.path.splitext(os.path.basename(yaml_path))[0]
        self.yaml_path = yaml_path
        self.res = float(meta.get('resolution', 0.05))
        nums = [float(v) for v in re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', meta.get('origin', '0 0 0'))]
        self.ox, self.oy = (nums + [0.0, 0.0])[:2]
        negate = int(float(meta.get('negate', 0)))
        occ_t = float(meta.get('occupied_thresh', 0.65))
        free_t = float(meta.get('free_thresh', 0.196))
        self.w, self.h, pix = _read_pgm(img)
        table = bytearray(256)
        for v in range(256):
            p = (v / 255.0) if negate else ((255 - v) / 255.0)
            table[v] = OCC if p > occ_t else (FREE if p < free_t else UNKNOWN)
        self.cls = pix.translate(bytes(table))
        self.crop = self._find_crop(int(round(0.5 / self.res)))
        self._png = None
        self._grid = None
        self._grid_key = None

    def _find_crop(self, margin):
        w, h, cls = self.w, self.h, self.cls
        top = bottom = None
        left, right = w, -1
        zero = b'\x00'
        for r in range(h):
            row = cls[r * w:(r + 1) * w]
            s = row.lstrip(zero)
            if not s:
                continue
            left = min(left, w - len(s))
            right = max(right, len(row.rstrip(zero)) - 1)
            if top is None:
                top = r
            bottom = r
        if top is None:
            return (0, 0, w, h)
        x0, y0 = max(0, left - margin), max(0, top - margin)
        x1, y1 = min(w - 1, right + margin), min(h - 1, bottom + margin)
        return (x0, y0, x1 - x0 + 1, y1 - y0 + 1)

    def meta(self):
        return {'name': self.name, 'width': self.w, 'height': self.h, 'resolution': self.res,
                'origin': [self.ox, self.oy], 'crop': list(self.crop)}

    def png(self):
        if self._png is None:
            x0, y0, cw, ch = self.crop
            raw = bytearray()
            for r in range(y0, y0 + ch):
                raw.append(0)
                raw.extend(self.cls[r * self.w + x0:r * self.w + x0 + cw])
            self._png = _png_palette(cw, ch, bytes(raw), PALETTE)
        return self._png

    def center(self):
        x0, y0, cw, ch = self.crop
        return (self.ox + (x0 + cw / 2.0) * self.res, self.oy + (self.h - (y0 + ch / 2.0)) * self.res)

    def spot(self, x, y, radius=0.15):
        """스테이션 자리 점검: ('outside'|'occupied'|'unknown'|'tight'|'ok', 가장 가까운 장애물까지 거리 m 또는 None)
        move_base 는 벽에 붙은 목표(로봇 반지름 안에 장애물)를 거부하므로 radius 안의 장애물을 봄"""
        col = int(math.floor((x - self.ox) / self.res))
        row = int(math.floor(self.h - (y - self.oy) / self.res))
        if not (0 <= col < self.w and 0 <= row < self.h):
            return ('outside', None)
        v = self.cls[row * self.w + col]
        if v == OCC:
            return ('occupied', 0.0)
        if v == UNKNOWN:
            return ('unknown', None)
        n = int(math.ceil(radius / self.res))
        best = None
        for dr in range(-n, n + 1):
            r = row + dr
            if not 0 <= r < self.h:
                continue
            base = r * self.w
            for dc in range(-n, n + 1):
                c = col + dc
                if 0 <= c < self.w and self.cls[base + c] == OCC:
                    d = math.hypot(dr, dc) * self.res
                    if d <= radius and (best is None or d < best):
                        best = d
        return ('tight', round(best, 2)) if best is not None else ('ok', None)

    # ── 경로 계획 ──
    def plan(self, sx, sy, gx, gy, cell_m=0.1, inflate_m=0.15):
        """(sx,sy) → (gx,gy) 경로점 목록 (시작점 제외). 못 찾으면 None"""
        key = (cell_m, inflate_m)
        if self._grid is None or self._grid_key != key:
            self._build_grid(cell_m, inflate_m)
            self._grid_key = key
        f, gw, gh, blocked = self._grid
        s = self._nearest_free(self._to_cell(sx, sy))
        g = self._nearest_free(self._to_cell(gx, gy))
        if s is None or g is None:
            return None
        cells = _astar(blocked, gw, gh, s, g)
        if cells is None:
            return None
        cells = _smooth(blocked, gw, cells)
        pts = [self._cell_xy(c) for c in cells[1:]]
        if pts:
            pts[-1] = (gx, gy)
        else:
            pts = [(gx, gy)]
        return pts

    def _build_grid(self, cell_m, inflate_m):
        f = max(1, int(round(cell_m / self.res)))
        x0, y0, cw, ch = self.crop
        gw, gh = (cw + f - 1) // f, (ch + f - 1) // f
        blocked = bytearray(gw * gh)
        w, cls = self.w, self.cls
        full = bytes(bytearray([FREE])) * cw
        for py in range(ch):
            base = (y0 + py) * w + x0
            row = cls[base:base + cw]
            if row == full:
                continue
            gyb = (py // f) * gw
            for px in range(cw):
                if row[px] != FREE:
                    blocked[gyb + px // f] = 1
        r = int(math.ceil(inflate_m / (f * self.res) - 1e-9))
        if r > 0:
            offs = [(dx, dy) for dy in range(-r, r + 1) for dx in range(-r, r + 1)
                    if 0 < dx * dx + dy * dy <= r * r]
            src = bytes(blocked)
            for c in range(gw * gh):
                if not src[c]:
                    continue
                cx, cy = c % gw, c // gw
                edge = False  # 빈칸과 맞닿은 경계 셀만 부풀림
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < gw and 0 <= ny < gh and not src[ny * gw + nx]:
                        edge = True
                        break
                if not edge:
                    continue
                for dx, dy in offs:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < gw and 0 <= ny < gh:
                        blocked[ny * gw + nx] = 1
        self._grid = (f, gw, gh, blocked)

    def _to_cell(self, x, y):
        f, gw, gh, _ = self._grid
        x0, y0, _, _ = self.crop
        px = (x - self.ox) / self.res - x0
        py = (self.h - (y - self.oy) / self.res) - y0
        cx = min(gw - 1, max(0, int(px // f)))
        cy = min(gh - 1, max(0, int(py // f)))
        return cy * gw + cx

    def _cell_xy(self, c):
        f, gw, _, _ = self._grid
        x0, y0, _, _ = self.crop
        px = x0 + (c % gw + 0.5) * f
        py = y0 + (c // gw + 0.5) * f
        return (self.ox + px * self.res, self.oy + (self.h - py) * self.res)

    def _nearest_free(self, c):
        f, gw, gh, blocked = self._grid
        if not blocked[c]:
            return c
        seen = {c}
        q = collections.deque([c])
        while q and len(seen) < 40000:
            cur = q.popleft()
            cx, cy = cur % gw, cur // gw
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < gw and 0 <= ny < gh:
                    n = ny * gw + nx
                    if n not in seen:
                        if not blocked[n]:
                            return n
                        seen.add(n)
                        q.append(n)
        return None


# ───────────────────────── 가상 조선소 맵 ─────────────────────────
DEMO_NAME = 'demo_shipyard'
# 10m x 7m 공장 (x 0~10, y 0~7)
DEMO_OBSTACLES = [
    (4.2, 2.6, 5.8, 4.4),      # 블록 적치대
    (3.3, 5.2, 3.45, 7.0),     # 칸막이: 자재창고 A | 절단장
    (6.6, 5.2, 6.75, 7.0),     # 칸막이: 절단장 | 블록 조립장
    (3.3, 0.0, 3.45, 1.6),     # 칸막이: 자재창고 B | 출하장
    (8.2, 2.45, 10.0, 2.6),    # 도장장 칸막이 (x 6.75~8.2 는 통로)
    (1.45, 3.35, 1.75, 3.65),  # 기둥
    (7.75, 3.35, 8.05, 3.65),  # 기둥
]
DEMO_STATIONS = [
    # (이름, 종류, x, y, 바라보는 방향[도])
    (u'자재창고 A', 'warehouse', 1.0, 5.8, 0),
    (u'자재창고 B', 'warehouse', 1.0, 1.2, 0),
    (u'절단장', 'cutting', 5.0, 6.1, -90),
    (u'블록 조립장', 'assembly', 9.0, 5.8, 180),
    (u'도장장', 'painting', 9.0, 1.2, 180),
    (u'출하장', 'shipping', 6.6, 0.8, 90),
    (u'대기 장소', 'home', 2.5, 3.5, 0),
]


def make_demo_map(dir_):
    yaml_path = os.path.join(dir_, DEMO_NAME + '.yaml')
    if os.path.exists(yaml_path):
        return yaml_path
    if not os.path.isdir(dir_):
        os.makedirs(dir_)
    res, ox, oy, W, H = 0.05, -0.5, -0.5, 220, 160
    pix = bytearray([205]) * (W * H)

    def fill(x0, y0, x1, y1, v):
        c0 = max(0, int(round((x0 - ox) / res)))
        c1 = min(W, int(round((x1 - ox) / res)))
        r0 = max(0, int(round(H - (y1 - oy) / res)))
        r1 = min(H, int(round(H - (y0 - oy) / res)))
        for r in range(r0, r1):
            pix[r * W + c0:r * W + c1] = bytearray([v]) * (c1 - c0)

    fill(0, 0, 10, 7, 254)
    walls = [(-0.15, -0.15, 10.15, 0), (-0.15, 7, 10.15, 7.15), (-0.15, -0.15, 0, 7.15), (10, -0.15, 10.15, 7.15)]
    for rect in walls + DEMO_OBSTACLES:
        fill(rect[0], rect[1], rect[2], rect[3], 0)
    with open(os.path.join(dir_, DEMO_NAME + '.pgm'), 'wb') as f:
        f.write(b'P5\n# demo shipyard (yard control)\n%d %d\n255\n' % (W, H))
        f.write(bytes(pix))
    with io.open(yaml_path, 'w', encoding='utf-8') as f:
        f.write(u'image: %s.pgm\nresolution: %.6f\norigin: [%.6f, %.6f, 0.000000]\n'
                u'negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n' % (DEMO_NAME, res, ox, oy))
    return yaml_path
