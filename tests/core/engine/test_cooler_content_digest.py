"""The content digest of a cooler file (formats/cooler.py, reached through readers.content_digest): what the object id of a
cooler output hashes in place of the file's bytes. It covers every dataset and attribute and leaves out the write times."""
import time

import cooler
import h5py
import numpy as np
import pandas as pd
import pytest

from hicagent import readers

SIZE = 10


def write(path, *, stamp=None, compression=None, weight_one=1.0):
    bins = pd.DataFrame({"chrom": pd.Categorical(["chrA"] * SIZE, categories=["chrA"]),
                         "start": np.arange(SIZE) * 1000, "end": (np.arange(SIZE) + 1) * 1000})
    i, j = np.triu_indices(SIZE)
    pixels = pd.DataFrame({"bin1_id": i, "bin2_id": j, "count": 1 + (i + j) % 7})
    cooler.create_cooler(str(path), bins, pixels, ordered=True, columns=["count"], dtypes={"count": int})
    with h5py.File(path, "r+") as handle:
        weight = np.linspace(0.5, 1.5, SIZE)
        weight[0] = weight_one
        handle["bins"].create_dataset("weight", data=weight, compression=compression)
        handle["bins/weight"].attrs["scale"] = 0.25
        if stamp:
            handle.attrs["creation-date"] = stamp
    return path


def test_a_cooler_that_differs_only_in_its_write_times_has_the_same_digest(tmp_path):
    first = write(tmp_path / "a.cool")
    time.sleep(2.1)                                     # the writers stamp whole seconds
    second = write(tmp_path / "b.cool", stamp="2026-01-01T00:00:00")
    assert first.read_bytes() != second.read_bytes()
    assert readers.content_digest(first) == readers.content_digest(second) is not None
    assert readers.content_digest(first).startswith("cooler-content-v1:")


def test_the_object_header_times_are_not_in_the_digest(tmp_path):
    first = write(tmp_path / "a.cool")
    second = tmp_path / "b.cool"
    second.write_bytes(first.read_bytes())
    # rewrite one dataset's object header: HDF5 stamps it again (the second resolution clock) when the dataset is replaced
    time.sleep(2.1)
    with h5py.File(second, "r+") as handle:
        handle["bins"].create_dataset("scratch", data=[1])
        del handle["bins/scratch"]
    assert readers.content_digest(first) == readers.content_digest(second)


def test_the_storage_layout_is_not_content(tmp_path):
    assert (readers.content_digest(write(tmp_path / "a.cool"))
            == readers.content_digest(write(tmp_path / "b.cool", compression="gzip")))


@pytest.mark.parametrize("change", ["weight", "attribute", "count"])
def test_a_cooler_that_differs_in_one_value_has_another_digest(tmp_path, change):
    base = write(tmp_path / "a.cool")
    other = write(tmp_path / "b.cool", weight_one=np.nextafter(1.0, 2.0) if change == "weight" else 1.0)
    with h5py.File(other, "r+") as handle:
        if change == "attribute":
            handle["bins/weight"].attrs["scale"] = 0.26
        if change == "count":
            handle["pixels/count"][3] += 1
    assert readers.content_digest(base) != readers.content_digest(other)


def test_a_file_that_is_not_a_cooler_has_no_content_digest(tmp_path):
    text = tmp_path / "a.tsv"
    text.write_text("a\tb\n")
    other = tmp_path / "other.h5"
    with h5py.File(other, "w") as handle:
        handle["x"] = [1, 2]
    assert readers.content_digest(text) is None and readers.content_digest(other) is None
    assert readers.content_digest(tmp_path / "missing.cool") is None


def test_an_mcool_is_digested_by_its_resolution_groups(tmp_path):
    single = write(tmp_path / "a.cool")
    multi = tmp_path / "m.mcool"
    cooler.zoomify_cooler(str(single), str(multi), [2000, 4000], chunksize=100)
    again = tmp_path / "n.mcool"
    cooler.zoomify_cooler(str(single), str(again), [2000, 4000], chunksize=100)
    assert readers.content_digest(multi) == readers.content_digest(again) is not None
    assert readers.content_digest(multi) != readers.content_digest(single)
