"""Milestones 1-2: detect players with YOLO and keep their IDs with ByteTrack.

Frames that are not from the fixed main camera (close-ups, replays) are skipped,
and the tracker is reset after each cut. ByteTrack IDs are still per-shot; the
follow-up step pipeline.identify merges them into the two players.

Outputs (in data/runs/<video-stem>/ by default):
  tracked.mp4   annotated video: boxes, track IDs, foot points, skipped frames
  tracks.csv    one row per tracked person per processed frame, incl. shirt colour
  tracks.json   video metadata, run settings, main-camera segments, per-track summary

Usage (from backend/):
  python -m pipeline.track ../data/videos/match.mp4 --roi 90,360,550,360,485,98,160,98
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from .video import iter_sampled_frames, open_video
from .views import DEFAULT_THRESHOLD, build_reference, view_difference

PERSON_CLASS = 0
DEFAULT_TRACKER = Path(__file__).with_name("bytetrack_badminton.yaml")
CSV_FIELDS = ["frame", "time_s", "track_id", "conf", "x1", "y1", "x2", "y2", "foot_x", "foot_y",
              "torso_l", "torso_a", "torso_b"]


def parse_polygon(text: str) -> np.ndarray:
    vals = [float(v) for v in text.split(",")]
    if len(vals) < 6 or len(vals) % 2:
        raise argparse.ArgumentTypeError("--roi needs at least 3 x,y pairs, e.g. 10,700,1270,700,640,200")
    return np.array(vals, dtype=np.float32).reshape(-1, 2)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Track badminton players with YOLO + ByteTrack.")
    p.add_argument("video", type=Path)
    p.add_argument("--model", default="yolo11m.pt", help="Ultralytics weights (downloaded on first use)")
    p.add_argument("--tracker", default=str(DEFAULT_TRACKER), help="Ultralytics tracker config")
    p.add_argument("--conf", type=float, default=0.1,
                   help="Detection threshold passed to the tracker (new IDs still need new_track_thresh)")
    p.add_argument("--imgsz", type=int, default=1280, help="Inference size; large helps the far-court player")
    p.add_argument("--every", type=int, default=1,
                   help="Process every Nth frame. Keep at 1 for tracking; larger strides cause ID switches")
    p.add_argument("--max-frames", type=int, default=None, help="Stop after N processed frames (quick tests)")
    p.add_argument("--roi", type=parse_polygon, default=None,
                   help="Pixel polygon x1,y1,x2,y2,... around the court; people whose feet fall outside "
                        "(umpire, line judges, crowd) are dropped from the output")
    p.add_argument("--view-threshold", type=float, default=DEFAULT_THRESHOLD,
                   help="Max difference from the main-camera reference; above it a frame is skipped. "
                        "Use a negative value to disable the check")
    p.add_argument("--device", default=None, help="e.g. 0 for first GPU, cpu; default: auto")
    p.add_argument("--out", type=Path, default=None, help="Output folder")
    p.add_argument("--no-video", action="store_true", help="Skip writing the annotated video")
    p.add_argument("--progress", action="store_true",
                   help="Print machine-readable 'PROGRESS <frame> <total>' lines (used by pipeline.job)")
    return p.parse_args()


def track_color(track_id: int) -> tuple[int, int, int]:
    rng = np.random.default_rng(track_id * 7919)
    return tuple(int(c) for c in rng.integers(60, 256, size=3))


def torso_lab(frame: np.ndarray, x1: float, y1: float, x2: float, y2: float) -> tuple[int, int, int]:
    """Median Lab colour of the shirt area (middle of the box, upper half of the body)."""
    w, h = x2 - x1, y2 - y1
    tx1, tx2 = int(x1 + 0.3 * w), int(np.ceil(x2 - 0.3 * w))
    ty1, ty2 = int(y1 + 0.2 * h), int(np.ceil(y1 + 0.5 * h))
    fh, fw = frame.shape[:2]
    tx1, ty1 = max(0, tx1), max(0, ty1)
    tx2, ty2 = min(fw, max(tx1 + 1, tx2)), min(fh, max(ty1 + 1, ty2))
    lab = cv2.cvtColor(frame[ty1:ty2, tx1:tx2], cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return tuple(int(v) for v in np.median(lab, axis=0))


def reset_tracker(model: YOLO) -> None:
    predictor = getattr(model, "predictor", None)
    for tracker in getattr(predictor, "trackers", None) or []:
        tracker.reset()


def draw(frame: np.ndarray, people: list[dict], roi: np.ndarray | None, frame_idx: int, t: float) -> None:
    if roi is not None:
        cv2.polylines(frame, [roi.astype(np.int32)], True, (0, 200, 255), 1)
    for p in people:
        color = track_color(p["track_id"])
        x1, y1, x2, y2 = (int(round(p[k])) for k in ("x1", "y1", "x2", "y2"))
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        cv2.putText(frame, f"ID {p['track_id']} {p['conf']:.2f}", (x1, max(12, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)
        cv2.circle(frame, (int(p["foot_x"]), int(p["foot_y"])), 3, (0, 0, 255), -1)
    cv2.putText(frame, f"frame {frame_idx}  t={t:.2f}s  tracked={len(people)}", (10, frame.shape[0] - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)


def main() -> None:
    args = parse_args()
    cap, info = open_video(args.video)
    out_dir = args.out or Path(__file__).resolve().parents[2] / "data" / "runs" / args.video.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"{info.width}x{info.height} @ {info.fps:.2f} fps, {info.frame_count} frames "
          f"({info.duration_s:.1f}s). Writing to {out_dir}")

    reference = None
    if args.view_threshold >= 0:
        print("Building main-camera reference...")
        reference = build_reference(cap)

    model = YOLO(args.model)
    writer = None
    if not args.no_video:
        writer = cv2.VideoWriter(str(out_dir / "tracked.mp4"), cv2.VideoWriter_fourcc(*"mp4v"),
                                 info.fps / max(1, args.every), (info.width, info.height))

    rows: list[dict] = []
    people_per_frame: Counter[int] = Counter()
    segments: list[list[int]] = []  # contiguous runs of processed main-camera frames [first, last]
    processed = skipped = 0
    in_main_view = False
    # ByteTrack restarts IDs at 1 after a reset; offset them so IDs stay unique across cuts.
    id_offset = max_id = 0

    for idx, frame in iter_sampled_frames(cap, args.every, args.max_frames):
        t = idx / info.fps
        if args.progress and idx % 30 == 0:
            print(f"PROGRESS {idx} {info.frame_count}", flush=True)
        if reference is not None and view_difference(frame, reference) > args.view_threshold:
            skipped += 1
            in_main_view = False
            if writer is not None:
                cv2.putText(frame, "SKIPPED: not main camera", (10, 30), cv2.FONT_HERSHEY_SIMPLEX,
                            0.8, (0, 0, 255), 2)
                writer.write(frame)
            continue
        if not in_main_view:
            reset_tracker(model)  # after a cut, old tracks would latch onto wrong people
            id_offset = max_id
            segments.append([idx, idx])
            in_main_view = True
        segments[-1][1] = idx

        result = model.track(frame, persist=True, tracker=args.tracker, classes=[PERSON_CLASS],
                             conf=args.conf, imgsz=args.imgsz, device=args.device, verbose=False)[0]
        people = []
        boxes = result.boxes
        if boxes is not None and boxes.id is not None:
            for (x1, y1, x2, y2), tid, conf in zip(boxes.xyxy.cpu().numpy().tolist(),
                                                   boxes.id.int().cpu().tolist(),
                                                   boxes.conf.cpu().tolist()):
                tid += id_offset
                max_id = max(max_id, tid)
                # Foot point: bottom-centre of the box, the best single-camera estimate of
                # where the player stands on the court plane (used for court mapping later).
                foot = ((x1 + x2) / 2, y2)
                if args.roi is not None and cv2.pointPolygonTest(args.roi, foot, False) < 0:
                    continue
                tl, ta, tb = torso_lab(frame, x1, y1, x2, y2)
                people.append({"frame": idx, "time_s": round(t, 4), "track_id": tid, "conf": round(conf, 3),
                               "x1": round(x1, 1), "y1": round(y1, 1), "x2": round(x2, 1), "y2": round(y2, 1),
                               "foot_x": round(foot[0], 1), "foot_y": round(foot[1], 1),
                               "torso_l": tl, "torso_a": ta, "torso_b": tb})
        rows.extend(people)
        people_per_frame[len(people)] += 1
        processed += 1

        if writer is not None:
            draw(frame, people, args.roi, idx, t)
            writer.write(frame)
        if processed % 500 == 0:
            print(f"  video frame {idx}: {processed} processed, {skipped} skipped")

    cap.release()
    if writer is not None:
        writer.release()

    with open(out_dir / "tracks.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)

    by_id: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_id[r["track_id"]].append(r)
    tracks = sorted(
        ({"track_id": tid, "frames": len(rs), "first_frame": rs[0]["frame"], "last_frame": rs[-1]["frame"],
          "coverage": round(len(rs) / processed, 3) if processed else 0.0,
          "mean_conf": round(sum(r["conf"] for r in rs) / len(rs), 3)} for tid, rs in by_id.items()),
        key=lambda s: s["frames"], reverse=True)
    summary = {
        "video": info.to_dict(),
        "settings": {k: (v.tolist() if isinstance(v, np.ndarray) else str(v) if isinstance(v, Path) else v)
                     for k, v in vars(args).items()},
        "processed_frames": processed,
        "skipped_frames": skipped,
        "main_view_segments": segments,
        "people_per_frame": {str(k): v for k, v in sorted(people_per_frame.items())},
        "tracks": tracks,
    }
    (out_dir / "tracks.json").write_text(json.dumps(summary, indent=2))

    print(f"\nDone: {processed} frames tracked, {skipped} skipped (not main camera), "
          f"{len(segments)} main-camera segments, {len(rows)} detections, {len(tracks)} track IDs.")
    print("People tracked per frame:", dict(sorted(people_per_frame.items())))
    print("Longest tracks:")
    for s in tracks[:8]:
        print(f"  ID {s['track_id']:>4}: {s['frames']:>6} frames, coverage {s['coverage']:.2f}, "
              f"frames {s['first_frame']}-{s['last_frame']}, mean conf {s['mean_conf']:.2f}")
    print("Next: python -m pipeline.identify", out_dir)


if __name__ == "__main__":
    main()
