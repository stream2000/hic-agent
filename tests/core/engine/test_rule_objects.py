"""Rules read contract records (stage 2.2-d2): `Contract.as_dict` is plain data, a rule is handed the records of its declared
samples restricted to its declared fields, and the Hi-C rules that decide from them give the answers the engine's own
contract functions give."""
import json
from types import SimpleNamespace

import pytest

from hicagent import contract
from hicagent import readers
from hicagent.compiler import parameter_default
from hicagent.planner import rules
from tests.core.engine.test_hic_default import dataset
from tests.helpers.engine import shipped_rules
from tests.helpers.hic_file import write_hic
from tests.helpers.library import rule_module


def mixed(tmp_path):
    """C0 = H01 (mcool 25 kb + .hic 5, 25 kb) and H02 (mcool 25 kb); C1 = H03 (mcool only)."""
    data = dataset(tmp_path, with_hic={'H01'})
    path = write_hic(tmp_path / 'h1.hic', chroms=[('chr1', 100000)], resolutions=[5000, 25000],
                     vectors={5000: ['KR'], 25000: ['SCALE', 'KR']})
    data.samples['H01']['files']['hic'].update(path=str(path), resolutions=[5000, 25000], normalizations=['KR'])
    return data


def test_a_contract_is_plain_data_a_standalone_reader_could_return_and_the_file_is_read_only_when_asked(tmp_path, monkeypatch):
    data = mixed(tmp_path)
    one = contract.of_sample(data, 'H01', 'hic')
    reads = []
    real = readers.HicReader.vectors
    monkeypatch.setattr(readers.HicReader, 'vectors', lambda self, path: reads.append(path) or real(self, path))
    light = one.as_dict(['resolutions'])
    assert reads == [] and light == {'sample': 'H01', 'format': 'hic', 'bin_size': None, 'resolutions': [5000, 25000]}
    full = one.as_dict()
    assert reads and json.loads(json.dumps(full)) == full
    assert full['vectors'] == {'5000': ['KR'], '25000': ['KR', 'SCALE']} and full['declared_normalizations'] == ['KR']
    with pytest.raises(ValueError):
        one.as_dict(['no_such_field'])


def test_a_sample_record_per_registered_format_in_the_order_a_matrix_is_taken_from(tmp_path):
    records = contract.sample_records(mixed(tmp_path), ['H01', 'H02'], ['resolutions'])
    assert [(r['sample'], r['format']) for r in records] == [('H01', 'mcool'), ('H01', 'hic'), ('H02', 'mcool')]


PROBE = {'kind': 'default', 'by': 'default_from', 'says': 'probe', 'split': None, 'param_args': (), 'outranks': None,
         'reads': dict(params=rules.SELECTION, objects=['resolutions'], samples='selected'),
         'fn': lambda args, given: dict(value=given.get('objects'), source='data')}


def test_a_rule_is_handed_the_records_of_its_declared_samples_and_only_its_declared_fields(tmp_path):
    data = mixed(tmp_path)
    library = SimpleNamespace(rules={'probe': PROBE})
    context = {'reference_condition': 'C0', 'conditions': []}
    got, _ = parameter_default(library, data, 'p', {'default_from': 'probe'}, context)
    assert {(r['sample'], r['format']) for r in got} == {('H01', 'mcool'), ('H01', 'hic'), ('H02', 'mcool')}
    assert all(set(r) == {'sample', 'format', 'bin_size', 'resolutions'} for r in got)
    wide = dict(PROBE, reads=dict(PROBE['reads'], samples='all'))
    got, _ = parameter_default(SimpleNamespace(rules={'probe': wide}), data, 'p', {'default_from': 'probe'}, context)
    assert {r['sample'] for r in got} == {'H01', 'H02', 'H03', 'H04'}
    none = dict(PROBE, reads=dict(params=rules.SELECTION))
    got, _ = parameter_default(SimpleNamespace(rules={'probe': none}), data, 'p', {'default_from': 'probe'}, context)
    assert got is None


def test_the_hic_rules_read_the_resolutions_and_vectors_the_engines_contract_gives(tmp_path):
    """The rule file holds its own copy of the two readings (it imports only the standard library); they equal the contract's."""
    hic = rule_module('dataset.finest_shared_resolution')
    data = mixed(tmp_path)
    objects = contract.sample_records(data, list(data.samples), ['resolutions', 'declared_normalizations', 'vectors'])
    for formats in (None, 'mcool', 'hic', 'mcool,hic', 'juicer_dense'):
        assert hic.shared_resolutions(objects, formats) == contract.shared_resolutions(data.samples.values(), formats)
        assert hic.shared_resolutions(objects, formats, ['H01', 'H02']) == contract.shared_resolutions(
            [data.samples['H01'], data.samples['H02']], formats)
    record = next(o for o in objects if o['format'] == 'hic')
    one = contract.of_sample(data, 'H01', 'hic')
    for at in (None, 5000, 25000, [5000, 25000], [1000], [5000, 1000]):
        assert hic._vector_table(record, at) == one.vector_table(at)
    assert hic._vector_basis('KR', 'SCALE', ['H01']).startswith('KR for every sample because H01 holds no SCALE')
    from hicagent.compiler import vector_fallback_basis
    assert hic._vector_basis('KR', 'SCALE', ['H01', 'H02']) == vector_fallback_basis('KR', 'SCALE', ['H01', 'H02'])


def test_a_switch_the_rule_names_outranks_the_datasets_convention_only_while_it_is_on(tmp_path):
    data = mixed(tmp_path)
    data.defaults['bin_size'] = 5000
    library = SimpleNamespace(rules=shipped_rules())
    spec = {'type': 'int', 'default_from': 'dataset.shared_resolution_near:25000?dihmm_positions:40000', 'dataset_key': 'bin_size'}
    context = {'reference_condition': 'C0', 'conditions': []}
    assert parameter_default(library, data, 'domain_bin_size', spec, {**context, 'dihmm_positions': []}) == (5000, 'dataset')
    assert parameter_default(library, data, 'domain_bin_size', spec, {**context, 'dihmm_positions': ['enabled']}) == (25000, 'data')
    assert rules.reads_for(spec, library) == {'dihmm_positions'}
