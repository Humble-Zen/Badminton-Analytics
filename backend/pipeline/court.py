"""Badminton court model (BWF dimensions) and image <-> court transforms.

Court coordinates are metres on the floor plane, origin at the centre of the net:
  x: across the court, -3.05 (left as seen from the camera) to +3.05
  y: along the court, -6.70 (near baseline, closest to camera) to +6.70 (far baseline)
"""
from __future__ import annotations

import cv2
import numpy as np

LENGTH = 13.40
WIDTH = 6.10                       # doubles width
HALF_L, HALF_W = LENGTH / 2, WIDTH / 2
SINGLES_HALF_W = HALF_W - 0.46     # singles sideline
SHORT_SERVICE = 1.98               # from the net
DOUBLES_LONG_SERVICE = HALF_L - 0.76

# Outer corners in the order calibration points are given: far-left, far-right, near-right, near-left.
CORNERS = np.array([[-HALF_W, HALF_L], [HALF_W, HALF_L], [HALF_W, -HALF_L], [-HALF_W, -HALF_L]], dtype=np.float64)
CORNER_NAMES = ["far-left", "far-right", "near-right", "near-left"]

# Every painted line as a segment ((x1, y1), (x2, y2)).
LINES: list[tuple[tuple[float, float], tuple[float, float]]] = [
    ((-HALF_W, HALF_L), (HALF_W, HALF_L)),                    # far baseline
    ((-HALF_W, -HALF_L), (HALF_W, -HALF_L)),                  # near baseline
    ((-HALF_W, -HALF_L), (-HALF_W, HALF_L)),                  # left doubles sideline
    ((HALF_W, -HALF_L), (HALF_W, HALF_L)),                    # right doubles sideline
    ((-SINGLES_HALF_W, -HALF_L), (-SINGLES_HALF_W, HALF_L)),  # left singles sideline
    ((SINGLES_HALF_W, -HALF_L), (SINGLES_HALF_W, HALF_L)),    # right singles sideline
    ((-HALF_W, SHORT_SERVICE), (HALF_W, SHORT_SERVICE)),      # far short service line
    ((-HALF_W, -SHORT_SERVICE), (HALF_W, -SHORT_SERVICE)),    # near short service line
    ((-HALF_W, DOUBLES_LONG_SERVICE), (HALF_W, DOUBLES_LONG_SERVICE)),
    ((-HALF_W, -DOUBLES_LONG_SERVICE), (HALF_W, -DOUBLES_LONG_SERVICE)),
    ((0, SHORT_SERVICE), (0, HALF_L)),                        # far centre line
    ((0, -SHORT_SERVICE), (0, -HALF_L)),                      # near centre line
]
NET_LINE = ((-HALF_W, 0.0), (HALF_W, 0.0))  # on the floor, under the net


def homography(image_pts: np.ndarray) -> np.ndarray:
    """Image -> court homography from the four outer corners (CORNER order)."""
    return cv2.getPerspectiveTransform(np.asarray(image_pts, np.float32), CORNERS.astype(np.float32))


def to_court(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, np.float64).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(pts, H).reshape(-1, 2)


def to_image(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return to_court(np.linalg.inv(H), pts)


def sample_lines(step: float = 0.05) -> np.ndarray:
    """Points every `step` metres along all painted lines (for fitting to the image)."""
    pts = []
    for (x1, y1), (x2, y2) in LINES:
        n = max(2, int(np.hypot(x2 - x1, y2 - y1) / step))
        t = np.linspace(0, 1, n)
        pts.append(np.stack([x1 + (x2 - x1) * t, y1 + (y2 - y1) * t], axis=1))
    return np.concatenate(pts)


def draw_court(frame: np.ndarray, H: np.ndarray, color=(0, 0, 255), thickness: int = 1) -> np.ndarray:
    for a, b in LINES + [NET_LINE]:
        p = to_image(H, np.array([a, b])).round().astype(int)
        cv2.line(frame, tuple(p[0]), tuple(p[1]), color, thickness, cv2.LINE_AA)
    return frame
