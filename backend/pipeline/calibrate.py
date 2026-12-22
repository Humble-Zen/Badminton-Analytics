"""Milestone 3: calibrate the court (image pixels -> metres on the court floor).

Give the four outer court corners (doubles lines) in pixel coordinates, either on
the command line or by clicking them. The rough corners are then refined so the
whole projected court model (every painted line) sits on the white lines of an
empty-court image, which corrects a few pixels of clicking error.

Outputs in data/runs/<video-stem>/:
  calibration.json         corners, homography, fit quality
  calibration_overlay.png  projected court lines over the empty court: check this

Usage (from backend/):
  python -m pipeline.calibrate ../data/videos/match.mp4 --points 185,121,457,121,525,345,111,345
  python -m pipeline.calibrate ../data/videos/match.mp4 --click
Corner order: far-left, far-right, near-right, near-left (as seen from the camera).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from . import court
from .video import open_video
from .views import build_reference, empty_court


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Calibrate the court from its four outer corners.")
    p.add_argument("video", type=Path)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--points", help="x,y for far-left, far-right, near-right, near-left corners")
    src.add_argument("--click", action="store_true", help="Click the four corners in a window")
    p.add_argument("--no-refine", action="store_true", help="Use the given corners exactly")
    p.add_argument("--out", type=Path, default=None, help="Output folder (default data/runs/<video-stem>)")
    p.add_argument("--background", type=Path, default=None,
                   help="Existing empty-court image to use instead of building one from the video")
    return p.parse_args()


def click_corners(image: np.ndarray, scale: int = 2) -> np.ndarray:
    big = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    pts: list[tuple[float, float]] = []
    win = "Click corners: " + ", ".join(court.CORNER_NAMES) + "  (Backspace undo, Esc cancel)"

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONDOWN and len(pts) < 4:
            pts.append((x / scale, y / scale))

    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)
    while len(pts) < 4:
        view = big.copy()
        for i, (x, y) in enumerate(pts):
            cv2.circle(view, (int(x * scale), int(y * scale)), 5, (0, 0, 255), -1)
            cv2.putText(view, court.CORNER_NAMES[i], (int(x * scale) + 6, int(y * scale) - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
        if len(pts) < 4:
            cv2.putText(view, f"Click {court.CORNER_NAMES[len(pts)]}", (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        cv2.imshow(win, view)
        key = cv2.waitKey(20) & 0xFF
        if key == 27:
            raise SystemExit("Calibration cancelled")
        if key == 8 and pts:
            pts.pop()
    cv2.destroyWindow(win)
    return np.array(pts, dtype=np.float64)


def image_scale(image: np.ndarray) -> float:
    """Image width relative to the 640 px video the calibration settings were tuned on."""
    return max(1.0, image.shape[1] / 640.0)


def line_mask(image: np.ndarray) -> np.ndarray:
    """Soft map of court-line pixels, blurred so the fit has a smooth slope towards each line.

    Uses a white top-hat (pixel brightness minus its local background) rather than an
    absolute "is it white" test: in low-resolution, compressed video thin far-court and
    horizontal lines are greyish, but still clearly brighter than the floor around them.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    tophat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))
    sat = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[..., 1]
    lines = np.clip(tophat.astype(np.float32) / 40.0, 0, 1) * (sat < 110)
    return cv2.GaussianBlur(lines, (0, 0), 1.0)


def fit_score(corners: np.ndarray, mask: np.ndarray, samples: np.ndarray) -> float:
    pts = court.to_image(court.homography(corners), samples).astype(np.float32)
    vals = cv2.remap(mask, pts[:, 0].reshape(1, -1), pts[:, 1].reshape(1, -1), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return float(vals.mean())


def refine(corners: np.ndarray, mask: np.ndarray, max_shift: float = 8.0, scale: float = 1.0) -> np.ndarray:
    """Coordinate descent on the 8 corner coordinates, from 2 px steps down to 1/8 px (x scale)."""
    samples = court.sample_lines()
    best = corners.copy()
    best_score = fit_score(best, mask, samples)
    max_shift *= scale
    for step in (2.0 * scale, 1.0 * scale, 0.5 * scale, 0.25 * scale, 0.125 * scale):
        improved = True
        while improved:
            improved = False
            for i in range(4):
                for j in range(2):
                    for d in (-step, step):
                        cand = best.copy()
                        cand[i, j] += d
                        if abs(cand[i, j] - corners[i, j]) > max_shift:
                            continue
                        s = fit_score(cand, mask, samples)
                        if s > best_score:
                            best, best_score, improved = cand, s, True
    return best


def main() -> None:
    args = parse_args()
    cap, info = open_video(args.video)
    out_dir = args.out or Path(__file__).resolve().parents[2] / "data" / "runs" / args.video.stem
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.background is not None:
        background = cv2.imread(str(args.background))
        if background is None:
            raise SystemExit(f"Could not read background image: {args.background}")
        cap.release()
    else:
        print("Building empty-court image from main-camera frames...")
        background = empty_court(cap, build_reference(cap))
        cap.release()
    if args.background is None or args.background.resolve() != (out_dir / "empty_court.png").resolve():
        cv2.imwrite(str(out_dir / "empty_court.png"), background)

    if args.click:
        given = click_corners(background)
    else:
        vals = [float(v) for v in args.points.split(",")]
        if len(vals) != 8:
            raise SystemExit("--points needs exactly 8 numbers: four x,y corners")
        given = np.array(vals).reshape(4, 2)

    mask = line_mask(background)
    samples = court.sample_lines()
    score_given = fit_score(given, mask, samples)
    corners = given if args.no_refine else refine(given, mask, scale=image_scale(background))
    score = fit_score(corners, mask, samples)
    H = court.homography(corners)

    # Per-line fit, so a single badly placed line is visible in the numbers too.
    per_line = {}
    names = ["far baseline", "near baseline", "left doubles side", "right doubles side", "left singles side",
             "right singles side", "far short service", "near short service", "far doubles long service",
             "near doubles long service", "far centre", "near centre"]
    for name, (a, b) in zip(names, court.LINES):
        t = np.linspace(0, 1, 60)[:, None]
        seg = np.array(a) + (np.array(b) - np.array(a)) * t
        pts = court.to_image(H, seg).astype(np.float32)
        vals = cv2.remap(mask, pts[:, 0].reshape(1, -1), pts[:, 1].reshape(1, -1), cv2.INTER_LINEAR)
        per_line[name] = round(float(vals.mean()), 3)

    overlay = court.draw_court(background.copy(), H, (0, 0, 255), 1)
    for (x, y), name in zip(corners, court.CORNER_NAMES):
        cv2.circle(overlay, (int(round(x)), int(round(y))), 3, (0, 255, 255), -1)
    cv2.imwrite(str(out_dir / "calibration_overlay.png"), overlay)

    result = {
        "video": info.to_dict(),
        "court_model": "BWF doubles court 13.40 x 6.10 m, origin at net centre, +y towards far baseline",
        "corner_order": court.CORNER_NAMES,
        "given_corners_px": given.round(2).tolist(),
        "corners_px": corners.round(3).tolist(),
        "refined": not args.no_refine,
        "line_fit_score": {"given": round(score_given, 3), "final": round(score, 3)},
        "line_fit_per_line": per_line,
        "homography_image_to_court": H.tolist(),
    }
    (out_dir / "calibration.json").write_text(json.dumps(result, indent=2))

    print(f"Line fit (share of projected line points on white pixels): {score_given:.3f} given -> {score:.3f}")
    for name, (g, c) in zip(court.CORNER_NAMES, zip(given, corners)):
        print(f"  {name:>10}: ({g[0]:.1f}, {g[1]:.1f}) -> ({c[0]:.2f}, {c[1]:.2f})")
    weak = [n for n, v in per_line.items() if v < 0.5 * score]
    if weak:
        print("Lines that fit poorly (occluded or calibration off):", ", ".join(weak))
    print(f"Check {out_dir / 'calibration_overlay.png'}")


if __name__ == "__main__":
    main()
