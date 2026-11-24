"""A single-resolution .cool registered by path (no internal, no uri) is read at the file's root, by the dataset object
and by the depth planner alike; an mcool layer still reads /resolutions/<size>. Synthetic registry and cooler."""
import cooler
import numpy as np
import pandas as pd
import yaml

from hicagent import depth_rule
from hicagent.readers import layer_group as layer_internal
from hicagent.dataset import Dataset


class Store:
    def register(self, identity):
        return identity


def single_cool(path):
    bins = pd.DataFrame({'chrom': 'chr1', 'start': np.arange(4) * 1000, 'end': (np.arange(4) + 1) * 1000})
    pixels = pd.DataFrame({'bin1_id': [0, 0, 1], 'bin2_id': [0, 1, 3], 'count': [5, 3, 2]})
    cooler.create_cooler(str(path), bins, pixels)          # a .cool: the matrix is at the root
    return path


def dataset(tmp_path):
    cool = single_cool(tmp_path / 'S1.1000.cool')
    layer = {'path': str(cool), 'sha256': 'a' * 64, 'size': cool.stat().st_size, 'mtime_ns': cool.stat().st_mtime_ns,
             'chromsizes': {'chr1': 4000}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        'S1': {'condition': 'C0', 'replicate': 1, 'files': {'mcool': {'resolutions': {1000: layer}}}}}}))
    return Dataset('toy', tmp_path)


def test_a_single_cool_registered_by_path_is_read_at_its_root(tmp_path):
    data = dataset(tmp_path)
    identity = data.matrix('S1', 1000, Store())
    assert identity['content']['external']['internal'] is None
    assert depth_rule.cis_contacts(data, None, ['S1'], 1000, ['chr1']) == {'S1': 10}


def test_one_rule_decides_the_group_of_a_layer():
    assert layer_internal({'path': '/d/a.cool'}, 1000) is None
    assert layer_internal({'uri': '/d/a.cool'}, 1000) is None
    assert layer_internal({'path': '/d/a.mcool'}, 1000) == '/resolutions/1000'
    assert layer_internal({'uri': '/d/a.cool::/resolutions/1000'}, 1000) == '/resolutions/1000'
    assert layer_internal({'path': '/d/a.cool', 'internal': '/x'}, 1000) == '/x'
    assert layer_internal({'resolutions': 1}, 1000, {'path': '/d/a.mcool'}) == '/resolutions/1000'


def test_the_group_of_a_layer_comes_from_the_files_own_groups_not_its_name(tmp_path):
    """A single-resolution cooler called .mcool is read at its root; a multi-resolution one called .cool is read at
    /resolutions/<bin>. A file that cannot be read here is judged by its name, as before."""
    root = single_cool(tmp_path / 'looks_multi.mcool')
    assert layer_internal({'path': str(root)}, 1000) is None
    multi = tmp_path / 'looks_single.cool'
    bins = pd.DataFrame({'chrom': 'chr1', 'start': np.arange(4) * 1000, 'end': (np.arange(4) + 1) * 1000})
    cooler.create_cooler(f'{multi}::/resolutions/1000', bins, pd.DataFrame({'bin1_id': [0], 'bin2_id': [1], 'count': [3]}))
    assert layer_internal({'path': str(multi)}, 1000) == '/resolutions/1000'
    assert layer_internal({'path': str(tmp_path / 'absent.cool')}, 1000) is None
    assert layer_internal({'path': str(tmp_path / 'absent.mcool')}, 1000) == '/resolutions/1000'
