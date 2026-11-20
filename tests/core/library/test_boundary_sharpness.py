"""Compartment-boundary sharpness (Rao 2017 STAR Methods): on a map with planted compartment transitions the edge score
peaks and the sliding derivative correlation (SDC) dips at the transitions, and boundaries are classed against loops
by the source's distances (inside and > 100 kb from both anchors = spanned; within 25 kb of an anchor = at an anchor)."""
import numpy as np

from assets.operators import boundary_sharpness, compartment_transition_tracks as ctt


def planted_map(n=240, block=24, seed=0):
    """log2 O/E of alternating A/B intervals of `block` bins: +0.8 within a type, -0.8 between, a little noise."""
    state = (np.arange(n) // block) % 2
    m = np.where(np.equal.outer(state, state), 0.8, -0.8)
    noise = np.random.default_rng(seed).normal(0, 0.1, (n, n))
    m = m + (noise + noise.T) / 2
    return ctt.log2_masked(2.0 ** m, 2), np.arange(block, n, block)


def test_edge_peaks_and_sdc_valleys_sit_at_planted_transitions():
    m, transitions = planted_map()
    edge = ctt.edge_scores(m)
    peaks = ctt.local_peaks(edge, 50)
    assert all(np.abs(peaks - t).min() <= 1 for t in transitions)   # every peak is a planted transition
    assert all(np.abs(transitions - p).min() <= 1 for p in peaks)   # and every transition has a peak
    corr = ctt.sdc(m, peaks, 3)
    interior = [i for i in range(30, 210) if np.abs(transitions - i).min() > 3]
    assert np.nanmax(corr[transitions]) < np.nanmin(corr[interior])


def test_boundaries_are_classed_by_the_source_distances():
    loops = {'1': np.array([[1_000_000, 1_010_000, 2_000_000, 2_010_000]])}
    assert boundary_sharpness.classes('1', 1_500_000, 1_525_000, loops) == (True, False)   # inside, far from both
    assert boundary_sharpness.classes('1', 1_030_000, 1_055_000, loops) == (False, True)   # 20 kb from an anchor
    assert boundary_sharpness.classes('1', 1_090_000, 1_115_000, loops) == (False, False)  # inside, 80 kb from an anchor
    assert boundary_sharpness.classes('1', 2_500_000, 2_525_000, loops) == (False, False)  # outside the loop
    assert boundary_sharpness.classes('2', 1_500_000, 1_525_000, loops) == (False, False)  # another chromosome
