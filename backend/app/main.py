"""API for the movement viewer, coach notes and public uploads.

Processed runs (pipeline output folders in data/runs) can be saved as matches; each
match keeps its details, a snapshot of basic metrics and the coach's notes in SQLite.
Public uploads (anyone, no accounts) are in app/uploads.py.

With BADMINTON_PUBLIC=1 the local library (runs, matches and their notes) is hidden, so a
hosted copy only exposes uploads, each on its own private link. If frontend/dist exists
(npm run build), the built site is served too, so one process hosts everything.

Run (from backend/):
  .venv\\Scripts\\python -m uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import db, uploads

DATA_DIR = db.DATA_DIR
RUNS_DIR = DATA_DIR / "runs"
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
LIBRARY_PREFIXES = ("/api/runs", "/api/matches", "/api/notes")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    if uploads.settings.run_jobs:
        uploads.settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        uploads.resume_pending()
        uploads.jobs.start()
    yield
    uploads.jobs.stop()


app = FastAPI(title="Badminton Movement Analytics", lifespan=lifespan)
app.include_router(uploads.router)
Conn = Annotated[sqlite3.Connection, Depends(db.get_conn)]


@app.middleware("http")
async def hide_library_when_public(request: Request, call_next):
    if uploads.settings.public and request.url.path.startswith(LIBRARY_PREFIXES):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return await call_next(request)


# ---------------------------------------------------------------- processed runs

def run_dir(run_id: str) -> Path:
    """Resolve a run folder, refusing anything outside data/runs."""
    d = (RUNS_DIR / run_id).resolve()
    if d.parent != RUNS_DIR.resolve() or not (d / "movement.json").is_file():
        raise HTTPException(404, f"No processed run '{run_id}'")
    return d


def read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


@app.get("/api/runs")
def list_runs(conn: Conn) -> list[dict]:
    saved = {r["run_id"]: r["id"] for r in conn.execute("SELECT id, run_id FROM matches")}
    runs = []
    if not RUNS_DIR.is_dir():
        return runs
    for d in sorted(RUNS_DIR.iterdir()):
        if not (d / "movement.json").is_file():
            continue
        video = read_json(d / "tracks.json").get("video", {})
        players = read_json(d / "metrics.json").get("players", {})
        runs.append({
            "id": d.name,
            "duration_s": video.get("duration_s"),
            "players": {k: v.get("name", k) for k, v in players.items()},
            "match_id": saved.get(d.name),
        })
    return runs


@app.get("/api/runs/{run_id}/movement")
def movement(run_id: str) -> FileResponse:
    return FileResponse(run_dir(run_id) / "movement.json", media_type="application/json")


@app.get("/api/runs/{run_id}/metrics")
def metrics(run_id: str) -> FileResponse:
    return FileResponse(run_dir(run_id) / "metrics.json", media_type="application/json")


@app.get("/api/runs/{run_id}/analysis")
def analysis(run_id: str) -> FileResponse:
    path = run_dir(run_id) / "analysis.json"
    if not path.is_file():
        raise HTTPException(404, "No analysis yet: run python -m pipeline.analysis on this run")
    return FileResponse(path, media_type="application/json")


@app.get("/api/runs/{run_id}/video")
def video(run_id: str) -> FileResponse:
    path = Path(read_json(run_dir(run_id) / "tracks.json").get("video", {}).get("path", "")).resolve()
    # Only serve videos that live inside the project's data folder.
    if not path.is_file() or DATA_DIR.resolve() not in path.parents:
        raise HTTPException(404, "Source video not available")
    return FileResponse(path, media_type="video/mp4")


# ---------------------------------------------------------------- matches

class MatchCreate(BaseModel):
    run_id: str
    name: str = Field(min_length=1, max_length=200)
    match_date: date | None = None


class MatchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    match_date: date | None = None


def metrics_snapshot(metrics_json: dict) -> dict:
    out = {}
    for key, p in metrics_json.get("players", {}).items():
        out[key] = {
            "name": p.get("name", key),
            "distance_m": p.get("distance_m"),
            "tracked_time_s": p.get("tracked_time_s"),
            "speed_median_m_s": p.get("speed_m_s", {}).get("median"),
            "speed_p95_m_s": p.get("speed_m_s", {}).get("p95"),
            "depth": p.get("coverage", {}).get("depth"),
        }
    return out


def match_out(row: sqlite3.Row, note_count: int) -> dict:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "name": row["name"],
        "match_date": row["match_date"],
        "video": Path(row["video_path"]).name if row["video_path"] else None,
        "players": {"P1": row["player1"], "P2": row["player2"]},
        "metrics": json.loads(row["metrics_json"]) if row["metrics_json"] else {},
        "note_count": note_count,
        "run_available": (RUNS_DIR / row["run_id"] / "movement.json").is_file(),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_match_row(conn: sqlite3.Connection, match_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"No match {match_id}")
    return row


def note_count(conn: sqlite3.Connection, match_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM notes WHERE match_id = ?", (match_id,)).fetchone()[0]


@app.get("/api/matches")
def list_matches(conn: Conn) -> list[dict]:
    rows = conn.execute(
        "SELECT m.*, (SELECT COUNT(*) FROM notes n WHERE n.match_id = m.id) AS n_notes "
        "FROM matches m ORDER BY COALESCE(m.match_date, m.created_at) DESC, m.id DESC").fetchall()
    return [match_out(r, r["n_notes"]) for r in rows]


@app.post("/api/matches", status_code=201)
def create_match(body: MatchCreate, conn: Conn) -> dict:
    d = run_dir(body.run_id)
    if conn.execute("SELECT 1 FROM matches WHERE run_id = ?", (body.run_id,)).fetchone():
        raise HTTPException(409, f"Run '{body.run_id}' is already saved as a match")
    m = read_json(d / "metrics.json")
    names = {k: v.get("name", k) for k, v in m.get("players", {}).items()}
    cur = conn.execute(
        "INSERT INTO matches (run_id, name, match_date, video_path, player1, player2, metrics_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (body.run_id, require_text(body.name, "name"), body.match_date.isoformat() if body.match_date else None,
         read_json(d / "tracks.json").get("video", {}).get("path"), names.get("P1"), names.get("P2"),
         json.dumps(metrics_snapshot(m))))
    return match_out(get_match_row(conn, cur.lastrowid), 0)


@app.get("/api/matches/{match_id}")
def get_match(match_id: int, conn: Conn) -> dict:
    return match_out(get_match_row(conn, match_id), note_count(conn, match_id))


@app.patch("/api/matches/{match_id}")
def update_match(match_id: int, body: MatchUpdate, conn: Conn) -> dict:
    get_match_row(conn, match_id)
    fields = body.model_fields_set
    if "name" in fields and body.name is not None:
        conn.execute("UPDATE matches SET name = ? WHERE id = ?", (require_text(body.name, "name"), match_id))
    if "match_date" in fields:  # explicit null clears the date
        conn.execute("UPDATE matches SET match_date = ? WHERE id = ?",
                     (body.match_date.isoformat() if body.match_date else None, match_id))
    conn.execute("UPDATE matches SET updated_at = datetime('now') WHERE id = ?", (match_id,))
    return match_out(get_match_row(conn, match_id), note_count(conn, match_id))


@app.delete("/api/matches/{match_id}", status_code=204)
def delete_match(match_id: int, conn: Conn) -> Response:
    get_match_row(conn, match_id)
    conn.execute("DELETE FROM matches WHERE id = ?", (match_id,))  # notes cascade
    return Response(status_code=204)


# ---------------------------------------------------------------- notes

class NoteCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    timestamp_s: float | None = Field(default=None, ge=0)
    player: Literal["P1", "P2"] | None = None


class NoteUpdate(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=5000)
    timestamp_s: float | None = Field(default=None, ge=0)
    player: Literal["P1", "P2"] | None = None


def require_text(value: str, field: str) -> str:
    value = value.strip()
    if not value:
        raise HTTPException(422, f"{field} must not be blank")
    return value


def note_out(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in ("id", "match_id", "body", "timestamp_s", "player", "created_at", "updated_at")}


def get_note_row(conn: sqlite3.Connection, note_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"No note {note_id}")
    return row


@app.get("/api/matches/{match_id}/notes")
def list_notes(match_id: int, conn: Conn) -> list[dict]:
    get_match_row(conn, match_id)
    rows = conn.execute("SELECT * FROM notes WHERE match_id = ? ORDER BY created_at DESC, id DESC",
                        (match_id,)).fetchall()
    return [note_out(r) for r in rows]


@app.post("/api/matches/{match_id}/notes", status_code=201)
def create_note(match_id: int, body: NoteCreate, conn: Conn) -> dict:
    get_match_row(conn, match_id)
    cur = conn.execute("INSERT INTO notes (match_id, body, timestamp_s, player) VALUES (?, ?, ?, ?)",
                       (match_id, require_text(body.body, "body"), body.timestamp_s, body.player))
    return note_out(get_note_row(conn, cur.lastrowid))


@app.patch("/api/notes/{note_id}")
def update_note(note_id: int, body: NoteUpdate, conn: Conn) -> dict:
    get_note_row(conn, note_id)
    fields = body.model_fields_set
    if "body" in fields and body.body is not None:
        conn.execute("UPDATE notes SET body = ? WHERE id = ?", (require_text(body.body, "body"), note_id))
    if "timestamp_s" in fields:
        conn.execute("UPDATE notes SET timestamp_s = ? WHERE id = ?", (body.timestamp_s, note_id))
    if "player" in fields:
        conn.execute("UPDATE notes SET player = ? WHERE id = ?", (body.player, note_id))
    conn.execute("UPDATE notes SET updated_at = datetime('now') WHERE id = ?", (note_id,))
    return note_out(get_note_row(conn, note_id))


@app.delete("/api/notes/{note_id}", status_code=204)
def delete_note(note_id: int, conn: Conn) -> Response:
    get_note_row(conn, note_id)
    conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    return Response(status_code=204)


# ---------------------------------------------------------------- built frontend (hosting)

if FRONTEND_DIST.is_dir():
    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        """Serve the built site; unknown paths get index.html so links like /a/<id> work."""
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        file = (FRONTEND_DIST / path).resolve()
        if path and file.is_file() and FRONTEND_DIST.resolve() in file.parents:
            # Built assets have a content hash in their name, so they never change.
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            # An old page asking for a file from a previous build: a 404, not HTML posing as JS.
            raise HTTPException(404, "Not found")
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
