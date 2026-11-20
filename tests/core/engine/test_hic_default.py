"""dataset.hic_files: a switch defaulting to a Juicer-tool step (HiCCUPS loop calls) is on only when every selected
sample registers a .hic, so one tool serves every sample of a comparison. Synthetic registry."""
from types import SimpleNamespace

import yaml

from hicagent.compiler import parameter_default
from hicagent.dataset import Dataset


def dataset(tmp_path, with_hic):
    raw = tmp_path / 'raw.mcool'
    raw.write_bytes(b'x')
    hic = tmp_path / 'raw.hic'
    hic.write_bytes(b'x')
    res = {'chromsizes': {'chr1': 100000}, 'weight_columns': ['weight']}

    def sample(name, condition):
        files = {'mcool': {'path': str(raw), 'sha256': 'a' * 64, 'size': 1, 'mtime_ns': raw.stat().st_mtime_ns,
                           'resolutions': {25000: res}}}
        if name in with_hic:
            files['hic'] = {'path': str(hic), 'sha256': 'b' * 64, 'size': 1, 'mtime_ns': hic.stat().st_mtime_ns,
                            'resolutions': [25000], 'normalizations': ['SCALE'], 'chromsizes': {'chr1': 100000}}
        return {'condition': condition, 'replicate': 1, 'files': files}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        'H01': sample('H01', 'C0'), 'H02': sample('H02', 'C0'), 'H03': sample('H03', 'C1'), 'H04': sample('H04', 'C2')}}))
    return Dataset('toy', tmp_path)


SPEC = {'type': 'list[string]', 'default_from': 'dataset.hic_files'}


def test_on_only_when_every_selected_sample_registers_a_hic(tmp_path):
    data = dataset(tmp_path, with_hic={'H01', 'H02', 'H03'})
    on = parameter_default(SimpleNamespace(), data, 'hiccups_sample_loops', SPEC,
                           {'reference_condition': 'C0', 'conditions': ['C1']})
    assert on == (['enabled'], 'data')
    # H04 (C2) has only a cooler: selecting it turns the switch off for the whole comparison
    off = parameter_default(SimpleNamespace(), data, 'hiccups_sample_loops', SPEC,
                            {'reference_condition': 'C0', 'conditions': ['C1', 'C2']})
    assert off == ([], 'data')
