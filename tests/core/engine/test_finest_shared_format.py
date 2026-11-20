"""dataset.finest_shared_resolution:<formats>: the finest resolution every sample has in a listed format. A 1 kb bin
that only the .hic has is passed over for the decay family (its operators read cooler). Synthetic registry."""
from types import SimpleNamespace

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
