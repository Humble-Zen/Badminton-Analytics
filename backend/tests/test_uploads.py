"""API tests for public uploads (no YOLO: the job workers are off and job states are written by hand)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from pipeline.job import read_status, write_status

GOOD_CORNERS = [[185, 121], [457, 121], [525, 345], [111, 345]]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BADMINTON_DB", str(tmp_path / "test.db"))
    from app import main, uploads

    s = uploads.settings
    monkeypatch.setattr(s, "uploads_dir", tmp_path / "uploads")
    monkeypatch.setattr(s, "run_jobs", False)
    monkeypatch.setattr(s, "max_upload_mb", 1)
    monkeypatch.setattr(s, "uploads_per_ip_per_day", 0)
    monkeypatch.setattr(s, "public", False)
    uploads._recent_uploads.clear()
    s.uploads_dir.mkdir()
    with TestClient(main.app) as c:
        yield c, uploads


def upload(client, data=b"fake video bytes", name="rally.mp4"):
    return client.post("/api/uploads", content=data, headers={"X-Filename": name,
                                                               "Content-Type": "application/octet-stream"})


def mark_ready(uploads, upload_id, width=640, height=360):
    write_status(uploads.settings.uploads_dir / upload_id, state="needs_corners",
                 video={"path": "video.mp4", "width": width, "height": height, "fps": 30.0})


def test_upload_corners_and_results_flow(env):
    client, uploads = env
    r = upload(client)
    assert r.status_code == 201
    up = r.json()
    assert up["state"] == "uploaded" and len(up["id"]) >= 16 and up["expires_at"]
    d = uploads.settings.uploads_dir / up["id"]
    assert (d / "upload.mp4").read_bytes() == b"fake video bytes"

    assert client.post(f"/api/uploads/{up['id']}/corners", json={"corners": GOOD_CORNERS}).status_code == 409
    mark_ready(uploads, up["id"])
    swapped = [GOOD_CORNERS[1], GOOD_CORNERS[0], GOOD_CORNERS[2], GOOD_CORNERS[3]]
    r = client.post(f"/api/uploads/{up['id']}/corners", json={"corners": swapped})
    assert r.status_code == 422 and "order" in r.json()["detail"]
    r = client.post(f"/api/uploads/{up['id']}/corners", json={"corners": [[10, 10], [700, 10], [600, 300], [5, 300]]})
    assert r.status_code == 422 and "inside the video frame" in r.json()["detail"]
    r = client.post(f"/api/uploads/{up['id']}/corners", json={"corners": GOOD_CORNERS})
    assert r.status_code == 200 and r.json()["state"] == "queued"
    assert read_status(d)["corners"] == GOOD_CORNERS

    # Results only once the job is done.
    assert client.get(f"/api/uploads/{up['id']}/movement").status_code == 409
    (d / "movement.json").write_text(json.dumps({"fps": 30}))
    write_status(d, state="done")
    assert client.get(f"/api/uploads/{up['id']}/movement").json() == {"fps": 30}
    assert client.get(f"/api/uploads/{up['id']}/analysis").status_code == 404  # missing file

    r = client.patch(f"/api/uploads/{up['id']}", json={"title": " Club final ", "names": {"P1": "Asha", "P2": " "}})
    assert r.json()["title"] == "Club final" and r.json()["names"] == {"P1": "Asha"}


def test_upload_limits(env):
    client, uploads = env
    assert upload(client, name="notes.txt").status_code == 415
    assert upload(client, data=b"").status_code == 400
    r = upload(client, data=b"x" * (1024 * 1024 + 1))
    assert r.status_code == 413
    assert list(uploads.settings.uploads_dir.iterdir()) == []  # nothing left behind

    uploads.settings.uploads_per_ip_per_day = 2
    assert upload(client).status_code == 201
    assert upload(client).status_code == 201
    r = upload(client)
    assert r.status_code == 429 and "2 videos a day" in r.json()["detail"]


def test_queue_full(env, monkeypatch):
    client, uploads = env
    monkeypatch.setattr(uploads.jobs, "waiting_count", lambda: uploads.settings.queue_limit)
    assert upload(client).status_code == 503


def test_unknown_and_malformed_ids(env):
    client, _ = env
    assert client.get("/api/uploads/does-not-exist-but-long").status_code == 404
    assert client.get("/api/uploads/..%2F..%2Fruns").status_code == 404
    assert client.get("/api/uploads/short").status_code == 404


def test_notes_belong_to_one_upload(env):
    client, uploads = env
    a, b = upload(client).json()["id"], upload(client).json()["id"]
    r = client.post(f"/api/uploads/{a}/notes", json={"body": " Late to the net ", "timestamp_s": 12.5, "player": "P1"})
    assert r.status_code == 201
    note = r.json()
    assert note["body"] == "Late to the net" and note["upload_id"] == a
    assert client.get(f"/api/uploads/{b}/notes").json() == []
    assert client.patch(f"/api/uploads/{b}/notes/{note['id']}", json={"body": "x"}).status_code == 404
    assert client.delete(f"/api/uploads/{b}/notes/{note['id']}").status_code == 404
    r = client.patch(f"/api/uploads/{a}/notes/{note['id']}", json={"player": None})
    assert r.json()["player"] is None and r.json()["timestamp_s"] == 12.5
    assert client.post(f"/api/uploads/{a}/notes", json={"body": "   "}).status_code == 422
    assert client.delete(f"/api/uploads/{a}/notes/{note['id']}").status_code == 204
    assert client.get(f"/api/uploads/{a}/notes").json() == []


def test_expired_uploads_are_deleted_with_notes(env):
    client, uploads = env
    old, new = upload(client).json()["id"], upload(client).json()["id"]
    client.post(f"/api/uploads/{old}/notes", json={"body": "gone soon"})
    long_ago = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
    write_status(uploads.settings.uploads_dir / old, created_at=long_ago)
    assert uploads.delete_expired() == [old]
    assert client.get(f"/api/uploads/{old}").status_code == 404
    assert client.get(f"/api/uploads/{new}").status_code == 200
    from app import db
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM upload_notes").fetchone()[0] == 0


def test_public_mode_hides_library(env):
    client, uploads = env
    assert client.get("/api/runs").status_code == 200
    uploads.settings.public = True
    assert client.get("/api/runs").status_code == 404
    assert client.get("/api/matches").status_code == 404
    assert client.get("/api/config").json()["public"] is True
    assert upload(client).status_code == 201


def test_failed_analysis_can_be_retried_with_new_corners(env):
    client, uploads = env
    uid = upload(client).json()["id"]
    d = uploads.settings.uploads_dir / uid
    mark_ready(uploads, uid)
    assert client.post(f"/api/uploads/{uid}/corners", json={"corners": GOOD_CORNERS}).status_code == 200
    write_status(d, state="failed", error="Court lines (0.12)")
    assert client.get(f"/api/uploads/{uid}").json()["can_retry"] is False  # prepared files missing
    (d / "video.mp4").write_bytes(b"v")
    (d / "empty_court.png").write_bytes(b"p")
    assert client.get(f"/api/uploads/{uid}").json()["can_retry"] is True
    r = client.post(f"/api/uploads/{uid}/corners", json={"corners": GOOD_CORNERS})
    assert r.status_code == 200 and r.json()["state"] == "queued" and r.json()["error"] is None
    for _ in range(2):
        write_status(d, state="failed")
        client.post(f"/api/uploads/{uid}/corners", json={"corners": GOOD_CORNERS})
    write_status(d, state="failed")
    assert client.get(f"/api/uploads/{uid}").json()["can_retry"] is False  # 3 attempts used
    assert client.post(f"/api/uploads/{uid}/corners", json={"corners": GOOD_CORNERS}).status_code == 409
