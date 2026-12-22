"""Movement analysis: rallies, base position and recovery, six-corner footwork, fatigue.

Reads movement.json (smoothed court positions from pipeline.metrics) and writes
analysis.json for the viewer.

Definitions (all in the player's own half, seen from the player facing the net:
depth = metres from the net, lateral > 0 = the player's right):
  Clip       Stretch of main-camera footage between camera cuts and splices.
  Rally      Inside a clip: a stretch where the players' average speed (1 s rolling) stays above
             --active-speed, with pauses shorter than --merge-gap bridged, lasting at least
             --min-rally-s and containing a burst above --burst-speed. Rallies that start or end
             at a clip edge are flagged partial (the edit may have cut part of the rally).
  Period     Consecutive rallies with the players at the same ends. Players change ends
             between games (and at 11 points in a deciding game), so periods follow the games.
  Base       The player's most-used position during rallies (peak of a smoothed 2D histogram).
  Movement   A move away from base: distance-from-base rises to a peak of at least
             --move-min-m, found with a hysteresis of --move-delta-m. Each movement gets a
             corner (front/mid/rear x left/right, relative to the base), the time to reach the
             peak, and the recovery time: from the peak until back within --base-radius-m of
             base. If the next movement starts first, the player did not recover.
Everything is an estimate from single-camera foot positions; see "assumptions" in the output.

Usage (from backend/):
  python -m pipeline.analysis ../data/runs/<video-stem>
"""
from __future__ import annotations

import argparse
import json
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import court

CORNERS = ["front-left", "front-right", "mid-left", "mid-right", "rear-left", "rear-right"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Rallies, base and recovery, footwork and fatigue.")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--active-speed", type=float, default=1.1, help="m/s, rolling mean of both players")
    p.add_argument("--burst-speed", type=float, default=2.5, help="m/s a rally must reach at least once")
    p.add_argument("--merge-gap", type=float, default=2.0, help="s; shorter pauses stay in the rally")
    p.add_argument("--min-rally-s", type=float, default=3.0)
    p.add_argument("--lead-in-s", type=float, default=0.5, help="s added before a rally (serve)")
    p.add_argument("--move-min-m", type=float, default=1.5, help="min peak distance from base")
    p.add_argument("--move-delta-m", type=float, default=0.75, help="hysteresis for movement peaks")
    p.add_argument("--base-radius-m", type=float, default=1.0, help="'back at base' radius")
    return p.parse_args()


# ---------------------------------------------------------------- helpers

def intervals(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end] (inclusive) index ranges where mask is True."""
    if not mask.any():
        return []
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1) - 1))


def rolling_nanmean(v: np.ndarray, window: int) -> np.ndarray:
    ok = np.isfinite(v)
    k = np.ones(window)
    num = np.convolve(np.where(ok, v, 0.0), k, mode="same")
    den = np.convolve(ok.astype(float), k, mode="same")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > window / 3, num / den, np.nan)


def peaks_valleys(d: np.ndarray, delta: float) -> tuple[list[int], list[int]]:
    """Alternating maxima and minima, each differing from its neighbour by >= delta
    (Billauer's peakdet). Indices into d."""
    maxima, minima = [], []
    mx, mn = -np.inf, np.inf
    mx_i = mn_i = 0
    looking_for_max = True
    for i, v in enumerate(d):
        if v > mx:
            mx, mx_i = v, i
        if v < mn:
            mn, mn_i = v, i
        if looking_for_max and v < mx - delta:
            maxima.append(mx_i)
            mn, mn_i = v, i
            looking_for_max = False
        elif not looking_for_max and v > mn + delta:
            minima.append(mn_i)
            mx, mx_i = v, i
            looking_for_max = True
    return maxima, minima


def own_half(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.where(y > 0, -x, x), np.abs(y)


def to_court(lat: float, depth: float, near: bool) -> dict:
    """Own-half (lateral, depth) back to court coordinates for a player at the near/far end."""
    return {"x": round(lat if near else -lat, 3), "y": round(-depth if near else depth, 3)}


def base_position(lat: np.ndarray, depth: np.ndarray, cell: float = 0.25) -> tuple[float, float]:
    """Peak of a smoothed 2D histogram of own-half positions."""
    ok = np.isfinite(lat) & np.isfinite(depth)
    lat, depth = lat[ok], depth[ok]
    le = np.arange(-court.HALF_W - 0.5, court.HALF_W + 0.5 + cell, cell)
    de = np.arange(0, court.HALF_L + 1.0 + cell, cell)
    h, _, _ = np.histogram2d(depth, lat, bins=[de, le])
    k = np.exp(-0.5 * (np.arange(-4, 5) / 1.5) ** 2)
    k /= k.sum()
    h = np.apply_along_axis(lambda v: np.convolve(v, k, "same"), 0, h)
    h = np.apply_along_axis(lambda v: np.convolve(v, k, "same"), 1, h)
    di, li = np.unravel_index(np.argmax(h), h.shape)
    return float(le[li] + cell / 2), float(de[di] + cell / 2)


def median_or_none(values: list[float]) -> float | None:
    return round(float(np.median(values)), 2) if values else None


# ---------------------------------------------------------------- main

def main() -> None:
    args = parse_args()
    run = args.run_dir
    m = json.loads((run / "movement.json").read_text())
    fps, N = m["fps"], m["frame_count"]
    segments = m["main_view_segments"]
    keys = sorted(m["players"])

    # Per-frame arrays on the video's frame axis (NaN where the player has no position).
    X, Y, RUN, SPEED = {}, {}, {}, {}
    k = 3
    for key in keys:
        p = m["players"][key]
        f = np.array(p["frames"])
        x, y, r = np.array(p["x"]), np.array(p["y"]), np.array(p["run"])
        X[key], Y[key] = np.full(N, np.nan), np.full(N, np.nan)
        RUN[key] = np.full(N, -1)
        X[key][f], Y[key][f], RUN[key][f] = x, y, r
        sp = np.full(N, np.nan)
        same = (r[2 * k:] == r[:-2 * k]) & (f[2 * k:] - f[:-2 * k] == 2 * k)
        idx = np.flatnonzero(same) + k
        sp[f[idx]] = np.hypot(x[idx + k] - x[idx - k], y[idx + k] - y[idx - k]) / (2 * k / fps)
        SPEED[key] = sp

    # Splices: both players' paths break at the same moment inside a main-camera segment.
    seg_starts = {a for a, _ in segments}
    run_starts = {}
    for key in keys:
        f = np.array(m["players"][key]["frames"])
        r = np.array(m["players"][key]["run"])
        run_starts[key] = set(f[np.flatnonzero(np.diff(r)) + 1].tolist()) - seg_starts
    a_starts, b_starts = run_starts[keys[0]], run_starts[keys[-1]]
    splices = sorted(s for s in a_starts if any(abs(s - t) <= 3 for t in b_starts))

    # Clips: segments split at splices.
    clips = []
    for a, b in segments:
        cuts = [s for s in splices if a < s <= b]
        edges = [a] + cuts + [b + 1]
        clips += [(edges[i], edges[i + 1] - 1) for i in range(len(edges) - 1) if edges[i + 1] - 1 > edges[i]]

    # Rallies.
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # frames where neither player has a speed
        activity = rolling_nanmean(np.nanmean(np.stack([SPEED[kk] for kk in keys]), axis=0), int(fps))
    peak_speed = np.fmax.reduce([SPEED[kk] for kk in keys])
    rallies = []
    for ca, cb in clips:
        act = activity[ca:cb + 1]
        spans = [(ca + s, ca + e) for s, e in intervals(np.nan_to_num(act) > args.active_speed)]
        merged: list[list[int]] = []
        for s, e in spans:
            if merged and (s - merged[-1][1]) / fps < args.merge_gap:
                merged[-1][1] = e
            else:
                merged.append([s, e])
        for s, e in merged:
            if (e - s) / fps < args.min_rally_s or np.nanmax(peak_speed[s:e + 1], initial=0) < args.burst_speed:
                continue
            # Partial: the players are already (still) moving fast where the footage starts (stops),
            # so the edit probably cut the serve (the end) of this rally.
            head = activity[ca:ca + int(fps)]
            tail = activity[max(ca, cb - int(fps // 2)):cb + 1]
            partial_start = bool(s - ca < fps and np.nanmean(head) > args.active_speed) if np.isfinite(head).any() else True
            partial_end = bool(cb - e < fps and np.nanmean(tail) > args.active_speed) if np.isfinite(tail).any() else True
            s = max(ca, s - int(args.lead_in_s * fps))
            rallies.append({"start": int(s), "end": int(e), "partial_start": partial_start, "partial_end": partial_end})

    # Ends and periods: who is at the near end during each rally.
    for r in rallies:
        sl = slice(r["start"], r["end"] + 1)
        ya, yb = Y[keys[0]][sl], Y[keys[-1]][sl]
        ok = np.isfinite(ya) & np.isfinite(yb)
        r["near"] = keys[0] if np.sum(ya[ok] < yb[ok]) >= np.sum(ok) / 2 else keys[-1]
    period = 0
    for i, r in enumerate(rallies):
        if i and r["near"] != rallies[i - 1]["near"]:
            period += 1
        r["period"] = period

    # Rally mask and own-half coordinates for movement analysis.
    in_rally = np.zeros(N, bool)
    for r in rallies:
        in_rally[r["start"]:r["end"] + 1] = True
    LAT, DEP = {}, {}
    for key in keys:
        LAT[key], DEP[key] = own_half(X[key], Y[key])

    out_players = {}
    excursions: dict[str, list[dict]] = {key: [] for key in keys}
    for key in keys:
        base_lat, base_dep = base_position(LAT[key][in_rally], DEP[key][in_rally])
        for ri, r in enumerate(rallies):
            sl = slice(r["start"], r["end"] + 1)
            lat, dep, run_ids = LAT[key][sl], DEP[key][sl], RUN[key][sl]
            # Analyse each continuous run of positions inside the rally separately.
            for s, e in intervals(run_ids >= 0):
                pieces = intervals(np.concatenate([[True], run_ids[s + 1:e + 1] == run_ids[s:e]]))
                for ps, pe in pieces:
                    a, b = s + ps, s + pe
                    if b - a < fps:
                        continue
                    d = np.hypot(lat[a:b + 1] - base_lat, dep[a:b + 1] - base_dep)
                    maxima, minima = peaks_valleys(d, args.move_delta_m)
                    for mi in maxima:
                        if d[mi] < args.move_min_m:
                            continue
                        before = [v for v in minima if v < mi]
                        after = [v for v in minima if v > mi]
                        start_i = before[-1] if before else int(np.argmin(d[:mi + 1]))
                        recovered, recovery_s = None, None
                        if after:
                            back = np.flatnonzero(d[mi:after[0] + 1] <= args.base_radius_m)
                            recovered = bool(back.size)
                            recovery_s = round(float(back[0] / fps), 2) if back.size else None
                        g0 = r["start"] + a
                        pl, pd = float(lat[a + mi]), float(dep[a + mi])
                        dd, dl = pd - base_dep, pl - base_lat
                        row = "front" if dd < -args.base_radius_m else "rear" if dd > args.base_radius_m else "mid"
                        corner = f"{row}-{'left' if dl < 0 else 'right'}"
                        sp = SPEED[key][g0 + start_i:g0 + mi + 1]
                        excursions[key].append({
                            "rally": ri, "period": r["period"], "end": "near" if r["near"] == key else "far",
                            "start": int(g0 + start_i), "peak": int(g0 + mi),
                            "corner": corner, "distance_m": round(float(d[mi]), 2),
                            "target": {"lat": round(pl, 2), "depth": round(pd, 2)},
                            "out_s": round((mi - start_i) / fps, 2),
                            "peak_speed": round(float(np.nanmax(sp)), 2) if np.isfinite(sp).any() else None,
                            "recovered": recovered, "recovery_s": recovery_s,
                        })
        out_players[key] = {"name": m["players"][key]["name"], "colour": m["players"][key]["chart_colour"],
                            "base": {"lat": round(base_lat, 2), "depth": round(base_dep, 2)}}

    def corner_stats(ex: list[dict]) -> dict:
        out = {}
        total = len(ex)
        for c in CORNERS:
            e = [x for x in ex if x["corner"] == c]
            known = [x for x in e if x["recovered"] is not None]
            out[c] = {
                "count": len(e),
                "share": round(len(e) / total, 3) if total else 0.0,
                "median_out_s": median_or_none([x["out_s"] for x in e]),
                "median_distance_m": median_or_none([x["distance_m"] for x in e]),
                "recovered_share": round(sum(x["recovered"] for x in known) / len(known), 3) if known else None,
                "median_recovery_s": median_or_none([x["recovery_s"] for x in known if x["recovered"]]),
                "target": ({"lat": round(float(np.mean([x["target"]["lat"] for x in e])), 2),
                            "depth": round(float(np.mean([x["target"]["depth"] for x in e])), 2)} if e else None),
            }
        return out

    def recovery_stats(ex: list[dict]) -> dict:
        known = [x for x in ex if x["recovered"] is not None]
        times = [x["recovery_s"] for x in known if x["recovered"]]
        return {"movements": len(ex), "with_known_outcome": len(known),
                "recovered_share": round(sum(x["recovered"] for x in known) / len(known), 3) if known else None,
                "median_s": median_or_none(times),
                "p75_s": round(float(np.percentile(times, 75)), 2) if times else None}

    def rally_speed(key: str, rally_list: list[dict]) -> dict:
        sp = np.concatenate([SPEED[key][r["start"]:r["end"] + 1] for r in rally_list]) if rally_list else np.array([])
        sp = sp[np.isfinite(sp)]
        return {"mean": round(float(sp.mean()), 2) if sp.size else None,
                "p95": round(float(np.percentile(sp, 95)), 2) if sp.size else None}

    # Match totals balanced across ends. The foot point is the bottom of the player's box, i.e. the
    # foot nearest the camera, which biases depth: at the near end front movements look shorter and
    # rear ones longer, at the far end the reverse. Every player plays at both ends, so averaging the
    # two ends with equal weight cancels most of this bias.
    for key in keys:
        by_end = {}
        for end in ("near", "far"):
            ex = [e for e in excursions[key] if e["end"] == end]
            mask = np.zeros(N, bool)
            for r in rallies:
                if (r["near"] == key) == (end == "near"):
                    mask[r["start"]:r["end"] + 1] = True
            if not ex or not mask.any():
                continue
            bl, bd = base_position(LAT[key][mask], DEP[key][mask])
            by_end[end] = {"base": {"lat": round(bl, 2), "depth": round(bd, 2)},
                           "corners": corner_stats(ex), "recovery": recovery_stats(ex)}
        balanced = corner_stats(excursions[key])
        if len(by_end) == 2:
            for c in CORNERS:
                balanced[c]["share"] = round(float(np.mean([by_end[e]["corners"][c]["share"] for e in by_end])), 3)
            out_players[key]["base"] = {
                "lat": round(float(np.mean([by_end[e]["base"]["lat"] for e in by_end])), 2),
                "depth": round(float(np.mean([by_end[e]["base"]["depth"] for e in by_end])), 2)}
        out_players[key]["corners"] = balanced
        out_players[key]["end_balanced"] = len(by_end) == 2
        out_players[key]["by_end"] = by_end
        out_players[key]["recovery"] = recovery_stats(excursions[key])

    # Rally details.
    rally_out = []
    for i, r in enumerate(rallies):
        players = {}
        for key in keys:
            sl = slice(r["start"], r["end"] + 1)
            x, y, rid = X[key][sl], Y[key][sl], RUN[key][sl]
            ok = np.isfinite(x[1:]) & np.isfinite(x[:-1]) & (rid[1:] == rid[:-1])
            dist = float(np.hypot(np.diff(x), np.diff(y))[ok].sum())
            sp = SPEED[key][sl]
            players[key] = {"distance_m": round(dist, 1),
                            "mean_speed": round(float(np.nanmean(sp)), 2) if np.isfinite(sp).any() else None,
                            "movements": sum(1 for e in excursions[key] if e["rally"] == i)}
        rally_out.append({"id": i + 1, "start": r["start"], "end": r["end"],
                          "duration_s": round((r["end"] - r["start"] + 1) / fps, 1), "period": r["period"] + 1,
                          "partial_start": r["partial_start"], "partial_end": r["partial_end"], "players": players})

    # Periods (ends) with per-player base, speed, recovery and footwork; halves for fatigue.
    periods = []
    for pi in range(period + 1 if rallies else 0):
        pr = [r for r in rallies if r["period"] == pi]
        near = pr[0]["near"]
        halves = [pr[:max(1, len(pr) // 2)], pr[max(1, len(pr) // 2):]]
        pdata = {}
        for key in keys:
            mask = np.zeros(N, bool)
            for r in pr:
                mask[r["start"]:r["end"] + 1] = True
            bl, bd = base_position(LAT[key][mask], DEP[key][mask])
            ex = [e for e in excursions[key] if e["period"] == pi]
            half_stats = []
            for h, hr in enumerate(halves):
                ids = {rallies.index(r) for r in hr}
                hex_ = [e for e in ex if e["rally"] in ids]
                half_stats.append({"half": h + 1, "rallies": len(hr), "speed": rally_speed(key, hr),
                                   "recovery": recovery_stats(hex_)})
            pdata[key] = {"base": {"lat": round(bl, 2), "depth": round(bd, 2), **to_court(bl, bd, key == near)},
                          "speed": rally_speed(key, pr), "recovery": recovery_stats(ex),
                          "corners": corner_stats(ex), "halves": half_stats}
        periods.append({"id": pi + 1, "start": pr[0]["start"], "end": pr[-1]["end"], "near": near,
                        "rallies": len(pr), "players": pdata})

    result = {
        "fps": fps,
        "players": out_players,
        "rallies": rally_out,
        "periods": periods,
        "movements": excursions,
        "clips": len(clips),
        "splices": splices,
        "settings": {k_: v for k_, v in vars(args).items() if k_ != "run_dir"},
        "assumptions": [
            "Rallies are found from movement, not from the shuttle: a rally is sustained fast movement by "
            "the players. Serves and very short rallies can be missed, and pauses inside a rally can split it.",
            "This video is an edited highlights package: rallies cut by the edit are marked partial, and "
            "rallies not shown are not counted.",
            "Periods follow end changes: players change ends between games (and at 11 points in a deciding "
            "game), so periods correspond to games or half-games.",
            "Base, movements and recovery use estimated foot positions from one camera. Times are approximate "
            "(about +-0.1 s) and distances are estimates.",
            "End bias: the foot point is the bottom of the player's box, the foot nearest the camera. At the near "
            "end this makes a player look further back (front movements shorter, rear longer); at the far end the "
            "reverse. On the test match base depth differs by about 0.6 m between ends. Match totals average the "
            "two ends equally to cancel most of it; per-period overlays and period-to-period comparisons are "
            "affected, while first-half vs second-half within a period is fair. Pose estimation (ankle "
            "positions) would remove the bias.",
            f"A movement is a move to at least {args.move_min_m} m from base; the player has recovered when back "
            f"within {args.base_radius_m} m of base before the next movement starts.",
        ],
    }
    (run / "analysis.json").write_text(json.dumps(result, separators=(",", ":")))

    print(f"{len(clips)} clips ({len(splices)} splices), {len(rally_out)} rallies, {len(periods)} periods")
    if rally_out:
        durs = [r["duration_s"] for r in rally_out]
        print(f"  rally length: median {np.median(durs):.1f} s, longest {max(durs):.1f} s; "
              f"{sum(r['partial_start'] or r['partial_end'] for r in rally_out)} partial")
    for p in periods:
        print(f"  period {p['id']}: {p['rallies']} rallies, {p['near']} near, frames {p['start']}-{p['end']}")
    for key in keys:
        pl = out_players[key]
        rec = pl["recovery"]
        print(f"{key} {pl['name']}: base {pl['base']['depth']:.2f} m from net, {pl['base']['lat']:+.2f} m lateral; "
              f"{rec['movements']} movements, recovered {rec['recovered_share']:.0%} "
              f"(median {rec['median_s']} s)")
        print("    corners: " + ", ".join(f"{c} {pl['corners'][c]['count']}" for c in CORNERS))


if __name__ == "__main__":
    main()
