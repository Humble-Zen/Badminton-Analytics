"""Public uploads: anyone can upload a match video and get the analysis on a private link.

There are no accounts. Each upload gets a long random id; the link /a/<id> is the only key to
it, like an unlisted video. Uploads (video, results and notes) are deleted after
RETENTION_DAYS.

Flow (states in status.json, see pipeline.job):
  POST /api/uploads              raw video bytes -> "uploaded", queued for the prepare lane
  prepare lane                   "preparing" -> "needs_corners" (or "failed")
  POST /api/uploads/{id}/corners four court corners -> "queued" for the process lane
  process lane (one at a time)   "processing" -> "done" (or "failed")

Both lanes run `python -m pipeline.job` in a child process, so a crash cannot take the API down.
Limits: upload size, uploads per IP per day, and a cap on waiting jobs.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from pipeline import job as pjob

from . import db

ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".mts", ".3gp"}
MAX_NOTES_PER_UPLOAD = 300
MAX_ATTEMPTS = 3              # corner submissions per upload (a retry re-runs the analysis)
BACKEND_DIR = Path(__file__).resolve().parents[1]


def env_flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    """Read from environment variables (BADMINTON_*) so the same code runs locally and hosted."""
    public: bool = False                 # hide the local match library (runs, saved matches)
    uploads_dir: Path = db.DATA_DIR / "uploads"
    max_upload_mb: int = 300
    uploads_per_ip_per_day: int = 3      # 0 = unlimited
    queue_limit: int = 10                # waiting jobs (both lanes) before new uploads are refused
    retention_days: float = 7.0
    trust_proxy: bool = False            # take the client IP from X-Forwarded-For (behind a proxy)
    device: str | None = None            # passed to YOLO, e.g. cpu or 0
    model: str = pjob.DEFAULT_MODEL
    imgsz: int = pjob.DEFAULT_IMGSZ
    run_jobs: bool = True                # tests switch the worker threads off

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            public=env_flag("BADMINTON_PUBLIC"),
            uploads_dir=Path(e("BADMINTON_UPLOADS", str(db.DATA_DIR / "uploads"))),
            max_upload_mb=int(e("BADMINTON_MAX_UPLOAD_MB", "300")),
            uploads_per_ip_per_day=int(e("BADMINTON_UPLOADS_PER_IP", "3")),
            queue_limit=int(e("BADMINTON_QUEUE_LIMIT", "10")),
            retention_days=float(e("BADMINTON_RETENTION_DAYS", "7")),
            trust_proxy=env_flag("BADMINTON_TRUST_PROXY"),
            device=e("BADMINTON_DEVICE") or None,
            model=e("BADMINTON_MODEL", pjob.DEFAULT_MODEL),
            imgsz=int(e("BADMINTON_IMGSZ", str(pjob.DEFAULT_IMGSZ))),
        )


settings = Settings.from_env()


# ---------------------------------------------------------------- job queue

@dataclass
class JobQueue:
    """Two lanes, each one worker thread: prepare (seconds) and process (minutes, one at a time).
    Kept separate so nobody waits behind a long analysis just to click their court corners."""
    prepare_waiting: deque[str] = field(default_factory=deque)
    process_waiting: deque[str] = field(default_factory=deque)
    running: dict[str, str] = field(default_factory=dict)  # lane -> upload id
    cond: threading.Condition = field(default_factory=threading.Condition)
    started: bool = False
    stopping: bool = False

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.stopping = False
        for lane in ("prepare", "process"):
            threading.Thread(target=self._worker, args=(lane,), daemon=True, name=f"jobs-{lane}").start()
        threading.Thread(target=self._cleaner, daemon=True, name="jobs-cleanup").start()

    def stop(self) -> None:
        with self.cond:
            self.stopping = True
            self.cond.notify_all()
        self.started = False

    def submit(self, lane: str, upload_id: str) -> None:
        with self.cond:
            q = self.prepare_waiting if lane == "prepare" else self.process_waiting
            if upload_id not in q and self.running.get(lane) != upload_id:
                q.append(upload_id)
            self.cond.notify_all()

    def waiting_count(self) -> int:
        with self.cond:
            return len(self.prepare_waiting) + len(self.process_waiting)

    def position(self, upload_id: str) -> int | None:
        """1 = next in line for processing; 0 = being processed; None = not in the process lane."""
        with self.cond:
            if self.running.get("process") == upload_id:
                return 0
            try:
                return list(self.process_waiting).index(upload_id) + 1
            except ValueError:
                return None

    def _worker(self, lane: str) -> None:
        q = self.prepare_waiting if lane == "prepare" else self.process_waiting
        while True:
            with self.cond:
                while not q and not self.stopping:
                    self.cond.wait()
                if self.stopping:
                    return
                upload_id = q.popleft()
                self.running[lane] = upload_id
            try:
                run_lane(lane, upload_id)
            except Exception as e:  # noqa: BLE001 - the worker must survive any one job
                d = settings.uploads_dir / upload_id
                if d.is_dir():
                    pjob.write_status(d, state="failed", error=f"Unexpected server error: {e}")
            finally:
                with self.cond:
                    self.running.pop(lane, None)

    def _cleaner(self) -> None:
        while not self.stopping:
            try:
                delete_expired()
            except Exception:  # noqa: BLE001
                pass
            with self.cond:
                self.cond.wait(timeout=3600)


jobs = JobQueue()


def run_lane(lane: str, upload_id: str) -> None:
    d = settings.uploads_dir / upload_id
    if not d.is_dir():
        return
    status = pjob.read_status(d)
    if lane == "prepare":
        upload = d / status.get("upload_file", "")
        if not upload.is_file():
            pjob.write_status(d, state="failed", error="The uploaded file is missing; please upload it again.")
            return
        cmd = [sys.executable, "-m", "pipeline.job", "prepare", str(upload), str(d)]
    else:
        corners = status.get("corners")
        if not corners:
            pjob.write_status(d, state="failed", error="No court corners were given.")
            return
        cmd = [sys.executable, "-m", "pipeline.job", "process", str(d),
               "--corners", ",".join(f"{v:g}" for pt in corners for v in pt),
               "--model", settings.model, "--imgsz", str(settings.imgsz)]
        if settings.device:
            cmd += ["--device", settings.device]
    with open(d / "server.log", "a", encoding="utf-8") as log:
        subprocess.run(cmd, cwd=BACKEND_DIR, stdout=log, stderr=subprocess.STDOUT)
    if lane == "prepare":
        state = pjob.read_status(d).get("state")
        if state in ("needs_corners", "failed"):
            (d / status["upload_file"]).unlink(missing_ok=True)  # the converted copy is all we keep
        if state not in ("needs_corners", "failed"):  # the child died without reporting
            pjob.write_status(d, state="failed", error="Preparing the video stopped unexpectedly.")
    elif pjob.read_status(d).get("state") not in ("done", "failed"):
        pjob.write_status(d, state="failed", error="Processing stopped unexpectedly. Details are in job.log.")


def resume_pending() -> None:
    """After a restart, put interrupted uploads back in their lane (the original upload or the
    corners are still on disk)."""
    if not settings.uploads_dir.is_dir():
        return
    for d in sorted(settings.uploads_dir.iterdir(), key=lambda p: p.stat().st_mtime):
        if not d.is_dir() or not ID_RE.match(d.name):
            continue
        state = pjob.read_status(d).get("state")
        if state in ("uploaded", "preparing"):
            jobs.submit("prepare", d.name)
        elif state in ("queued", "processing"):
            jobs.submit("process", d.name)


def created_at(d: Path) -> datetime:
    try:
        return datetime.fromisoformat(pjob.read_status(d)["created_at"])
    except (KeyError, ValueError):
        return datetime.fromtimestamp(d.stat().st_mtime, timezone.utc)


def delete_expired(now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    limit = timedelta(days=settings.retention_days)
    gone = []
    if not settings.uploads_dir.is_dir():
        return gone
    for d in settings.uploads_dir.iterdir():
        if d.is_dir() and ID_RE.match(d.name) and now - created_at(d) > limit:
            with jobs.cond:
                busy = d.name in jobs.running.values()
            if busy:
                continue
            shutil.rmtree(d, ignore_errors=True)
            gone.append(d.name)
    if gone:
        with db.connect() as conn:
            conn.executemany("DELETE FROM upload_notes WHERE upload_id = ?", [(g,) for g in gone])
    return gone


# ---------------------------------------------------------------- rate limiting

_recent_uploads: dict[str, deque[float]] = defaultdict(deque)
_rate_lock = threading.Lock()


def client_ip(request: Request) -> str:
    if settings.trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate(ip: str) -> None:
    if settings.uploads_per_ip_per_day <= 0:
        return
    now = time.time()
    with _rate_lock:
        q = _recent_uploads[ip]
        while q and now - q[0] > 86400:
            q.popleft()
        if len(q) >= settings.uploads_per_ip_per_day:
            wait_h = (86400 - (now - q[0])) / 3600
            raise HTTPException(429, f"Upload limit reached: {settings.uploads_per_ip_per_day} videos a day. "
                                     f"Try again in about {max(1, round(wait_h))} hour(s).")


def record_upload(ip: str) -> None:
    with _rate_lock:
        _recent_uploads[ip].append(time.time())


# ---------------------------------------------------------------- endpoints

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_conn)]


def upload_dir(upload_id: str) -> Path:
    if not ID_RE.match(upload_id):
        raise HTTPException(404, "No such upload")
    d = settings.uploads_dir / upload_id
    if not (d / pjob.STATUS_NAME).is_file():
        raise HTTPException(404, "No such upload. Links expire after "
                                 f"{settings.retention_days:g} days.")
    return d


def status_out(upload_id: str, d: Path) -> dict:
    s = pjob.read_status(d)
    keep = ("state", "step", "progress", "error", "checks", "video", "corners", "title", "names",
            "created_at", "expires_at", "elapsed_s", "main_view_share", "original_name")
    out = {k: s.get(k) for k in keep}
    out["id"] = upload_id
    out["can_retry"] = can_retry(d, s)
    out["queue_position"] = jobs.position(upload_id) if s.get("state") in ("queued", "processing") else None
    return out


def can_retry(d: Path, status: dict) -> bool:
    """A failed analysis can be re-run with new corners if the prepared video is still there."""
    return (status.get("state") == "failed" and status.get("attempts", 0) < MAX_ATTEMPTS
            and (d / pjob.VIDEO_NAME).is_file() and (d / pjob.BACKGROUND_NAME).is_file())


@router.get("/config")
def config() -> dict:
    return {
        "public": settings.public,
        "max_duration_s": pjob.MAX_DURATION_S,
        "max_upload_mb": settings.max_upload_mb,
        "retention_days": settings.retention_days,
        "uploads_per_day": settings.uploads_per_ip_per_day,
    }


@router.post("/uploads", status_code=201)
async def create_upload(request: Request) -> dict:
    """Body: the raw video file. Header X-Filename: its original name (for the extension)."""
    ip = client_ip(request)
    check_rate(ip)
    if jobs.waiting_count() >= settings.queue_limit:
        raise HTTPException(503, "The analysis queue is full right now. Please try again in a while.")
    name = Path(request.headers.get("x-filename", "video.mp4")).name[:200]
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXTS:
        raise HTTPException(415, f"Unsupported file type '{ext or '?'}'. Please upload a video "
                                 f"({', '.join(sorted(VIDEO_EXTS))}).")
    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")

    upload_id = secrets.token_urlsafe(16)
    d = settings.uploads_dir / upload_id
    d.mkdir(parents=True)
    target = d / f"upload{ext}"
    size = 0
    try:
        with open(target, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"The file is larger than {settings.max_upload_mb} MB.")
                f.write(chunk)
        if size == 0:
            raise HTTPException(400, "The upload was empty.")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise

    record_upload(ip)
    now = datetime.now(timezone.utc)
    pjob.write_status(d, state="uploaded", step="Waiting to check the video", progress=0.0, error=None,
                      upload_file=target.name, original_name=name, size_bytes=size,
                      created_at=now.isoformat(timespec="seconds"),
                      expires_at=(now + timedelta(days=settings.retention_days)).isoformat(timespec="seconds"))
    if settings.run_jobs:
        jobs.submit("prepare", upload_id)
    return status_out(upload_id, d)


@router.get("/uploads/{upload_id}")
def get_upload(upload_id: str) -> dict:
    return status_out(upload_id, upload_dir(upload_id))


class UploadUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    names: dict[Literal["P1", "P2"], str] | None = None


@router.patch("/uploads/{upload_id}")
def update_upload(upload_id: str, body: UploadUpdate) -> dict:
    """Optional title and player names, shown instead of P1/P2."""
    d = upload_dir(upload_id)
    fields = body.model_fields_set
    changes = {}
    if "title" in fields:
        changes["title"] = (body.title or "").strip() or None
    if "names" in fields:
        changes["names"] = {k: v.strip()[:60] for k, v in (body.names or {}).items() if v.strip()}
    if changes:
        pjob.write_status(d, **changes)
    return status_out(upload_id, d)


class CornersIn(BaseModel):
    corners: list[list[float]] = Field(min_length=4, max_length=4)


def validate_corners(corners: list[list[float]], width: int, height: int) -> None:
    """Far-left, far-right, near-right, near-left: inside the frame, a convex shape, far side higher."""
    if any(len(p) != 2 for p in corners):
        raise HTTPException(422, "Each corner needs an x and a y.")
    slack = 0.02
    for x, y in corners:
        if not (-slack * width <= x <= (1 + slack) * width and -slack * height <= y <= (1 + slack) * height):
            raise HTTPException(422, "All four corners must be inside the video frame.")
    (flx, fly), (frx, fry), (nrx, nry), (nlx, nly) = corners
    if not (flx < frx and nlx < nrx):
        raise HTTPException(422, "Left corners must be left of right corners. Click them in the order shown.")
    if not (max(fly, fry) < min(nly, nry)):
        raise HTTPException(422, "The far corners must be higher in the picture than the near corners. "
                                 "Is the camera behind one end of the court?")
    crosses = []
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = corners[i], corners[(i + 1) % 4], corners[(i + 2) % 4]
        crosses.append((bx - ax) * (cy - by) - (by - ay) * (cx - bx))
    if not (all(c > 0 for c in crosses) or all(c < 0 for c in crosses)):
        raise HTTPException(422, "The corners do not form a court shape. Please check the order.")
    if min(nrx - nlx, frx - flx) < 0.05 * width or min(nly, nry) - max(fly, fry) < 0.05 * height:
        raise HTTPException(422, "The court is too small in the picture to analyse.")


@router.post("/uploads/{upload_id}/corners")
def set_corners(upload_id: str, body: CornersIn) -> dict:
    d = upload_dir(upload_id)
    status = pjob.read_status(d)
    if status.get("state") != "needs_corners" and not can_retry(d, status):
        raise HTTPException(409, f"Corners can only be set once the video is ready for them "
                                 f"(it is '{status.get('state')}').")
    if jobs.waiting_count() >= settings.queue_limit:
        raise HTTPException(503, "The analysis queue is full right now. Please try again in a while.")
    video = status.get("video") or {}
    validate_corners(body.corners, video.get("width", 0), video.get("height", 0))
    pjob.write_status(d, state="queued", step="Waiting for a free slot", progress=0.0, error=None, checks=None,
                      attempts=status.get("attempts", 0) + 1, corners=[[round(x, 2), round(y, 2)] for x, y in body.corners])
    if settings.run_jobs:
        jobs.submit("process", upload_id)
    return status_out(upload_id, d)


def upload_file(upload_id: str, name: str, need_done: bool = True) -> Path:
    d = upload_dir(upload_id)
    if need_done and pjob.read_status(d).get("state") != "done":
        raise HTTPException(409, "The analysis is not finished yet.")
    path = d / name
    if not path.is_file():
        raise HTTPException(404, f"{name} is not available")
    return path


@router.get("/uploads/{upload_id}/court.png")
def court_image(upload_id: str) -> FileResponse:
    return FileResponse(upload_file(upload_id, pjob.BACKGROUND_NAME, need_done=False), media_type="image/png")


@router.get("/uploads/{upload_id}/video")
def upload_video(upload_id: str) -> FileResponse:
    return FileResponse(upload_file(upload_id, pjob.VIDEO_NAME, need_done=False), media_type="video/mp4")


@router.get("/uploads/{upload_id}/movement")
def upload_movement(upload_id: str) -> FileResponse:
    return FileResponse(upload_file(upload_id, "movement.json"), media_type="application/json")


@router.get("/uploads/{upload_id}/metrics")
def upload_metrics(upload_id: str) -> FileResponse:
    return FileResponse(upload_file(upload_id, "metrics.json"), media_type="application/json")


@router.get("/uploads/{upload_id}/analysis")
def upload_analysis(upload_id: str) -> FileResponse:
    return FileResponse(upload_file(upload_id, "analysis.json"), media_type="application/json")


# ---------------------------------------------------------------- notes on an upload

class NoteCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    timestamp_s: float | None = Field(default=None, ge=0)
    player: Literal["P1", "P2"] | None = None


class NoteUpdate(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=5000)
    timestamp_s: float | None = Field(default=None, ge=0)
    player: Literal["P1", "P2"] | None = None


def note_out(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in ("id", "upload_id", "body", "timestamp_s", "player", "created_at", "updated_at")}


def get_note(conn: sqlite3.Connection, upload_id: str, note_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM upload_notes WHERE id = ? AND upload_id = ?", (note_id, upload_id)).fetchone()
    if row is None:
        raise HTTPException(404, f"No note {note_id}")
    return row


def clean_body(text: str) -> str:
    text = text.strip()
    if not text:
        raise HTTPException(422, "body must not be blank")
    return text


@router.get("/uploads/{upload_id}/notes")
def list_upload_notes(upload_id: str, conn: Conn) -> list[dict]:
    upload_dir(upload_id)
    rows = conn.execute("SELECT * FROM upload_notes WHERE upload_id = ? ORDER BY created_at DESC, id DESC",
                        (upload_id,)).fetchall()
    return [note_out(r) for r in rows]


@router.post("/uploads/{upload_id}/notes", status_code=201)
def create_upload_note(upload_id: str, body: NoteCreate, conn: Conn) -> dict:
    upload_dir(upload_id)
    n = conn.execute("SELECT COUNT(*) FROM upload_notes WHERE upload_id = ?", (upload_id,)).fetchone()[0]
    if n >= MAX_NOTES_PER_UPLOAD:
        raise HTTPException(409, f"This analysis already has {MAX_NOTES_PER_UPLOAD} notes.")
    cur = conn.execute("INSERT INTO upload_notes (upload_id, body, timestamp_s, player) VALUES (?, ?, ?, ?)",
                       (upload_id, clean_body(body.body), body.timestamp_s, body.player))
    return note_out(get_note(conn, upload_id, cur.lastrowid))


@router.patch("/uploads/{upload_id}/notes/{note_id}")
def update_upload_note(upload_id: str, note_id: int, body: NoteUpdate, conn: Conn) -> dict:
    upload_dir(upload_id)
    get_note(conn, upload_id, note_id)
    fields = body.model_fields_set
    if "body" in fields and body.body is not None:
        conn.execute("UPDATE upload_notes SET body = ? WHERE id = ?", (clean_body(body.body), note_id))
    if "timestamp_s" in fields:
        conn.execute("UPDATE upload_notes SET timestamp_s = ? WHERE id = ?", (body.timestamp_s, note_id))
    if "player" in fields:
        conn.execute("UPDATE upload_notes SET player = ? WHERE id = ?", (body.player, note_id))
    conn.execute("UPDATE upload_notes SET updated_at = datetime('now') WHERE id = ?", (note_id,))
    return note_out(get_note(conn, upload_id, note_id))


@router.delete("/uploads/{upload_id}/notes/{note_id}", status_code=204)
def delete_upload_note(upload_id: str, note_id: int, conn: Conn) -> Response:
    upload_dir(upload_id)
    get_note(conn, upload_id, note_id)
    conn.execute("DELETE FROM upload_notes WHERE id = ?", (note_id,))
    return Response(status_code=204)
