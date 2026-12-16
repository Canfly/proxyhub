import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS subs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    url        TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    updated_at REAL,
    node_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS nodes (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id   INTEGER,
    tag      TEXT NOT NULL,
    protocol TEXT,
    server   TEXT,
    port     INTEGER,
    outbound TEXT NOT NULL,
    added_at REAL,
    UNIQUE(sub_id, tag)
);

CREATE TABLE IF NOT EXISTS traffic (
    ts   REAL PRIMARY KEY,
    up   INTEGER,
    down INTEGER
);

CREATE TABLE IF NOT EXISTS latency (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL,
    tag      TEXT,
    delay_ms INTEGER,
    ok       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_latency_tag_ts ON latency(tag, ts);

CREATE TABLE IF NOT EXISTS conns (
    id        TEXT PRIMARY KEY,
    started   REAL,
    dest      TEXT,
    network   TEXT,
    outbound  TEXT,
    rule      TEXT,
    up        INTEGER DEFAULT 0,
    down      INTEGER DEFAULT 0,
    closed    INTEGER DEFAULT 0,
    closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_conns_started ON conns(started);

CREATE TABLE IF NOT EXISTS events (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL,
    level TEXT,
    msg   TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _conn() as c:
        c.executescript(SCHEMA)


@contextmanager
def _conn():
    c = sqlite3.connect(config.DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def query(sql: str, args: tuple = ()) -> list[dict]:
    with _lock, _conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql: str, args: tuple = ()) -> int:
    with _lock, _conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid or 0


def executemany(sql: str, rows: list[tuple]) -> None:
    if not rows:
        return
    with _lock, _conn() as c:
        c.executemany(sql, rows)


# --- subscriptions ---------------------------------------------------------

def upsert_sub(url: str, name: str) -> int:
    existing = query("SELECT id FROM subs WHERE url = ?", (url,))
    if existing:
        execute("UPDATE subs SET name = ?, updated_at = ? WHERE id = ?", (name, time.time(), existing[0]["id"]))
        return existing[0]["id"]
    return execute("INSERT INTO subs(url, name, updated_at) VALUES (?, ?, ?)", (url, name, time.time()))


def list_subs() -> list[dict]:
    return query("SELECT * FROM subs ORDER BY id")


def delete_sub(sub_id: int) -> None:
    execute("DELETE FROM nodes WHERE sub_id = ?", (sub_id,))
    execute("DELETE FROM subs WHERE id = ?", (sub_id,))


def replace_nodes(sub_id: int, nodes: list[dict]) -> int:
    execute("DELETE FROM nodes WHERE sub_id = ?", (sub_id,))
    # на случай одинаковых тегов в одной подписке
    unique: dict[str, dict] = {}
    for n in nodes:
        tag = n["tag"]
        base, i = tag, 2
        while tag in unique:
            tag = f"{base} #{i}"
            i += 1
        if tag != n["tag"]:
            n = {**n, "tag": tag}
        unique[tag] = n
    nodes = list(unique.values())
    now = time.time()
    executemany(
        "INSERT INTO nodes(sub_id, tag, protocol, server, port, outbound, added_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (sub_id, n["tag"], n["protocol"], n["server"], n["port"], json.dumps(n["outbound"], ensure_ascii=False), now)
            for n in nodes
        ],
    )
    execute("UPDATE subs SET node_count = ?, updated_at = ? WHERE id = ?", (len(nodes), now, sub_id))
    return len(nodes)


def list_nodes() -> list[dict]:
    rows = query("SELECT * FROM nodes ORDER BY id")
    for r in rows:
        r["outbound"] = json.loads(r["outbound"])
    return rows


# --- metrics ---------------------------------------------------------------

def add_traffic(up: int, down: int) -> None:
    execute("INSERT OR REPLACE INTO traffic(ts, up, down) VALUES (?, ?, ?)", (time.time(), up, down))


def traffic_series(seconds: int = 1800) -> list[dict]:
    return query("SELECT ts, up, down FROM traffic WHERE ts >= ? ORDER BY ts", (time.time() - seconds,))


def add_latency(tag: str, delay_ms: int | None, ok: bool) -> None:
    execute("INSERT INTO latency(ts, tag, delay_ms, ok) VALUES (?, ?, ?, ?)", (time.time(), tag, delay_ms, 1 if ok else 0))


def latency_latest() -> dict[str, dict]:
    rows = query(
        """
        SELECT l.tag, l.delay_ms, l.ok, l.ts
        FROM latency l
        JOIN (SELECT tag, MAX(ts) AS mts FROM latency GROUP BY tag) m
          ON m.tag = l.tag AND m.mts = l.ts
        """
    )
    return {r["tag"]: r for r in rows}


def latency_history(tag: str, seconds: int = 3600) -> list[dict]:
    return query("SELECT ts, delay_ms, ok FROM latency WHERE tag = ? AND ts >= ? ORDER BY ts", (tag, time.time() - seconds))


# --- connections -----------------------------------------------------------

def sync_connections(items: list[dict]) -> None:
    now = time.time()
    seen = []
    rows = []
    for it in items:
        cid = it.get("id")
        if not cid:
            continue
        seen.append(cid)
        meta = it.get("metadata") or {}
        rows.append((
            cid,
            float(it.get("start") or now),
            f'{meta.get("host") or meta.get("destinationIP") or "?"}:{meta.get("destinationPort") or ""}'.rstrip(":"),
            meta.get("network") or "",
            it.get("chains", [""])[0] if it.get("chains") else "",
            it.get("rule") or "",
            int(it.get("upload") or 0),
            int(it.get("download") or 0),
        ))
    executemany(
        """
        INSERT INTO conns(id, started, dest, network, outbound, rule, up, down, closed)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
        ON CONFLICT(id) DO UPDATE SET up = excluded.up, down = excluded.down, closed = 0
        """,
        rows,
    )
    if seen:
        placeholders = ",".join("?" * len(seen))
        execute(
            f"UPDATE conns SET closed = 1, closed_at = ? WHERE closed = 0 AND id NOT IN ({placeholders})",
            (now, *seen),
        )
    else:
        execute("UPDATE conns SET closed = 1, closed_at = ? WHERE closed = 0", (now,))


def insert_conn(cid: str, started: float, dest: str, network: str, outbound: str, inbound: str) -> None:
    execute(
        "INSERT OR IGNORE INTO conns(id, started, dest, network, outbound, rule, up, down, closed) VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0)",
        (cid, started, dest, network, outbound, inbound),
    )


def close_stale_conns(older_than: float = 120.0) -> None:
    now = time.time()
    execute("UPDATE conns SET closed = 1, closed_at = ? WHERE closed = 0 AND started < ?", (now, now - older_than))


def list_connections(limit: int = 100) -> list[dict]:
    return query("SELECT * FROM conns ORDER BY started DESC LIMIT ?", (limit,))


# --- events ----------------------------------------------------------------

def add_event(level: str, msg: str) -> None:
    execute("INSERT INTO events(ts, level, msg) VALUES (?, ?, ?)", (time.time(), level, msg))


def list_events(limit: int = 200, level: str | None = None) -> list[dict]:
    if level:
        return query("SELECT * FROM events WHERE level = ? ORDER BY id DESC LIMIT ?", (level, limit))
    return query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))


# --- settings --------------------------------------------------------------

def get_setting(key: str, default: str = "") -> str:
    rows = query("SELECT value FROM settings WHERE key = ?", (key,))
    return rows[0]["value"] if rows else default


def set_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
