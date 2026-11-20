"""dataset.finest_shared_resolution:<formats>: the finest resolution every sample has in a listed format. A 1 kb bin
that only the .hic has is passed over for the decay family (its operators read cooler). Synthetic registry."""
from types import SimpleNamespace

import pytest
import yaml

from hicagent.compiler import parameter_default
from hicagent.dataset import Dataset


def dataset(tmp_path, mcool_res, hic_res):
    raw = tmp_path / 'raw.mcool'
    raw.write_bytes(b'x')
    hic = tmp_path / 'raw.hic'
    hic.write_bytes(b'x')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}
    files = {}
    if mcool_res:
        files['mcool'] = {'path': str(raw), 'sha256': 'a' * 64, 'size': 1, 'mtime_ns': raw.stat().st_mtime_ns,
                          'resolutions': {r: res for r in mcool_res}}
    if hic_res:
        files['hic'] = {'path': str(hic), 'sha256': 'b' * 64, 'size': 1, 'mtime_ns': hic.stat().st_mtime_ns,
                        'resolutions': list(hic_res), 'normalizations': ['SCALE'], 'chromsizes': {'chr1': 100000}}
    samples = {n: {'condition': c, 'replicate': 1, 'files': files} for n, c in (('H01', 'C0'), ('H02', 'C1'))}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': samples}))
    return Dataset('toy', tmp_path)


def default(data, origin):
    return parameter_default(SimpleNamespace(), data, 'decay_bin_size', {'type': 'int', 'default_from': origin},
                             {'reference_condition': 'C0', 'conditions': ['C1']})


def test_a_bin_only_the_hic_has_is_passed_over(tmp_path):
    data = dataset(tmp_path, mcool_res=[5000, 25000], hic_res=[1000, 5000, 25000])
    assert default(data, 'dataset.finest_shared_resolution') == (1000, 'data')
    assert default(data, 'dataset.finest_shared_resolution:mcool') == (5000, 'data')


def test_cooler_only_data_gives_the_same_bin(tmp_path):
    data = dataset(tmp_path, mcool_res=[5000, 25000], hic_res=[])
    assert default(data, 'dataset.finest_shared_resolution:mcool') == default(data, 'dataset.finest_shared_resolution')


def test_without_the_format_the_finest_shared_bin(tmp_path):
    data = dataset(tmp_path, mcool_res=[], hic_res=[1000, 5000])
    assert default(data, 'dataset.finest_shared_resolution:mcool') == (1000, 'data')


def test_the_decay_scale_is_the_cooler_resolution_nearest_1_kb_not_the_finest(tmp_path):
    """B9: a registry with a 500 bp layer gave a 500 bp P(s) for a 100 kb-10 Mb slope. The decay measures take the shared
    cooler resolution nearest 1 kb (the cooltools contacts_vs_distance tutorial's), passing over a .hic-only 1 kb."""
    near = 'dataset.shared_resolution_near:1000:mcool'
    for sub in ('a', 'b'):
        (tmp_path / sub).mkdir()
    assert default(dataset(tmp_path, mcool_res=[500, 1000, 5000], hic_res=[]), near) == (1000, 'data')
    assert default(dataset(tmp_path / 'a', mcool_res=[5000, 25000], hic_res=[1000]), near) == (5000, 'data')
    assert default(dataset(tmp_path / 'b', mcool_res=[500, 10000], hic_res=[]), near) == (500, 'data')   # nearest



@pytest.mark.parametrize("cooler, bands, density, expected", [
    ([1000, 10000, 25000, 50000], [[100000, 1000000]], 10, 25000),
    ([1000, 10000, 25000, 50000], [[1000000, 10000000], [50000, 100000]], 10, 10000),
    ([1000, 10000, 25000, 50000], [100000, 1000000], 5, 50000),
    ([1000, 10000, 50000], [], 10, 1000),
    ([1000, 10000, 50000], [[100, 10000]], 10, 1000),
])
def test_decay_default_preserves_nominal_log_bins_on_shared_cooler_layers(tmp_path, cooler, bands, density, expected):
    data = dataset(tmp_path, mcool_res=cooler, hic_res=[20000])
    spec = {"type": "int", "default_from": "dataset.shared_resolution_for_log_bins:mcool",
            "logbin_ranges": [dict(measure="decay_slope", range="$band", bins_per_decade=density, when=[])]}
    value, _ = parameter_default(SimpleNamespace(), data, "decay_bin_size", spec, {"band": bands})
    assert value == expected
