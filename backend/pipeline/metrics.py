"""Milestone 3: map players to the court and compute movement metrics.

Reads players.csv (from pipeline.identify) and calibration.json (from
pipeline.calibrate), converts each foot point to metres on the court and computes
approximate distance, speed and court coverage per player.

How positions become movement:
  1. Each player's positions are split into continuous runs. A run ends at a camera
     cut, when the player is missing for more than --max-gap frames, or when they
     "move" faster than --max-speed (a splice in edited footage, or a bad detection).
     One- or two-frame foot-point flickers are dropped first so they don't break runs.
  2. Short gaps inside a run (incl. dropped flickers) are filled by linear interpolation.
  3. Positions are smoothed (5-frame median, then a --smooth-s moving average) to
     remove foot-point jitter, which would otherwise inflate distance.
  4. Distance is the length of the smoothed path; runs shorter than 0.5 s are ignored.
All values are estimates. See "assumptions" in metrics.json.

Outputs next to players.csv:
  movement.json   smoothed per-frame court positions (input for the 3D viewer)
  metrics.json    per-player distance, speed, court-zone coverage, assumptions
  trails.png      top-down movement paths
  heatmap.png     where each player spends time, in their own half

Usage (from backend/):
  python -m pipeline.metrics ../data/runs/<video-stem>
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import court

PLAYER_COLOURS = {"P1": "#257de0", "P2": "#f47230"}  # categorical slots 1 and 2
DEPTHS = ["front", "mid", "rear"]
SIDES = ["left", "centre", "right"]  # from the player's own view, facing the net


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Court positions and movement metrics per player.")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--max-gap", type=int, default=15, help="Max missing frames bridged inside a run")
    p.add_argument("--max-speed", type=float, default=12.0,
                   help="m/s; faster apparent moves end a run (elite players peak around 6-7 m/s)")
    p.add_argument("--smooth-s", type=float, default=0.3, help="Moving-average window in seconds")
    p.add_argument("--min-run-s", type=float, default=0.5, help="Runs shorter than this are ignored")
    p.add_argument("--names", default="", help='Display names, e.g. "P1=Lakshya Sen,P2=Yushi Tanaka" '
                                               "(check players.mp4 for who is P1)")
    return p.parse_args()


def rolling(values: np.ndarray, window: int, fn) -> np.ndarray:
    if window <= 1 or len(values) < window:
        return values.copy()
    half = window // 2
    padded = np.pad(values, (half, half), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, window)
    return fn(windows, axis=1)


def smooth(xy: np.ndarray, window: int) -> np.ndarray:
    out = np.empty_like(xy)
    for k in range(2):
        out[:, k] = rolling(rolling(xy[:, k], 5, np.median), window, np.mean)
    return out


def segment_of(frames: np.ndarray, segments: list[list[int]]) -> np.ndarray:
    seg = np.full(len(frames), -1)
    for i, (a, b) in enumerate(segments):
        seg[(frames >= a) & (frames <= b)] = i
    return seg


def _bounds(breaks: np.ndarray, n: int) -> list[tuple[int, int]]:
    cut_at = np.flatnonzero(breaks) + 1
    b = np.concatenate([[0], cut_at, [n]])
    return [(int(x), int(y)) for x, y in zip(b[:-1], b[1:])]


def spike_mask(xy: np.ndarray, window: int = 7, threshold_m: float = 0.5) -> np.ndarray:
    """True for points far from the rolling median of their neighbours (Hampel-style).
    Catches one- or two-frame foot-point flickers, mostly at the far end of the court
    where one pixel is ~9 cm, without touching real movement, which is smooth."""
    med = np.stack([rolling(xy[:, k], window, np.median) for k in range(2)], axis=1)
    return np.linalg.norm(xy - med, axis=1) > threshold_m


def split_runs(frames: np.ndarray, xy: np.ndarray, seg: np.ndarray, fps: float, max_gap: int,
               max_speed: float, splice_min_m: float = 1.0) -> tuple[list[np.ndarray], int, int]:
    """Index arrays of continuous runs, plus counts of removed spikes and speed breaks.

    1. Split at camera cuts and long gaps.
    2. Drop flicker spikes inside each piece (interpolation fills them later).
    3. Split what remains where the player "moves" impossibly fast in one frame AND the
       5-frame median position before and after differs by more than splice_min_m:
       a lasting jump, i.e. a splice in edited footage or a wrong detection.
    """
    pieces = _bounds((seg[1:] != seg[:-1]) | (np.diff(frames) > max_gap + 1), len(frames))
    runs, spikes, speed_breaks = [], 0, 0
    for a, b in pieces:
        idx = np.arange(a, b)
        bad = spike_mask(xy[idx])
        spikes += int(bad.sum())
        idx = idx[~bad]
        if len(idx) < 2:
            if len(idx):
                runs.append(idx)
            continue
        gaps = np.diff(frames[idx])
        p = xy[idx]
        speed = np.linalg.norm(np.diff(p, axis=0), axis=1) / (gaps / fps)
        # A fast step only breaks the run if the position shift lasts (splice); far-court
        # foot-point noise also makes fast steps but the player stays where they were.
        lasting = np.zeros(len(speed), bool)
        for i in np.flatnonzero(speed > max_speed):
            before = np.median(p[max(0, i - 4):i + 1], axis=0)
            after = np.median(p[i + 1:i + 6], axis=0)
            lasting[i] = np.linalg.norm(after - before) > splice_min_m
        speed_breaks += int(lasting.sum())
        runs.extend(idx[s:e] for s, e in _bounds(lasting | (gaps > max_gap + 1), len(idx)))
    return runs, spikes, speed_breaks


def own_half(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(lateral, depth) in the player's own frame: depth = metres from the net,
    lateral > 0 = the player's right when facing the net."""
    far = y > 0
    return np.where(far, -x, x), np.abs(y)


def zone_shares(lat: np.ndarray, depth: np.ndarray) -> dict:
    third_d = court.HALF_L / 3
    third_w = 2 * court.SINGLES_HALF_W / 3
    d_idx = np.clip((depth // third_d).astype(int), 0, 2)
    s_idx = np.where(lat < -third_w / 2, 0, np.where(lat > third_w / 2, 2, 1))
    n = len(lat)
    grid = {f"{DEPTHS[d]}-{SIDES[s]}": round(float(np.sum((d_idx == d) & (s_idx == s)) / n), 4)
            for d in range(3) for s in range(3)}
    return {
        "zones": grid,
        "depth": {DEPTHS[d]: round(float(np.mean(d_idx == d)), 4) for d in range(3)},
        "side": {SIDES[s]: round(float(np.mean(s_idx == s)), 4) for s in range(3)},
        "zone_edges_m": {"depth_from_net": [0, round(third_d, 2), round(2 * third_d, 2), "baseline+"],
                         "lateral_centre_half_width": round(third_w / 2, 2)},
    }


def main() -> None:
    args = parse_args()
    run = args.run_dir
    calib = json.loads((run / "calibration.json").read_text())
    tracks_meta = json.loads((run / "tracks.json").read_text())
    players_meta = json.loads((run / "players.json").read_text())["players"]
    H = np.array(calib["homography_image_to_court"])
    fps = tracks_meta["video"]["fps"]
    segments = tracks_meta["main_view_segments"]
    window = max(1, int(round(args.smooth_s * fps)) | 1)  # odd
    names = dict(part.split("=", 1) for part in args.names.split(",") if "=" in part)

    raw: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    with open(run / "players.csv", newline="") as f:
        for r in csv.DictReader(f):
            raw[r["player"]].append((int(r["frame"]), float(r["foot_x"]), float(r["foot_y"])))

    movement = {"fps": fps, "frame_count": tracks_meta["video"]["frame_count"],
                "duration_s": tracks_meta["video"]["duration_s"],
                "min_run_s": args.min_run_s, "court": {"length_m": court.LENGTH, "width_m": court.WIDTH,
                                      "singles_width_m": 2 * court.SINGLES_HALF_W},
                "coordinates": calib["court_model"], "main_view_segments": segments, "players": {}}
    metrics = {"players": {}}
    for name in sorted(raw):
        data = np.array(raw[name])
        frames = data[:, 0].astype(int)
        xy = court.to_court(H, data[:, 1:3])
        seg = segment_of(frames, segments)
        runs, spikes, speed_breaks = split_runs(frames, xy, seg, fps, args.max_gap, args.max_speed)

        out_frames, out_xy, run_ids = [], [], []
        dist_raw = dist_smooth = tracked_s = 0.0
        speeds = []
        used_runs = 0
        for idx in runs:
            f_run, p_run = frames[idx], xy[idx]
            full = np.arange(f_run[0], f_run[-1] + 1)
            filled = np.stack([np.interp(full, f_run, p_run[:, k]) for k in range(2)], axis=1)
            sm = smooth(filled, window)
            out_frames.append(full)
            out_xy.append(sm)
            run_ids.append(np.full(len(full), len(run_ids)))  # viewer breaks trails between runs
            duration = len(full) / fps
            if duration < args.min_run_s:
                continue
            used_runs += 1
            tracked_s += duration
            dist_raw += float(np.linalg.norm(np.diff(filled, axis=0), axis=1).sum())
            steps = np.linalg.norm(np.diff(sm, axis=0), axis=1)
            dist_smooth += float(steps.sum())
            speeds.append(steps * fps)

        all_frames = np.concatenate(out_frames)
        all_xy = np.concatenate(out_xy)
        all_speed = np.concatenate(speeds) if speeds else np.zeros(1)
        lat, depth = own_half(all_xy[:, 0], all_xy[:, 1])
        outside = (np.abs(all_xy[:, 0]) > court.HALF_W + 0.5) | (np.abs(all_xy[:, 1]) > court.HALF_L + 0.5)

        movement["players"][name] = {
            "name": names.get(name, name),
            "shirt_colour": players_meta[name]["shirt_colour"],
            "chart_colour": PLAYER_COLOURS.get(name, "#666666"),
            "frames": all_frames.tolist(),
            "x": all_xy[:, 0].round(3).tolist(),
            "y": all_xy[:, 1].round(3).tolist(),
            "run": np.concatenate(run_ids).tolist(),
        }
        minutes = tracked_s / 60
        metrics["players"][name] = {
            "name": names.get(name, name),
            "shirt_colour": players_meta[name]["shirt_colour"],
            "tracked_time_s": round(tracked_s, 1),
            "distance_m": round(dist_smooth, 1),
            "distance_unsmoothed_m": round(dist_raw, 1),
            "distance_per_min_m": round(dist_smooth / minutes, 1) if minutes else 0.0,
            "speed_m_s": {"mean": round(dist_smooth / tracked_s, 2) if tracked_s else 0.0,
                          "median": round(float(np.median(all_speed)), 2),
                          "p95": round(float(np.percentile(all_speed, 95)), 2),
                          "max": round(float(all_speed.max()), 2)},
            "runs_used": used_runs,
            "runs_total": len(runs),
            "spikes_removed": spikes,
            "speed_breaks": speed_breaks,
            "share_outside_court": round(float(outside.mean()), 4),
            "coverage": zone_shares(lat, depth),
        }

    metrics["assumptions"] = [
        "Positions come from one fixed camera: the bottom-centre of each player's box is taken as the point "
        "where they stand on the court floor. Jumps and lunges move this point, so positions are approximate.",
        f"Court calibration fits the BWF court model to the painted lines (line fit {calib['line_fit_score']['final']}).",
        f"Distance uses positions smoothed over {args.smooth_s}s; distance_unsmoothed_m shows how much "
        "foot-point jitter would add.",
        f"Movement is not counted across camera cuts, gaps over {args.max_gap} frames, or apparent speeds above "
        f"{args.max_speed} m/s (splices in edited footage, detection errors).",
        "Distance and speed are not validated against ground truth; compare players and matches with each other "
        "rather than treating values as exact.",
        "Coverage zones split each player's own half into thirds by depth (from the net) and by singles width, "
        "seen from the player facing the net.",
    ]
    metrics["settings"] = vars(args) | {"run_dir": str(args.run_dir)}
    (run / "movement.json").write_text(json.dumps(movement, separators=(",", ":")))
    (run / "metrics.json").write_text(json.dumps(metrics, indent=2))

    for name, m in metrics["players"].items():
        print(f"{name} {m['name']} (shirt {m['shirt_colour']}): {m['distance_m']:.0f} m in {m['tracked_time_s'] / 60:.1f} min "
              f"tracked ({m['distance_per_min_m']:.0f} m/min; unsmoothed {m['distance_unsmoothed_m']:.0f} m), "
              f"speed median {m['speed_m_s']['median']} / p95 {m['speed_m_s']['p95']} m/s, "
              f"{m['spikes_removed']} spikes removed, {m['speed_breaks']} speed breaks, "
              f"{m['share_outside_court']:.1%} outside court")
        d = m["coverage"]["depth"]
        print(f"    depth front/mid/rear: {d['front']:.0%} / {d['mid']:.0%} / {d['rear']:.0%}")

    from .charts import heatmap_chart, trails_chart  # matplotlib only needed here
    trails_chart(movement, run / "trails.png")
    heatmap_chart(movement, metrics, run / "heatmap.png")
    print(f"Wrote movement.json, metrics.json, trails.png, heatmap.png to {run}")


if __name__ == "__main__":
    main()
