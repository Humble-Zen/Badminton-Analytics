"""API tests for matches and coach notes. Uses a temporary SQLite file and a fake run folder.

Run from backend/:  .venv\\Scripts\\python -m pytest -q
"""
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BADMINTON_DB", str(tmp_path / "test.db"))
    from app import main, uploads

    monkeypatch.setattr(uploads.settings, "run_jobs", False)

    runs = tmp_path / "runs"
    run = runs / "demo"
    run.mkdir(parents=True)
    (run / "movement.json").write_text(json.dumps({"fps": 30, "players": {}}))
    (run / "metrics.json").write_text(json.dumps({"players": {
        "P1": {"name": "Alice", "distance_m": 100.0, "tracked_time_s": 60, "speed_m_s": {"median": 1.2, "p95": 3.0},
               "coverage": {"depth": {"front": 0.1, "mid": 0.6, "rear": 0.3}}},
        "P2": {"name": "Bea", "distance_m": 110.0, "tracked_time_s": 60, "speed_m_s": {"median": 1.3, "p95": 3.2},
               "coverage": {"depth": {"front": 0.2, "mid": 0.5, "rear": 0.3}}}}}))
    (run / "tracks.json").write_text(json.dumps({"video": {"path": str(tmp_path / "v.mp4"), "duration_s": 60}}))
    monkeypatch.setattr(main, "RUNS_DIR", runs)
    with TestClient(main.app) as c:
        yield c


def test_save_match_snapshot_and_reopen(client):
    assert client.get("/api/runs").json()[0]["match_id"] is None
    r = client.post("/api/matches", json={"run_id": "demo", "name": " Final ", "match_date": "2025-11-23"})
    assert r.status_code == 201
    m = r.json()
    assert m["name"] == "Final" and m["match_date"] == "2025-11-23"
    assert m["players"] == {"P1": "Alice", "P2": "Bea"}
    assert m["metrics"]["P2"]["distance_m"] == 110.0
    assert m["run_available"] is True
    assert client.get("/api/runs").json()[0]["match_id"] == m["id"]
    assert client.get(f"/api/matches/{m['id']}").json()["name"] == "Final"
    assert client.post("/api/matches", json={"run_id": "demo", "name": "Again"}).status_code == 409


def test_match_validation(client):
    assert client.post("/api/matches", json={"run_id": "nope", "name": "x"}).status_code == 404
    assert client.post("/api/matches", json={"run_id": "../demo", "name": "x"}).status_code == 404
    assert client.post("/api/matches", json={"run_id": "demo", "name": "   "}).status_code == 422
    assert client.post("/api/matches", json={"run_id": "demo", "name": "x", "match_date": "soon"}).status_code == 422


def test_edit_match_and_clear_date(client):
    mid = client.post("/api/matches", json={"run_id": "demo", "name": "A", "match_date": "2025-01-02"}).json()["id"]
    r = client.patch(f"/api/matches/{mid}", json={"name": "B"})
    assert r.json()["name"] == "B" and r.json()["match_date"] == "2025-01-02"
    r = client.patch(f"/api/matches/{mid}", json={"match_date": None})
    assert r.json()["match_date"] is None and r.json()["name"] == "B"


def test_notes_crud_and_cascade(client):
    mid = client.post("/api/matches", json={"run_id": "demo", "name": "A"}).json()["id"]
    n1 = client.post(f"/api/matches/{mid}/notes", json={"body": "Slow recovery to base"}).json()
    n2 = client.post(f"/api/matches/{mid}/notes",
                     json={"body": "Late to rear-left", "timestamp_s": 62.5, "player": "P1"}).json()
    assert n2["timestamp_s"] == 62.5 and n2["player"] == "P1"
    assert [n["id"] for n in client.get(f"/api/matches/{mid}/notes").json()] == [n2["id"], n1["id"]]
    assert client.get(f"/api/matches/{mid}").json()["note_count"] == 2

    r = client.patch(f"/api/notes/{n2['id']}", json={"body": "Late to rear-left corner", "player": None})
    assert r.json()["body"] == "Late to rear-left corner" and r.json()["player"] is None
    assert r.json()["timestamp_s"] == 62.5  # untouched field kept

    assert client.post(f"/api/matches/{mid}/notes", json={"body": "  "}).status_code == 422
    assert client.post(f"/api/matches/{mid}/notes", json={"body": "x", "player": "P3"}).status_code == 422
    assert client.post(f"/api/matches/{mid}/notes", json={"body": "x", "timestamp_s": -1}).status_code == 422

    assert client.delete(f"/api/notes/{n1['id']}").status_code == 204
    assert client.delete(f"/api/notes/{n1['id']}").status_code == 404
    assert client.delete(f"/api/matches/{mid}").status_code == 204
    assert client.get(f"/api/matches/{mid}/notes").status_code == 404
    from app import db
    with db.connect() as conn:  # notes really removed with their match (ON DELETE CASCADE)
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
    assert client.get("/api/matches").json() == []
