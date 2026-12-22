"""Run the whole pipeline on one uploaded video, as a background job.

Two phases, because the user has to click the court corners in between:

  prepare   Check the upload (a readable video, at most MAX_DURATION_S long), convert it to a
            standard copy (H.264, at most 30 fps and 1280 px wide, no audio) that every browser
            plays, check that the camera stays fixed, and make the empty-court image the user
            clicks the four court corners on.
  process   Calibrate from those corners, track the players (only inside the court area the
            corners give), identify them, compute metrics and analysis, then run quality checks.

Progress and the outcome are written to status.json in the run folder (atomically), so a web
server can poll it. Each pipeline step runs as its own Python process; its output goes to job.log.

status.json "state": preparing -> needs_corners -> processing -> done, or failed at any point.
(A server may add its own states, such as queued, before starting a phase.)

Usage (from backend/):
  python -m pipeline.job prepare ../uploads/clip.mov ../data/runs/abc123
  python -m pipeline.job process ../data/runs/abc123 --corners 185,121,457,121,525,345,111,345
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import court
from .video import open_video
from .views import DEFAULT_THRESHOLD, build_reference, empty_court, view_difference

MAX_DURATION_S = 180.0
DURATION_GRACE_S = 1.0       # containers often report a few frames over a round length
MAX_WIDTH = 1280
MAX_FPS = 30.0
MIN_FPS = 20.0
MIN_HEIGHT = 300
MIN_MAIN_VIEW_SHARE = 0.6    # share of sampled frames that must match the fixed camera view
VIDEO_NAME = "video.mp4"
BACKGROUND_NAME = "empty_court.png"
STATUS_NAME = "status.json"
LOG_NAME = "job.log"

# Margins around the court (metres) inside which a detected person counts as a player:
# players stand up to ~1 m outside the sidelines and ~2 m behind the baselines.
ROI_SIDE_M = 1.0
ROI_BACK_M = 2.0

# Defaults chosen for CPU-only hosting: on 2 CPU threads yolo11n at 960 px ran at ~40 ms/frame
# and found both players as often as yolo11m at 1280 px (~570 ms/frame) on the test match.
DEFAULT_MODEL = "yolo11n.pt"
DEFAULT_IMGSZ = 960

BACKEND_DIR = Path(__file__).resolve().parents[1]


class JobError(Exception):
    """A failure with a message meant for the person who uploaded the video."""


# ---------------------------------------------------------------- status

def read_status(run_dir: Path) -> dict:
    path = run_dir / STATUS_NAME
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def write_status(run_dir: Path, **fields) -> dict:
    """Merge fields into status.json; written to a temp file first so readers never see half a file."""
    status = read_status(run_dir)
    status.update(fields)
    status["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = run_dir / (STATUS_NAME + ".tmp")
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, run_dir / STATUS_NAME)
    return status


# ---------------------------------------------------------------- ffmpeg

def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return "ffmpeg"


def probe(path: Path) -> dict:
    """Duration, size and frame rate from ffmpeg's stream info (no ffprobe needed)."""
    out = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                         errors="replace").stderr
    video_line = next((ln for ln in out.splitlines() if re.search(r"Stream #.*Video:", ln)), None)
    dur = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if video_line is None or dur is None:
        raise JobError("This file could not be read as a video. Please upload an MP4, MOV or similar file.")
    h, m, s = dur.groups()
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video_line)
    fps = re.search(r"(\d+(?:\.\d+)?) fps", video_line) or re.search(r"(\d+(?:\.\d+)?) tbr", video_line)
    return {
        "duration_s": int(h) * 3600 + int(m) * 60 + float(s),
        "width": int(size.group(1)) if size else None,
        "height": int(size.group(2)) if size else None,
        "fps": float(fps.group(1)) if fps else None,
    }


def check_upload(info: dict) -> None:
    if info["duration_s"] > MAX_DURATION_S + DURATION_GRACE_S:
        raise JobError(f"The video is {info['duration_s'] / 60:.1f} minutes long. "
                       f"The limit is {MAX_DURATION_S / 60:.0f} minutes: please trim it and upload again.")
    if info["duration_s"] < 5:
        raise JobError("The video is shorter than 5 seconds: there is not enough play to analyse.")
    if info["fps"] is not None and info["fps"] < MIN_FPS:
        raise JobError(f"The video has {info['fps']:.0f} frames per second; at least {MIN_FPS:.0f} are needed "
                       "to follow fast movement.")


def normalise(src: Path, dst: Path, info: dict) -> None:
    """Standard copy for the pipeline and the browser: H.264, <= 30 fps, <= 1280 px wide, no audio.
    ffmpeg applies phone rotation metadata itself, so the copy is upright."""
    filters = [f"scale='min({MAX_WIDTH},iw)':-2"]
    if info["fps"] is None or info["fps"] > MAX_FPS + 0.5:
        filters.append(f"fps={MAX_FPS:g}")
    cmd = [ffmpeg_exe(), "-hide_banner", "-v", "error", "-y", "-i", str(src),
           "-t", f"{MAX_DURATION_S + DURATION_GRACE_S:g}", "-an", "-vf", ",".join(filters),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0 or not dst.is_file():
        raise JobError("The video could not be converted. It may be damaged or use an unusual format. "
                       f"(ffmpeg: {proc.stderr.strip()[-300:]})")


# ---------------------------------------------------------------- prepare

def prepare(upload: Path, run_dir: Path) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    write_status(run_dir, state="preparing", step="Checking the video", progress=0.0, error=None)
    try:
        src_info = probe(upload)
        check_upload(src_info)
        write_status(run_dir, step="Converting the video", progress=0.2, source=src_info)
        video = run_dir / VIDEO_NAME
        normalise(upload, video, src_info)

        write_status(run_dir, step="Checking the camera angle", progress=0.6)
        cap, info = open_video(video)
        try:
            if info.height < MIN_HEIGHT:
                raise JobError(f"The video is only {info.height} px tall; at least {MIN_HEIGHT} px (e.g. 480p) "
                               "is needed to see the far player.")
            reference = build_reference(cap, samples=120)
            diffs = []
            for f in np.linspace(0, max(0, info.frame_count - 1), num=min(120, info.frame_count), dtype=int):
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
                ok, frame = cap.read()
                if ok:
                    diffs.append(view_difference(frame, reference))
            main_share = float(np.mean(np.array(diffs) <= DEFAULT_THRESHOLD)) if diffs else 0.0
            if main_share < MIN_MAIN_VIEW_SHARE:
                raise JobError(f"The camera view changes too much: only {main_share:.0%} of the video matches one "
                               "fixed view. Please use footage from a camera that does not move or zoom.")
            write_status(run_dir, step="Making the court image", progress=0.8)
            background = empty_court(cap, reference, samples=120)
        finally:
            cap.release()
        cv2.imwrite(str(run_dir / BACKGROUND_NAME), background)
        return write_status(run_dir, state="needs_corners", step=None, progress=1.0,
                            video=info.to_dict() | {"path": VIDEO_NAME}, main_view_share=round(main_share, 3))
    except JobError as e:
        return write_status(run_dir, state="failed", error=str(e))
    except Exception as e:  # noqa: BLE001 - anything unexpected still has to reach the status file
        return write_status(run_dir, state="failed", error=f"Unexpected error while preparing the video: {e}")


# ---------------------------------------------------------------- process

def parse_corners(text: str) -> np.ndarray:
    vals = [float(v) for v in text.split(",")]
    if len(vals) != 8:
        raise ValueError("corners need exactly 8 numbers: x,y for far-left, far-right, near-right, near-left")
    return np.array(vals).reshape(4, 2)


def court_roi(corners_px: np.ndarray, width: int, height: int) -> np.ndarray:
    """Image polygon of the court plus margins, clipped to the frame.

    The near margin can fall below the frame (or behind the camera, where the projection flips).
    Each near corner is then moved back along its side line to where that line leaves the frame,
    so the polygon does not widen at the bottom.
    """
    Hinv = np.linalg.inv(court.homography(corners_px))
    hw, hl = court.HALF_W + ROI_SIDE_M, court.HALF_L + ROI_BACK_M

    def project(cx: float, cy: float) -> tuple[float, float] | None:
        x, y, w = Hinv @ np.array([cx, cy, 1.0])
        return None if w <= 1e-9 else (x / w, y / w)

    def last_visible(cx: float) -> tuple[float, float]:
        """Walk the side line from the far end towards the near end; stop where it leaves the frame."""
        last = project(cx, hl)
        for cy in np.linspace(hl, -hl, 400):
            p = project(cx, cy)
            if p is None or p[1] > height:
                break
            last = p
        return last

    out = [project(-hw, hl), project(hw, hl), last_visible(hw), last_visible(-hw)]
    return np.array([[float(np.clip(x, 0, width)), float(np.clip(y, 0, height))] for x, y in out])


def run_step(name: str, args: list[str], run_dir: Path, on_progress: Callable[[float], None] | None = None) -> None:
    """Run `python -m pipeline.<name> ...`, log its output, report PROGRESS lines, raise on failure."""
    cmd = [sys.executable, "-u", "-m", f"pipeline.{name}", *args]
    tail: deque[str] = deque(maxlen=25)
    with open(run_dir / LOG_NAME, "a", encoding="utf-8") as log:
        log.write(f"\n$ {' '.join(cmd)}\n")
        log.flush()
        proc = subprocess.Popen(cmd, cwd=BACKEND_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", bufsize=1)
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("PROGRESS "):
                if on_progress is not None:
                    done, total = (int(v) for v in line.split()[1:3])
                    on_progress(min(1.0, done / max(1, total)))
                continue
            log.write(line)
            tail.append(line.rstrip())
        code = proc.wait()
        log.write(f"[exit {code}]\n")
    if code != 0:
        raise RuntimeError(f"step '{name}' failed (exit {code}):\n" + "\n".join(tail))


def quality_checks(run_dir: Path) -> list[dict]:
    """Checks on the finished run. level: ok, warn (results shown with a caution) or fail (not shown)."""
    def check(name: str, value, level: str, detail: str) -> dict:
        return {"name": name, "value": value, "level": level, "detail": detail}

    cal = json.loads((run_dir / "calibration.json").read_text())
    tracks = json.loads((run_dir / "tracks.json").read_text())
    players = json.loads((run_dir / "players.json").read_text())
    analysis = json.loads((run_dir / "analysis.json").read_text())
    checks = []

    fit = cal["line_fit_score"]["final"]
    checks.append(check(
        "Court lines", round(fit, 2), "fail" if fit < 0.25 else "warn" if fit < 0.4 else "ok",
        "Share of the court model's lines that land on white lines in the video. Low values mean the corners "
        "were misplaced or the lines are hard to see; distances would then be wrong."))

    processed, skipped = tracks["processed_frames"], tracks["skipped_frames"]
    share = processed / max(1, processed + skipped)
    checks.append(check(
        "Fixed camera", round(share, 2), "fail" if share < 0.5 else "warn" if share < 0.8 else "ok",
        "Share of frames that match the fixed camera view. Other frames (camera moved, people walking past) "
        "are skipped."))

    for pid, p in sorted(players["players"].items()):
        cov = p["coverage"]
        checks.append(check(
            f"{pid} tracked", round(cov, 2), "fail" if cov < 0.5 else "warn" if cov < 0.8 else "ok",
            f"Share of analysed frames in which {pid} was found inside the court area."))

    diag = players["diagnostics"]
    both = max(1, diag["frames_with_both_players"])
    swapped = diag["frames_with_swapped_sides"] / both
    checks.append(check(
        "Player identity", round(1 - swapped, 3), "fail" if swapped > 0.15 else "warn" if swapped > 0.03 else "ok",
        "Players are told apart by shirt colour; frames where they seem to swap ends mean they were confused "
        "(similar shirts, or another person on court)."))

    colours = [p["shirt_colour"] for _, p in sorted(players["players"].items())]
    if len(colours) == 2:
        lab = [cv2.cvtColor(np.uint8([[[int(c[i:i + 2], 16) for i in (5, 3, 1)]]]), cv2.COLOR_BGR2LAB)[0, 0]
               .astype(float) for c in colours]
        lab = [np.array([v[0] * 100 / 255, v[1] - 128, v[2] - 128]) for v in lab]
        de = float(np.linalg.norm(lab[0] - lab[1]))
        checks.append(check(
            "Shirt colours differ", round(de, 1), "warn" if de < 20 else "ok",
            "Colour difference (CIE ΔE) between the two players' shirts; under ~20 they may be mixed up."))

    n_rallies = len(analysis["rallies"])
    checks.append(check("Rallies found", n_rallies, "warn" if n_rallies == 0 else "ok",
                        "Stretches of play detected from the players' speed."))
    return checks


def process(run_dir: Path, corners: np.ndarray, model: str = DEFAULT_MODEL, imgsz: int = DEFAULT_IMGSZ,
            device: str | None = None, names: str = "") -> dict:
    video = run_dir / VIDEO_NAME
    started = time.time()
    # Weight of each step in the overall progress bar (tracking dominates the run time).
    plan = [("calibrate", 0.03), ("track", 0.90), ("identify", 0.03), ("metrics", 0.03), ("analysis", 0.01)]
    labels = {"calibrate": "Calibrating the court", "track": "Tracking the players",
              "identify": "Identifying the players", "metrics": "Measuring movement", "analysis": "Analysing rallies"}
    base = 0.0

    def progress(step: str, frac: float) -> None:
        write_status(run_dir, step=labels[step], progress=round(base + weight * frac, 3))

    write_status(run_dir, state="processing", progress=0.0, error=None, checks=None,
                 corners=corners.round(2).tolist(), started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    try:
        if not video.is_file():
            raise JobError("The prepared video is missing; please upload it again.")
        _, info = open_video(video)
        roi = court_roi(corners, info.width, info.height)
        corner_arg = ",".join(f"{v:.2f}" for v in corners.ravel())
        roi_arg = ",".join(f"{v:.1f}" for v in roi.ravel())
        steps = {
            "calibrate": [str(video), "--points", corner_arg, "--out", str(run_dir),
                          "--background", str(run_dir / BACKGROUND_NAME)],
            "track": [str(video), "--out", str(run_dir), "--roi", roi_arg, "--model", model, "--imgsz", str(imgsz),
                      "--no-video", "--progress"] + (["--device", device] if device else []),
            "identify": [str(run_dir)],
            "metrics": [str(run_dir)] + (["--names", names] if names else []),
            "analysis": [str(run_dir)],
        }
        for step, weight in plan:
            progress(step, 0.0)
            run_step(step, steps[step], run_dir, on_progress=lambda f, s=step: progress(s, f))
            base += weight

        checks = quality_checks(run_dir)
        failed = [c for c in checks if c["level"] == "fail"]
        elapsed = round(time.time() - started, 1)
        if failed:
            reasons = "; ".join(f"{c['name']} ({c['value']})" for c in failed)
            return write_status(run_dir, state="failed", step=None, progress=1.0, checks=checks, elapsed_s=elapsed,
                                error="The analysis did not pass its quality checks, so the numbers would be "
                                      f"misleading: {reasons}. See the checks for what each one means.")
        return write_status(run_dir, state="done", step=None, progress=1.0, checks=checks, elapsed_s=elapsed)
    except JobError as e:
        return write_status(run_dir, state="failed", error=str(e))
    except Exception as e:  # noqa: BLE001
        return write_status(run_dir, state="failed",
                            error="Processing stopped with an unexpected error. Details are in job.log.",
                            detail=str(e)[-2000:])


# ---------------------------------------------------------------- CLI

def main() -> None:
    p = argparse.ArgumentParser(description="Prepare or process one uploaded video.")
    sub = p.add_subparsers(dest="phase", required=True)
    pp = sub.add_parser("prepare", help="check + convert the upload, make the court image")
    pp.add_argument("upload", type=Path)
    pp.add_argument("run_dir", type=Path)
    pr = sub.add_parser("process", help="run the pipeline with the clicked court corners")
    pr.add_argument("run_dir", type=Path)
    pr.add_argument("--corners", type=parse_corners, required=True,
                    help="x,y for far-left, far-right, near-right, near-left (pixels of video.mp4)")
    pr.add_argument("--model", default=DEFAULT_MODEL)
    pr.add_argument("--imgsz", type=int, default=DEFAULT_IMGSZ)
    pr.add_argument("--device", default=None, help="e.g. cpu or 0; default: auto")
    pr.add_argument("--names", default="", help='e.g. "P1=Asha,P2=Ben"')
    args = p.parse_args()

    if args.phase == "prepare":
        status = prepare(args.upload, args.run_dir)
    else:
        status = process(args.run_dir, args.corners, args.model, args.imgsz, args.device, args.names)
    print(json.dumps({k: v for k, v in status.items() if k != "checks"}, indent=2))
    for c in status.get("checks") or []:
        print(f"  [{c['level']:>4}] {c['name']}: {c['value']}")
    sys.exit(0 if status.get("state") in ("needs_corners", "done") else 1)


if __name__ == "__main__":
    main()
