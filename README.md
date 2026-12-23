# Badminton Movement Analytics

Analyse a recorded singles match from a fixed, elevated camera: track both players,
map them to court coordinates, replay their movement on a 3D court, and keep coach notes.

![3D replay of a rally running in step with the match video](docs/media/replay.gif)

The 3D replay runs in step with the match video: each player's position on court, a 5-second trail,
their base position, and live distance, speed and court zone.

## In action

**Analysis.** The top view with the heatmap, base and footwork overlays (arrow width is the share of
movements to each corner), then a jump to the next rally from the rally list.

![Top view with heatmap, base and footwork overlays, then jumping to the next rally](docs/media/analysis.gif)

**Uploading a video.** No account needed: choose a clip of up to 3 minutes, click the four outer court
corners (the court model is drawn as soon as all four are placed, and corners can be dragged), and the
analysis starts. The result stays on a private link for 7 days.

![Uploading a clip, marking the court corners and starting the analysis](docs/media/upload.gif)

The GIFs are recorded from the running app. The footage is broadcast video of a professional singles
match, used only as test material.

## Status

| Milestone | State |
|---|---|
| 1. Video + player detection (YOLO) | done |
| 2. Persistent tracking (ByteTrack) + player identity | done (test match: both players identified in 98-99% of main-camera frames) |
| 3. Court calibration + movement metrics | done (estimates, not validated against ground truth) |
| 4. Three.js visualisation | done |
| 5. Coach notes + match history | done |

Version 1 scope from the project brief is complete. Added since: movement analysis (rallies, base and
recovery, six-corner footwork, fatigue, 3D overlays). Shuttlecock tracking (optional experiment) is not started.

## Layout

```
backend/
  pipeline/
    video.py                  video reading, frame sampling
    views.py                  main-camera vs cut/replay detection, empty-court image
    track.py                  YOLO + ByteTrack -> tracks.csv
    bytetrack_badminton.yaml  tracker settings tuned for badminton
    identify.py               merge track IDs into players P1/P2 -> players.csv
    court.py                  BWF court model, image <-> court transforms
    calibrate.py              court corners -> homography, snapped to painted lines
    metrics.py                court positions, distance, speed, zone coverage
    charts.py                 trails.png, heatmap.png
    analysis.py               rallies, base and recovery, six-corner footwork, fatigue
    job.py                    one uploaded video end to end: checks, conversion, all steps, status.json
  app/main.py                 FastAPI: processed runs, saved matches, coach notes, video, built site
  app/uploads.py              public uploads: endpoints, job queue, limits, 7-day cleanup
  app/db.py                   SQLite schema (data/app.db): matches, notes
  tests/                      pytest: API (temporary database), analysis helpers, upload job
frontend/                     React + Vite + Three.js viewer
  src/court/CourtScene.ts     3D court, net, player markers, trails, camera views
  src/usePlayback.ts          playback clock (follows the video when it is shown)
  src/pages/                  HomePage (upload), UploadPage (/a/<id>), LibraryPage (/library)
  src/components/             Workspace (replay + tabs), CornerPicker, AngleGuide, Viewer,
                              PlaybackBar, PlayersPanel, AnalysisPanel, NotesPanel
data/                         (not in git)
  videos/                     input matches
  runs/<video>/               pipeline outputs
  uploads/<id>/               public uploads: converted video, outputs, status.json
```

## Setup (Windows, NVIDIA GPU)

```
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python -m pip install -r requirements.txt

cd ..\frontend
npm install
```

## Process a match

From `backend/`:

```
.venv\Scripts\python -m pipeline.track ..\data\videos\sen_vs_tanaka_final.mp4 --roi 90,360,550,360,485,98,160,98
.venv\Scripts\python -m pipeline.identify ..\data\runs\sen_vs_tanaka_final --video
.venv\Scripts\python -m pipeline.calibrate ..\data\videos\sen_vs_tanaka_final.mp4 --points 185,121,457,121,525,345,111,345
.venv\Scripts\python -m pipeline.metrics ..\data\runs\sen_vs_tanaka_final --names "P1=Lakshya Sen,P2=Yushi Tanaka"
.venv\Scripts\python -m pipeline.analysis ..\data\runs\sen_vs_tanaka_final
```

- `--roi` is a rough pixel outline around the court (with a margin for players
  stepping outside the lines). People whose feet are outside it (umpire, line judges,
  crowd) are dropped. Find the corner pixels by opening a frame in any image viewer.
- `--max-frames 900` on `track` gives a 30-second test run.
- Check `tracked.mp4` (raw track IDs) and `players.mp4` (final P1/P2 labels).
- Calibration corners: far-left, far-right, near-right, near-left outer (doubles) corners in
  pixels; or use `--click` to click them. Check `calibration_overlay.png` afterwards.
- Watch `players.mp4` to see who is P1 before passing `--names`.
- `metrics` writes `metrics.json`, `movement.json` (for the viewer), `trails.png` and `heatmap.png`.
- `analysis` writes `analysis.json`: rallies, game periods, each player's base, movements to each
  corner with time to get there and recovery time, and first-half vs second-half comparisons.

### All in one (uploaded videos)

`pipeline.job` runs everything for one uploaded video in two phases, because the court corners
have to be clicked in between:

```
.venv\Scripts\python -m pipeline.job prepare path\to\upload.mov ..\data\runs\<id>
.venv\Scripts\python -m pipeline.job process ..\data\runs\<id> --corners 185,121,457,121,525,345,111,345
```

- `prepare` rejects files that are not videos, longer than 3 minutes, shorter than 5 s, under 20 fps
  or under 300 px tall, converts the rest to `video.mp4` (H.264, at most 30 fps and 1280 px wide,
  no audio), checks that at least 60% of the video comes from one fixed camera view, and writes
  `empty_court.png` for clicking the corners (in `video.mp4` pixels).
- `process` calibrates, then tracks only inside the court plus 1 m at the sides and 2 m behind the
  baselines (no hand-drawn `--roi`), then identifies, measures and analyses. It defaults to
  `yolo11n.pt` at 960 px, which is fast enough on CPU-only hosting; pass `--model yolo11m.pt
  --imgsz 1280` on a GPU for the settings used on the test match.
- Progress and the outcome are in `status.json` (`state`: preparing, needs_corners, processing,
  done or failed, with `step`, `progress` and a plain-language `error`). Step output goes to `job.log`.
- Quality checks at the end (court-line fit, fixed camera, each player tracked, identity swaps,
  shirt colour difference, rallies found) are listed in `status.json`. Any check at `fail` makes the
  job fail with the reason, so misleading numbers are not shown.

## Viewer

Two terminals:

```
cd backend
.venv\Scripts\python -m uvicorn app.main:app --port 8000

cd frontend
npm run dev
```

Open http://localhost:5173. Pages:

- `/` upload a video (see *Public uploads* below).
- `/a/<id>` one upload: corner marking, progress, then the replay and notes.
- `/library` the local match library: every folder in `data/runs/` that has a `movement.json`
  appears in its Match list, with saved matches and coach notes.

- Keyboard: Space plays or pauses, the left/right arrows jump 5 s, and `,`/`.` step one frame.
- Shaded stretches on the seek bar are tracked main-camera footage. Elsewhere (close-ups,
  replays) there are no markers.
- Shown with the 3D view, the source video drives the clock, so the two stay in sync.
- The 3D view shows floor positions only. The markers are not a reconstruction of the body.

### Analysis

- **Analysis tab:** the current rally with previous/next buttons, and a rally list (sortable by
  length; click a rally to jump to it) with each player's distance per rally. Then, per player:
  base position, how often they got back to base before the next movement and how fast, and a
  six-corner footwork grid (front, mid and rear by left and right). Last, a "Through the match"
  table comparing speed and recovery between the halves of each period.
- **Seek bar:** rallies are marked above the bar, with the current rally highlighted.
- **Overlays:** a heatmap on the 3D floor, each player's base, and footwork arrows from the base to
  each corner. Arrow width shows share, and hovering a label shows the count and timings. The overlays
  follow the current period, so they are drawn at the end each player is at.

### Matches and coach notes

- A processed run appears under "Processed, not saved yet". Use **Save match…** to store it with
  a name and date. The match keeps the video reference and a snapshot of the basic metrics.
- In the **Notes** tab, write free-text observations. Each note can be pinned to the current
  moment in the video and tagged with a player. Clicking a note's time chip jumps the replay there.
  Notes can be edited and deleted.
- Saved matches are listed under "Saved matches" and reopen with their replay and notes.
- Everything is stored in `data/app.db` (SQLite). Deleting a match removes its notes but keeps
  the processed data in `data/runs/`.

Tests: `cd backend` then `.venv\Scripts\python -m pip install -r requirements-dev.txt` and `.venv\Scripts\python -m pytest -q`.

## Public uploads

Anyone can upload a video, with no account, and get the analysis on a private link (`/a/<id>`, a
random 22-character id that is the only key to it, like an unlisted video).

1. The home page shows the camera angle to copy and checks the file in the browser (length up to
   3 minutes, size up to 300 MB) before uploading. The server checks again.
2. The server prepares the video (`pipeline.job prepare`, a few seconds), then the person clicks the
   four outer court corners on an empty-court picture. The court model is drawn over the picture as
   soon as four corners are placed; corners can be dragged or moved with the arrow keys.
3. The analysis (`pipeline.job process`) runs one at a time; the page shows the place in the queue
   and a progress bar, and can be closed and reopened with the link.
4. When done, the page shows the usual replay, Players and Analysis tabs, and a Notes tab with a
   title, player names (by shirt colour) and timestamped notes for that link. Cautions from the
   quality checks are shown above the replay; a failed analysis lists its checks and can be re-run
   with new corners (up to 3 attempts) without uploading again.
5. Uploads, results and notes are deleted after 7 days (checked hourly). The home page lists this
   browser's recent uploads (kept in localStorage), since the link is the only way back.

Server-side code: `backend/app/uploads.py` (endpoints under `/api/uploads`, a two-lane queue: a
quick lane for preparing and a one-at-a-time lane for processing, both running `pipeline.job` in a
child process). Uploads live in `data/uploads/<id>/`.

Settings (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `BADMINTON_PUBLIC` | `0` | `1` hides the local library (`/api/runs`, `/api/matches`, `/library`) |
| `BADMINTON_MAX_UPLOAD_MB` | `300` | largest upload accepted |
| `BADMINTON_UPLOADS_PER_IP` | `3` | uploads per IP address per 24 h; `0` = unlimited |
| `BADMINTON_QUEUE_LIMIT` | `10` | waiting jobs before new uploads are refused |
| `BADMINTON_RETENTION_DAYS` | `7` | when uploads are deleted |
| `BADMINTON_TRUST_PROXY` | `0` | `1` takes the client IP from `X-Forwarded-For` (behind a proxy) |
| `BADMINTON_DEVICE` | auto | YOLO device, e.g. `cpu` or `0` |
| `BADMINTON_MODEL`, `BADMINTON_IMGSZ` | `yolo11n.pt`, `960` | detector and inference size |
| `BADMINTON_UPLOADS` | `data/uploads` | where uploads are stored |

The video length limit (3 minutes) is `MAX_DURATION_S` in `backend/pipeline/job.py`.

If `frontend/dist` exists (`npm run build`), the backend also serves the site, so one process on
port 8000 hosts everything.

## How it works and assumptions

- **Detection:** YOLO11m, person class only, inference at 1280 px so the small far-court
  player is still found.
- **Tracking:** ByteTrack with a 3-second memory for lost players and a stricter threshold for
  starting new IDs (see `bytetrack_badminton.yaml`).
- **Camera cuts:** the main camera is fixed, so a median of frames across the video is its
  reference view. Frames that differ strongly (close-ups, replays) are skipped and the
  tracker is reset after each cut. IDs are kept unique across resets.
- **Player identity:** ByteTrack IDs still break at cuts, splices in edited footage and
  missed detections, and players change ends between games. `identify.py` groups IDs by
  shirt colour, which **assumes the two players wear clearly different colours**. It reports
  short-lived end swaps (wrong identities) and mixed-colour tracks so failures are visible.
- **Foot point:** bottom-centre of the player's box, an estimate of where they stand on
  the court plane. A jump or a lunge moves it, which adds noise to positions.
- **Court mapping:** a homography from the four outer corners, refined so the full BWF court
  model sits on the painted lines. It maps the court floor only. At 640x360, one pixel is
  about 9 cm of depth at the far baseline and 4 cm at the near one, so far-end positions are noisier.
- **Movement:** foot-point flickers are removed, short gaps are interpolated, and positions are
  smoothed over 0.3 s. Paths break at camera cuts and at splices, which are found as a one-frame
  jump followed by a lasting position change. On the test match the 23 breaks where both players
  jump at once match the splices in the edit.
- **Distance is sensitive to smoothing:** on the test match the unsmoothed distance is about 40% higher.
  Use the numbers to compare players and matches, not as exact metres.
- **Front-court time is underestimated:** in a lunge the foot point stays back while the player
  reaches towards the net.
- **Rallies come from movement, not the shuttle:** a rally is sustained fast movement by the players
  inside a clip. In the test video all 56 rallies line up with play, but serves and very short rallies
  can be missed. Rallies cut by the edit are marked `~`.
- **End bias (important):** the foot point is the bottom of the player's box, which is the foot
  nearest the camera. At the near end a player looks further back, and at the far end further
  forward. On the test match base depth differs by about 0.6 m between ends, and the front/rear split
  swings by about 25 points. Match totals average both ends equally to cancel most of this. The
  per-period overlays and period-to-period comparisons are affected; first half vs second half
  *within* a period is fair. Pose estimation (ankle positions) is the proper fix.
