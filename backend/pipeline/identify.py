"""Milestone 2 follow-up: merge ByteTrack IDs into the two singles players.

ByteTrack IDs break at camera cuts, missed detections and fast lunges, and the
players change ends between games, so track IDs alone are not player identities.
This step groups tracks by shirt colour (the two players wear different colours
in almost every match):

  1. Drop very short tracks (usually spurious detections).
  2. Cluster the shirt colour of every remaining detection into two groups.
  3. Give each track the group most of its detections fall in.
  4. Where two tracks claim the same player in one frame, keep the longer track.

It also checks side consistency: within one continuous main-camera shot the two
players never swap ends, so frames where they appear swapped point to a wrong
identity (or a spurious person) worth inspecting.

Outputs next to tracks.csv:
  players.csv   frame, time_s, player (P1/P2), track_id, box, foot point
  players.json  per-player shirt colour, coverage, merged track IDs, diagnostics
  players.mp4   (with --video) annotated video labelled by player

Usage (from backend/):
  python -m pipeline.identify ../data/runs/<video-stem> --video
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

OUT_FIELDS = ["frame", "time_s", "player", "track_id", "conf", "x1", "y1", "x2", "y2", "foot_x", "foot_y"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Assign ByteTrack IDs to the two players by shirt colour.")
    p.add_argument("run_dir", type=Path, help="Folder containing tracks.csv and tracks.json")
    p.add_argument("--min-track-frames", type=int, default=10, help="Ignore tracks shorter than this")
    p.add_argument("--min-side-run", type=int, default=30,
                   help="A change of ends shorter than this many frames counts as a wrong identity")
    p.add_argument("--video", action="store_true", help="Also render players.mp4 for inspection")
    return p.parse_args()


def lab_to_hex(lab: np.ndarray) -> str:
    bgr = cv2.cvtColor(np.uint8([[np.clip(lab, 0, 255)]]), cv2.COLOR_LAB2BGR)[0, 0]
    return "#{:02x}{:02x}{:02x}".format(int(bgr[2]), int(bgr[1]), int(bgr[0]))


def load_rows(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    ints = {"frame", "track_id", "torso_l", "torso_a", "torso_b"}  # track_id is made a string later
    return [{k: (int(v) if k in ints else float(v)) for k, v in r.items()} for r in rows]


def segment_index(frame: int, segments: list[list[int]]) -> int:
    for i, (a, b) in enumerate(segments):
        if a <= frame <= b:
            return i
    return -1


def main() -> None:
    args = parse_args()
    meta = json.loads((args.run_dir / "tracks.json").read_text())
    rows = load_rows(args.run_dir / "tracks.csv")
    processed = meta["processed_frames"]
    segments = meta.get("main_view_segments") or [[0, meta["video"]["frame_count"]]]
    # The tracker is reset after every camera cut, and ByteTrack restarts its ID counter
    # on reset, so the same number can belong to different people in different segments.
    # Make IDs unique by prefixing the segment number.
    for r in rows:
        r["track_id"] = f"{segment_index(r['frame'], segments)}-{r['track_id']}"

    track_len = Counter(r["track_id"] for r in rows)
    kept = [r for r in rows if track_len[r["track_id"]] >= args.min_track_frames]
    dropped_tracks = sorted(t for t, n in track_len.items() if n < args.min_track_frames)
    if len({r["track_id"] for r in kept}) < 2:
        raise SystemExit("Fewer than two usable tracks; check tracks.csv / lower --min-track-frames.")

    # 2-means on shirt colour of every detection.
    colours = np.array([[r["torso_l"], r["torso_a"], r["torso_b"]] for r in kept], dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 0.1)
    _, labels, centres = cv2.kmeans(colours, 2, None, criteria, 10, cv2.KMEANS_PP_CENTERS)
    labels = labels.ravel()

    votes: dict[int, Counter] = defaultdict(Counter)
    for r, lab in zip(kept, labels):
        votes[r["track_id"]][int(lab)] += 1
    track_cluster = {t: c.most_common(1)[0][0] for t, c in votes.items()}
    track_purity = {t: c.most_common(1)[0][1] / sum(c.values()) for t, c in votes.items()}

    # Per frame, keep one detection per player: the one from the longest track, then highest confidence.
    by_frame: dict[int, dict[int, dict]] = defaultdict(dict)
    conflicts = 0
    for r in kept:
        c = track_cluster[r["track_id"]]
        current = by_frame[r["frame"]].get(c)
        if current is not None:
            conflicts += 1
            if (track_len[current["track_id"]], current["conf"]) >= (track_len[r["track_id"]], r["conf"]):
                continue
        by_frame[r["frame"]][c] = r

    # Name players: P1 is whoever is nearer the camera (larger foot_y) the first time both are seen.
    first_both = next((by_frame[f] for f in sorted(by_frame) if len(by_frame[f]) == 2), None)
    if first_both is not None and first_both[0]["foot_y"] < first_both[1]["foot_y"]:
        names = {1: "P1", 0: "P2"}
    else:
        names = {0: "P1", 1: "P2"}

    # Side consistency. Players only change ends between games, so within a main-camera
    # segment the near-side player should stay the same, except for at most a lasting change
    # at a splice in edited footage. Short-lived flips mean a wrong identity in those frames.
    seg_sides: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for f in sorted(by_frame):
        players = by_frame[f]
        if len(players) == 2:
            seg_sides[segment_index(f, segments)].append((f, max(players, key=lambda c: players[c]["foot_y"])))
    both_frames = sum(len(v) for v in seg_sides.values())
    short_flips: list[list[int]] = []   # [first_frame, last_frame, n_frames] of brief wrong-side runs
    end_changes: list[int] = []         # frames where the near-side player changes for good
    for sides in seg_sides.values():
        runs: list[list[int]] = []      # [near_cluster, first_frame, last_frame, n_frames]
        for f, near in sides:
            if runs and runs[-1][0] == near:
                runs[-1][2], runs[-1][3] = f, runs[-1][3] + 1
            else:
                runs.append([near, f, f, 1])
        settled = None  # near-side player of the last run long enough to trust
        for near, a, b, n in runs:
            if len(runs) > 1 and n < args.min_side_run:
                short_flips.append([a, b, n])
                continue
            if settled is not None and near != settled:
                end_changes.append(a)
            settled = near
    swapped_frames = sum(n for _, _, n in short_flips)

    out_rows = []
    for f in sorted(by_frame):
        for c, r in sorted(by_frame[f].items(), key=lambda kv: names[kv[0]]):
            out_rows.append({"player": names[c], **{k: r[k] for k in OUT_FIELDS if k != "player"}})
    with open(args.run_dir / "players.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_FIELDS)
        w.writeheader()
        w.writerows(out_rows)

    players = {}
    for c in (0, 1):
        tids = sorted(t for t, tc in track_cluster.items() if tc == c)
        frames = sum(1 for p in by_frame.values() if c in p)
        players[names[c]] = {
            "shirt_colour": lab_to_hex(centres[c]),
            "frames": frames,
            "coverage": round(frames / processed, 3) if processed else 0.0,
            "track_ids": tids,
        }
    impure = sorted((t for t, p in track_purity.items() if p < 0.8), key=lambda t: -track_len[t])
    impure_frames = sum(track_len[t] for t in impure)
    summary = {
        "players": dict(sorted(players.items())),
        "diagnostics": {
            "processed_frames": processed,
            "dropped_short_tracks": dropped_tracks,
            "same_player_conflicts": conflicts,
            "frames_with_both_players": both_frames,
            "frames_with_swapped_sides": swapped_frames,
            "brief_side_flips": short_flips,
            "end_changes_at_frames": sorted(end_changes),
            "mixed_colour_tracks": [{"track_id": t, "frames": track_len[t], "purity": round(track_purity[t], 2)}
                                    for t in impure],
        },
    }
    (args.run_dir / "players.json").write_text(json.dumps(summary, indent=2))

    print(f"Assigned {len(track_cluster)} tracks to two players "
          f"({len(dropped_tracks)} short tracks dropped, {conflicts} same-player conflicts resolved).")
    for name, p in sorted(players.items()):
        print(f"  {name}: shirt {p['shirt_colour']}, in {p['frames']}/{processed} tracked frames "
              f"({p['coverage']:.0%}), from {len(p['track_ids'])} track IDs")
    if both_frames:
        print(f"Side consistency: {swapped_frames}/{both_frames} frames with players on unexpected ends "
              f"({swapped_frames / both_frames:.2%}) in {len(short_flips)} brief flips; "
              f"lasting end changes inside a shot at frames {sorted(end_changes)}")
    if impure:
        print(f"{len(impure)} tracks ({impure_frames} detections) with mixed shirt colours "
              f"(possible ID switch between players): {impure[:10]}")

    if args.video:
        render(meta["video"]["path"], by_frame, names, centres, args.run_dir / "players.mp4")


def render(video_path: str, by_frame: dict, names: dict, centres: np.ndarray, out: Path) -> None:
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    box_colour = {}
    for c in (0, 1):
        bgr = cv2.cvtColor(np.uint8([[np.clip(centres[c], 0, 255)]]), cv2.COLOR_LAB2BGR)[0, 0]
        # Draw in a saturated version of the shirt colour so white/grey shirts stay visible.
        box_colour[c] = (0, 255, 255) if int(bgr.max()) - int(bgr.min()) < 40 else tuple(int(v) for v in bgr)
    idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        for c, r in by_frame.get(idx, {}).items():
            x1, y1, x2, y2 = (int(round(r[k])) for k in ("x1", "y1", "x2", "y2"))
            cv2.rectangle(frame, (x1, y1), (x2, y2), box_colour[c], 2)
            cv2.putText(frame, f"{names[c]} (id {r['track_id']})", (x1, max(12, y1 - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, box_colour[c], 1)
            cv2.circle(frame, (int(r["foot_x"]), int(r["foot_y"])), 3, (0, 0, 255), -1)
        cv2.putText(frame, f"frame {idx}  t={idx / fps:.2f}s", (10, size[1] - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        writer.write(frame)
        idx += 1
    cap.release()
    writer.release()
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
