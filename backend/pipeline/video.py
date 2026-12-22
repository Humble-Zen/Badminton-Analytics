"""Video reading helpers shared by all pipeline stages."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

import cv2
import numpy as np


@dataclass
class VideoInfo:
    path: str
    fps: float
    frame_count: int
    width: int
    height: int

    @property
    def duration_s(self) -> float:
        return self.frame_count / self.fps if self.fps else 0.0

    def to_dict(self) -> dict:
        return {**asdict(self), "duration_s": round(self.duration_s, 3)}


def open_video(path: Path) -> tuple[cv2.VideoCapture, VideoInfo]:
    if not path.is_file():
        raise FileNotFoundError(f"Video not found: {path}")
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV could not open video: {path}")
    info = VideoInfo(
        path=str(path.resolve()),
        fps=cap.get(cv2.CAP_PROP_FPS) or 0.0,
        frame_count=int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
        width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
        height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
    )
    if info.fps <= 0:
        cap.release()
        raise RuntimeError(f"Video reports no frame rate, cannot timestamp frames: {path}")
    return cap, info


def iter_sampled_frames(
    cap: cv2.VideoCapture, every: int = 1, max_frames: int | None = None
) -> Iterator[tuple[int, np.ndarray]]:
    """Yield (frame_index, frame) for every Nth frame.

    Skipped frames are grabbed but not decoded, which is faster than decoding
    every frame and more reliable than seeking (seeking in compressed video
    often lands on the nearest keyframe, which would corrupt timestamps).
    """
    every = max(1, every)
    idx = 0
    yielded = 0
    while True:
        if idx % every == 0:
            ok, frame = cap.read()
            if not ok:
                return
            yield idx, frame
            yielded += 1
            if max_frames is not None and yielded >= max_frames:
                return
        elif not cap.grab():
            return
        idx += 1
