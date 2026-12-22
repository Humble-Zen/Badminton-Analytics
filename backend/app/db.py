"""SQLite storage for saved matches, coach notes and notes on public uploads (standard-library sqlite3, no ORM).

The database file defaults to data/app.db; set BADMINTON_DB to use another file (tests do).
"""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    id           INTEGER PRIMARY KEY,
    run_id       TEXT NOT NULL UNIQUE,      -- folder in data/runs with the processed movement
    name         TEXT NOT NULL,
    match_date   TEXT,                      -- ISO date, optional
    video_path   TEXT,
    player1      TEXT,
    player2      TEXT,
    metrics_json TEXT,                      -- snapshot of basic metrics when saved
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY,
    match_id    INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    timestamp_s REAL,                       -- optional moment in the video the note is about
    player      TEXT,                       -- optional: 'P1' or 'P2'
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS notes_match ON notes(match_id);
CREATE TABLE IF NOT EXISTS upload_notes (  -- notes on a public upload (app/uploads.py)
    id          INTEGER PRIMARY KEY,
    upload_id   TEXT NOT NULL,              -- folder name in data/uploads; deleted with it
    body        TEXT NOT NULL,
    timestamp_s REAL,
    player      TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS upload_notes_upload ON upload_notes(upload_id);
"""


def db_path() -> Path:
    return Path(os.environ.get("BADMINTON_DB", DATA_DIR / "app.db"))


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # FastAPI may open the connection (dependency) and use it (endpoint) on different
    # worker threads. Each connection belongs to one request and is never used
    # concurrently, so cross-thread use is safe here.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def get_conn() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request, committed on success."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
