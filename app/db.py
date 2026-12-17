import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_lock = threading.Lock()


def secure_path(path, is_dir: bool = False) -> None:
    """Ограничить права доступа к файлам с секретами/данными."""
    try:
        if is_dir:
            os.chmod(path, 0o700)
        elif os.path.exists(path):
            os.chmod(path, 0o600)
    except OSError:
        pass

SCHEMA = """
CREATE TABLE IF NOT EXISTS subs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    url        TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    updated_at REAL,
    node_count INTEGER DEFAULT 0,
    enabled    INTEGER NOT NULL DEFAULT 1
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
    secure_path(config.DATA_DIR, is_dir=True)
    with _conn() as c:
        c.executescript(SCHEMA)
        columns = {row["name"] for row in c.execute("PRAGMA table_info(subs)")}
        if "enabled" not in columns:
            c.execute("ALTER TABLE subs ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
    for p in (
        config.DB_PATH,
        config.HWID_FILE,
        config.CORE_CONFIG,
        config.CORE_LOG,
        config.CORE_PID,
        config.ACCESS_LOG,
        config.TUN_CONFIG,
        config.TUN_LOG,
    ):
        secure_path(p)


@contextmanager
def _conn():
    c = sqlite3.connect(config.DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA busy_timeout=15000")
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
        execute(
            "UPDATE subs SET name = ?, updated_at = ?, enabled = 1 WHERE id = ?",
            (name, time.time(), existing[0]["id"]),
        )
        return existing[0]["id"]
    return execute("INSERT INTO subs(url, name, updated_at) VALUES (?, ?, ?)", (url, name, time.time()))


def list_subs() -> list[dict]:
    return query("SELECT * FROM subs ORDER BY id")


def set_sub_enabled(sub_id: int, enabled: bool) -> None:
    execute("UPDATE subs SET enabled = ? WHERE id = ?", (1 if enabled else 0, sub_id))


def delete_sub(sub_id: int) -> None:
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM nodes WHERE sub_id = ?", (sub_id,))
        conn.execute("DELETE FROM subs WHERE id = ?", (sub_id,))


def sub_exists(sub_id: int) -> bool:
    return bool(query("SELECT 1 FROM subs WHERE id = ?", (sub_id,)))


def replace_nodes(sub_id: int, nodes: list[dict]) -> int:
    now = time.time()
    with _lock, _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM nodes WHERE sub_id = ?", (sub_id,))
        taken = {row["tag"] for row in conn.execute("SELECT tag FROM nodes")}
        rows = []
        for node in nodes:
            base = tag = node["tag"]
            suffix = 2
            while tag in taken:
                tag = f"{base} #{suffix}"
                suffix += 1
            taken.add(tag)
            rows.append((sub_id, tag, node["protocol"], node["server"], node["port"],
                         json.dumps(node["outbound"], ensure_ascii=False), now))
        conn.executemany(
            "INSERT INTO nodes(sub_id, tag, protocol, server, port, outbound, added_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute("UPDATE subs SET node_count = ?, updated_at = ? WHERE id = ?", (len(rows), now, sub_id))
    secure_path(config.DB_PATH)
    return len(nodes)


def node_summaries() -> list[dict]:
    return query(
        """SELECT nodes.id, nodes.tag, nodes.protocol, nodes.server, nodes.port,
            nodes.sub_id, sample.ts AS measured_at, sample.ok, sample.delay_ms
        FROM nodes JOIN subs ON subs.id = nodes.sub_id AND subs.enabled = 1
        LEFT JOIN latency AS sample ON sample.id = (
            SELECT latest.id FROM latency AS latest WHERE latest.tag = nodes.tag
            ORDER BY latest.ts DESC, latest.id DESC LIMIT 1
        ) ORDER BY nodes.id"""
    )


def catalog_counts() -> dict:
    return query(
        """SELECT
            (SELECT COUNT(*) FROM nodes JOIN subs ON subs.id = nodes.sub_id WHERE subs.enabled = 1) AS nodes,
            (SELECT COUNT(*) FROM subs WHERE enabled = 1) AS subs"""
    )[0]


def list_nodes() -> list[dict]:
    rows = query(
        "SELECT nodes.* FROM nodes JOIN subs ON subs.id = nodes.sub_id WHERE subs.enabled = 1 ORDER BY nodes.id"
    )
    for r in rows:
        r["outbound"] = json.loads(r["outbound"])
    return rows


def list_node_tags() -> list[str]:
    return [
        r["tag"]
        for r in query(
            "SELECT nodes.tag FROM nodes JOIN subs ON subs.id = nodes.sub_id WHERE subs.enabled = 1 ORDER BY nodes.id"
        )
    ]


# --- metrics ---------------------------------------------------------------

def add_traffic(up: int, down: int) -> float:
    timestamp = time.time()
    execute("INSERT OR REPLACE INTO traffic(ts, up, down) VALUES (?, ?, ?)", (timestamp, up, down))
    return timestamp


def traffic_series(seconds: int = 1800) -> list[dict]:
    return query("SELECT ts, up, down FROM traffic WHERE ts >= ? ORDER BY ts", (time.time() - seconds,))


def bounded_traffic_series(seconds: int) -> list[dict]:
    cutoff = time.time() - seconds
    return query(
        """SELECT MAX(ts) AS ts, CAST(AVG(up) AS INTEGER) AS up, CAST(AVG(down) AS INTEGER) AS down
        FROM traffic WHERE ts >= ? GROUP BY CAST((ts - ?) / ? AS INTEGER) ORDER BY ts""",
        (cutoff, cutoff, max(2, seconds / 600)),
    )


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


def insert_conns(items: list[tuple]) -> None:
    executemany(
        "INSERT OR IGNORE INTO conns(id, started, dest, network, outbound, rule, up, down, closed) VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0)",
        items,
    )


def close_stale_conns(older_than: float = 120.0) -> None:
    now = time.time()
    execute("UPDATE conns SET closed = 1, closed_at = ? WHERE closed = 0 AND started < ?", (now, now - older_than))


def list_connections(limit: int = 100) -> list[dict]:
    return query("SELECT * FROM conns ORDER BY started DESC LIMIT ?", (limit,))


# --- events ----------------------------------------------------------------

def add_event(level: str, msg: str) -> None:
    execute("INSERT INTO events(ts, level, msg) VALUES (?, ?, ?)", (time.time(), level, msg))


def add_events(items: list[tuple[str, str]]) -> None:
    if not items:
        return
    now = time.time()
    executemany(
        "INSERT INTO events(ts, level, msg) VALUES (?, ?, ?)",
        [(now, level, msg) for level, msg in items],
    )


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


# --- retention -------------------------------------------------------------

def prune(days: int | None = None, vacuum: bool = False) -> dict:
    """Удалить старые события/соединения/метрики, чтобы БД не росла бесконечно."""
    days = days if days is not None else config.RETENTION_DAYS
    cutoff = time.time() - days * 86400
    deleted = {}
    with _lock, _conn() as c:
        for table, ts_col in (("events", "ts"), ("conns", "started"), ("traffic", "ts"), ("latency", "ts")):
            cur = c.execute(f"DELETE FROM {table} WHERE {ts_col} < ?", (cutoff,))
            deleted[table] = cur.rowcount or 0
        # не держим больше 2000 последних событий даже за короткое время
        c.execute(
            "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 2000)"
        )
        c.execute(
            "DELETE FROM conns WHERE id NOT IN (SELECT id FROM conns ORDER BY started DESC LIMIT 5000)"
        )
        c.execute("PRAGMA optimize")
    secure_path(config.DB_PATH)
    if vacuum:
        try:
            with _lock:
                c = sqlite3.connect(config.DB_PATH, timeout=15)
                try:
                    c.execute("VACUUM")
                finally:
                    c.close()
        except sqlite3.Error:
            pass
    return deleted
