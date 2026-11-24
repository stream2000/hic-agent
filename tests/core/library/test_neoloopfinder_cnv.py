"""Delivery preserves native CNV text and accounts for clipped segment spans."""
from contextlib import nullcontext
import csv
import sys
from types import SimpleNamespace

import cooler
import numpy as np

from tests.helpers.library import operator_module, write_cooler


def read_tsv(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def test_segment_state_zero_has_its_own_span_and_terminal_ends_are_clipped(tmp_path):
    raw, segments, states, summary = (tmp_path / f"{name}.tsv" for name in ("raw", "segments", "states", "summary"))
    raw.write_text("chr1\t0\t10\t0\nchr1\t10\t20\t2\nchr1\t20\t30\t3\nchr2\t0\t20\t4\n")
    segment_tables = operator_module("neoloopfinder_cnv_segments").segment_tables
    segment_tables(raw, segments, states, summary, "sample", ["1"], {"1": 25, "2": 20}, {"chr1": "1", "chr2": "2"}, 2)
    delivered = [(r["chrom"], int(r["start"]), int(r["end"]), int(r["copy_number_state"])) for r in read_tsv(segments)]
    assert delivered == [("1", 0, 10, 0), ("1", 10, 20, 2), ("1", 20, 25, 3)]
    assert {int(r["copy_number_state"]): (int(r["n_segments"]), int(r["span_bp"])) for r in read_tsv(states)} == {
        0: (1, 10), 2: (1, 10), 3: (1, 5),
    }
    [coverage] = read_tsv(summary)
    assert int(coverage["state_zero_bp"]) == 10
    assert int(coverage["non_neutral_bp"]) == 5
    assert float(coverage["fraction_non_neutral"]) == 1 / 3


def test_profile_values_and_zeros_keep_native_text_when_chromosomes_are_selected(tmp_path):
    raw, profile, summary = (tmp_path / f"{name}.tsv" for name in ("raw", "profile", "summary"))
    raw.write_text("chr1\t0\t10\t0.000000000000000243\nchr2\t0\t10\t8.1\nchr1\t10\t15\t0.0\n")
    profile_tables = operator_module("neoloopfinder_cnv").profile_tables
    profile_tables(raw, profile, summary, "sample", ["1", "MT"], {"chr1": "1"})
    assert [(r["chrom"], int(r["end"]), r["CNV"]) for r in read_tsv(profile)] == [
        ("1", 10, "0.000000000000000243"), ("1", 15, "0.0"),
    ]
    assert {r["chrom"]: int(r["n_profile_bins"]) for r in read_tsv(summary)} == {"1": 2, "MT": 0}


def test_track_chromosome_aliases_keep_raw_pixels_and_read_as_text(tmp_path, monkeypatch):
    matrix = write_cooler(tmp_path / "bare.cool", {"1": 2, "2": 1}, lambda i, j, _: i + j + 1,
                          resolution=10, internal=False)
    bigwig = SimpleNamespace(chroms=lambda: {"chr1": 20, "chr2": 10})
    monkeypatch.setitem(sys.modules, "pyBigWig", SimpleNamespace(open=lambda _: nullcontext(bigwig)))
    renamed, spelling = operator_module("neoloopfinder_cnv").uri_for_tracks(str(matrix), "track.bw", tmp_path)
    view = cooler.Cooler(renamed)
    assert view.chromnames == ["chr1", "chr2"]
    assert list(view.bins()[:]["chrom"]) == ["chr1", "chr1", "chr2"]
    assert spelling == {"chr1": "1", "chr2": "2"}
    np.testing.assert_array_equal(view.matrix(balance=False)[:], cooler.Cooler(str(matrix)).matrix(balance=False)[:])
    assert cooler.Cooler(str(matrix)).chromnames == ["1", "2"]
