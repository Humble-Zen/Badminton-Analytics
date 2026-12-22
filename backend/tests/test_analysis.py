"""Unit tests for the analysis helpers (no video needed)."""
import numpy as np

from pipeline.analysis import base_position, intervals, own_half, peaks_valleys, to_court


def test_intervals():
    m = np.array([0, 1, 1, 0, 0, 1, 0, 1, 1, 1], bool)
    assert intervals(m) == [(1, 2), (5, 5), (7, 9)]
    assert intervals(np.zeros(4, bool)) == []


def test_peaks_valleys_ignores_small_wiggles():
    t = np.linspace(0, 4 * np.pi, 400)
    d = 1.5 + 1.2 * np.sin(t) + 0.1 * np.sin(25 * t)  # two big moves, small jitter on top
    maxima, minima = peaks_valleys(d, delta=0.75)
    assert len(maxima) == 2
    assert all(d[i] > 2.4 for i in maxima)
    assert all(d[i] < 0.6 for i in minima)


def test_own_half_and_back():
    # Near-end player (y < 0) at their right-rear: lateral +, depth large.
    lat, dep = own_half(np.array([1.0]), np.array([-5.0]))
    assert (lat[0], dep[0]) == (1.0, 5.0)
    # Far-end player mirrored: court x = -1 is their right.
    lat, dep = own_half(np.array([-1.0]), np.array([5.0]))
    assert (lat[0], dep[0]) == (1.0, 5.0)
    assert to_court(1.0, 5.0, near=True) == {"x": 1.0, "y": -5.0}
    assert to_court(1.0, 5.0, near=False) == {"x": -1.0, "y": 5.0}


def test_base_position_finds_densest_spot():
    rng = np.random.default_rng(0)
    lat = np.concatenate([rng.normal(0.3, 0.15, 900), rng.uniform(-2.5, 2.5, 100)])
    dep = np.concatenate([rng.normal(3.8, 0.15, 900), rng.uniform(0.5, 6.5, 100)])
    bl, bd = base_position(lat, dep)
    assert abs(bl - 0.3) < 0.3 and abs(bd - 3.8) < 0.3
