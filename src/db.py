import json
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from .config import settings

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS venues (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  location TEXT NOT NULL,
  capacity INTEGER NOT NULL CHECK(capacity > 0)
);

CREATE TABLE IF NOT EXISTS guests (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  title TEXT NOT NULL,
  bio TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT,
  venue_id INTEGER NOT NULL REFERENCES venues(id),
  guest_id INTEGER REFERENCES guests(id),
  start_time TEXT NOT NULL,
  end_time TEXT NOT NULL,
  capacity INTEGER NOT NULL CHECK(capacity > 0),
  CHECK (end_time > start_time)
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events(start_time, end_time);

CREATE TABLE IF NOT EXISTS students (
  id INTEGER PRIMARY KEY,
  full_name TEXT NOT NULL,
  phone TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS registrations (
  id INTEGER PRIMARY KEY,
  student_id INTEGER NOT NULL REFERENCES students(id),
  event_id INTEGER NOT NULL REFERENCES events(id),
  status TEXT NOT NULL DEFAULT 'registered'
         CHECK(status IN ('registered','cancelled')),
  reg_code TEXT NOT NULL UNIQUE,
  registered_at TEXT NOT NULL DEFAULT (datetime('now')),
  cancelled_at TEXT,
  UNIQUE(student_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_reg_student ON registrations(student_id) WHERE status='registered';
CREATE INDEX IF NOT EXISTS idx_reg_event ON registrations(event_id) WHERE status='registered';

CREATE TABLE IF NOT EXISTS conversation_logs (
  id INTEGER PRIMARY KEY,
  turn_id TEXT NOT NULL,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  role TEXT NOT NULL,
  transcript TEXT,
  intent TEXT,
  latency_ms INTEGER,
  metadata TEXT
);
"""

logger = logging.getLogger("vaniidesk.db")


def ensure_parent(path: str) -> None:
    Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def get_conn(path: Optional[str] = None) -> sqlite3.Connection:
    db_path = path or settings.database_path
    ensure_parent(db_path)
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_db(path: Optional[str] = None) -> None:
    conn = get_conn(path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def log_turn(
    conn: sqlite3.Connection,
    turn_id: str,
    role: str,
    transcript: str,
    intent: Optional[str] = None,
    latency_ms: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    conn.execute(
        """
        INSERT INTO conversation_logs(turn_id, role, transcript, intent, latency_ms, metadata)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (turn_id, role, transcript, intent, latency_ms, json.dumps(metadata or {}, ensure_ascii=False)),
    )


def list_all_events(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT e.*, v.name AS venue_name, v.location AS venue_location,
               g.name AS guest_name, g.title AS guest_title,
               COALESCE((
                 SELECT COUNT(*) FROM registrations r
                 WHERE r.event_id = e.id AND r.status = 'registered'
               ), 0) AS registered_count
        FROM events e
        JOIN venues v ON v.id = e.venue_id
        LEFT JOIN guests g ON g.id = e.guest_id
        ORDER BY e.start_time, e.id
        """
    ).fetchall()
    events = []
    for row in rows:
        item = row_to_dict(row)
        item["free_slots"] = max(0, int(item["capacity"]) - int(item["registered_count"]))
        item["day"] = item["start_time"][:10]
        events.append(item)
    return events


def dashboard_metrics(conn: sqlite3.Connection) -> Dict[str, Any]:
    registrations_today = conn.execute(
        """
        SELECT COUNT(*) AS c FROM registrations
        WHERE status = 'registered' AND date(registered_at) = date('now')
        """
    ).fetchone()["c"]
    avg_latency = conn.execute(
        "SELECT AVG(latency_ms) AS v FROM conversation_logs WHERE latency_ms IS NOT NULL"
    ).fetchone()["v"]
    common_intents = conn.execute(
        """
        SELECT COALESCE(NULLIF(intent, ''), 'free_form') AS intent, COUNT(*) AS c
        FROM conversation_logs
        WHERE role = 'tool'
        GROUP BY COALESCE(NULLIF(intent, ''), 'free_form')
        ORDER BY c DESC
        LIMIT 5
        """
    ).fetchall()
    turns = conn.execute("SELECT COUNT(*) AS c FROM conversation_logs WHERE role IN ('student','agent')").fetchone()["c"]
    return {
        "registrations_today": registrations_today,
        "avg_latency_ms": round(avg_latency or 0, 1),
        "most_asked_tools": [row_to_dict(r) for r in common_intents],
        "conversation_turns": turns,
    }
