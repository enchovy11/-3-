# -*- coding: utf-8 -*-
"""SQLite 저장소: 스테이션, 운송 오더, 이벤트 기록, 설정"""
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS stations(
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL,
    kind  TEXT NOT NULL DEFAULT 'warehouse',
    x     REAL NOT NULL DEFAULT 0,
    y     REAL NOT NULL DEFAULT 0,
    yaw   REAL NOT NULL DEFAULT 0,
    sort  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders(
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT,
    material    TEXT,
    qty         TEXT,
    src         INTEGER,
    dst         INTEGER,
    priority    INTEGER DEFAULT 2,
    due_ts      REAL,
    note        TEXT,
    status      TEXT,
    issue       TEXT,
    created_ts  REAL,
    started_ts  REAL,     -- 운송 시작(출발지로 출발)
    pickup_ts   REAL,     -- 출발지 도착(적치 시작)
    loaded_ts   REAL,     -- 적치 완료 보고
    departed_ts REAL,     -- 목적지로 출발
    dropoff_ts  REAL,     -- 목적지 도착(하역 시작)
    done_ts     REAL,     -- 하역 완료 / 취소
    updated_ts  REAL
);
CREATE TABLE IF NOT EXISTS events(
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL,
    order_id INTEGER,
    actor    TEXT,
    kind     TEXT,
    message  TEXT
);
CREATE TABLE IF NOT EXISTS settings(
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


class DB(object):
    """모든 호출은 Core.lock 안에서 이뤄지므로 연결 하나를 공유함"""

    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def all(self, sql, args=()):
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    def run(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur.lastrowid

    def get(self, key, default=None):
        r = self.one('SELECT value FROM settings WHERE key=?', (key,))
        if r is None:
            return default
        try:
            return json.loads(r['value'])
        except ValueError:
            return default

    def set(self, key, value):
        self.run('INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)',
                 (key, json.dumps(value, ensure_ascii=False)))
