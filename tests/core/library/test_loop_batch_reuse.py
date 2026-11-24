"""Loop and site measurements match per-batch cooltools on every delivered table."""
from collections import Counter
import os

import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, defaults, matrix_input, operator_module, shipped, table_input, write_cooler


BIN = 10000
CHROMS = {"A1": 1070, "B2": 52}


@pytest.fixture
def pileup_inputs(tmp_path):
    matrices, expecteds = [], []
    names = list(CHROMS)
    view = pd.DataFrame({"chrom": names, "start": 0, "end": [n * BIN for n in CHROMS.values()], "name": names})
    for i, sample in enumerate(("control", "treatment")):
        path = tmp_path / f"{sample}.cool"

        def counts(left, right, bins):
            return 10 + (left * (3 + i) + right * (7 + i)) % 31

        write_cooler(path, CHROMS, counts, resolution=BIN, internal=False)
        matrix = matrix_input(path, sample, sample, resolution=BIN, internal=False, chroms=names)
        clr = cooler.Cooler(matrix.uri)
        with clr.open("r+") as h:
            h["bins/weight"][[12 + i, CHROMS["A1"] + 28 - i]] = np.nan
        exp = cooltools.expected_cis(clr, view_df=view, smooth=False, ignore_diags=2, nproc=1)
        exp_path = tmp_path / f"{sample}-expected.parquet"
        exp.to_parquet(exp_path)
        matrices.append(matrix)
        expecteds.append(table_input(exp_path, "expected_table", source_matrix=matrix.object_id))
    return {"matrices": matrices, "expecteds": expecteds}


@pytest.mark.parametrize("mode", ["loops", "classified", "sites"])
def test_reused_region_snips_preserve_all_table_bytes(tmp_path, pileup_inputs, monkeypatch, mode):
    # Keep chromosomes interleaved, with valid centres, masked bins and truncated windows.
    chroms = ["B2", "A1", "A1", "B2", "A1", "B2", "A1", "B2"]
    left = np.array([10, 2, 12, 15, 1027, 25, 1034, 9]) * BIN
    right = left + np.array([17, 34, 22, 31, 15, 22, 20, 25]) * BIN
    if mode != "sites":
        frame = pd.DataFrame(dict(chrom1=chroms, start1=left, end1=left + BIN,
                                  chrom2=chroms, start2=right, end2=right + BIN))
        overrides = dict(flank=60000, common_support="center", backgrounds=["donut", "p2ll"],
                         site_summary=True, pooled_control_readout=True)
        kind = "loop_set"
    else:
        frame = pd.DataFrame(dict(chrom=chroms, start=left, end=left + BIN, strand=["+", "-"] * 4))
        overrides = dict(flank=30000, common_support="pixel", flip_negative_strand=True)
        kind = "peak_set"
    path = tmp_path / f"{mode}.parquet"
    frame.to_parquet(path)
    inputs = dict(pileup_inputs, **{"sites" if mode == "sites" else "loops": [table_input(path, kind)]})
    if mode == "classified":
        labels = tmp_path / "labels.parquet"
        frame.assign(motif_class=["convergent", "divergent"] * 4).to_parquet(labels)
        inputs["motif_labels"] = [table_input(labels)]
        overrides["motif_class"] = "convergent"
    name = "site_pileup" if mode == "sites" else "loop_pileup"
    params = defaults(shipped(), name, **overrides, batch_size=2, shift_controls=3,
                      min_shift=20000, max_shift=120000, shift_seed=7)
    op = operator_module(name)
    features = operator_module("measure_features")

    def tables(ctx):
        op.run(ctx, inputs, params)
        return {
            p.relative_to(ctx.staging): p.read_bytes()
            for p in (ctx.staging / "result").rglob("*")
            if p.suffix in {".parquet", ".tsv"}
        }

    def per_batch(clr, expected, view, params, *, tiled=False):
        def snip_full_window(anchors, trim=0):
            stack = features.snip(clr, anchors, expected, view, params, 1.)
            return stack[:, trim:-trim, trim:-trim] if trim else stack
        return snip_full_window

    with monkeypatch.context() as patch:
        patch.setattr(features, "BatchSnipper", per_batch)
        baseline = tables(context(tmp_path, "per-batch"))

    selected = Counter()
    select = features.ObsExpSnipper.select

    def count_select(snipper, region1, region2):
        selected[(snipper.clr.filename, region1, region2)] += 1
        return select(snipper, region1, region2)

    monkeypatch.setattr(features.ObsExpSnipper, "select", count_select)
    reused = tables(context(tmp_path, "reused"))
    names = {"anchors", "values", "support", "summary", "cells"}
    if mode != "sites":
        names.add("sites")
    assert {p.name for p in baseline} == {f"{name}.{ext}" for name in names for ext in ("parquet", "tsv")}
    assert reused.keys() == baseline.keys()
    for table in baseline:
        assert reused[table] == baseline[table], table
    assert len(selected) == len(pileup_inputs["matrices"]) * len(CHROMS)
    assert set(selected.values()) == {1}

    worker_log = tmp_path / "workers"

    def record_worker(snipper, region1, region2):
        fd = os.open(worker_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, f"{os.getpid()}\n".encode())
        finally:
            os.close(fd)
        return select(snipper, region1, region2)

    monkeypatch.setattr(features.ObsExpSnipper, "select", record_worker)
    parallel = tables(context(tmp_path, "parallel", nproc=4))
    assert parallel == baseline
    workers = set(map(int, worker_log.read_text().splitlines())) - {os.getpid()}
    assert 1 < len(workers) <= 4


def test_shift_batches_keep_control_anchors_and_owner_order():
    features = operator_module("measure_features")
    anchors = pd.DataFrame(dict(chrom1="A1", start1=[1, 3, 5], end1=[2, 4, 6],
                                chrom2="A1", start2=[21, 23, 25], end2=[22, 24, 26]))
    params = dict(batch_size=4, shift_controls=3, min_shift=10, max_shift=40, shift_seed=17)
    draw = np.random.RandomState(params["shift_seed"])
    shift = draw.randint(params["min_shift"], params["max_shift"], 9) * draw.choice([-1, 1], 9)
    expected = pd.concat([anchors] * 3, ignore_index=True)
    expected[["start1", "end1", "start2", "end2"]] += shift[:, None]
    batches, owners = zip(*features.shifted_batches(anchors, params))
    pd.testing.assert_frame_equal(pd.concat(batches, ignore_index=True), expected)
    np.testing.assert_array_equal(np.concatenate(owners), np.tile(np.arange(3), 3))
