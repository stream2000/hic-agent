"""dataset.hic_files: a switch defaulting to a Juicer-tool step (HiCCUPS loop calls) is on only when every selected
sample registers a .hic, so one tool serves every sample of a comparison. Synthetic registry."""
from types import SimpleNamespace

import yaml

from hicagent.compiler import parameter_default
from hicagent.dataset import Dataset
from tests.helpers.engine import shipped_rules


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
    on = parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'hiccups_sample_loops', SPEC,
                           {'reference_condition': 'C0', 'conditions': ['C1']})
    assert on == (['enabled'], 'data')
    # H04 (C2) has only a cooler: selecting it turns the switch off for the whole comparison
    off = parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'hiccups_sample_loops', SPEC,
                            {'reference_condition': 'C0', 'conditions': ['C1', 'C2']})
    assert off == ([], 'data')


def test_with_a_vector_list_a_hic_without_those_vectors_leaves_the_switch_off(tmp_path):
    """dataset.hic_files:SCALE,KR: the Juicer step also reads a vector, so a selection whose .hic files hold none of
    them in common (raw counts only, as Bonev 2017 mm39) keeps the other route instead of a plan refused at compile."""
    data = dataset(tmp_path, with_hic={'H01', 'H02', 'H03', 'H04'})
    spec = {'type': 'list[string]', 'default_from': 'dataset.hic_files:SCALE,KR'}

    def default(vectors):
        for sample, held in vectors.items():
            data.samples[sample]['files']['hic']['normalizations'] = held
        basis = {}
        value = parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'hiccups_sample_loops', spec,
                                  {'reference_condition': 'C0', 'conditions': []}, basis=basis)
        return value, basis.get('hiccups_sample_loops', '')
    assert default({'H01': ['SCALE'], 'H02': ['KR', 'SCALE']})[0] == (['enabled'], 'data')
    assert default({'H01': ['KR'], 'H02': ['KR', 'VC']})[0] == (['enabled'], 'data')
    value, why = default({'H01': [], 'H02': []})
    assert value == ([], 'data') and 'none of' in why
    assert default({'H01': ['SCALE'], 'H02': ['KR']})[0] == ([], 'data')   # one each: no vector the tool can read on both


def test_native_hiccups_needs_kr_at_the_resolutions_hiccups_runs_at_and_nowhere_else(tmp_path):
    """loops.reference_hiccups_native: the one reference .hic holds KR (the vector the native step fixes) at 5, 10 and
    25 kb, read from the file's own table at those resolutions. A registered resolution where KR is missing and HiCCUPS
    does not run keeps it on; SCALE alone does not turn it on (it did before only after S1-c)."""
    from tests.helpers.hic_file import write_hic
    data = dataset(tmp_path, with_hic={'H03'})
    spec = {'type': 'list[string]', 'default_from': 'loops.reference_hiccups_native'}
    res = [1000, 5000, 10000, 25000]

    def default(vectors, name):
        path = write_hic(tmp_path / f'{name}.hic', chroms=[('chr1', 100000)], resolutions=res, vectors=vectors)
        record = data.samples['H03']['files']['hic']
        record.update(path=str(path), resolutions=res, normalizations=['KR', 'SCALE', 'VC'])
        return parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'native', spec, {'reference_condition': 'C1', 'conditions': []})[0]
    assert default({1000: ['VC'], 5000: ['KR'], 10000: ['KR'], 25000: ['KR']}, 'ok') == ['enabled']
    assert default({r: ['SCALE'] for r in res}, 'scale') == []                                   # SCALE alone: the converted route
    assert default({1000: ['VC'], 5000: ['KR'], 10000: ['VC'], 25000: ['KR']}, 'gap') == []    # KR missing at 10 kb


def test_the_default_vector_follows_the_footer_at_the_plans_bin_size_and_the_registry_list_otherwise(tmp_path):
    """dataset.hic_vector: with the plan's bin_size known the vector is the first one the file holds at it; with none the
    registry's file-level list decides, as it always did."""
    from tests.helpers.hic_file import write_hic
    data = dataset(tmp_path, with_hic={'H01'})
    spec = {'type': 'string', 'default_from': 'dataset.hic_vector:SCALE,KR'}
    path = write_hic(tmp_path / 'h1.hic', chroms=[('chr1', 100000)], resolutions=[5000, 25000],
                     vectors={5000: ['KR'], 25000: ['SCALE', 'KR']})
    data.samples['H01']['files']['hic'].update(path=str(path), resolutions=[5000, 25000], normalizations=['SCALE', 'KR'])

    def default(**context):
        return parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'hic_normalization', spec,
                                 {'reference_condition': 'C0', 'conditions': [], 'exclude_samples': ['H02'], **context})[0]
    assert default() == 'SCALE'                      # the registry lists SCALE: no resolution known
    assert default(bin_size=25000) == 'SCALE'
    assert default(bin_size=5000) == 'KR'            # the file holds no SCALE at 5 kb
