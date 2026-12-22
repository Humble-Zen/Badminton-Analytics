"""Detect whether a frame comes from the fixed main camera.

Broadcast footage cuts to close-ups, replays and crowd shots. The main camera
never moves, so a median of frames sampled across the video is a good picture
of its empty court; frames that differ strongly from it are something else.
On the first test video main-camera frames scored < 6 and cuts > 30.
"""
from __future__ import annotations

import cv2
import numpy as np

THUMB_SIZE = (64, 36)
DEFAULT_THRESHOLD = 15.0


def thumbnail(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, THUMB_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def build_reference(cap: cv2.VideoCapture, samples: int = 300) -> np.ndarray:
    """Median thumbnail over frames spread across the video. Assumes most of the
    video is main-camera footage. Rewinds the capture afterwards."""
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    thumbs = []
    for f in np.linspace(0, max(0, total - 1), num=min(samples, max(1, total)), dtype=int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
        ok, frame = cap.read()
        if ok:
            thumbs.append(thumbnail(frame))
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    if not thumbs:
        raise RuntimeError("Could not read any frames to build the main-camera reference")
    return np.median(np.stack(thumbs), axis=0)


def view_difference(frame: np.ndarray, reference: np.ndarray) -> float:
    return float(np.abs(thumbnail(frame) - reference).mean())


def empty_court(cap: cv2.VideoCapture, reference: np.ndarray, samples: int = 200,
                threshold: float = DEFAULT_THRESHOLD) -> np.ndarray:
    """Full-resolution median of main-camera frames: players move, so they vanish and
    only the court remains. Rewinds the capture afterwards."""
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frames = []
    for f in np.linspace(0, max(0, total - 1), num=min(samples, max(1, total)), dtype=int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
        ok, frame = cap.read()
        if ok and view_difference(frame, reference) <= threshold:
            frames.append(frame)
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    if not frames:
        raise RuntimeError("No main-camera frames found to build the empty-court image")
    return np.median(np.stack(frames), axis=0).astype(np.uint8)
