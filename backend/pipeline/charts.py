"""Static 2D charts for movement review: trails and own-half heatmaps."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap, to_rgb

from . import court

SURFACE = "#ffffff"
INK = "#191919"
INK_2 = "#666666"
LINE = "#c2c2c2"
GRID = "#e7e7e7"


def _label(key: str, player: dict) -> str:
    name = player.get("name", key)
    return f"{key}: {name}" if name != key else f"{key} (shirt {player['shirt_colour']})"


def _style(ax) -> None:
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)


def _full_court(ax) -> None:
    for (x1, y1), (x2, y2) in court.LINES:
        ax.plot([x1, x2], [y1, y2], color=LINE, lw=1, zorder=1)
    ax.plot([-court.HALF_W - 0.3, court.HALF_W + 0.3], [0, 0], color=INK_2, lw=1.5, ls=(0, (4, 2)), zorder=1)
    ax.text(court.HALF_W + 0.4, 0, "net", color=INK_2, va="center", fontsize=8)
    ax.text(0, court.HALF_L + 0.35, "far end", color=INK_2, ha="center", fontsize=8)
    ax.text(0, -court.HALF_L - 0.55, "near end (camera)", color=INK_2, ha="center", fontsize=8)


def trails_chart(movement: dict, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(5.2, 9), facecolor=SURFACE)
    _style(ax)
    _full_court(ax)
    handles = []
    for name, p in movement["players"].items():
        x, y, run = np.array(p["x"]), np.array(p["y"]), np.array(p["run"])
        for r in np.unique(run):
            m = run == r
            ax.plot(x[m], y[m], color=p["chart_colour"], lw=0.6, alpha=0.18, zorder=2)
        handles.append(plt.Line2D([], [], color=p["chart_colour"], lw=2,
                                  label=_label(name, p)))
    ax.set_xlim(-court.HALF_W - 1.2, court.HALF_W + 1.2)
    ax.set_ylim(-court.HALF_L - 1.0, court.HALF_L + 0.9)
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.0), ncol=2, frameon=False,
              fontsize=8, labelcolor=INK)
    ax.set_title("Movement paths, whole match\n(players change ends between games)", color=INK, fontsize=10)
    fig.tight_layout()
    fig.savefig(out, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def _ramp(hex_colour: str) -> LinearSegmentedColormap:
    """Single-hue sequential ramp: surface -> hue -> darker hue."""
    hue = np.array(to_rgb(hex_colour))
    return LinearSegmentedColormap.from_list("ramp", [to_rgb(SURFACE), hue, hue * 0.45])


def _blur(grid: np.ndarray, sigma_cells: float) -> np.ndarray:
    r = int(3 * sigma_cells)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_cells) ** 2)
    k /= k.sum()
    grid = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 0, grid)
    return np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 1, grid)


def _half_court(ax) -> None:
    W, S, L = court.HALF_W, court.SINGLES_HALF_W, court.HALF_L
    segs = [((-W, 0), (W, 0)), ((-W, L), (W, L)), ((-W, 0), (-W, L)), ((W, 0), (W, L)), ((-S, 0), (-S, L)),
            ((S, 0), (S, L)), ((-W, court.SHORT_SERVICE), (W, court.SHORT_SERVICE)),
            ((-W, court.DOUBLES_LONG_SERVICE), (W, court.DOUBLES_LONG_SERVICE)), ((0, court.SHORT_SERVICE), (0, L))]
    for (x1, y1), (x2, y2) in segs:
        ax.plot([x1, x2], [y1, y2], color=LINE, lw=1, zorder=3)
    ax.plot([-W - 0.3, W + 0.3], [0, 0], color=INK_2, lw=1.5, ls=(0, (4, 2)), zorder=3)


def heatmap_chart(movement: dict, metrics: dict, out: Path, cell: float = 0.15) -> None:
    names = list(movement["players"])
    fig, axes = plt.subplots(1, len(names), figsize=(4.6 * len(names), 6.4), facecolor=SURFACE)
    axes = np.atleast_1d(axes)
    x_edges = np.arange(-court.HALF_W - 0.6, court.HALF_W + 0.6 + cell, cell)
    d_edges = np.arange(-0.2, court.HALF_L + 0.9 + cell, cell)
    third_d, half_c = court.HALF_L / 3, 2 * court.SINGLES_HALF_W / 6
    for ax, name in zip(axes, names):
        p = movement["players"][name]
        x, y = np.array(p["x"]), np.array(p["y"])
        lat, depth = np.where(y > 0, -x, x), np.abs(y)
        hist, _, _ = np.histogram2d(depth, lat, bins=[d_edges, x_edges])
        share = _blur(hist / max(1, hist.sum()), 1.5)
        _style(ax)
        im = ax.imshow(share * 100, origin="upper", cmap=_ramp(p["chart_colour"]), interpolation="bilinear",
                       extent=[x_edges[0], x_edges[-1], d_edges[-1], d_edges[0]], zorder=1)
        _half_court(ax)
        for d in (third_d, 2 * third_d):
            ax.plot([-court.SINGLES_HALF_W, court.SINGLES_HALF_W], [d, d], color=INK_2, lw=0.6, ls=":", zorder=4)
        for xl in (-half_c, half_c):
            ax.plot([xl, xl], [0, court.HALF_L], color=INK_2, lw=0.6, ls=":", zorder=4)
        zones = metrics["players"][name]["coverage"]["zones"]
        for di, dname in enumerate(("front", "mid", "rear")):
            for si, sname in enumerate(("left", "centre", "right")):
                cx = (-2 * half_c, 0, 2 * half_c)[si]
                cy = third_d * (di + 0.5)
                ax.text(cx, cy, f"{zones[f'{dname}-{sname}']:.0%}", ha="center", va="center", fontsize=9,
                        color=INK, zorder=5, path_effects=[pe.withStroke(linewidth=2.5, foreground=SURFACE)])
        ax.set_ylim(d_edges[-1], d_edges[0] - 0.5)
        ax.text(0, -0.45, "net", color=INK_2, ha="center", fontsize=8)
        ax.text(0, court.HALF_L + 0.6, "baseline", color=INK_2, ha="center", fontsize=8)
        ax.text(-court.HALF_W, court.HALF_L + 0.6, "player's left", color=INK_2, ha="left", fontsize=7)
        ax.text(court.HALF_W, court.HALF_L + 0.6, "player's right", color=INK_2, ha="right", fontsize=7)
        m = metrics["players"][name]
        ax.set_title(f"{_label(name, p)}\n~{m['distance_m']:.0f} m over "
                     f"{m['tracked_time_s'] / 60:.1f} min tracked", color=INK, fontsize=10)
        cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
        cb.set_label("% of tracked time per cell", color=INK_2, fontsize=8)
        cb.ax.tick_params(colors=INK_2, labelsize=7)
        cb.outline.set_visible(False)
    fig.suptitle("Where each player spends time in their own half (seen from behind the player)",
                 color=INK, fontsize=11)
    fig.tight_layout()
    fig.savefig(out, dpi=160, facecolor=SURFACE)
    plt.close(fig)
