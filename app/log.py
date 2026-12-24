"""Request log: one row per request to a priced endpoint.

This is the research dataset. Every 402 quote is recorded, whether or not it
was paid, together with the query the agent sent and the price it was quoted.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any

_DB_PATH = os.environ.get("FAIRTOLL_DB", "data/fairtoll.sqlite")
_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id          TEXT PRIMARY KEY,
    ts          REAL NOT NULL,            -- unix seconds, request arrival
    endpoint    TEXT NOT NULL,            -- route key, e.g. "GET /v1/weather"
    path        TEXT NOT NULL,
    query       TEXT,                     -- JSON of query params (the request content)
    price_usd   REAL,                     -- price quoted on this request
    price_arm   TEXT,                     -- pricing policy / experimental arm label
    outcome     TEXT NOT NULL,            -- quoted | paid | settle_failed | verify_failed | error | free
    status      INTEGER,                  -- HTTP status returned
    payer       TEXT,                     -- payer address, if paid
    tx          TEXT,                     -- settlement tx hash, if any
    network     TEXT,
    amount_atomic TEXT,                   -- settled amount, atomic units
    user_agent  TEXT,
    ip_hash     TEXT,                     -- sha256 of client IP, salted; never the IP
    had_payment_header INTEGER,           -- 1 if the request carried a payment
    latency_ms  REAL,
    quote_key   TEXT                      -- same for a quote and its paid retry
);
CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(ts);
CREATE INDEX IF NOT EXISTS idx_requests_endpoint ON requests(endpoint);
"""


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(_DB_PATH) or ".", exist_ok=True)
    c = sqlite3.connect(_DB_PATH, check_same_thread=False)
    c.execute("PRAGMA journal_mode=WAL")
    return c


_db = _conn()
with _lock:
    _db.executescript(_SCHEMA)
    try:
        _db.execute("ALTER TABLE requests ADD COLUMN quote_key TEXT")
    except sqlite3.OperationalError:
        pass  # column exists

_SALT = os.environ.get("FAIRTOLL_IP_SALT", "fairtoll-default-salt")


def ip_hash(ip: str | None) -> str | None:
    if not ip:
        return None
    return hashlib.sha256((_SALT + ip).encode()).hexdigest()[:24]


def new_id() -> str:
    return uuid.uuid4().hex


def insert(row: dict[str, Any]) -> None:
    cols = ",".join(row.keys())
    qs = ",".join("?" for _ in row)
    with _lock:
        _db.execute(f"INSERT INTO requests ({cols}) VALUES ({qs})", list(row.values()))
        _db.commit()


def update(req_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock:
        _db.execute(f"UPDATE requests SET {sets} WHERE id=?", [*fields.values(), req_id])
        _db.commit()


def update_if_outcome(req_id: str, current_outcome: str, **fields: Any) -> None:
    """Update only if the row's outcome is still `current_outcome` (hooks may have set it)."""
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock:
        _db.execute(f"UPDATE requests SET {sets} WHERE id=? AND outcome=?", [*fields.values(), req_id, current_outcome])
        # if a hook already changed the outcome, still record status/latency
        rest = {k: v for k, v in fields.items() if k != "outcome"}
        if rest:
            sets2 = ",".join(f"{k}=?" for k in rest)
            _db.execute(f"UPDATE requests SET {sets2} WHERE id=? AND outcome<>?", [*rest.values(), req_id, current_outcome])
        _db.commit()


def dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def now() -> float:
    return time.time()


def count_paid(endpoint: str, since_ts: float, payer: str | None = None, ip_hash: str | None = None) -> int:
    """Settled calls on an endpoint since a timestamp, optionally for one payer or client."""
    sql = "SELECT COUNT(*) FROM requests WHERE endpoint=? AND outcome='paid' AND ts>=?"
    args: list[Any] = [endpoint, since_ts]
    if payer:
        sql += " AND lower(payer)=lower(?)"
        args.append(payer)
    if ip_hash:
        sql += " AND ip_hash=?"
        args.append(ip_hash)
    with _lock:
        return int(_db.execute(sql, args).fetchone()[0])
