"""Unit tests for the upload job helpers (no YOLO needed; a tiny synthetic video is made with ffmpeg)."""
import subprocess

import numpy as np
import pytest

from pipeline import court
from pipeline.job import (JobError, check_upload, court_roi, ffmpeg_exe, normalise, parse_corners, probe,
                          read_status, write_status)

CORNERS = "185.5,121.375,456.75,119.125,524,342.75,111.25,344.75"  # the first test match, 640x360


def make_video(path, seconds=2, size="1920x1080", rate=60):
    subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}",
                    "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)], check=True)


def test_check_upload_limits():
    check_upload({"duration_s": 180.5, "fps": 30.0})  # within the grace period
    with pytest.raises(JobError, match="limit is 3 minutes"):
        check_upload({"duration_s": 200.0, "fps": 30.0})
    with pytest.raises(JobError, match="shorter than 5 seconds"):
        check_upload({"duration_s": 3.0, "fps": 30.0})
    with pytest.raises(JobError, match="frames per second"):
        check_upload({"duration_s": 60.0, "fps": 15.0})


def test_probe_and_normalise(tmp_path):
    src, dst = tmp_path / "in.mp4", tmp_path / "out.mp4"
    make_video(src)
    info = probe(src)
    assert (info["width"], info["height"], info["fps"]) == (1920, 1080, 60.0)
    assert info["duration_s"] == pytest.approx(2.0, abs=0.1)
    normalise(src, dst, info)
    out = probe(dst)
    assert (out["width"], out["height"], out["fps"]) == (1280, 720, 30.0)


def test_probe_rejects_non_video(tmp_path):
    bad = tmp_path / "notes.mp4"
    bad.write_text("not a video")
    with pytest.raises(JobError, match="could not be read as a video"):
        probe(bad)


def test_court_roi_contains_court_and_stays_in_frame():
    corners = parse_corners(CORNERS)
    roi = court_roi(corners, 640, 360)
    assert roi.shape == (4, 2)
    assert (roi[:, 0] >= 0).all() and (roi[:, 0] <= 640).all() and (roi[:, 1] <= 360).all()
    # Every court corner lies inside the region, and so does a point 1.5 m behind the far baseline.
    import cv2
    poly = roi.astype(np.float32)
    for x, y in corners:
        assert cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0
    far = court.to_image(court.homography(corners), np.array([[0.0, court.HALF_L + 1.5]]))[0]
    assert cv2.pointPolygonTest(poly, (float(far[0]), float(far[1])), False) >= 0


def test_parse_corners_needs_eight_numbers():
    with pytest.raises(ValueError):
        parse_corners("1,2,3")


def test_status_merges_fields(tmp_path):
    write_status(tmp_path, state="preparing", progress=0.0)
    write_status(tmp_path, progress=0.5)
    s = read_status(tmp_path)
    assert s["state"] == "preparing" and s["progress"] == 0.5 and "updated_at" in s
